import asyncio
import base64
import hashlib
import hmac
import html
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import parse, request

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "chat.db"
UPLOAD_DIR = BASE_DIR / "uploads"
VIDEO_DIR = BASE_DIR / "videos"
TEMPLATE_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

SESSION_COOKIE = "hw5_session"
OLLAMA_ID = 0
OLLAMA_NAME = "Ollama"

app = FastAPI(title="HW5 Messenger")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/videos", StaticFiles(directory=VIDEO_DIR), name="videos")

sessions: dict[str, int] = {}
online_connections: dict[int, WebSocket] = {}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    UPLOAD_DIR.mkdir(exist_ok=True)
    VIDEO_DIR.mkdir(exist_ok=True)
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_id INTEGER NOT NULL,
                receiver_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                file_id INTEGER,
                is_ai INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_id INTEGER NOT NULL,
                receiver_id INTEGER NOT NULL,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                mime_type TEXT,
                size INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )


@app.on_event("startup")
def on_startup() -> None:
    init_db()


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    iterations = 200_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations_text, salt_text, digest_text = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_text)
        salt = base64.b64decode(salt_text)
        expected = base64.b64decode(digest_text)
    except Exception:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def render_template(name: str, **context: Any) -> HTMLResponse:
    text = (TEMPLATE_DIR / name).read_text(encoding="utf-8")
    for key, value in context.items():
        text = text.replace("{{" + key + "}}", html.escape(str(value)))
    text = text.replace("{{error}}", "")
    text = text.replace("{{username}}", "")
    text = text.replace("{{user_id}}", "")
    return HTMLResponse(text)


def get_session_user_id(request: Request) -> int | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    return sessions.get(token)


def require_user(request: Request) -> sqlite3.Row:
    user_id = get_session_user_id(request)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Login required")
    with db() as conn:
        user = conn.execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        raise HTTPException(status_code=401, detail="Login required")
    return user


def get_user_by_username(username: str) -> sqlite3.Row | None:
    with db() as conn:
        return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def get_user_by_id(user_id: int) -> sqlite3.Row | None:
    with db() as conn:
        return conn.execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()


def create_session(user_id: int) -> str:
    token = uuid.uuid4().hex
    sessions[token] = user_id
    return token


def redirect(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


@app.get("/")
def index(request: Request) -> RedirectResponse:
    if get_session_user_id(request):
        return redirect("/messenger")
    return redirect("/login")


@app.get("/signup")
def signup_page() -> HTMLResponse:
    return render_template("signup.html")


@app.post("/signup")
def signup(username: str = Form(...), password: str = Form(...)):
    username = username.strip()
    if len(username) < 2 or len(password) < 4:
        return render_template("signup.html", error="Username must be at least 2 characters and password at least 4.")
    try:
        with db() as conn:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (username, hash_password(password), now_iso()),
            )
            user_id = int(cur.lastrowid)
    except sqlite3.IntegrityError:
        return render_template("signup.html", error="That username is already taken.")

    response = redirect("/messenger")
    response.set_cookie(SESSION_COOKIE, create_session(user_id), httponly=True, samesite="lax")
    return response


@app.get("/login")
def login_page() -> HTMLResponse:
    return render_template("login.html")


@app.post("/login")
def login(username: str = Form(...), password: str = Form(...)):
    user = get_user_by_username(username.strip())
    if not user or not verify_password(password, user["password_hash"]):
        return render_template("login.html", error="Invalid username or password.")

    response = redirect("/messenger")
    response.set_cookie(SESSION_COOKIE, create_session(int(user["id"])), httponly=True, samesite="lax")
    return response


@app.post("/logout")
def logout(request: Request) -> RedirectResponse:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        sessions.pop(token, None)
    response = redirect("/login")
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/messenger")
def messenger(request: Request):
    user_id = get_session_user_id(request)
    if user_id is None:
        return redirect("/login")
    user = get_user_by_id(user_id)
    if not user:
        return redirect("/login")
    return render_template("messenger.html", username=user["username"], user_id=user["id"])


@app.get("/video")
def video_page(request: Request):
    user_id = get_session_user_id(request)
    if user_id is None:
        return redirect("/login")
    has_video = "yes" if (VIDEO_DIR / "sample.mp4").exists() else "no"
    note = "" if has_video == "yes" else "Place a prepared video file at videos/sample.mp4."
    return render_template("video.html", has_video=has_video, video_note=note)


