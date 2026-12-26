import tempfile
import unittest
from pathlib import Path

from modelhub_core import model_catalog


class ModelCatalogTests(unittest.TestCase):
    def test_gguf_header_rejects_non_gguf_without_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "not-a-model.gguf"
            file.write_bytes(b"not GGUF")
            self.assertFalse(model_catalog.parse_gguf_header(file)["valid"])
            result = model_catalog.inspect_gguf(str(file))
            self.assertFalse(result["ok"])
            self.assertIn("GGUF", result["error"])

    def test_gguf_metadata_uses_official_value_type_mapping(self):
        import struct
        def gguf_string(value):
            raw = value.encode("utf-8")
            return struct.pack("<Q", len(raw)) + raw
        entries = b""
        entries += gguf_string("general.architecture") + struct.pack("<I", 8) + gguf_string("qwen4")
        entries += gguf_string("qwen4.block_count") + struct.pack("<I", 4) + struct.pack("<I", 48)
        entries += gguf_string("qwen4.expert_count") + struct.pack("<I", 4) + struct.pack("<I", 128)
        header = b"GGUF" + struct.pack("<IQQ", 3, 0, 3)
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "model-Q4_K_M.gguf"
            file.write_bytes(header + entries)
            info = model_catalog.parse_gguf_header(file)
            self.assertTrue(info["valid"])
            self.assertEqual(info["version"], 3)
            self.assertEqual(info["arch"], "qwen4")
            self.assertEqual(info["layers"], 48)
            self.assertEqual(info["experts"], 128)
            self.assertTrue(info["moe"])
            inspected = model_catalog.inspect_gguf(str(file))
            self.assertTrue(inspected["ok"])
            self.assertEqual(inspected["quant"], "Q4_K_M")


    def test_discovery_includes_unregistered_gguf(self):
        with tempfile.TemporaryDirectory() as tmp:
            model_file = Path(tmp) / "unregistered.gguf"
            model_file.write_bytes(b"GGUF")
            items = model_catalog.discover([], tmp, {}, lambda model, hardware: "可运行")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["tag"], "未登记")
            self.assertTrue(items[0]["exists"])
            self.assertFalse(items[0]["startable"])

    def test_import_is_idempotent_and_keeps_weight_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            model_file = Path(tmp) / "model-Q4_K_M.gguf"
            model_file.write_bytes(b"GGUF" + __import__("struct").pack("<IQQ", 3, 0, 0))
            models, writes = [], []
            first = model_catalog.import_gguf(str(model_file), models, lambda name, value: writes.append((name, value)),
                lambda message, hint: {"ok": False, "error": message, "hint": hint})
            second = model_catalog.import_gguf(str(model_file), models, lambda name, value: writes.append((name, value)),
                lambda message, hint: {"ok": False, "error": message, "hint": hint})
            self.assertTrue(first["ok"])
            self.assertTrue(second["already"])
            self.assertEqual(len(models), 1)
            self.assertEqual(models[0]["file"], str(model_file))
            self.assertTrue(model_file.exists())

    def test_remove_model_deletes_only_selected_registered_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            model_file = Path(tmp) / "registered.gguf"
            model_file.write_bytes(b"GGUF")
            models = [{"id": "m1", "file": str(model_file)}]
            result = model_catalog.remove_model("m1", models, None, lambda: None,
                lambda name, value: None, lambda message, hint: {"ok": False, "error": message})
            self.assertTrue(result["ok"])
            self.assertFalse(model_file.exists())
            self.assertEqual(models, [])


if __name__ == "__main__":
    unittest.main()
