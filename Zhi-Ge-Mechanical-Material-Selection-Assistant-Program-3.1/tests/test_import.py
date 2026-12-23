import io
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data import import_data


def make_docx(path, paragraphs):
    body = "".join(
        "<w:p><w:r><w:t>" + p.replace("&", "&amp;").replace("<", "&lt;") + "</w:t></w:r></w:p>"
        for p in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


SAMPLE_PARAGRAPHS = [
    "第16节 不锈钢棒材",
    "304 奥氏体不锈钢，使用温度 800℃，密度 7.93 g/cm³，抗拉强度 520 MPa，屈服强度 205 MPa，弹性模量 193 GPa。",
]


class XlsRecordTests(unittest.TestCase):
    def test_maps_columns_and_drops_misaligned_fatigue(self):
        rec = import_data._xls_record(
            ["KTH300-06 (GB)", 1.13e11, 0.27, 7300.0, 4.5e10, 3.0e8, 2.0e8, 1.2e-5, 510.0, 47.0],
            "表.xls",
        )
        self.assertEqual(rec["name"], "KTH300-06 (GB)")
        self.assertEqual(rec["grade"], "KTH300-06")
        self.assertAlmostEqual(rec["tensile_strength_mpa"], 300.0)
        self.assertAlmostEqual(rec["yield_strength_mpa"], 200.0)
        self.assertIsNone(rec["fatigue_strength_mpa"])
        self.assertAlmostEqual(rec["elastic_modulus_gpa"], 113.0)
        self.assertAlmostEqual(rec["density_g_cm3"], 7.3)
        self.assertAlmostEqual(rec["thermal_expansion_um_mk"], 12.0)
        self.assertAlmostEqual(rec["thermal_conductivity_w_mk"], 47.0)
        self.assertIn("剪切模量=", rec["raw_text"])
        self.assertNotIn("疲劳=", rec["raw_text"])
        self.assertIn("表.xls", rec["source"])

    def test_yield_not_less_than_tensile_is_dropped(self):
        rec = import_data._xls_record(
            ["X", 2e11, 0.3, 7800.0, 7.7e10, 4.0e8, 4.5e8, 1.2e-5, 460.0, 50.0], "t.xls")
        self.assertAlmostEqual(rec["tensile_strength_mpa"], 400.0)
        self.assertIsNone(rec["yield_strength_mpa"])

    def test_zero_values_become_none(self):
        rec = import_data._xls_record(["Z", 0, 0.3, 0, 0, 0, 0, 0, 0, 0], "t.xls")
        for key in ("tensile_strength_mpa", "yield_strength_mpa", "elastic_modulus_gpa",
                    "density_g_cm3", "thermal_expansion_um_mk", "thermal_conductivity_w_mk"):
            self.assertIsNone(rec[key], key)

    def test_blank_name_row_is_skipped(self):
        self.assertIsNone(import_data._xls_record([None, 1, 2, 3], "t.xls"))
        self.assertIsNone(import_data._xls_record([], "t.xls"))
        self.assertIsNone(import_data._xls_record(["", 1], "t.xls"))

    def test_short_row_is_padded(self):
        rec = import_data._xls_record(["S", 2e11, 0.3, 7800.0], "t.xls")
        self.assertAlmostEqual(rec["elastic_modulus_gpa"], 200.0)
        self.assertIsNone(rec["tensile_strength_mpa"])


class InitDbTests(unittest.TestCase):
    def test_init_db_creates_runtime_tables_and_index(self):
        conn = sqlite3.connect(":memory:")
        import_data.init_db(conn)
        tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
        for name in ("materials", "external_properties", "parameter_sources",
                     "material_update_log", "material_update_runs"):
            self.assertIn(name, tables)
        indexes = {r[0] for r in conn.execute("select name from sqlite_master where type='index'")}
        self.assertIn("idx_parameter_sources_material", indexes)
        conn.close()


class ImportDocxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = self.dir / "materials.db"
        self.old_backup_dir = import_data.BACKUP_DIR
        import_data.BACKUP_DIR = self.dir / "backups"
        conn = sqlite3.connect(self.db)
        import_data.init_db(conn)
        import_data._insert(conn, {"section": 1, "name": "旧材料", "grade": "OLD",
                                   "raw_text": "旧", "source": "old"})
        conn.execute(
            "insert into parameter_sources(material_id, parameter_key, normalized_value, "
            "source_name, source_url, source_type, retrieved_date, confidence) "
            "values (1,'tensile_strength_mpa',123,'s','u','t','2024-01-01','high')"
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        import_data.BACKUP_DIR = self.old_backup_dir
        self.tmp.cleanup()

    def test_import_replaces_materials_and_clears_parameter_sources(self):
        docx = self.dir / "sample.docx"
        make_docx(docx, SAMPLE_PARAGRAPHS)
        with redirect_stdout(io.StringIO()):
            msg = import_data.import_docx(str(docx), str(self.db), backup=True)
        self.assertIn("4", msg)

        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute("select * from materials")]
        self.assertEqual(len(rows), 4)
        self.assertNotIn("旧材料", [r["name"] for r in rows])
        self.assertEqual(conn.execute("select count(*) from parameter_sources").fetchone()[0], 0)
        conn.close()

        row = next(r for r in rows if r["grade"] == "304")
        self.assertAlmostEqual(row["tensile_strength_mpa"], 520.0)
        self.assertAlmostEqual(row["yield_strength_mpa"], 205.0)
        self.assertAlmostEqual(row["elastic_modulus_gpa"], 193.0)
        self.assertAlmostEqual(row["density_g_cm3"], 7.93)
        self.assertAlmostEqual(row["temperature_max_c"], 800.0)

        backups = list(import_data.BACKUP_DIR.glob("materials_backup_before_docx_import_*.db"))
        self.assertEqual(len(backups), 1)
        bconn = sqlite3.connect(backups[0])
        self.assertEqual(bconn.execute("select count(*) from materials").fetchone()[0], 1)
        bconn.close()

    def test_bad_docx_does_not_modify_database(self):
        bad = self.dir / "bad.docx"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(Exception):
            import_data.import_docx(str(bad), str(self.db), backup=True)
        conn = sqlite3.connect(self.db)
        self.assertEqual([r[0] for r in conn.execute("select name from materials")], ["旧材料"])
        self.assertEqual(conn.execute("select count(*) from parameter_sources").fetchone()[0], 1)
        conn.close()
        backups = list(import_data.BACKUP_DIR.glob("*.db")) if import_data.BACKUP_DIR.exists() else []
        self.assertEqual(backups, [])

    def test_write_failure_rolls_back_and_keeps_existing_data(self):
        conn = sqlite3.connect(self.db)
        conn.execute(
            "create trigger fail_boom before insert on materials "
            "when NEW.name like '%boom%' begin select raise(abort, 'boom'); end"
        )
        conn.commit()
        conn.close()
        docx = self.dir / "boom.docx"
        make_docx(docx, ["第20节 boom材料", "抗拉强度 400 MPa"])
        with self.assertRaises(sqlite3.IntegrityError), redirect_stdout(io.StringIO()):
            import_data.import_docx(str(docx), str(self.db), backup=True)
        conn = sqlite3.connect(self.db)
        self.assertEqual([r[0] for r in conn.execute("select name from materials")], ["旧材料"])
        self.assertEqual(conn.execute("select count(*) from parameter_sources").fetchone()[0], 1)
        conn.close()


if __name__ == "__main__":
    unittest.main()
