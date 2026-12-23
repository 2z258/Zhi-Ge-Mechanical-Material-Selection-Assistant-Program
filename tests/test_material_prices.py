import io, sqlite3, sys, unittest
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import score_materials, recommend, explain, get_part_profile, effective_weights, load_weights
from data.enrich_material_prices import classify, F

DB = ROOT / "data" / "materials.db"

CLASSIFY_CASES = [
    ("铝合金", "5052", "金属材料", "alu_wrought"),
    ("铝合金", "7075", "金属材料", "alu_high"),
    ("2024-T3 (GB)", "2024-T3", "金属材料", "alu_high"),
    ("356.0-T6 Permanent Mold cast (SS)", "356.0-T6 Permanent Mold cast", "金属材料", "alu_cast"),
    ("201.0-T6 Insulated Mold Casting (SS)", "201.0-T6 Insulated Mold Casting", "金属材料", "alu_cast"),
    ("奥氏体不锈钢", "304", "金属材料", "stainless_300"),
    ("奥氏体不锈钢", "316", "金属材料", "stainless_316"),
    ("马氏体/铁素体不锈钢", "420", "金属材料", "stainless_400"),
    ("AISI 304", "AISI 304", "金属材料", "stainless_300"),
    ("00Cr17Ni14Mo2 (GB)", "00Cr17Ni14Mo2", "金属材料", "stainless_316"),
    ("1Cr18Ni9", "1Cr18Ni9", "金属材料", "stainless_300"),
    ("1Cr13", "1Cr13", "金属材料", "stainless_400"),
    ("T2", "T2", "金属材料", "copper"),
    ("黄铜", "", "金属材料", "brass"),
    ("QSn6.5-0.4", "QSn6.5-0.4", "金属材料", "bronze"),
    ("Beryllium Copper, UNS C17200", "Beryllium Copper, UNS C17200", "金属材料", "beryllium_copper"),
    ("QBe2", "QBe2", "金属材料", "beryllium_copper"),
    ("Aluminium Bronze", "Aluminium Bronze", "金属材料", "alu_bronze"),
    ("Nickel silver 65-12, UNS C75700", "Nickel silver 65-12", "金属材料", "nickel_silver"),
    ("Q460", "Q460", "金属材料", "carbon_steel"),
    ("40Cr", "", "工程塑料/复", "alloy_structural_steel"),
    ("40CrNiMo", "40CrNiMo", "金属材料", "alloy_structural_steel"),
    ("轴承钢", "SUJ2", "金属材料", "bearing_steel"),
    ("冷作模具钢", "SKD11", "金属材料", "cold_work_tool"),
    ("热作模具钢", "SKD61", "金属材料", "hot_work_tool"),
    ("P20", "P20", "工程塑料/复", "plastic_mold_steel"),
    ("粉末冶金高速钢", "ASP23", "工程塑料/复", "powder_hss"),
    ("高速工具钢", "SKH9", "金属材料", "high_speed_steel"),
    ("灰铸铁", "HT150", "金属材料", "cast_iron"),
    ("Ductile Iron (SN)", "Ductile Iron", "金属材料", "cast_iron"),
    ("ZG230-450 (GB)", "ZG230-450", "金属材料", "cast_steel"),
    ("12Cr1MoV", "12Cr1MoV", "金属材料", "heat_resist_steel"),
    ("Monel® 400", "Monel", "金属材料", "nickel_alloy"),
    ("K409", "K409", "金属材料", "nickel_alloy"),
    ("Commercially Pure titanium (Ti-55)", "Commercially Pure titanium", "金属材料", "titanium_cp"),
    ("Ti-6Al-4VSolution treated and aged (SS)", "Ti-6Al-4VSolution treated", "金属材料", "titanium_alloy"),
    ("Zinc AG40A (Zn-4Al-0.4Mg; Zamak 3), Cast", "Zinc AG40A", "金属材料", "zinc_alloy"),
    ("Magnesium Alloy", "Magnesium Alloy", "金属材料", "magnesium"),
    ("Pure Gold", "Pure Gold", "金属材料", "gold_metal"),
    ("Pure Silver (Ag)", "Pure Silver", "金属材料", "silver_metal"),
    ("Tungsten (W)", "Tungsten", "金属材料", "tungsten_metal"),
    ("赛钢POM", "POM", "金属材料", "plastic_pom"),
    ("Delrin 2700 NC010", "Delrin 2700 NC010", "金属材料", "plastic_pom"),
    ("PEEK", "PEEK", "工程塑料/复", "plastic_peek"),
    ("Torlon", "Torlon", "工程塑料/复", "plastic_pai"),
    ("铁氟龙", "PTFE", "工程塑料/复", "plastic_ptfe"),
    ("亚克力PMMA", "PMMA", "工程塑料/复", "plastic_pmma"),
    ("尼龙", "PA", "工程塑料/复", "plastic_pa"),
    ("Nylon 610", "Nylon 610", "金属材料", "plastic_pa"),
    ("电木", "", "工程塑料/复", "phenolic"),
    ("玻纤板", "F24", "工程塑料/复", "gfrp"),
    ("大理石平台", "", "工程塑料/复", "stone"),
    ("Alumina", "Alumina", "金属材料", "ceramic"),
    ("Ceramic Porcelain陶瓷", "Ceramic Porcelain", "金属材料", "ceramic"),
    ("Rubber橡胶", "Rubber", "金属材料", "rubber"),
    ("1023 Carbon Steel Sheet #(SS)", "1023 Carbon Steel Sheet", "金属材料", "carbon_steel"),
]


