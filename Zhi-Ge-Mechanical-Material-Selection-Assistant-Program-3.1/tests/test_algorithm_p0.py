import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import get_materials, hard_filter, normalize_conditions, recommend

DB = ROOT / "data" / "materials.db"


def _ids(bucket):
    return sorted((x.get("material") if isinstance(x, dict) and "material" in x else x).get("id") for x in bucket)


class P0AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.materials = get_materials(DB)
        conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
        try:
            cls.temp_ge = conn.execute(
                "select count(*) from materials where temperature_max_c is not null and temperature_max_c>=700"
            ).fetchone()[0]
            cls.temp_null = conn.execute(
                "select count(*) from materials where temperature_max_c is null"
            ).fetchone()[0]
            cls.temp_lt = conn.execute(
                "select count(*) from materials where temperature_max_c is not null and temperature_max_c<700"
            ).fetchone()[0]
        finally:
            conn.close()

    def test_temperature_700_splits_into_qualified_pending_rejected(self):
        qualify, pending, rejected = hard_filter(self.materials, {"temperature": 700})
        self.assertEqual(len(qualify), self.temp_ge)
        self.assertEqual(len(pending), self.temp_null)
        self.assertEqual(len(rejected), self.temp_lt)
        self.assertEqual(len(qualify) + len(pending) + len(rejected), 470)
        self.assertTrue(all("缺少最高工作温度" in x["reason"] for x in pending))
        self.assertTrue(all("低于要求" in x["reason"] for x in rejected))
        self.assertTrue(all(x.get("temperature_max_c") is not None for x in qualify))

    def test_chinese_and_english_conditions_return_identical_buckets(self):
        zh = hard_filter(self.materials, {"part_type": "轴", "must_have": ["轻量化"]})
        en = hard_filter(self.materials, {"part_type": "轴", "must_have": ["lightweight"]})
        for a, b in zip(zh, en):
            self.assertEqual(_ids(a), _ids(b))
        self.assertEqual([x["reason"] for x in zh[1]], [x["reason"] for x in en[1]])
        self.assertEqual([x["reason"] for x in zh[2]], [x["reason"] for x in en[2]])

    def test_axis_strength_missing_yield_goes_to_pending(self):
        qualify, pending, rejected = hard_filter(
            self.materials, {"part_type": "轴", "must_have": ["strength"]}
        )
        self.assertTrue(pending)
        self.assertTrue(all("缺少屈服强度" in x["reason"] for x in pending))
        self.assertTrue(all(x.get("yield_strength_mpa") is not None for x in qualify))
        self.assertEqual(set(_ids(qualify)) & set(_ids(pending)), set())
        self.assertEqual(set(_ids(qualify)) & set(_ids(rejected)), set())
        self.assertEqual(set(_ids(pending)) & set(_ids(rejected)), set())

    def test_normalize_conditions_reports_unknown_entries(self):
        canon, unknown = normalize_conditions(["轻量化", "lightweight", "特定标准", "耐高温"])
        self.assertEqual(canon, ["lightweight", "high_temp"])
        self.assertEqual(unknown, ["特定标准"])

    def test_recommend_attaches_strength_check_status(self):
        ranked, pending, rejected, _ = recommend(
            req={"part_type": "轴", "strength_check": {"min_strength_mpa": 500}}
        )
        self.assertTrue(ranked)
        for x in ranked:
            sc = x["strength_check"]
            sy = x["material"].get("yield_strength_mpa")
            if sy is None:
                self.assertEqual(sc["status"], "未校核")
            else:
                self.assertEqual(sc["status"], "合格" if sy >= 500 else "不合格")

    def test_recommend_incomplete_check_inputs_show_not_checked(self):
        # 参考模式：校核输入不全仍保留并标“未校核”，列出缺少项，便于用户补数据
        ranked, _pending, _rejected, _ = recommend(req={
            "part_type": "轴",
            "strength_check_mode": "reference",
            "strength_check": {"type": "shaft_torsion", "torque_nm": "",
                               "diameter_mm": "20", "safety_factor_req": "1.5"},
        })
        self.assertTrue(ranked)
        for x in ranked:
            sc = x["strength_check"]
            self.assertEqual(sc["status"], "未校核")
            self.assertIn("扭矩", sc["missing"])

    def test_recommend_enforce_incomplete_check_moves_to_pending(self):
        # 强制模式：缺关键输入不能当作合格进推荐，应落到待核实
        ranked, pending, _rejected, _ = recommend(req={
            "part_type": "轴",
            "strength_check_mode": "enforce",
            "strength_check": {"type": "shaft_torsion", "torque_nm": "",
                               "diameter_mm": "20", "safety_factor_req": "1.5"},
        })
        self.assertEqual(ranked, [])
        self.assertTrue(pending)
        self.assertTrue(all("强度校核待补充数据" in x["reason"] or "估算" in x["reason"]
                            for x in pending))


if __name__ == "__main__":
    unittest.main()
