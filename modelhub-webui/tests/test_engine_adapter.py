import tempfile
import unittest
from pathlib import Path

from modelhub_core.engines.adapter import ManifestCommandAdapter
from modelhub_core.engines.registry import EngineRecord, ModelRecord


class ManifestCommandAdapterTests(unittest.TestCase):
    def setUp(self):
        self.engine = EngineRecord("basalt", "Basalt", "local", "C:/Basalt", "", 8080, "", {})
        self.model = ModelRecord(
            "sc117", "SC117", "basalt", "D:/models/sc117.basalt",
            ("C:/Basalt/bin/basalt.exe", "serve", "--config", "config-sc117.json"),
            "C:/Basalt", 240000, {"vendor": "preserved"}
        )

    def test_launch_plan_preserves_native_arguments_and_disables_shell(self):
        plan = ManifestCommandAdapter("basalt").build_launch_plan(self.engine, self.model)
        self.assertEqual(plan.argv, self.model.command)
        self.assertEqual(plan.working_directory, "C:/Basalt")
        self.assertIs(plan.subprocess_options()["shell"], False)

    def test_adapter_refuses_engine_mismatch(self):
        with self.assertRaises(ValueError):
            ManifestCommandAdapter("strata").build_launch_plan(self.engine, self.model)

    def test_adapter_refuses_model_without_command(self):
        model = ModelRecord("draft", "Draft", "basalt", "", None, None, None, {})
        with self.assertRaises(ValueError):
            ManifestCommandAdapter("basalt").build_launch_plan(self.engine, model)


if __name__ == "__main__":
    unittest.main()
