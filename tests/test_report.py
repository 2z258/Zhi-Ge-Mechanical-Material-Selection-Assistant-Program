import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import CheckResult
from report import export_csv, export_json, generate_html


def _result(name, grade="G"):
    return {"material": {"name": name, "grade": grade}, "score": 88.5, "rank_score": 66.4,
            "completeness": 75.0, "details": [], "missing": []}


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "report.html"

    def tearDown(self):
        self.tmp.cleanup()

    def render(self, req, results, material=None, strength=None):
        generate_html(material or {"name": "45钢", "grade": "45"}, req, results, strength, str(self.out))
        return self.out.read_text(encoding="utf-8")

    def test_html_escapes_material_reason_and_request_fields(self):
        results = [_result('<script>alert("x")</script>', grade="<b>G</b>")]
        results[0]["reason"] = "<img src=x onerror=alert(1)>" + "长" * 200
        req = {"part_type": "<i>轴</i>", "temperature": 185, "loads": ["<u>冲击</u>"],
               "processes": "<script>p</script>", "must_have": ["<b>焊接</b>"]}
        html = self.render(req, results)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;", html)
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("185 ℃", html)
        self.assertNotIn("<i>轴</i>", html)
        self.assertIn("&lt;i&gt;轴&lt;/i&gt;", html)
        self.assertNotIn("<u>冲击</u>", html)
        self.assertNotIn("<script>p</script>", html)
        self.assertNotIn("<b>焊接</b>", html)
        self.assertIn("&lt;b&gt;焊接&lt;/b&gt;", html)
        self.assertIn("…", html)

    def test_reason_summary_ellipsis_only_when_truncated(self):
        res = _result("45钢")
        res["reason"] = "短理由"
        html = self.render({"part_type": "轴"}, [res])
        self.assertIn("<td>短理由</td>", html)
        self.assertNotIn("短理由…", html)
        self.assertNotIn("短理由...", html)

        res["reason"] = "长" * 180
        html = self.render({"part_type": "轴"}, [res])
        self.assertIn("<td>" + "长" * 180 + "</td>", html)
        self.assertNotIn("长" * 180 + "…", html)

        res["reason"] = "长" * 181
        html = self.render({"part_type": "轴"}, [res])
        self.assertIn("<td>" + "长" * 180 + "…</td>", html)

    def test_score_columns_note_and_rank_score_fallback(self):
        res = _result("45钢")
        html = self.render({"part_type": "轴"}, [res])
        self.assertIn("<th>匹配分</th>", html)
        self.assertIn("<th>综合分</th>", html)
        self.assertIn("88.5/100", html)
        self.assertIn("66.4/100", html)
        self.assertIn("综合分 = 匹配分 × 数据质量系数", html)
        res.pop("rank_score")
        html = self.render({"part_type": "轴"}, [res])
        self.assertIn("88.5/100", html)

    def test_none_temperature_shows_not_filled(self):
        html = self.render({"part_type": "轴"}, [_result("A")])
        self.assertIn("工作温度：未填写", html)
        self.assertNotIn("None ℃", html)
        self.assertIn("载荷类型：未填写", html)
        self.assertIn("硬性条件：无", html)

    def test_strength_rows_escaped_and_material_shown(self):
        strength = [CheckResult(part_type="<轴>", check_item="扭转<b>", calculated_stress=10.5,
                                allowable_stress=20.0, safety_factor=1.9, passed=True,
                                formula="f", note="<script>n</script>")]
        html = self.render(
            {"part_type": "轴"}, [_result("45钢")],
            material={"name": "<script>m</script>", "grade": "<i>45</i>"},
            strength=strength,
        )
        self.assertIn("&lt;script&gt;m&lt;/script&gt;", html)
        self.assertIn("&lt;i&gt;45&lt;/i&gt;", html)
        self.assertIn("&lt;轴&gt;", html)
        self.assertIn("扭转&lt;b&gt;", html)
        self.assertIn("&lt;script&gt;n&lt;/script&gt;", html)
        self.assertNotIn("<script>n</script>", html)
        self.assertIn("通过", html)

    def test_profile_and_risk_section_escaped(self):
        res = _result("45钢")
        res.update({
            "reason": "ok", "profile_name": "<b>齿轮族</b>", "profile_focus": "<i>硬度与疲劳</i>",
            "critical_gaps": ["hardness"], "data_risk": "关键数据缺失：硬度",
            "warnings": ["<script>w</script>"],
        })
        html = self.render({"part_type": "齿轮"}, [res])
        self.assertIn("适用规则：", html)
        self.assertIn("&lt;b&gt;齿轮族&lt;/b&gt;", html)
        self.assertNotIn("<b>齿轮族</b>", html)
        self.assertIn("&lt;i&gt;硬度与疲劳&lt;/i&gt;", html)
        self.assertIn("数据缺口与工程提示", html)
        self.assertIn("关键数据缺口：硬度", html)
        self.assertIn("&lt;script&gt;w&lt;/script&gt;", html)
        self.assertNotIn("<script>w</script>", html)

    def test_strength_check_status_shown_in_html_and_csv(self):
        res = _result("45钢")
        res["strength_check"] = {"status": "未校核", "missing": ["<b>扭矩</b>"], "note": ""}
        html = self.render({"part_type": "轴"}, [res])
        self.assertIn("<th>强度校核</th>", html)
        self.assertIn("未校核（缺少：&lt;b&gt;扭矩&lt;/b&gt;）", html)
        self.assertNotIn("<b>扭矩</b>", html)
        csv_path = export_csv([res], str(Path(self.tmp.name) / "s.csv"))
        text = Path(csv_path).read_text(encoding="utf-8-sig")
        self.assertIn("强度校核", text)
        self.assertIn("未校核（缺少：<b>扭矩</b>）", text)

    def test_explicit_weight_levels_shown_in_conditions(self):
        html = self.render({"part_type": "轴", "weights": {"cost": 0, "strength": 4}}, [_result("45钢")])
        self.assertIn("性能档位覆盖：成本（不考虑，权重归零）；强度=4", html)
        self.assertIn("“不考虑”把该可量化指标评分权重归零", html)
        html = self.render({"part_type": "轴", "weights": {}}, [_result("45钢")])
        self.assertNotIn("性能档位覆盖", html)
        html = self.render({"part_type": "轴", "weights": {"wear": 0}}, [_result("45钢")])
        self.assertNotIn("性能档位覆盖：", html)

    def test_export_csv_and_json(self):
        res = [_result("45钢")]
        res[0]["material"]["tensile_strength_mpa"] = 600
        res[0]["data_quality"] = 0.901
        res[0]["trust"] = 1.0
        csv_path = export_csv(res, str(Path(self.tmp.name) / "r.csv"))
        csv_text = Path(csv_path).read_text(encoding="utf-8-sig")
        self.assertIn("45钢", csv_text)
        self.assertIn("数据质量系数", csv_text)
        self.assertIn("工程风险系数", csv_text)
        self.assertIn("0.901", csv_text)
        json_path = export_json(res, {"part_type": "轴"}, str(Path(self.tmp.name) / "r.json"))
        self.assertIn("45钢", Path(json_path).read_text(encoding="utf-8"))

    def test_three_layer_columns_in_html(self):
        res = _result("45钢")
        res.update({"data_quality": 0.901, "engineering_risk": 0.65, "trust": 0.65,
                    "decision_score": 38.88})
        html = self.render({"part_type": "轴"}, [res])
        self.assertIn("<th>数据质量系数</th>", html)
        self.assertIn("<th>工程风险系数</th>", html)
        self.assertIn("<td>0.90</td>", html)
        self.assertIn("<td>0.65</td>", html)
        self.assertIn("<td>38.88/100</td>", html)


if __name__ == "__main__":
    unittest.main()
