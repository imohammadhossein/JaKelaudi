"""SQLite storage. Every call is made from the event loop thread."""
import json
import os
import sqlite3
import time

from .config import DATA

_path = DATA / "app.db"
con = sqlite3.connect(_path, check_same_thread=False, isolation_level=None)
os.chmod(_path, 0o600)
con.row_factory = sqlite3.Row
con.executescript("""
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE NOT NULL, pw TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL, cap_5h REAL NOT NULL DEFAULT 20, cap_7d REAL NOT NULL DEFAULT 20, created REAL NOT NULL,
  display TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS logins(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS keys(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, pub TEXT NOT NULL,
  comment TEXT NOT NULL, fingerprint TEXT NOT NULL, created REAL NOT NULL, UNIQUE(user_id, pub));
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
  kind TEXT NOT NULL DEFAULT 'code', title TEXT NOT NULL, cwd TEXT, model TEXT, mode TEXT NOT NULL DEFAULT 'default',
  claude_id TEXT, status TEXT NOT NULL DEFAULT 'idle', cost REAL NOT NULL DEFAULT 0,
  created REAL NOT NULL, updated REAL NOT NULL, used_model TEXT, counted TEXT);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions ON DELETE CASCADE,
  type TEXT NOT NULL, data TEXT NOT NULL, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS files(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, session_id TEXT,
  name TEXT NOT NULL, kind TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, path TEXT NOT NULL, created REAL NOT NULL);
-- No foreign keys below: what was used stays used after a session or account is gone.
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, session_id TEXT, turn TEXT NOT NULL, model TEXT NOT NULL,
  source TEXT NOT NULL, input INTEGER NOT NULL, output INTEGER NOT NULL, cache_read INTEGER NOT NULL,
  cache_write INTEGER NOT NULL, cost REAL NOT NULL, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS usage_user ON usage(user_id, ts);
CREATE TABLE IF NOT EXISTS charges(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, turn TEXT NOT NULL, win TEXT NOT NULL,
  pct REAL NOT NULL, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS charges_user ON charges(user_id, win, ts);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- The SSH host keys each account has trusted, one per server and port.
CREATE TABLE IF NOT EXISTS host_keys(
  user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, host TEXT NOT NULL, port INTEGER NOT NULL,
  key TEXT NOT NULL, added REAL NOT NULL, PRIMARY KEY(user_id, host, port));
DROP TABLE IF EXISTS links;
""")

# Columns added after the first version.
for _table, _column, _type in (("users", "display", "TEXT NOT NULL DEFAULT ''"), ("users", "active", "INTEGER NOT NULL DEFAULT 1"),
                               ("sessions", "used_model", "TEXT"), ("sessions", "counted", "TEXT"),
                               ("sessions", "lang", "TEXT NOT NULL DEFAULT ''"),
                               ("sessions", "remote", "TEXT NOT NULL DEFAULT ''"),
                               ("sessions", "tools_off", "TEXT NOT NULL DEFAULT ''")):  # tool groups switched off (tools.py)
    if _column not in {r["name"] for r in con.execute(f"PRAGMA table_info({_table})")}:
        con.execute(f"ALTER TABLE {_table} ADD COLUMN {_column} {_type}")
# The helper is set on the server now (config.py), not in Settings.
con.execute("DELETE FROM settings WHERE key IN ('helper_provider', 'helper_claude_model', 'openrouter_endpoint', 'openrouter_key', 'openrouter_model')")


def one(sql, *args):
    row = con.execute(sql, args).fetchone()
    return dict(row) if row else None


def all(sql, *args):  # noqa: A001
    return [dict(r) for r in con.execute(sql, args).fetchall()]


def run(sql, *args):
    return con.execute(sql, args)


DEFAULTS = {
    "code_model": "auto",  # for new coding sessions: "auto" or a model
    "chat_model": "auto",  # for new chats
}


def setting(key):
    row = one("SELECT value FROM settings WHERE key=?", key)
    return json.loads(row["value"]) if row else DEFAULTS.get(key)


def set_setting(key, value):
    run("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, json.dumps(value))


def message(row):
    return {"id": row["id"], "type": row["type"], "ts": row["ts"], **json.loads(row["data"])}


def add_message(session_id, type_, data):
    now = time.time()
    cur = run("INSERT INTO messages(session_id,type,data,ts) VALUES(?,?,?,?)", session_id, type_, json.dumps(data), now)
    run("UPDATE sessions SET updated=? WHERE id=?", now, session_id)
    return {"id": cur.lastrowid, "type": type_, "ts": now, **data}


def patch_message(message_id, **changes):
    row = one("SELECT * FROM messages WHERE id=?", message_id)
    if not row:
        return None
    data = {**json.loads(row["data"]), **changes}
    run("UPDATE messages SET data=? WHERE id=?", json.dumps(data), message_id)
    return {"id": row["id"], "type": row["type"], "ts": row["ts"], **data}


def messages(session_id):
    return [message(r) for r in all("SELECT * FROM messages WHERE session_id=? ORDER BY id", session_id)]
