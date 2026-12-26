import unittest
from unittest.mock import patch

import app as legacy
from modelhub_core import api


class DownloadRegistrationTests(unittest.TestCase):
    def test_completed_gguf_download_is_registered(self):
        job = {"id": "job-1", "dest": "/models/example.gguf"}
        with patch.object(legacy, "dl_state", return_value={"jobs": [{"id": "job-1"}]}), \
             patch.object(legacy, "save_dl_state"), \
             patch.object(legacy, "register_downloaded_model") as register:
            legacy._dl_done(job, 1024)
        register.assert_called_once_with(job)

    def test_downloaded_model_gets_launch_plan_when_llama_server_is_configured(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            server = root / "llama-server.exe"
            server.write_bytes(b"test executable")
            model_file = root / "download.gguf"
            model_file.write_bytes(b"GGUF")
            models = []
            with patch.object(legacy, "settings", {"engine_paths": {"llama.cpp": str(root)}}), \
                 patch.object(legacy, "ENGINES", []), \
                 patch.object(legacy, "MODELS", models), \
                 patch.object(legacy, "save"):
                legacy.register_downloaded_model({
                    "url": "https://huggingface.co/org/repo/resolve/main/download.gguf",
                    "dest": str(model_file),
                    "meta": {"repo": "org/repo"},
                })
            self.assertEqual(len(models), 1)
            self.assertTrue(models[0]["cmd"])
            self.assertEqual(models[0]["cmd"][0], str(server))
            self.assertEqual(models[0]["cmd"][-1], "32768")
            self.assertEqual(models[0]["ctx_tokens"], 32768)

    def test_non_gguf_download_is_not_registered_as_a_model(self):
        job = {"id": "job-2", "dest": "/engines/runtime.zip"}
        with patch.object(legacy, "dl_state", return_value={"jobs": [{"id": "job-2"}]}), \
             patch.object(legacy, "save_dl_state"), \
             patch.object(legacy, "register_downloaded_model") as register:
            legacy._dl_done(job, 1024)
        register.assert_not_called()


class ModelCatalogApiTests(unittest.TestCase):
    def test_unregistered_gguf_delete_is_limited_to_model_directory(self):
        import tempfile
        from pathlib import Path
        from fastapi import HTTPException

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root / "example.gguf"
            model.write_bytes(b"GGUF")
            discovered = {"id": "scan-example", "tag": "未登记", "path": str(model)}
            with patch.object(legacy, "MODELS", []), \
                 patch.object(legacy, "settings", {"model_dir": str(root)}), \
                 patch.object(legacy, "installed_models", return_value=[discovered]):
                result = api.delete_model("scan-example")
            self.assertTrue(result["ok"])
            self.assertFalse(model.exists())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            root.mkdir()
            outside = Path(tmp) / "outside.gguf"
            outside.write_bytes(b"GGUF")
            discovered = {"id": "scan-outside", "tag": "未登记", "path": str(outside)}
            with patch.object(legacy, "MODELS", []), \
                 patch.object(legacy, "settings", {"model_dir": str(root)}), \
                 patch.object(legacy, "installed_models", return_value=[discovered]):
                with self.assertRaises(HTTPException):
                    api.delete_model("scan-outside")
            self.assertTrue(outside.exists())

    def test_api_reads_live_catalog_including_unregistered_files(self):
        discovered = {
            "id": "scan-example.gguf",
            "name": "example",
            "engine": "llama.cpp",
            "path": "/models/example.gguf",
            "exists": True,
            "startable": False,
            "size_gib": 13.3,
            "tag": "未登记",
            "placement": {"verdict": "可运行"},
        }
        with patch.object(legacy, "MODELS", []), \
             patch.object(legacy, "installed_models", return_value=[discovered]), \
             patch.object(legacy, "live_running", return_value=None), \
             patch.object(legacy, "state", {"last": None}):
            result = api.models()
        self.assertEqual(len(result["models"]), 1)
        self.assertEqual(result["models"][0]["file"], "/models/example.gguf")
        self.assertEqual(result["models"][0]["tag"], "未登记")
        self.assertTrue(result["models"][0]["exists"])


if __name__ == "__main__":
    unittest.main()
