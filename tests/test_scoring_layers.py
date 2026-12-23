"""三层评价去重回归：性能 / 数据质量 / 工程风险每项只影响排序一次。"""
import unittest
from pathlib import Path

from core import (
    recommend, recommendation_grade, score_materials, load_weights,
    _apply_trust, _trust_breakdown, _data_quality_breakdown,
)

RULES = Path(__file__).parents[1] / "rules/weights.json"
DB = Path(__file__).parents[1] / "data/materials.db"

DQ_ONLY_KEYS = {"completeness", "source_confidence", "estimated", "source_conflicts"}
RISK_KEYS = {"below_threshold", "condition", "material_state", "strength_check"}


def _base_item(**kw):
    item = {
        "score": 60.0, "performance_score": 60.0, "completeness": 100.0,
        "tiered_completeness": 100.0, "source_confidence": 100,
        "estimated_fields": [], "source_conflicts": [], "critical_gaps": [],
        "below_threshold": [], "threshold_gaps": [],
        "condition_status": "调质", "material_state_status": "单状态",
        "strength_check": {"status": "合格", "check_mode": "enforce"},
    }
    item.update(kw)
    return item


def _grade_from_decision(decision, **kw):
    item = _base_item(**kw)
    item["decision_score"] = decision
    item["data_quality"] = kw.get("data_quality", 1.0)
    item["engineering_risk"] = kw.get("engineering_risk", 1.0)
    item["trust"] = item["engineering_risk"]
    return recommendation_grade(item)


class DataQualityLayerTests(unittest.TestCase):
    def test_completeness_source_estimated_conflicts_only_in_data_quality(self):
        item = _base_item(tiered_completeness=80.0, source_confidence=50,
                          estimated_fields=["strength"], source_conflicts=[{"a": 1}])
        dq, factors = _data_quality_breakdown(item)
        self.assertEqual(set(factors), DQ_ONLY_KEYS)
        expected = round(0.8 * (0.7 + 0.3 * 0.5) * 0.85 * 0.85, 3)
        self.assertEqual(dq, expected)
        trust, risk_factors = _trust_breakdown(item)
        self.assertEqual(trust, 1.0)
        self.assertEqual(risk_factors, {})

    def test_missing_critical_metric_penalized_once_in_ranking(self):
        full = _base_item(tiered_completeness=100.0)
        missing = _base_item(tiered_completeness=60.0, critical_gaps=["fatigue"], score=60.0)
        _apply_trust(full)
        _apply_trust(missing)
        self.assertEqual(full["trust"], 1.0)
        self.assertEqual(missing["trust"], 1.0)
        self.assertEqual(missing["trust_factors"], {})
        self.assertIn("completeness", missing["data_quality_factors"])
        self.assertNotIn("critical_gaps", missing["data_quality_factors"])
        self.assertLess(missing["rank_score"], full["rank_score"])
        self.assertEqual(missing["decision_score"], round(missing["rank_score"] * missing["trust"], 2))
        # 同一风险不在工程风险层重复出现
        for key in RISK_KEYS:
            self.assertNotIn(key, missing["trust_factors"])

    def test_source_confidence_not_double_counted(self):
        low_src = _base_item(source_confidence=0)
        high_src = _base_item(source_confidence=100)
        _apply_trust(low_src)
        _apply_trust(high_src)
        self.assertEqual(low_src["data_quality_factors"]["source_confidence"], 0.7)
        self.assertEqual(low_src["trust"], 1.0)
        self.assertEqual(low_src["trust_factors"], {})
        self.assertEqual(high_src["decision_score"], 60.0)


