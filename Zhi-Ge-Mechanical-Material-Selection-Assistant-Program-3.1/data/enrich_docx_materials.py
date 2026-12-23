"""定向补全 DOCX 导入材料的可核实性能数据。

用法：
  python data/enrich_docx_materials.py            # 预览（不写库）
  python data/enrich_docx_materials.py --apply    # 备份后写库
"""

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
PROGRAM_VERSION = "docx-web-enrich-2026-12-16"
NOTE_SEPARATOR = "；联网核对:"
RETRIEVED_DATE = date.today().isoformat()

ALLOWED_KEYS = {
    "density_g_cm3",
    "tensile_strength_mpa",
    "yield_strength_mpa",
    "elastic_modulus_gpa",
    "hardness",
    "elongation_percent",
    "temperature_max_c",
    "thermal_conductivity_w_mk",
    "thermal_expansion_um_mk",
}

FIELD_LABELS = {
    "density_g_cm3": "密度",
    "tensile_strength_mpa": "抗拉强度",
    "yield_strength_mpa": "屈服强度",
    "elastic_modulus_gpa": "弹性模量",
    "hardness": "硬度",
    "elongation_percent": "延伸率",
    "temperature_max_c": "最高工作温度",
    "thermal_conductivity_w_mk": "热导率",
    "thermal_expansion_um_mk": "热膨胀系数",
}


def _source(name, url, source_type, standard, condition, confidence, data_date=None):
    return {
        "name": name,
        "url": url,
        "type": source_type,
        "standard": standard,
        "condition": condition,
        "confidence": confidence,
        "data_date": data_date,
    }


def _field(key, value, source, raw, orig_unit, norm_unit=None, **extra):
    item = {
        "key": key,
        "value": value,
        "source": source,
        "raw": raw,
        "orig_unit": orig_unit,
        "norm_unit": norm_unit or orig_unit,
    }
    item.update(extra)
    return item


