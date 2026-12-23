import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import desktop
from core import (analyze_requirements, attach_economics, economics_detail_lines,
                  economics_inputs, economics_lines, economics_ranking, economics_request_text,
                  material_economics, recommend)
from report import export_csv, generate_html


class EconomicsInputsTests(unittest.TestCase):
    def test_disabled_without_volume_or_mass(self):
        inputs = economics_inputs({})
        self.assertFalse(inputs["enabled"])
        self.assertIsNone(inputs["volume_cm3"])
        self.assertIsNone(inputs["mass_kg"])

    def test_volume_unit_conversion(self):
        self.assertEqual(economics_inputs({"part_volume_cm3": 120})["volume_cm3"], 120.0)
        self.assertEqual(economics_inputs({"part_volume_mm3": 150000})["volume_cm3"], 150.0)
        both = economics_inputs({"part_volume_mm3": 150000, "part_volume_cm3": 150})
        self.assertEqual(both["volume_cm3"], 150.0)

    def test_volume_conflict_and_invalid_rejected(self):
        with self.assertRaises(ValueError):
            economics_inputs({"part_volume_mm3": 150000, "part_volume_cm3": 999})
        with self.assertRaises(ValueError):
            economics_inputs({"part_volume_cm3": 0})
        with self.assertRaises(ValueError):
            economics_inputs({"part_volume_cm3": -5})
        with self.assertRaises(ValueError):
            economics_inputs({"part_volume_cm3": "abc"})

    def test_mass_unit_conversion(self):
        self.assertEqual(economics_inputs({"part_mass_kg": 0.5})["mass_kg"], 0.5)
        self.assertEqual(economics_inputs({"part_mass_g": 500})["mass_kg"], 0.5)
        with self.assertRaises(ValueError):
            economics_inputs({"part_mass_kg": 0.5, "part_mass_g": 900})
        with self.assertRaises(ValueError):
            economics_inputs({"part_mass_kg": 0})

    def test_utilization_range(self):
        inputs = economics_inputs({"part_volume_cm3": 100, "material_utilization": 0.8})
        self.assertEqual(inputs["utilization"], 0.8)
        self.assertFalse(inputs["utilization_assumed"])
        assumed = economics_inputs({"part_volume_cm3": 100})
        self.assertTrue(assumed["utilization_assumed"])
        self.assertEqual(assumed["utilization"], 1.0)
        self.assertTrue(any("100%" in n for n in assumed["notes"]))
        with self.assertRaises(ValueError):
            economics_inputs({"part_volume_cm3": 100, "material_utilization": 80})
        with self.assertRaises(ValueError):
            economics_inputs({"part_volume_cm3": 100, "material_utilization": 0})

    def test_process_costs_only_user_inputs(self):
        inputs = economics_inputs({"part_volume_cm3": 100, "machining_cost_cny": 3.5,
                                   "heat_treatment_cost_cny": 2, "surface_treatment_cost_cny": 0})
        self.assertEqual(inputs["process_costs"], {"machining_cost_cny": 3.5,
                                                   "heat_treatment_cost_cny": 2.0,
                                                   "surface_treatment_cost_cny": 0.0})
        self.assertEqual(inputs["process_cost_cny"], 5.5)
        with self.assertRaises(ValueError):
            economics_inputs({"machining_cost_cny": -2})
        empty = economics_inputs({"part_volume_cm3": 100})
        self.assertEqual(empty["process_costs"], {})
        self.assertIsNone(empty["process_cost_cny"])

    def test_analyze_requirements_carries_economics(self):
        analysis = analyze_requirements({"part_type": "轴", "part_volume_cm3": 100})
        self.assertTrue(analysis["economics"]["enabled"])
        with self.assertRaises(ValueError):
            analyze_requirements({"part_type": "轴", "part_volume_cm3": 100, "material_utilization": 1.5})


