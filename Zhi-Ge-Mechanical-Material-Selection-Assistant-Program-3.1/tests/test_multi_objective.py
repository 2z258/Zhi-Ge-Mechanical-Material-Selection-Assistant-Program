import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (
    METRIC_NAMES, MULTI_OBJECTIVE_CATEGORIES, _mo_credibility, _mo_relative_lower_score,
    _mo_state_clear, multi_objective_analysis, multi_objective_lines, recommend,
)
from report import export_json, generate_html

DB = ROOT / "data" / "materials.db"


def _item(name, score, price=None, density=None, dq=0.9, decision=None, **kw):
    grade = kw.pop("grade", None)
    decision_rank = kw.pop("decision_rank", 1)
    item = {
        "material": {"name": name, "grade": grade if grade is not None else name + "牌号"},
        "score": score,
        "data_quality": dq,
        "decision_score": score * dq if decision is None else decision,
        "decision_rank": decision_rank,
        "resolved_values": {},
        "details": [],
        "critical_gaps": [],
        "source_conflicts": [],
        "estimated_fields": [],
        "condition_status": "调质",
        "material_state_status": "已记录",
        "reason": "测试理由",
        "completeness": 100.0,
        "missing": [],
    }
    if price is not None:
        item["resolved_values"]["price_cny_per_kg"] = price
    if density is not None:
        item["resolved_values"]["density_g_cm3"] = density
    item.update(kw)
    return item


def _category(mo, key):
    return next(c for c in mo["categories"] if c["key"] == key)


def _names(cat):
    return [p["name"] for p in cat["picks"]]


class HelperTests(unittest.TestCase):
    def test_relative_lower_score_log_linear_and_ties(self):
        self.assertEqual(_mo_relative_lower_score(5, 5, 500, log=True), 100.0)
        self.assertEqual(_mo_relative_lower_score(50, 5, 500, log=True), 50.0)
        self.assertEqual(_mo_relative_lower_score(500, 5, 500, log=True), 0.0)
        self.assertEqual(_mo_relative_lower_score(50, 5, 500, log=False), 90.9)
        self.assertEqual(_mo_relative_lower_score(5, 5, 5), 100.0)
        self.assertEqual(_mo_relative_lower_score(30, 0, 100, log=True), 70.0)
        self.assertIsNone(_mo_relative_lower_score(None, 0, 100))

    def test_credibility_uses_state_clarity_and_risk_factors(self):
        clear = _item("清晰", 60, price=10, density=5)
        self.assertEqual(_mo_credibility(clear, 0.9), 90.0)
        cond_unknown = _item("条件未知", 60, condition_status="未知", trust_factors={})
        self.assertEqual(_mo_credibility(cond_unknown, 0.9), 58.5)
        cond_missing = _item("条件缺失", 60, condition_status="未记录")
        self.assertEqual(_mo_credibility(cond_missing, 0.9), 81.0)
        multi_state = _item("多状态", 60, material_state_status="多状态需确认")
        self.assertEqual(_mo_credibility(multi_state, 0.9), 76.5)
        below = _item("低于下限", 60, below_threshold=[{"metric": "strength"}])
        self.assertEqual(_mo_credibility(below, 0.9), 63.0)
        failed = _item("校核不合格", 60, strength_check={"status": "不合格"})
        self.assertEqual(_mo_credibility(failed, 0.9), 45.0)
        mixed_all = _item("全部缺失", 60, condition_status="未记录",
                          material_state_status="未记录", data_quality=0.8)
        self.assertEqual(_mo_credibility(mixed_all, 0.8), 64.8)
        self.assertTrue(_mo_state_clear(clear))
        for field, value in (("condition_status", "未记录"), ("condition_status", "未知"),
                             ("condition_status", "混合/需确认"),
                             ("material_state_status", "未记录"),
                             ("material_state_status", "多状态需确认")):
            bad = _item("状态不清晰", 60)
            bad[field] = value
            self.assertFalse(_mo_state_clear(bad), msg=field + "=" + value)


class CategoryTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            _item("高强钢", 90, price=30, density=7.8, dq=0.9, decision=81, grade="G1"),
            _item("低碳钢", 60, price=5, density=7.85, dq=0.9, decision=54, grade="G2"),
            _item("轻塑料", 40, price=20, density=1.1, dq=0.9, decision=36, grade="G3"),
            _item("可信合金", 70, price=12, density=4.5, dq=0.98, decision=68.6, grade="G4"),
        ]

    def test_five_categories_expected_picks_and_balanced_formula(self):
        before = copy.deepcopy(self.rows)
        mo = multi_objective_analysis(self.rows, {"part_type": "其他"})
        self.assertEqual(self.rows, before)
        self.assertTrue(mo["enabled"])
        self.assertEqual(mo["candidate_count"], 4)
        self.assertEqual([c["key"] for c in mo["categories"]],
                         [k for k, _, _ in MULTI_OBJECTIVE_CATEGORIES])
        self.assertEqual([c["label"] for c in mo["categories"]],
                         ["综合推荐", "经济型推荐", "高性能推荐", "轻量化推荐", "高可信度推荐"])
        for cat in mo["categories"]:
            self.assertLessEqual(len(cat["picks"]), 3)
            self.assertEqual(cat["eligible"], 4)

        self.assertEqual(_names(_category(mo, "balanced")), ["低碳钢", "可信合金", "高强钢"])
        self.assertEqual(_names(_category(mo, "economic")), ["低碳钢", "可信合金", "轻塑料"])
        self.assertEqual(_names(_category(mo, "high_performance")), ["高强钢", "可信合金", "低碳钢"])
        self.assertEqual(_names(_category(mo, "lightweight")), ["轻塑料", "可信合金", "高强钢"])
        self.assertEqual(_names(_category(mo, "high_confidence")), ["可信合金", "高强钢", "低碳钢"])

        balanced = _category(mo, "balanced")
        top = balanced["picks"][0]
        self.assertEqual(top["name"], "低碳钢")
        self.assertEqual(top["grade"], "G2")
        self.assertEqual(top["category_rank"], 1)
        self.assertEqual(top["decision_score"], 54)
        self.assertEqual(top["objectives"]["cost_score"], 100.0)
        self.assertEqual(top["objectives"]["cost_label"], "参考单价(元/kg)")
        self.assertEqual(top["objectives"]["balanced"], 83.3)
        self.assertIn("可信度 90", top["reason"])
        self.assertNotIn("制造/可信", top["reason"])
        alloy = balanced["picks"][1]
        self.assertAlmostEqual(alloy["objectives"]["cost_score"], 51.1, places=1)
        self.assertEqual(alloy["objectives"]["balanced"], 73.0)
        self.assertEqual(alloy["objectives"]["credibility"], 98.0)
        self.assertIn("成本分 51.1（12 元/kg）", alloy["reason"])
        self.assertIn("可信度 98", alloy["reason"])

        high_confidence = _category(mo, "high_confidence")
        self.assertEqual(high_confidence["picks"][0]["objectives"]["credibility"], 98.0)
        self.assertEqual(high_confidence["picks"][1]["objectives"]["credibility"], 90.0)
        par = mo["pareto"]
        self.assertEqual(par["pool_scope"], "verified_candidates")
        self.assertEqual(par["eligible"], 4)
        self.assertEqual(par["ready"], 4)
        self.assertEqual(par["excluded_missing"], 0)
        self.assertEqual(par["excluded_unverified"], 0)
        self.assertEqual(par["front_size"], 4)
        self.assertEqual([e["name"] for e in par["front"]], ["低碳钢", "可信合金", "高强钢", "轻塑料"])
        advantages = {e["name"]: e["advantages"] for e in par["front"]}
        self.assertEqual(advantages["低碳钢"], ["成本最低", "综合均衡最佳"])
        self.assertEqual(advantages["轻塑料"], ["最轻"])
        self.assertEqual(advantages["可信合金"], ["性能/成本/质量折中"])
        self.assertEqual(advantages["高强钢"], ["性能最高"])
        self.assertEqual(par["extremes"]["performance"]["name"], "高强钢")
        self.assertEqual(par["extremes"]["cost"]["name"], "低碳钢")
        self.assertEqual(par["extremes"]["mass"]["name"], "轻塑料")
        self.assertEqual(par["extremes"]["balanced"]["name"], "低碳钢")
        self.assertEqual(par["directions"], {"performance": "max", "cost": "min", "mass": "min"})
        self.assertEqual(mo["objectives"]["cost"]["basis"], "unit_price")
        self.assertIn("log10", mo["objectives"]["cost"]["scale"])
        self.assertEqual(mo["objectives"]["mass"]["basis"], "density")
        self.assertTrue(any("未填写零件体积" in n for n in mo["notes"]))

    def test_key_performance_uses_critical_weighted_details_and_clean_preference(self):
        a = _item("候选A", 50, price=20, density=7.8, decision=45, details=[
            {"metric": "strength", "score": 80, "weight": 5},
            {"metric": "fatigue", "score": 40, "weight": 3},
            {"metric": "hardness", "score": 10, "weight": 5},
            {"metric": "cost", "score": 100, "weight": 1},
        ])
        b = _item("候选B", 70, price=20, density=7.8, decision=63, details=[
            {"metric": "strength", "score": 60, "weight": 5},
            {"metric": "fatigue", "score": 60, "weight": 3},
            {"metric": "ductility", "score": 60, "weight": 0},
            {"metric": "cost", "score": 0, "weight": 5},
        ])
        c = _item("候选C", 95, price=20, density=7.8, decision=85, critical_gaps=["fatigue"], details=[
            {"metric": "strength", "score": 100, "weight": 5},
            {"metric": "fatigue", "score": 100, "weight": 3},
            {"metric": "ductility", "score": 100, "weight": 1},
        ])
        mo = multi_objective_analysis([a, b, c], {"part_type": "轴"})
        perf = _category(mo, "high_performance")
        self.assertEqual(perf["eligible"], 2)
        self.assertEqual(_names(perf), ["候选A", "候选B"])
        self.assertEqual(perf["picks"][0]["objectives"]["key_performance"], 65.0)
        self.assertEqual(perf["picks"][1]["objectives"]["key_performance"], 60.0)
        self.assertIn("关键性能得分 65", perf["picks"][0]["reason"])
        self.assertIn(METRIC_NAMES["strength"], perf["picks"][0]["reason"])
        self.assertIn(METRIC_NAMES["fatigue"], perf["picks"][0]["reason"])
        self.assertNotIn(METRIC_NAMES["cost"], perf["picks"][0]["reason"])
        self.assertNotIn("硬度", perf["picks"][0]["reason"])
        self.assertIn("优先在无关键数据缺口的 2 种候选中排序", perf["note"])

        fallback = multi_objective_analysis(
            [dict(c, decision_score=85), _item("候选D", 40, price=20, density=7.8, critical_gaps=["strength"])],
            {"part_type": "轴"})
        perf_fb = _category(fallback, "high_performance")
        self.assertEqual(perf_fb["eligible"], 2)
        self.assertEqual(_names(perf_fb)[0], "候选C")
        self.assertIn("没有关键数据齐全的候选", perf_fb["note"])

    def test_high_confidence_requires_clean_and_clear_with_fallbacks(self):
        clear_a = _item("清晰A", 50, price=10, density=7, dq=0.80, decision=40)
        clear_b = _item("清晰B", 40, price=11, density=6, dq=0.95, decision=30,
                        condition_status="Annealed")
        unknown = _item("条件未知", 99, price=1, density=1, dq=0.99, condition_status="未知")
        missing = _item("状态缺失", 90, price=2, density=2, dq=0.99, material_state_status="未记录")
        mixed = _item("状态混合", 85, price=3, density=3, dq=0.99,
                      condition_status="混合/需确认", material_state_status="多状态需确认")
        estimated = _item("估算", 98, price=4, density=4, dq=0.99, estimated_fields=["strength"])
        conflict = _item("冲突", 97, price=5, density=5, dq=0.99,
                         source_conflicts=[{"field": "strength", "values": [1, 2]}])
        gap = _item("缺关键", 96, price=6, density=6, dq=0.99, critical_gaps=["fatigue"])

        mo = multi_objective_analysis([clear_a, clear_b, unknown, missing, mixed, estimated, conflict, gap],
                                      {"part_type": "其他"})
        hc = _category(mo, "high_confidence")
        self.assertEqual(hc["eligible"], 2)
        self.assertEqual(_names(hc), ["清晰B", "清晰A"])
        self.assertIn("优先在关键数据完整、无估算/来源冲突且材料条件与状态清晰的 2 种候选中排序", hc["note"])
        self.assertIn("另有 3 种关键数据完整但条件状态或材料状态未明确，未作为主推", hc["note"])

        mo_fb = multi_objective_analysis([unknown, missing, mixed, estimated, conflict, gap],
                                         {"part_type": "其他"})
        hc_fb = _category(mo_fb, "high_confidence")
        self.assertEqual(hc_fb["eligible"], 3)
        self.assertEqual(set(_names(hc_fb)), {"条件未知", "状态缺失", "状态混合"})
        self.assertEqual(_names(hc_fb), ["状态缺失", "状态混合", "条件未知"])
        self.assertIn("但条件状态或材料状态均未明确", hc_fb["note"])
        self.assertIn("建议先核实材料状态", hc_fb["note"])

        mo_bad = multi_objective_analysis([estimated, conflict, gap], {"part_type": "其他"})
        hc_bad = _category(mo_bad, "high_confidence")
        self.assertEqual(hc_bad["eligible"], 3)
        self.assertIn("没有关键数据完整且无估算/来源冲突的候选", hc_bad["note"])
        self.assertEqual(set(_names(hc_bad)), {"估算", "冲突", "缺关键"})

    def test_credible_preference_and_fallback_for_economic_and_lightweight(self):
        clean = _item("齐全钢", 70, price=10, density=7.8, dq=0.9, decision=60)
        gap = _item("缺数据钢", 99, price=1, density=0.9, dq=0.5, decision=49.5,
                    critical_gaps=["fatigue"])
        mo = multi_objective_analysis([clean, gap], {"part_type": "其他"})
        econ = _category(mo, "economic")
        self.assertEqual(econ["eligible"], 1)
        self.assertEqual(_names(econ), ["齐全钢"])
        self.assertIn("优先在关键数据齐全且有成本数据的 1 种候选中排序", econ["note"])
        self.assertIn("其余 1 种有成本依据但存在关键数据缺口", econ["note"])
        light = _category(mo, "lightweight")
        self.assertEqual(light["eligible"], 1)
        self.assertEqual(_names(light), ["齐全钢"])
        self.assertIn("其余 1 种有质量数据但存在关键数据缺口", light["note"])
        par = mo["pareto"]
        self.assertEqual(par["eligible"], 1)
        self.assertEqual(par["excluded_unverified"], 1)
        self.assertEqual([e["name"] for e in par["front"]], ["齐全钢"])
        self.assertIn("1 种候选虽有成本/质量数据，但存在关键数据缺口、估算字段或来源冲突，未纳入前沿", par["note"])

        mo_fb = multi_objective_analysis([gap], {"part_type": "其他"})
        econ_fb = _category(mo_fb, "economic")
        self.assertEqual(_names(econ_fb), ["缺数据钢"])
        self.assertIn("没有关键数据齐全的成本候选", econ_fb["note"])
        light_fb = _category(mo_fb, "lightweight")
        self.assertEqual(_names(light_fb), ["缺数据钢"])
        self.assertIn("没有关键数据齐全的轻量化候选", light_fb["note"])
        par_fb = mo_fb["pareto"]
        self.assertEqual(par_fb["pool_scope"], "all_cost_mass")
        self.assertEqual([e["name"] for e in par_fb["front"]], ["缺数据钢"])
        self.assertIn("没有关键数据齐全、无估算/来源冲突的候选", par_fb["note"])


