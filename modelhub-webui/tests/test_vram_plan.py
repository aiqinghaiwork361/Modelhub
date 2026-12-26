import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modelhub_core.services import settings as settings_service
from modelhub_core.services import vram_plan
from modelhub_core.services.model_registration import build_launch, refresh_generated_command

MOE_20G = {"size_gib": 20, "layers": 40, "moe": True, "experts": 256}
DENSE_20G = {"size_gib": 20, "layers": 40}


def err(msg, hint):
    return {"ok": False, "error": msg, "hint": hint}


def validate(body, current=None):
    return settings_service.validate(
        body, current=current or {}, presets={}, web_port=8901, error_factory=err)


class PresetReserveTest(unittest.TestCase):
    def test_preset_reserves(self):
        for preset, reserve in (("max", 200), ("balanced", 1024), ("safe", 2048)):
            result = vram_plan.plan(DENSE_20G, 8192, 0, {"vram": {"preset": preset}}, ctx=32768)
            self.assertEqual(result["reserve_mb"], reserve)
            self.assertEqual(result["usable_mb"], 8192 - reserve)

    def test_manual_reserve_and_budget_cap(self):
        result = vram_plan.plan(DENSE_20G, 8192, 0,
                                {"vram": {"preset": "manual", "reserve_mb": 512, "budget_mb": 4096}},
                                ctx=32768)
        self.assertEqual(result["reserve_mb"], 512)
        self.assertEqual(result["usable_mb"], 4096)

    def test_manual_budget_over_total_clamped_with_warning(self):
        result = vram_plan.plan(DENSE_20G, 8192, 0,
                                {"vram": {"preset": "manual", "reserve_mb": 200, "budget_mb": 99999}},
                                ctx=32768)
        self.assertEqual(result["usable_mb"], 7992)
        self.assertTrue(any("超过" in w for w in result["warnings"]))

    def test_used_beyond_reserve_eats_budget(self):
        within = vram_plan.plan(DENSE_20G, 8192, 150, {"vram": {"preset": "max"}}, ctx=32768)
        beyond = vram_plan.plan(DENSE_20G, 8192, 1200, {"vram": {"preset": "max"}}, ctx=32768)
        self.assertEqual(within["usable_mb"], 7992)
        self.assertEqual(beyond["usable_mb"], 7992 - 1000)

    def test_off_and_unknown_total_give_no_ngl(self):
        off = vram_plan.plan(DENSE_20G, 8192, 0, {"vram": {"preset": "off"}}, ctx=32768)
        self.assertIsNone(off["ngl"])
        unknown = vram_plan.plan(DENSE_20G, None, None, {}, ctx=32768)
        self.assertIsNone(unknown["ngl"])
        self.assertTrue(any("总显存" in w for w in unknown["warnings"]))


