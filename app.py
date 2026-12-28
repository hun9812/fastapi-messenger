import asyncio
import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import shutil
import sqlite3
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, BinaryIO
from urllib import error as urlerror
from urllib import parse, request

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.requests import HTTPConnection
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "chat.db"
UPLOAD_DIR = BASE_DIR / "uploads"
TEMPLATE_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

SESSION_COOKIE = "messenger_session"
SESSION_LIFETIME = timedelta(days=7)
MAX_UPLOAD_MB = 10
OLLAMA_ID = 0
OLLAMA_NAME = "Ollama"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="Messenger", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class Connections:
    """The open WebSockets of each user. A user has one per browser tab."""

    def __init__(self) -> None:
        self._sockets: dict[int, set[WebSocket]] = {}

    def add(self, user_id: int, websocket: WebSocket) -> None:
        self._sockets.setdefault(user_id, set()).add(websocket)

    def remove(self, user_id: int, websocket: WebSocket) -> None:
        sockets = self._sockets.get(user_id, set())
        sockets.discard(websocket)
        if not sockets:
            self._sockets.pop(user_id, None)

    def is_online(self, user_id: int) -> bool:
        return user_id in self._sockets

    async def send(self, user_ids: set[int], event: dict[str, Any]) -> None:
        """Send to every tab of these users. A broken tab must not stop the others."""
        text = json.dumps(event)
        for user_id in user_ids:
            for websocket in list(self._sockets.get(user_id, ())):
                try:
                    await websocket.send_text(text)
                except (RuntimeError, WebSocketDisconnect):
                    self.remove(user_id, websocket)

    async def broadcast(self, event: dict[str, Any]) -> None:
        await self.send(set(self._sockets), event)

    async def close_login(self, user_id: int, token: str) -> None:
        """Close the tabs that were opened with this login."""
        for websocket in list(self._sockets.get(user_id, ())):
            if websocket.cookies.get(SESSION_COOKIE) == token:
                with suppress(RuntimeError, WebSocketDisconnect):  # the tab may be closing already
                    await websocket.close(code=1008)


connections = Connections()
ollama_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
background_tasks: set[asyncio.Task[None]] = set()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """Open a connection, commit or roll back at the end, and close it."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    UPLOAD_DIR.mkdir(exist_ok=True)
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                expires_at TEXT NOT NULL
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

            CREATE INDEX IF NOT EXISTS idx_messages_conversation
                ON messages (sender_id, receiver_id);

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


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def session_user(connection: HTTPConnection) -> sqlite3.Row | None:
    """Return the logged-in user behind a request or a WebSocket, or None."""
    token = connection.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    with db() as conn:
        return conn.execute(
            """
            SELECT users.id, users.username
            FROM sessions JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ? AND sessions.expires_at > ?
            """,
            (hash_token(token), now_iso()),
        ).fetchone()


def require_user(request: Request) -> sqlite3.Row:
    user = session_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Login required")
    return user


def get_user_by_username(username: str) -> sqlite3.Row | None:
    with db() as conn:
        return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def get_user_by_id(user_id: int) -> sqlite3.Row | None:
    with db() as conn:
        return conn.execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()


def find_contact(contact: str) -> int | None:
    """Turn a contact id sent by the browser into a user id, or None if there is no such contact."""
    if contact == "ollama":
        return OLLAMA_ID
    try:
        user = get_user_by_id(int(contact))
    except (ValueError, OverflowError):
        return None
    return int(user["id"]) if user else None


def create_session(user_id: int) -> str:
    """Start a login. Only a hash of the token is stored, so reading the database gives no access."""
    token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + SESSION_LIFETIME).isoformat(timespec="seconds")
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_iso(),))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (hash_token(token), user_id, expires_at),
        )
    return token


def end_session(token: str) -> None:
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))


def redirect(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def log_in(user_id: int) -> RedirectResponse:
    response = redirect("/messenger")
    response.set_cookie(
        SESSION_COOKIE,
        create_session(user_id),
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="lax",
    )
    return response


@app.get("/")
def index(request: Request) -> RedirectResponse:
    if session_user(request):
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

    return log_in(user_id)


@app.get("/login")
def login_page() -> HTMLResponse:
    return render_template("login.html")


@app.post("/login")
def login(username: str = Form(...), password: str = Form(...)):
    user = get_user_by_username(username.strip())
    if not user or not verify_password(password, user["password_hash"]):
        return render_template("login.html", error="Invalid username or password.")

    return log_in(int(user["id"]))


@app.post("/logout")
async def logout(request: Request) -> RedirectResponse:
    user = session_user(request)
    if user:
        token = request.cookies[SESSION_COOKIE]
        end_session(token)
        await connections.close_login(int(user["id"]), token)
    response = redirect("/login")
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/messenger")
def messenger(request: Request):
    user = session_user(request)
    if not user:
        return redirect("/login")
    return render_template("messenger.html", username=user["username"], user_id=user["id"])


@app.get("/api/users")
def api_users(request: Request) -> JSONResponse:
    current = require_user(request)
    with db() as conn:
        rows = conn.execute("SELECT id, username FROM users ORDER BY username COLLATE NOCASE").fetchall()
    users = [
        {
            "id": row["id"],
            "username": row["username"],
            "subtitle": "Online" if connections.is_online(row["id"]) else "Offline",
            "online": connections.is_online(row["id"]),
            "is_self": row["id"] == current["id"],
            "is_ai": False,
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
        },
    )
    return JSONResponse({"users": users})


# Ollama has no row in users, so its name comes back as NULL.
MESSAGE_QUERY = """
    SELECT m.id, m.sender_id, m.receiver_id, m.content, m.is_ai, m.created_at,
           sender.username AS sender_name,
           receiver.username AS receiver_name,
           f.id AS file_id, f.original_name AS file_name, f.size AS file_size
    FROM messages AS m
    LEFT JOIN users AS sender ON sender.id = m.sender_id
    LEFT JOIN users AS receiver ON receiver.id = m.receiver_id
    LEFT JOIN files AS f ON f.id = m.file_id