class MissingDataAndBasisTests(unittest.TestCase):
    def test_attached_economics_uses_part_cost_and_net_mass_without_unit_mixing(self):
        rows = [
            _item("按件A", 70, price=30, density=7.8, decision=63,
                  economics={"material_cost_cny": 10.0, "net_mass_kg": 0.5,
                             "mass_source": "零件体积×材料密度"}),
            _item("按件B", 60, price=5, density=1.1, decision=54,
                  economics={"material_cost_cny": 20.0, "net_mass_kg": 0.2,
                             "mass_source": "零件体积×材料密度"}),
            _item("缺成本C", 50, price=1, density=2.0, decision=45,
                  economics={"material_cost_cny": None, "net_mass_kg": 0.8,
                             "mass_source": "零件体积×材料密度"}),
        ]
        mo = multi_objective_analysis(rows, {"part_type": "其他", "part_volume_cm3": 100})
        self.assertEqual(mo["objectives"]["cost"]["basis"], "part_cost")
        self.assertEqual(mo["objectives"]["cost"]["value_label"], "材料成本(元/件)")
        self.assertEqual(mo["objectives"]["mass"]["basis"], "net_mass")
        self.assertEqual(mo["objectives"]["mass"]["value_label"], "单件净质量(kg)")
        econ = _category(mo, "economic")
        self.assertEqual(econ["eligible"], 2)
        self.assertEqual(_names(econ), ["按件A", "按件B"])
        self.assertIn("1 种候选缺少成本依据，未参与经济型排序", econ["note"])
        self.assertEqual(econ["picks"][0]["objectives"]["cost"], 10.0)
        self.assertEqual(econ["picks"][0]["objectives"]["cost_score"], 100.0)
        self.assertEqual(econ["picks"][0]["objectives"]["mass"], 0.5)
        self.assertIn("单件材料成本 10 元/件", econ["picks"][0]["reason"])
        light = _category(mo, "lightweight")
        self.assertEqual(_names(light), ["按件B", "按件A", "缺成本C"])
        self.assertEqual(light["picks"][0]["objectives"]["mass"], 0.2)
        self.assertEqual(light["picks"][0]["objectives"]["mass_score"], 100.0)
        self.assertIn("单件净质量 0.2 kg", light["picks"][0]["reason"])
        balanced = _category(mo, "balanced")
        self.assertIn("1 种候选缺少成本依据，综合均衡分中成本项按 0 分计", balanced["note"])
        self.assertEqual(mo["objectives"]["cost"]["available"], 2)
        self.assertTrue(any("1 种候选缺少成本依据" in n for n in mo["notes"]))
        self.assertTrue(any("当前口径：成本=单件材料成本" in n for n in mo["notes"]))
        par = mo["pareto"]
        self.assertEqual(par["ready"], 2)
        self.assertEqual(par["pool_scope"], "verified_candidates")
        self.assertEqual(par["eligible"], 2)
        self.assertEqual(par["excluded_missing"], 1)
        self.assertEqual({e["name"] for e in par["front"]}, {"按件A", "按件B"})

    def test_economics_attached_without_any_part_cost_falls_back_consistently(self):
        rows = [
            _item("输入A", 70, price=8, economics={"material_cost_cny": None, "net_mass_kg": None,
                                                   "mass_source": ""}),
            _item("输入B", 60, price=4, economics={"material_cost_cny": None, "net_mass_kg": None,
                                                   "mass_source": ""}),
        ]
        mo = multi_objective_analysis(rows, {"part_type": "其他", "part_volume_cm3": 100})
        self.assertEqual(mo["objectives"]["cost"]["basis"], "unit_price")
        self.assertEqual(mo["objectives"]["mass"]["basis"], "unavailable")
        econ = _category(mo, "economic")
        self.assertEqual(_names(econ), ["输入B", "输入A"])
        self.assertIn("已填写经济性输入但无法估算单件材料成本", econ["note"])
        self.assertIn("经济性输入未能估算单件材料成本，暂按单价对比", econ["picks"][0]["reason"])
        self.assertTrue(any("已填写经济性输入，但未能估算任何单件材料成本" in n for n in mo["notes"]))
        light = _category(mo, "lightweight")
        self.assertEqual(light["picks"], [])
        self.assertIn("所有候选均缺少密度/质量数据", light["note"])
        par = mo["pareto"]
        self.assertEqual(par["pool_scope"], "none")
        self.assertEqual(par["front_size"], 0)
        self.assertIn("缺少成本或质量数据，无法计算帕累托前沿", par["note"])

    def test_missing_price_and_density_notes_and_no_cost_pool(self):
        rows = [
            _item("有价", 60, price=5, density=7.8),
            _item("无价", 80, density=7.8),
            _item("无密度", 50, price=10),
        ]
        mo = multi_objective_analysis(rows, {"part_type": "其他"})
        econ = _category(mo, "economic")
        self.assertEqual(_names(econ), ["有价", "无密度"])
        self.assertIn("1 种候选缺少成本依据，未参与经济型排序", econ["note"])
        self.assertIn("未填写零件体积/质量，经济型按参考单价（元/kg）对比", econ["note"])
        light = _category(mo, "lightweight")
        self.assertEqual(_names(light), ["无价", "有价"])
        self.assertIn("1 种候选缺少密度/质量数据，未参与轻量化排序", light["note"])
        balanced = _category(mo, "balanced")
        self.assertEqual(_names(balanced), ["有价", "无价", "无密度"])
        self.assertEqual(balanced["picks"][0]["objectives"]["cost_score"], 100.0)
        self.assertEqual(balanced["picks"][0]["objectives"]["balanced"], 83.3)
        self.assertEqual(balanced["picks"][1]["objectives"]["cost"], None)
        self.assertEqual(balanced["picks"][1]["objectives"]["cost_score"], None)
        self.assertIn("成本分 0（缺少成本依据）", balanced["picks"][1]["reason"])
        par = mo["pareto"]
        self.assertEqual(par["ready"], 1)
        self.assertEqual(par["eligible"], 1)
        self.assertEqual(par["excluded_missing"], 2)
        self.assertEqual(par["front_size"], 1)
        self.assertEqual(par["front"][0]["name"], "有价")

        no_cost = multi_objective_analysis(
            [_item("无价A", 80, density=7.8), _item("无价B", 60)], {"part_type": "其他"})
        self.assertEqual(no_cost["objectives"]["cost"]["basis"], "unavailable")
        self.assertEqual(no_cost["objectives"]["cost"]["available"], 0)
        self.assertEqual(_category(no_cost, "economic")["picks"], [])
        self.assertIn("所有候选均缺少成本依据", _category(no_cost, "economic")["note"])
        self.assertEqual(_names(_category(no_cost, "balanced")), ["无价A", "无价B"])
        self.assertEqual(_category(no_cost, "balanced")["picks"][0]["objectives"]["balanced"], 85.0)
        self.assertEqual(no_cost["pareto"]["front_size"], 0)
        self.assertIn("缺少成本或质量数据，无法计算帕累托前沿", no_cost["pareto"]["note"])
        text = "\n".join(multi_objective_lines([_item("无价A", 80, density=7.8)], {"part_type": "其他"}))
        self.assertIn("（无可用候选）", text)

    def test_empty_results_and_lines(self):
        mo = multi_objective_analysis([], {"part_type": "轴"})
        self.assertFalse(mo["enabled"])
        self.assertEqual(mo["candidate_count"], 0)
        self.assertEqual(len(mo["categories"]), 5)
        self.assertTrue(all(c["picks"] == [] for c in mo["categories"]))
        self.assertEqual(mo["pareto"]["front_size"], 0)
        self.assertEqual(mo["pareto"]["pool_scope"], "none")
        self.assertEqual(multi_objective_lines([], {"part_type": "轴"}),
                         ["无满足硬性条件的候选材料，无法生成多目标推荐。"])
        json.dumps(mo, ensure_ascii=False)


