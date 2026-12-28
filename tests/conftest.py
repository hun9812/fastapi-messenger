import sqlite3

import pytest
from fastapi.testclient import TestClient

import app as messenger


class User:
    """A signed-up user with its own login cookie. All users share one TestClient."""

    def __init__(self, client: TestClient, name: str) -> None:
        response = client.post(
            "/signup", data={"username": name, "password": "pass1234"}, follow_redirects=False
        )
        assert response.status_code == 303
        token = response.cookies[messenger.SESSION_COOKIE]
        client.cookies.clear()

        self.client = client
        self.headers = {"Cookie": f"{messenger.SESSION_COOKIE}={token}"}
        self.id = next(user["id"] for user in self.contacts() if user["is_self"])

    def get(self, url: str):
        return self.client.get(url, headers=self.headers, follow_redirects=False)

    def post(self, url: str, **kwargs):
        return self.client.post(url, headers=self.headers, follow_redirects=False, **kwargs)

    def contacts(self) -> list[dict]:
        return self.get("/api/users").json()["users"]

    def sees_online(self, other: "User") -> bool:
        return next(user["online"] for user in self.contacts() if user["id"] == other.id)

    def history(self, peer: "User | str") -> list[dict]:
        peer_id = peer if isinstance(peer, str) else peer.id
        return self.get(f"/api/history/{peer_id}").json()["messages"]

    def upload(self, receiver: "User", name: str, data: bytes):
        return self.post(f"/api/upload/{receiver.id}", files={"file": (name, data)})

    def connect(self):
        return self.client.websocket_connect("/ws", headers=self.headers)


def receive(socket, kind: str = "message") -> dict:
    """Return the next event of this kind and skip the others."""
    while True:
        event = socket.receive_json()
        if event["type"] == kind:
            return event


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(messenger, "DB_PATH", tmp_path / "chat.db")
    monkeypatch.setattr(messenger, "UPLOAD_DIR", tmp_path / "uploads")
    messenger.ollama_locks.clear()  # every test runs in its own event loop
    with TestClient(messenger.app) as client:
        yield client


@pytest.fixture
def alice(client) -> User:
    return User(client, "alice")


@pytest.fixture
def bob(client) -> User:
    return User(client, "bob")


@pytest.fixture
def carol(client) -> User:
    return User(client, "carol")


@pytest.fixture
def statements(monkeypatch) -> list[str]:
    """Collect every SQL statement that runs from here on."""
    seen: list[str] = []
    connect = sqlite3.connect

    def traced(*args, **kwargs) -> sqlite3.Connection:
        conn = connect(*args, **kwargs)
        conn.set_trace_callback(seen.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced)
    return seen