"""


def message_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    file_info = None
    if row["file_id"] is not None:
        file_info = {
            "id": row["file_id"],
            "name": row["file_name"],
            "size": row["file_size"],
            "url": f"/download/{row['file_id']}",
        }
    return {
        "id": row["id"],
        "sender_id": row["sender_id"],
        "receiver_id": row["receiver_id"],
        "sender_name": row["sender_name"] or OLLAMA_NAME,
        "receiver_name": row["receiver_name"] or OLLAMA_NAME,
        "content": row["content"],
        "file": file_info,
        "is_ai": bool(row["is_ai"]),
        "created_at": row["created_at"],
    }


@app.get("/api/history/{peer}")
def api_history(peer: str, request: Request) -> JSONResponse:
    current = require_user(request)
    current_id = int(current["id"])
    peer_id = find_contact(peer)
    if peer_id is None:
        raise HTTPException(status_code=404, detail="User not found")
    with db() as conn:
        rows = conn.execute(
            MESSAGE_QUERY
            + """
            WHERE (m.sender_id = ? AND m.receiver_id = ?)
               OR (m.sender_id = ? AND m.receiver_id = ?)
            ORDER BY m.id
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
        row = conn.execute(MESSAGE_QUERY + "WHERE m.id = ?", (cur.lastrowid,)).fetchone()
    return message_to_dict(row)


async def deliver_message(message: dict[str, Any]) -> None:
    await connections.send({message["sender_id"], message["receiver_id"]}, {"type": "message", "message": message})


def safe_filename(filename: str) -> str:
    base = Path(filename).name.replace("\\", "_").replace("/", "_").strip()
    return base or "uploaded-file"


def store_upload(source: BinaryIO) -> str:
    """Copy an upload to the upload folder and return its name there.

    The name does not include the original one: a long Korean file name takes
    more than the 255 bytes a file system allows.
    """
    stored_name = uuid.uuid4().hex
    with (UPLOAD_DIR / stored_name).open("wb") as target:
        shutil.copyfileobj(source, target)
    return stored_name


@app.post("/api/upload/{receiver}")
async def upload_file(receiver: str, request: Request, file: UploadFile = File(...)) -> JSONResponse:
    current = require_user(request)
    sender_id = int(current["id"])
    receiver_id = find_contact(receiver)
    if receiver_id is None or receiver_id == OLLAMA_ID:
        raise HTTPException(status_code=400, detail="Files can only be sent to registered users.")
    if file.size > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Files can be up to {MAX_UPLOAD_MB} MB.")

    original_name = safe_filename(file.filename or "uploaded-file")
    stored_name = await asyncio.to_thread(store_upload, file.file)

    with db() as conn:
        cur = conn.execute(
            """
            INSERT INTO files (sender_id, receiver_id, original_name, stored_name, mime_type, size, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sender_id, receiver_id, original_name, stored_name, file.content_type, file.size, now_iso()),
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


async def answer_with_ollama(user_id: int, prompt: str) -> None:
    """Deliver the model's answer. The lock keeps one user's answers in the order of the questions."""
    async with ollama_locks[user_id]:
        answer = await asyncio.to_thread(call_ollama, prompt)
        await deliver_message(insert_message(OLLAMA_ID, user_id, answer, is_ai=True))


def parse_chat(raw: str | None) -> tuple[str, str]:
    """Return the receiver and the content of a chat message. Raise ValueError if it is not one."""
    try:
        data = json.loads(raw)
        if data["type"] != "chat":
            raise ValueError("unknown message type")
        receiver, content = str(data["receiver"]).strip(), str(data["content"]).strip()
        content.encode()  # JSON can carry half an emoji, which SQLite cannot store
    except (KeyError, TypeError) as exc:
        raise ValueError("not a chat message") from exc
    return receiver, content


async def send_error(websocket: WebSocket, reason: str) -> None:
    await websocket.send_text(json.dumps({"type": "error", "message": reason}))


async def handle_chat(websocket: WebSocket, user_id: int, raw: str | None) -> None:
    try:
        receiver, content = parse_chat(raw)
    except ValueError:
        await send_error(websocket, "The server could not read that message.")
        return
    if not content:
        return

    receiver_id = find_contact(receiver)
    if receiver_id is None:
        await send_error(websocket, "Receiver not found.")
        return
    if receiver_id == user_id:
        await send_error(websocket, "You cannot send a private message to yourself.")
        return

    await deliver_message(insert_message(user_id, receiver_id, content))
    if receiver_id == OLLAMA_ID:
        # An answer can take a minute. Waiting for it here would hold up this user's other messages.
        task = asyncio.create_task(answer_with_ollama(user_id, content))
        background_tasks.add(task)  # the event loop alone does not keep a task alive
        task.add_done_callback(background_tasks.discard)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    user = session_user(websocket)
    if not user:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    user_id = int(user["id"])
    connections.add(user_id, websocket)
    await connections.broadcast({"type": "users"})

    try:
        while True:
            event = await websocket.receive()
            if event["type"] == "websocket.disconnect":
                break
            await handle_chat(websocket, user_id, event.get("text"))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        connections.remove(user_id, websocket)
        await connections.broadcast({"type": "users"})
