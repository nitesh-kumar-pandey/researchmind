import pytest

import db


@pytest.fixture(autouse=True)
def isolated_db(test_environment, monkeypatch):
    db_path = str(test_environment / "db-isolation.db")
    monkeypatch.setattr(db, "DB_PATH", db_path)
    db.init_db()
    yield


def test_password_hashing_and_history_isolation():
    alice = db.create_user("Alice", "alice@example.com", "password1")
    bob = db.create_user("Bob", "bob@example.com", "password2")

    db.save_history_entry(alice["id"], "Quantum computing", 8.0, 1, {"topic": "Quantum computing"})
    db.save_history_entry(bob["id"], "Fusion energy", 7.5, 0, {"topic": "Fusion energy"})

    authenticated = db.authenticate_user("ALICE@example.com", "password1")
    assert authenticated["id"] == alice["id"]

    alice_history = db.get_history_for_user(alice["id"])
    bob_history = db.get_history_for_user(bob["id"])

    assert [entry["topic"] for entry in alice_history] == ["Quantum computing"]
    assert [entry["topic"] for entry in bob_history] == ["Fusion energy"]

    db.delete_history_entry(alice_history[0]["id"], bob["id"])
    assert len(db.get_history_for_user(alice["id"])) == 1


def test_invalid_credentials_are_rejected():
    db.create_user("User", "user@example.com", "password1")

    with pytest.raises(db.InvalidCredentialsError):
        db.authenticate_user("user@example.com", "wrong-password")
