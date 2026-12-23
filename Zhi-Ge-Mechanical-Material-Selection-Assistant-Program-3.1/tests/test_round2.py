"""第二轮算法新增能力的回归测试：校核模式/输入校验、梁截面、硬度、固定目标归一化、
分组限权、推荐等级、零件适用性、排名对比、统一来源与材料状态记录。"""
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (
    score_materials, evaluate_strength_check, beam_section_modulus, validate_strength_spec,
    strength_check_mode, recommendation_grade, material_applicability, compare_results,
    _grouped_weights, analyze_requirements, get_part_profile, _source_model, _strength_info,
    recommend, strength_check_display, load_weights,
)

DB = ROOT / "data" / "materials.db"
WP = ROOT / "rules" / "weights.json"

SHAFT = {"yield_strength_mpa": 355.0, "tensile_strength_mpa": 600.0, "elastic_modulus_gpa": 206.0,
         "density_g_cm3": 7.85, "hardness": "200 HB", "elongation_percent": 16.0,
         "fatigue_strength_mpa": 275.0, "temperature_max_c": 400.0, "price_cny_per_kg": 5.0}


class StrengthModesTests(unittest.TestCase):
    def test_default_mode_is_enforce_when_spec_present(self):
        self.assertEqual(strength_check_mode(spec={"type": "shaft_torsion"}), "enforce")
        self.assertEqual(strength_check_mode(req={"strength_check": {"type": "shaft_torsion"}}), "enforce")

    def test_alias_modes(self):
        self.assertEqual(strength_check_mode(spec={"type": "x", "mode": "参考校核"}), "reference")
        self.assertEqual(strength_check_mode(spec={"type": "x", "mode": "强制校核"}), "enforce")
        self.assertEqual(strength_check_mode(spec={"type": "x", "mode": "普通初选"}), "initial")

    def test_negative_torque_uses_abs(self):
        prof = get_part_profile("轴")
        spec = {"type": "shaft_torsion", "torque_nm": -100.0, "diameter_mm": 20.0,
                "safety_factor_req": 1.5, "keyway_factor": 1.0}
        sc = evaluate_strength_check(SHAFT, spec, prof, mode="enforce")
        self.assertEqual(sc["status"], "合格")
        self.assertGreater(sc["calculated_stress"], 0)

    def test_invalid_inputs_rejected(self):
        prof = get_part_profile("轴")
        for bad in [{"type": "shaft_torsion", "torque_nm": 100, "diameter_mm": 0},
                    {"type": "shaft_torsion", "torque_nm": 100, "diameter_mm": "NaN"},
                    {"type": "shaft_torsion", "torque_nm": 100, "diameter_mm": 30, "safety_factor_req": -1}]:
            sc = evaluate_strength_check(SHAFT, bad, prof, mode="enforce")
            self.assertEqual(sc["status"], "输入无效", bad)

    def test_reference_keeps_incomplete_as_not_checked(self):
        spec = {"type": "shaft_torsion", "torque_nm": "", "diameter_mm": 20, "safety_factor_req": 1.5}
        sc = evaluate_strength_check(SHAFT, spec, get_part_profile("轴"), mode="reference")
        self.assertEqual(sc["status"], "未校核")
        self.assertIn("扭矩", sc["missing"])

    def test_estimated_basis_flagged(self):
        info = _strength_info({"yield_strength_mpa": None, "tensile_strength_mpa": 800.0})
        self.assertTrue(info["estimated"])
        self.assertEqual(info["value"], 320.0)
        self.assertEqual(info["basis_used"], "tensile_fallback")

    def test_validate_spec_reports_missing(self):
        out = validate_strength_spec({"type": "shaft_torsion", "torque_nm": "", "diameter_mm": ""})
        self.assertIn("扭矩", out["missing"])


class BeamSectionTests(unittest.TestCase):
    def test_rect(self):
        out = beam_section_modulus("rect", width_mm=20, height_mm=100)
        self.assertAlmostEqual(out["section_modulus_mm3"], 20 * 100 ** 2 / 6, places=2)
        self.assertEqual(out["label"], "矩形")

    def test_circle(self):
        out = beam_section_modulus("circle", diameter_mm=30)
        self.assertAlmostEqual(out["section_modulus_mm3"], 3.141592653589793 * 30 ** 3 / 32, places=2)

    def test_hollow_inner_must_be_smaller(self):
        out = beam_section_modulus("hollow_circle", outer_diameter_mm=30, inner_diameter_mm=40)
        self.assertIsNone(out["section_modulus_mm3"])
        self.assertIn("空心圆内径必须小于外径", out["errors"])

    def test_custom_passthrough(self):
        out = beam_section_modulus("custom", section_modulus_mm3=5000)
        self.assertEqual(out["section_modulus_mm3"], 5000.0)


class RequirementsTests(unittest.TestCase):
    def test_hardness_text_and_bounds(self):
        a = analyze_requirements({"must_have": ["硬度>=200HB"], "hardness_max": 300})
        self.assertEqual(a["hardness_min"], 200.0)
        self.assertEqual(a["hardness_max"], 300.0)
        self.assertIn("硬度>=200HB", a["hardness_tokens"])

    def test_unsupported_condition_becomes_pending_message(self):
        a = analyze_requirements({"must_have": ["必须耐腐蚀"]})
        self.assertTrue(a["unsupported"])
        self.assertIn("暂不支持自动筛选", a["unsupported"][0]["message"])

    def test_invalid_temperature_raises(self):
        from core import hard_filter
        with self.assertRaises(ValueError):
            hard_filter([{"name": "X", "temperature_max_c": "abc"}], {"temperature": "abc"})

    def test_invalid_hardness_bounds_raise(self):
        with self.assertRaises(ValueError):
            analyze_requirements({"hardness_min": "abc"})
        with self.assertRaises(ValueError):
            analyze_requirements({"hardness_min": 300, "hardness_max": 100})


