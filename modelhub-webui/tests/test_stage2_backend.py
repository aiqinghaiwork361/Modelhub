"""Stage-2 backend closure: legacy bind/token auth + SQLite single source.

Covers: non-loopback bind refusal, token header checks on the real legacy
handler, DB model/engine metadata overriding JSON manifests (including the
migrated-but-empty case), and settings/workflows/downloads no longer
dual-writing JSON once the API persistence hooks are installed.
"""
import http.client
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("MODELHUB_DATA", tempfile.mkdtemp(prefix="modelhub-test-data-"))
os.environ.setdefault("MODELHUB_CONFIG", tempfile.mkdtemp(prefix="modelhub-test-config-"))

import app as legacy
from modelhub_core import api
from modelhub_core.database import Database


class BindAndTokenTests(unittest.TestCase):
    def test_default_and_loopback_hosts_allowed(self):
        self.assertEqual(legacy.resolve_bind_host({}), "127.0.0.1")
        for host in ("127.0.0.1", "127.0.0.2", "localhost", "::1"):
            self.assertEqual(legacy.resolve_bind_host({"MODELHUB_HOST": host}), host)

    def test_non_loopback_bind_requires_switch_and_token(self):
        for env in ({"MODELHUB_HOST": "0.0.0.0"},
                    {"MODELHUB_HOST": "0.0.0.0", "MODELHUB_ALLOW_LAN": "1"},
                    {"MODELHUB_HOST": "192.168.0.10", "MODELHUB_TOKEN": "secret"},
                    {"MODELHUB_HOST": "0.0.0.0", "MODELHUB_ALLOW_LAN": "0",
                     "MODELHUB_TOKEN": "secret"}):
            with self.subTest(env=env), self.assertRaises(ValueError):
                legacy.resolve_bind_host(env)
        env = {"MODELHUB_HOST": "0.0.0.0", "MODELHUB_ALLOW_LAN": "1",
               "MODELHUB_TOKEN": "secret"}
        self.assertEqual(legacy.resolve_bind_host(env), "0.0.0.0")

    def test_token_header_variants(self):
        self.assertTrue(legacy.request_authorized({}, token=""))
        self.assertTrue(legacy.request_authorized(
            {"Authorization": "Bearer secret"}, token="secret"))
        self.assertTrue(legacy.request_authorized(
            {"X-ModelHub-Token": "secret"}, token="secret"))
        self.assertFalse(legacy.request_authorized({}, token="secret"))
        self.assertFalse(legacy.request_authorized(
            {"Authorization": "Bearer wrong"}, token="secret"))

    def test_handler_enforces_token_and_origin(self):
        server = legacy.make_server("127.0.0.1", 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def get(path, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path, headers=headers or {})
                response = conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()

        try:
            with patch.dict(os.environ, {"MODELHUB_TOKEN": "secret"}):
                self.assertEqual(get("/api/store"), 401)
                self.assertEqual(get("/api/store", {"Authorization": "Bearer secret"}), 200)
                self.assertEqual(get("/api/store", {"X-ModelHub-Token": "secret"}), 200)
                self.assertEqual(get("/api/store", {"Authorization": "Bearer wrong"}), 401)
                self.assertEqual(get("/"), 200)  # static page carries no data
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MODELHUB_TOKEN", None)
                os.environ.pop("MODELHUB_API_TOKEN", None)
                self.assertEqual(get("/api/store", {"Origin": "http://evil.example"}), 403)
                self.assertEqual(get("/api/store", {"Origin": "http://127.0.0.1:8901"}), 200)
                self.assertEqual(get("/api/store"), 200)
        finally:
            server.shutdown()
            server.server_close()


class DatabaseMetadataTests(unittest.TestCase):
    def test_replace_upsert_delete_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db.sqlite3")
            self.assertEqual(db.replace_metadata(
                "models", [{"id": "b"}, {"id": "a", "ctx": 1}]), 2)
            self.assertEqual([m["id"] for m in db.metadata("models")], ["b", "a"])
            db.upsert_metadata("models", {"id": "a", "ctx": 2})
            db.upsert_metadata("models", {"id": "c"})
            self.assertEqual([(m["id"], m.get("ctx")) for m in db.metadata("models")],
                             [("b", None), ("a", 2), ("c", None)])
            self.assertTrue(db.delete_metadata("models", "b"))
            self.assertFalse(db.delete_metadata("models", "b"))
            self.assertEqual(db.replace_metadata("models", []), 0)
            self.assertEqual(db.metadata("models"), [])

    def test_replace_rejects_invalid_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db.sqlite3")
            for items in ([{"name": "no-id"}], [{"id": "x"}, {"id": "x"}], ["nope"]):
                with self.subTest(items=items), self.assertRaises(ValueError):
                    db.replace_metadata("models", items)
            with self.assertRaises(ValueError):
                db.metadata("bogus")
            self.assertFalse(db.has_migration("models"))
            db.record_migration("models", 0)
            self.assertTrue(db.has_migration("models"))


class MetadataSyncTests(unittest.TestCase):
    def test_db_metadata_overrides_json_manifests_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db.sqlite3")
            db.replace_metadata("models", [{"id": "db-model"}])
            db.record_migration("engines", 0)  # migrated, then emptied: DB wins
            models = [{"id": "json-model"}]
            engines = [{"id": "json-engine"}]
            module = SimpleNamespace(MODELS=models, ENGINES=engines)
            counts = api._sync_metadata_from_db(db, module)
            self.assertEqual(counts, {"models": 1, "engines": 0})
            self.assertIs(module.MODELS, models)  # same list object for holders
            self.assertEqual(models, [{"id": "db-model"}])
            self.assertEqual(engines, [])

    def test_first_migration_seeds_db_and_delete_all_does_not_resurrect(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "db.sqlite3")
            module = SimpleNamespace(MODELS=[{"id": "json-model"}], ENGINES=[])
            api._sync_metadata_from_db(db, module)
            self.assertEqual([m["id"] for m in db.metadata("models")], ["json-model"])
            db.replace_metadata("models", [])  # user deleted everything
            stale = SimpleNamespace(MODELS=[{"id": "json-model"}], ENGINES=[])
            api._sync_metadata_from_db(db, stale)
            self.assertEqual(stale.MODELS, [])


class PersistenceHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "db.sqlite3")
        api._install_persistence_hooks(self.db)

    def tearDown(self):
        api._install_persistence_hooks(api.db)
        self.tmp.cleanup()

    def test_legacy_saves_route_to_db_not_json_files(self):
        with patch.object(legacy, "_CONFIG_STORE") as config_store, \
             patch.object(legacy, "_DATA_STORE") as data_store:
            legacy.save("settings.json", {"ctx": 131072})
            legacy.save("schedules.json", {"items": [{"id": "wf1"}]})
            legacy.save("models.json", {"models": [{"id": "m1"}]})
            legacy.save("engines.json", {"engines": [{"id": "e1"}]})
            legacy.save_dl_state({"jobs": [{"id": "j1", "status": "running"}]})
        config_store.write.assert_not_called()
        data_store.write.assert_not_called()
        self.assertEqual(self.db.get_json("settings"), {"ctx": 131072})
        self.assertEqual(self.db.get_json("schedules"), {"items": [{"id": "wf1"}]})
        self.assertEqual([m["id"] for m in self.db.metadata("models")], ["m1"])
        self.assertEqual([e["id"] for e in self.db.metadata("engines")], ["e1"])
        # Reads come from DB too, even though no dl_state.json exists here.
        self.assertEqual(legacy.dl_state()["jobs"][0]["id"], "j1")
        self.assertEqual(legacy.load_json("schedules.json", {}), {"items": [{"id": "wf1"}]})

    def test_downloads_db_wins_over_stale_file(self):
        self.db.set_json("downloads", {"jobs": [{"id": "db-job"}]})
        with patch.object(legacy, "_DATA_STORE") as data_store:
            data_store.read.return_value = {"jobs": [{"id": "file-job"}]}
            self.assertEqual(legacy.dl_state()["jobs"][0]["id"], "db-job")

    def test_api_settings_update_stops_dual_write(self):
        with patch.object(api, "db", self.db), \
             patch.object(legacy, "settings", {"ctx": 32768, "temperature": 0.7}), \
             patch.object(legacy, "save") as save:
            result = api.settings_update({"temperature": 0.5})
        self.assertTrue(result["ok"])
        save.assert_not_called()
        self.assertEqual(self.db.get_json("settings")["temperature"], 0.5)

    def test_api_workflows_update_stops_dual_write(self):
        scheduler = Mock()
        with patch.object(api, "db", self.db), \
             patch.object(api, "workflow_scheduler", scheduler), \
             patch.object(legacy, "save") as save:
            result = api.workflows_update({"when": "09:00", "what": "巡检"})
        self.assertTrue(result["ok"])
        save.assert_not_called()
        scheduler.notify.assert_called_once_with()
        self.assertEqual(self.db.get_json("schedules")["items"][0]["what"], "巡检")

    def test_api_delete_model_syncs_db_metadata(self):
        model_file = Path(self.tmp.name) / "model.gguf"
        model_file.write_bytes(b"GGUF")
        entry = {"id": "m1", "file": str(model_file)}
        self.db.replace_metadata("models", [entry])
        models = [dict(entry)]
        with patch.object(api, "db", self.db), \
             patch.object(legacy, "MODELS", models), \
             patch.object(legacy, "ENGINES", []), \
             patch.object(legacy, "state", {"running": None}):
            result = api.delete_model("m1")
        self.assertTrue(result["ok"])
        self.assertFalse(model_file.exists())
        self.assertEqual(models, [])
        self.assertEqual(self.db.metadata("models"), [])


if __name__ == "__main__":
    unittest.main()
