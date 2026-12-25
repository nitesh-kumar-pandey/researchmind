"""
Lightweight per-user authentication + private history storage, backed by SQLite.

This is intentionally simple (single-file SQLite, bcrypt password hashing) —
enough for a small team or internal tool. Swap DB_PATH for a real Postgres/MySQL
connection string plus a proper driver if you outgrow it; the function signatures
below are the only thing app.py depends on, so that swap doesn't touch the UI.

Isolation guarantee: every history read/write is scoped by user_id at the SQL
level (WHERE user_id = ?), so one user can never see another user's rows.
"""

import json
import logging
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

import bcrypt

logger = logging.getLogger("research_pipeline.db")

DB_PATH = os.getenv("RESEARCH_DB_PATH", "research_mind.db")

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# SQLite connections aren't thread-safe to share, so open one per call and
# serialize writes with a lock.
_lock = threading.Lock()


class EmailTakenError(Exception):
    pass


class InvalidCredentialsError(Exception):
    pass


@contextmanager
def _connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Create tables if they don't exist yet, and migrate older DBs in place."""
    with _lock, _connect() as conn:
        # Email is the unique login identifier (two people can share a username,
        # they can't share an email). Username is a display name only.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                email TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                topic TEXT NOT NULL,
                score REAL,
                revisions INTEGER,
                created_at TEXT NOT NULL,
                state_json TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_history_user ON history (user_id)")

        # Migration path for DBs created before the email column existed.
        existing_columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
        if "email" not in existing_columns:
            conn.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
            # Backfill placeholder emails so old rows don't collide on the unique index.
            for row in conn.execute("SELECT id, username FROM users WHERE email = ''"):
                conn.execute(
                    "UPDATE users SET email = ? WHERE id = ?",
                    (f"{row['username']}@legacy.local", row["id"]),
                )

        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users (email)")


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_user(username: str, email: str, password: str) -> dict:
    """Register a new user. Email must be unique; username is just a display name."""
    username = username.strip()
    email = email.strip().lower()

    if len(username) < 2:
        raise ValueError("Please enter a name (at least 2 characters).")
    if not EMAIL_PATTERN.match(email):
        raise ValueError("Please enter a valid email address.")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters.")

    with _lock, _connect() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()
        if existing:
            raise EmailTakenError(f"An account with '{email}' already exists.")

        cursor = conn.execute(
            "INSERT INTO users (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (username, email, _hash_password(password), datetime.now(timezone.utc).isoformat()),
        )
        logger.info("Created new user: %s <%s>", username, email)
        return {"id": cursor.lastrowid, "username": username, "email": email}


def authenticate_user(email: str, password: str) -> dict:
    """Verify credentials by email. Raises InvalidCredentialsError if they don't match."""
    email = email.strip().lower()

    with _lock, _connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()

    if row is None or not _verify_password(password, row["password_hash"]):
        raise InvalidCredentialsError("Invalid email or password.")

    return {"id": row["id"], "username": row["username"], "email": row["email"]}


def save_history_entry(user_id: int, topic: str, score, revisions: int, state: dict) -> None:
    """Persist one completed research run, scoped to a single user."""
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO history (user_id, topic, score, revisions, created_at, state_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                user_id,
                topic,
                score,
                revisions,
                datetime.now(timezone.utc).isoformat(),
                json.dumps(state),
            ),
        )


def get_history_for_user(user_id: int, limit: int = 50) -> list[dict]:
    """Return this user's past runs only, most recent first."""
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM history WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()

    entries = []
    for row in rows:
        entries.append({
            "id": row["id"],
            "topic": row["topic"],
            "score": row["score"],
            "revisions": row["revisions"],
            "created_at": row["created_at"],
            "state": json.loads(row["state_json"]),
        })
    return entries


def delete_history_entry(entry_id: int, user_id: int) -> None:
    """Delete a single entry — the user_id filter prevents deleting someone else's row."""
    with _lock, _connect() as conn:
        conn.execute(
            "DELETE FROM history WHERE id = ? AND user_id = ?", (entry_id, user_id)
        )


def clear_history_for_user(user_id: int) -> None:
    with _lock, _connect() as conn:
        conn.execute("DELETE FROM history WHERE user_id = ?", (user_id,))