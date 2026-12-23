"""硬度输入、换算范围与待核实原始值保留回归测试。"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (
    analyze_requirements,
    hard_filter,
    hardness_request_text,
    _hardness_to_hb,
    _parse_hardness_text,
    _parse_hardness_token,
)
from report import generate_html


def _mat(name, hardness):
    return {"id": name, "name": name, "grade": name, "category": "金属材料", "hardness": hardness}


class HardnessTextTests(unittest.TestCase):
    def test_no_space_unit_after_operator(self):
        a = analyze_requirements({"must_have": ["硬度≥60HRC"]})
        b = analyze_requirements({"must_have": ["硬度≥60 HRC"]})
        for item in (a, b):
            self.assertEqual(item["hardness_min"], 697.0)
            self.assertIsNone(item["hardness_max"])
            self.assertEqual(item["hardness_unverifiable"], [])
            self.assertFalse(item["hardness_min_strict"])
        self.assertEqual(a["hardness_tokens"], ["硬度≥60HRC"])
        self.assertEqual(_hardness_to_hb("60HRC"), 697.0)
        self.assertEqual(_parse_hardness_text("硬度≥60HRC"), (697.0, None))
        self.assertEqual(_parse_hardness_token("硬度≥60HRC")["scale"], "HRC")

    def test_less_than_is_upper_bound(self):
        for text in ("硬度<200 HB", "硬度＜200HB", "硬度≤200HB", "硬度≤200 HB",
                     "硬度小于200 HB", "硬度不大于200 HB", "硬度不超过200 HB"):
            a = analyze_requirements({"must_have": [text]})
            self.assertIsNone(a["hardness_min"], text)
            self.assertEqual(a["hardness_max"], 200.0, text)
            self.assertEqual(a["hardness_unverifiable"], [], text)
        strict = _parse_hardness_token("硬度<200 HB")
        self.assertIsNone(strict["lo_hb"])
        self.assertEqual(strict["hi_hb"], 200.0)
        self.assertTrue(strict["hi_strict"])
        self.assertFalse(_parse_hardness_token("硬度≤200 HB")["hi_strict"])

    def test_greater_than_and_suffix_forms(self):
        for text in ("硬度>60HRC", "硬度＞60 HRC", "硬度不小于60HRC", "硬度不低于60 HRC",
                     "60HRC以上", "60 HRC 及以上", "硬度60HRC以上"):
            a = analyze_requirements({"must_have": [text]})
            self.assertEqual(a["hardness_min"], 697.0, text)
            self.assertIsNone(a["hardness_max"], text)
        self.assertTrue(_parse_hardness_token("硬度>60HRC")["lo_strict"])
        self.assertFalse(_parse_hardness_token("60HRC以上")["lo_strict"])
        self.assertFalse(_parse_hardness_token("硬度≥60HRC")["lo_strict"])

    def test_units_without_space_suffix_and_ranges(self):
        a = analyze_requirements({"must_have": ["硬度<200HB"]})
        self.assertEqual(a["hardness_max"], 200.0)
        self.assertIsNone(a["hardness_min"])
        cases = (
            ("250HB以下", None, 250.0),
            ("250 HB 以内", None, 250.0),
            ("250HB及以下", None, 250.0),
            ("300HV以上", 285.0, None),
            ("80HRB以上", 150.0, None),
            ("50 HRC ~ 55 HRC", 513.0, 595.0),
            ("60HRC-65HRC", 697.0, 832.0),
            ("220-280HB", 220.0, 280.0),
        )
        for text, lo, hi in cases:
            item = analyze_requirements({"must_have": [text]})
            self.assertEqual((item["hardness_min"], item["hardness_max"]), (lo, hi), text)

    def test_plain_number_falls_back_to_minimum_only_without_direction(self):
        a = analyze_requirements({"must_have": ["硬度60"]})
        self.assertEqual((a["hardness_min"], a["hardness_max"]), (60.0, None))


class StructuredHardnessTests(unittest.TestCase):
    def test_structured_hrc_bounds_and_original(self):
        req = {"hardness_scale": "HRC", "hardness_min": 50, "hardness_max": 60}
        a = analyze_requirements(req)
        self.assertEqual(a["hardness_min"], 513.0)
        self.assertEqual(a["hardness_max"], 697.0)
        self.assertEqual(a["hardness_scale"], "HRC")
        self.assertEqual(a["hardness_original"], {"scale": "HRC", "min": 50.0, "max": 60.0, "tokens": []})
        self.assertEqual([item["status"] for item in a["hardness_items"]], ["converted", "converted"])
        self.assertFalse(a["hardness_min_strict"] or a["hardness_max_strict"])
        self.assertEqual(hardness_request_text(req), "HRC：最低 50，最高 60")

    def test_structured_all_supported_scales(self):
        cases = (
            ("HB", 200, 300, 200.0, 300.0),
            ("HRC", 50, 60, 513.0, 697.0),
            ("HRB", 80, 90, 150.0, 180.0),
            ("HV", 300, 400, 285.0, 380.0),
            ("hbs", 180, 220, 180.0, 220.0),
        )
        for scale, lo, hi, want_lo, want_hi in cases:
            a = analyze_requirements({"hardness_scale": scale, "hardness_min": lo, "hardness_max": hi})
            self.assertEqual((a["hardness_min"], a["hardness_max"]), (want_lo, want_hi), scale)
            self.assertEqual(a["hardness_unverifiable"], [], scale)

    def test_structured_scale_applies_to_unitless_text_and_explicit_unit_wins(self):
        a = analyze_requirements({"hardness_scale": "HRC", "must_have": ["硬度≥60"]})
        self.assertEqual(a["hardness_min"], 697.0)
        a = analyze_requirements({"hardness_scale": "HB", "must_have": ["硬度≥60HRC"]})
        self.assertEqual(a["hardness_min"], 697.0)
        self.assertEqual(a["hardness_items"][-1]["scale"], "HRC")
        self.assertEqual(a["hardness_items"][-1]["status"], "converted")

    def test_structured_invalid_bounds_raise(self):
        with self.assertRaises(ValueError):
            analyze_requirements({"hardness_scale": "HRC", "hardness_min": -1})
        with self.assertRaises(ValueError):
            analyze_requirements({"hardness_scale": "HRC", "hardness_min": 60, "hardness_max": 50})
        with self.assertRaises(ValueError):
            analyze_requirements({"hardness_scale": "HRC", "hardness_min": "abc"})
        with self.assertRaises(ValueError):
            analyze_requirements({"hardness_scale": "HB", "must_have": ["50-60HRC"], "hardness_min": 700})


class UnverifiableHardnessTests(unittest.TestCase):
    def test_hra_structured_preserved_and_pending(self):
        req = {"hardness_scale": "HRA", "hardness_min": 80}
        a = analyze_requirements(req)
        self.assertIsNone(a["hardness_min"])
        self.assertIsNone(a["hardness_max"])
        self.assertTrue(a["hardness_unverifiable"])
        self.assertIn("HRA", a["hardness_unverifiable"][0])
        self.assertIn("原始", a["hardness_unverifiable"][0])
        self.assertEqual(a["hardness_original"], {"scale": "HRA", "min": 80.0, "max": None, "tokens": []})
        self.assertEqual(a["hardness_items"][0]["status"], "unverifiable")
        q, p, r = hard_filter([_mat("A", "250 HB"), _mat("B", None)], req)
        self.assertEqual((len(q), len(r)), (0, 0))
        self.assertEqual(len(p), 2)
        for item in p:
            self.assertIn("HRA", item["reason"])
            self.assertIn("80", item["reason"])
            self.assertIn("原始", item["reason"])

    def test_unconvertible_scales_and_unknown_scale_never_clamped(self):
        for scale in ("Shore A", "Shore D", "Rockwell M", "Barcol", "Leeb", "XYZ"):
            a = analyze_requirements({"hardness_scale": scale, "hardness_min": 50})
            self.assertIsNone(a["hardness_min"], scale)
            self.assertEqual(a["hardness_items"][0]["status"], "unverifiable", scale)
            self.assertTrue(a["hardness_unverifiable"], scale)
            self.assertEqual(a["hardness_original"]["min"], 50.0, scale)

    def test_out_of_range_hrc_not_clamped(self):
        for text in ("硬度≥80HRC", "硬度≥10HRC", "硬度<10HRC"):
            a = analyze_requirements({"must_have": [text]})
            self.assertIsNone(a["hardness_min"], text)
            self.assertIsNone(a["hardness_max"], text)
            self.assertTrue(a["hardness_unverifiable"], text)
            self.assertIn("20–70", a["hardness_unverifiable"][0], text)
        a = analyze_requirements({"hardness_scale": "HRC", "hardness_min": 80})
        self.assertIsNone(a["hardness_min"])
        self.assertEqual(a["hardness_original"]["min"], 80.0)

    def test_partial_conversion_keeps_verifiable_side(self):
        req = {"hardness_scale": "HRC", "hardness_min": 50, "hardness_max": 80}
        a = analyze_requirements(req)
        self.assertEqual(a["hardness_min"], 513.0)
        self.assertIsNone(a["hardness_max"])
        self.assertTrue(any("最高 80" in message for message in a["hardness_unverifiable"]))
        q, p, r = hard_filter([_mat("low", "200 HB"), _mat("mid", "600 HB"), _mat("high", "750 HB")], req)
        self.assertEqual(q, [])
        self.assertEqual([item["material"]["name"] for item in r], ["low"])
        self.assertEqual({item["material"]["name"] for item in p}, {"mid", "high"})

    def test_candidate_unconvertible_raw_preserved_in_pending_reason(self):
        req = {"hardness_scale": "HB", "hardness_min": 200}
        q, p, r = hard_filter([_mat("polymer", "Shore A 50"), _mat("unknown", None)], req)
        self.assertEqual((len(q), len(r)), (0, 0))
        reasons = {item["material"]["name"]: item["reason"] for item in p}
        self.assertIn("Shore A 50", reasons["polymer"])
        self.assertIn("原始值", reasons["polymer"])
        self.assertIn("缺少硬度数据", reasons["unknown"])


class HardFilterHardnessTests(unittest.TestCase):
    def test_upper_bound_lt_vs_le(self):
        mats = [_mat("edge", "200 HB"), _mat("low", "150 HB"), _mat("high", "250 HB"),
                _mat("raw", "Shore A 50"), _mat("none", None)]
        q, p, r = hard_filter(mats, {"must_have": ["硬度<200 HB"]})
        self.assertEqual([m["name"] for m in q], ["low"])
        self.assertEqual({item["material"]["name"] for item in r}, {"edge", "high"})
        self.assertEqual({item["material"]["name"] for item in p}, {"raw", "none"})
        self.assertTrue(any("Shore A 50" in item["reason"] for item in p))
        self.assertTrue(any("含等于" in item["reason"] for item in r))
        q, p, r = hard_filter(mats, {"must_have": ["硬度≤200 HB"]})
        self.assertEqual({m["name"] for m in q}, {"low", "edge"})
        self.assertEqual({item["material"]["name"] for item in r}, {"high"})

    def test_lower_bound_gt_vs_ge(self):
        mats = [_mat("eq", "697 HB"), _mat("below", "696 HB"), _mat("above", "698 HB")]
        q, p, r = hard_filter(mats, {"must_have": ["硬度≥60HRC"]})
        self.assertEqual({m["name"] for m in q}, {"eq", "above"})
        self.assertEqual([item["material"]["name"] for item in r], ["below"])
        self.assertEqual(p, [])
        q, p, r = hard_filter(mats, {"must_have": ["硬度>60HRC"]})
        self.assertEqual({m["name"] for m in q}, {"above"})
        self.assertEqual({item["material"]["name"] for item in r}, {"eq", "below"})


class HardnessReportTests(unittest.TestCase):
    def test_structured_hardness_original_scale_shown_and_escaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.html"
            req = {"part_type": "轴", "hardness_scale": "HRC", "hardness_min": 50, "hardness_max": 60}
            generate_html({"name": "45钢", "grade": "45"}, req, [], None, str(out))
            html = out.read_text(encoding="utf-8")
            self.assertIn("硬度要求（原始标尺）：HRC：最低 50，最高 60", html)
            self.assertIn("HRC 20–70", html)
            req = {"part_type": "轴", "hardness_scale": "<HRA>", "hardness_min": 80}
            generate_html({"name": "45钢", "grade": "45"}, req, [], None, str(out))
            html = out.read_text(encoding="utf-8")
            self.assertIn("&lt;HRA&gt;", html)
            self.assertNotIn("<HRA>", html)


if __name__ == "__main__":
    unittest.main()
