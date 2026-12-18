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

    def test_chat_session_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Database(Path(tmp)/"db.sqlite3")
            created = database.mutate_sessions({"op":"new"})
            sid = created["sessions"][0]["id"]
            database.mutate_sessions({"op":"append","id":sid,"msg":{"role":"user","content":"hello"}})
            self.assertEqual(database.sessions()[0]["msgs"][0]["content"], "hello")
            database.mutate_sessions({"op":"rename","id":sid,"name":"Renamed"})
            self.assertEqual(database.sessions()[0]["name"], "Renamed")

if __name__ == "__main__": unittest.main()
