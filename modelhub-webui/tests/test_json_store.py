import tempfile
import unittest

from modelhub_core.json_store import JsonStore
from modelhub_core.legacy_storage import read_primary_with_legacy_fallback, write_primary


class JsonStoreTests(unittest.TestCase):
    def test_round_trip_unicode(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = JsonStore(tmp)
            payload = {"title": "本地模型中心", "enabled": True}
            store.write("settings.json", payload)
            self.assertEqual(store.read("settings.json"), payload)

    def test_missing_file_returns_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(JsonStore(tmp).read("missing.json", {"ok": 1}), {"ok": 1})

    def test_rejects_path_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                JsonStore(tmp).write("../outside.json", {})

    def test_legacy_data_is_read_only_fallback_and_new_writes_go_to_primary(self):
        with tempfile.TemporaryDirectory() as primary_dir, tempfile.TemporaryDirectory() as legacy_dir:
            primary = JsonStore(primary_dir)
            legacy = JsonStore(legacy_dir)
            legacy.write("dl_state.json", {"jobs": [{"id": "old-download"}]})

            loaded = read_primary_with_legacy_fallback(primary, legacy, "dl_state.json", {"jobs": []})
            self.assertEqual(loaded["jobs"][0]["id"], "old-download")

            write_primary(primary, "dl_state.json", {"jobs": [{"id": "new-download"}]})
            self.assertEqual(primary.read("dl_state.json")["jobs"][0]["id"], "new-download")
            self.assertEqual(legacy.read("dl_state.json")["jobs"][0]["id"], "old-download")

    def test_primary_data_takes_precedence_over_legacy_copy(self):
        with tempfile.TemporaryDirectory() as primary_dir, tempfile.TemporaryDirectory() as legacy_dir:
            primary = JsonStore(primary_dir)
            legacy = JsonStore(legacy_dir)
            primary.write("chats.json", {"sessions": [{"id": "new"}]})
            legacy.write("chats.json", {"sessions": [{"id": "old"}]})
            self.assertEqual(
                read_primary_with_legacy_fallback(primary, legacy, "chats.json", {}),
                {"sessions": [{"id": "new"}]},
            )


if __name__ == "__main__":
    unittest.main()
