"""SQLite storage. One file, one writer at a time."""
import sqlite3
import threading

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, name TEXT NOT NULL,
  sha TEXT NOT NULL, size INTEGER NOT NULL, pages INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
  error TEXT NOT NULL DEFAULT '', flags TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, UNIQUE(user_id, sha));
CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES docs ON DELETE CASCADE, user_id INTEGER NOT NULL,
  page INTEGER NOT NULL, text TEXT NOT NULL, lines TEXT NOT NULL, vec BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS chunks_user ON chunks(user_id);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id);
-- Mn and Mc keep Hindi vowel signs inside words; the default would cut words at every matra.
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(text, content='chunks', content_rowid='id', tokenize="unicode61 categories 'L* N* Co Mn Mc'");
CREATE TRIGGER IF NOT EXISTS chunks_add AFTER INSERT ON chunks BEGIN INSERT INTO words(rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS chunks_del AFTER DELETE ON chunks BEGIN INSERT INTO words(words, rowid, text) VALUES ('delete', old.id, old.text); END;
CREATE TABLE IF NOT EXISTS asks(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, question TEXT NOT NULL,
  answer TEXT NOT NULL, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS asks_user ON asks(user_id, created);
CREATE TABLE IF NOT EXISTS usage(user_id INTEGER NOT NULL, day TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(user_id, day));
"""
_local, _write = threading.local(), threading.Lock()


def conn() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        c = _local.c = sqlite3.connect(config.DATA_DIR / "panna.db", timeout=20, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA synchronous=NORMAL")
    return c


def init() -> None:
    conn().executescript(SCHEMA)


def all(sql: str, *args) -> list[sqlite3.Row]:
    return conn().execute(sql, args).fetchall()


def one(sql: str, *args) -> sqlite3.Row | None:
    return conn().execute(sql, args).fetchone()


def run(sql: str, *args) -> int:
    with _write:
        return conn().execute(sql, args).rowcount


def many(sql: str, rows: list) -> None:
    with _write:
        c = conn()
        c.execute("BEGIN")
        try:
            c.executemany(sql, rows)
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
