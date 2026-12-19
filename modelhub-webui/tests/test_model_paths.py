"""Stage-2 slice 1: model path settings closure.

Multi-directory settings, recursive scan of gguf/basalt/strata/
safetensors/mmproj, engine-path-driven launch commands, download/import
registration without cmd=None, and unregistered deletion confinement.
"""
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("MODELHUB_DATA", tempfile.mkdtemp(prefix="modelhub-test-data-"))
os.environ.setdefault("MODELHUB_CONFIG", tempfile.mkdtemp(prefix="modelhub-test-config-"))

from modelhub_core import model_catalog
from modelhub_core.services import model_registration as registration
from modelhub_core.services import settings as settings_service


def write_gguf(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, 0))
    return path


def err(message, hint):
    return {"ok": False, "error": message, "hint": hint}


def placement(model, hardware):
    return {"verdict": "可以跑" if model.get("cmd") else "不可启动"}


def validate(body, current=None):
    current = current or {"api_port": 8080, "gateway_port": 3425,
                          "engine_paths": {}, "alerts": {},
                          "downloads": {}, "push": {}}
    return settings_service.validate(body, current=current, presets={},
                                     web_port=8901, error_factory=err)


class SettingsModelDirsTests(unittest.TestCase):
    def test_model_dirs_authoritative_and_model_dir_synced(self):
        clean, error = validate({"model_dirs": [r"D:\Models", "E:/weights/", r"d:\models"]})
        self.assertIsNone(error)
        self.assertEqual(clean["model_dirs"], [r"D:\Models", "E:/weights"])
        self.assertEqual(clean["model_dir"], r"D:\Models")

    def test_legacy_model_dir_save_preserves_extra_dirs(self):
        current = {"api_port": 8080, "gateway_port": 3425, "engine_paths": {},
                   "alerts": {}, "downloads": {}, "push": {},
                   "model_dir": "/a", "model_dirs": ["/a", "/b", "/c"]}
        clean, error = validate({"model_dir": "/z"}, current)
        self.assertIsNone(error)
        self.assertEqual(clean["model_dirs"], ["/z", "/b", "/c"])
        self.assertEqual(clean["model_dir"], "/z")

    def test_model_dirs_rejects_non_string_entries(self):
        clean, error = validate({"model_dirs": ["/a", 42]})
        self.assertIsNotNone(error)
        self.assertIn("模型目录", error["error"])

    def test_model_dirs_from_legacy_single_dir(self):
        self.assertEqual(settings_service.model_dirs_from({"model_dir": "/only"}), ["/only"])
        self.assertEqual(settings_service.model_dirs_from(
            {"model_dir": "/b", "model_dirs": ["/a", "/b"]}), ["/b", "/a"])
        self.assertEqual(settings_service.primary_model_dir({"model_dirs": ["/x"]}), "/x")

    def test_engine_paths_accept_new_ids_and_clearing(self):
        current = {"api_port": 8080, "gateway_port": 3425, "alerts": {},
                   "downloads": {}, "push": {},
                   "engine_paths": {"llama.cpp": "/old"}}
        clean, error = validate(
            {"engine_paths": {"basalt": "/engines/basalt", "llama.cpp": ""}}, current)
        self.assertIsNone(error)
        self.assertEqual(clean["engine_paths"]["basalt"], "/engines/basalt")
        self.assertEqual(clean["engine_paths"]["llama.cpp"], "")
        clean, error = validate({"engine_paths": {"bad id!": "/x"}}, current)
        self.assertIsNotNone(error)


