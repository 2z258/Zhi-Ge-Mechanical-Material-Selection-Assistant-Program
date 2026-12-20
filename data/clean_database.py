"""
智哥选型 - 数据库清理脚本

修复历史导入留下的数据问题（不臆造缺失数据）：
  1. XLS 导入列错位：原“抗拉/屈服/疲劳”三列实际是“剪切模量/抗拉强度/屈服强度”，
     且源表没有疲劳强度。还原 抗拉←Rm、屈服←Re，疲劳强度置空；
     已按权威数据补全过的牌号保留其抗拉/屈服，仅清除误写的疲劳强度。
  2. 密度小数点错位（如 141 kg/m^3 → 1.41 g/cm^3）。
  3. 导热系数 <= 0 的占位值转为 NULL。
  4. 屈服强度 >= 抗拉强度的不自洽记录，置空屈服强度。
  5. 移除空气/水等非结构材料行（同时清理其参数来源与日志）。
  6. 清空非量化的定性评价与讲义段落：韧性/耐磨/耐蚀/加工性/焊接性/成本
     6 列的主观评级词（高/中/低/良好/一般/差…）与长段落全部置空；
     热处理只保留具体工艺名；典型用途只保留简短用途；原文中的讲义散文置空。
     数值字段（硬度数值、强度等）与来源列保持不变。

用法：
  python data/clean_database.py            # 预览（不写库）
  python data/clean_database.py --apply    # 备份后写库
"""

import re
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent
DEFAULT_DB = DATA_DIR / "materials.db"
BACKUP_DIR = DATA_DIR / "backups"

RAW_PATTERNS = {
    "E": r"弹性模量=([-\d.eE+]+)",
    "nu": r"泊松比=([-\d.eE+]+)",
    "rho": r"密度=([-\d.eE+]+)",
    "shear": r"抗拉=([-\d.eE+]+)",
    "rm": r"屈服=([-\d.eE+]+)",
    "re": r"疲劳=([-\d.eE+]+)",
    "alpha": r"热膨胀=([-\d.eE+]+)",
    "cp": r"比热=([-\d.eE+]+)",
    "k": r"热导=([-\d.eE+]+)",
}

DELETE_GRADES = {"air", "water"}
FATIGUE_MARKER = "列错位复核修复"

EVALUATION_TEXT_FIELDS = (
    "toughness", "wear_resistance", "corrosion_resistance",
    "machinability", "weldability", "cost",
)
HEAT_TREATMENT_MAX_LEN = 12
PROSE_USE_MAX_LEN = 25


def _is_vague_heat_treatment(value):
    s = str(value or "").strip()
    if not s:
        return False
    if s == "无":
        return True
    return (len(s) > HEAT_TREATMENT_MAX_LEN or "；" in s or "，" in s or "。" in s)


def _is_vague_uses(value):
    s = str(value or "").strip()
    if not s:
        return False
    return len(s) > PROSE_USE_MAX_LEN or "本节" in s or "；" in s


def _is_prose_raw(value):
    s = str(value or "")
    return bool(s.strip()) and "弹性模量=" not in s


def text_cleanup_fields(row):
    """返回需要清空的非量化描述字段：{字段: 置空后的值}。"""
    upd = {}
    for field in EVALUATION_TEXT_FIELDS:
        if row[field] not in (None, ""):
            upd[field] = None
    if _is_vague_heat_treatment(row["heat_treatment"]):
        upd["heat_treatment"] = None
    if _is_vague_uses(row["typical_uses"]):
        upd["typical_uses"] = None
    if _is_prose_raw(row["raw_text"]):
        upd["raw_text"] = ""
    return upd


def _raw_fields(raw):
    fields = {}
    for key, pattern in RAW_PATTERNS.items():
        m = re.search(pattern, raw or "")
        if m:
            try:
                fields[key] = float(m.group(1))
            except ValueError:
                pass
    return fields


