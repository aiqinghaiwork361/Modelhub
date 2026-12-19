import json
import tempfile
import unittest
from pathlib import Path

from modelhub_core.engines import EngineRegistry
from modelhub_core.engines.registry import ManifestError


class EngineRegistryTests(unittest.TestCase):
    def write_manifests(self, root: Path):
        (root / "engines.json").write_text(json.dumps({"engines": [
            {"id": "basalt", "name": "Basalt", "kind": "local", "path": "C:/engine", "port": 8080}
        ]}), encoding="utf-8")
        (root / "models.json").write_text(json.dumps({"models": [
            {"id": "sc117-long", "name": "SC117 long", "engine": "basalt",
             "file": "D:/models/model.basalt", "cmd": ["basalt.exe", "serve", "--config", "long.json"],
             "cwd": "C:/engine", "ctx_tokens": 240000, "vendor_option": "keep-me"}
        ]}), encoding="utf-8")

    def test_preserves_engine_specific_command_and_unknown_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write_manifests(root)
            registry = EngineRegistry(root)
            model = registry.models()[0]
            self.assertEqual(model.command, ("basalt.exe", "serve", "--config", "long.json"))
            self.assertEqual(model.context_tokens, 240000)
            self.assertEqual(model.raw["vendor_option"], "keep-me")
            self.assertTrue(model.startable)

    def test_null_command_is_not_startable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "models.json").write_text(json.dumps({"models": [{"id": "draft", "cmd": None}]}), encoding="utf-8")
            self.assertFalse(EngineRegistry(root).models()[0].startable)

    def test_duplicate_engine_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "engines.json").write_text(json.dumps({"engines": [{"id": "x"}, {"id": "x"}]}), encoding="utf-8")
            with self.assertRaises(ManifestError):
                EngineRegistry(root).engines()


if __name__ == "__main__":
    unittest.main()