class MaterialEconomicsTests(unittest.TestCase):
    def test_formula_matches_unified_units(self):
        eco = material_economics({"density_g_cm3": 7.85, "price_cny_per_kg": 6},
                                 economics_inputs({"part_volume_cm3": 100, "material_utilization": 0.8}))
        self.assertEqual(eco["status"], "estimated")
        self.assertAlmostEqual(eco["net_mass_kg"], 0.785, places=4)
        self.assertAlmostEqual(eco["blank_mass_kg"], 0.9812, places=4)
        self.assertAlmostEqual(eco["material_cost_cny"], 5.89, places=2)
        self.assertEqual(eco["total_cost_cny"], eco["material_cost_cny"])
        self.assertEqual(eco["cost_basis"], "仅材料成本")
        self.assertEqual(eco["mass_source"], "零件体积×材料密度")

    def test_mass_input_preferred_and_mismatch_noted(self):
        eco = material_economics({"density_g_cm3": 2.7, "price_cny_per_kg": 30},
                                 economics_inputs({"part_mass_kg": 0.5, "material_utilization": 0.9}))
        self.assertEqual(eco["net_mass_kg"], 0.5)
        self.assertEqual(eco["mass_source"], "输入零件质量")
        self.assertAlmostEqual(eco["material_cost_cny"], 16.67, places=2)
        clash = material_economics({"density_g_cm3": 7.85, "price_cny_per_kg": 6},
                                   economics_inputs({"part_volume_cm3": 100, "part_mass_kg": 1.2}))
        self.assertEqual(clash["net_mass_kg"], 1.2)
        self.assertTrue(any("相差超过 1%" in n for n in clash["notes"]))

    def test_missing_density_or_price_no_fabrication(self):
        no_density = material_economics({"price_cny_per_kg": 6}, economics_inputs({"part_volume_cm3": 100}))
        self.assertEqual(no_density["status"], "missing_data")
        self.assertEqual(no_density["missing"], ["材料密度(g/cm³)"])
        self.assertIsNone(no_density["material_cost_cny"])
        self.assertTrue(any("不臆造" in n for n in no_density["notes"]))

        no_price = material_economics({"density_g_cm3": 7.85}, economics_inputs({"part_volume_cm3": 100}))
        self.assertEqual(no_price["missing"], ["参考单价(元/kg)"])
        self.assertIsNone(no_price["material_cost_cny"])
        self.assertEqual(no_price["net_mass_kg"], 0.785)

    def test_not_enabled_status(self):
        eco = material_economics({"density_g_cm3": 7.85, "price_cny_per_kg": 6}, economics_inputs({}))
        self.assertEqual(eco["status"], "not_enabled")
        self.assertIsNone(eco["net_mass_kg"])

    def test_process_costs_folded_into_total(self):
        eco = material_economics({"density_g_cm3": 7.85, "price_cny_per_kg": 6},
                                 economics_inputs({"part_volume_cm3": 100, "machining_cost_cny": 4,
                                                   "heat_treatment_cost_cny": 2.5}))
        self.assertEqual(eco["material_cost_cny"], 4.71)
        self.assertEqual(eco["total_cost_cny"], 11.21)
        self.assertEqual(eco["cost_basis"], "材料成本+输入工序成本")
        self.assertTrue(any("非库内材料数据" in n for n in eco["notes"]))


class EconomicsTextRankingTests(unittest.TestCase):
    def _rows(self):
        inputs = economics_inputs({"part_volume_cm3": 100, "material_utilization": 0.8,
                                   "machining_cost_cny": 3.5})
        rows = [
            {"material": {"name": "A", "grade": "a"}, "resolved_values": {"density_g_cm3": 7.85, "price_cny_per_kg": 6}},
            {"material": {"name": "B", "grade": ""}, "resolved_values": {"density_g_cm3": 2.7, "price_cny_per_kg": 30}},
            {"material": {"name": "C", "grade": "c"}, "resolved_values": {"density_g_cm3": 7.85}},
        ]
        attach_economics(rows, inputs)
        return rows, inputs

    def test_attach_and_ranking(self):
        rows, _ = self._rows()
        self.assertEqual(rows[0]["economics"]["material_cost_cny"], 5.89)
        self.assertEqual(rows[2]["economics"]["status"], "missing_data")
        ranking = economics_ranking(rows)
        self.assertEqual([x["name"] for x in ranking["priced"]], ["A", "B"])
        self.assertEqual([x["cost_rank"] for x in ranking["priced"]], [1, 2])
        self.assertEqual([x["name"] for x in ranking["unpriced"]], ["C"])
        self.assertEqual(ranking["summary"]["cheapest"], "A")
        self.assertEqual(ranking["summary"]["most_expensive"], "B")

    def test_attach_skipped_when_disabled(self):
        rows = [{"material": {"name": "A"}, "resolved_values": {"density_g_cm3": 7.85}}]
        attach_economics(rows, {})
        self.assertNotIn("economics", rows[0])

    def test_request_and_detail_and_lines(self):
        rows, _ = self._rows()
        req = {"part_volume_cm3": 100, "material_utilization": 0.8, "machining_cost_cny": 3.5}
        text = economics_request_text(req)
        self.assertIn("零件体积 100 cm³", text)
        self.assertIn("毛坯利用率 80%", text)
        self.assertIn("机加工成本 3.5 元/件", text)
        self.assertEqual(economics_request_text({}), "")
        detail = economics_detail_lines(rows[0]["economics"])
        self.assertTrue(any("净质量 0.785 kg" in l for l in detail))
        self.assertTrue(any("单件材料成本" in l for l in detail))
        self.assertTrue(any("未赋值参考项" in l for l in detail))
        lines = "\n".join(economics_lines(rows, req))
        self.assertIn("经济性对比", lines)
        self.assertIn("不改变评分排序", lines)
        self.assertIn("缺少 参考单价(元/kg)", lines)
        disabled = "\n".join(economics_lines([], {}))
        self.assertIn("未填写零件体积", disabled)
        self.assertIn("材料采购难度", disabled)


class RecommendEconomicsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plain, cls.plain_pending, cls.plain_rejected, _ = recommend(req={"part_type": "支架"})
        cls.eco, cls.eco_pending, cls.eco_rejected, _ = recommend(
            req={"part_type": "支架", "part_volume_cm3": 500, "material_utilization": 0.8})

    def test_no_economics_attached_without_inputs(self):
        for row in self.plain:
            self.assertNotIn("economics", row)

    def test_economics_attached_to_all_candidate_lists(self):
        self.assertTrue(self.eco)
        self.assertTrue(any(x["economics"].get("material_cost_cny") is not None for x in self.eco))
        for row in self.eco_pending + self.eco_rejected:
            self.assertIn("economics", row)

    def test_economics_does_not_change_ranking(self):
        self.assertEqual([x["material"]["name"] for x in self.plain],
                         [x["material"]["name"] for x in self.eco])
        self.assertEqual([x["score"] for x in self.plain], [x["score"] for x in self.eco])

    def test_explain_mentions_cost(self):
        from core import explain
        cheapest = min((x for x in self.eco if x["economics"].get("material_cost_cny") is not None),
                       key=lambda x: x["economics"]["material_cost_cny"])
        text = explain(cheapest, {"part_type": "支架", "part_volume_cm3": 500, "material_utilization": 0.8})
        self.assertIn("单件材料成本", text)
        plain_text = explain(self.plain[0], {"part_type": "支架"})
        self.assertNotIn("单件材料成本", plain_text)


class DesktopEconomicsParseTests(unittest.TestCase):
    def test_units_and_fractions(self):
        self.assertEqual(desktop.parse_economics_inputs("150000", "mm³"), {"part_volume_cm3": 150.0})
        self.assertEqual(desktop.parse_economics_inputs("200", "cm³", utilization_text="80",
                                                        heat_treatment_text="4.5"),
                         {"part_volume_cm3": 200.0, "material_utilization": 0.8,
                          "heat_treatment_cost_cny": 4.5})
        self.assertEqual(desktop.parse_economics_inputs("0.5", mass_text="1.2"),
                         {"part_volume_cm3": 0.5, "part_mass_kg": 1.2})
        self.assertEqual(desktop.parse_economics_inputs(), {})

    def test_invalid_numbers_raise(self):
        with self.assertRaises(ValueError):
            desktop.parse_economics_inputs("abc")
        with self.assertRaises(ValueError):
            desktop.parse_economics_inputs("-5")
        with self.assertRaises(ValueError):
            desktop.parse_economics_inputs("", mass_text="x")


class ReportEconomicsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        req = {"part_type": "支架", "part_volume_cm3": 100, "material_utilization": 0.8,
               "machining_cost_cny": 3.5}
        rows = [
            {"material": {"name": "A", "grade": "a"}, "score": 80, "rank_score": 70, "completeness": 90,
             "details": [{"metric": "cost", "score": 70, "contribution": 20, "raw_value": 6}],
             "missing": [], "resolved_values": {"density_g_cm3": 7.85, "price_cny_per_kg": 6}},
            {"material": {"name": "B", "grade": "b"}, "score": 60, "rank_score": 50, "completeness": 80,
             "details": [], "missing": [], "resolved_values": {"density_g_cm3": 7.85}},
        ]
        attach_economics(rows, req)
        self.req, self.rows = req, rows

    def tearDown(self):
        self.tmp.cleanup()

    def test_html_economics_section(self):
        out = Path(self.tmp.name) / "eco.html"
        generate_html({"name": "A", "grade": "a"}, self.req, self.rows, output_path=str(out))
        html = out.read_text(encoding="utf-8")
        self.assertIn("经济性输入", html)
        self.assertIn("经济性评价", html)
        self.assertIn("5.89", html)
        self.assertIn("9.39", html)
        self.assertIn("缺少参考单价(元/kg)", html)
        self.assertIn("不改变上方评分排序", html)
        self.assertLess(html.index("<td>A</td>"), html.index("<td>B</td>"))

    def test_html_without_economics(self):
        out = Path(self.tmp.name) / "plain.html"
        rows = [{k: v for k, v in r.items() if k != "economics"} for r in self.rows]
        generate_html({"name": "A", "grade": "a"}, {"part_type": "支架"}, rows, output_path=str(out))
        html = out.read_text(encoding="utf-8")
        self.assertIn("未填写零件体积", html)
        self.assertNotIn("<li>经济性输入：", html)
        self.assertNotIn("经济性评价", html)

    def test_csv_economics_columns(self):
        out = Path(self.tmp.name) / "eco.csv"
        export_csv(self.rows, output_path=str(out))
        lines = out.read_text(encoding="utf-8-sig").splitlines()
        header = lines[0].split(",")
        for col in ("净质量(kg)", "毛坯质量(kg)", "材料成本(元/件)", "含工序合计(元/件)", "经济性缺数据项"):
            self.assertIn(col, header)
        self.assertIn("参考单价(元/kg)", lines[2])


if __name__ == "__main__":
    unittest.main()
