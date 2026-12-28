import sqlite3

import pytest
from starlette.websockets import WebSocketDisconnect

import app as messenger


def test_signup_logs_in_and_stores_only_a_hash(alice):
    assert "alice" in alice.get("/messenger").text

    conn = sqlite3.connect(messenger.DB_PATH)
    (stored,) = conn.execute("SELECT password_hash FROM users").fetchone()
    conn.close()
    assert stored.startswith("pbkdf2_sha256$")
    assert "pass1234" not in stored


def test_a_username_can_be_used_once(client, alice):
    response = client.post("/signup", data={"username": "alice", "password": "other-password"})
    assert "already taken" in response.text


def test_login_checks_the_password(client, alice):
    wrong = client.post("/login", data={"username": "alice", "password": "wrong"}, follow_redirects=False)
    assert wrong.status_code == 200
    assert "Invalid username or password" in wrong.text

    right = client.post("/login", data={"username": "alice", "password": "pass1234"}, follow_redirects=False)
    assert right.status_code == 303
    assert right.headers["location"] == "/messenger"


def test_nothing_is_readable_without_a_login(client):
    assert client.get("/messenger", follow_redirects=False).headers["location"] == "/login"
    for url in ("/api/users", "/api/history/ollama", "/api/weather", "/download/1"):
        assert client.get(url).status_code == 401, url
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws"):
            pass


def test_logout_ends_the_login(alice):
    alice.post("/logout")
    assert alice.get("/api/users").status_code == 401
