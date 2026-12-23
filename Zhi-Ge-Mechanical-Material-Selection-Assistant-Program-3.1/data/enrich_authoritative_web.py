"""补全若干材料的权威疲劳/导电及关键物理数据。

用法：
  python data/enrich_authoritative_web.py            # 预览（不写库）
  python data/enrich_authoritative_web.py --apply    # 备份后写库
"""

import argparse
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.import_data import DEFAULT_DB, _backup_database, init_db

DB = Path(DEFAULT_DB)
PROGRAM_VERSION = "authoritative-web-enrich-2026-12-17"
NOTE_SEPARATOR = "；权威补全:"
RETRIEVED_DATE = date.today().isoformat()

ALLOWED_KEYS = {
    "density_g_cm3",
    "tensile_strength_mpa",
    "yield_strength_mpa",
    "elastic_modulus_gpa",
    "elongation_percent",
    "temperature_max_c",
    "thermal_conductivity_w_mk",
    "thermal_expansion_um_mk",
    "fatigue_strength_mpa",
    "electrical_conductivity_iacs",
    "hardness",
}

FIELD_LABELS = {
    "density_g_cm3": "密度",
    "tensile_strength_mpa": "抗拉强度",
    "yield_strength_mpa": "屈服强度",
    "elastic_modulus_gpa": "弹性模量",
    "elongation_percent": "延伸率",
    "temperature_max_c": "最高工作温度",
    "thermal_conductivity_w_mk": "热导率",
    "thermal_expansion_um_mk": "热膨胀系数",
    "fatigue_strength_mpa": "疲劳强度",
    "electrical_conductivity_iacs": "导电率",
    "hardness": "硬度",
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
    "victrex_tds": _source(
        "Victrex VICTREX PEEK 450G 官方数据表",
        "https://www.victrex.com/en/downloads/datasheets/victrex-peek-450g",
        "manufacturer_official",
        "VICTREX PEEK 450G（未填充 PEEK）",
        "23°C 典型值；数据表 Last updated 17 March 2026；屈服值按 TDS 的 Tensile Strength (Yield) 记录",
        "high",
        "2026-03-17",
    ),
    "victrex_guide": _source(
        "Victrex PEEK Properties Guide（2018-09）",
        "https://www.victrex.com/-/media/downloads/technical-guides/victrex-product-guide-victrex-peek-properties-en-09-2018.pdf",
        "manufacturer_official",
        "VICTREX PEEK 450G",
        "23°C 除注明外；PEEK 450G 列；疲劳为 Figure 9 的 5 Hz、23°C 拉伸疲劳曲线；RTI 按 UL 746B",
        "high",
        "2018-09",
    ),
    "solvay_torlon": _source(
        "Solvay Torlon PAI Design Guide v5.0",
        "https://www.solvay.com/sites/solvay_solvay/files/2018-08/Torlon-PAI-Design-Guide_EN-v5.0_0.pdf",
        "manufacturer_official",
        "Solvay Torlon 4203L（通用未填充 PAI 代表牌号）",
        "23°C 典型值；Table 3；连续使用范围至 260°C；Table 35 为 10^7 次循环、23°C 的推荐最大循环工作应力",
        "high",
        "2015-07",
    ),
    "plexiglas_211": _source(
        "Röhm PLEXIGLAS GS/XT 技术资料 211-1（04/25）",
        "https://www.plexiglas.de/files/plexiglas-content/pdf/technische-informationen/211-1-EN-PLEXIGLAS-GS-XT.pdf",
        "manufacturer_official",
        "PLEXIGLAS GS 0F00（浇铸 PMMA 代表牌号）",
        "23°C、50% RH 典型值；PLEXIGLAS GS 0F00 列；最高长期使用温度 80°C",
        "high",
        "2025-04",
    ),
    "plexiglas_221": _source(
        "Röhm PLEXIGLAS GS 基础牌号 233/222/221 技术资料 221-1（2000-05，经销商托管副本）",
        "https://www.allstarplastics.com.au/wp-content/uploads/2014/11/PLEXIGLAS_GS_Technical_specification.pdf",
        "manufacturer_official",
        "PLEXIGLAS GS 233/222/221（浇铸 PMMA）",
        "23°C、50% RH；交变弯曲疲劳约 10^6 次；无缺口 40 MPa、有缺口 20 MPa；长期最大安全应力 5–10 MPa",
        "medium",
        "2000-05",
    ),
    "delrin_guide": _source(
        "DuPont Delrin Design Guide Module III",
        "https://www.delrin.com/wp-content/uploads/2023/10/Delrin-Design-Guide-Mod-3.pdf",
        "manufacturer_official",
        "DuPont Delrin 500（POM 代表牌号）",
        "Table 2：弯曲疲劳耐久极限 ASTM D671，50% RH、23°C、10^6 次循环",
        "high",
        "1997-04",
    ),
    "zytel_guide": _source(
        "DuPont Minlon/Zytel Design Information Module II",
        "https://www.distrupol.com/Minlon_Zytel_Design__Info_Module_2.pdf",
        "manufacturer_official",
        "DuPont Zytel 101（PA66 代表牌号）",
        "Figure 3.53：Sonntag 轴向疲劳，全反向拉伸-压缩，1800 cpm，50% RH、23°C；10^6 次循环曲线读数约 21 MPa",
        "medium",
        "2001-06",
    ),
    "outokumpu": _source(
        "Outokumpu Steel Grades, Properties and Global Standards（Tables 12–13）",
        "https://www.outokumpu.com/-/media/from-sharepoint/documents/product/outokumpu-steel-grades-properties-global-standards.pdf",
        "manufacturer_official",
        "EN 10088 / Outokumpu typical values",
        "室温（RT）电阻率；热轧板 10–20 mm 典型值；牌号对应 301=1.4310、303=1.4305、304=1.4301、316=1.4401、420=1.4021、430=1.4016",
        "high",
        "2013-06",
    ),
    "drake_torlon_4203": _source(
        "Torlon 4203/4203L PAI 数据表（Drake Plastics 分销）",
        "https://drakeplastics.com/wp-content/uploads/2025/07/Torlon-4203_4203L-PAI_5.13.25-Datasheet.pdf",
        "distributor_technical_datasheet",
        "Solvay Torlon 4203 PAI",
        "Torlon 4203/4203L，23°C 典型值（Rockwell M120）",
        "high",
    ),
}


