import unittest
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

    def test_context_placeholder_is_resolved_without_shell(self):
        plan = build_native_plan({"engine":"llama.cpp","cmd":["server.exe","-c","{ctx}"],"cwd":None},api_port=8080,context=131072)
        self.assertEqual(plan.argv,("server.exe","-c","131072"))

if __name__ == "__main__": unittest.main()
