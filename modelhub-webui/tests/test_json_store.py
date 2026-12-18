import tempfile
import unittest

from modelhub_core.json_store import JsonStore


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


if __name__ == "__main__":
    unittest.main()
