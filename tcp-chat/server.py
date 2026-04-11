import socket
import threading
import sqlite3
import hashlib

HOST = "0.0.0.0"
PORT = 5000
DB_FILE = "chat_users.db"

db_lock = threading.Lock()
online_users = {}
online_lock = threading.Lock()


def md5_hash(text):
    return hashlib.md5(text.encode()).hexdigest()


def send_line(sock, text):
    sock.sendall((text + "\n").encode())


def init_db():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            password_hash_hex TEXT NOT NULL
        )
    """)
    conn.commit()

    samples = [
        ("alice", "Alice Alice", md5_hash("alice123")),
        ("bob", "Bob Bob", md5_hash("bob123")),
        ("mina", "Mina Mina", md5_hash("mina123")),
    ]

    for username, display_name, pw_hash in samples:
        cur.execute("SELECT username FROM users WHERE username = ?", (username,))
        if cur.fetchone() is None:
            cur.execute(
                "INSERT INTO users (username, display_name, password_hash_hex) VALUES (?, ?, ?)",
                (username, display_name, pw_hash)
            )

    conn.commit()
    conn.close()

    print(f"[DB] SQLite DB ready: {DB_FILE}")
    print("[DB] Sample users: alice/alice123, bob/bob123, mina/mina123")


def signup(username, password, display_name):
    with db_lock:
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute("SELECT username FROM users WHERE username = ?", (username,))
        if cur.fetchone() is not None:
            conn.close()
            return "ERROR|Username already exists"

        cur.execute(
            "INSERT INTO users (username, display_name, password_hash_hex) VALUES (?, ?, ?)",
            (username, display_name, md5_hash(password))
        )
        conn.commit()
        conn.close()

    return "OK|Signup successful"


def login(username, password, sock):
    with db_lock:
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute(
            "SELECT display_name, password_hash_hex FROM users WHERE username = ?",
            (username,)
        )
        row = cur.fetchone()
        conn.close()

    if row is None:
        return False, None, "ERROR|User does not exist"

    display_name, stored_hash = row
    if stored_hash != md5_hash(password):
        return False, None, "ERROR|Invalid password"

    with online_lock:
        if username in online_users:
            return False, None, "ERROR|User already logged in"
        online_users[username] = {
            "display_name": display_name,
            "socket": sock,
        }

    return True, display_name, f"OK|Login successful|{display_name}"


def remove_online_user(username):
    if username is None:
        return None
    with online_lock:
        user = online_users.pop(username, None)
    return None if user is None else user["display_name"]


def get_online_display_names():
    with online_lock:
        names = [info["display_name"] for info in online_users.values()]
    names.sort()
    return names


def broadcast_info(message):
    with online_lock:
        sockets = [info["socket"] for info in online_users.values()]
    for sock in sockets:
        try:
            send_line(sock, f"INFO|{message}")
        except:
            pass


def broadcast_chat(display_name, message):
    with online_lock:
        sockets = [info["socket"] for info in online_users.values()]
    for sock in sockets:
        try:
            send_line(sock, f"CHAT|{display_name}|{message}")
        except:
            pass


def handle_client(client_sock, client_addr):
    username = None
    display_name = None

    print(f"[+] Connected: {client_addr}")

    try:
        send_line(client_sock, "INFO|Welcome to HW2 Chat Server")
        send_line(client_sock, "INFO|Use SIGNUP or LOGIN first")
        send_line(client_sock, "READY")

        client_file = client_sock.makefile("r")

        while True:
            line = client_file.readline()
            if not line:
                break

            line = line.strip()
            if not line:
                continue

            parts = line.split("|")
            cmd = parts[0].upper()

            print(f"[REQ {client_addr}] {cmd}")

            if cmd == "SIGNUP":
                if len(parts) != 4:
                    send_line(client_sock, "ERROR|Usage: SIGNUP|username|password|display_name")
                    continue

                reply = signup(parts[1], parts[2], parts[3])
                send_line(client_sock, reply)

            elif cmd == "LOGIN":
                if len(parts) != 3:
                    send_line(client_sock, "ERROR|Usage: LOGIN|username|password")
                    continue

                ok, logged_name, reply = login(parts[1], parts[2], client_sock)
                send_line(client_sock, reply)

                if ok:
                    username = parts[1]
                    display_name = logged_name
                    print(f"[LOGIN] {display_name} logged in")
                    broadcast_info(f"{display_name} joined the chat.")

            elif cmd == "LIST":
                if username is None:
                    send_line(client_sock, "ERROR|Please login first")
                else:
                    send_line(client_sock, "ONLINE|" + ",".join(get_online_display_names()))

            elif cmd == "MSG":
                if username is None:
                    send_line(client_sock, "ERROR|Please login first")
                    continue

                if len(parts) < 2:
                    send_line(client_sock, "ERROR|Usage: MSG|message")
                    continue

                message = "|".join(parts[1:])
                print(f"[CHAT] {display_name}: {message}")
                broadcast_chat(display_name, message)

            elif cmd == "QUIT":
                send_line(client_sock, "BYE")
                break

            else:
                send_line(client_sock, "ERROR|Unknown command")

    except Exception as e:
        print(f"[ERROR] {client_addr}: {e}")

    finally:
        left_name = remove_online_user(username)
        client_sock.close()

        if left_name:
            print(f"[-] {left_name} disconnected")
            broadcast_info(f"{left_name} left the chat.")
        else:
            print(f"[-] Disconnected: {client_addr}")


def main():
    init_db()

    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind((HOST, PORT))
    server_sock.listen(5)

    print(f"[SERVER] Listening on {HOST}:{PORT}")

    while True:
        client_sock, client_addr = server_sock.accept()
        threading.Thread(
            target=handle_client,
            args=(client_sock, client_addr),
            daemon=True
        ).start()


if __name__ == "__main__":
    main()