def _is_legacy_xls_raw(raw):
    raw = raw or ""
    return all(k in raw for k in ("弹性模量=", "抗拉=", "屈服=", "疲劳="))


def _append_marker(source):
    source = source or ""
    if FATIGUE_MARKER in source:
        return source
    return source + "；" + FATIGUE_MARKER if source else FATIGUE_MARKER


def plan_cleanup(conn):
    """计算清理方案，返回 {'deletes': [id...], 'updates': {id: {field: value}}}。"""
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM materials ORDER BY id")]

    deletes = []
    updates = {}

    for r in rows:
        mid = r["id"]
        grade = (r["grade"] or "").strip()
        if grade.lower() in DELETE_GRADES:
            deletes.append(mid)
            continue

        raw = r["raw_text"] or ""
        source = r["source"] or ""
        upd = {}

        if _is_legacy_xls_raw(raw):
            f = _raw_fields(raw)
            enriched = "联网核对" in source
            cur_t = r["tensile_strength_mpa"]
            cur_y = r["yield_strength_mpa"]
            cur_f = r["fatigue_strength_mpa"]

            if enriched:
                if cur_f is not None:
                    upd["fatigue_strength_mpa"] = None
            else:
                shear_mpa = f["shear"] / 1e6 if f.get("shear") else None
                rm = f["rm"] / 1e6 if f.get("rm") else None
                re_ = f["re"] / 1e6 if f.get("re") else None

                looks_like_shear = (
                    cur_t is not None and shear_mpa is not None
                    and abs(cur_t - shear_mpa) <= max(0.5, 0.005 * shear_mpa)
                )
                if cur_t is None or looks_like_shear:
                    new_t = round(rm, 3) if rm and rm > 0 else None
                else:
                    new_t = cur_t
                new_y = round(re_, 3) if re_ and re_ > 0 else None
                if new_y is not None and new_t is not None and new_y >= new_t:
                    new_y = None

                if cur_t != new_t:
                    upd["tensile_strength_mpa"] = new_t
                if cur_y != new_y:
                    upd["yield_strength_mpa"] = new_y
                if cur_f is not None:
                    upd["fatigue_strength_mpa"] = None

                rho_raw = f.get("rho")
                if (r["density_g_cm3"] is not None and 0 < r["density_g_cm3"] < 0.2
                        and rho_raw and 100 <= rho_raw < 500):
                    fixed = round(rho_raw * 10 / 1000, 3)
                    if fixed != r["density_g_cm3"]:
                        upd["density_g_cm3"] = fixed

            if upd:
                upd["source"] = _append_marker(source)
        elif r["thermal_conductivity_w_mk"] is not None and r["thermal_conductivity_w_mk"] <= 0:
            upd["thermal_conductivity_w_mk"] = None
        upd.update(text_cleanup_fields(r))
        if upd:
            updates[mid] = upd

    for r in rows:
        mid = r["id"]
        if mid in deletes:
            continue
        upd = updates.get(mid, {})
        t = upd.get("tensile_strength_mpa", r["tensile_strength_mpa"])
        y = upd.get("yield_strength_mpa", r["yield_strength_mpa"])
        if y is not None and t is not None and y >= t:
            upd["yield_strength_mpa"] = None
        if r["thermal_conductivity_w_mk"] is not None and r["thermal_conductivity_w_mk"] <= 0:
            upd["thermal_conductivity_w_mk"] = None
        if upd:
            updates[mid] = upd
        else:
            updates.pop(mid, None)

    return {"deletes": deletes, "updates": updates, "rows": {r["id"]: r for r in rows}}