class ParetoTests(unittest.TestCase):
    def test_dominance_dedup_extremes_and_verified_filter(self):
        rows = [
            _item("A均衡", 80, price=10, density=5, dq=0.9, decision=70, decision_rank=3),
            _item("B高性价", 85, price=12, density=5.2, dq=0.9, decision=72, decision_rank=2),
            _item("B重复优", 85, price=12, density=5.2, dq=0.95, decision=80, decision_rank=1),
            _item("C低价", 75, price=8, density=5.0, dq=0.9, decision=60, decision_rank=4),
            _item("D轻质", 70, price=10, density=2.0, dq=0.9, decision=50, decision_rank=5),
            _item("E被支配", 70, price=11, density=5.5, dq=0.9, decision=40, decision_rank=6),
            _item("F缺数据", 99, price=1, density=0.5, dq=0.4, decision=35, decision_rank=7,
                  critical_gaps=["fatigue"]),
        ]
        mo = multi_objective_analysis(rows, {"part_type": "其他"})
        par = mo["pareto"]
        self.assertEqual(par["pool_scope"], "verified_candidates")
        self.assertEqual(par["ready"], 7)
        self.assertEqual(par["eligible"], 6)
        self.assertEqual(par["excluded_missing"], 0)
        self.assertEqual(par["excluded_unverified"], 1)
        self.assertEqual(par["unique_objectives"], 5)
        self.assertEqual(par["front_size"], 4)
        self.assertEqual([e["name"] for e in par["front"]], ["C低价", "B重复优", "A均衡", "D轻质"])
        self.assertNotIn("F缺数据", [e["name"] for e in par["front"]])
        self.assertNotIn("E被支配", [e["name"] for e in par["front"]])
        self.assertNotIn("B高性价", [e["name"] for e in par["front"]])
        by_name = {e["name"]: e for e in par["front"]}
        self.assertEqual(by_name["B重复优"]["same_objectives_count"], 2)
        self.assertEqual(by_name["B重复优"]["decision_score"], 80)
        self.assertEqual(by_name["B重复优"]["grade_label"], "")
        self.assertEqual(by_name["B重复优"]["advantages"], ["性能最高"])
        self.assertEqual(by_name["C低价"]["advantages"], ["成本最低", "综合均衡最佳"])
        self.assertEqual(by_name["A均衡"]["advantages"], ["性能/成本/质量折中"])
        self.assertEqual(by_name["D轻质"]["advantages"], ["最轻"])
        self.assertEqual(par["extremes"]["performance"]["name"], "B重复优")
        self.assertEqual(par["extremes"]["cost"]["name"], "C低价")
        self.assertEqual(par["extremes"]["mass"]["name"], "D轻质")
        self.assertEqual(par["extremes"]["balanced"]["name"], "C低价")
        self.assertIn("1 种候选虽有成本/质量数据，但存在关键数据缺口", par["note"])
        self.assertEqual(par["front"][0]["pareto_rank"], 1)
        for e in par["front"]:
            self.assertIn("性能", e["summary"])
            self.assertIn("成本", e["summary"])
            self.assertIn("质量", e["summary"])
            self.assertIn("决策分", e["summary"])

        lines = "\n".join(multi_objective_lines(rows, {"part_type": "其他"}))
        self.assertIn("多目标推荐（在 7 种满足硬性条件的候选中给出补充视角；不改变上方决策分排序）", lines)
        self.assertIn("【综合推荐】性能、成本与数据可信度综合均衡", lines)
        self.assertIn("主推：C低价", lines)
        self.assertIn("【帕累托最优（性能↑ / 成本↓ / 质量↓）】前沿 4 种 / 可评估 6 种 / 候选 7 种", lines)
        self.assertIn("各目标代表", lines)
        self.assertIn("B重复优", lines)

    def test_quality_filter_fallback_and_missing_data(self):
        mo = multi_objective_analysis(
            [_item("不齐A", 90, price=10, density=7, critical_gaps=["fatigue"])], {"part_type": "其他"})
        par = mo["pareto"]
        self.assertEqual(par["pool_scope"], "all_cost_mass")
        self.assertEqual(par["eligible"], 1)
        self.assertEqual(par["front_size"], 1)
        self.assertEqual(par["front"][0]["name"], "不齐A")
        self.assertIn("没有关键数据齐全、无估算/来源冲突的候选", par["note"])

        only_cost = multi_objective_analysis([_item("只有价", 70, price=8)], {"part_type": "其他"})
        par_cost = only_cost["pareto"]
        self.assertEqual(par_cost["pool_scope"], "none")
        self.assertEqual(par_cost["ready"], 0)
        self.assertEqual(par_cost["excluded_missing"], 1)
        self.assertEqual(par_cost["front"], [])
        self.assertIn("缺少成本或质量数据，无法计算帕累托前沿", par_cost["note"])


class RealDatabaseMultiObjectiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ranked, _, _, _ = recommend(DB, req={"part_type": "轴"})
        cls.mo = multi_objective_analysis(cls.ranked, {"part_type": "轴"})
        cls.ranked_e, _, _, _ = recommend(DB, req={"part_type": "轴", "part_volume_cm3": 100})
        cls.mo_e = multi_objective_analysis(cls.ranked_e, {"part_type": "轴", "part_volume_cm3": 100})

    def test_real_axis_categories_picks_and_pareto_are_grounded(self):
        ranked, mo = self.ranked, self.mo
        self.assertTrue(mo["enabled"])
        self.assertEqual(mo["candidate_count"], len(ranked))
        self.assertEqual([c["key"] for c in mo["categories"]],
                         [k for k, _, _ in MULTI_OBJECTIVE_CATEGORIES])
        by_rank = {r["decision_rank"]: r for r in ranked}
        for cat in mo["categories"]:
            self.assertGreaterEqual(len(cat["picks"]), 1, msg=cat["key"])
            self.assertLessEqual(len(cat["picks"]), 3, msg=cat["key"])
            for pick in cat["picks"]:
                row = by_rank[pick["decision_rank"]]
                self.assertEqual(pick["name"], row["material"]["name"])
                self.assertEqual(pick["decision_score"], row["decision_score"])
                self.assertEqual(pick["match_score"], round(row["score"], 1))
                if cat["key"] in ("economic", "lightweight", "high_confidence"):
                    self.assertEqual(row["critical_gaps"], [], msg=cat["key"])
                if cat["key"] == "high_confidence":
                    self.assertEqual(row["source_conflicts"], [])
                    self.assertEqual(row["estimated_fields"], [])
                    self.assertTrue(_mo_state_clear(row))
        par = mo["pareto"]
        self.assertEqual(par["pool_scope"], "verified_candidates")
        self.assertGreater(par["front_size"], 0)
        self.assertGreater(par["eligible"], 0)
        self.assertEqual(par["excluded_missing"], 1)
        self.assertGreater(par["excluded_unverified"], 0)
        only_names = {e["name"] for e in par["front"]}
        self.assertNotIn("AISI Type A2 Tool Steel", only_names)
        for entry in par["front"]:
            row = by_rank[entry["decision_rank"]]
            self.assertEqual(row["critical_gaps"], [])
            self.assertEqual(row["source_conflicts"], [])
            self.assertEqual(row["estimated_fields"], [])
            self.assertTrue(entry["advantages"])
        self.assertTrue(any("关键数据齐全" in n for n in mo["notes"]))
        json.dumps(mo, ensure_ascii=False)
        self.assertEqual([r["decision_rank"] for r in ranked], sorted(by_rank))

    def test_real_axis_with_volume_uses_part_cost_and_net_mass(self):
        mo = self.mo_e
        self.assertEqual(mo["objectives"]["cost"]["basis"], "part_cost")
        self.assertEqual(mo["objectives"]["cost"]["value_label"], "材料成本(元/件)")
        self.assertEqual(mo["objectives"]["mass"]["basis"], "net_mass")
        self.assertEqual(mo["objectives"]["mass"]["value_label"], "单件净质量(kg)")
        self.assertEqual(mo["pareto"]["cost_basis"], "part_cost")
        self.assertEqual(mo["pareto"]["mass_basis"], "net_mass")
        self.assertTrue(any("单件材料成本" in n for n in mo["notes"]))
        for cat in mo["categories"]:
            self.assertTrue(cat["picks"], msg=cat["key"])
        econ = _category(mo, "economic")
        self.assertTrue(all(p["objectives"]["cost_label"] == "材料成本(元/件)" for p in econ["picks"]))
        light = _category(mo, "lightweight")
        self.assertTrue(all(p["objectives"]["mass_label"] == "单件净质量(kg)" for p in light["picks"]))
        text = "\n".join(multi_objective_lines(self.ranked_e, {"part_type": "轴", "part_volume_cm3": 100}))
        self.assertIn("多目标推荐", text)
        self.assertIn("单件材料成本", text)
        self.assertIn("单件净质量", text)


class ReportMultiObjectiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rows = [
            _item("高强<钢>", 90, price=30, density=7.8, dq=0.9, decision=81, grade="<b>G</b>"),
            _item("低碳钢", 60, price=5, density=7.85, dq=0.9, decision=54),
            _item("轻塑料", 40, price=20, density=1.1, dq=0.9, decision=36),
            _item("可信合金", 70, price=12, density=4.5, dq=0.98, decision=68.6),
        ]
        self.req = {"part_type": "其他"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_html_section_and_json_payload(self):
        out = Path(self.tmp.name) / "mo.html"
        generate_html({"name": "高强<钢>", "grade": "<b>G</b>"}, self.req, self.rows, output_path=str(out))
        html = out.read_text(encoding="utf-8")
        self.assertIn("<h2>多目标推荐（补充视角，不改变决策分排序）</h2>", html)
        for label in ("综合推荐", "经济型推荐", "高性能推荐", "轻量化推荐", "高可信度推荐"):
            self.assertIn(label, html)
        self.assertIn("帕累托前沿（性能↑ / 成本↓ / 质量↓）", html)
        self.assertIn("各目标代表", html)
        self.assertIn("高强&lt;钢&gt;", html)
        self.assertIn("&lt;b&gt;G&lt;/b&gt;", html)
        self.assertNotIn("高强<钢>", html)
        self.assertNotIn("<b>G</b>", html)
        self.assertIn("前沿 4 种", html)
        self.assertIn("关键数据齐全、无估算/来源冲突的候选", html)
        self.assertIn("测试理由", html)

        json_path = Path(self.tmp.name) / "mo.json"
        export_json(self.rows, self.req, str(json_path))
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertIn("multi_objective", payload)
        mo = payload["multi_objective"]
        self.assertTrue(mo["enabled"])
        self.assertEqual(len(mo["categories"]), 5)
        self.assertEqual(mo["pareto"]["front_size"], 4)
        self.assertEqual([r["material"]["name"] for r in payload["recommendations"]],
                         [r["material"]["name"] for r in self.rows])
        self.assertEqual(payload["recommendations"][0]["material"]["name"], "高强<钢>")

    def test_html_with_no_results_still_has_multi_objective_note(self):
        out = Path(self.tmp.name) / "empty.html"
        generate_html({"name": "空", "grade": ""}, self.req, [], output_path=str(out))
        html = out.read_text(encoding="utf-8")
        self.assertIn("<h2>多目标推荐（补充视角，不改变决策分排序）</h2>", html)
        self.assertIn("无满足硬性条件的候选材料，无法生成多目标推荐。", html)


if __name__ == "__main__":
    unittest.main()
