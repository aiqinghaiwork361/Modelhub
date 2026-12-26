import unittest
from pathlib import Path
from modelhub_core.engines.registry import EngineRegistry
from modelhub_core.engines.native import ADAPTERS, BasaltAdapter, StrataAdapter, build_native_plan

class NativeAdapterTests(unittest.TestCase):
    def test_basalt_keeps_config_and_private_flags(self):
        model = {"engine":"basalt","cmd":["basalt.exe","serve","--config","sc117-512k.json","--port","8080","--reasoning-effort","none"],"cwd":"D:/basalt"}
        plan = build_native_plan(model, api_port=8180, context=524288)
        self.assertEqual(plan.argv, ("basalt.exe","serve","--config","sc117-512k.json","--port","8180","--reasoning-effort","none"))
        self.assertEqual(plan.cwd, "D:/basalt")
        self.assertFalse(plan.as_dict()["shell"])

    def test_strata_preserves_full_custom_argument_list(self):
        command = ["py","-3","strata.py","launch","--model-path","x.strata","--context","256k","--kv","int8","--vision","off","--ple","q4","--effort","off","--port","8080","--access","local","--no-tui","--yes"]
        plan = build_native_plan({"engine":"strata","cmd":command,"cwd":"D:/ModelHub"},api_port=8080,context=262144)
        self.assertEqual(plan.argv[:-10], tuple(command[:-10]))
        self.assertIn("--vision", plan.argv)
        self.assertIn("--ple", plan.argv)
        self.assertIn("--access", plan.argv)

    def test_registry_uses_distinct_native_adapters(self):
        self.assertIsInstance(ADAPTERS["basalt"], BasaltAdapter)
        self.assertIsInstance(ADAPTERS["strata"], StrataAdapter)

    def test_native_adapters_reject_missing_engine_specific_flags(self):
        with self.assertRaises(ValueError):
            build_native_plan({"engine":"basalt","cmd":["basalt.exe","serve"],"cwd":None},api_port=8080,context=32768)
        with self.assertRaises(ValueError):
            build_native_plan({"engine":"strata","cmd":["py","strata.py","launch","--context","256k"],"cwd":None},api_port=8080,context=262144)

    def test_manifest_preserves_long_context_and_native_engine_args(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)
            (config / "engines.json").write_text(json.dumps({"engines": []}), encoding="utf-8")
            (config / "models.json").write_text(json.dumps({"models": [
                {"id": "long", "engine": "basalt", "ctx_tokens": 240000,
                 "cmd": ["basalt.exe", "serve", "--config", "config-long.json", "--port", "8080", "--reasoning-effort", "none"], "cwd": None},
                {"id": "compact", "engine": "strata", "ctx_tokens": 262144,
                 "cmd": ["py", "-3", "strata.py", "launch", "--model-path", "x.strata", "--context", "256k", "--kv", "int8", "--vision", "off", "--ple", "q4", "--effort", "off", "--port", "8080", "--access", "local", "--no-tui", "--yes"], "cwd": None},
            ]}), encoding="utf-8")
            models = {model.id: model for model in EngineRegistry(config).models()}
        sc117 = models["long"]
        self.assertEqual(sc117.context_tokens, 240000)
        basalt_plan = build_native_plan(sc117.raw, api_port=8080, context=131072)
        self.assertTrue(any(arg.endswith("config-long.json") for arg in basalt_plan.argv))
        self.assertIn("--reasoning-effort", basalt_plan.argv)
        self.assertEqual(basalt_plan.argv, sc117.command)
        strata = models["compact"]
        self.assertEqual(strata.context_tokens, 262144)
        strata_plan = build_native_plan(strata.raw, api_port=8080, context=131072)
        self.assertIn("256k", strata_plan.argv)
        self.assertIn("q4", strata_plan.argv)

    def test_context_placeholder_is_resolved_without_shell(self):
        plan = build_native_plan({"engine":"llama.cpp","cmd":["server.exe","-c","{ctx}"],"cwd":None},api_port=8080,context=131072)
        self.assertEqual(plan.argv,("server.exe","-c","131072"))

if __name__ == "__main__": unittest.main()