SOURCES = {
    "assab_stavax": _source(
        "ASSAB STAVAX ESR 官方产品资料（50 HRC 淬火+回火态）",
        "https://www.assab.com/app/uploads/sites/199/2024/05/Stavax_ESR_PH-EN.pdf",
        "manufacturer_official",
        "ASSAB STAVAX ESR / AISI 420 modified",
        "50 HRC淬火+回火态；物理性能为20℃，CTE为20-200℃平均；室温拉伸为直径25mm棒材轧向近似值",
        "high",
        "2022-09",
    ),
    "fabdigit_hpm38": _source(
        "FabDigit HPM38-ESR 性能数据（第三方，约51 HRC）",
        "https://www.fabdigit.com/materials/steel-hpm38/esr/",
        "public_database",
        "HPM38-ESR（S136同类）",
        "约51 HRC；第三方参考值",
        "medium",
    ),
    "aobo_h13": _source(
        "AoboSteel H13 性能资料（引用ASM数据，50 HRC）",
        "https://aobosteel.com/h13-tool-steel/",
        "supplier_technical_page",
        "AISI H13 / SKD61 / 1.2344",
        "1010℃油淬+555℃两次回火各2h，50 HRC，室温纵向典型值（ASM数据）",
        "high",
    ),
    "aobo_d2": _source(
        "AoboSteel D2 使用温度资料",
        "https://aobosteel.com/blog/what-are-the-disadvantages-of-d2-steel/",
        "supplier_technical_article",
        "AISI D2",
        "冷作模具钢温度上限参考",
        "medium",
    ),
    "daido_dc53": _source(
        "大同特殊钢 DC53 官方产品资料",
        "https://www.daido.co.jp/en/common/pdf/pages/products/tool/dc53.pdf",
        "manufacturer_official",
        "Daido DC53",
        "1030℃淬火+520℃×1h两次回火；硬度61-63 HRC（代表值约61-62）；E/刚性模量/Poisson为25℃；k为25℃；CTE为20-100℃平均",
        "high",
        "2025-11",
    ),
    "daido_dc53_brochure": _source(
        "Daido DC53 产品手册（Alro分销PDF）",
        "https://www.alro.com/Resources/WebResources/AlroCom/Literature/PDFs/30%20-%20Alro-DC53.pdf",
        "distributor_technical_datasheet",
        "Daido DC53",
        "退火态比重7.76 g/cm³（specific gravity）",
        "high",
        "2025-03",
    ),
    "fabdigit_dc53": _source(
        "FabDigit DC53 HT60-62HRC 性能数据（第三方）",
        "https://www.fabdigit.com/materials/steel-dc53/ht-60-62-hrc/",
        "public_database",
        "Daido DC53",
        "淬火+回火 60-62 HRC，第三方数据库典型值",
        "medium",
    ),
    "mwalloys_dc53": _source(
        "MWalloys DC53 产品资料（使用温度说明）",
        "https://www.mwalloys.com/product/dc53-tool-steel/",
        "distributor_technical_page",
        "Daido DC53",
        "冷作模具钢通常约200℃使用；连续高于250℃应改用热作模具钢",
        "medium",
    ),
    "erasteel_asp23": _source(
        "Erasteel ASP® 2023 官方产品资料",
        "https://www.erasteel.com/wp-content/uploads/2024/09/ASP_2023_EN.pdf",
        "manufacturer_official",
        "ASP 2023 / EN 1.3395 / AISI M3:2 / JIS SKH53",
        "密度为软退火态；E/k/CTE为1180℃淬火+560℃×3×1h回火态；CTE为20-400℃平均，k为20℃；硬度为推荐工作硬度64-66 HRC",
        "high",
        "2024-09",
    ),
    "erasteel_asp60": _source(
        "Erasteel ASP® 2060 官方产品资料",
        "https://www.erasteel.com/wp-content/uploads/2024/09/ASP_2060_EN.pdf",
        "manufacturer_official",
        "ASP 2060 / EN 1.3292",
        "密度为软退火态；E/k/CTE为1180℃淬火+560℃×3×1h回火态；CTE为20-400℃平均，k为20℃；硬度为推荐工作硬度66-69 HRC",
        "high",
        "2024-09",
    ),
    "swisssteel_p20": _source(
        "Swiss Steel W 1.2311 (P20) 官方技术资料",
        "https://swisssteel-group.com/content-media/documents/Data-Sheets/Swiss-Steel-USA-Canada/Tool-Steel/plastic-mold/W_1.2311.pdf",
        "manufacturer_official",
        "W 1.2311 / AISI P20 / EN 40CrMnMo7",
        "预硬300 HB（交货280-325 HB）；室温纵向典型值；E为205 GPa；k为20℃；CTE为20-100℃平均",
        "high",
    ),
    "assab_m2": _source(
        "ASSAB M2 官方产品资料",
        "https://www.assab.com/app/uploads/sites/199/productdb/api/assab_m2-en.pdf",
        "manufacturer_official",
        "ASSAB M2 / AISI M2 / JIS SKH51",
        "密度、E、k为20℃数据；CTE为20-100℃平均",
        "high",
        "2021-02",
    ),
    "matweb_m2": _source(
        "MatWeb AISI M2 材料数据",
        "https://www.matweb.com/search/datasheet_print.aspx?matguid=28fdb77f07524170ab825dff9fda8a84",
        "public_database",
        "AISI M2 (UNS T11302)",
        "淬火+回火态典型值，61-64 HRC",
        "medium",
    ),
    "industeel_2714": _source(
        "Industeel W 1.2714 (SKT4) 官方技术资料",
        "https://industeel.arcelormittal.com/wp-content/uploads/2022/10/DS-MOLD-2714-.pdf",
        "manufacturer_official",
        "W 1.2714 / 55NiCrMoV7 / SKT4",
        "预硬交货360-400 HB（37-41 HRC，典型376 HB）；室温典型值；E为205 GPa；k为20℃；CTE为20-100℃",
        "high",
        "2017-11",
    ),
    "sij_skt4": _source(
        "SIJ SKT4 官方技术资料",
        "https://cms.sij.si/storage/282/file7739.pdf",
        "manufacturer_official",
        "JIS SKT4 / 1.2714",
        "密度7.84 g/cm³（产品资料典型值）",
        "high",
    ),
    "zbdongkun_f3248": _source(
        "F3248 环氧玻璃布层压板技术资料",
        "https://www.zbdongkun.com/portal/article/index.html?id=12",
        "manufacturer_technical_datasheet",
        "F3248 环氧玻璃布层压板",
        "F级耐热155℃；拉伸为纵向/长度方向≥314 MPa（横向≥300）；弯曲模量≥24.9 GPa作为E代理；硬度≥Rockwell M115；CTE 11.1e-6/K；k 0.46 W/(m·K)；原表F24按F3248对应（假设）",
        "medium",
    ),
    "roechling_chp760": _source(
        "Röchling Durostone® CHP 760 官方技术数据表",
        "https://www.roechling.com/fileadmin/assets/14/52/Durostone%C2%AE%20CHP%20760%20%E2%80%93%20Technical%20Data%20Sheet%20(EN)%20[715214].pdf",
        "manufacturer_official",
        "Durostone CHP 760（GFK-EP）",
        "室温垂直层向（┴）；密度1.85 g/cm³、弯曲模量18 GPa（作为E代理）、k 0.25 W/(m·K)；原表未注牌号，按CHP760对应（假设）",
        "medium",
        "2023-09",
    ),
    "roechling_chp760_brochure": _source(
        "Röchling Durostone® PCB Solder Pallet Materials 技术资料",
        "https://www.roechling.com/fileadmin/assets/Durostone-Solder-Pallet-Materials-EN.pdf",
        "manufacturer_official",
        "Durostone CHP 760",
        "CHP760：CTE 13×10⁻⁶/K（30-200℃）；标准工作温度260℃（10-20秒短时最高300℃）；原表未注牌号，按CHP760对应（假设）",
        "medium",
        "2020-11",
    ),
    "boedeker_chp760": _source(
        "Boedeker Durostone® CHP760 分销数据",
        "https://www.boedeker.com/Product/Durastone-CHP760",
        "distributor_technical_datasheet",
        "Durostone CHP 760（已停产）",
        "CHP760典型值；Barcol 80；原表未注牌号，按CHP760对应（假设）",
        "medium",
    ),
    "netzsch_silicone": _source(
        "NETZSCH Polymers 硅橡胶（Q）材料数据",
        "https://polymers.netzsch.com/Materials/Details/59",
        "public_database",
        "Silicone rubber (Q)",
        "通用硅橡胶范围：杨氏模量1-10 MPa（取中位5 MPa即0.005 GPa）；CTE 190-255×10⁻⁶/K（取典型近似230）",
        "medium",
    ),
    "wacker_silicone": _source(
        "Wacker ELASTOSIL® 硅橡胶产品选型指南",
        "https://www.wacker.com/h/medias/6858-EN.pdf",
        "manufacturer_official",
        "ELASTOSIL® LR 3003/50、3004/50 等50 Shore A牌号",
        "50 Shore A牌号典型值，作为通用硅胶硬度参考",
        "medium",
    ),
    "torlon_4203": _source(
        "Torlon 4203 PAI 数据表（Drake Plastics分销）",
        "https://drakeplastics.com/wp-content/uploads/2025/07/Torlon-4203_4203L-PAI_5.13.25-Datasheet.pdf",
        "distributor_technical_datasheet",
        "Solvay Torlon 4203 PAI",
        "Torlon 4203，23℃典型值",
        "high",
    ),
    "unitika_unilate": _source(
        "Unitika UNILATE PC 官方产品资料（标准型）",
        "https://www.unitika.co.jp/plastics/e/products/unilate/03-1.html",
        "manufacturer_official",
        "UNILATE PC",
        "UNILATE PC标准型，纵向（MD）/23℃典型值；E取弯曲模量11.0 GPa；长期耐热120℃（HDT 235℃不作为连续工作温度）",
        "high",
    ),
    "jnxinlei_granite": _source(
        "Jinan Xinlei 济南青花岗岩物理性能资料",
        "https://en.jnxinlei.com/news/23.html",
        "manufacturer_official",
        "济南青花岗岩（精密平台用）",
        "济南青花岗岩：E 127 GPa、线膨胀6.30×10⁻⁶/℃、Shore 89HS以上、热导2.7 kcal/(m·h·℃)≈3.14 W/(m·K)、比重2970-3070 kg/m³；原表“大理石平台”按济南青花岗岩对应（假设）；未采用供应商“崩坏温度500℃”作为连续工作温度",
        "medium",
        "2023-01",
    ),
    "oliner_vulcanized": _source(
        "Oliner Vulcanex 硫化纤维工程数据",
        "https://oliner.com/vulcanex-vulcanized-fibre/engineering-data/",
        "manufacturer_official",
        "ASTM D710 硫化纤维",
        "0.062in Commercial级典型值；拉伸/模量/CTE为纵向MD；k 0.168 Btu/(h·ft·°F)≈0.291 W/(m·K)；连续耐热230-240°F≈110-116℃",
        "high",
    ),
    "espe_red_fibre": _source(
        "ESPE Red Fibre Sheet（FS-1051/2）产品页",
        "https://electrical-insulation.espemfg.com/item/vulcanized-fibre/fibre-sheets/fs-1051-2",
        "manufacturer_official",
        "Vulcanized Fibre, Commercial Grade, Red Sheet",
        "0.062in红色硫化纤维板典型值；Rockwell R70",
        "medium",
    ),
    "francejoint_fv003": _source(
        "France Joint FV003 红色硫化纤维板技术数据表",
        "https://www.francejoint.com/media/fv003-26-086-en.pdf",
        "manufacturer_technical_datasheet",
        "FV003 红色硫化纤维板 / DIN 7737",
        "FV003红色硫化纤维板：断裂伸长率MD≥10%；热等级C 105℃",
        "high",
        "2019-01",
    ),
    "maftec_blanket": _source(
        "Morgan Advanced Materials MAFTEC Blanket 官方产品数据表",
        "https://www.morganthermalceramics.com/media/egckjiyo/maftec-blanket_eng.pdf",
        "manufacturer_official",
        "MAFTEC Blanket（纯多晶莫来石纤维针刺毯）",
        "按128 kg/m³规格对应（原表未注牌号/形态，属假设）；常温拉伸103 kPa；k 0.12 W/(m·K)（128规格、600℃平均温度）；最高连续使用1600℃",
        "medium",
        "2025-01",
    ),
}