class ScanDiscoverTests(unittest.TestCase):
    def build_tree(self, root: Path) -> dict[str, Path]:
        files = {
            "gguf": write_gguf(root / "a" / "deep" / "model-Q4_K_M.gguf"),
            "mmproj": write_gguf(root / "a" / "deep" / "mmproj-model-f16.gguf"),
            "basalt": root / "b" / "pack.basalt",
            "strata": root / "b" / "pack.strata",
            "shard1": write_gguf(root / "c" / "big-00001-of-00002.gguf"),
            "shard2": write_gguf(root / "c" / "big-00002-of-00002.gguf"),
            "single_st": root / "d" / "weights.safetensors",
        }
        files["basalt"].parent.mkdir(parents=True, exist_ok=True)
        files["basalt"].write_bytes(b"basalt")
        files["strata"].write_bytes(b"strata")
        files["single_st"].parent.mkdir(parents=True, exist_ok=True)
        files["single_st"].write_bytes(b"st")
        package = root / "e" / "hf-model"
        package.mkdir(parents=True)
        (package / "config.json").write_text("{}", encoding="utf-8")
        (package / "model-00001-of-00002.safetensors").write_bytes(b"shard")
        (package / "model-00002-of-00002.safetensors").write_bytes(b"shard")
        files["package"] = package
        return files

    def test_recursive_scan_all_kinds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.build_tree(root)
            items = model_catalog.scan_model_dirs([str(root)])
            kinds = sorted(item["kind"] for item in items)
            self.assertEqual(kinds, ["basalt", "gguf", "gguf", "mmproj",
                                     "safetensors", "safetensors", "strata"])
            names = {item["name"] for item in items}
            self.assertNotIn("big-00002-of-00002", names)  # later shard skipped
            package = next(i for i in items if i["name"] == "hf-model")
            self.assertTrue(package["is_package"])
            self.assertEqual(package["kind"], "safetensors")

    def test_discover_multi_dir_dedupe_and_registered_by_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            one, two = root / "one", root / "two"
            write_gguf(one / "same.gguf")
            write_gguf(two / "same.gguf")
            models = [{"id": "reg", "name": "same", "file": str(one / "same.gguf"),
                       "engine": "llama.cpp", "cmd": ["llama-server"], "speed": ""}]
            items = model_catalog.discover(models, [str(root), str(one)], {}, placement)
            unregistered = [i for i in items if i["tag"] == "未登记"]
            # Same basename in the other directory is not hidden, and the
            # overlapping root does not double-list it.
            self.assertEqual(len(unregistered), 1)
            self.assertEqual(unregistered[0]["path"], str(two / "same.gguf"))
            self.assertTrue(unregistered[0]["cmd"])  # template, never None
            self.assertFalse(unregistered[0]["startable"])  # no engine installed
            self.assertIn("llama.cpp", unregistered[0]["startable_reason"])

    def test_discover_startable_when_engine_path_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models_dir = root / "models"
            write_gguf(models_dir / "m.gguf")
            write_gguf(models_dir / "mmproj-m.gguf")
            engine_dir = root / "llama" / "llama-bin-win-cuda-x64"
            engine_dir.mkdir(parents=True)
            server = engine_dir / "llama-server.exe"
            server.write_bytes(b"exe")
            settings = {"api_port": 8091,
                        "engine_paths": {"llama.cpp": str(root / "llama")}}
            items = model_catalog.discover([], [str(models_dir)], {}, placement,
                                           settings=settings)
            model = next(i for i in items if i["kind"] == "gguf")
            self.assertTrue(model["startable"])
            self.assertEqual(model["cmd"][0], str(server))  # nested zip layout found
            self.assertEqual(model["cmd"][model["cmd"].index("--port") + 1], "8091")
            self.assertIn("--mmproj", model["cmd"])  # companion auto-attached
            companion = next(i for i in items if i["kind"] == "mmproj")
            self.assertFalse(companion["startable"])
            self.assertIsNone(companion["cmd"])


class LaunchCommandTests(unittest.TestCase):
    def test_strata_command_uses_engine_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "Strata-main" / "terminal" / "strata.py"
            script.parent.mkdir(parents=True)
            script.write_text("# strata", encoding="utf-8")
            model = root / "pack.strata"
            model.write_bytes(b"s")
            launch = registration.build_launch(
                model, {"api_port": 8080,
                        "engine_paths": {"strata": str(root / "Strata-main")}})
            self.assertTrue(launch["startable"])
            self.assertIn(str(script), launch["cmd"])
            self.assertIn("--model-path", launch["cmd"])
            self.assertEqual(launch["cmd"][launch["cmd"].index("--context") + 1], "32k")

    def test_basalt_requires_config_then_startable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "basalt" / "bin" / "basalt.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"exe")
            model = root / "sc117.basalt"
            model.write_bytes(b"b")
            settings = {"engine_paths": {"basalt": str(root / "basalt")}}
            launch = registration.build_launch(model, settings)
            self.assertTrue(launch["cmd"])  # template exists, not None
            self.assertFalse(launch["startable"])
            self.assertIn("config", launch["reason"])
            Path(launch["config"]).write_text("{}", encoding="utf-8")
            launch = registration.build_launch(model, settings)
            self.assertTrue(launch["startable"])
            self.assertEqual(launch["cmd"][0], str(exe))

    def test_refresh_never_rewrites_custom_command(self):
        custom = {"id": "x", "file": "/m/a.gguf", "cmd": ["custom", "--flag"]}
        self.assertFalse(registration.refresh_generated_command(custom, {}, []))
        self.assertEqual(custom["cmd"], ["custom", "--flag"])
        legacy = {"id": "y", "file": "/m/a.gguf", "cmd": None, "engine": "strata"}
        self.assertTrue(registration.refresh_generated_command(legacy, {}, []))
        self.assertTrue(legacy["cmd"])
        self.assertEqual(legacy["engine"], "llama.cpp")  # kind wins over stale label