FIELD_LABELS = [
    ("tensile_strength_mpa", "抗拉强度修正"),
    ("yield_strength_mpa", "屈服强度修正"),
    ("fatigue_strength_mpa", "疲劳强度置空"),
    ("density_g_cm3", "密度修正"),
    ("thermal_conductivity_w_mk", "导热占位值置空"),
    ("toughness", "韧性定性描述清空"),
    ("wear_resistance", "耐磨定性描述清空"),
    ("corrosion_resistance", "耐腐蚀定性描述清空"),
    ("machinability", "加工性定性描述清空"),
    ("weldability", "焊接性定性描述清空"),
    ("cost", "成本定性描述清空"),
    ("heat_treatment", "热处理非工艺名/长段落清空"),
    ("typical_uses", "典型用途长段落清空"),
    ("raw_text", "原文讲义散文清空"),
]


def summarize(report):
    rows = report["rows"]
    lines = [f"删除非材料行: {len(report['deletes'])}"]
    for mid in report["deletes"]:
        r = rows[mid]
        lines.append(f"  - id={mid} {r['name']}（{r['grade']}）")
    lines.append(f"需要更新的行: {len(report['updates'])}")
    for field, label in FIELD_LABELS:
        ids = [mid for mid, upd in report["updates"].items()
               if field in upd and upd[field] != rows[mid][field]]
        if ids:
            lines.append(f"  {label}: {len(ids)} 行")
    numeric_keys = {"tensile_strength_mpa", "yield_strength_mpa", "fatigue_strength_mpa",
                    "density_g_cm3", "thermal_conductivity_w_mk"}
    enriched = sum(1 for mid, upd in report["updates"].items()
                   if "联网核对" in (rows[mid]["source"] or "") and set(upd) & numeric_keys)
    lines.append(f"  其中做数值修正的联网核对牌号: {enriched} 行")
    return "\n".join(lines)


def clean_database(db_path=DEFAULT_DB, apply=False, backup=True, quiet=False):
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        report = plan_cleanup(conn)
    finally:
        conn.close()

    summary = summarize(report)
    if not quiet:
        print(summary)

    changed = len(report["deletes"]) + len(report["updates"])
    if not apply:
        if not quiet:
            print("\n[预览模式] 未写入。使用 --apply 写库。")
        return {"applied": False, "changed": changed, "deletes": report["deletes"],
                "updates": report["updates"]}

    if changed == 0:
        if not quiet:
            print("数据库无需清理。")
        return {"applied": False, "changed": 0, "deletes": [], "updates": {}}

    backup_path = None
    if backup:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = BACKUP_DIR / f"materials_backup_before_clean_{ts}.db"
        shutil.copy2(db_path, backup_path)
        if not quiet:
            print(f"已备份数据库 -> {backup_path}")

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("BEGIN IMMEDIATE")
        has_states = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='material_states'"
        ).fetchone()
        for mid in report["deletes"]:
            conn.execute("DELETE FROM parameter_sources WHERE material_id=?", (mid,))
            conn.execute("DELETE FROM material_update_log WHERE material_id=?", (mid,))
            if has_states:
                conn.execute("DELETE FROM material_states WHERE material_id=?", (mid,))
            conn.execute("DELETE FROM materials WHERE id=?", (mid,))
        for mid, upd in report["updates"].items():
            sets = ", ".join(f"{k}=?" for k in upd)
            conn.execute(f"UPDATE materials SET {sets} WHERE id=?", (*upd.values(), mid))
        has_runs = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='material_update_runs'"
        ).fetchone()
        if has_runs:
            conn.execute(
                "INSERT INTO material_update_runs"
                "(run_time, backup_path, status, updated_count, reference_only_count, failed_count)"
                " VALUES(?,?,?,?,?,?)",
                (datetime.now().strftime("%Y%m%d_%H%M%S"), str(backup_path or ""),
                 "completed", changed, 0, 0),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if not quiet:
        print(f"清理完成：删除 {len(report['deletes'])} 行，更新 {len(report['updates'])} 行。")
    return {"applied": True, "changed": changed, "backup": str(backup_path),
            "deletes": report["deletes"], "updates": report["updates"]}


if __name__ == "__main__":
    clean_database(apply="--apply" in sys.argv)
