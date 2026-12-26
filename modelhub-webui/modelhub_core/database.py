"""SQLite metadata store. Model weight files are never copied or modified here."""
from __future__ import annotations
import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 3

class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=20000")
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
            if version > SCHEMA_VERSION:
                raise RuntimeError(f"Database schema {version} is newer than this ModelHub build ({SCHEMA_VERSION})")
            if version < 1:
                statements = [
                    """CREATE TABLE IF NOT EXISTS model_metadata (
                        model_id TEXT PRIMARY KEY, payload TEXT NOT NULL, imported_at TEXT DEFAULT CURRENT_TIMESTAMP
                    )""",
                    """CREATE TABLE IF NOT EXISTS engine_metadata (
                        engine_id TEXT PRIMARY KEY, payload TEXT NOT NULL, imported_at TEXT DEFAULT CURRENT_TIMESTAMP
                    )""",
                    """CREATE TABLE IF NOT EXISTS chat_sessions (
                        session_id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
                    )""",
                    """CREATE TABLE IF NOT EXISTS chat_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
                        position INTEGER NOT NULL, payload TEXT NOT NULL,
                        UNIQUE(session_id, position)
                    )""",
                    """CREATE TABLE IF NOT EXISTS migration_log (
                        source TEXT PRIMARY KEY, imported_at TEXT DEFAULT CURRENT_TIMESTAMP, item_count INTEGER NOT NULL
                    )""",
                ]
                for statement in statements:
                    db.execute(statement)
                db.execute("UPDATE schema_version SET version=1")
                version = 1
            if version < 2:
                db.execute("CREATE INDEX IF NOT EXISTS idx_chat_messages_session_position ON chat_messages(session_id,position)")
                db.execute("CREATE INDEX IF NOT EXISTS idx_model_metadata_imported ON model_metadata(imported_at)")
                db.execute("UPDATE schema_version SET version=2")
            if version < 3:
                db.execute("""CREATE TABLE IF NOT EXISTS app_state (
                    state_key TEXT PRIMARY KEY, payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )""")
                db.execute("UPDATE schema_version SET version=3")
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

    def get_json(self, key: str, default: Any = None) -> Any:
        with self.connection() as db:
            row = db.execute("SELECT payload FROM app_state WHERE state_key=?", (key,)).fetchone()
            return json.loads(row["payload"]) if row else default

    def set_json(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        with self.connection() as db:
            db.execute("""INSERT INTO app_state(state_key,payload,updated_at) VALUES (?,?,CURRENT_TIMESTAMP)
                ON CONFLICT(state_key) DO UPDATE SET payload=excluded.payload,updated_at=CURRENT_TIMESTAMP""", (key,payload))

    def import_legacy_state(self, files: dict[str, Path]) -> dict[str, int]:
        counts = {}
        with self.connection() as db:
            for key, path in files.items():
                source = "state:" + key
                if not path.exists() or db.execute("SELECT 1 FROM migration_log WHERE source=?", (source,)).fetchone():
                    counts[key] = 0
                    continue
                value = json.loads(path.read_text(encoding="utf-8"))
                db.execute("INSERT OR IGNORE INTO app_state(state_key,payload) VALUES (?,?)",
                           (key,json.dumps(value,ensure_ascii=False)))
                db.execute("INSERT INTO migration_log(source,item_count) VALUES (?,1)", (source,))
                counts[key] = 1
            db.commit()
        return counts

    _METADATA_TABLES = {"models": ("model_metadata", "model_id"),
                        "engines": ("engine_metadata", "engine_id")}

    @classmethod
    def _metadata_table(cls, kind: str) -> tuple[str, str]:
        if kind not in cls._METADATA_TABLES:
            raise ValueError("Unsupported metadata collection")
        return cls._METADATA_TABLES[kind]

    @staticmethod
    def _metadata_identity(item: Any) -> str:
        if not isinstance(item, dict):
            raise ValueError("Metadata item must be an object")
        identity = str(item.get("id", "")).strip()
        if not identity:
            raise ValueError("Metadata item requires a non-empty id")
        return identity

    def metadata(self, kind: str) -> list[dict[str, Any]]:
        table, _ = self._metadata_table(kind)
        with self.connection() as conn:
            rows = conn.execute(f"SELECT payload FROM {table} ORDER BY rowid").fetchall()
            return [json.loads(row["payload"]) for row in rows]

    def has_migration(self, source: str) -> bool:
        """True once a legacy source was imported, even if its table is now empty.

        This distinguishes "never migrated, JSON is still the seed" from
        "migrated and the user deleted everything, DB empty is the truth".
        """
        with self.connection() as conn:
            return conn.execute("SELECT 1 FROM migration_log WHERE source=?",
                                (source,)).fetchone() is not None

    def record_migration(self, source: str, item_count: int = 0) -> None:
        with self.connection() as conn:
            conn.execute("INSERT OR IGNORE INTO migration_log(source,item_count) VALUES (?,?)",
                         (source, int(item_count)))
            conn.commit()

    def replace_metadata(self, kind: str, items: list[dict[str, Any]]) -> int:
        """Atomically replace a whole metadata collection, preserving order."""
        table, id_col = self._metadata_table(kind)
        prepared = [(self._metadata_identity(item), json.dumps(item, ensure_ascii=False))
                    for item in items]
        if len({identity for identity, _ in prepared}) != len(prepared):
            raise ValueError("Duplicate metadata id")
        with self.connection() as conn:
            conn.execute(f"DELETE FROM {table}")
            conn.executemany(
                f"INSERT INTO {table}({id_col},payload) VALUES (?,?)", prepared)
            conn.commit()
        return len(prepared)

    def upsert_metadata(self, kind: str, item: dict[str, Any]) -> None:
        table, id_col = self._metadata_table(kind)
        identity = self._metadata_identity(item)
        with self.connection() as conn:
            conn.execute(
                f"""INSERT INTO {table}({id_col},payload) VALUES (?,?)
                    ON CONFLICT({id_col}) DO UPDATE SET payload=excluded.payload,
                    imported_at=CURRENT_TIMESTAMP""",
                (identity, json.dumps(item, ensure_ascii=False)))
            conn.commit()

    def delete_metadata(self, kind: str, item_id: str) -> bool:
        table, id_col = self._metadata_table(kind)
        with self.connection() as conn:
            cursor = conn.execute(f"DELETE FROM {table} WHERE {id_col}=?",
                                  (str(item_id),))
            conn.commit()
            return cursor.rowcount > 0

    def sessions(self) -> list[dict[str, Any]]:
        with self.connection() as db:
            rows = db.execute("SELECT session_id,name FROM chat_sessions ORDER BY rowid").fetchall()
            result = []
            for row in rows:
                messages = db.execute("SELECT payload FROM chat_messages WHERE session_id=? ORDER BY position",
                                      (row["session_id"],)).fetchall()
                result.append({"id": row["session_id"], "name": row["name"],
                               "msgs": [json.loads(x["payload"]) for x in messages]})
            return result

    def mutate_sessions(self, payload: dict[str, Any]) -> dict[str, Any]:
        op, sid = payload.get("op"), str(payload.get("id", ""))
        if op not in {"new", "delete", "rename", "clear", "append", "edit", "del"}:
            raise ValueError("Unsupported chat operation")
        with self.connection() as db:
            if op == "new":
                sid = "s" + uuid.uuid4().hex
                count = db.execute("SELECT COUNT(*) FROM chat_sessions").fetchone()[0]
                db.execute("INSERT INTO chat_sessions(session_id,name) VALUES (?,?)", (sid, f"会话 {count+1}"))
            elif op == "delete":
                db.execute("DELETE FROM chat_sessions WHERE session_id=?", (sid,))
                if not db.execute("SELECT 1 FROM chat_sessions LIMIT 1").fetchone():
                    db.execute("INSERT INTO chat_sessions(session_id,name) VALUES ('s0','会话 1')")
            elif op == "rename":
                if not db.execute("UPDATE chat_sessions SET name=? WHERE session_id=?", (str(payload.get("name","会话"))[:80],sid)).rowcount:
                    raise KeyError("Chat session not found")
            elif op == "clear":
                db.execute("DELETE FROM chat_messages WHERE session_id=?", (sid,))
            elif op == "append":
                msg = payload.get("msg")
                if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant", "system") or not isinstance(msg.get("content"), str):
                    raise ValueError("Invalid chat message")
                if not db.execute("SELECT 1 FROM chat_sessions WHERE session_id=?", (sid,)).fetchone():
                    raise KeyError("Chat session not found")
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
                        db.execute("UPDATE chat_messages SET position=? WHERE id=?", (-pos-1,row["id"]))
                    for pos, row in enumerate(remaining):
                        db.execute("UPDATE chat_messages SET position=? WHERE id=?", (pos,row["id"]))
            db.commit()
        return {"ok": True, "sessions": self.sessions()}
