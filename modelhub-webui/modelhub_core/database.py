"""SQLite metadata store. Model weight files are never copied or modified here."""
from __future__ import annotations
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def connection(self):
        db = self.connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _migrate(self):
        with self.connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = db.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
            if row is None:
                db.execute("INSERT INTO schema_version(version) VALUES (0)")
                version = 0
            else:
                version = int(row["version"])
            if version < 1:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS model_metadata (
                        model_id TEXT PRIMARY KEY, payload TEXT NOT NULL, imported_at TEXT DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE IF NOT EXISTS engine_metadata (
                        engine_id TEXT PRIMARY KEY, payload TEXT NOT NULL, imported_at TEXT DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE IF NOT EXISTS chat_sessions (
                        session_id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE IF NOT EXISTS chat_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
                        position INTEGER NOT NULL, payload TEXT NOT NULL,
                        UNIQUE(session_id, position)
                    );
                    CREATE TABLE IF NOT EXISTS migration_log (
                        source TEXT PRIMARY KEY, imported_at TEXT DEFAULT CURRENT_TIMESTAMP, item_count INTEGER NOT NULL
                    );
                """)
                db.execute("UPDATE schema_version SET version=1")
            db.commit()

    def import_legacy_json(self, models_file: Path, engines_file: Path, chats_file: Path) -> dict[str, int]:
        """Idempotently import metadata snapshots. Source JSON files are read-only."""
        counts = {"models":  0, "engines": 0, "sessions": 0}
        sources = [(models_file, "models", "models", "model_metadata", "model_id"),
                   (engines_file, "engines", "engines", "engine_metadata", "engine_id")]
        with self.connection() as db:
            for path, source, key, table, id_col in sources:
                if not path.exists() or db.execute("SELECT 1 FROM migration_log WHERE source=?", (source,)).fetchone():
                    continue
                raw = json.loads(path.read_text(encoding="utf-8"))
                items = raw.get(key, []) if isinstance(raw, dict) else []
                for item in items:
                    identity = str(item.get("id", "")).strip()
                    if identity:
                        db.execute(f"INSERT OR IGNORE INTO {table}({id_col},payload) VALUES (?,?)",
                                   (identity, json.dumps(item, ensure_ascii=False)))
                db.execute("INSERT INTO migration_log(source,item_count) VALUES (?,?)", (source, len(items)))
                counts[source] = len(items)
            if chats_file.exists() and not db.execute("SELECT 1 FROM migration_log WHERE source='chats'").fetchone():
                raw = json.loads(chats_file.read_text(encoding="utf-8"))
                sessions = raw.get("sessions", []) if isinstance(raw, dict) else []
                for session in sessions:
                    sid = str(session.get("id", "")).strip()
                    if not sid: continue
                    db.execute("INSERT OR IGNORE INTO chat_sessions(session_id,name) VALUES (?,?)",
                               (sid, str(session.get("name", "会话"))[:80]))
                    for pos, message in enumerate(session.get("msgs", [])[-400:]):
                        db.execute("INSERT OR IGNORE INTO chat_messages(session_id,position,payload) VALUES (?,?,?)",
                                   (sid, pos, json.dumps(message, ensure_ascii=False)))
                db.execute("INSERT INTO migration_log(source,item_count) VALUES ('chats',?)", (len(sessions),))
                counts["sessions"] = len(sessions)
            db.commit()
        return counts

    def sessions(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT session_id,name FROM chat_sessions ORDER BY rowid").fetchall()
            result = []
            for row in rows:
                messages = db.execute("SELECT payload FROM chat_messages WHERE session_id=? ORDER BY position",
                                      (row["session_id"],)).fetchall()
                result.append({"id": row["session_id"], "name": row["name"],
                               "msgs": [json.loads(x["payload"]) for x in messages]})
            return result

    def mutate_sessions(self, payload: dict[str, Any]) -> dict[str, Any]:
        import time
        op, sid = payload.get("op"), str(payload.get("id", ""))
        with self.connect() as db:
            if op == "new":
                sid = "s" + str(int(time.time() * 1000))
                count = db.execute("SELECT COUNT(*) FROM chat_sessions").fetchone()[0]
                db.execute("INSERT INTO chat_sessions(session_id,name) VALUES (?,?)", (sid, f"会话 {count+1}"))
            elif op == "delete":
                db.execute("DELETE FROM chat_sessions WHERE session_id=?", (sid,))
                if not db.execute("SELECT 1 FROM chat_sessions LIMIT 1").fetchone():
                    db.execute("INSERT INTO chat_sessions(session_id,name) VALUES ('s0','会话 1')")
            elif op == "rename":
                db.execute("UPDATE chat_sessions SET name=? WHERE session_id=?", (str(payload.get("name","会话"))[:80],sid))
            elif op == "clear":
                db.execute("DELETE FROM chat_messages WHERE session_id=?", (sid,))
            elif op == "append":
                msgs = db.execute("SELECT COALESCE(MAX(position),-1)+1 FROM chat_messages WHERE session_id=?", (sid,)).fetchone()[0]
                db.execute("INSERT INTO chat_messages(session_id,position,payload) VALUES (?,?,?)",
                           (sid, msgs, json.dumps(payload.get("msg",{}),ensure_ascii=False)))
                db.execute("DELETE FROM chat_messages WHERE session_id=? AND position < ?",
                           (sid, max(0, msgs-399)))
            elif op in ("edit", "del"):
                idx = int(payload.get("idx", -1))
                rows = db.execute("SELECT id,payload FROM chat_messages WHERE session_id=? ORDER BY position", (sid,)).fetchall()
                if 0 <= idx < len(rows):
                    if op == "del": db.execute("DELETE FROM chat_messages WHERE id=?", (rows[idx]["id"],))
                    else:
                        msg = json.loads(rows[idx]["payload"]); msg["content"] = str(payload.get("content",""))[:20000]
                        db.execute("UPDATE chat_messages SET payload=? WHERE id=?", (json.dumps(msg,ensure_ascii=False),rows[idx]["id"]))
                    remaining = db.execute("SELECT id FROM chat_messages WHERE session_id=? ORDER BY position", (sid,)).fetchall()
                    for pos, row in enumerate(remaining):
                        db.execute("UPDATE chat_messages SET position=? WHERE id=?", (pos,row["id"]))
            db.commit()
        return {"ok": True, "sessions": self.sessions()}
