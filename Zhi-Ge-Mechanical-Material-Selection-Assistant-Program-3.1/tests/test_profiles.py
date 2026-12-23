import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core
import desktop
from core import (
    DERIVED_METRICS, METRICS, QUANTIFIED_METRICS, WEIGHTS_PATH,
    effective_weights, explain, get_part_profile, hard_filter, load_profiles,
    load_weights, normalize_conditions, recommend, score_materials, weights_request_text,
    _hardness_to_hb, _source_values,
)
from data import import_data


def _source(conn, material_id, key, value, unit="", status="accepted"):
    conn.execute(
        "insert into parameter_sources(material_id, parameter_key, normalized_value, normalized_unit, "
        "source_name, source_url, source_type, retrieved_date, confidence, status) "
        "values(?,?,?,?,?,?,?,?,?,?)",
        (material_id, key, value, unit, "test", "https://example.test/src", "manual",
         "2026-01-01", "high", status),
    )


class ProfileConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profiles = load_profiles()
        cls.weights = load_weights()
        cls.families = cls.profiles["families"]

    def test_expected_families_and_unique_aliases(self):
        expected = {"generic", "shaft", "gear", "fastener", "spring", "structure",
                    "enclosure", "guide", "casting", "forging", "stamping", "high_temp", "low_temp"}
        self.assertEqual(set(self.families) - expected, set())
        self.assertEqual(expected - set(self.families), set())
        seen = {}
        for key, profile in self.families.items():
            names = [profile["name"]] + list(profile.get("aliases", []))
            for name in names:
                self.assertNotIn(name, seen, f"{name} 同时属于 {seen.get(name)} 和 {key}")
                seen[name] = key
        self.assertTrue(self.families["generic"].get("generic"))

    def test_profile_weights_critical_metrics_and_processes(self):
        allowed = set(METRICS) | DERIVED_METRICS
        for key, profile in self.families.items():
            if profile.get("generic"):
                self.assertEqual(profile["weights"], {})
                continue
            self.assertTrue(profile.get("focus"), key)
            self.assertTrue(profile.get("rationale"), key)
            self.assertTrue(profile.get("weights"), key)
            for metric, weight in profile["weights"].items():
                self.assertIn(metric, allowed, f"{key}.{metric}")
                self.assertIsInstance(weight, int)
                self.assertTrue(0 < weight <= 5, f"{key}.{metric}")
            for metric in profile.get("critical_metrics", []):
                self.assertIn(metric, allowed, f"{key}.critical_metrics")
                self.assertIn(metric, profile["weights"], f"{key} 关键指标不在权重表中")
            for rule in profile.get("screening", []):
                self.assertIn(rule.get("op"), (">=", ">", "<=", "<", "=="), key)
                self.assertEqual(rule.get("on_violation"), "reject", key)
                self.assertIsInstance(rule.get("value"), (int, float), key)
                self.assertTrue(rule.get("message"), key)
        for process, extra in self.profiles["process_weights"].items():
            self.assertTrue(extra, process)
            for metric, weight in extra.items():
                self.assertIn(metric, allowed, f"process_weights.{process}.{metric}")
                self.assertTrue(0 < weight <= 5, f"process.{process}.{metric}")
        self.assertTrue(all(v > 0 for v in self.families["fastener"]["weights"].values()))

    def test_profile_directions_and_sources(self):
        self.assertEqual(self.profiles["directions"].get("lightweight"), "inverse")
        self.assertEqual(self.profiles["directions"].get("thermal_expansion"), "inverse")
        for key, profile in self.families.items():
            if profile.get("generic"):
                continue
            self.assertTrue(profile.get("sources"), key)
            for source in profile["sources"]:
                self.assertTrue(source.get("title"), key)
                self.assertTrue(str(source.get("url", "")).startswith("http"), f"{key}: {source}")
                self.assertTrue(source.get("url"))

    def test_all_ui_and_weights_part_types_have_a_profile(self):
        for part in list(desktop.PARTS) + list(self.weights["part_types"]):
            if part in ("自定义…",):
                continue
            profile = get_part_profile(part, self.profiles)
            if part == "其他":
                self.assertEqual(profile["_key"], "generic")
            else:
                self.assertNotEqual(profile["_key"], "generic", part)

    def test_unknown_or_blank_falls_back_to_generic(self):
        for name in ("", "   ", "未知零件", "自定义零件", None):
            profile = get_part_profile(name, self.profiles)
            self.assertEqual(profile["_key"], "generic")
            self.assertEqual(profile["name"], "通用零件")

    def test_alias_mapping(self):
        mapping = {
            "轴": "shaft", "齿轮轴": "shaft", "连杆": "shaft", "曲轴": "shaft",
            "齿轮": "gear", "蜗杆": "gear", "凸轮": "gear",
            "螺栓": "fastener", "螺母": "fastener", "紧固件": "fastener",
            "弹簧": "spring", "密封/弹性零件": "spring",
            "底板": "structure", "框架": "structure", "焊接结构件": "structure", "法兰": "structure",
            "外壳": "enclosure", "箱体": "enclosure", "轴承座": "enclosure",
            "丝杠": "guide", "导轨": "guide", "滑块": "guide", "套筒": "guide", "耐磨件": "guide", "耐磨零件": "guide",
            "铸件": "casting", "锻件": "forging", "冲压件": "stamping",
            "高温件": "high_temp", "高温零件": "high_temp", "低温件": "low_temp", "低温零件": "low_temp",
        }
        for part, key in mapping.items():
            self.assertEqual(get_part_profile(part, self.profiles)["_key"], key, part)


class ProfileWeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.weights = load_weights()
        cls.profiles = load_profiles()

    def test_profile_mode_uses_profile_weights_loads_and_processes(self):
        profile = get_part_profile("齿轮", self.profiles)
        base = dict(profile["weights"])
        w = effective_weights({"part_type": "齿轮", "loads": ["扭转"], "processes": ["机加工", "热处理"], "weights": {}},
                              self.weights, profile)
        self.assertEqual(w["strength"], min(5, base["strength"] + 1))
        self.assertEqual(w["fatigue"], min(5, base["fatigue"] + 1))
        self.assertEqual(w["toughness"], base["toughness"] + 1)
        self.assertEqual(w["machinability"], min(5, base["machinability"] + 2))
        self.assertEqual(w["heat_treatment"], min(5, base["heat_treatment"] + 3))
        self.assertEqual(w["hardness"], base["hardness"])
        self.assertNotIn("stability", w)
        self.assertEqual(profile["weights"], base)
        self.assertNotEqual(w, effective_weights({"part_type": "其他", "loads": ["扭转"]}, self.weights))

    def test_explicit_zero_only_zeroes_quantified_metrics(self):
        shaft = get_part_profile("轴")
        req = {"part_type": "轴", "weights": {k: 0 for k in self.weights["base"]}}
        w = effective_weights(req, self.weights)
        self.assertTrue(all(v > 0 for v in w.values()))
        for metric, value in shaft["weights"].items():
            if metric in QUANTIFIED_METRICS:
                self.assertNotIn(metric, w, metric)
            else:
                self.assertEqual(w.get(metric), value, metric)
        self.assertNotIn("stability", w)

    def test_empty_explicit_weights_keep_profile_defaults(self):
        shaft = get_part_profile("轴")
        w = effective_weights({"part_type": "轴", "weights": {}}, self.weights)
        self.assertEqual(w["strength"], shaft["weights"]["strength"])
        self.assertEqual(w["cost"], shaft["weights"]["cost"])

    def test_explicit_positive_weights_override_profile_without_disabling_it(self):
        req = {"part_type": "齿轮", "processes": ["热处理"], "weights": {"strength": 4, "cost": 2}}
        w = effective_weights(req, self.weights)
        base = dict(self.profiles["families"]["gear"]["weights"])
        self.assertEqual(w["strength"], 4)
        self.assertEqual(w["cost"], 2)
        self.assertEqual(w["hardness"], base["hardness"])
        self.assertEqual(w["fatigue"], base["fatigue"])
        self.assertEqual(w["heat_treatment"], min(5, base["heat_treatment"] + 3))
        self.assertNotIn("stability", w)
        legacy = dict(self.weights["base"])
        legacy.update(self.weights["part_types"]["齿轮"])
        legacy["strength"] = 4
        legacy["cost"] = 2
        self.assertNotEqual(w, {k: v for k, v in legacy.items() if v > 0})
        w_zero = effective_weights({"part_type": "齿轮", "weights": {"strength": 4, "hardness": 0}}, self.weights)
        self.assertEqual(w_zero["strength"], 4)
        self.assertNotIn("hardness", w_zero)
        self.assertEqual(w_zero["cost"], base["cost"])

    def test_generic_and_load_only_keep_legacy_base(self):
        self.assertEqual(effective_weights({"part_type": "其他"}, self.weights),
                         dict(self.weights["base"]))
        w = effective_weights({"part_type": "其他", "loads": ["扭转"]}, self.weights)
        self.assertEqual(w["strength"], self.weights["base"]["strength"] + 1)
        self.assertEqual(w["fatigue"], min(5, self.weights["base"]["fatigue"] + 1))


