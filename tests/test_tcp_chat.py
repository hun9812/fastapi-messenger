import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parent.parent / "tcp-chat" / "server.py"


class Client:
    def __init__(self, port: int) -> None:
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.lines = self.socket.makefile("r", encoding="utf-8")
        while self.read() != "READY":
            pass

    def read(self) -> str:
        return self.lines.readline().rstrip("\n")

    def ask(self, line: str) -> str:
        self.socket.sendall(f"{line}\n".encode())
        return self.read()

    def close(self) -> None:
        self.lines.close()
        self.socket.close()


@pytest.fixture
def port(tmp_path):
    """Run the server in an empty folder and return its port."""
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    env = os.environ | {"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}  # a system without UTF-8
    server = subprocess.Popen(
        [sys.executable, SERVER, str(port)], cwd=tmp_path, env=env, stdout=subprocess.DEVNULL
    )
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port)).close()
            break
        except ConnectionRefusedError:
            time.sleep(0.05)
    yield port
    server.terminate()
    server.wait()


def test_signup_login_and_chat(port):
    alice, dana = Client(port), Client(port)
    assert alice.ask("LOGIN|alice|alice123") == "OK|Login successful|Alice Alice"
    assert alice.read() == "INFO|Alice Alice joined the chat."

    assert dana.ask("SIGNUP|dana|secret-1|Dana") == "OK|Signup successful"
    assert dana.ask("LOGIN|dana|wrong") == "ERROR|Invalid password"
    assert dana.ask("LOGIN|dana|secret-1") == "OK|Login successful|Dana"
    assert alice.read() == "INFO|Dana joined the chat."

    assert alice.ask("MSG|안녕하세요") == "CHAT|Alice Alice|안녕하세요"
    assert dana.read() == "INFO|Dana joined the chat."
    assert dana.read() == "CHAT|Alice Alice|안녕하세요"
    alice.close()
    dana.close()


def test_a_second_login_does_not_leave_the_first_user_online(port):
    client = Client(port)
    client.ask("LOGIN|alice|alice123")
    client.read()
    assert client.ask("LOGIN|bob|bob123").startswith("ERROR|")
    client.close()

    time.sleep(0.2)
    again = Client(port)
    assert again.ask("LOGIN|alice|alice123").startswith("OK|")
    again.close()


def test_equal_passwords_get_different_hashes(port, tmp_path):
    client = Client(port)
    client.ask("SIGNUP|one|same-password|One")
    client.ask("SIGNUP|two|same-password|Two")
    client.close()

    conn = sqlite3.connect(tmp_path / "chat_users.db")
    hashes = [row[0] for row in conn.execute("SELECT password_hash_hex FROM users WHERE username IN ('one', 'two')")]
    conn.close()
    assert len(set(hashes)) == 2
