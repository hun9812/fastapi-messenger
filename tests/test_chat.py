import threading
import time

import pytest

import app as messenger
from conftest import receive


def test_message_reaches_the_receiver_and_is_stored(alice, bob):
    with alice.connect() as from_alice, bob.connect() as to_bob:
        from_alice.send_json({"type": "chat", "receiver": bob.id, "content": "안녕하세요"})
        message = receive(to_bob)["message"]

    assert message["content"] == "안녕하세요"
    assert message["sender_name"] == "alice"
    assert message["receiver_name"] == "bob"
    assert alice.history(bob) == bob.history(alice) == [message]


def test_a_third_person_cannot_see_the_conversation(alice, bob, carol):
    with alice.connect() as from_alice:
        from_alice.send_json({"type": "chat", "receiver": bob.id, "content": "for bob only"})
        receive(from_alice)

    assert carol.history(alice) == []
    assert carol.history(bob) == []


def test_contacts_show_who_is_online(alice, bob):
    assert not alice.sees_online(bob)
    with bob.connect() as socket:
        receive(socket, "users")
        assert alice.sees_online(bob)


def test_every_open_tab_gets_the_message(alice, bob):
    with alice.connect() as from_alice, bob.connect() as first_tab, bob.connect() as second_tab:
        from_alice.send_json({"type": "chat", "receiver": bob.id, "content": "hello"})
        assert receive(first_tab)["message"]["content"] == "hello"
        assert receive(second_tab)["message"]["content"] == "hello"


def test_closing_one_tab_keeps_the_user_online(alice, bob):
    with bob.connect() as first_tab:
        receive(first_tab, "users")  # the first tab opened
        with bob.connect():
            receive(first_tab, "users")  # the second tab opened
        receive(first_tab, "users")  # the second tab closed
        assert alice.sees_online(bob)


def test_ollama_answers_in_its_own_conversation(alice, monkeypatch):
    monkeypatch.setattr(messenger, "call_ollama", lambda prompt: f"answer to {prompt}")
    with alice.connect() as socket:
        socket.send_json({"type": "chat", "receiver": "ollama", "content": "question"})
        assert receive(socket)["message"]["content"] == "question"
        assert receive(socket)["message"]["content"] == "answer to question"

    question, answer = alice.history("ollama")
    assert (question["sender_name"], question["receiver_name"], question["is_ai"]) == ("alice", "Ollama", False)
    assert (answer["sender_name"], answer["receiver_name"], answer["is_ai"]) == ("Ollama", "alice", True)


def test_a_slow_ollama_answer_does_not_hold_up_other_messages(alice, bob, monkeypatch):
    answer_now = threading.Event()

    def slow_model(prompt: str) -> str:
        answer_now.wait(timeout=5)
        return "late answer"

    monkeypatch.setattr(messenger, "call_ollama", slow_model)
    with alice.connect() as from_alice, bob.connect() as to_bob:
        from_alice.send_json({"type": "chat", "receiver": "ollama", "content": "question"})
        from_alice.send_json({"type": "chat", "receiver": bob.id, "content": "still there?"})
        assert receive(to_bob)["message"]["content"] == "still there?"
        assert [message["content"] for message in alice.history("ollama")] == ["question"]

        answer_now.set()
        contents = [receive(from_alice)["message"]["content"] for _ in range(3)]
        assert contents == ["question", "still there?", "late answer"]


def test_ollama_answers_in_the_order_of_the_questions(alice, monkeypatch):
    def model(prompt: str) -> str:
        time.sleep(0.2 if prompt == "long" else 0)
        return f"answer to {prompt}"

    monkeypatch.setattr(messenger, "call_ollama", model)
    with alice.connect() as socket:
        socket.send_json({"type": "chat", "receiver": "ollama", "content": "long"})
        socket.send_json({"type": "chat", "receiver": "ollama", "content": "short"})
        contents = [receive(socket)["message"]["content"] for _ in range(4)]
    assert contents == ["long", "short", "answer to long", "answer to short"]


def test_a_longer_history_does_not_need_more_queries(alice, bob, statements):
    def queries_for_history() -> int:
        statements.clear()
        alice.history(bob)
        return len(statements)

    messenger.insert_message(alice.id, bob.id, "first")
    short = queries_for_history()
    for i in range(30):
        messenger.insert_message(bob.id, alice.id, f"message {i}")
    assert queries_for_history() == short


def test_history_does_not_scan_every_message(alice, bob, statements):
    alice.history(bob)
    query = next(sql for sql in statements if "FROM messages" in sql)
    with messenger.db() as conn:
        plan = [row["detail"] for row in conn.execute("EXPLAIN QUERY PLAN " + query)]
    assert not any(step.startswith("SCAN m") for step in plan), plan


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        '{"type": "chat", "content": "no receiver"}',
        '{"type": "chat", "receiver": "nobody", "content": "hi"}',
        '{"type": "chat", "receiver": 99999999999999999999, "content": "hi"}',
        '{"type": "chat", "receiver": "ollama", "content": "\\ud83d"}',
        b"binary",
    ],
    ids=[
        "not JSON",
        "not an object",
        "no receiver",
        "unknown receiver",
        "receiver too large for SQLite",
        "half an emoji",
        "binary frame",
    ],
)
def test_a_broken_message_is_refused_without_closing_the_connection(alice, bob, raw):
    with alice.connect() as socket:
        send = socket.send_bytes if isinstance(raw, bytes) else socket.send_text
        send(raw)
        receive(socket, "error")
        socket.send_json({"type": "chat", "receiver": bob.id, "content": "still connected"})
        assert receive(socket)["message"]["content"] == "still connected"


def test_history_of_an_unknown_contact_is_not_found(alice):
    for contact in ("abc", "999", "99999999999999999999"):
        assert alice.get(f"/api/history/{contact}").status_code == 404