class MaterialPriceTests(unittest.TestCase):
    def test_classify_known_cases(self):
        for name, grade, cat, expected in CLASSIFY_CASES:
            self.assertEqual(classify(name, grade, cat), expected,
                             msg=f"classify({name!r},{grade!r}) != {expected}")

    def test_family_table_is_valid(self):
        for fam, (v, vmin, vmax, conf, note) in F.items():
            self.assertIsInstance(v, (int, float), fam)
            self.assertGreater(v, 0, fam)
            self.assertLessEqual(vmin, v, fam)
            self.assertLessEqual(v, vmax, fam)
            self.assertIn(conf, ("high", "medium", "low"), fam)
            self.assertTrue(note, fam)

    def test_cost_log_scaling_spreads_orders_of_magnitude(self):
        w = {"base": {"cost": 5}, "part_types": {}, "loads": {}}
        ms = [
            {"name": "steel", "price_cny_per_kg": 5},
            {"name": "alu", "price_cny_per_kg": 50},
            {"name": "peek", "price_cny_per_kg": 500},
        ]
        ranked, _ = score_materials(ms, {"part_type": "其他"}, w)
        cs = {x["material"]["name"]: next(d for d in x["details"] if d["metric"] == "cost")["score"] for x in ranked}
        self.assertEqual(cs["steel"], 100.0)
        self.assertEqual(cs["peek"], 0.0)
        # 线性 min-max 会让 alu≈90；log10 三点对数等距 -> 中点≈50
        self.assertAlmostEqual(cs["alu"], 50.0, delta=2.0)

    def test_live_db_all_materials_priced(self):
        conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            total = conn.execute("select count(*) from materials").fetchone()[0]
            priced = conn.execute("select count(*) from materials where price_cny_per_kg is not null").fetchone()[0]
            self.assertEqual(total, 470)
            self.assertEqual(priced, 470)
            srcs = conn.execute(
                "select count(*) from parameter_sources where parameter_key='price_cny_per_kg' and status='accepted'"
            ).fetchone()[0]
            self.assertEqual(srcs, 470)
            bad = conn.execute("select count(*) from materials where price_cny_per_kg<=0").fetchone()[0]
            self.assertEqual(bad, 0)
        finally:
            conn.close()

    def test_cost_participates_in_default_ranking(self):
        ranked, pending, rejected, w = recommend(req={"part_type": "支架"})
        self.assertTrue(ranked, "live DB 应至少返回一种候选")
        self.assertEqual(pending, [])
        x = ranked[0]
        metrics = [d["metric"] for d in x["details"]]
        self.assertIn("cost", metrics)
        self.assertNotIn("cost", x.get("unquantified", []))
        self.assertNotIn("cost", x["missing"])
        prof = get_part_profile("支架")
        ew = effective_weights({"part_type": "支架"}, load_weights(), prof)
        self.assertGreater(ew.get("cost", 0), 0)

    def test_explain_mentions_price(self):
        ranked, _pend, _rej, _w = recommend(req={"part_type": "支架"}, top=1)
        text = explain(ranked[0], {"part_type": "支架"})
        self.assertIn("参考单价", text)
        self.assertIn("成本评分", text)


if __name__ == "__main__":
    unittest.main()
