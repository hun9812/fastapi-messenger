import importlib.util
import sqlite3

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app as messenger
from conftest import receive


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


def test_a_login_survives_a_restart(alice):
    # A second copy of the module has the same database but none of the memory.
    spec = importlib.util.spec_from_file_location("restarted", messenger.__file__)
    restarted = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(restarted)
    restarted.DB_PATH = messenger.DB_PATH
    restarted.UPLOAD_DIR = messenger.UPLOAD_DIR

    with TestClient(restarted.app) as client:
        assert client.get("/api/users", headers=alice.headers).status_code == 200


def test_an_old_login_expires(alice):
    with messenger.db() as conn:
        conn.execute("UPDATE sessions SET expires_at = '2026-01-01T00:00:00+00:00'")
    assert alice.get("/api/users").status_code == 401


def test_the_database_does_not_contain_the_login_token(alice):
    token = alice.headers["Cookie"].split("=", 1)[1]
    with messenger.db() as conn:
        (stored,) = conn.execute("SELECT token_hash FROM sessions").fetchone()
    assert stored == messenger.hash_token(token) != token


def test_logout_closes_the_tabs_of_that_login_only(client, alice):
    response = client.post("/login", data={"username": "alice", "password": "pass1234"}, follow_redirects=False)
    other_login = {"Cookie": f"{messenger.SESSION_COOKIE}={response.cookies[messenger.SESSION_COOKIE]}"}
    client.cookies.clear()

    with client.websocket_connect("/ws", headers=other_login) as other_device:
        with alice.connect() as tab:
            receive(tab, "users")
            alice.post("/logout")
            with pytest.raises(WebSocketDisconnect) as closed:
                receive(tab)
        assert closed.value.code == 1008

        other_device.send_json({"type": "chat", "receiver": "nobody", "content": "still open"})
        receive(other_device, "error")
    assert client.get("/api/users", headers=other_login).status_code == 200