MATERIALS = {
    4: {
        "name": "奥氏体不锈钢",
        "grade": "301",
        "note": "301（EN 1.4310）导电率按 Outokumpu 表 13 电阻率 0.73 µΩ·m 换算为 2.36% IACS；其余字段保持原值。",
        "fields": [
            _field(
                "electrical_conductivity_iacs",
                2.36,
                "outokumpu",
                "0.73 µΩ·m（RT）→ 2.36% IACS",
                "µΩ·m",
                "% IACS",
                min_value=2.36,
                max_value=2.36,
            ),
        ],
    },
    5: {
        "name": "奥氏体不锈钢",
        "grade": "303",
        "note": "303（EN 1.4305）导电率按 Outokumpu 表 13 电阻率 0.73 µΩ·m 换算为 2.36% IACS；其余字段保持原值。",
        "fields": [
            _field(
                "electrical_conductivity_iacs",
                2.36,
                "outokumpu",
                "0.73 µΩ·m（RT）→ 2.36% IACS",
                "µΩ·m",
                "% IACS",
                min_value=2.36,
                max_value=2.36,
            ),
        ],
    },
    6: {
        "name": "奥氏体不锈钢",
        "grade": "304",
        "note": "304（EN 1.4301）导电率按 Outokumpu 表 13 电阻率 0.73 µΩ·m 换算为 2.36% IACS；其余字段保持原值。",
        "fields": [
            _field(
                "electrical_conductivity_iacs",
                2.36,
                "outokumpu",
                "0.73 µΩ·m（RT）→ 2.36% IACS",
                "µΩ·m",
                "% IACS",
                min_value=2.36,
                max_value=2.36,
            ),
        ],
    },
    7: {
        "name": "奥氏体不锈钢",
        "grade": "316",
        "note": "316（EN 1.4401）导电率按 Outokumpu 表 13 电阻率 0.75 µΩ·m 换算为 2.30% IACS；其余字段保持原值。",
        "fields": [
            _field(
                "electrical_conductivity_iacs",
                2.30,
                "outokumpu",
                "0.75 µΩ·m（RT）→ 2.30% IACS",
                "µΩ·m",
                "% IACS",
                min_value=2.30,
                max_value=2.30,
            ),
        ],
    },
    8: {
        "name": "马氏体/铁素体不锈钢",
        "grade": "420",
        "note": "420（EN 1.4021）导电率按 Outokumpu 表 12 电阻率 0.60 µΩ·m 换算为 2.87% IACS；其余字段保持原值。",
        "fields": [
            _field(
                "electrical_conductivity_iacs",
                2.87,
                "outokumpu",
                "0.60 µΩ·m（RT）→ 2.87% IACS",
                "µΩ·m",
                "% IACS",
                min_value=2.87,
                max_value=2.87,
            ),
        ],
    },
    9: {
        "name": "马氏体/铁素体不锈钢",
        "grade": "430",
        "note": "430（EN 1.4016）导电率按 Outokumpu 表 12 电阻率 0.60 µΩ·m 换算为 2.87% IACS；其余字段保持原值。",
        "fields": [
            _field(
                "electrical_conductivity_iacs",
                2.87,
                "outokumpu",
                "0.60 µΩ·m（RT）→ 2.87% IACS",
                "µΩ·m",
                "% IACS",
                min_value=2.87,
                max_value=2.87,
            ),
        ],
    },
    28: {
        "name": "赛钢POM",
        "grade": "POM",
        "note": "POM 疲劳采用 Delrin 500 代表值：弯曲疲劳耐久极限 31 MPa（ASTM D671，50% RH、23°C、10^6 次）；其余字段保持原值。",
        "fields": [
            _field(
                "fatigue_strength_mpa",
                31,
                "delrin_guide",
                "31 MPa（4.5 kpsi）",
                "MPa",
                "MPa",
                min_value=31,
                max_value=31,
            ),
        ],
    },
    30: {
        "name": "亚克力PMMA",
        "grade": "PMMA",
        "note": "PMMA 物理性能采用 PLEXIGLAS GS 0F00 的 211-1（04/25）数据；疲劳采用 221-1（2000）无缺口交变弯曲 40 MPa、有缺口 20 MPa。",
        "fields": [
            _field("density_g_cm3", 1.19, "plexiglas_211", "1.19 g/cm³", "g/cm³", "g/cm3"),
            _field("tensile_strength_mpa", 80, "plexiglas_211", "80 MPa（23°C）", "MPa", "MPa"),
            _field("elastic_modulus_gpa", 3.3, "plexiglas_211", "3300 MPa（short-term）", "MPa", "GPa"),
            _field("elongation_percent", 5.5, "plexiglas_211", "5.5%（断裂）", "%", "%"),
            _field("thermal_conductivity_w_mk", 0.19, "plexiglas_211", "0.19 W/(m·K)", "W/(m·K)", "W/m-K"),
            _field("thermal_expansion_um_mk", 70, "plexiglas_211", "7×10⁻⁵/K（0–50°C）", "10⁻⁶/K", "µm/m-K"),
            _field("temperature_max_c", 80, "plexiglas_211", "80°C（max. permanent service temperature）", "°C", "°C"),
            _field(
                "fatigue_strength_mpa",
                40,
                "plexiglas_221",
                "40 MPa（unnotched）；20 MPa（notched）",
                "MPa",
                "MPa",
                min_value=20,
                max_value=40,
                condition="无缺口试样交变弯曲，约10^6次，23°C/50%RH；有缺口试样20 MPa；长期最大安全应力5–10 MPa",
                confidence="medium",
            ),
        ],
    },
    35: {
        "name": "PEEK",
        "grade": "PEEK",
        "note": "PEEK 采用 Victrex PEEK 450G 代表未填充 PEEK：TDS 2026-03-17 的密度/模量/屈服/延伸率，Properties Guide 2018-09 的热性能、RTI 与 Figure 9 疲劳；疲劳约 90 MPa 为 10^7 次、23°C、5 Hz、R≈0.1 曲线读数。",
        "fields": [
            _field("density_g_cm3", 1.30, "victrex_tds", "1.30 g/cm³", "g/cm³", "g/cm3"),
            _field(
                "tensile_strength_mpa",
                100,
                "victrex_guide",
                "100 MPa（Tensile Strength Yield，23°C，Table p.20）",
                "MPa",
                "MPa",
                condition="Tensile Strength Yield，23°C；Product Guide 表列 100 MPa；TDS 同时列屈服 98 MPa",
            ),
            _field(
                "yield_strength_mpa",
                98,
                "victrex_tds",
                "98.0 MPa（Tensile Strength Yield，23°C）",
                "MPa",
                "MPa",
            ),
            _field("elastic_modulus_gpa", 4.0, "victrex_tds", "4000 MPa", "MPa", "GPa"),
            _field("elongation_percent", 25, "victrex_tds", "25%（断裂，23°C）", "%", "%"),
            _field(
                "thermal_conductivity_w_mk",
                0.29,
                "victrex_guide",
                "0.29 W/(m·K)（23°C，ASTM C177）",
                "W/(m·K)",
                "W/m-K",
            ),
            _field(
                "thermal_expansion_um_mk",
                55,
                "victrex_guide",
                "55 ppm/°C（Average <Tg，ISO 11359）",
                "10⁻⁶/°C",
                "µm/m-K",
            ),
            _field(
                "temperature_max_c",
                260,
                "victrex_guide",
                "RTI Electrical 260°C（UL 746B）；Mechanical without impact 240°C",
                "°C",
                "°C",
                condition="UL RTI Electrical 260°C；UL RTI Mechanical without impact 240°C；作为连续使用温度上限",
            ),
            _field(
                "fatigue_strength_mpa",
                90,
                "victrex_guide",
                "约90 MPa（Figure 9，PEEK 450G，23°C，10^7次）",
                "MPa",
                "MPa",
                min_value=85,
                max_value=95,
                condition="拉伸疲劳，23°C，5 Hz，正弦载荷在预定义载荷的10–100%之间（R≈0.1），10^7次；Figure 9 曲线估读",
                confidence="medium",
            ),
        ],
    },
    37: {
        "name": "尼龙",
        "grade": "PA",
        "note": "PA 疲劳采用 Zytel 101（PA66）代表值：轴向全反向拉伸-压缩、1800 cpm、50% RH、23°C、10^6 次约 21 MPa；其余字段保持原值。",
        "fields": [
            _field(
                "fatigue_strength_mpa",
                21,
                "zytel_guide",
                "约21 MPa（Figure 3.53，50% RH曲线，10^6次）",
                "MPa",
                "MPa",
                min_value=20,
                max_value=22,
                condition="轴向全反向拉伸-压缩（R=-1），1800 cpm，50% RH、23°C，10^6次；Figure 3.53 曲线估读",
                confidence="medium",
            ),
        ],
    },
    40: {
        "name": "Torlon",
        "grade": "Torlon",
        "rebuild_source": True,
        "note": (
            "Torlon 采用 Solvay 4203L 代表未填充 PAI：Table 3 物理性能（密度 1.42、抗拉 152 MPa、"
            "模量 4.5 GPa、延伸率 7.6%、热导 0.26 W/(m·K)、线胀 30.6 ppm/°C、连续使用上限 260°C），"
            "Table 35 的 10^7 次、23°C 推荐最大循环工作应力 26 MPa；硬度 Rockwell M120 取自 Drake Plastics "
            "分销 Torlon 4203/4203L 数据表；屈服强度官方未列，保持为空。"
        ),
        "fields": [
            _field("density_g_cm3", 1.42, "solvay_torlon", "1.42 g/cm³", "g/cm³", "g/cm3"),
            _field("tensile_strength_mpa", 152, "solvay_torlon", "152 MPa", "MPa", "MPa"),
            _field("elastic_modulus_gpa", 4.5, "solvay_torlon", "4.5 GPa", "GPa", "GPa"),
            _field("elongation_percent", 7.6, "solvay_torlon", "7.6%（断裂）", "%", "%"),
            _field("thermal_conductivity_w_mk", 0.26, "solvay_torlon", "0.26 W/(m·K)", "W/(m·K)", "W/m-K"),
            _field("thermal_expansion_um_mk", 30.6, "solvay_torlon", "30.6 ppm/°C", "10⁻⁶/°C", "µm/m-K"),
            _field("temperature_max_c", 260, "solvay_torlon", "260°C（连续使用范围上限）", "°C", "°C"),
            _field(
                "fatigue_strength_mpa",
                26,
                "solvay_torlon",
                "26 MPa（3,850 psi），Table 35",
                "MPa",
                "MPa",
                min_value=26,
                max_value=26,
                condition="Table 35 推荐最大循环工作应力，10^7次，23°C；4203L；属于设计许用值而非标准S-N疲劳极限",
            ),
            _field(
                "hardness",
                "Rockwell M120",
                "drake_torlon_4203",
                "Rockwell M120",
                "Rockwell M",
                "Rockwell M",
                norm=120.0,
            ),
        ],
    },
}