class OffloadMathTest(unittest.TestCase):
    def test_max_preset_fills_to_total_minus_reserve(self):
        result = vram_plan.plan(MOE_20G, 8192, 150, {"vram": {"preset": "max"}}, ctx=32768)
        self.assertLessEqual(result["est_vram_mb"], 8192 - 200)
        self.assertGreater(result["est_vram_mb"], 8192 - 200 - 512)
        self.assertEqual(result["overhead_mb"], 512)  # charged inside the budget

    def test_ngl_capped_at_layers_plus_one(self):
        result = vram_plan.plan({"size_gib": 4, "layers": 32}, 24576, 0,
                                {"vram": {"preset": "max"}}, ctx=32768)
        self.assertEqual(result["ngl"], 33)
        self.assertEqual(result["est_ram_mb"], 0)

    def test_ngl_zero_when_budget_tiny(self):
        result = vram_plan.plan(DENSE_20G, 1024, 0, {"vram": {"preset": "safe"}}, ctx=32768)
        self.assertEqual(result["ngl"], 0)
        self.assertEqual(result["args"]["llama.cpp"], ["-ngl", "0"])

    def test_moe_uses_n_cpu_moe_with_full_ngl(self):
        result = vram_plan.plan(MOE_20G, 8192, 0, {"vram": {"preset": "max"}}, ctx=32768)
        self.assertEqual(result["ngl"], 41)
        self.assertGreater(result["n_cpu_moe"], 0)
        self.assertLess(result["n_cpu_moe"], 40)
        self.assertEqual(result["args"]["llama.cpp"],
                         ["-ngl", "41", "--n-cpu-moe", str(result["n_cpu_moe"])])

    def test_moe_all_experts_fit_no_cpu_moe(self):
        result = vram_plan.plan(MOE_20G, 49152, 0, {"vram": {"preset": "max"}}, ctx=32768)
        self.assertEqual(result["n_cpu_moe"], 0)
        self.assertEqual(result["args"]["llama.cpp"], ["-ngl", "41"])

    def test_dense_partial_ngl(self):
        result = vram_plan.plan(DENSE_20G, 8192, 0, {"vram": {"preset": "max"}}, ctx=32768)
        self.assertGreater(result["ngl"], 0)
        self.assertLess(result["ngl"], 41)
        self.assertIsNone(result["n_cpu_moe"])
        self.assertLessEqual(result["est_vram_mb"], result["usable_mb"])

    def test_unknown_layers_estimated_and_flagged(self):
        result = vram_plan.plan({"size_gib": 20}, 8192, 0, {"vram": {"preset": "max"}}, ctx=32768)
        self.assertTrue(result["estimated_layers"])
        self.assertEqual(result["total_layers"], vram_plan.estimate_layers(20))
        self.assertTrue(any("估算" in w for w in result["warnings"]))

    def test_kv_type_scales_kv_estimate(self):
        f16 = vram_plan.plan(DENSE_20G, 8192, 0, {}, ctx=32768, kv_type="f16")
        q8 = vram_plan.plan(DENSE_20G, 8192, 0, {}, ctx=32768, kv_type="q8_0")
        self.assertEqual(q8["kv_total_mb"], f16["kv_total_mb"] // 2)
        self.assertGreaterEqual(q8["ngl"], f16["ngl"])

    def test_basalt_strata_get_suggestion_not_args(self):
        result = vram_plan.plan({**MOE_20G, "engine": "basalt"}, 8192, 0,
                                {"vram": {"preset": "max"}}, ctx=32768)
        for engine in ("basalt", "strata"):
            self.assertEqual(result["args"][engine]["suggested_vram_budget_mb"], 7992)
            self.assertIn("不改", result["args"][engine]["note"])


class ApplyArgsTest(unittest.TestCase):
    def test_replaces_existing_flags(self):
        cmd = ["llama-server", "-m", "x.gguf", "-ngl", "99", "--cpu-moe", "3", "--port", "8080"]
        out = vram_plan.apply_llama_args(cmd, {"ngl": 20, "n_cpu_moe": 5})
        self.assertEqual(out, ["llama-server", "-m", "x.gguf", "-ngl", "20",
                               "--port", "8080", "--n-cpu-moe", "5"])

    def test_appends_when_missing_and_drops_cpu_moe(self):
        out = vram_plan.apply_llama_args(["llama-server", "--n-cpu-moe=9"], {"ngl": 0, "n_cpu_moe": None})
        self.assertEqual(out, ["llama-server", "-ngl", "0"])

    def test_no_ngl_plan_leaves_cmd_unchanged(self):
        cmd = ["llama-server", "-ngl", "99"]
        self.assertEqual(vram_plan.apply_llama_args(cmd, {"ngl": None}), cmd)


class SettingsValidationTest(unittest.TestCase):
    def test_preset_normalizes_reserve(self):
        clean, error = validate({"vram": {"preset": "balanced", "reserve_mb": 9999 - 9000}})
        self.assertIsNone(error)
        self.assertEqual(clean["vram"], {"preset": "balanced", "reserve_mb": 1024, "budget_mb": 0})

    def test_manual_round_trip_and_merge(self):
        clean, error = validate({"vram": {"preset": "manual", "reserve_mb": 300, "budget_mb": 6000}})
        self.assertIsNone(error)
        self.assertEqual(clean["vram"]["reserve_mb"], 300)
        clean2, error2 = validate({"vram": {"budget_mb": 0}}, current={"vram": clean["vram"]})
        self.assertIsNone(error2)
        self.assertEqual(clean2["vram"], {"preset": "manual", "reserve_mb": 300, "budget_mb": 0})

    def test_out_of_range_and_bad_preset_rejected(self):
        for body in ({"vram": {"preset": "manual", "reserve_mb": 8193}},
                     {"vram": {"preset": "manual", "reserve_mb": -1}},
                     {"vram": {"preset": "manual", "budget_mb": 262145}},
                     {"vram": {"preset": "turbo"}},
                     {"vram": {"preset": "manual", "reserve_mb": True}},
                     {"vram": "max"}):
            clean, error = validate(body)
            self.assertIsNotNone(error, body)


class LaunchIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.model = Path(self.tmp.name) / "demo.gguf"
        self.model.write_bytes(b"\0" * 1024)

    def tearDown(self):
        self.tmp.cleanup()

    def test_gguf_cmd_gets_ngl_and_cpu_moe(self):
        launch = build_launch(self.model, {"vram": {"preset": "max"}}, [],
                              model_meta=dict(MOE_20G), vram_total_mb=8192)
        self.assertIn("-ngl", launch["cmd"])
        self.assertIn("--n-cpu-moe", launch["cmd"])
        self.assertNotIn("vram_warning", launch)

    def test_unknown_total_leaves_cmd_and_warns(self):
        launch = build_launch(self.model, {"vram": {"preset": "max"}}, [],
                              model_meta=dict(MOE_20G), vram_total_mb=None)
        self.assertNotIn("-ngl", launch["cmd"])
        self.assertIn("总显存", launch["vram_warning"])

    def test_off_leaves_cmd_alone(self):
        launch = build_launch(self.model, {"vram": {"preset": "off"}}, [],
                              model_meta=dict(MOE_20G), vram_total_mb=8192)
        self.assertNotIn("-ngl", launch["cmd"])
        self.assertNotIn("vram_warning", launch)

    def test_basalt_cmd_not_rewritten(self):
        basalt = Path(self.tmp.name) / "demo.basalt"
        basalt.write_bytes(b"\0" * 1024)
        launch = build_launch(basalt, {"vram": {"preset": "max"}}, [],
                              model_meta=dict(MOE_20G), vram_total_mb=8192)
        self.assertNotIn("-ngl", launch["cmd"])
        self.assertEqual(launch["vram_plan"]["args"]["basalt"]["suggested_vram_budget_mb"], 7992)

    def test_refresh_persists_warning_then_clears(self):
        model = {"id": "m1", "file": str(self.model), "cmd": None, "cmd_generated": True,
                 **MOE_20G}
        self.assertTrue(refresh_generated_command(model, {"vram": {"preset": "max"}}, []))
        self.assertIn("总显存", model["vram_warning"])
        self.assertTrue(refresh_generated_command(
            model, {"vram": {"preset": "max"}}, [], vram_total_mb=8192))
        self.assertEqual(model["vram_warning"], "")
        self.assertIn("-ngl", model["cmd"])


if __name__ == "__main__":
    unittest.main()