@app.get("/api/users")
def api_users(request: Request) -> JSONResponse:
    current = require_user(request)
    with db() as conn:
        rows = conn.execute("SELECT id, username FROM users ORDER BY username COLLATE NOCASE").fetchall()
    users = [
        {
            "id": row["id"],
            "username": row["username"],
            "subtitle": "Online" if row["id"] in online_connections else "Offline",
            "online": row["id"] in online_connections,
            "is_self": row["id"] == current["id"],
            "is_ai": False,
            "is_video": False,
        }
        for row in rows
    ]
    users.insert(
        0,
        {
            "id": "ollama",
            "username": OLLAMA_NAME,
            "subtitle": "Always online - local Ollama API",
            "online": True,
            "is_self": False,
            "is_ai": True,
            "is_video": False,
        },
    )
    users.insert(
        1,
        {
            "id": "video",
            "username": "HW4 Live Stream Room",
            "subtitle": "Server video stream available",
            "online": True,
            "is_self": False,
            "is_ai": False,
            "is_video": True,
        },
    )
    return JSONResponse({"users": users})


def message_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    sender_name = OLLAMA_NAME if row["sender_id"] == OLLAMA_ID else get_user_by_id(row["sender_id"])["username"]
    receiver_user = get_user_by_id(row["receiver_id"]) if row["receiver_id"] != OLLAMA_ID else None
    receiver_name = OLLAMA_NAME if row["receiver_id"] == OLLAMA_ID else receiver_user["username"]
    file_info = None
    if row["file_id"] is not None:
        with db() as conn:
            file_row = conn.execute("SELECT id, original_name, size FROM files WHERE id = ?", (row["file_id"],)).fetchone()
        if file_row:
            file_info = {
                "id": file_row["id"],
                "name": file_row["original_name"],
                "size": file_row["size"],
                "url": f"/download/{file_row['id']}",
            }
    return {
        "id": row["id"],
        "sender_id": row["sender_id"],
        "receiver_id": row["receiver_id"],
        "sender_name": sender_name,
        "receiver_name": receiver_name,
        "content": row["content"],
        "file": file_info,
        "is_ai": bool(row["is_ai"]),
        "created_at": row["created_at"],
    }


@app.get("/api/history/{peer}")
def api_history(peer: str, request: Request) -> JSONResponse:
    current = require_user(request)
    current_id = int(current["id"])
    if peer == "ollama":
        peer_id = OLLAMA_ID
    else:
        peer_id = int(peer)
        if not get_user_by_id(peer_id):
            raise HTTPException(status_code=404, detail="User not found")
    with db() as conn:
        rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE (sender_id = ? AND receiver_id = ?)
               OR (sender_id = ? AND receiver_id = ?)
            ORDER BY id ASC
            """,
            (current_id, peer_id, peer_id, current_id),
        ).fetchall()
    return JSONResponse({"messages": [message_to_dict(row) for row in rows]})


def insert_message(sender_id: int, receiver_id: int, content: str, file_id: int | None = None, is_ai: bool = False) -> dict[str, Any]:
    with db() as conn:
        cur = conn.execute(
            """
            INSERT INTO messages (sender_id, receiver_id, content, file_id, is_ai, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (sender_id, receiver_id, content, file_id, int(is_ai), now_iso()),
        )
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return message_to_dict(row)


async def deliver_message(message: dict[str, Any]) -> None:
    payload = json.dumps({"type": "message", "message": message})
    targets = {message["sender_id"], message["receiver_id"]}
    for user_id in targets:
        if user_id in online_connections:
            await online_connections[user_id].send_text(payload)


async def broadcast_users() -> None:
    dead: list[int] = []
    for user_id, websocket in online_connections.items():
        try:
            await websocket.send_text(json.dumps({"type": "users"}))
        except RuntimeError:
            dead.append(user_id)
    for user_id in dead:
        online_connections.pop(user_id, None)


def safe_filename(filename: str) -> str:
    base = Path(filename).name.replace("\\", "_").replace("/", "_").strip()
    return base or "uploaded-file"