class ImportDownloadRegistrationTests(unittest.TestCase):
    def test_import_gguf_generates_cmd_from_engine_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = write_gguf(root / "imp-Q4_K_M.gguf")
            server = root / "llama" / "llama-server.exe"
            server.parent.mkdir(parents=True)
            server.write_bytes(b"exe")
            models, writes = [], []
            result = model_catalog.import_model(
                str(model), models, lambda n, v: writes.append(n), err,
                settings={"engine_paths": {"llama.cpp": str(root / "llama")}})
            self.assertTrue(result["ok"])
            self.assertEqual(models[0]["cmd"][0], str(server))
            self.assertTrue(models[0]["cmd_generated"])
            self.assertEqual(models[0]["ctx_tokens"], 32768)

    def test_import_kinds_and_mmproj_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = []
            for name in ("a.basalt", "b.strata", "c.safetensors"):
                target = root / name
                target.write_bytes(b"x")
                result = model_catalog.import_model(str(target), models,
                                                    lambda n, v: None, err)
                self.assertTrue(result["ok"], name)
            by_kind = {m["kind"]: m for m in models}
            self.assertTrue(by_kind["basalt"]["cmd"])
            self.assertTrue(by_kind["strata"]["cmd"])
            self.assertIsNone(by_kind["safetensors"]["cmd"])
            self.assertIn("safetensors", by_kind["safetensors"]["startable_reason"])
            companion = write_gguf(root / "mmproj-x.gguf")
            result = model_catalog.import_model(str(companion), models,
                                                lambda n, v: None, err)
            self.assertFalse(result["ok"])
            self.assertIn("mmproj", result["error"])

    def test_reimport_backfills_legacy_cmd_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = write_gguf(Path(tmp) / "old.gguf")
            models = [{"id": "old", "file": str(model), "cmd": None}]
            result = model_catalog.import_model(str(model), models,
                                                lambda n, v: None, err)
            self.assertTrue(result["already"])
            self.assertTrue(models[0]["cmd"])

    def test_register_downloaded_kinds_and_opt_outs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = []
            for name in ("dl.gguf", "dl.basalt", "dl.safetensors"):
                dest = root / name
                dest.write_bytes(b"x")
                entry = registration.register_downloaded(
                    {"dest": str(dest), "meta": {"repo": "org/repo"}},
                    models, {"api_port": 8080}, [], lambda n, v: None)
                self.assertIsNotNone(entry, name)
            by_kind = {m["kind"]: m for m in models}
            self.assertTrue(by_kind["gguf"]["cmd"])
            self.assertTrue(by_kind["basalt"]["cmd"])
            self.assertIsNone(by_kind["safetensors"]["cmd"])
            self.assertIsNone(registration.register_downloaded(
                {"dest": str(root / "mmproj-dl.gguf")}, models, {}, [],
                lambda n, v: None))
            self.assertIsNone(registration.register_downloaded(
                {"dest": str(root / "comfy.gguf"), "register": False},
                models, {}, [], lambda n, v: None))
            self.assertIsNone(registration.register_downloaded(
                {"dest": str(root / "engine.zip")}, models, {}, [],
                lambda n, v: None))


