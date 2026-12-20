"""为全部材料补全“参考单价(坯料)” price_cny_per_kg（CNY/kg，近6-12个月参考均价）。

口径与边界：
- 单位：元/kg 的成品坯料/棒板/树脂参考价（不是废旧价、不是零售切割件价、不是采购成交报价）。
- 方法：以权威大宗商品现货为“家族锚点”，按合金系/形态/加工档给出家族参考价与上下限；
  逐牌号精确市场价无法公开获得，故本表是“家族锚点推算”的参考值，逐条带 confidence 与方法注记，可复核、可替换。
- 只写入 materials.price_cny_per_kg 数值列与对应 parameter_sources(accepted)，绝不写旧的文本 materials.cost。

用法：
  python data/enrich_material_prices.py            # 预览：只读，打印家族统计
  python data/enrich_material_prices.py --dump     # 预览并导出全部逐行分配到临时 CSV
  python data/enrich_material_prices.py --apply    # 备份后写库
"""

import argparse
import csv
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.import_data import DEFAULT_DB, _backup_database, init_db

DB = Path(DEFAULT_DB)
PROGRAM_VERSION = "material-price-anchor-2026-12-17"
NOTE_SEPARATOR = "；成本补全:"
RETRIEVED_DATE = date.today().isoformat()
DATA_WINDOW = "2026-06-17~2026-12-17"

# 权威锚点：Trading Economics 现货 2026-12-17；USDCNY=6.7133（同日）。CNY/kg 由 USD/t 换算。
# CNY/kg ≈ (USD/吨)/1000 * 汇率；CNY/吨 直接 /1000。
FX = 6.7133
ANCHOR = {
    "Al": {"cny_kg": 2700.30 / 1000 * FX, "url": "https://tradingeconomics.com/commodity/aluminum"},
    "Cu": {"cny_kg": 5.40 * 2.20462 * FX, "url": "https://tradingeconomics.com/commodity/copper"},
    "Ni": {"cny_kg": 15040.25 / 1000 * FX, "url": "https://tradingeconomics.com/commodity/nickel"},
    "Zn": {"cny_kg": 3506.70 / 1000 * FX, "url": "https://tradingeconomics.com/commodity/zinc"},
    "Pb": {"cny_kg": 1874.55 / 1000 * FX, "url": "https://tradingeconomics.com/commodity/lead"},
    "Sn": {"cny_kg": 40288.00 / 1000 * FX, "url": "https://tradingeconomics.com/commodity/tin"},
    "Co": {"cny_kg": 49585.00 / 1000 * FX, "url": "https://tradingeconomics.com/commodity/cobalt"},
    "Steel": {"cny_kg": 2924.00 / 1000, "url": "https://tradingeconomics.com/commodity/steel"},
    "Au": {"cny_kg": 3671.72 / 31.1035 * FX * 1000, "url": "https://tradingeconomics.com/commodity/gold"},
    "Ag": {"cny_kg": 43.097 / 31.1035 * FX * 1000, "url": "https://tradingeconomics.com/commodity/silver"},
}

TE_URL = "https://tradingeconomics.com/"

