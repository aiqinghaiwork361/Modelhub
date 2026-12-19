import json
import tempfile
import unittest
from pathlib import Path
from modelhub_core.database import Database

class DatabaseTests(unittest.TestCase):
    def test_import_is_idempotent_and_sources_are_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models, engines, chats = root/"models.json", root/"engines.json", root/"chats.json"
            models.write_text(json.dumps({"models":[{"id":"m1","file":"X:/weights.gguf"}]}), encoding="utf-8")
            engines.write_text(json.dumps({"engines":[{"id":"basalt","path":"X:/basalt"}]}), encoding="utf-8")
            chats.write_text(json.dumps({"sessions":[{"id":"s1","name":"Chat","msgs":[{"role":"user","content":"hi"}]}]}), encoding="utf-8")
            before = [p.read_bytes() for p in (models,engines,chats)]
            database = Database(root/"data.sqlite3")
            self.assertEqual(database.import_legacy_json(models,engines,chats), {"models":1,"engines":1,"sessions":1})
            self.assertEqual(database.import_legacy_json(models,engines,chats), {"models":0,"engines":0,"sessions":0})
            self.assertEqual([p.read_bytes() for p in (models,engines,chats)], before)
            self.assertEqual(database.sessions()[0]["msgs"][0]["content"], "hi")

    def test_app_state_json_round_trip_and_legacy_import_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy = root / "settings.json"
            legacy.write_text(json.dumps({"ctx": 262144, "theme": "dark"}), encoding="utf-8")
            database = Database(root / "data.sqlite3")
            self.assertEqual(database.import_legacy_state({"settings": legacy}), {"settings": 1})
            self.assertEqual(database.import_legacy_state({"settings": legacy}), {"settings": 0})
            self.assertEqual(database.get_json("settings"), {"ctx": 262144, "theme": "dark"})
            database.set_json("settings", {"ctx": 131072})
            self.assertEqual(database.get_json("settings"), {"ctx": 131072})
            self.assertEqual(json.loads(legacy.read_text(encoding="utf-8")), {"ctx": 262144, "theme": "dark"})

    def test_chat_session_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Database(Path(tmp)/"db.sqlite3")
            created = database.mutate_sessions({"op":"new"})
            sid = created["sessions"][0]["id"]
            database.mutate_sessions({"op":"append","id":sid,"msg":{"role":"user","content":"hello"}})
            self.assertEqual(database.sessions()[0]["msgs"][0]["content"], "hello")
            database.mutate_sessions({"op":"rename","id":sid,"name":"Renamed"})
            self.assertEqual(database.sessions()[0]["name"], "Renamed")

    def test_new_sessions_have_unique_ids_and_messages_compact(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Database(Path(tmp) / "db.sqlite3")
            first = database.mutate_sessions({"op": "new"})["sessions"][0]["id"]
            second = database.mutate_sessions({"op": "new"})["sessions"][-1]["id"]
            self.assertNotEqual(first, second)
            for text in ("one", "two", "three"):
                database.mutate_sessions({"op": "append", "id": first,
                                          "msg": {"role": "user", "content": text}})
            database.mutate_sessions({"op": "del", "id": first, "idx": 1})
            self.assertEqual([m["content"] for m in database.sessions()[0]["msgs"]],
                             ["one", "three"])

    def test_invalid_message_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Database(Path(tmp) / "db.sqlite3")
            sid = database.mutate_sessions({"op": "new"})["sessions"][0]["id"]
            with self.assertRaises(ValueError):
                database.mutate_sessions({"op": "append", "id": sid,
                                          "msg": {"role": "tool", "content": "no"}})
            self.assertEqual(database.sessions()[0]["msgs"], [])

    def test_schema_upgrade_and_future_schema_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db.sqlite3"
            Database(path)
            import sqlite3
            with sqlite3.connect(path) as conn:
                conn.execute("UPDATE schema_version SET version=1")
            Database(path)
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute("SELECT version FROM schema_version").fetchone()[0], 3)
                conn.execute("UPDATE schema_version SET version=999")
            with self.assertRaises(RuntimeError):
                Database(path)

if __name__ == "__main__": unittest.main()