class EngineeringRiskLayerTests(unittest.TestCase):
    def test_risk_factors_only(self):
        cases = [
            ({"below_threshold": [{"metric": "strength", "label": "强度", "value": 100, "floor": 200}]}, 0.7),
            ({"condition_status": "未知"}, 0.65),
            ({"condition_status": "混合/需确认"}, 0.85),
            ({"material_state_status": "多状态需确认"}, 0.85),
            ({"strength_check": {"status": "不合格"}}, 0.5),
            ({"strength_check": {"status": "输入无效"}}, 0.8),
            ({"strength_check": {"status": "未校核", "estimated": True, "check_mode": "enforce"}}, 0.88),
            ({"strength_check": {"status": "未校核", "check_mode": "enforce"}}, 0.92),
        ]
        for patch, expected in cases:
            item = _base_item(**patch)
            trust, factors = _trust_breakdown(item)
            self.assertAlmostEqual(trust, expected, places=3, msg=str(patch))
            self.assertTrue(set(factors) <= RISK_KEYS, msg=str(patch))
            self.assertFalse(set(factors) & DQ_ONLY_KEYS, msg=str(patch))
            dq, dq_factors = _data_quality_breakdown(item)
            self.assertEqual(dq, 1.0, msg=str(patch))
            self.assertTrue(set(dq_factors) <= DQ_ONLY_KEYS, msg=str(patch))

    def test_risk_combined_clamped_and_decision_formula(self):
        item = _base_item(
            below_threshold=[{"metric": "strength", "label": "强度", "value": 100, "floor": 200}],
            condition_status="未知",
            material_state_status="多状态需确认",
            strength_check={"status": "不合格"},
        )
        trust = _apply_trust(item)
        self.assertEqual(trust, 0.35)
        self.assertEqual(item["trust_factors"], {
            "below_threshold": 0.7, "condition": 0.65,
            "material_state": 0.85, "strength_check": 0.5,
        })
        self.assertEqual(item["data_quality"], 1.0)
        self.assertEqual(item["rank_score"], 60.0)
        self.assertEqual(item["decision_score"], 21.0)
        self.assertEqual(item["engineering_risk"], trust)

    def test_apply_trust_is_idempotent(self):
        item = _base_item(tiered_completeness=70.0, condition_status="未知")
        _apply_trust(item)
        first = (item["rank_score"], item["decision_score"], item["trust"], item["data_quality"])
        _apply_trust(item)
        second = (item["rank_score"], item["decision_score"], item["trust"], item["data_quality"])
        self.assertEqual(first, second)

    def test_apply_trust_derives_rank_score_when_missing(self):
        item = _base_item(tiered_completeness=80.0, source_confidence=100)
        item.pop("performance_score")
        _apply_trust(item)
        self.assertEqual(item["data_quality"], 0.8)
        self.assertEqual(item["rank_score"], 48.0)
        self.assertEqual(item["decision_score"], 48.0)
        self.assertEqual(item["confidence"], item["data_quality"])


