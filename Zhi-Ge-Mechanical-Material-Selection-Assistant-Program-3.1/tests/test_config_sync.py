import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import desktop
from core import (DB_PATH, FIELD_MAP, METRICS, QUANTIFIED_METRICS, UNQUANTIFIED_METRICS, effective_weights,
                  get_part_profile, load_weights)
from data import import_data

WEIGHTS_PATH = ROOT / "rules" / "weights.json"


class ConfigSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.weights = load_weights(WEIGHTS_PATH)

    def test_weights_only_use_known_metrics(self):
        self.assertEqual(set(self.weights["base"]), set(METRICS))
        self.assertTrue(all(isinstance(v, int) and 0 < v <= 5
                            for v in self.weights["base"].values()))
        for section in ("part_types", "loads"):
            self.assertTrue(self.weights.get(section), section)
            for name, extra in self.weights[section].items():
                self.assertIsInstance(extra, dict, f"{section}.{name}")
                unknown = set(extra) - set(METRICS)
                self.assertFalse(unknown, f"{section}.{name} 含未知指标 {unknown}")
                self.assertTrue(all(isinstance(w, int) and 0 < w <= 5
                                    for w in extra.values()), f"{section}.{name}")

    def test_unquantified_metrics_are_reference_only(self):
        self.assertEqual(len(UNQUANTIFIED_METRICS), 17)
        self.assertEqual(set(UNQUANTIFIED_METRICS) | (set(METRICS) & QUANTIFIED_METRICS), set(METRICS))
        self.assertEqual(set(UNQUANTIFIED_METRICS) & QUANTIFIED_METRICS, set())
        shaft = get_part_profile("轴")
        w = effective_weights({"part_type": "轴", "weights": {"wear": 5, "corrosion": 5, "strength": 4}},
                              self.weights, shaft)
        self.assertEqual(w["strength"], 4)
        self.assertEqual(w["wear"], shaft["weights"]["wear"])
        self.assertEqual(w["corrosion"], shaft["weights"]["corrosion"])

    def test_desktop_groups_cover_quantified_metrics_once(self):
        flat = [k for items in desktop.GROUPS.values() for k, _ in items]
        self.assertEqual(len(flat), len(set(flat)))
        self.assertEqual(set(flat), set(FIELD_MAP))
        self.assertTrue(set(flat) <= set(QUANTIFIED_METRICS))
        self.assertFalse(set(flat) & set(UNQUANTIFIED_METRICS))
        for items in desktop.GROUPS.values():
            for _, label in items:
                self.assertTrue(label.strip())

    def test_desktop_perf_levels_default_to_auto_match(self):
        self.assertEqual(desktop.LEVELS[0], desktop.AUTO_LEVEL)
        self.assertEqual(desktop.AUTO_LEVEL, "自动匹配")
        self.assertEqual(desktop.LEVELS[1:], list(desktop.LEVEL_W))
        self.assertEqual(desktop.LEVEL_W["不考虑"], 0)
        self.assertNotIn("自动匹配", desktop.LEVEL_W)
        self.assertTrue(all(0 <= v <= 5 for v in desktop.LEVEL_W.values()))

    def test_desktop_build_explicit_weights(self):
        self.assertEqual(desktop.build_explicit_weights({}), {})
        self.assertEqual(desktop.build_explicit_weights({"cost": desktop.AUTO_LEVEL}), {})
        self.assertEqual(desktop.build_explicit_weights({"cost": "不考虑"}), {"cost": 0})
        self.assertEqual(
            desktop.build_explicit_weights({"cost": "不考虑", "strength": "较高", "wear": "不考虑",
                                            "machinability": "不考虑"}),
            {"cost": 0, "strength": 4})
        self.assertEqual(desktop.build_explicit_weights({"cost": "未知档位"}), {})
        self.assertEqual(desktop.build_explicit_weights({"cost": None}), {})

    def test_desktop_param_display_covers_enriched_fields(self):
        keys = [k for k, _, _ in desktop.PARAM_SPECS]
        for key in ("tensile_strength_mpa", "yield_strength_mpa", "elastic_modulus_gpa",
                    "hardness", "density_g_cm3", "temperature_max_c", "elongation_percent",
                    "thermal_conductivity_w_mk", "thermal_expansion_um_mk"):
            self.assertIn(key, keys)
        self.assertEqual(desktop._fmt_param(None, "MPa"), "暂无数据")
        self.assertEqual(desktop._fmt_param(50, "HRC"), "50 HRC")
        self.assertEqual(desktop._fmt_param("300 HB", ""), "300 HB")

    def test_desktop_parts_and_loads_exist_in_weights(self):
        for p in desktop.PARTS:
            if p == "自定义…":
                continue
            self.assertIn(p, self.weights["part_types"], p)
        for ld in desktop.LOADS:
            self.assertIn(ld, self.weights["loads"], ld)

    def test_single_database_and_weights_paths(self):
        self.assertEqual(Path(desktop.DB).resolve(), Path(DB_PATH).resolve())
        self.assertEqual(Path(desktop.WEIGHTS).resolve(), WEIGHTS_PATH.resolve())
        self.assertEqual(Path(import_data.DEFAULT_DB).resolve(), Path(DB_PATH).resolve())
        dbs = [p for p in ROOT.rglob("*.db") if "backups" not in p.parts]
        self.assertEqual([p.resolve() for p in dbs], [Path(DB_PATH).resolve()])
        weight_files = [p for p in ROOT.rglob("weights.json") if "__pycache__" not in p.parts]
        self.assertEqual([p.resolve() for p in weight_files], [WEIGHTS_PATH.resolve()])

    def test_obsolete_files_removed(self):
        for name in ("desktop_bridge.py", "desktop_ui_v2.py", "desktop_ui.ps1", "ui.py",
                     "material_engine.py", "import_docx.py", "test_core.py", "weights.json",
                     "engineering_rules.py", "materials.db", "__init__.py",
                     "apply_authoritative_updates.py", "material_update.py", "import_external.py"):
            self.assertFalse((ROOT / name).exists(), name)
        self.assertFalse((ROOT / "rules" / "engineering_rules.py").exists())
        self.assertTrue((ROOT / "data" / "import_external.py").exists())
        self.assertTrue((ROOT / "run.py").exists())

    def test_entry_scripts_call_run_py(self):
        bat = next(ROOT.glob("*.bat"))
        ps1 = next(ROOT.glob("*.ps1"))
        self.assertIn("run.py", bat.read_text(encoding="ascii"))
        self.assertIn("run.py", ps1.read_text(encoding="utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
