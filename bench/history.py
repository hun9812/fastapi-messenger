"""Measure how long opening one conversation takes.

    python bench/history.py --messages 1000
    python bench/history.py --messages 50 --others 200000

--messages is the length of the conversation that gets opened and --others is
the number of messages between other people in the same table.
"""

import argparse
import random
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as messenger  # noqa: E402

PEOPLE = 200


def fill(messages: int, others: int) -> None:
    """Users 1 and 2 share one conversation, users 3 to PEOPLE talk among themselves."""
    rng = random.Random(0)
    pairs = [(1, 2) if i % 2 else (2, 1) for i in range(messages)]
    pairs += [tuple(rng.sample(range(3, PEOPLE + 1), 2)) for _ in range(others)]
    rng.shuffle(pairs)

    conn = sqlite3.connect(messenger.DB_PATH)
    with conn:
        conn.executemany(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?, '-', '-')",
            [(f"user{i}",) for i in range(2, PEOPLE + 1)],
        )
        conn.executemany(
            "INSERT INTO messages (sender_id, receiver_id, content, created_at) VALUES (?, ?, ?, ?)",
            [(sender, receiver, "안녕하세요, 회의 자료 보냅니다.", messenger.now_iso()) for sender, receiver in pairs],
        )
    conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--messages", type=int, default=1000)
    parser.add_argument("--others", type=int, default=0)
    parser.add_argument("--repeat", type=int, default=20)
    args = parser.parse_args()

    connections: list[sqlite3.Connection] = []
    statements: list[str] = []
    connect = sqlite3.connect

    def traced(*a, **kw) -> sqlite3.Connection:
        conn = connect(*a, **kw)
        conn.set_trace_callback(statements.append)
        connections.append(conn)
        return conn

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        messenger.DB_PATH = Path(folder) / "chat.db"
        messenger.UPLOAD_DIR = Path(folder) / "uploads"
        with TestClient(messenger.app) as client:
            client.post("/signup", data={"username": "user1", "password": "pass1234"})
            fill(args.messages, args.others)

            sqlite3.connect = traced
            assert len(client.get("/api/history/2").json()["messages"]) == args.messages
            sqlite3.connect = connect

            times = []
            for _ in range(args.repeat):
                start = time.perf_counter()
                client.get("/api/history/2")
                times.append((time.perf_counter() - start) * 1000)

    print(f"conversation {args.messages:,} / other messages {args.others:,}")
    print(f"SQL statements {len(statements):,} / connections {len(connections):,}")
    print(f"median {statistics.median(times):.1f} ms over {args.repeat} requests")
    connections.clear()


if __name__ == "__main__":
    main()