# 家族参考价：(value, min, max, confidence, 锚点描述)
F = {
    "carbon_steel":        (4.0, 3.0, 5.5, "medium", f"碳钢/结构钢，锚定钢价 {ANCHOR['Steel']['cny_kg']:.1f}+热轧棒板加工"),
    "alloy_structural_steel": (7.5, 6.0, 10.0, "medium", "Cr/Mo/Ni 合金结构钢，在碳钢基础上加合金与调质加工成本"),
    "bearing_steel":       (9.5, 7.0, 13.0, "medium", "GCr15/SUJ2 轴承钢，纯净度与热处理加价"),
    "cold_work_tool":      (33.0, 22.0, 50.0, "medium", "SKD11/D2/DC53/Cr12MoV 冷作模具钢棒料"),
    "hot_work_tool":       (28.0, 20.0, 40.0, "medium", "SKD61/H13/3Cr2W8V 热作模具钢棒料"),
    "plastic_mold_steel":  (24.0, 18.0, 35.0, "medium", "P20/S136/NAK80 塑胶模具钢（含耐蚀抛光档）"),
    "high_speed_steel":    (120.0, 80.0, 180.0, "medium", "SKH/W6Mo5Cr4V2 高速钢"),
    "powder_hss":          (420.0, 300.0, 600.0, "low", "ASP 粉末冶金高速钢，工艺成本高"),
    "heat_resist_steel":   (60.0, 40.0, 95.0, "low", "Cr-Mo-V 耐热/电站钢与高温不锈钢"),
    "stainless_201":       (13.0, 10.0, 17.0, "medium", "201 低镍奥氏体不锈钢"),
    "stainless_300":       (22.0, 16.0, 30.0, "medium", f"304/301/303 奥氏体不锈钢，Ni{ANCHOR['Ni']['cny_kg']:.0f} 驱动"),
    "stainless_316":       (32.0, 24.0, 46.0, "medium", "316/321/347 含 Mo/Nb 奥氏体不锈钢"),
    "stainless_400":       (17.0, 13.0, 23.0, "medium", "420/430/440/1Cr13 铁素/马氏体不锈钢"),
    "stainless_generic":   (21.0, 14.0, 32.0, "low", "未细分不锈钢/耐蚀钢"),
    "cast_steel":          (6.5, 5.0, 9.0, "medium", "ZG 铸钢件"),
    "cast_iron":           (4.5, 3.5, 7.0, "medium", "HT/QT/KT 灰口/球墨/可锻铸铁"),
    "alu_wrought":         (32.0, 24.0, 44.0, "medium", f"变形铝 1/3/4/5/6xxx，锚定铝 {ANCHOR['Al']['cny_kg']:.1f}+挤压轧制"),
    "alu_high":            (48.0, 38.0, 68.0, "medium", "2xxx/7xxx/LC/LY/LD 高强航空铝"),
    "alu_cast":            (28.0, 22.0, 38.0, "medium", "AlSi/AA3xx.0/ADC 铸造铝合金"),
    "copper":              (88.0, 75.0, 108.0, "medium", f"纯铜 T2/C110，锚定铜 {ANCHOR['Cu']['cny_kg']:.0f}"),
    "brass":               (62.0, 50.0, 80.0, "medium", "黄铜 H62/HPb/C360，含锌低于纯铜"),
    "bronze":              (75.0, 60.0, 98.0, "medium", "锡/磷青铜 QSn/C524"),
    "alu_bronze":          (95.0, 75.0, 125.0, "low", "铝青铜 ZCuAl"),
    "beryllium_copper":    (480.0, 350.0, 650.0, "low", "铍铜 QBe/C17x 特种合金"),
    "nickel_silver":       (115.0, 88.0, 150.0, "low", "白铜 Cu-Ni-Zn，含镍"),
    "titanium_cp":         (150.0, 110.0, 210.0, "low", "工业纯钛 CP-Ti 棒材"),
    "titanium_alloy":      (300.0, 210.0, 460.0, "low", "Ti-6Al-4V 等钛合金棒/锻件"),
    "magnesium":           (52.0, 40.0, 72.0, "low", "镁合金铸件/型材"),
    "zinc_alloy":          (ANCHOR["Zn"]["cny_kg"] * 1.3, ANCHOR["Zn"]["cny_kg"], ANCHOR["Zn"]["cny_kg"] * 1.9, "medium", f"锌合金压铸，锚定锌 {ANCHOR['Zn']['cny_kg']:.1f}"),
    "nickel_alloy":        (200.0, 140.0, 340.0, "low", f"Monel/镍基耐热合金，锚定镍 {ANCHOR['Ni']['cny_kg']:.0f}+"),
    "lead_metal":          (ANCHOR["Pb"]["cny_kg"] * 1.15, ANCHOR["Pb"]["cny_kg"], ANCHOR["Pb"]["cny_kg"] * 1.6, "medium", f"纯铅，锚定铅 {ANCHOR['Pb']['cny_kg']:.1f}"),
    "tin_metal":           (ANCHOR["Sn"]["cny_kg"] * 1.1, ANCHOR["Sn"]["cny_kg"], ANCHOR["Sn"]["cny_kg"] * 1.5, "medium", f"锡/焊料级，锚定锡 {ANCHOR['Sn']['cny_kg']:.0f}"),
    "cobalt_metal":        (ANCHOR["Co"]["cny_kg"] * 1.1, ANCHOR["Co"]["cny_kg"] * 0.85, ANCHOR["Co"]["cny_kg"] * 1.5, "low", f"钴，锚定 {ANCHOR['Co']['cny_kg']:.0f}"),
    "molybdenum_metal":    (330.0, 250.0, 460.0, "low", "钼金属"),
    "tungsten_metal":      (360.0, 260.0, 520.0, "low", "钨金属"),
    "vanadium_metal":      (310.0, 230.0, 440.0, "low", "钒金属"),
    "zirconium_metal":     (340.0, 250.0, 480.0, "low", "锆金属"),
    "beryllium_metal":     (1800.0, 1200.0, 2600.0, "low", "铍金属（真空热压特种）"),
    "gold_metal":          (round(ANCHOR["Au"]["cny_kg"], -3), round(ANCHOR["Au"]["cny_kg"] * 0.9, -3), round(ANCHOR["Au"]["cny_kg"] * 1.1, -3), "high", f"纯金，锚定金价 {ANCHOR['Au']['cny_kg']/1e4:.1f}万/kg"),
    "silver_metal":        (round(ANCHOR["Ag"]["cny_kg"], -2), round(ANCHOR["Ag"]["cny_kg"] * 0.9, -2), round(ANCHOR["Ag"]["cny_kg"] * 1.1, -2), "high", f"纯银，锚定银价 {ANCHOR['Ag']['cny_kg']:.0f}/kg"),
    "other_metal":         (12.0, 6.0, 30.0, "low", "未能细分的金属，按中间合金/钢档保守估"),
    "plastic_peek":        (600.0, 450.0, 820.0, "low", "PEEK 坯料（Victrex 级半成品，非常规树脂价）"),
    "plastic_pai":         (560.0, 420.0, 760.0, "low", "Torlon PAI 坯料"),
    "plastic_pei":         (300.0, 220.0, 430.0, "low", "PEI(Ultem) 坯料"),
    "plastic_ptfe":        (100.0, 70.0, 150.0, "low", "PTFE 坯料"),
    "plastic_pom":         (30.0, 22.0, 40.0, "medium", "POM 聚甲醛坯料"),
    "plastic_pa":          (26.0, 20.0, 35.0, "medium", "PA 尼龙坯料"),
    "plastic_pmma":        (30.0, 22.0, 42.0, "medium", "PMMA 亚克力板材"),
    "plastic_pc":          (26.0, 20.0, 34.0, "medium", "PC 聚碳酸酯坯料"),
    "plastic_abs":         (16.0, 12.0, 22.0, "medium", "ABS 坯料"),
    "plastic_abs_pc":      (21.0, 16.0, 29.0, "low", "ABS/PC 合金坯料"),
    "plastic_pvc":         (13.0, 10.0, 18.0, "medium", "PVC（含硬质）坯料"),
    "plastic_pet":         (16.0, 12.0, 22.0, "low", "PET 坯料"),
    "plastic_pp":          (12.0, 9.0, 16.0, "medium", "PP 聚丙烯坯料"),
    "plastic_pe":          (13.0, 10.0, 18.0, "medium", "PE/HDPE/UHMWPE 坯料"),
    "plastic_ps":          (13.0, 10.0, 17.0, "medium", "PS 聚苯乙烯坯料"),
    "plastic_pbt":         (24.0, 18.0, 32.0, "low", "PBT 坯料"),
    "silicone":            (40.0, 28.0, 60.0, "low", "硅橡胶/硅胶坯料"),
    "plastic_pu":          (26.0, 18.0, 38.0, "low", "PU 优力胶坯料"),
    "phenolic":            (18.0, 12.0, 26.0, "medium", "电木（酚醛层压板）"),
    "gfrp":                (32.0, 24.0, 50.0, "low", "玻纤板/环氧玻璃布层压板"),
    "insul_composite":     (32.0, 22.0, 52.0, "low", "绝缘/合成石/尿素板等复合材料"),
    "high_temp_fiber":     (90.0, 60.0, 150.0, "low", "高温纤维材料"),
    "rubber":              (16.0, 12.0, 24.0, "medium", "橡胶坯料"),
    "stone":               (6.0, 3.0, 11.0, "medium", "大理石/花岗岩平台板材"),
    "glass":               (12.0, 8.0, 18.0, "low", "玻璃"),
    "ceramic":             (45.0, 25.0, 80.0, "low", "陶瓷/氧化铝瓷"),
}

