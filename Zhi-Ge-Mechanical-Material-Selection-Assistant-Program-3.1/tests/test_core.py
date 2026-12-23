import unittest
from pathlib import Path
from core import hard_filter, score_materials, load_weights

RULES = Path(__file__).parents[1] / 'rules/weights.json'


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.weights = load_weights(RULES)
        self.ms = [
            {'name': 'A', 'tensile_strength_mpa': 600, 'elastic_modulus_gpa': 200, 'temperature_max_c': 300},
            {'name': 'B', 'tensile_strength_mpa': None, 'elastic_modulus_gpa': 70, 'temperature_max_c': 500},
        ]

    def test_temperature_filter(self):
        kept, pending, rej = hard_filter(self.ms, {'temperature': 400})
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(pending), 0)
        self.assertEqual(rej[0]['material']['name'], 'A')

    def test_missing_temperature_becomes_pending(self):
        ms = [{"name": "T", "tensile_strength_mpa": 600, "temperature_max_c": None}]
        kept, pending, rej = hard_filter(ms, {'temperature': 400})
        self.assertEqual(kept, [])
        self.assertEqual(rej, [])
        self.assertEqual(len(pending), 1)
        self.assertIn("缺少最高工作温度", pending[0]["reason"])

    def test_missing_not_zero(self):
        ranked, _ = score_materials(self.ms, {'part_type': '轴', 'weights': {'strength': 5}}, self.weights)
        b = next(x for x in ranked if x['material']['name'] == 'B')
        self.assertIn('strength', b['missing'])

    def test_top_three(self):
        ranked, _ = score_materials(self.ms, {'part_type': '支架'}, self.weights)
        self.assertEqual(len(ranked), 2)

    def test_missing_data_has_completeness(self):
        ranked, _ = score_materials(self.ms, {'part_type': '轴', 'weights': {'strength': 5, 'stiffness': 1}}, self.weights)
        self.assertTrue(0 < ranked[0]['completeness'] < 100)
        self.assertTrue(all(x['score'] > 0 for x in ranked))

    def test_numeric_scores_rank_by_important_properties(self):
        materials = [
            {"name": "A", "tensile_strength_mpa": 1000, "elastic_modulus_gpa": 300, "temperature_max_c": 500, "raw_text": "成本高"},
            {"name": "B", "tensile_strength_mpa": 600, "elastic_modulus_gpa": 200, "temperature_max_c": 400, "raw_text": "成本中等"},
            {"name": "C", "tensile_strength_mpa": 300, "elastic_modulus_gpa": 100, "temperature_max_c": 300, "raw_text": "成本低"},
        ]
        # With target strength (200, 1200), stiffness (50, 220), cost (5, 500, min)
        # A: strength 1000 -> (1000-200)/1000*100=80; stiffness 300 -> clamp 100; cost high -> 0. Score logic: (80*5+100*5+0*1)/11 = 63.6
        # B: strength 600 -> 40; stiffness 200 -> 77.3; cost mid -> 50. Score: (40*5+77.3*5+50*1)/11 = 53.3
        # C: strength 300 -> 10; stiffness 100 -> 27.3; cost low -> 100. Score: (10*5+27.3*5+100*1)/11 = 23.8
        # Note: Grouped weights for gear/etc might change these, but for '其他' no group caps apply.
        ranked, _ = score_materials(materials, {"part_type": "其他", "weights": {"strength": 5, "stiffness": 5, "cost": 1}}, self.weights)
        self.assertEqual([item["material"]["name"] for item in ranked], ["A", "B", "C"])
        self.assertGreater(ranked[0]["score"], ranked[1]["score"])
        self.assertGreater(ranked[1]["score"], ranked[2]["score"])

    def test_text_evidence_is_not_default_excellent_score(self):
        materials = [{"name": "text-only", "raw_text": "该材料耐磨性较好。"}]
        ranked, _ = score_materials(materials, {"part_type": "其他", "weights": {"wear": 5}}, self.weights)
        self.assertIn("wear", ranked[0]["unquantified"])
        self.assertNotIn("wear", ranked[0]["missing"])
        self.assertEqual(ranked[0]["score"], 0.0)
        self.assertEqual(ranked[0]["rank_score"], 0.0)

    def test_text_metrics_do_not_enter_denominators(self):
        w = {"base": {"strength": 5, "wear": 4}, "part_types": {}, "loads": {}}
        ranked, _ = score_materials([{"name": "A", "tensile_strength_mpa": 600}],
                                    {"part_type": "其他"}, w)
        top = ranked[0]
        self.assertEqual(top["completeness"], 100.0)
        self.assertEqual(top["score"], 40.0) # (600-200)/1000*100=40
        self.assertEqual(top["rank_score"], round(top["score"] * top["data_quality"], 1))
        self.assertLessEqual(top["data_quality"], 1.0)
        self.assertEqual(top["unquantified"], ["wear"])
        self.assertEqual(top["missing"], [])
        self.assertFalse(top["low_confidence"])

    def test_missing_metric_lowers_completeness_not_match_score(self):
        w = {"base": {"strength": 5, "stiffness": 3}, "part_types": {}, "loads": {}}
        ms = [
            {"name": "A", "tensile_strength_mpa": 600},
            {"name": "B", "tensile_strength_mpa": 300, "elastic_modulus_gpa": 200},
        ]
        ranked, _ = score_materials(ms, {"part_type": "其他"}, w)
        by = {x["material"]["name"]: x for x in ranked}
        a, b = by["A"], by["B"]
        # A 只有强度，匹配分 40 高于 B 的 39.3，但缺刚度使完整度只有 62.5，
        # 数据质量系数随完整度下降，综合排序分反而低于完整度满分的 B——缺数据压的是数据质量而非匹配分。
        self.assertEqual(a["score"], 40.0)
        self.assertEqual(a["completeness"], 62.5)
        self.assertEqual(a["rank_score"], round(a["score"] * a["data_quality"], 1))
        self.assertLess(a["data_quality"], b["data_quality"])
        self.assertEqual(a["missing"], ["stiffness"])
        self.assertEqual(b["score"], 39.3)
        self.assertEqual(b["completeness"], 100.0)
        self.assertEqual(b["rank_score"], round(b["score"] * b["data_quality"], 1))
        self.assertEqual(ranked[0]["material"]["name"], "B")

    def test_cost_is_inverse_numeric_metric_cheap_scores_higher(self):
        w = {"base": {"cost": 5, "strength": 1}, "part_types": {}, "loads": {}}
        ms = [
            {"name": "Cheap", "tensile_strength_mpa": 600, "price_cny_per_kg": 5},
            {"name": "Expensive", "tensile_strength_mpa": 600, "price_cny_per_kg": 50},
        ]
        ranked, _ = score_materials(ms, {"part_type": "其他"}, w)
        by = {x["material"]["name"]: x for x in ranked}
        def cost_score(x):
            return next(d for d in x["details"] if d["metric"] == "cost")["score"]
        self.assertEqual(cost_score(by["Cheap"]), 100.0)
        self.assertAlmostEqual(cost_score(by["Expensive"]), 50.0, delta=1.0) # (log(50)-log(5))/(log(500)-log(5)) = 1/2 = 0.5
        self.assertEqual(ranked[0]["material"]["name"], "Cheap")

    def test_price_missing_cost_not_scored(self):
        w = {"base": {"cost": 5}, "part_types": {}, "loads": {}}
        ms = [{"name": "NoPrice", "tensile_strength_mpa": 600}]
        ranked, _ = score_materials(ms, {"part_type": "其他"}, w)
        x = ranked[0]
        self.assertIn("cost", x["missing"])
        self.assertNotIn("cost", x["unquantified"])
        self.assertEqual(x["score"], 0.0)

    def test_complete_material_outranks_sparse_high_score(self):
        w = {"base": {"strength": 5, "stiffness": 3}, "part_types": {}, "loads": {}}
        ms = [
            {"name": "Sparse", "tensile_strength_mpa": 1000},
            {"name": "Complete", "tensile_strength_mpa": 800, "elastic_modulus_gpa": 200},
            {"name": "Weak", "tensile_strength_mpa": 200, "elastic_modulus_gpa": 100},
        ]
        ranked, _ = score_materials(ms, {"part_type": "其他"}, w)
        # A: strength 800->60; stiffness 200->88.2; score (60*5+88.2*3)/8=70.6
        # B: strength 1000->80; stiffness=None; score 80*5/5=80.0 (wait, ew=5? yes); rank_score = 80*0.625=50.0
        # C: strength 200->0; stiffness 100->29.4; score (0*5+29.4*3)/8=11.0
        # Order should be Sparse (80) > Complete (70.6) > Weak (11). 
        # Wait, if Sparse only has strength, ew=5; score=80.0; rank_score=80.0*0.625=50.0.
        # Complete: ew=8; score=70.6; rank_score=70.6*1.0=70.6.
        # So order: Complete (70.6) > Sparse (50.0) > Weak (11.0). 
        self.assertEqual([x["material"]["name"] for x in ranked], ["Complete", "Sparse", "Weak"])
        complete, sparse, weak = ranked
        self.assertEqual(sparse["missing"], ["stiffness"])
        self.assertEqual(sparse["score"], 80.0)
        self.assertEqual(sparse["completeness"], 62.5)
        self.assertEqual(sparse["rank_score"], round(sparse["score"] * sparse["data_quality"], 1))
        self.assertEqual(complete["completeness"], 100.0)
        self.assertEqual(complete["score"], 70.6)
        self.assertEqual(complete["rank_score"], round(complete["score"] * complete["data_quality"], 1))
        self.assertEqual(weak["score"], 11.0)
        self.assertEqual(weak["rank_score"], round(weak["score"] * weak["data_quality"], 1))

    def test_rank_score_equals_score_times_data_quality(self):
        w = {"base": {"strength": 5, "stiffness": 3, "fatigue": 2}, "part_types": {}, "loads": {}}
        ms = [
            {"name": "A", "tensile_strength_mpa": 900, "fatigue_strength_mpa": 400},
            {"name": "B", "tensile_strength_mpa": 500, "elastic_modulus_gpa": 200},
        ]
        ranked, _ = score_materials(ms, {"part_type": "其他"}, w)
        for x in ranked:
            self.assertEqual(x["rank_score"], round(x["score"] * x["data_quality"], 1))
        b = next(x for x in ranked if x["material"]["name"] == "B")
        self.assertIn("fatigue", b["missing"])
        self.assertEqual(b["completeness"], 80.0)  # strength5+stiffness3 有数据 / 总10 = 80%


if __name__ == '__main__':
    unittest.main()
