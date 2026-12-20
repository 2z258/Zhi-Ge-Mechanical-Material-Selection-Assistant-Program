"""第三轮低风险改进的回归测试：零件族性能下限、分层完整度、信任门控重排、
权重敏感性、强度校核适用条件文档。"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (
    score_materials, get_part_profile, load_weights, recommend, weight_sensitivity,
    recommendation_grade, check_assumptions, _apply_trust, _trust_breakdown,
    _data_quality_breakdown, PART_PERFORMANCE_FLOORS, CHECK_ASSUMPTIONS,
)
from data import import_data

WP = ROOT / "rules" / "weights.json"


class PerformanceFloorTests(unittest.TestCase):
    def test_below_floor_flagged_and_grade_capped(self):
        prof = get_part_profile("轴")
        mat = {"name": "低韧高强", "yield_strength_mpa": 1000.0, "tensile_strength_mpa": 1100.0,
               "fatigue_strength_mpa": 100.0, "elongation_percent": 5.0, "hardness": "300 HB",
               "elastic_modulus_gpa": 206.0, "density_g_cm3": 7.85, "temperature_max_c": 400.0,
               "price_cny_per_kg": 10.0}
        ranked, _ = score_materials([mat], {"part_type": "轴"}, load_weights(WP), profile=prof)
        item = ranked[0]
        flagged = {b["metric"] for b in item["below_threshold"]}
        self.assertIn("fatigue", flagged)
        self.assertIn("ductility", flagged)
        grade = recommendation_grade(item)
        self.assertLessEqual(grade["level"], 1)
        self.assertTrue(any("下限" in r for r in grade["reasons"]))

    def test_missing_floor_data_reported_as_threshold_gap(self):
        prof = get_part_profile("齿轮")
        mat = {"name": "缺疲劳", "tensile_strength_mpa": 900.0, "yield_strength_mpa": 700.0,
               "hardness": "250 HB", "elastic_modulus_gpa": 206.0, "density_g_cm3": 7.85,
               "temperature_max_c": 400.0, "price_cny_per_kg": 9.0}
        ranked, _ = score_materials([mat], {"part_type": "齿轮"}, load_weights(WP), profile=prof)
        item = ranked[0]
        self.assertIn("fatigue", item["threshold_gaps"])
        self.assertTrue(any("门槛" in w for w in item["warnings"]))

    def test_every_family_floor_keys_are_known_metrics(self):
        known = set(PART_PERFORMANCE_FLOORS)
        self.assertIn("shaft", known)
        self.assertIn("gear", known)
        for fam, floors in PART_PERFORMANCE_FLOORS.items():
            for metric, floor in floors.items():
                self.assertIsInstance(metric, str)
                self.assertGreater(floor, 0, fam)


class TieredCompletenessTests(unittest.TestCase):
    def test_critical_vs_aux_split(self):
        prof = get_part_profile("齿轮")
        mat = {"name": "缺疲劳", "tensile_strength_mpa": 900.0, "yield_strength_mpa": 700.0,
               "hardness": "250 HB", "elastic_modulus_gpa": 206.0, "density_g_cm3": 7.85,
               "temperature_max_c": 400.0, "price_cny_per_kg": 9.0}
        ranked, _ = score_materials([mat], {"part_type": "齿轮"}, load_weights(WP), profile=prof)
        item = ranked[0]
        self.assertIsNotNone(item["critical_completeness"])
        self.assertIsNotNone(item["aux_completeness"])
        self.assertLess(item["critical_completeness"], 100.0)
        self.assertGreaterEqual(item["tiered_completeness"], 0.0)
        self.assertLessEqual(item["tiered_completeness"], 100.0)


class TrustGatingTests(unittest.TestCase):
    def test_trust_penalties_and_decision_score(self):
        item = {"rank_score": 80.0, "score": 80.0, "completeness": 90.0,
                "tiered_completeness": 90.0, "source_confidence": 90,
                "below_threshold": [{"metric": "fatigue", "label": "疲劳强度", "value": 100, "floor": 200}],
                "estimated_fields": ["strength"],
                "strength_check": {"status": "合格", "check_mode": "enforce"}}
        trust, factors = _trust_breakdown(item)
        dq, dq_factors = _data_quality_breakdown(item)
        self.assertLess(trust, 1.0)
        self.assertGreaterEqual(trust, 0.35)
        self.assertIn("below_threshold", factors)
        # 估算参数归入数据质量层，不再在工程风险层重复扣分
        self.assertIn("estimated", dq_factors)
        self.assertNotIn("estimated", factors)
        self.assertLess(dq, 0.9 * 0.9)
        _apply_trust(item)
        self.assertEqual(item["trust"], trust)
        self.assertEqual(item["data_quality"], dq)
        self.assertEqual(item["engineering_risk"], trust)
        self.assertAlmostEqual(item["decision_score"], round(80.0 * trust, 2))

    def test_recommend_reranks_low_trust(self):
        tmp = tempfile.TemporaryDirectory()
        db = Path(tmp.name) / "materials.db"
        conn = sqlite3.connect(db)
        try:
            import_data.init_db(conn)
            import_data._insert(conn, {
                "section": 1, "name": "A_高强低韧", "grade": "A1", "category": "金属材料",
                "yield_strength_mpa": 1000, "tensile_strength_mpa": 1100,
                "elastic_modulus_gpa": 206, "density_g_cm3": 7.85, "hardness": "300 HB",
                "elongation_percent": 5, "fatigue_strength_mpa": 100,
                "temperature_max_c": 400, "price_cny_per_kg": 10, "raw_text": "t", "source": "test",
            })
            import_data._insert(conn, {
                "section": 1, "name": "B_均衡", "grade": "B1", "category": "金属材料",
                "yield_strength_mpa": 600, "tensile_strength_mpa": 800,
                "elastic_modulus_gpa": 206, "density_g_cm3": 7.85, "hardness": "250 HB",
                "elongation_percent": 16, "fatigue_strength_mpa": 300,
                "temperature_max_c": 400, "price_cny_per_kg": 12, "raw_text": "t", "source": "test",
            })
            conn.commit()
            ranked, _, _, _ = recommend(str(db), str(WP), {"part_type": "轴"})
            self.assertGreaterEqual(len(ranked), 2)
            self.assertEqual(ranked[0]["material"]["name"], "B_均衡")
            scores = [r["decision_score"] for r in ranked]
            self.assertEqual(scores, sorted(scores, reverse=True))
            a = next(r for r in ranked if r["material"]["name"] == "A_高强低韧")
            self.assertGreater(a["rank_score"], a["decision_score"])
            self.assertLess(a["trust"], 1.0)
        finally:
            conn.close()
            tmp.cleanup()


class WeightSensitivityTests(unittest.TestCase):
    def test_sensitivity_shape(self):
        tmp = tempfile.TemporaryDirectory()
        db = Path(tmp.name) / "materials.db"
        conn = sqlite3.connect(db)
        try:
            import_data.init_db(conn)
            import_data._insert(conn, {
                "section": 1, "name": "S1", "grade": "S1", "category": "金属材料",
                "yield_strength_mpa": 900, "tensile_strength_mpa": 1000,
                "elastic_modulus_gpa": 206, "density_g_cm3": 7.85, "hardness": "280 HB",
                "elongation_percent": 14, "fatigue_strength_mpa": 320,
                "temperature_max_c": 400, "price_cny_per_kg": 8, "raw_text": "t", "source": "test",
            })
            import_data._insert(conn, {
                "section": 1, "name": "S2", "grade": "S2", "category": "金属材料",
                "yield_strength_mpa": 700, "tensile_strength_mpa": 850,
                "elastic_modulus_gpa": 206, "density_g_cm3": 7.85, "hardness": "240 HB",
                "elongation_percent": 18, "fatigue_strength_mpa": 300,
                "temperature_max_c": 400, "price_cny_per_kg": 6, "raw_text": "t", "source": "test",
            })
            conn.commit()
            sens = weight_sensitivity(str(db), str(WP), {"part_type": "轴"}, top=2, samples=6)
            self.assertGreaterEqual(sens["candidates"], 2)
            for key in ("top1_stability", "top_overlap", "spearman", "stability_label", "per_metric"):
                self.assertIn(key, sens)
            self.assertGreaterEqual(sens["top1_stability"], 0.0)
            self.assertLessEqual(sens["top1_stability"], 1.0)
            self.assertIsNotNone(sens["most_influential"])
            self.assertIn(sens["most_influential"], sens["per_metric"])
        finally:
            conn.close()
            tmp.cleanup()


class CheckAssumptionTests(unittest.TestCase):
    def test_all_existing_checks_documented(self):
        for key in ("threshold", "shaft_torsion", "bolt_tension", "beam_bending"):
            doc = check_assumptions(key)
            self.assertIsNotNone(doc, key)
            for field in ("name", "applies", "assumptions", "not_applies"):
                self.assertTrue(doc[field], (key, field))
        self.assertIsNone(check_assumptions("unknown"))
        self.assertEqual(set(CHECK_ASSUMPTIONS), {"threshold", "shaft_torsion", "bolt_tension", "beam_bending"})


if __name__ == "__main__":
    unittest.main()