MATERIALS = {
    15: {
        "name": "S136",
        "grade": "S136",
        "note": "ASSAB STAVAX ESR官方资料(50 HRC淬回火，E/k/CTE为20℃附近，CTE为20-200℃)；延伸率取FabDigit HPM38-ESR(约51 HRC)第三方参考；最高温度500℃原值待复核",
        "fields": [
            _field("density_g_cm3", 7.8, "assab_stavax", "7800 kg/m³", "kg/m³", "g/cm3"),
            _field("tensile_strength_mpa", 1780, "assab_stavax", "1780 N/mm²", "N/mm²", "MPa"),
            _field("yield_strength_mpa", 1360, "assab_stavax", "1360 N/mm²", "N/mm²", "MPa"),
            _field("elastic_modulus_gpa", 200, "assab_stavax", "200000 N/mm²", "N/mm²", "GPa"),
            _field("hardness", "50 HRC", "assab_stavax", "50 HRC", "HRC"),
            _field(
                "elongation_percent",
                9.0,
                "fabdigit_hpm38",
                "9 %",
                "%",
                condition="HPM38-ESR（S136同类）约51 HRC；ASSAB官方资料未列延伸率，取第三方参考值",
                confidence="medium",
            ),
            _field("thermal_conductivity_w_mk", 16, "assab_stavax", "16 W/m°C", "W/m°C", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                11.0,
                "assab_stavax",
                "11.0×10⁻⁶/°C（20-200℃）",
                "10⁻⁶/°C",
                "µm/m-K",
            ),
        ],
    },
    18: {
        "name": "热作模具钢",
        "grade": "SKD61",
        "note": "SKD61按H13/1.2344核对：ASM/Aobo力学数据(555℃回火、50 HRC)；密度/E/k/CTE/温度沿用原表",
        "fields": [
            _field("tensile_strength_mpa", 1835, "aobo_h13", "1835 MPa（50 HRC）", "MPa"),
            _field("yield_strength_mpa", 1530, "aobo_h13", "1530 MPa（50 HRC）", "MPa"),
            _field("elongation_percent", 13.1, "aobo_h13", "13.1 %（50 HRC）", "%"),
            _field("hardness", "50 HRC", "aobo_h13", "50 HRC（555℃×2h两次回火）", "HRC"),
        ],
    },
    20: {
        "name": "DC53",
        "grade": "DC53",
        "note": "Daido DC53官方物理/硬度(520℃×2回火，25℃)；密度取Daido手册7.76；拉伸/屈服/延伸率取FabDigit HT60-62HRC第三方；使用温度上限取MWalloys 250℃",
        "fields": [
            _field("density_g_cm3", 7.76, "daido_dc53_brochure", "7.76 g/cm³（退火态比重）", "g/cm³", "g/cm3"),
            _field("tensile_strength_mpa", 2100, "fabdigit_dc53", "2100 MPa（HT60-62HRC）", "MPa"),
            _field("yield_strength_mpa", 1800, "fabdigit_dc53", "1800 MPa（HT60-62HRC）", "MPa"),
            _field("elastic_modulus_gpa", 207, "daido_dc53", "207 GPa（25℃）", "GPa"),
            _field("hardness", "61-63 HRC", "daido_dc53", "61-63 HRC（520℃×2回火）", "HRC", min_value=61, max_value=63),
            _field("elongation_percent", 1.0, "fabdigit_dc53", "1 %（HT60-62HRC）", "%"),
            _field("thermal_conductivity_w_mk", 17.8, "daido_dc53", "17.8 W/m·K（25℃）", "W/m·K", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                10.8,
                "daido_dc53",
                "10.8×10⁻⁶/K（20-100℃）",
                "10⁻⁶/K",
                "µm/m-K",
            ),
            _field(
                "temperature_max_c",
                250,
                "mwalloys_dc53",
                "约200℃常用，连续>250℃应改用热作模具钢",
                "°C",
                condition="冷作模具钢：约200℃常规，250℃取使用上限；超过250℃应改用热作模具钢",
                confidence="medium",
            ),
        ],
    },
    21: {
        "name": "D2",
        "grade": "D2",
        "note": "D2使用温度上限参考AoboSteel/ASM资料(425℃)；其余数值沿用原表",
        "fields": [
            _field(
                "temperature_max_c",
                425,
                "aobo_d2",
                "持续>425-450℃会快速软化并热裂；425℃取上限参考",
                "°C",
                condition="冷作模具钢；425℃为高温回火/二次硬化态上限参考，持续高温工况应选热作模具钢",
                confidence="medium",
            ),
        ],
    },
    22: {
        "name": "粉末冶金高速钢",
        "grade": "ASP23",
        "note": "Erasteel ASP 2023官方资料（E/k/CTE为淬回火态，硬度为推荐工作硬度）；抗拉/屈服/延伸率/温度无公开数据留空",
        "fields": [
            _field("density_g_cm3", 8.0, "erasteel_asp23", "8.0 g/cm³（软退火态）", "g/cm³", "g/cm3"),
            _field("elastic_modulus_gpa", 230, "erasteel_asp23", "230 kN/mm²（20℃）", "GPa"),
            _field("hardness", "64-66 HRC", "erasteel_asp23", "推荐工作硬度64-66 HRC", "HRC", min_value=64, max_value=66),
            _field("thermal_conductivity_w_mk", 24, "erasteel_asp23", "24 W/m°C（20℃）", "W/m°C", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                12.1,
                "erasteel_asp23",
                "12.1×10⁻⁶/°C（20-400℃）",
                "10⁻⁶/°C",
                "µm/m-K",
            ),
        ],
    },
    23: {
        "name": "粉末冶金高速钢",
        "grade": "ASP60",
        "note": "Erasteel ASP 2060官方资料（E/k/CTE为淬回火态，硬度为推荐工作硬度）；抗拉/屈服/延伸率/温度无公开数据留空",
        "fields": [
            _field("density_g_cm3", 7.9, "erasteel_asp60", "7.9 g/cm³（软退火态）", "g/cm³", "g/cm3"),
            _field("elastic_modulus_gpa", 250, "erasteel_asp60", "250 kN/mm²（20℃）", "GPa"),
            _field("hardness", "66-69 HRC", "erasteel_asp60", "推荐工作硬度66-69 HRC", "HRC", min_value=66, max_value=69),
            _field("thermal_conductivity_w_mk", 24, "erasteel_asp60", "24 W/m°C（20℃）", "W/m°C", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                10.6,
                "erasteel_asp60",
                "10.6×10⁻⁶/°C（20-400℃）",
                "10⁻⁶/°C",
                "µm/m-K",
            ),
        ],
    },
    24: {
        "name": "P20",
        "grade": "P20",
        "note": "Swiss Steel/Industeel W1.2311(P20)官方资料(预硬300HB，纵向力学+20℃物理)；密度7.8和温度留空沿用原状",
        "fields": [
            _field("tensile_strength_mpa", 1014, "swisssteel_p20", "1014 MPa（纵向）", "MPa"),
            _field("yield_strength_mpa", 854, "swisssteel_p20", "854 MPa（Rp0.2，纵向）", "MPa"),
            _field("elastic_modulus_gpa", 205, "swisssteel_p20", "205 GPa", "GPa"),
            _field("hardness", "300 HB", "swisssteel_p20", "300 HB（交货280-325 HB）", "HB"),
            _field("elongation_percent", 11, "swisssteel_p20", "11 %（纵向）", "%"),
            _field("thermal_conductivity_w_mk", 34, "swisssteel_p20", "34 W/(m·K)（20℃）", "W/(m·K)", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                11.5,
                "swisssteel_p20",
                "11.5×10⁻⁶/K（20-100℃）",
                "10⁻⁶/K",
                "µm/m-K",
            ),
        ],
    },
    25: {
        "name": "高速工具钢",
        "grade": "SKH9",
        "note": "ASSAB M2官方资料(密度8.1、E219、k22、CTE11.5为20℃/20-100℃)+MatWeb硬度61-64HRC；原抗拉1455为reference_only未采信，屈服/延伸率/温度留空",
        "fields": [
            _field("density_g_cm3", 8.1, "assab_m2", "8100 kg/m³（20℃）", "kg/m³", "g/cm3"),
            _field("elastic_modulus_gpa", 219, "assab_m2", "219 kN/mm²（20℃）", "kN/mm²", "GPa"),
            _field("hardness", "61-64 HRC", "matweb_m2", "61-64 HRC（淬火+回火）", "HRC", min_value=61, max_value=64),
            _field("thermal_conductivity_w_mk", 22, "assab_m2", "22 W/m°C（20℃）", "W/m°C", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                11.5,
                "assab_m2",
                "11.5×10⁻⁶/°C（20-100℃）",
                "10⁻⁶/°C",
                "µm/m-K",
            ),
        ],
    },
    26: {
        "name": "SKT4",
        "grade": "SKT4",
        "note": "SKT4/1.2714按预硬360-400HB工况核对：Industeel力学/物理+SIJ密度；温度无可靠连续值留空",
        "fields": [
            _field("density_g_cm3", 7.84, "sij_skt4", "7.84 g/cm³", "g/cm³", "g/cm3"),
            _field("tensile_strength_mpa", 1270, "industeel_2714", "1270 MPa（预硬态）", "MPa"),
            _field("yield_strength_mpa", 1045, "industeel_2714", "1045 MPa（Rp0.2，预硬态）", "MPa"),
            _field("elastic_modulus_gpa", 205, "industeel_2714", "205 GPa", "GPa"),
            _field("hardness", "360-400 HB", "industeel_2714", "360-400 HB（37-41 HRC）", "HB", min_value=360, max_value=400),
            _field("elongation_percent", 10, "industeel_2714", "10 %", "%"),
            _field("thermal_conductivity_w_mk", 29, "industeel_2714", "29 W/(m·K)（20℃）", "W/(m·K)", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                11.9,
                "industeel_2714",
                "11.9×10⁻⁶/K（20-100℃）",
                "10⁻⁶/K",
                "µm/m-K",
            ),
        ],
    },
    29: {
        "name": "电木",
        "grade": "",
        "note": "删除误植硬度占位“160-210 HB”；硬度标度未确认，暂留空；其余accepted来源保持不变",
        "fields": [],
        "clears": [
            {
                "key": "hardness",
                "reason": "原值160-210 HB为占位/标度错误，电木不应按布氏硬度；缺少同标度可靠值，暂留空",
            },
        ],
    },
    31: {
        "name": "玻纤板",
        "grade": "F24",
        "note": "F24按F3248环氧玻璃布层压板核对(假设)：纵向拉伸≥314MPa、弯曲模量代理E、Rockwell M115、k0.46、CTE11.1、F级155℃；屈服/延伸率留空",
        "fields": [
            _field("density_g_cm3", 1.85, "zbdongkun_f3248", "≥1.8 g/cm³", "g/cm³", "g/cm3", min_value=1.8),
            _field("tensile_strength_mpa", 314, "zbdongkun_f3248", "≥314 MPa（纵向）", "MPa", min_value=314),
            _field("elastic_modulus_gpa", 24.9, "zbdongkun_f3248", "≥24900 MPa（弯曲模量，E代理）", "MPa", "GPa", min_value=24.9),
            _field("hardness", "Rockwell M115", "zbdongkun_f3248", "≥Rockwell M115", "Rockwell M", min_value=115),
            _field("temperature_max_c", 155, "zbdongkun_f3248", "F级耐热155℃", "°C"),
            _field("thermal_conductivity_w_mk", 0.46, "zbdongkun_f3248", "0.46 W/(m·K)", "W/(m·K)", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                11.1,
                "zbdongkun_f3248",
                "11.1×10⁻⁶/K",
                "10⁻⁶/K",
                "µm/m-K",
            ),
        ],
    },
    32: {
        "name": "合成石",
        "grade": "",
        "note": "按Röchling Durostone CHP760核对(假设)：E取弯曲模量、Barcol80取Boedeker、CTE13/工作温度260℃取Röchling手册；抗拉/延伸率不适用留空",
        "fields": [
            _field("density_g_cm3", 1.85, "roechling_chp760", "1.85 g/cm³", "g/cm³", "g/cm3"),
            _field("elastic_modulus_gpa", 18, "roechling_chp760", "18000 MPa（弯曲模量，E代理，RT）", "MPa", "GPa"),
            _field("hardness", "Barcol 80", "boedeker_chp760", "Barcol 80", "Barcol"),
            _field("thermal_conductivity_w_mk", 0.25, "roechling_chp760", "0.25 W/(m·K)", "W/(m·K)", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                13,
                "roechling_chp760_brochure",
                "13×10⁻⁶/K（30-200℃）",
                "10⁻⁶/K",
                "µm/m-K",
            ),
            _field(
                "temperature_max_c",
                260,
                "roechling_chp760_brochure",
                "标准工作温度260℃（10-20秒短时最高300℃）",
                "°C",
            ),
        ],
        "clears": [
            {
                "key": "elongation_percent",
                "reason": "原值15%为占位；热固性玻璃纤维层压板缺少适用断裂延伸率数据，留空",
            },
        ],
    },
    36: {
        "name": "硅胶",
        "grade": "",
        "note": "补充通用硅胶E(0.005GPa，NETZSCH 1-10MPa中位)、CTE230(范围190-255取典型)及Shore A50(Wacker 50A牌号参考)；已有accepted密度/强度/延伸率/温度/k保留",
        "fields": [
            _field("elastic_modulus_gpa", 0.005, "netzsch_silicone", "1-10 MPa（取中位5 MPa）", "MPa", "GPa"),
            _field(
                "thermal_expansion_um_mk",
                230,
                "netzsch_silicone",
                "190-255×10⁻⁶/K（取典型近似230）",
                "10⁻⁶/K",
                "µm/m-K",
            ),
            _field("hardness", "Shore A 50", "wacker_silicone", "50 Shore A（50A牌号典型）", "Shore A"),
        ],
    },
    41: {
        "name": "UNILATE尿素板",
        "grade": "UNILATE",
        "note": "按Unitika UNILATE PC标准型官方纵向数据修正全部accepted数值；长期耐热120℃；原通用脲醛UF来源全部retire",
        "fields": [
            _field("density_g_cm3", 1.63, "unitika_unilate", "1.63", "g/cm³", "g/cm3"),
            _field("tensile_strength_mpa", 110, "unitika_unilate", "110 MPa（纵向）", "MPa"),
            _field("elastic_modulus_gpa", 11.0, "unitika_unilate", "11.0 GPa（弯曲模量，纵向）", "GPa"),
            _field("hardness", "Rockwell R120", "unitika_unilate", "Rockwell R120", "Rockwell R"),
            _field("elongation_percent", 2.4, "unitika_unilate", "2.4 %（纵向）", "%"),
            _field("thermal_conductivity_w_mk", 0.51, "unitika_unilate", "0.51 W/(m·K)", "W/(m·K)", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                40,
                "unitika_unilate",
                "40×10⁻⁶/K（纵向）",
                "10⁻⁶/K",
                "µm/m-K",
            ),
            _field("temperature_max_c", 120, "unitika_unilate", "长期耐热120℃", "°C"),
        ],
    },
    43: {
        "name": "大理石平台",
        "grade": "",
        "note": "按济南青花岗岩资料核对(假设)：E127、Shore 89HS、k3.14、CTE6.3、密度3.0；供应商“崩坏温度500℃”不作为连续工作温度，温度留空；抗拉/屈服/延伸率留空",
        "fields": [
            _field("density_g_cm3", 3.0, "jnxinlei_granite", "2970-3070 kg/m³", "kg/m³", "g/cm3", min_value=2.97, max_value=3.07),
            _field("elastic_modulus_gpa", 127, "jnxinlei_granite", "127 GPa", "GPa"),
            _field("hardness", "Shore 89 HS", "jnxinlei_granite", "Shore 89HS以上", "HS", min_value=89),
            _field("thermal_conductivity_w_mk", 3.14, "jnxinlei_granite", "2.7 kcal/(m·h·℃)≈3.14 W/(m·K)", "kcal/(m·h·℃)", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                6.3,
                "jnxinlei_granite",
                "6.30×10⁻⁶/℃",
                "10⁻⁶/℃",
                "µm/m-K",
            ),
        ],
        "clears": [
            {
                "key": "temperature_max_c",
                "reason": "原值350℃无可靠来源；供应商“崩坏温度500℃”不是连续工作温度；花岗岩长期工作温度缺少可核实数据，留空",
            },
            {
                "key": "elongation_percent",
                "reason": "原值15%为占位；花岗岩为脆性石材，无适用断裂延伸率数据，留空",
            },
        ],
    },
    46: {
        "name": "绝缘复合材料",
        "grade": "",
        "note": "按红钢纸/红色硫化纤维板对应(假设)：Oliner Commercial/ESPE红板/France Joint FV003；拉伸、E、CTE取纵向MD；k0.29、CTE20、C级105℃",
        "fields": [
            _field("density_g_cm3", 1.20, "oliner_vulcanized", "1.20 g/cm³", "g/cm³", "g/cm3"),
            _field("tensile_strength_mpa", 110, "oliner_vulcanized", "16000 psi≈110 MPa（Commercial，MD）", "MPa"),
            _field("elastic_modulus_gpa", 8.3, "oliner_vulcanized", "12×10⁵ psi≈8.27 GPa（拉伸模量，MD）", "GPa"),
            _field("hardness", "Rockwell R70", "espe_red_fibre", "Rockwell R70", "Rockwell R"),
            _field("elongation_percent", 10, "francejoint_fv003", "≥10 %（MD）", "%", min_value=10),
            _field("thermal_conductivity_w_mk", 0.29, "oliner_vulcanized", "0.168 Btu/(h·ft·°F/ft)≈0.291 W/(m·K)（149°F）", "W/(m·K)", "W/m-K"),
            _field(
                "thermal_expansion_um_mk",
                20,
                "oliner_vulcanized",
                "1.1×10⁻⁵ in/in/°F≈19.8×10⁻⁶/K（MD）",
                "10⁻⁶/K",
                "µm/m-K",
            ),
            _field("temperature_max_c", 105, "francejoint_fv003", "热等级C 105℃", "°C"),
        ],
    },
    47: {
        "name": "高温纤维材料",
        "grade": "",
        "note": "按MAFTEC纯多晶莫来石纤维针刺毯128kg/m³规格对应(假设)：表观密度0.128g/cm³低于数据库最低校验0.2故密度留空；常温拉伸0.103MPa、k0.12(600℃平均)、最高连续1600℃；硬度/延伸率清空，E/CTE留空",
        "fields": [
            _field("tensile_strength_mpa", 0.103, "maftec_blanket", "103 kPa（128 kg/m³规格，常温）", "kPa", "MPa"),
            _field(
                "thermal_conductivity_w_mk",
                0.12,
                "maftec_blanket",
                "0.12 W/(m·K)（128 kg/m³规格，600℃平均温度）",
                "W/(m·K)",
                "W/m-K",
            ),
            _field("temperature_max_c", 1600, "maftec_blanket", "最高连续使用1600℃", "°C"),
        ],
        "clears": [
            {
                "key": "density_g_cm3",
                "reason": "规格表观密度128 kg/m³=0.128 g/cm³，低于数据库最低校验0.2 g/cm³；为避免破坏健康校验，密度留空并在来源中注明规格密度",
            },
            {
                "key": "hardness",
                "reason": "原值160-210 HB为占位；纤维毯无适用硬度指标，留空",
            },
            {
                "key": "elongation_percent",
                "reason": "原值15%为占位；纤维毯无适用断裂延伸率指标，留空",
            },
        ],
    },
}


