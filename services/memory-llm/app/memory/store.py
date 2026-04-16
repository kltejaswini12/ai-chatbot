import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://memory:memory@localhost:5432/memory")
_sqlite_path = Path(__file__).parent.parent / "memory.db"
_use_sqlite = False


def _is_sqlite_url(url: str) -> bool:
    return url.startswith("sqlite:") or url.startswith("sqlite3:")


def _sqlite_db_path(url: str) -> Path:
    if url.startswith("sqlite:"):
        path = url[len("sqlite:") :]
    elif url.startswith("sqlite3:"):
        path = url[len("sqlite3:") :]
    else:
        path = ""
    if path.startswith("///"):
        path = path[3:]
    if not path:
        return _sqlite_path
    return Path(path)


def _ensure_sqlite_fallback():
    global _use_sqlite, _sqlite_path
    if _is_sqlite_url(DATABASE_URL):
        _use_sqlite = True
        _sqlite_path = _sqlite_db_path(DATABASE_URL)
        return

    try:
        conn = psycopg2.connect(DATABASE_URL)
        conn.close()
    except Exception:
        _use_sqlite = True
        _sqlite_path = Path(__file__).parent.parent / "memory.db"


def _conn():
    if _use_sqlite:
        conn = sqlite3.connect(_sqlite_path)
        conn.row_factory = sqlite3.Row
        return conn
    return psycopg2.connect(DATABASE_URL)