# 家族 -> (source_type, 代表来源名, 代表 url)
SRC = {
    "metal": ("public_database", "Trading Economics 大宗金属现货 + 家族加工系数", TE_URL),
    "plastic": ("public_database", "通用工程塑料坯料参考价（家族锚点估算）", ""),
    "other": ("public_database", "非金属材料参考价（家族锚点估算）", ""),
}

_STEEL_GRADE = re.compile(r"^\s*([0-9]{4})(?:[-,.\s]|$)")


def _has(text, *subs):
    return any(s in text for s in subs)


def classify(name, grade, category):
    raw = f"{name} {grade}".strip()
    low = raw.lower()
    cat = category or ""

    # 纯元素 / 贵金属 / 特种金属
    if _has(low, "gold") or "金" == raw.strip() or _has(raw, "Pure Gold"):
        return "gold_metal"
    if _has(low, "pure silver") or _has(raw, "Silver (Ag)"):
        return "silver_metal"
    if _has(raw, "Beryllium Copper", "beryllium copper") or re.search(r"c17[0-9]{3}", low) or "qbe" in low:
        return "beryllium_copper"
    if _has(raw, "Nickel silver", "C75700"):
        return "nickel_silver"
    if _has(raw, "Aluminium Bronze", "Aluminum Bronze", "ZCuAL", "ZCuAl"):
        return "alu_bronze"
    if _has(raw, "Beryllium S-", "Beryllium (Be)"):
        return "beryllium_metal"
    if _has(raw, "Tungsten (W)"):
        return "tungsten_metal"
    if _has(raw, "Molybdenum (Mo)"):
        return "molybdenum_metal"
    if _has(raw, "Vanadium (V)"):
        return "vanadium_metal"
    if _has(raw, "Zirconium (Zr)"):
        return "zirconium_metal"
    if _has(raw, "Cobalt (Co)"):
        return "cobalt_metal"
    if _has(raw, "Pure Lead", "Lead (Pb)"):
        return "lead_metal"
    if _has(raw, "Monel", "Duranickel", "Ni-Cr-Co-Fe", "K409", "K438") or _has(low, "superalloy"):
        return "nickel_alloy"

    # 陶瓷/玻璃/石材/橡胶
    if _has(raw, "Ceramic", "陶瓷", "Alumina"):
        return "ceramic"
    if _has(raw, "Glass", "玻璃"):
        return "glass"
    if _has(raw, "大理石", "花岗岩", "Marble", "Granite"):
        return "stone"
    if _has(raw, "Rubber", "橡胶"):
        return "rubber"

    # 塑料/非金属（名称关键词优先于“金属材料”误标 category）
    if _has(low, "peek"):
        return "plastic_peek"
    if _has(low, "torlon", "pai") and "torlon" in low:
        return "plastic_pai"
    if _has(raw, "PEI", "Ultem"):
        return "plastic_pei"
    if _has(raw, "PTFE", "铁氟龙", "特氟龙", "Teflon"):
        return "plastic_ptfe"
    if _has(low, "delrin", "pom", "acetal", "赛钢"):
        return "plastic_pom"
    if _has(low, "nylon", "zytel", "minlon", "聚酰胺") or re.search(r"\bpa\s*(6|66|610|101|11|type)", low) or _has(raw, "尼龙"):
        return "plastic_pa"
    if _has(low, "pmma", "acrylic", "perspex", "亚克力") or _has(raw, "PMMA"):
        return "plastic_pmma"
    if _has(raw, "ABS PC", "ABS/PC"):
        return "plastic_abs_pc"
    if _has(low, "abs") and "plastic" != low:
        return "plastic_abs"
    if _has(low, "pbt"):
        return "plastic_pbt"
    if _has(raw, "PC High", "PC ") or low == "pc" or _has(raw, "聚碳酸酯"):
        return "plastic_pc"
    if _has(low, "pvc"):
        return "plastic_pvc"
    if _has(raw, "PET") or _has(low, "类工程塑料"):
        return "plastic_pet"
    if _has(low, "polypropylene") or _has(raw, "PP Copolymer") or low == "pp":
        return "plastic_pp"
    if _has(low, "polyethylene", "density pe", "upe", "uhmwpe", "hdpe", "ldpe") or re.search(r"\bpe\b", low):
        return "plastic_pe"
    if _has(low, "polystyrene") or _has(raw, "PS Medium", "PS ") or low == "ps":
        return "plastic_ps"
    if _has(raw, "硅胶", "Silicone") or "silicone" in low:
        return "silicone"
    if _has(raw, "优力胶", "PU") or low == "pu":
        return "plastic_pu"
    if _has(raw, "电木", "Phenolic", "酚醛"):
        return "phenolic"
    if _has(raw, "玻纤", "玻璃布", "GFRP") or _has(raw, "F24"):
        return "gfrp"
    if _has(raw, "合成石", "UNILATE", "尿素板", "绝缘复合材料", "绝缘复合"):
        return "insul_composite"
    if _has(raw, "高温纤维"):
        return "high_temp_fiber"

    # 金属族
    g = (grade or "")
    gl = g.lower()
    rawg = raw.replace(" ", "")

    # 铸铁
    if _has(low, "cast iron", "ductile", "gray cast", "grey", "malleable", "铸铁") or re.match(r"\s*(HT|QT|KTH|KTZ|KTB|KT)\d", raw):
        return "cast_iron"

    # 钛
    if _has(low, "titanium", "ti-", "cp-ti", "timetal", "tc4", "tc3") or "钛" in raw:
        if _has(low, "commercially pure", "grade 1", "grade 2", "ti-55", "r50"):
            return "titanium_cp"
        return "titanium_alloy"

    # 高温/耐热钢（Cr-Mo-V 电站/汽轮机/阀门钢），先于不锈钢模式判定
    if _has(raw, "K409", "K438", "BHW35", "12Cr1MoV", "10Cr9Mo1VNb", "10CrMo910", "10Cr2Mo1",
            "25Cr2MoV", "25Cr3Mo3VNb", "X20CrNiMoV", "2Cr12NiMoWV", "30Cr2Ni4MoV", "5Cr21Mn9Ni",
            "12Cr12Mo", "12Cr11MoV", "12Cr1MoVTiB", "12Cr3MoVSiTiB", "20CrMoVNbTiB", "20CrMo1VTiB"):
        return "heat_resist_steel"

    # 不锈钢：文本标记 / 数字牌号 / GB 牌号（含 Cr/Ni）
    ss_fam = None
    ss_num = bool(re.search(r"(?<!\d)(201|301|302|303|304|316|321|347|403|410|420|430|440)(?![\d.])", raw))
    if _has(low, "stainless", "不锈钢") or _has(raw, "Chrome Stainless") or ss_num:
        if _has(g, "316", "321", "347", "Mo2", "Cu4Nb") or _has(raw, "00Cr17Ni14Mo2", "0Cr18Ni12Mo2", "1Cr18Ni9Ti"):
            ss_fam = "stainless_316"
        elif _has(g, "201") or _has(raw, "201 Annealed"):
            ss_fam = "stainless_201"
        elif _has(g, "420", "430", "440") or _has(low, "ferritic"):
            ss_fam = "stainless_400"
        elif _has(g, "301", "302", "303", "304") or _has(raw, "1Cr18Ni9", "0Cr18Ni9", "12Cr18Ni9", "0Cr18Ni13Si4", "0Cr18Ni9Cu3"):
            ss_fam = "stainless_300"
        else:
            ss_fam = "stainless_generic"
    elif "Cr17Mn6Ni5N" in rawg:
        ss_fam = "stainless_201"
    elif re.search(r"Cr13\b", rawg) or _has(rawg, "Cr13Al", "20Cr13", "ZG1Cr13", "ZG20Cr13"):
        ss_fam = "stainless_400"
    elif "Cr" in rawg and "Ni" in rawg:
        cr = re.search(r"Cr(\d{2,3})", rawg)
        crv = int(cr.group(1)) if cr else 0
        if crv >= 12:
            if _has(rawg, "Mo", "Nb"):
                ss_fam = "stainless_316"
            elif crv >= 16:
                ss_fam = "stainless_300"
            else:
                ss_fam = "stainless_generic"
    if ss_fam:
        return ss_fam

    # 铸钢（含 ZG 铸钢；含不锈钢的已在上面返回）
    if _has(raw, "Cast Alloy Steel", "Cast Carbon Steel", "Cast Stainless Steel") or re.match(r"\s*ZG", raw):
        return "cast_steel"

    # 高速 / 粉末高速钢
    if _has(raw, "ASP", "粉末冶金高速"):
        return "powder_hss"
    if _has(low, "high speed", "high-speed", "w6mo5cr4v2", "skh") or _has(raw, "M2 ", "M35"):
        return "high_speed_steel"
    # 冷作 / 热作 / 塑胶模具 / 轴承 / 弹簧
    if _has(raw, "SKD11", "DC53", "Cr12MoV", "Cr12", "CrWMn", "冷作", "Cr4Mo4V") or re.search(r"\bD2\b", raw):
        return "cold_work_tool"
    if _has(raw, "SKD61", "H13", "3Cr2W8V", "SKT", "4Cr5Mo", "4Cr3Mo", "热作"):
        return "hot_work_tool"
    if _has(raw, "P20", "S136", "NAK80", "718", "8407", "预硬"):
        return "plastic_mold_steel"
    if _has(raw, "SUJ2", "GCr15", "轴承钢"):
        return "bearing_steel"
    if _has(raw, "65Mn", "60Si2Mn", "55Si2Mn", "50CrVA", "弹簧"):
        return "alloy_structural_steel"

    # 铝（4 位系牌号 / 名称），先于铜，且排除含 steel/iron 的名称
    alu_cast_kw = _has(low, "permanent mold", "die cast", "as cast", "mold cast", "insulated mold",
                       "zal", "adc", "al-1") or _has(raw, "356.0", "360.0", "380.0", "201.0", "C355.0", "AA356", "AA380", "ZALSi", "ZAlSi")
    alu_high_kw = _has(low, "2024", "2014", "2218", "2219", "2618", "2018", "7075", "7050", "7079", "7a", "lc4", "ly", "ld", "2a")
    lead4 = re.match(r"\s*([1-8]\d{3})", g)
    alu_name = _has(low, "aluminium", "aluminum") and not _has(low, "bronze", "oxide")
    if (alu_name or lead4 or alu_cast_kw or alu_high_kw or _has(raw, "LC4", "LY12", "LD5", "LD9", "LD10", "2A90", "5A03")) and not _has(low, "steel", "iron", "zinc", "magnesium"):
        if alu_cast_kw:
            return "alu_cast"
        if lead4 and lead4.group(1)[0] in ("2", "7"):
            return "alu_high"
        if alu_high_kw or _has(raw, "LC4", "LY12", "2A90", "LD"):
            return "alu_high"
        return "alu_wrought"

    # 铜及铜合金（严格 token）
    copper_strict = _has(low, "copper", "wrought copper") or re.search(r"(?<![a-z0-9])t[23789](?![a-z0-9])", gl) or gl in ("t10", "t8mn") or _has(gl, "c11000", "c18200") or _has(raw, "QCr", "QCd")
    if _has(low, "brass") or _has(raw, "HPb", "Free-Cutting", "High-leaded", "C36000", "C34200", "H90", "黄铜"):
        return "brass"
    if copper_strict and not _has(low, "beryllium", "nickel silver", "aluminium bronze"):
        if _has(low, "commercial bronze", "C22000"):
            return "bronze"
        return "copper"
    if _has(low, "bronze", "phosphor", "tin bearing") or _has(raw, "QSn", "Manganese Bronze", "Commercial Bronze", "C22000", "C52400", "QMn", "青铜") or re.match(r"\s*ZCh", rawg) or rawg.startswith("ZCu"):
        return "bronze"

    # 锌 / 镁
    if _has(low, "zinc", "zamak") or _has(raw, "AC43A", "AG40A", "AC41A", "AG40B"):
        return "zinc_alloy"
    if _has(low, "magnesium"):
        return "magnesium"

    # 结构钢默认
    if _has(raw, "Q195", "Q215", "Q235", "Q255", "Q275", "Q295", "Q345", "Q390", "Q420", "Q460",
            "S235", "S355", "A36", "Plain Carbon", "Galvanized", "08F", "10F", "15F", "20G", "16Mng", "16Mnl", "16MnR"):
        return "carbon_steel"
    if _has(raw, "AISI 10", "S45C", "53CaS", "55Tis", "YF45MnV", "1023 Carbon"):
        return "carbon_steel"
    if _has(low, "steel") or cat.startswith("金属") or _has(raw, "Mn", "Cr", "Mo", "Ni"):
        if re.search(r"(Cr\d|Mo|Ni\d|\d{2}Cr|\d{2}Mn\d|20MnCr|16MnCr|19CN|G20)", raw) and not _has(raw, "Q195", "Q215", "Q235"):
            return "alloy_structural_steel"
        return "carbon_steel"

    return "other_metal"


