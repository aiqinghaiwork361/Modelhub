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

    def test_non_gguf_download_is_not_registered_as_a_model(self):
        job = {"id": "job-2", "dest": "/engines/runtime.zip"}
        with patch.object(legacy, "dl_state", return_value={"jobs": [{"id": "job-2"}]}), \
             patch.object(legacy, "save_dl_state"), \
             patch.object(legacy, "register_downloaded_model") as register:
            legacy._dl_done(job, 1024)
        register.assert_not_called()


class ModelCatalogApiTests(unittest.TestCase):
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
