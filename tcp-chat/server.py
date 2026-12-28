import hashlib
import hmac
import os
import socket
import sqlite3
import sys
import threading

HOST = "0.0.0.0"
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
DB_FILE = "chat_users.db"
HASH_ITERATIONS = 200_000

db_lock = threading.Lock()
online_users = {}
online_lock = threading.Lock()


def derive_key(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, HASH_ITERATIONS)


def hash_password(password):
    salt = os.urandom(16)
    return f"{salt.hex()}${derive_key(password, salt).hex()}"


def check_password(password, stored):
    salt, _, key = stored.partition("$")
    return hmac.compare_digest(derive_key(password, bytes.fromhex(salt)), bytes.fromhex(key))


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
        ("alice", "Alice Alice", "alice123"),
        ("bob", "Bob Bob", "bob123"),
        ("mina", "Mina Mina", "mina123"),
    ]

    for username, display_name, password in samples:
        cur.execute("SELECT username FROM users WHERE username = ?", (username,))
        if cur.fetchone() is None:
            cur.execute(
                "INSERT INTO users (username, display_name, password_hash_hex) VALUES (?, ?, ?)",
                (username, display_name, hash_password(password))
            )

    conn.commit()
    conn.close()

    print(f"[DB] SQLite DB ready: {DB_FILE}")
    print("[DB] Sample users: alice/alice123, bob/bob123, mina/mina123")


def signup(username, password, display_name):
    password_hash = hash_password(password)
    with db_lock:
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute("SELECT username FROM users WHERE username = ?", (username,))
        if cur.fetchone() is not None:
            conn.close()
            return "ERROR|Username already exists"

        cur.execute(
            "INSERT INTO users (username, display_name, password_hash_hex) VALUES (?, ?, ?)",
            (username, display_name, password_hash)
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
    if not check_password(password, stored_hash):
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
        except OSError:
            pass


def broadcast_chat(display_name, message):
    with online_lock:
        sockets = [info["socket"] for info in online_users.values()]
    for sock in sockets:
        try:
            send_line(sock, f"CHAT|{display_name}|{message}")
        except OSError:
            pass


def handle_client(client_sock, client_addr):
    username = None
    display_name = None

    print(f"[+] Connected: {client_addr}")

    try:
        send_line(client_sock, "INFO|Welcome to HW2 Chat Server")
        send_line(client_sock, "INFO|Use SIGNUP or LOGIN first")
        send_line(client_sock, "READY")

        # Without an encoding Python uses the one of the system, which is not UTF-8 on Korean Windows.
        client_file = client_sock.makefile("r", encoding="utf-8", errors="replace")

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
                if username is not None:
                    send_line(client_sock, "ERROR|Already logged in on this connection")
                    continue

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
    # Printing a message that the console cannot show would raise an error and end that connection.
    sys.stdout.reconfigure(errors="backslashreplace")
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