def _num(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    return float(match.group()) if match else None


def _clean(value):
    return None if value in (None, "") else value


def _same(a, b):
    a, b = _clean(a), _clean(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return a == b


def _log_value(value):
    if value is None:
        return None
    return str(value)


def _source_note(current, note):
    base = (current or "").split(NOTE_SEPARATOR, 1)[0]
    return f"{base}{NOTE_SEPARATOR}{note}" if note else base


def load_plan():
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        materials = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM materials")}
        accepted = {}
        for row in conn.execute(
            "SELECT id, material_id, parameter_key, normalized_value, source_url "
            "FROM parameter_sources WHERE status='accepted' ORDER BY id"
        ):
            accepted.setdefault((row["material_id"], row["parameter_key"]), []).append(dict(row))

        plan = {
            "material_updates": {},
            "retire_ids": set(),
            "accepted_inserts": [],
            "logs": [],
            "rows": [],
        }

        for mid, spec in sorted(MATERIALS.items()):
            material = materials.get(mid)
            if material is None:
                raise ValueError(f"目标材料 id={mid} 不存在")
            actual_grade = material["grade"] or ""
            if (material["name"], actual_grade) != (spec["name"], spec["grade"]):
                raise ValueError(
                    f"目标 id={mid} 期望 {spec['name']}/{spec['grade']}，实际 {material['name']}/{actual_grade}"
                )

            preview = {"id": mid, "label": f"{spec['name']} / {spec['grade'] or '-'}", "changes": [], "clears": []}
            update = {}
            resolved = {
                key: _num(material[key])
                for key in (
                    "tensile_strength_mpa",
                    "yield_strength_mpa",
                    "density_g_cm3",
                    "thermal_conductivity_w_mk",
                )
            }
            seen_keys = set()

            for field in spec["fields"]:
                key = field["key"]
                if key not in ALLOWED_KEYS:
                    raise ValueError(f"不支持的字段键: {key}")
                if key in seen_keys:
                    raise ValueError(f"id={mid} 字段重复: {key}")
                seen_keys.add(key)

                src = SOURCES[field["source"]]
                condition = field.get("condition", src["condition"])
                confidence = field.get("confidence", src["confidence"])
                norm_value = _num(field["value"])
                if key in ("density_g_cm3", "tensile_strength_mpa", "elastic_modulus_gpa",
                           "elongation_percent", "temperature_max_c", "thermal_conductivity_w_mk",
                           "thermal_expansion_um_mk", "yield_strength_mpa") and norm_value is None:
                    raise ValueError(f"id={mid} {key} 缺少数值")
                if key == "hardness" and norm_value is None:
                    raise ValueError(f"id={mid} 硬度缺少可量化值")

                if key in resolved:
                    resolved[key] = norm_value

                old_value = material[key]
                changed = not _same(old_value, field["value"])

                lookup_keys = [key]
                if key == "hardness":
                    lookup_keys.append("hardness_brinell")
                existing = []
                for lookup_key in lookup_keys:
                    existing.extend(accepted.get((mid, lookup_key), []))

                keep_match = any(
                    row["parameter_key"] == key
                    and _same(row["normalized_value"], norm_value)
                    and row["source_url"] == src["url"]
                    for row in existing
                )
                retire_rows = [
                    row for row in existing
                    if not (
                        row["parameter_key"] == key
                        and _same(row["normalized_value"], norm_value)
                        and row["source_url"] == src["url"]
                    )
                ]
                need_insert = not keep_match

                if changed:
                    update[key] = field["value"]
                    preview["changes"].append((key, old_value, field["value"], src["name"]))
                if changed or need_insert:
                    plan["logs"].append(
                        {
                            "update_time": datetime.now().isoformat(timespec="seconds"),
                            "material_id": mid,
                            "parameter_key": key,
                            "old_value": _log_value(old_value),
                            "new_value": _log_value(field["value"]),
                            "unit": field["norm_unit"] if key != "hardness" else field["orig_unit"],
                            "source_url": src["url"],
                            "standard": src["standard"],
                            "material_condition": condition,
                            "action": "accepted",
                            "program_version": PROGRAM_VERSION,
                        }
                    )
                for row in retire_rows:
                    plan["retire_ids"].add(row["id"])

                if need_insert:
                    plan["accepted_inserts"].append(
                        {
                            "material_id": mid,
                            "parameter_key": key,
                            "value": norm_value,
                            "min_value": field.get("min_value"),
                            "max_value": field.get("max_value"),
                            "original_value": field["raw"],
                            "original_unit": field["orig_unit"],
                            "normalized_value": norm_value,
                            "normalized_unit": field["norm_unit"],
                            "source_name": src["name"],
                            "source_url": src["url"],
                            "source_type": src["type"],
                            "standard": src["standard"],
                            "material_condition": condition,
                            "data_date": src["data_date"],
                            "retrieved_date": RETRIEVED_DATE,
                            "confidence": confidence,
                            "original_text": field["raw"],
                            "status": "accepted",
                        }
                    )

            for clear in spec.get("clears", []):
                key = clear["key"]
                if key not in ALLOWED_KEYS:
                    raise ValueError(f"不支持的清空字段键: {key}")
                if key in seen_keys:
                    raise ValueError(f"id={mid} 字段重复: {key}")
                seen_keys.add(key)
                old_value = material[key]
                if key in resolved:
                    resolved[key] = None
                for lookup_key in ([key, "hardness_brinell"] if key == "hardness" else [key]):
                    for row in accepted.get((mid, lookup_key), []):
                        plan["retire_ids"].add(row["id"])
                if _clean(old_value) is not None:
                    update[key] = None
                    preview["clears"].append((key, old_value, clear["reason"]))
                    plan["logs"].append(
                        {
                            "update_time": datetime.now().isoformat(timespec="seconds"),
                            "material_id": mid,
                            "parameter_key": key,
                            "old_value": _log_value(old_value),
                            "new_value": None,
                            "unit": None,
                            "source_url": None,
                            "standard": None,
                            "material_condition": None,
                            "action": "cleared_placeholder",
                            "program_version": PROGRAM_VERSION,
                        }
                    )

            new_source = _source_note(material["source"], spec["note"])
            if new_source != (material["source"] or ""):
                update["source"] = new_source
                plan["logs"].append(
                    {
                        "update_time": datetime.now().isoformat(timespec="seconds"),
                        "material_id": mid,
                        "parameter_key": "source",
                        "old_value": _log_value(material["source"]),
                        "new_value": _log_value(new_source),
                        "unit": None,
                        "source_url": None,
                        "standard": None,
                        "material_condition": None,
                        "action": "source_note",
                        "program_version": PROGRAM_VERSION,
                    }
                )

            tensile, yield_strength = resolved["tensile_strength_mpa"], resolved["yield_strength_mpa"]
            if tensile is not None and yield_strength is not None and yield_strength >= tensile:
                raise ValueError(f"id={mid} 屈服强度 {yield_strength} 不小于抗拉强度 {tensile}")
            density = resolved["density_g_cm3"]
            if density is not None and density < 0.2:
                raise ValueError(f"id={mid} 密度 {density} 小于0.2")
            conductivity = resolved["thermal_conductivity_w_mk"]
            if conductivity is not None and conductivity <= 0:
                raise ValueError(f"id={mid} 热导率 {conductivity} 不大于0")

            if update:
                plan["material_updates"][mid] = update
            if preview["changes"] or preview["clears"]:
                plan["rows"].append(preview)

        plan["change_count"] = (
            len(plan["material_updates"])
            + len(plan["retire_ids"])
            + len(plan["accepted_inserts"])
            + len(plan["logs"])
        )
        return plan
    finally:
        conn.close()


def print_plan(plan):
    print(f"目标材料: {len(MATERIALS)} 个；字段变更 {len(plan['material_updates'])} 个材料")
    for row in plan["rows"]:
        print(f"\n[id={row['id']}] {row['label']}")
        for key, old, new, source_name in row["changes"]:
            print(f"  {FIELD_LABELS.get(key, key)} ({key}): {old!r} -> {new!r}  [{source_name}]")
        for key, old, reason in row["clears"]:
            print(f"  清空 {FIELD_LABELS.get(key, key)} ({key}): {old!r} -> None  [{reason}]")
    print(
        f"\n合计: 材料更新 {len(plan['material_updates'])} 行，"
        f"accepted来源新增 {len(plan['accepted_inserts'])} 条，"
        f"冲突来源retire {len(plan['retire_ids'])} 条，"
        f"更新日志 {len(plan['logs'])} 条。"
    )


def apply_plan(plan):
    if plan["change_count"] == 0:
        print("数据库已是目标状态，无需写库。")
        return None
    backup = _backup_database(DB, "docx_web_enrich")
    print(f"已备份数据库 -> {backup}")
    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row
    try:
        init_db(conn)
        conn.execute("BEGIN IMMEDIATE")
        for mid, update in plan["material_updates"].items():
            sets = ", ".join(f"{key}=?" for key in update)
            conn.execute(f"UPDATE materials SET {sets} WHERE id=?", (*update.values(), mid))
        for source_id in sorted(plan["retire_ids"]):
            conn.execute("UPDATE parameter_sources SET status='retired' WHERE id=?", (source_id,))
        for row in plan["accepted_inserts"]:
            columns = list(row)
            conn.execute(
                f"INSERT INTO parameter_sources({','.join(columns)}) VALUES({','.join('?' * len(columns))})",
                [row[column] for column in columns],
            )
        for row in plan["logs"]:
            columns = list(row)
            conn.execute(
                f"INSERT INTO material_update_log({','.join(columns)}) VALUES({','.join('?' * len(columns))})",
                [row[column] for column in columns],
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return backup


def main(apply=False):
    if not DB.exists():
        print(f"数据库不存在: {DB}")
        return 1
    plan = load_plan()
    print_plan(plan)
    if not apply:
        print("\n[预览模式] 未写入。使用 --apply 写库。")
        return 0
    if plan["change_count"] == 0:
        print("\n数据库已是目标状态，无需写库。")
        return 0
    apply_plan(plan)
    after = load_plan()
    if after["change_count"] != 0:
        raise RuntimeError(f"写库后仍有待应用变更: {after['change_count']}")
    print("\n写库完成，写后复核无待应用变更。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main("--apply" in sys.argv))