def _anchor_url(fam):
    if fam in ("gold_metal",):
        return ANCHOR["Au"]["url"]
    if fam in ("silver_metal",):
        return ANCHOR["Ag"]["url"]
    if fam in ("copper", "brass", "bronze", "alu_bronze", "beryllium_copper", "nickel_silver"):
        return ANCHOR["Cu"]["url"]
    if fam in ("nickel_alloy",):
        return ANCHOR["Ni"]["url"]
    if fam in ("zinc_alloy",):
        return ANCHOR["Zn"]["url"]
    if fam in ("lead_metal",):
        return ANCHOR["Pb"]["url"]
    if fam in ("tin_metal",):
        return ANCHOR["Sn"]["url"]
    if fam in ("cobalt_metal",):
        return ANCHOR["Co"]["url"]
    if fam in ("alu_wrought", "alu_high", "alu_cast"):
        return ANCHOR["Al"]["url"]
    if fam in ("carbon_steel", "alloy_structural_steel", "bearing_steel", "cast_iron", "cast_steel",
               "cold_work_tool", "hot_work_tool", "plastic_mold_steel", "high_speed_steel", "powder_hss",
               "heat_resist_steel", "stainless_201", "stainless_300", "stainless_316", "stainless_400",
               "stainless_generic"):
        return ANCHOR["Steel"]["url"]
    return TE_URL