def init_db():
    """Create tables if they don't exist."""
    _ensure_sqlite_fallback()
    conn = _conn()
    cur = conn.cursor()

    if _use_sqlite:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id          TEXT PRIMARY KEY,
                user_id     TEXT NOT NULL,
                role        TEXT NOT NULL,
                content     TEXT NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id          TEXT PRIMARY KEY,
                user_id     TEXT NOT NULL,
                text        TEXT NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE (user_id, text)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS edges (
                id              TEXT PRIMARY KEY,
                user_id         TEXT NOT NULL,
                source_fact_id  TEXT NOT NULL,
                target_fact_id  TEXT NOT NULL,
                relation        TEXT NOT NULL DEFAULT 'related_to',
                created_at      TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE (source_fact_id, target_fact_id)
            )
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_messages_user_id ON messages (user_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_facts_user_id ON facts (user_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_edges_user_id ON edges (user_id)")
    else:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id     TEXT NOT NULL,
                role        TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content     TEXT NOT NULL,
                created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id     TEXT NOT NULL,
                text        TEXT NOT NULL,
                created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (user_id, text)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS edges (
                id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id         TEXT NOT NULL,
                source_fact_id  UUID NOT NULL REFERENCES facts(id) ON DELETE CASCADE,
                target_fact_id  UUID NOT NULL REFERENCES facts(id) ON DELETE CASCADE,
                relation        TEXT NOT NULL DEFAULT 'related_to',
                created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (source_fact_id, target_fact_id)
            )
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_messages_user_id ON messages (user_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_facts_user_id ON facts (user_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_edges_user_id ON edges (user_id)")

    conn.commit()
    cur.close()
    conn.close()

    # Remove duplicate name facts left over from previous sessions
    _deduplicate_name_facts()


def _deduplicate_name_facts():
    """
    Keep only the most-recently-updated 'User name is …' fact per user.
    Runs once at startup to repair any existing duplicates in the DB.
    """
    try:
        conn = _conn()
        cur = conn.cursor()
        if _use_sqlite:
            # Delete older name facts, keep the newest one per user
            cur.execute(
                """
                DELETE FROM facts
                WHERE text LIKE 'User name is %'
                  AND id NOT IN (
                      SELECT id FROM facts
                      WHERE text LIKE 'User name is %'
                      GROUP BY user_id
                      HAVING id = MAX(id)
                  )
                """
            )
        else:
            cur.execute(
                """
                DELETE FROM facts
                WHERE text LIKE 'User name is %%'
                  AND id NOT IN (
                      SELECT DISTINCT ON (user_id) id
                      FROM facts
                      WHERE text LIKE 'User name is %%'
                      ORDER BY user_id, updated_at DESC
                  )
                """
            )
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"Could not deduplicate name facts: {e}")


def store_message(user_id: str, role: str, content: str):
    conn = _conn()
    cur = conn.cursor()
    if _use_sqlite:
        cur.execute(
            "INSERT INTO messages (id, user_id, role, content) VALUES (?, ?, ?, ?)",
            (str(uuid.uuid4()), user_id, role, content),
        )
    else:
        cur.execute(
            "INSERT INTO messages (user_id, role, content) VALUES (%s, %s, %s)",
            (user_id, role, content),
        )
    conn.commit()
    cur.close()
    conn.close()


def get_recent_messages(user_id: str, limit: int = 20) -> list:
    conn = _conn()
    if _use_sqlite:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT * FROM (
                SELECT * FROM messages WHERE user_id = ? ORDER BY created_at DESC LIMIT ?
            ) sub ORDER BY created_at ASC
            """,
            (user_id, limit),
        )
        rows = [dict(row) for row in cur.fetchall()]
    else:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT * FROM (
                SELECT * FROM messages WHERE user_id = %s ORDER BY created_at DESC LIMIT %s
            ) sub ORDER BY created_at ASC
            """,
            (user_id, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
    cur.close()
    conn.close()
    return rows


def get_all_facts(user_id: str) -> list:
    conn = _conn()
    if _use_sqlite:
        cur = conn.cursor()
        cur.execute("SELECT * FROM facts WHERE user_id = ? ORDER BY created_at", (user_id,))
        rows = [dict(row) for row in cur.fetchall()]
    else:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM facts WHERE user_id = %s ORDER BY created_at", (user_id,))
        rows = [dict(r) for r in cur.fetchall()]
    cur.close()
    conn.close()
    return rows


def get_all_edges(user_id: str) -> list:
    conn = _conn()
    if _use_sqlite:
        cur = conn.cursor()
        cur.execute("SELECT * FROM edges WHERE user_id = ? ORDER BY created_at", (user_id,))
        rows = [dict(row) for row in cur.fetchall()]
    else:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM edges WHERE user_id = %s ORDER BY created_at", (user_id,))
        rows = [dict(r) for r in cur.fetchall()]
    cur.close()
    conn.close()
    return rows


def upsert_fact(user_id: str, text: str) -> dict:
    conn = _conn()
    if _use_sqlite:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO facts (id, user_id, text)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, text)
            DO UPDATE SET updated_at = datetime('now')
            RETURNING *
            """,
            (str(uuid.uuid4()), user_id, text),
        )
        row = dict(cur.fetchone())
    else:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            INSERT INTO facts (user_id, text)
            VALUES (%s, %s)
            ON CONFLICT (user_id, text)
            DO UPDATE SET updated_at = NOW()
            RETURNING *
            """,
            (user_id, text),
        )
        row = dict(cur.fetchone())
    conn.commit()
    cur.close()
    conn.close()
    return row


def get_user_name(user_id: str) -> str | None:
    conn = _conn()
    cur = conn.cursor()
    if _use_sqlite:
        cur.execute(
            "SELECT text FROM facts WHERE user_id = ? AND text LIKE 'User name is %' ORDER BY created_at DESC LIMIT 1",
            (user_id,),
        )
    else:
        cur.execute(
            "SELECT text FROM facts WHERE user_id = %s AND text LIKE 'User name is %' ORDER BY created_at DESC LIMIT 1",
            (user_id,),
        )
    result = cur.fetchone()
    cur.close()
    conn.close()
    if result:
        text = result[0]
        return text.removeprefix("User name is ")
    return None


def set_user_name(user_id: str, name: str) -> dict:
    """
    Store the user's name as the single canonical name fact.
    Deletes ALL previous 'User name is …' facts first so duplicates
    (including case variants like 'alex' vs 'Alex') never accumulate.
    """
    normalized = name.strip().title()          # "chaithra" → "Chaithra"
    fact_text = f"User name is {normalized}"

    # Remove every old name fact for this user before writing the new one
    conn = _conn()
    cur = conn.cursor()
    try:
        if _use_sqlite:
            cur.execute(
                "DELETE FROM facts WHERE user_id = ? AND text LIKE 'User name is %'",
                (user_id,),
            )
        else:
            cur.execute(
                "DELETE FROM facts WHERE user_id = %s AND text LIKE 'User name is %%'",
                (user_id,),
            )
        conn.commit()
    finally:
        cur.close()
        conn.close()

    return upsert_fact(user_id, fact_text)


def create_edge(user_id: str, source_id: str, target_id: str, relation: str = "related_to"):
    if source_id == target_id:
        return
    conn = _conn()
    cur = conn.cursor()
    if _use_sqlite:
        cur.execute(
            """
            INSERT OR IGNORE INTO edges (id, user_id, source_fact_id, target_fact_id, relation)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(uuid.uuid4()), user_id, source_id, target_id, relation),
        )
    else:
        cur.execute(
            """
            INSERT INTO edges (user_id, source_fact_id, target_fact_id, relation)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (source_fact_id, target_fact_id) DO NOTHING
            """,
            (user_id, source_id, target_id, relation),
        )
    conn.commit()
    cur.close()
    conn.close()
