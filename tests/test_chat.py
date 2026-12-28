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
    def bob_is_online() -> bool:
        return next(user["online"] for user in alice.contacts() if user["id"] == bob.id)

    assert not bob_is_online()
    with bob.connect() as socket:
        receive(socket, "users")
        assert bob_is_online()


def test_ollama_answers_in_its_own_conversation(alice, monkeypatch):
    monkeypatch.setattr(messenger, "call_ollama", lambda prompt: f"answer to {prompt}")
    with alice.connect() as socket:
        socket.send_json({"type": "chat", "receiver": "ollama", "content": "question"})
        assert receive(socket)["message"]["content"] == "question"
        assert receive(socket)["message"]["content"] == "answer to question"

    question, answer = alice.history("ollama")
    assert (question["sender_name"], question["receiver_name"], question["is_ai"]) == ("alice", "Ollama", False)
    assert (answer["sender_name"], answer["receiver_name"], answer["is_ai"]) == ("Ollama", "alice", True)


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