def _num(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _same(old, new):
    a, b = _num(old), _num(new)
    if a is not None and b is not None:
        return abs(a - b) < 1e-9
    return str(old or "").strip() == str(new or "").strip()


def _append_note(current, note):
    base = (current or "").rstrip()
    if not note:
        return base
    marker = f"{NOTE_SEPARATOR}{note}"
    if marker in base:
        return base
    return f"{base}{marker}" if base else marker.lstrip("；")


def _rebuild_source(current, note):
    """丢弃已有的“；联网核对:”与“；权威补全:”注记，仅保留基础来源路径后重写权威注记。"""
    text = current or ""
    cut = len(text)
    for marker in ("；联网核对:", NOTE_SEPARATOR):
        idx = text.find(marker)
        if idx != -1 and idx < cut:
            cut = idx
    base = text[:cut].rstrip()
    if not note:
        return base
    return f"{base}{NOTE_SEPARATOR}{note}" if base else note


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

            preview = {"id": mid, "label": f"{spec['name']} / {spec['grade']}", "changes": [], "retires": []}
            update = {}
            resolved = {
                key: _num(material[key])
                for key in (
                    "tensile_strength_mpa",
                    "yield_strength_mpa",
                    "density_g_cm3",
                    "thermal_conductivity_w_mk",
                    "fatigue_strength_mpa",
                    "electrical_conductivity_iacs",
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
                if key == "hardness":
                    norm_value = field.get("norm")
                    if norm_value is None:
                        raise ValueError(f"id={mid} hardness 缺少归一化数值")
                else:
                    norm_value = _num(field["value"])
                    if norm_value is None:
                        raise ValueError(f"id={mid} {key} 缺少数值")

                if key in resolved:
                    resolved[key] = norm_value

                old_value = material[key]
                changed = not _same(old_value, field["value"])

                existing = accepted.get((mid, key), [])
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
                            "old_value": None if old_value is None else str(old_value),
                            "new_value": str(field["value"]),
                            "unit": field["norm_unit"],
                            "source_url": src["url"],
                            "standard": src["standard"],
                            "material_condition": condition,
                            "action": "accepted",
                            "program_version": PROGRAM_VERSION,
                        }
                    )
                for row in retire_rows:
                    plan["retire_ids"].add(row["id"])
                    preview["retires"].append((row["parameter_key"], row["normalized_value"], row["source_url"]))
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

            tensile = resolved["tensile_strength_mpa"]
            yield_strength = resolved["yield_strength_mpa"]
            if tensile is not None and yield_strength is not None and yield_strength >= tensile:
                raise ValueError(f"id={mid} 屈服强度 {yield_strength} 不小于抗拉强度 {tensile}")
            density = resolved["density_g_cm3"]
            if density is not None and density < 0.2:
                raise ValueError(f"id={mid} 密度 {density} 小于0.2")
            conductivity = resolved["thermal_conductivity_w_mk"]
            if conductivity is not None and conductivity <= 0:
                raise ValueError(f"id={mid} 热导率 {conductivity} 不大于0")
            iacs = resolved["electrical_conductivity_iacs"]
            if iacs is not None and not (0 < iacs <= 100):
                raise ValueError(f"id={mid} 导电率 {iacs} 超出 (0, 100]")
            fatigue = resolved["fatigue_strength_mpa"]
            if fatigue is not None and fatigue <= 0:
                raise ValueError(f"id={mid} 疲劳强度 {fatigue} 不大于0")

            if spec.get("rebuild_source"):
                new_source = _rebuild_source(material["source"], spec["note"])
            else:
                new_source = _append_note(material["source"], spec["note"])
            if new_source != (material["source"] or ""):
                update["source"] = new_source
                plan["logs"].append(
                    {
                        "update_time": datetime.now().isoformat(timespec="seconds"),
                        "material_id": mid,
                        "parameter_key": "source",
                        "old_value": material["source"],
                        "new_value": new_source,
                        "unit": None,
                        "source_url": None,
                        "standard": None,
                        "material_condition": None,
                        "action": "source_note",
                        "program_version": PROGRAM_VERSION,
                    }
                )

            if update:
                plan["material_updates"][mid] = update
            if preview["changes"] or preview["retires"]:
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
    print(f"程序版本: {PROGRAM_VERSION}")
    print(f"数据库: {DB}")
    print(f"预览变更项: {plan['change_count']}")
    for row in plan["rows"]:
        print(f"\n[{row['id']}] {row['label']}")
        for key, old, new, source in row["changes"]:
            print(f"  更新 {FIELD_LABELS.get(key, key)}: {old!r} -> {new!r}  [{source}]")
        for key, value, url in row["retires"]:
            print(f"  退休旧来源: {key}={value!r} {url}")
    print(f"\n待写材料字段数: {len(plan['material_updates'])}")
    print(f"待退休旧来源数: {len(plan['retire_ids'])}")
    print(f"待插入 accepted 来源数: {len(plan['accepted_inserts'])}")
    print(f"待写更新日志数: {len(plan['logs'])}")
    if plan["accepted_inserts"]:
        print("\n新增 accepted 来源:")
        for row in plan["accepted_inserts"]:
            print(
                f"  id={row['material_id']} {row['parameter_key']}={row['value']} "
                f"{row['normalized_unit']} [{row['source_name']}]"
            )


def apply_plan(plan):
    if plan["change_count"] == 0:
        print("数据库已是目标状态，无需写库。")
        return None
    backup = _backup_database(DB, "authoritative_web_enrich")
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="备份后写库")
    args = parser.parse_args()
    plan = load_plan()
    print_plan(plan)
    if args.apply:
        backup = apply_plan(plan)
        if backup:
            print(f"\n写库完成；备份: {backup}")
    else:
        print("\n预览模式，未写库。使用 --apply 备份后写库。")


if __name__ == "__main__":
    main()