def _is_plastic(fam):
    return fam.startswith("plastic_") or fam in ("silicone", "phenolic", "gfrp", "insul_composite", "high_temp_fiber", "rubber")


def _is_other(fam):
    return fam in ("stone", "glass", "ceramic")


def price_for(fam):
    return F[fam]


def load_plan():
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        materials = [dict(r) for r in conn.execute("SELECT id, section, category, name, grade FROM materials ORDER BY id")]
        existing_price = {}
        try:
            for r in conn.execute("SELECT id, material_id, normalized_value, source_url FROM parameter_sources "
                                  "WHERE parameter_key='price_cny_per_kg' ORDER BY id"):
                existing_price.setdefault(r["material_id"], []).append(dict(r))
        except sqlite3.OperationalError:
            pass

        plan = {"updates": {}, "retire_ids": set(), "inserts": [], "logs": [], "fam_counts": {}, "rows": []}
        for m in materials:
            fam = classify(m["name"], m["grade"], m["category"])
            value, vmin, vmax, conf, note = F[fam]
            plan["fam_counts"][fam] = plan["fam_counts"].get(fam, 0) + 1
            url = _anchor_url(fam)
            stype, sname = (SRC["metal"][0], SRC["metal"][1]) if not _is_plastic(fam) and not _is_other(fam) else (SRC["plastic"][0], SRC["plastic"][1] if _is_plastic(fam) else SRC["other"][1])

            old = m.get("price_cny_per_kg") if "price_cny_per_kg" in m else None
            # 退休旧的 price 来源，保持单一权威
            for row in existing_price.get(m["id"], []):
                plan["retire_ids"].add(row["id"])

            plan["updates"][m["id"]] = value
            plan["inserts"].append({
                "material_id": m["id"], "parameter_key": "price_cny_per_kg",
                "value": value, "min_value": vmin, "max_value": vmax,
                "original_value": f"≈{value:g} 元/kg", "original_unit": "元/kg",
                "normalized_value": value, "normalized_unit": "元/kg",
                "source_name": sname, "source_url": url, "source_type": stype,
                "standard": "成品坯料/树脂参考均价", "material_condition": f"家族锚点:{fam}",
                "data_date": DATA_WINDOW, "retrieved_date": RETRIEVED_DATE, "confidence": conf,
                "original_text": f"成本参考：{note}（窗口 {DATA_WINDOW}，USDCNY≈{FX}）；家族锚点推算，非采购成交价",
                "status": "accepted",
            })
            plan["logs"].append({
                "update_time": datetime.now().isoformat(timespec="seconds"),
                "material_id": m["id"], "parameter_key": "price_cny_per_kg",
                "old_value": None if old is None else str(old), "new_value": str(value),
                "unit": "元/kg", "source_url": url, "standard": "家族锚点参考均价",
                "material_condition": f"家族锚点:{fam}", "action": "accepted",
                "program_version": PROGRAM_VERSION,
            })
            plan["rows"].append({"id": m["id"], "name": m["name"], "grade": m["grade"],
                                 "family": fam, "price": value, "conf": conf})
        return plan
    finally:
        conn.close()