class DeleteUnregisteredTests(unittest.TestCase):
    def test_delete_inside_second_dir_and_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = write_gguf(root / "two" / "sub" / "gone.gguf")
            result = model_catalog.delete_unregistered(
                str(target), [str(root / "one"), str(root / "two")], err)
            self.assertTrue(result["ok"])
            self.assertFalse(target.exists())
            package = root / "two" / "hf"
            package.mkdir(parents=True)
            (package / "config.json").write_text("{}", encoding="utf-8")
            (package / "model.safetensors").write_bytes(b"x")
            result = model_catalog.delete_unregistered(
                str(package), [str(root / "two")], err)
            self.assertTrue(result["ok"])
            self.assertFalse(package.exists())

    def test_delete_refuses_outside_root_and_non_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = write_gguf(root / "outside.gguf")
            models_dir = root / "models"
            models_dir.mkdir()
            result = model_catalog.delete_unregistered(
                str(outside), [str(models_dir)], err)
            self.assertFalse(result["ok"])
            self.assertTrue(outside.exists())
            result = model_catalog.delete_unregistered(
                str(models_dir), [str(models_dir)], err)
            self.assertFalse(result["ok"])
            self.assertTrue(models_dir.exists())
            note = models_dir / "readme.txt"
            note.write_text("hi", encoding="utf-8")
            result = model_catalog.delete_unregistered(
                str(note), [str(models_dir)], err)
            self.assertFalse(result["ok"])
            self.assertTrue(note.exists())

    def test_delete_refuses_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = write_gguf(root / "real.gguf")
            link = root / "models" / "link.gguf"
            link.parent.mkdir()
            try:
                link.symlink_to(real)
            except OSError:
                self.skipTest("symlinks unavailable")
            result = model_catalog.delete_unregistered(
                str(link), [str(root / "models")], err)
            self.assertFalse(result["ok"])
            self.assertTrue(real.exists())


class AppWiringTests(unittest.TestCase):
    def test_download_done_registers_basalt_and_respects_opt_out(self):
        import app as legacy
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "pack.basalt"
            dest.write_bytes(b"b")
            models = []
            with patch.object(legacy, "dl_state", return_value={"jobs": [{"id": "j1"}]}), \
                 patch.object(legacy, "save_dl_state"), \
                 patch.object(legacy, "MODELS", models), \
                 patch.object(legacy, "ENGINES", []), \
                 patch.object(legacy, "settings", {"api_port": 8080, "engine_paths": {}}), \
                 patch.object(legacy, "save"):
                legacy._dl_done({"id": "j1", "dest": str(dest)}, 1)
                legacy._dl_done({"id": "j1", "dest": str(dest), "register": False}, 1)
            self.assertEqual(len(models), 1)
            self.assertTrue(models[0]["cmd"])

    def test_legacy_remove_unregistered_and_start_autoregisters(self):
        import app as legacy
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models_dir = root / "models"
            write_gguf(models_dir / "scanme.gguf")
            server = root / "llama" / "llama-server.exe"
            server.parent.mkdir(parents=True)
            server.write_bytes(b"exe")
            models = []
            settings = {"api_port": 8080, "model_dir": str(models_dir),
                        "model_dirs": [str(models_dir)],
                        "engine_paths": {"llama.cpp": str(root / "llama")}}
            with patch.object(legacy, "MODELS", models), \
                 patch.object(legacy, "ENGINES", []), \
                 patch.object(legacy, "settings", settings), \
                 patch.object(legacy, "hw", return_value={}), \
                 patch.object(legacy, "save"):
                items = legacy.installed_models()
                scan_id = items[0]["id"]
                self.assertTrue(items[0]["startable"])
                with patch.object(legacy._process_manager, "start_model",
                                  return_value={"ok": True, "pid": 1}) as start:
                    result = legacy.start_model(scan_id)
                self.assertTrue(result["ok"])
                start.assert_called_once()
                self.assertEqual(len(models), 1)  # auto-registered on start
                self.assertTrue(models[0]["cmd"])
                # Now registered: removal goes through the registered path.
                result = legacy.remove_model(scan_id)
                self.assertTrue(result["ok"])
                self.assertFalse((models_dir / "scanme.gguf").exists())
                # A fresh unregistered file deletes through confinement.
                write_gguf(models_dir / "again.gguf")
                items = legacy.installed_models()
                result = legacy.remove_model(items[0]["id"])
                self.assertTrue(result["ok"])
                self.assertFalse((models_dir / "again.gguf").exists())


if __name__ == "__main__":
    unittest.main()