class GradeLayerTests(unittest.TestCase):
    def test_grade_thresholds_from_decision_score(self):
        self.assertEqual(_grade_from_decision(62.0)["grade"], "A")
        self.assertEqual(_grade_from_decision(61.99)["grade"], "B")
        self.assertEqual(_grade_from_decision(48.0)["grade"], "B")
        self.assertEqual(_grade_from_decision(47.99)["grade"], "C")
        self.assertEqual(_grade_from_decision(25.0)["grade"], "C")
        self.assertEqual(_grade_from_decision(24.99)["grade"], "D")

    def test_same_decision_same_grade_regardless_of_layer_mix(self):
        # 高数据质量 + 高工程风险 与 低数据质量 + 无工程风险，决策分相同则等级相同
        a = _grade_from_decision(
            55.0, data_quality=0.96, engineering_risk=0.65, condition_status="未知",
            below_threshold=[{"metric": "strength", "label": "强度", "value": 100, "floor": 200}],
        )
        b = _grade_from_decision(
            55.0, data_quality=0.62, engineering_risk=1.0,
            critical_gaps=["fatigue"], estimated_fields=["strength"],
            tiered_completeness=62.0, source_confidence=60,
        )
        self.assertEqual(a["grade"], "B")
        self.assertEqual(b["grade"], "B")
        self.assertNotEqual(a["reasons"], b["reasons"])

    def test_reasons_do_not_change_grade(self):
        plain = _grade_from_decision(70.0, data_quality=1.0, engineering_risk=1.0)
        noisy = _grade_from_decision(
            70.0, data_quality=0.9, engineering_risk=0.9,
            critical_gaps=["fatigue"], estimated_fields=["strength"],
            condition_status="未知", source_confidence=60,
            below_threshold=[{"metric": "fatigue", "label": "疲劳", "value": 100, "floor": 200}],
        )
        self.assertEqual(plain["grade"], "A")
        self.assertEqual(noisy["grade"], "A")
        self.assertTrue(noisy["reasons"])
        self.assertEqual(plain["reasons"], [])

    def test_legacy_result_without_layers_falls_back(self):
        legacy = {
            "score": 64.0, "performance_score": 64.0, "completeness": 100.0,
            "source_confidence": 80, "condition_status": "调质",
            "material_state_status": "单状态", "estimated_fields": [],
            "source_conflicts": [], "critical_gaps": [],
        }
        grade = recommendation_grade(legacy)
        # dq = 1.0 × (0.7+0.3×0.8)=0.94，risk=1.0，决策分 60.16 → B
        self.assertEqual(grade["grade"], "B")
        legacy["condition_status"] = "未知"
        grade2 = recommendation_grade(legacy)
        self.assertLess(64.0 * 0.94 * 0.65, 48.0)
        self.assertEqual(grade2["grade"], "C")


class RecommendIntegrationTests(unittest.TestCase):
    def test_real_ranking_uses_three_layers_consistently(self):
        ranked, pending, rejected, _ = recommend(DB, req={"part_type": "轴"})
        self.assertGreater(len(ranked), 20)
        previous = None
        for x in ranked:
            self.assertAlmostEqual(x["rank_score"], round(x["score"] * x["data_quality"], 1), places=1)
            self.assertEqual(x["confidence"], x["data_quality"])
            self.assertEqual(x["engineering_risk"], x["trust"])
            self.assertAlmostEqual(x["decision_score"], round(x["rank_score"] * x["trust"], 2), places=2)
            self.assertFalse(set(x["trust_factors"]) & DQ_ONLY_KEYS)
            self.assertFalse(set(x["data_quality_factors"]) - DQ_ONLY_KEYS)
            expected = "A" if x["decision_score"] >= 62 else (
                "B" if x["decision_score"] >= 48 else ("C" if x["decision_score"] >= 25 else "D"))
            self.assertEqual(x["recommendation_grade"]["grade"], expected)
            if previous is not None:
                self.assertGreaterEqual(previous["decision_score"], x["decision_score"])
            previous = x

    def test_score_materials_missing_metric_only_lowers_data_quality(self):
        weights = load_weights(RULES)
        ms = [
            {"name": "full", "tensile_strength_mpa": 600, "fatigue_strength_mpa": 260},
            {"name": "no-fatigue", "tensile_strength_mpa": 600},
        ]
        ranked, _ = score_materials(
            ms, {"part_type": "其他", "weights": {"strength": 5, "fatigue": 3}}, weights)
        by_name = {x["material"]["name"]: x for x in ranked}
        full, sparse = by_name["full"], by_name["no-fatigue"]
        self.assertEqual(full["score"], sparse["score"])
        self.assertLess(sparse["completeness"], full["completeness"])
        self.assertLess(sparse["data_quality"], full["data_quality"])
        self.assertEqual(sparse["trust"], full["trust"])
        self.assertEqual(sparse["trust_factors"], full["trust_factors"])
        self.assertFalse(set(sparse["trust_factors"]) & DQ_ONLY_KEYS)
        self.assertLess(sparse["rank_score"], full["rank_score"])
        self.assertLess(sparse["decision_score"], full["decision_score"])


if __name__ == "__main__":
    unittest.main()
