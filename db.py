import sqlite3
import threading
from typing import List, Dict

_lock = threading.Lock()
_conn = None


def get_conn(path='conversations.db'):
    global _conn
    if _conn is None:
        # allow access from multiple threads for this PoC
        _conn = sqlite3.connect(path, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
    return _conn


def init_db(path='conversations.db'):
    conn = get_conn(path)
    with _lock:
        cur = conn.cursor()
        cur.execute(
            '''
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                text TEXT,
                language TEXT,
                ts TEXT
            )
            '''
        )
        conn.commit()


def save_message(session_id: str, role: str, text: str, language: str, ts: str):
    conn = get_conn()
    with _lock:
        conn.execute('INSERT INTO messages (session_id, role, text, language, ts) VALUES (?,?,?,?,?)',
                     (session_id, role, text, language, ts))
        conn.commit()


def get_messages(session_id: str, limit: int = 100) -> List[Dict]:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute('SELECT session_id, role, text, language, ts FROM messages WHERE session_id=? ORDER BY id ASC LIMIT ?',
                (session_id, limit))
    rows = cur.fetchall()
    return [dict(r) for r in rows]