class ExplicitZeroWeightTests(unittest.TestCase):
    """“不考虑”=显式权重 0：可量化指标评分权重真正归零，但硬性条件不受影响。"""

    @classmethod
    def setUpClass(cls):
        cls.weights = load_weights()
        cls.profiles = load_profiles()

    def test_cost_not_considered_zeroes_shaft_family_weight(self):
        shaft = get_part_profile("轴", self.profiles)
        self.assertEqual(shaft["weights"]["cost"], 2)
        w = effective_weights({"part_type": "轴", "weights": {"cost": 0}}, self.weights, shaft)
        self.assertNotIn("cost", w)
        self.assertEqual(w["strength"], shaft["weights"]["strength"])
        self.assertEqual(w["hardness"], shaft["weights"]["hardness"])

    def test_explicit_zero_beats_load_and_process_increments(self):
        w = effective_weights(
            {"part_type": "轴", "loads": ["扭转"], "processes": ["磨削"],
             "weights": {"strength": 0, "hardness": 0}},
            self.weights, get_part_profile("轴", self.profiles))
        self.assertNotIn("strength", w)
        self.assertNotIn("hardness", w)

    def test_invalid_negative_and_unquantified_weights_still_ignored(self):
        shaft = get_part_profile("轴", self.profiles)
        w = effective_weights({"part_type": "轴", "weights": {
            "cost": -3, "strength": "", "fatigue": None, "stiffness": "较高", "wear": 0}},
            self.weights, shaft)
        self.assertEqual(w["cost"], shaft["weights"]["cost"])
        self.assertEqual(w["strength"], shaft["weights"]["strength"])
        self.assertEqual(w["fatigue"], shaft["weights"]["fatigue"])
        self.assertEqual(w["stiffness"], shaft["weights"]["stiffness"])
        self.assertEqual(w["wear"], shaft["weights"]["wear"])

    def test_zero_weight_metric_absent_from_scoring_and_missing(self):
        w = {"base": {"strength": 5, "cost": 2}, "part_types": {}, "loads": {}}
        ms = [{"id": 1, "name": "A", "tensile_strength_mpa": 600, "price_cny_per_kg": 20},
              {"id": 2, "name": "B", "tensile_strength_mpa": 500, "price_cny_per_kg": 5}]
        ranked, ew = score_materials(ms, {"part_type": "其他", "weights": {"cost": 0}}, w)
        self.assertNotIn("cost", ew)
        self.assertEqual([x["material"]["name"] for x in ranked], ["A", "B"])
        for item in ranked:
            self.assertEqual({d["metric"] for d in item["details"]}, {"strength"})
            self.assertEqual(item["missing"], [])
            self.assertEqual(item["completeness"], 100.0)
        ranked2, ew2 = score_materials(ms, {"part_type": "其他"}, w)
        self.assertIn("cost", ew2)
        self.assertIn("cost", {d["metric"] for d in ranked2[0]["details"]})

    def test_hardness_bound_survives_zero_hardness_weight(self):
        mats = [{"id": 1, "name": "软钢", "category": "金属材料", "hardness": "200 HB"},
                {"id": 2, "name": "淬硬钢", "category": "金属材料", "hardness": "60 HRC"}]
        req = {"part_type": "轴", "weights": {"hardness": 0}, "must_have": ["硬度≥50HRC"]}
        q, p, r = hard_filter(mats, req)
        self.assertEqual([m["name"] for m in q], ["淬硬钢"])
        self.assertEqual([x["material"]["name"] for x in r], ["软钢"])
        self.assertEqual(p, [])

    def test_strength_hard_condition_survives_zero_strength_weight(self):
        mats = [{"id": 1, "name": "有屈服", "category": "金属材料",
                 "tensile_strength_mpa": 600, "yield_strength_mpa": 400},
                {"id": 2, "name": "缺数据", "category": "金属材料"}]
        req = {"part_type": "轴", "weights": {"strength": 0}, "must_have": ["必须满足强度"]}
        q, p, r = hard_filter(mats, req)
        self.assertEqual([m["name"] for m in q], ["有屈服"])
        self.assertEqual([x["material"]["name"] for x in p], ["缺数据"])
        self.assertIn("强度", p[0]["reason"])
        self.assertEqual(r, [])

    def test_weights_request_text_describes_levels(self):
        self.assertEqual(weights_request_text({"weights": {"cost": 0, "strength": 4}}),
                         "成本（不考虑，权重归零）；强度=4")
        self.assertEqual(weights_request_text({"weights": {}}), "")
        self.assertEqual(weights_request_text({"weights": {"wear": 0, "cost": "较高",
                                                           "fatigue": -1, "stiffness": None}}), "")
        self.assertEqual(weights_request_text(None), "")

    def test_lightweight_hard_condition_survives_zero_lightweight_weight(self):
        mats = [{"id": 1, "name": "铝", "category": "金属材料", "density_g_cm3": 2.7},
                {"id": 2, "name": "钢", "category": "金属材料", "density_g_cm3": 7.85},
                {"id": 3, "name": "未知", "category": "金属材料"}]
        req = {"part_type": "轴", "weights": {"lightweight": 0}, "must_have": ["轻量化"]}
        q, p, r = hard_filter(mats, req)
        self.assertEqual([m["name"] for m in q], ["铝"])
        self.assertEqual([x["material"]["name"] for x in r], ["钢"])
        self.assertEqual([x["material"]["name"] for x in p], ["未知"])


class HardnessTests(unittest.TestCase):
    def test_ranges_and_scales(self):
        self.assertEqual(_hardness_to_hb("220-280 HB"), 250.0)
        self.assertEqual(_hardness_to_hb("70~80 HB"), 75.0)
        self.assertEqual(_hardness_to_hb("300 HV"), 285.0)
        self.assertAlmostEqual(_hardness_to_hb("50 HRC"), 513.0, delta=0.1)
        self.assertGreater(_hardness_to_hb("60 HRC"), _hardness_to_hb("50 HRC"))
        self.assertGreater(_hardness_to_hb("50 HRC"), _hardness_to_hb("250 HB"))
        self.assertEqual(_hardness_to_hb("80 HRB"), 150.0)
        self.assertEqual(_hardness_to_hb(None), None)
        self.assertEqual(_hardness_to_hb(""), None)

    def test_noncomparable_scales_return_none(self):
        for raw in ("Shore A 50", "Shore D 70", "Barcol 80", "Rockwell M115", "Rockwell R120", "HRA 60"):
            self.assertIsNone(_hardness_to_hb(raw, "工程塑料/复合材料", "塑料", 1.2, 40), raw)

    def test_plain_tool_steel_numbers_are_hrc_not_hb(self):
        suj2 = _hardness_to_hb("58.0", "金属材料", "轴承钢 SUJ2", 7.8, 1300)
        d2 = _hardness_to_hb("60.0", "工程塑料/复合材料", "D2 D2", 7.7, 1380)
        self.assertAlmostEqual(suj2, 656.2, delta=0.5)
        self.assertAlmostEqual(d2, 697.0, delta=0.5)
        self.assertGreater(d2, suj2)

    def test_plain_metal_numbers_are_hb_and_polymer_is_ignored(self):
        self.assertEqual(_hardness_to_hb("229", "工程塑料/复合材料", "S45C S45C", 7.85, 600), 229.0)
        self.assertEqual(_hardness_to_hb("85", "金属材料", "奥氏体不锈钢 301", 7.9, 758), 85.0)
        self.assertEqual(_hardness_to_hb("65", "金属材料", "H90 H90", 8.8, 270), 65.0)
        self.assertIsNone(_hardness_to_hb("70", "工程塑料/复合材料", "优力胶 PU", 1.2, 40))


class SourceValueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "materials.db"
        self.conn = sqlite3.connect(self.db)
        import_data.init_db(self.conn)
        import_data._insert(self.conn, {
            "section": 1, "name": "测试钢", "grade": "T1", "category": "金属材料",
            "tensile_strength_mpa": 600, "yield_strength_mpa": 300, "elastic_modulus_gpa": 200,
            "hardness": "200 HB", "density_g_cm3": 7.8, "temperature_max_c": 300,
            "fatigue_strength_mpa": 250, "elongation_percent": 12,
            "raw_text": "测试", "source": "test",
        })
        self.mid = self.conn.execute("select id from materials where grade='T1'").fetchone()[0]
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _material(self):
        self.conn.row_factory = sqlite3.Row
        row = self.conn.execute("select * from materials where id=?", (self.mid,)).fetchone()
        self.conn.row_factory = None
        return [dict(row)]

    def test_accepted_values_override_raw_and_retired_are_ignored(self):
        _source(self.conn, self.mid, "yield_strength_mpa", 800.0, "MPa")
        _source(self.conn, self.mid, "hardness_brinell", 300.0, "HB")
        _source(self.conn, self.mid, "temperature_max_c", 520.0, "°C")
        _source(self.conn, self.mid, "density_g_cm3", 2.7, "g/cm3", status="retired")
        self.conn.commit()
        vals = _source_values(self._material(), self.conn)[0]
        self.assertEqual(vals["yield_strength_mpa"], 800.0)
        self.assertEqual(vals["hardness_hb"], 300.0)
        self.assertEqual(vals["temperature_max_c"], 520.0)
        self.assertEqual(vals["density_g_cm3"], 7.8)
        raw_only = _source_values(self._material())[0]
        self.assertEqual(raw_only["yield_strength_mpa"], 300.0)
        self.assertEqual(raw_only["hardness_hb"], 200.0)

    def test_accepted_hrc_hardness_overrides_raw_hb(self):
        _source(self.conn, self.mid, "hardness", 50.0, "HRC")
        self.conn.commit()
        vals = _source_values(self._material(), self.conn)[0]
        self.assertAlmostEqual(vals["hardness_hb"], 513.0, delta=0.5)

    def test_accepted_price_override_feeds_cost_metric(self):
        _source(self.conn, self.mid, "price_cny_per_kg", 40.0, "元/kg")
        self.conn.commit()
        vals = _source_values(self._material(), self.conn)[0]
        self.assertEqual(vals["price_cny_per_kg"], 40.0)

    def test_hard_filter_uses_accepted_temperature(self):
        ms = self._material()
        kept, pending, rejected = hard_filter(ms, {"temperature": 450}, conn=self.conn)
        self.assertEqual(len(kept), 0)
        self.assertEqual(pending, [])
        self.assertIn("300", rejected[0]["reason"])
        _source(self.conn, self.mid, "temperature_max_c", 520.0, "°C")
        self.conn.commit()
        kept, pending, rejected = hard_filter(ms, {"temperature": 450}, conn=self.conn)
        self.assertEqual(len(kept), 1)
        self.assertEqual(rejected, [])


