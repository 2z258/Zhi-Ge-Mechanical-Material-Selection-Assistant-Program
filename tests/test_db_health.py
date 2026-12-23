import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data import import_data
from data.clean_database import clean_database, plan_cleanup

DB = ROOT / "data" / "materials.db"


class DatabaseHealthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def scalar(self, sql, *args):
        return self.conn.execute(sql, args).fetchone()[0]

    def test_integrity_and_row_count(self):
        self.assertEqual(self.scalar("pragma integrity_check"), "ok")
        self.assertEqual(self.scalar("select count(*) from materials"), 470)

    def test_non_materials_removed(self):
        self.assertEqual(
            self.scalar("select count(*) from materials "
                        "where lower(trim(coalesce(grade,''))) in ('air','water')"),
            0,
        )

    def test_no_legacy_xls_fatigue_or_semantic_errors(self):
        for r in self.conn.execute("select * from materials"):
            raw = r["raw_text"] or ""
            legacy = all(k in raw for k in ("弹性模量=", "抗拉=", "屈服=", "疲劳="))
            if legacy:
                self.assertIsNone(r["fatigue_strength_mpa"], r["name"])
            t, y = r["tensile_strength_mpa"], r["yield_strength_mpa"]
            if t is not None and y is not None:
                self.assertLess(y, t, r["name"])
            if r["density_g_cm3"] is not None:
                self.assertGreaterEqual(r["density_g_cm3"], 0.2, r["name"])
            if r["thermal_conductivity_w_mk"] is not None:
                self.assertGreater(r["thermal_conductivity_w_mk"], 0, r["name"])

    def test_legacy_xls_rows_have_no_fatigue(self):
        rows = self.conn.execute(
            "select name, fatigue_strength_mpa from materials "
            "where raw_text like '%弹性模量=%' and raw_text like '%抗拉=%' "
            "and raw_text like '%屈服=%' and raw_text like '%疲劳=%'"
        ).fetchall()
        self.assertGreater(len(rows), 0)
        self.assertTrue(all(r["fatigue_strength_mpa"] is None for r in rows))

    def test_prose_fatigue_preserved(self):
        self.assertGreater(self.scalar(
            "select count(*) from materials where fatigue_strength_mpa is not null"), 0)

    def test_delrin_density_fixed(self):
        rows = self.conn.execute(
            "select name, density_g_cm3 from materials where name like 'Delrin%'").fetchall()
        self.assertTrue(rows)
        self.assertAlmostEqual(rows[0]["density_g_cm3"], 1.41, places=2)

    def test_vague_text_descriptions_removed(self):
        for col in ("toughness", "wear_resistance", "corrosion_resistance",
                    "machinability", "weldability", "cost"):
            self.assertEqual(self.scalar(
                f"select count(*) from materials where {col} is not null and trim({col}) != ''"), 0, col)
        allowed_ht = {"调质", "正火", "淬火回火", "退火", "调质/淬火回火", "固溶处理",
                      "T6", "T5", "可锻退火", "T4/T6", "调质/表面淬火", "渗碳淬火", "预硬化/淬火"}
        for r in self.conn.execute("select heat_treatment ht from materials where heat_treatment is not null"):
            self.assertIn(r["ht"], allowed_ht)
        self.assertEqual(self.scalar(
            "select count(*) from materials where typical_uses is not null and "
            "(length(typical_uses) > 25 or typical_uses like '%本节%' or typical_uses like '%；%')"), 0)
        self.assertEqual(self.scalar(
            "select count(*) from materials where raw_text != '' and raw_text not like '%弹性模量=%'"), 0)

    def test_no_orphans_in_parameter_tables(self):
        self.assertEqual(self.scalar(
            "select count(*) from parameter_sources p left join materials m "
            "on m.id = p.material_id where m.id is null"), 0)
        self.assertEqual(self.scalar(
            "select count(*) from material_update_log l left join materials m "
            "on m.id = l.material_id where l.material_id is not null and m.id is null"), 0)

    def test_cleanup_plan_is_empty_on_live_db(self):
        report = plan_cleanup(self.conn)
        self.assertEqual(report["deletes"], [])
        self.assertEqual(report["updates"], {})

    def test_cleanup_apply_is_idempotent_on_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "materials.db"
            shutil.copy2(DB, copy)
            result = clean_database(copy, apply=True, backup=False, quiet=True)
            self.assertFalse(result["applied"])
            self.assertEqual(result["changed"], 0)

    def test_cleanup_repairs_synthetic_legacy_rows(self):
        conn = sqlite3.connect(":memory:")
        import_data.init_db(conn)
        raw = (
            "弹性模量=2e+11 N/m^2, 泊松比=0.3, 密度=141.0 kg/m^3, 剪切模量=7.85e+10 N/m^2, "
            "抗拉=7.85e+10 N/m^2, 屈服=4e+08 N/m^2, 疲劳=2.35e+08 N/m^2, "
            "热膨胀=1.2e-05/K, 比热=460.0 J/(kg.K), 热导=50.0 W/(m.k)"
        )
        import_data._insert(conn, {
            "section": 99, "name": "X (GB)", "grade": "X", "category": "金属材料",
            "raw_text": raw, "source": "XLS 导入：x.xls",
            "tensile_strength_mpa": 78500.0, "yield_strength_mpa": 400.0,
            "fatigue_strength_mpa": 235.0, "density_g_cm3": 0.141,
        })
        import_data._insert(conn, {
            "section": 99, "name": "Air", "grade": "Air", "category": "气体",
            "raw_text": "air", "source": "x",
        })
        conn.commit()

        report = plan_cleanup(conn)
        self.assertEqual(len(report["deletes"]), 1)
        row = conn.execute("select id from materials where name='X (GB)'").fetchone()
        upd = report["updates"][row[0]]
        self.assertAlmostEqual(upd["tensile_strength_mpa"], 400.0)
        self.assertAlmostEqual(upd["yield_strength_mpa"], 235.0)
        self.assertIsNone(upd["fatigue_strength_mpa"])
        self.assertAlmostEqual(upd["density_g_cm3"], 1.41)
        self.assertIn("列错位复核修复", upd["source"])
        conn.close()


if __name__ == "__main__":
    unittest.main()