@app.post("/api/upload/{receiver_id}")
async def upload_file(receiver_id: int, request: Request, file: UploadFile = File(...)) -> JSONResponse:
    current = require_user(request)
    sender_id = int(current["id"])
    if receiver_id == OLLAMA_ID or not get_user_by_id(receiver_id):
        raise HTTPException(status_code=400, detail="Files can only be sent to registered users.")

    original_name = safe_filename(file.filename or "uploaded-file")
    stored_name = f"{uuid.uuid4().hex}_{original_name}"
    stored_path = UPLOAD_DIR / stored_name
    data = await file.read()
    stored_path.write_bytes(data)

    with db() as conn:
        cur = conn.execute(
            """
            INSERT INTO files (sender_id, receiver_id, original_name, stored_name, mime_type, size, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sender_id, receiver_id, original_name, stored_name, file.content_type, len(data), now_iso()),
        )
        file_id = int(cur.lastrowid)

    message = insert_message(sender_id, receiver_id, f"File: {original_name}", file_id=file_id)
    await deliver_message(message)
    return JSONResponse({"ok": True, "message": message})


@app.get("/download/{file_id}")
def download_file(file_id: int, request: Request) -> FileResponse:
    current = require_user(request)
    current_id = int(current["id"])
    with db() as conn:
        row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="File not found")
    if current_id not in {row["sender_id"], row["receiver_id"]}:
        raise HTTPException(status_code=403, detail="Not allowed")
    path = UPLOAD_DIR / row["stored_name"]
    if not path.exists():
        raise HTTPException(status_code=404, detail="Stored file missing")
    return FileResponse(path, filename=row["original_name"], media_type=row["mime_type"] or "application/octet-stream")


@app.get("/api/weather")
def weather(request_obj: Request) -> JSONResponse:
    require_user(request_obj)
    query = parse.urlencode(
        {
            "latitude": "37.5665",
            "longitude": "126.9780",
            "current": "temperature_2m,weather_code,wind_speed_10m",
            "timezone": "Asia/Seoul",
        }
    )
    url = f"https://api.open-meteo.com/v1/forecast?{query}"
    try:
        with request.urlopen(url, timeout=6) as response:
            payload = json.loads(response.read().decode("utf-8"))
        current = payload.get("current", {})
        return JSONResponse(
            {
                "city": "Seoul",
                "temperature": current.get("temperature_2m"),
                "wind": current.get("wind_speed_10m"),
                "weather_code": current.get("weather_code"),
                "source": "Open-Meteo",
            }
        )
    except (urlerror.URLError, TimeoutError, json.JSONDecodeError):
        return JSONResponse(
            {
                "city": "Seoul",
                "temperature": "N/A",
                "wind": "N/A",
                "weather_code": "N/A",
                "source": "Open-Meteo fallback, API unreachable",
            }
        )


def call_ollama(prompt: str) -> str:
    payload = json.dumps({"model": "llama3.2:3b", "prompt": prompt, "stream": False}).encode("utf-8")
    req = request.Request(
        "http://localhost:11434/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8"))
        return data.get("response", "").strip() or "Ollama returned an empty response."
    except Exception as exc:
        return f"Ollama is not available right now. Start it with 'ollama serve' and pull the model with 'ollama pull llama3.2:3b'. Error: {exc}"


async def websocket_user(websocket: WebSocket) -> sqlite3.Row | None:
    token = websocket.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    user_id = sessions.get(token)
    if user_id is None:
        return None
    return get_user_by_id(user_id)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    user = await websocket_user(websocket)
    if not user:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    user_id = int(user["id"])
    online_connections[user_id] = websocket
    await broadcast_users()

    try:
        while True:
            raw = await websocket.receive_text()
            data = json.loads(raw)
            if data.get("type") != "chat":
                continue
            content = str(data.get("content", "")).strip()
            receiver = str(data.get("receiver", "")).strip()
            if not content:
                continue

            if receiver == "ollama":
                user_message = insert_message(user_id, OLLAMA_ID, content)
                await deliver_message(user_message)
                answer = await asyncio.to_thread(call_ollama, content)
                ai_message = insert_message(OLLAMA_ID, user_id, answer, is_ai=True)
                await deliver_message(ai_message)
            else:
                receiver_id = int(receiver)
                if not get_user_by_id(receiver_id):
                    await websocket.send_text(json.dumps({"type": "error", "message": "Receiver not found."}))
                    continue
                if receiver_id == user_id:
                    await websocket.send_text(json.dumps({"type": "error", "message": "You cannot send a private message to yourself."}))
                    continue
                message = insert_message(user_id, receiver_id, content)
                await deliver_message(message)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        if online_connections.get(user_id) is websocket:
            online_connections.pop(user_id, None)
        await broadcast_users()