class FilterTests(unittest.TestCase):
    def test_must_have_strength_missing_yield_becomes_pending(self):
        ms = [
            {"id": 1, "name": "A", "yield_strength_mpa": 500, "tensile_strength_mpa": 700, "elongation_percent": 12},
            {"id": 2, "name": "B", "yield_strength_mpa": None, "tensile_strength_mpa": None, "elongation_percent": 12},
        ]
        kept, pending, rejected = hard_filter(ms, {"part_type": "轴", "must_have": ["strength"]})
        self.assertEqual([m["name"] for m in kept], ["A"])
        self.assertEqual(rejected, [])
        self.assertEqual([x["material"]["name"] for x in pending], ["B"])
        self.assertIn("缺少屈服强度", pending[0]["reason"])
        self.assertTrue(any("缺少屈服强度" in reason for reason in pending[0]["unknowns"]))

    def test_only_tensile_present_is_not_satisfied_when_yield_required(self):
        ms = [
            {"id": 1, "name": "YieldOnly", "yield_strength_mpa": 500, "tensile_strength_mpa": 700},
            {"id": 2, "name": "TensileOnly", "yield_strength_mpa": None, "tensile_strength_mpa": 700},
        ]
        kept, pending, rejected = hard_filter(ms, {"part_type": "轴", "must_have": ["strength"]})
        self.assertEqual([m["name"] for m in kept], ["YieldOnly"])
        self.assertEqual(rejected, [])
        self.assertEqual([x["material"]["name"] for x in pending], ["TensileOnly"])
        self.assertIn("缺少屈服强度", pending[0]["reason"])

    def test_chinese_and_english_must_have_conditions_are_equivalent(self):
        ms = [
            {"id": 1, "name": "Heavy", "density_g_cm3": 7.85},
            {"id": 2, "name": "Light", "density_g_cm3": 2.7},
            {"id": 3, "name": "Unknown", "density_g_cm3": None},
        ]
        zh = hard_filter(ms, {"part_type": "轴", "must_have": ["轻量化"]})
        en = hard_filter(ms, {"part_type": "轴", "must_have": ["lightweight"]})
        def names(bucket):
            return [((x.get("material") if "material" in x else x))["name"] for x in bucket]
        self.assertEqual([names(b) for b in zh], [names(b) for b in en])
        kept, pending, rejected = zh
        self.assertEqual([m["name"] for m in kept], ["Light"])
        self.assertEqual([x["material"]["name"] for x in pending], ["Unknown"])
        self.assertEqual([x["material"]["name"] for x in rejected], ["Heavy"])

    def test_unknown_condition_is_reported_not_silently_filtered(self):
        canon, unknown = normalize_conditions(["轻量化", "特定标准", "耐高温"])
        self.assertEqual(canon, ["lightweight", "high_temp"])
        self.assertEqual(unknown, ["特定标准"])

    def test_fastener_screening_rejects_low_elongation_and_warns_missing(self):
        ms = [
            {"id": 1, "name": "LowDuctility", "yield_strength_mpa": 800, "tensile_strength_mpa": 1000,
             "elongation_percent": 6, "hardness": "250 HB"},
            {"id": 2, "name": "Good", "yield_strength_mpa": 600, "tensile_strength_mpa": 800,
             "elongation_percent": 12, "hardness": "250 HB"},
            {"id": 3, "name": "UnknownElongation", "yield_strength_mpa": 600, "tensile_strength_mpa": 800,
             "elongation_percent": None, "hardness": "250 HB"},
        ]
        kept, pending, rejected = hard_filter(ms, {"part_type": "螺栓"})
        self.assertEqual([m["name"] for m in kept], ["Good", "UnknownElongation"])
        self.assertEqual(pending, [])
        self.assertIn("延伸率低于 8%", rejected[0]["reason"])
        w = {"base": {"strength": 5, "ductility": 3, "fatigue": 4}, "part_types": {}, "loads": {}}
        ranked, _ = score_materials(kept, {"part_type": "螺栓"}, w)
        unknown = next(x for x in ranked if x["material"]["name"] == "UnknownElongation")
        self.assertEqual(unknown["critical_gaps"], ["ductility"])
        self.assertTrue(unknown["low_confidence"])
        self.assertTrue(any("缺少延伸率数据" in msg for msg in unknown["warnings"]))

    def test_fastener_hardness_limit_rejects_brittle_steel(self):
        ms = [
            {"id": 1, "name": "TooHard", "yield_strength_mpa": 900, "tensile_strength_mpa": 1200,
             "elongation_percent": 12, "hardness": "60 HRC"},
            {"id": 2, "name": "Normal", "yield_strength_mpa": 600, "tensile_strength_mpa": 800,
             "elongation_percent": 12, "hardness": "250 HB"},
        ]
        kept, pending, rejected = hard_filter(ms, {"part_type": "紧固件"})
        self.assertEqual([m["name"] for m in kept], ["Normal"])
        self.assertEqual(pending, [])
        self.assertIn("硬度过高", rejected[0]["reason"])

    def test_tool_steels_excluded_only_for_general_families(self):
        ms = [
            {"id": 1, "name": "D2", "grade": "D2", "yield_strength_mpa": 990, "tensile_strength_mpa": 1380,
             "density_g_cm3": 7.7, "hardness": "60.0", "elongation_percent": 10.5},
            {"id": 2, "name": "马氏体/铁素体不锈钢", "grade": "440", "yield_strength_mpa": 1175,
             "tensile_strength_mpa": 1340, "density_g_cm3": 7.7, "hardness": "220-280 HB", "elongation_percent": 8},
        ]
        for part in ("轴", "齿轮", "铸件", "螺栓", "弹簧", "冲压件", "低温件"):
            kept, pending, rejected = hard_filter(ms, {"part_type": part})
            self.assertEqual([m["name"] for m in kept], ["马氏体/铁素体不锈钢"], part)
            self.assertEqual(pending, [], part)
            self.assertIn("专用钢种", rejected[0]["reason"], part)
        kept, pending, _ = hard_filter(ms, {"part_type": "耐磨件"})
        self.assertEqual(len(kept), 2)
        self.assertEqual(pending, [])

    def test_stamping_screening(self):
        ms = [
            {"id": 1, "name": "Rubber", "tensile_strength_mpa": 40, "elongation_percent": 400, "hardness": None},
            {"id": 2, "name": "TooHard", "tensile_strength_mpa": 900, "elongation_percent": 12, "hardness": "60 HRC"},
            {"id": 3, "name": "Brittle", "tensile_strength_mpa": 900, "elongation_percent": 2, "hardness": "250 HB"},
            {"id": 4, "name": "Sheet", "tensile_strength_mpa": 600, "elongation_percent": 25, "hardness": "180 HB"},
        ]
        kept, pending, rejected = hard_filter(ms, {"part_type": "冲压件"})
        self.assertEqual([m["name"] for m in kept], ["Sheet"])
        self.assertEqual(pending, [])
        reasons = " ".join(x["reason"] for x in rejected)
        self.assertIn("抗拉强度低于 80 MPa", reasons)
        self.assertIn("硬度超过约 350 HB", reasons)
        self.assertIn("延伸率低于 5%", reasons)

    def test_high_temp_profile_defaults_to_450_when_temperature_blank(self):
        ms = [
            {"id": 1, "name": "LowTempSteel", "temperature_max_c": 400, "yield_strength_mpa": 500, "tensile_strength_mpa": 700},
            {"id": 2, "name": "HighTempSteel", "temperature_max_c": 650, "yield_strength_mpa": 500, "tensile_strength_mpa": 700},
        ]
        kept, pending, rejected = hard_filter(ms, {"part_type": "高温件"})
        self.assertEqual([m["name"] for m in kept], ["HighTempSteel"])
        self.assertEqual(pending, [])
        self.assertIn("高温零件初步要求", rejected[0]["reason"])
        kept, pending, _ = hard_filter(ms, {"part_type": "高温件", "temperature": 350})
        self.assertEqual(len(kept), 2)
        self.assertEqual(pending, [])

    def test_lightweight_rule_unchanged(self):
        ms = [{"id": 1, "name": "Steel", "density_g_cm3": 7.85}, {"id": 2, "name": "Al", "density_g_cm3": 2.7}]
        kept, pending, rejected = hard_filter(ms, {"must_have": ["lightweight"]})
        self.assertEqual([m["name"] for m in kept], ["Al"])
        self.assertEqual(pending, [])
        self.assertIn("轻量化", rejected[0]["reason"])


class ScoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.weights = load_weights()
        cls.profiles = load_profiles()

    def test_thermal_expansion_is_inverse(self):
        w = {"base": {"thermal_expansion": 1}, "part_types": {}, "loads": {}}
        ms = [
            {"name": "LowExpansion", "thermal_expansion_um_mk": 8},
            {"name": "HighExpansion", "thermal_expansion_um_mk": 20},
        ]
        ranked, _ = score_materials(ms, {"part_type": "其他"}, w)
        self.assertEqual([x["material"]["name"] for x in ranked], ["LowExpansion", "HighExpansion"])
        self.assertEqual([x["score"] for x in ranked], [85.0, 25.0])

    def test_gear_profile_uses_critical_metrics_and_confidence_penalty(self):
        ms = [{
            "id": 1, "name": "GearCandidate", "tensile_strength_mpa": 900, "yield_strength_mpa": 800,
            "elastic_modulus_gpa": 206, "density_g_cm3": 7.85, "elongation_percent": 10,
            "hardness": None, "fatigue_strength_mpa": None,
        }]
        ranked, w = score_materials(ms, {"part_type": "齿轮"}, self.weights)
        x = ranked[0]
        self.assertEqual(x["family"], "gear")
        self.assertEqual(x["profile_name"], "齿轮/蜗杆/凸轮传动件")
        self.assertEqual(x["critical_gaps"], ["hardness", "fatigue"])
        self.assertTrue(x["low_confidence"])
        self.assertIn("关键数据缺失", x["data_risk"])
        self.assertEqual(x["confidence"], x["data_quality"])
        self.assertLessEqual(x["data_quality"], x["completeness"] / 100)
        self.assertEqual(x["rank_score"], round(x["score"] * x["data_quality"], 1))
        self.assertIn("齿轮应按", x["warnings"][0])
        self.assertIn("关键数据缺口", explain(x, {"part_type": "齿轮"}))
        self.assertEqual(w["hardness"], 5)
        self.assertIn("hardness", x["missing"])
        self.assertNotIn("wear", x["missing"])
        self.assertIn("wear", x["unquantified"])

    def test_gear_strength_uses_tensile_not_yield(self):
        ms = [{
            "id": 1, "name": "GearSteel", "tensile_strength_mpa": 900, "yield_strength_mpa": 1200,
            "hardness": "250 HB", "fatigue_strength_mpa": 450, "elastic_modulus_gpa": 206,
            "density_g_cm3": 7.8, "elongation_percent": 10,
        }]
        ranked, _ = score_materials(ms, {"part_type": "齿轮"}, self.weights)
        x = ranked[0]
        strength = next(d for d in x["details"] if d["metric"] == "strength")
        self.assertEqual(float(strength["raw_value"]), 900.0)
        self.assertEqual(x["strength_basis_used"], "tensile")
        self.assertEqual(x["critical_gaps"], [])

    def test_shaft_strength_prefers_yield_and_falls_back_with_warning(self):
        ms = [
            {"id": 1, "name": "WithYield", "tensile_strength_mpa": 900, "yield_strength_mpa": 700,
             "fatigue_strength_mpa": 400, "hardness": "250 HB", "elastic_modulus_gpa": 206,
             "density_g_cm3": 7.8, "elongation_percent": 12},
            {"id": 2, "name": "Fallback", "tensile_strength_mpa": 800, "yield_strength_mpa": None,
             "fatigue_strength_mpa": 400, "hardness": "250 HB", "elastic_modulus_gpa": 206,
             "density_g_cm3": 7.8, "elongation_percent": 12},
        ]
        ranked, _ = score_materials(ms, {"part_type": "轴"}, self.weights)
        a = next(x for x in ranked if x["material"]["name"] == "WithYield")
        b = next(x for x in ranked if x["material"]["name"] == "Fallback")
        self.assertEqual(a["strength_basis_used"], "yield")
        self.assertEqual(float(next(d for d in a["details"] if d["metric"] == "strength")["raw_value"]), 700.0)
        self.assertEqual(b["strength_basis_used"], "tensile_fallback")
        self.assertEqual(float(next(d for d in b["details"] if d["metric"] == "strength")["raw_value"]), 320.0)
        self.assertIn("strength", b["estimated_fields"])
        self.assertTrue(any("屈服强度缺失" in w for w in b["warnings"]))
        self.assertEqual(b["critical_gaps"], [])

    def test_spring_and_structure_derived_metrics(self):
        spring_ms = [
            {"id": 1, "name": "HighResilience", "yield_strength_mpa": 1000, "tensile_strength_mpa": 1200,
             "elastic_modulus_gpa": 200, "density_g_cm3": 8, "fatigue_strength_mpa": 500, "hardness": "300 HB",
             "elongation_percent": 10},
            {"id": 2, "name": "LowResilience", "yield_strength_mpa": 500, "tensile_strength_mpa": 600,
             "elastic_modulus_gpa": 200, "density_g_cm3": 8, "fatigue_strength_mpa": 500, "hardness": "300 HB",
             "elongation_percent": 10},
        ]
        ranked, _ = score_materials(spring_ms, {"part_type": "弹簧"}, self.weights)
        self.assertEqual(ranked[0]["material"]["name"], "HighResilience")
        details = {d["metric"]: d for d in ranked[0]["details"]}
        self.assertIn("specific_resilience", details)
        self.assertEqual(details["specific_resilience"]["weight"], 3)
        self.assertAlmostEqual(float(details["specific_resilience"]["raw_value"]), 625.0, delta=0.1)
        self.assertEqual(ranked[0]["critical_gaps"], [])
        self.assertEqual(details["specific_resilience"]["score"], 100.0)

        structure_ms = [
            {"id": 1, "name": "LightStiff", "yield_strength_mpa": 400, "tensile_strength_mpa": 500,
             "elastic_modulus_gpa": 200, "density_g_cm3": 5, "hardness": "150 HB", "fatigue_strength_mpa": 200,
             "elongation_percent": 10, "temperature_max_c": 300},
            {"id": 2, "name": "HeavyWeak", "yield_strength_mpa": 300, "tensile_strength_mpa": 400,
             "elastic_modulus_gpa": 100, "density_g_cm3": 8, "hardness": "150 HB", "fatigue_strength_mpa": 200,
             "elongation_percent": 10, "temperature_max_c": 300},
        ]
        ranked, w = score_materials(structure_ms, {"part_type": "支架"}, self.weights)
        self.assertEqual(ranked[0]["material"]["name"], "LightStiff")
        self.assertEqual(w["specific_stiffness"], 4)
        self.assertEqual(w["specific_strength"], 3)
        top = {d["metric"]: d for d in ranked[0]["details"]}
        self.assertAlmostEqual(float(top["specific_stiffness"]["raw_value"]), 40.0, delta=0.1)
        self.assertAlmostEqual(float(top["specific_strength"]["raw_value"]), 80.0, delta=0.1)
        self.assertEqual(top["specific_stiffness"]["score"], 100.0)
        # 比强度按固定目标 (20,220)，80 -> 30，不再随候选池到顶
        self.assertEqual(top["specific_strength"]["score"], 30.0)
        self.assertTrue(ranked[0]["warnings"])
        self.assertEqual(ranked[0]["critical_gaps"], [])

    def test_structure_warning_mentions_exotic_lightweight_cost_risk(self):
        ms = [{"id": 1, "name": "Be", "yield_strength_mpa": 300, "elastic_modulus_gpa": 280,
               "density_g_cm3": 1.85, "hardness": "150 HB", "fatigue_strength_mpa": 150,
               "elongation_percent": 10, "temperature_max_c": 300}]
        ranked, _ = score_materials(ms, {"part_type": "底板"}, self.weights)
        self.assertTrue(any("铍" in w and "成本" in w for w in ranked[0]["warnings"]))

    def test_explicit_positive_weights_keep_profile_defaults_and_critical_gaps(self):
        w = {"base": {"strength": 5}, "part_types": {}, "loads": {}}
        ms = [{"id": 1, "name": "A", "tensile_strength_mpa": 600, "cost": "低"}]
        ranked, ew = score_materials(ms, {"part_type": "齿轮", "weights": {"strength": 4, "cost": 1}}, w)
        x = ranked[0]
        self.assertEqual(ew["strength"], 4)
        self.assertEqual(ew["hardness"], 5)
        self.assertEqual(ew["fatigue"], 5)
        self.assertEqual(ew["cost"], 1)
        self.assertNotIn("cost", x["unquantified"])
        self.assertIn("cost", x["missing"])
        self.assertIn("wear", x["unquantified"])
        self.assertEqual(x["score"], 40.0)        # 强度 600 -> 固定目标 (200,1200) -> 40
        self.assertEqual(x["completeness"], 17.9)  # 关联指标分组限权后强度族总权重被压到 10
        self.assertEqual(x["critical_gaps"], ["hardness", "fatigue"])
        self.assertTrue(x["low_confidence"])

    def test_non_numeric_explicit_requirement_ignored_and_family_weights_kept(self):
        ms = [
            {"id": 1, "name": "A", "tensile_strength_mpa": 900, "yield_strength_mpa": 700,
             "elastic_modulus_gpa": 206, "hardness": "250 HB", "density_g_cm3": 7.8,
             "temperature_max_c": 450, "fatigue_strength_mpa": 450, "elongation_percent": 12},
            {"id": 2, "name": "B", "tensile_strength_mpa": 700, "yield_strength_mpa": 500,
             "elastic_modulus_gpa": 200, "hardness": "200 HB", "density_g_cm3": 7.8,
             "temperature_max_c": 400, "fatigue_strength_mpa": 350, "elongation_percent": 15},
        ]
        gear, gw = score_materials(ms, {"part_type": "齿轮", "weights": {"wear": 5}}, self.weights)
        shaft, sw = score_materials(ms, {"part_type": "轴", "weights": {"wear": 5}}, self.weights)
        self.assertEqual(gw["wear"], self.profiles["families"]["gear"]["weights"]["wear"])
        self.assertEqual(sw["wear"], self.profiles["families"]["shaft"]["weights"]["wear"])
        self.assertEqual(gw["hardness"], 5)
        self.assertEqual(sw["toughness"], 4)
        self.assertNotEqual(gw, sw)
        self.assertGreater(gear[0]["score"], 0)
        self.assertGreater(gear[0]["completeness"], 0)
        self.assertTrue(gear[0]["details"])
        self.assertGreater(shaft[0]["score"], 0)
        self.assertTrue(shaft[0]["details"])
        ranked_gear, _ = score_materials(ms, {"part_type": "齿轮"}, self.weights)
        self.assertEqual([x["score"] for x in gear], [x["score"] for x in ranked_gear])
        self.assertEqual([x["material"]["name"] for x in gear], [x["material"]["name"] for x in ranked_gear])

    def test_unquantified_explicit_weights_are_ignored(self):
        shaft = get_part_profile("轴", self.profiles)
        w = effective_weights({"part_type": "轴", "weights": {"wear": 4, "corrosion": 5, "strength": 4}},
                              self.weights, shaft)
        self.assertEqual(w["wear"], shaft["weights"]["wear"])
        self.assertEqual(w["corrosion"], shaft["weights"]["corrosion"])
        self.assertEqual(w["strength"], 4)

    def test_loads_and_processes_modify_profile_result_weights(self):
        ms = [{"id": 1, "name": "GearSteel", "tensile_strength_mpa": 900, "yield_strength_mpa": 800,
               "hardness": "250 HB", "fatigue_strength_mpa": 450, "elastic_modulus_gpa": 206,
               "density_g_cm3": 7.8, "elongation_percent": 10}]
        ranked, w = score_materials(
            ms, {"part_type": "齿轮", "loads": ["扭转"], "processes": ["热处理", "机加工"]}, self.weights)
        self.assertEqual(w["strength"], 5)
        self.assertEqual(w["fatigue"], 5)
        self.assertEqual(w["heat_treatment"], 5)
        self.assertEqual(w["machinability"], 5)
        self.assertEqual(ranked[0]["score"], 62.0)


class RecommendIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "materials.db"
        conn = sqlite3.connect(self.db)
        import_data.init_db(conn)
        import_data._insert(conn, {
            "section": 1, "name": "齿轮钢甲", "grade": "G1", "category": "金属材料",
            "tensile_strength_mpa": 1100, "yield_strength_mpa": 850, "elastic_modulus_gpa": 206,
            "hardness": "58 HRC", "density_g_cm3": 7.8, "temperature_max_c": 400,
            "fatigue_strength_mpa": 500, "elongation_percent": 9, "raw_text": "test", "source": "test",
        })
        import_data._insert(conn, {
            "section": 1, "name": "齿轮钢乙", "grade": "G2", "category": "金属材料",
            "tensile_strength_mpa": 800, "yield_strength_mpa": 600, "elastic_modulus_gpa": 206,
            "hardness": None, "density_g_cm3": 7.8, "temperature_max_c": 400,
            "fatigue_strength_mpa": None, "elongation_percent": 20, "raw_text": "test", "source": "test",
        })
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_recommend_returns_profile_results_and_explains_gaps(self):
        ranked, pending, rejected, w = recommend(self.db, WEIGHTS_PATH, {"part_type": "齿轮"})
        self.assertEqual(len(ranked), 2)
        self.assertEqual(pending, [])
        self.assertEqual(rejected, [])
        self.assertEqual(ranked[0]["material"]["grade"], "G1")
        self.assertEqual(ranked[0]["profile_name"], "齿轮/蜗杆/凸轮传动件")
        self.assertEqual(ranked[0]["critical_gaps"], [])
        self.assertEqual(ranked[1]["critical_gaps"], ["hardness", "fatigue"])
        self.assertTrue(ranked[1]["low_confidence"])
        self.assertEqual(ranked[0]["family"], "gear")
        self.assertEqual(w["hardness"], 5)
        self.assertEqual(w["strength"], 4)

    def test_recommend_top_caps_without_changing_rank(self):
        full, _, _, _ = recommend(self.db, WEIGHTS_PATH, {"part_type": "齿轮"})
        one, _, _, _ = recommend(self.db, WEIGHTS_PATH, {"part_type": "齿轮"}, top=1)
        over, _, _, _ = recommend(self.db, WEIGHTS_PATH, {"part_type": "齿轮"}, top=10)
        self.assertEqual(len(full), 2)
        self.assertEqual(len(one), 1)
        self.assertEqual(len(over), 2)
        self.assertEqual(one[0]["material"]["grade"], full[0]["material"]["grade"])

    def test_recommend_generic_keeps_legacy_profile_name(self):
        ranked, _, _, w = recommend(self.db, WEIGHTS_PATH, {"part_type": "其他"})
        self.assertEqual(ranked[0]["profile_name"], "通用零件")
        self.assertEqual(ranked[0]["family"], "generic")
        self.assertEqual(ranked[0]["critical_gaps"], [])
        self.assertEqual(w, effective_weights({"part_type": "其他"}, load_weights(WEIGHTS_PATH)))


if __name__ == "__main__":
    unittest.main()