def print_summary(plan):
    print(f"程序版本: {PROGRAM_VERSION}")
    print(f"覆盖材料数: {len(plan['updates'])}")
    print(f"待插入 accepted 来源: {len(plan['inserts'])}；待退休旧价来源: {len(plan['retire_ids'])}")
    print("\n== 家族计数（按材料数）==")
    for fam, n in sorted(plan["fam_counts"].items(), key=lambda kv: -kv[1]):
        v = F[fam][0]
        print(f"  {n:3d}  {fam:24s} {v:>10.2f} 元/kg  ({F[fam][3]})")


def dump_csv(plan, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "family", "price_cny_per_kg", "confidence", "name", "grade"])
        for r in plan["rows"]:
            w.writerow([r["id"], r["family"], r["price"], r["conf"], r["name"], r["grade"]])
    print(f"\n逐行分配已导出 -> {path}")


def apply_plan(plan):
    backup = _backup_database(DB, "material_price_anchor")
    print(f"已备份数据库 -> {backup}")
    conn = sqlite3.connect(str(DB))
    try:
        init_db(conn)
        conn.execute("BEGIN IMMEDIATE")
        for source_id in sorted(plan["retire_ids"]):
            conn.execute("UPDATE parameter_sources SET status='retired' WHERE id=?", (source_id,))
        for mid, value in plan["updates"].items():
            conn.execute("UPDATE materials SET price_cny_per_kg=? WHERE id=?", (value, mid))
        for row in plan["inserts"]:
            cols = list(row)
            conn.execute(f"INSERT INTO parameter_sources({','.join(cols)}) VALUES({','.join('?'*len(cols))})",
                         [row[c] for c in cols])
        for row in plan["logs"]:
            cols = list(row)
            conn.execute(f"INSERT INTO material_update_log({','.join(cols)}) VALUES({','.join('?'*len(cols))})",
                         [row[c] for c in cols])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return backup


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dump", action="store_true")
    args = ap.parse_args()
    plan = load_plan()
    print_summary(plan)
    if args.dump:
        import os
        dump_csv(plan, Path(os.environ.get("LOCALAPPDATA", ROOT)) / "Temp" / "opencode" / "dump_prices.csv")
    if args.apply:
        backup = apply_plan(plan)
        print(f"\n写库完成；备份: {backup}")
    else:
        print("\n预览模式，未写库。使用 --apply 备份后写库。")


if __name__ == "__main__":
    main()