class NormalizationTests(unittest.TestCase):
    def test_fixed_targets_independent_of_pool(self):
        solo, _ = score_materials([{"name": "A", "tensile_strength_mpa": 600}],
                                  {"part_type": "其他"}, {"base": {"strength": 5}, "part_types": {}, "loads": {}})
        pool, _ = score_materials([{"name": "A", "tensile_strength_mpa": 600},
                                   {"name": "Extreme", "tensile_strength_mpa": 9000},
                                   {"name": "Tiny", "tensile_strength_mpa": 1}],
                                  {"part_type": "其他"}, {"base": {"strength": 5}, "part_types": {}, "loads": {}})
        rowA_solo = next(x for x in solo if x["material"]["name"] == "A")
        rowA_pool = next(x for x in pool if x["material"]["name"] == "A")
        sa = next(d for d in rowA_solo["details"] if d["metric"] == "strength")["score"]
        pa = next(d for d in rowA_pool["details"] if d["metric"] == "strength")["score"]
        self.assertEqual(sa, pa)  # 固定目标，候选池加极端值不影响他人评分
        self.assertEqual(sa, 40.0)

    def test_grouped_weight_caps_strength_family(self):
        _, info = _grouped_weights({"strength": 5, "hardness": 5, "fatigue": 5, "cost": 2})
        fam = next(g for g in info if g["key"] == "strength_family")
        self.assertTrue(fam["capped"])
        self.assertEqual(fam["original_total"], 15.0)
        self.assertEqual(fam["applied_total"], 10.0)


class GradeAndApplicabilityTests(unittest.TestCase):
    base = {"score": 85.0, "completeness": 90.0, "critical_gaps": [], "source_confidence": 80,
            "source_conflicts": [], "condition_status": "调质", "estimated_fields": [],
            "material_state_status": "已记录", "strength_check": {"status": "合格", "mode": "enforce"}}

    def test_clean_is_A(self):
        self.assertEqual(recommendation_grade(self.base)["grade"], "A")

    def test_estimated_caps_to_B(self):
        g = recommendation_grade({**self.base, "estimated_fields": ["strength"]})
        self.assertEqual(g["grade"], "B")
        self.assertTrue(any("估算" in r for r in g["reasons"]))

    def test_unknown_condition_caps(self):
        self.assertEqual(recommendation_grade({**self.base, "condition_status": "未知"})["grade"], "C")

    def test_multi_state_caps(self):
        g = recommendation_grade({**self.base, "material_state_status": "多状态需确认"})
        self.assertLessEqual(g["grade"], "B")
        self.assertTrue(any("状态" in r for r in g["reasons"]))

    def test_applicability_basis(self):
        app = material_applicability(dict(SHAFT, name="45"), get_part_profile("轴"), self.base)
        self.assertIn(app["level"], ("applicable", "conditional"))
        self.assertTrue(app["basis"])

    def test_applicability_review_when_critical_gap(self):
        app = material_applicability({"name": "X"}, get_part_profile("齿轮"),
                                     {"critical_gaps": ["fatigue"]})
        self.assertEqual(app["level"], "review")

    def test_compare_text(self):
        a = {"material": {"name": "X"}, "rank_score": 70.0, "score": 70.0, "completeness": 100.0,
             "details": [{"metric": "strength", "contribution": 50.0, "score": 80.0}]}
        b = {"material": {"name": "Y"}, "rank_score": 60.0, "score": 60.0, "completeness": 100.0,
             "details": [{"metric": "strength", "contribution": 35.0, "score": 60.0}]}
        text = compare_results(a, b)
        self.assertIn("领先", text)
        self.assertIn("10.00", text)


class SourceAndStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def test_material_states_table_present(self):
        n = self.conn.execute("select count(*) from material_states").fetchone()[0]
        self.assertGreaterEqual(n, 470)

    def test_source_model_exposes_states_and_confidence(self):
        rows = [dict(r) for r in self.conn.execute("select * from materials limit 5")]
        recs = _source_model(rows, self.conn)
        for rec in recs:
            self.assertIn("material_states", rec)
            self.assertIsInstance(rec["material_states"], list)
            self.assertIn(rec.get("material_state_status"), ("已记录", "未记录", "多状态需确认"))
            self.assertIsNotNone(rec.get("source_confidence"))

    def test_live_recommend_carries_new_metadata(self):
        ranked, pending, rejected, _ = recommend(
            db_path=str(DB), weights_path=str(WP),
            req={"part_type": "轴", "temperature": 100}, top=5)
        self.assertTrue(ranked)
        for x in ranked:
            self.assertIn("recommendation_grade", x)
            self.assertIn("applicability", x)
            self.assertIn(x["recommendation_grade"]["grade"], ("A", "B", "C", "D"))
        self.assertTrue(any(x.get("comparison_text") for x in ranked[1:]))


if __name__ == "__main__":
    unittest.main()
