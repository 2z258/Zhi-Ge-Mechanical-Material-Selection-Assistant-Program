"""
智哥选型 - 核心引擎
整合：材料筛选、评分推荐、强度校核、温度档位、数据库访问
"""

import json, re, sqlite3, math
from pathlib import Path
from dataclasses import dataclass

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "materials.db"
WEIGHTS_PATH = ROOT / "rules" / "weights.json"
PROFILES_PATH = ROOT / "rules" / "part_profiles.json"

METRICS = ["strength","hardness","stiffness","stability","fatigue","wear","toughness","impact","ductility","elasticity","corrosion","lightweight","machinability","weldability","casting","forging","stamping","heat_treatment","surface_treatment","cost","maintenance_cost","high_temp","low_temp","conductivity","thermal_conductivity","thermal_expansion","insulation","magnetic"]
DERIVED_METRICS = {"specific_stiffness", "specific_strength", "specific_resilience"}
INVERSE_METRICS = {"lightweight", "thermal_expansion", "cost"}
LOG_METRICS = {"cost"}  # 价格跨数量级，用 log10 归一，避免线性 min-max 被极端值压平
# 稳定的工程目标区间：不依赖当前候选池 min/max，新增/删除一个极端材料不会改变其他材料得分。
# (下限, 上限, "max" 越高越好 / "min" 越低越好)，成本与热膨胀已按 log/反向处理。
ENGINEERING_TARGETS = {
    "strength": (200.0, 1200.0, "max"),
    "hardness": (80.0, 500.0, "max"),
    "stiffness": (50.0, 220.0, "max"),
    "high_temp": (100.0, 700.0, "max"),
    "fatigue": (100.0, 500.0, "max"),
    "lightweight": (1.2, 8.0, "min"),
    "ductility": (2.0, 40.0, "max"),
    "thermal_conductivity": (10.0, 250.0, "max"),
    "thermal_expansion": (5.0, 25.0, "min"),
    "conductivity": (5.0, 100.0, "max"),
    "cost": (5.0, 500.0, "min"),
    "specific_stiffness": (10.0, 40.0, "max"),
    "specific_strength": (20.0, 220.0, "max"),
    "specific_resilience": (20.0, 600.0, "max"),
}
# 关联指标分组上限：避免强度/硬度/疲劳等高度相关指标重复加权压过其他要求。
METRIC_GROUPS = (
    {"key": "strength_family", "label": "强度/硬度/疲劳", "cap": 10.0,
     "metrics": ("strength", "hardness", "fatigue", "specific_strength")},
    {"key": "stiffness_family", "label": "刚度/轻量化", "cap": 8.0,
     "metrics": ("stiffness", "lightweight", "specific_stiffness", "specific_resilience")},
    {"key": "thermal_family", "label": "热/电性能", "cap": 8.0,
     "metrics": ("high_temp", "thermal_conductivity", "thermal_expansion", "conductivity")},
)

def _grouped_weights(raw_weights):
    """返回缩放后的评分权重与分组说明；effective_weights 对外契约保持不变。"""
    scaled = {k: float(v) for k, v in raw_weights.items()}
    info = []
    for group in METRIC_GROUPS:
        members = [m for m in group["metrics"] if m in scaled]
        if not members:
            continue
        original = sum(scaled[m] for m in members)
        applied = original
        if original > group["cap"]:
            factor = group["cap"] / original
            for m in members:
                scaled[m] *= factor
            applied = group["cap"]
        info.append({
            "key": group["key"], "label": group["label"], "metrics": members,
            "original_total": round(original, 3), "applied_total": round(applied, 3),
            "factor": round(applied / original, 4) if original else 1.0,
            "capped": original > group["cap"],
        })
    return scaled, info

# 各零件族"可用下限"阈值（按典型失效工况的工程惯例拟定，未接入标准前的默认值，需复核）：
# 关键性能低于下限说明即便综合分高也不宜直接选用，用于 #1/#2 门槛与 #6 信任门控。
# 数值为常用量纲：强度/疲劳 MPa、硬度 HB、延伸率 %、弹性模量 GPa、最高工作温度 ℃。
PART_PERFORMANCE_FLOORS = {
    "shaft":     {"strength": 350, "fatigue": 200, "ductility": 8},
    "gear":      {"strength": 600, "hardness": 150, "fatigue": 250},
    "fastener":  {"strength": 600, "ductility": 8},
    "spring":    {"strength": 1000, "fatigue": 400},
    "structure": {"strength": 235, "stiffness": 70},
    "enclosure": {"strength": 150, "stiffness": 70},
    "guide":     {"hardness": 200, "strength": 400},
    "casting":   {"strength": 150},
    "forging":   {"strength": 400, "ductility": 12},
    "stamping":  {"strength": 270, "ductility": 15},
    "high_temp": {"high_temp": 500, "strength": 200},
    "low_temp":  {"strength": 300, "ductility": 15},
    "generic":   {},
}

# #5 现有 3 类强度校核的适用条件/基本假设/不适用情形（仅文档说明，不新增校核类型）。
CHECK_ASSUMPTIONS = {
    "threshold": {
        "name": "最低强度阈值",
        "applies": "只做材料强度是否达到给定 MPa 下限的初筛。",
        "assumptions": "比较基准按零件族 strength_basis（屈服优先，缺失用抗拉/2.5 估算）。",
        "not_applies": "不评估应力大小、疲劳、稳定与变形；估算依据不可作为强制合格结论。",
    },
    "shaft_torsion": {
        "name": "轴扭转强度校核",
        "applies": "受纯扭/以扭转为主的圆截面轴，按 τ=T/Wt、Wt≈0.2d³ 估算。",
        "assumptions": "均质实心圆轴、弹性小变形、应力集中以 keyway_factor 体现；许用切应力取强度基准/√3 或经验比例。",
        "not_applies": "不适合弯扭组合、非圆截面、开口薄壁、塑性大变形或需按疲劳/临界转速核算的轴。",
    },
    "bolt_tension": {
        "name": "螺栓拉伸强度校核",
        "applies": "受轴向静拉伸的普通螺栓，按危险剖面应力校核，剖面按螺纹底径折算（root_factor）。",
        "assumptions": "载荷沿轴线均布、不考虑偏心/横向摩擦/预紧力松弛；许用应力按强度基准与安全系数。",
        "not_applies": "不适合承受横向载荷、交变疲劳、剪切为主、群螺栓受力不均或需按扭矩法/摩擦型高强螺栓计算的情形。",
    },
    "beam_bending": {
        "name": "梁弯曲强度校核",
        "applies": "受横向弯矩的等截面梁，按 σ=M/W、简支中点集中载荷 M=FL/4 估算。",
        "assumptions": "线弹性、平面截面假设、纯弯曲主导；截面模量来自 rect/circle/hollow_circle/custom。",
        "not_applies": "不适合大挠度、剪切/局部压溃主导、组合载荷、压杆失稳、变截面或需按疲劳校核的梁；挠度需另行核算。",
    },
}

def check_assumptions(ctype):
    return CHECK_ASSUMPTIONS.get(ctype)

def _floors_for(profile):
    return PART_PERFORMANCE_FLOORS.get((profile or {}).get("_key", "generic")) or {}

def _evaluate_floors(floors, vals, profile):
    below, gaps = [], []
    for metric, floor in floors.items():
        val = _metric_value(metric, vals, profile)
        if val is None:
            gaps.append(metric)
        elif val + 1e-9 < floor:
            below.append({"metric": metric, "label": METRIC_NAMES.get(metric, metric),
                          "value": round(val, 1), "floor": round(float(floor), 1)})
    return below, gaps

def _tiered_completeness(numeric_w, vals, profile, floors):
    """#4 分层完整度：关键指标（profile 关键项 + 零件族下限项 + 强度基准）与辅助指标分开统计。"""
    critical_set = set((profile or {}).get("critical_metrics", [])) | set(floors)
    if (profile or {}).get("strength_basis"):
        critical_set.add("strength")
    crit_total = aux_total = crit_have = aux_have = 0.0
    for metric, weight in numeric_w.items():
        has = _metric_value(metric, vals, profile) is not None
        if metric in critical_set:
            crit_total += weight
            crit_have += weight if has else 0.0
        else:
            aux_total += weight
            aux_have += weight if has else 0.0
    critical_completeness = round(100 * crit_have / crit_total, 1) if crit_total else None
    aux_completeness = round(100 * aux_have / aux_total, 1) if aux_total else None
    if critical_completeness is None:
        tiered = aux_completeness if aux_completeness is not None else 0.0
    elif aux_completeness is None:
        tiered = critical_completeness
    else:
        tiered = round(0.7 * critical_completeness + 0.3 * aux_completeness, 1)
    return {"critical_completeness": critical_completeness,
            "aux_completeness": aux_completeness,
            "tiered_completeness": tiered}

def _data_quality_breakdown(item):
    """数据质量系数：完整度 × 来源可信度 × 估算/冲突折扣，只作用于综合分一次。"""
    factors, q = {}, 1.0
    tc = item.get("tiered_completeness")
    if tc is None:
        tc = item.get("completeness")
    if tc is not None:
        c = min(1.0, max(0.0, float(tc) / 100.0))
        factors["completeness"] = round(c, 3); q *= c
    src = item.get("source_confidence")
    if isinstance(src, (int, float)):
        c = 0.7 + 0.3 * min(1.0, max(0.0, float(src) / 100.0))
        factors["source_confidence"] = round(c, 3); q *= c
    if item.get("estimated_fields"):
        factors["estimated"] = 0.85; q *= 0.85
    conflicts = item.get("source_conflicts") or []
    if conflicts:
        c = 0.85 ** min(len(conflicts), 2)
        factors["source_conflicts"] = round(c, 3); q *= c
    q = max(0.2, min(1.0, q))
    return round(q, 3), factors

def _trust_breakdown(item):
    """工程风险系数：只保留低于性能下限、状态不明、强度校核等工程风险，0.35~1.0。

    数据缺失、完整度、来源可信度、估算值与来源冲突属于数据质量，已在
    _data_quality_breakdown 中一次性计入综合分，这里不再重复扣分。
    """
    factors, t = {}, 1.0
    if item.get("below_threshold"):
        factors["below_threshold"] = 0.7; t *= 0.7
    cond = item.get("condition_status")
    if cond == "未知":
        factors["condition"] = 0.65; t *= 0.65
    elif cond == "混合/需确认":
        factors["condition"] = 0.85; t *= 0.85
    if item.get("material_state_status") == "多状态需确认":
        factors["material_state"] = 0.85; t *= 0.85
    chk = item.get("strength_check") or {}
    if chk:
        status = chk.get("status")
        if status == "不合格":
            factors["strength_check"] = 0.5; t *= 0.5
        elif status == "输入无效":
            factors["strength_check"] = 0.8; t *= 0.8
        elif chk.get("estimated") or status == "估算":
            factors["strength_check"] = 0.88; t *= 0.88
        elif status == "未校核" and chk.get("check_mode") in ("enforce", "reference"):
            factors["strength_check"] = 0.92; t *= 0.92
    t = max(0.35, min(1.0, t))
    return round(t, 3), factors

def _apply_trust(item):
    """写入数据质量系数、工程风险系数与决策分。

    综合分只由性能分 × 数据质量得到；决策分 = 综合分 × 工程风险系数。
    每类风险只在对应层扣一次，推荐等级仅作描述，不再反向修改分数。
    """
    dq, dq_factors = _data_quality_breakdown(item)
    item["data_quality"] = dq
    item["data_quality_factors"] = dq_factors
    item["confidence"] = dq
    if item.get("rank_score") is None:
        base = item.get("performance_score", item.get("score", 0.0))
        item["rank_score"] = round(float(base) * dq, 1)
    trust, factors = _trust_breakdown(item)
    item["trust"] = trust
    item["engineering_risk"] = trust
    item["trust_factors"] = factors
    item["decision_score"] = round(item.get("rank_score", 0.0) * trust, 2)
    return trust

FIELD_MAP = {
    "strength": "tensile_strength_mpa", "hardness": "hardness_hb", "stiffness": "elastic_modulus_gpa",
    "high_temp": "temperature_max_c", "lightweight": "density_g_cm3", "fatigue": "fatigue_strength_mpa",
    "thermal_conductivity": "thermal_conductivity_w_mk", "thermal_expansion": "thermal_expansion_um_mk",
    "conductivity": "electrical_conductivity_iacs", "ductility": "elongation_percent",
    "cost": "price_cny_per_kg",
}
VALUE_FIELDS = [f for f in FIELD_MAP.values() if f != "hardness_hb"] + ["yield_strength_mpa"]
QUANTIFIED_METRICS = set(FIELD_MAP) | DERIVED_METRICS
UNQUANTIFIED_METRICS = [m for m in METRICS if m not in QUANTIFIED_METRICS]
HARD_TOOL_KEYWORDS = ("轴承钢", "模具钢", "工具钢", "高速钢", "热作模具钢", "粉末冶金高速钢")
_HARD_TOOL_GRADE_RE = re.compile(
    r"(?i)(?:^|[^A-Z0-9])(?:D2|DC53|S136|P20|H13|SKD\d*|SKH\d*|SKT\d*|SUJ2|CR12MOV?|NAK80|718H?|8407)(?:$|[^A-Z0-9])"
)

PARAM_SPECS = [
    ("tensile_strength_mpa", "抗拉强度", "MPa"),
    ("yield_strength_mpa", "屈服强度", "MPa"),
    ("elastic_modulus_gpa", "弹性模量", "GPa"),
    ("density_g_cm3", "密度", "g/cm³"),
    ("temperature_max_c", "最高工作温度", "℃"),
    ("hardness", "硬度", ""),
    ("elongation_percent", "延伸率", "%"),
    ("fatigue_strength_mpa", "疲劳强度", "MPa"),
    ("thermal_conductivity_w_mk", "热导率", "W/(m·K)"),
    ("thermal_expansion_um_mk", "热膨胀系数", "µm/(m·K)"),
    ("electrical_conductivity_iacs", "导电率", "%IACS"),
    ("price_cny_per_kg", "参考单价(坯料)", "元/kg"),
]

METRIC_NAMES = {
    "strength":"强度","hardness":"硬度","stiffness":"刚度","stability":"稳定性","fatigue":"疲劳性能",
    "wear":"耐磨性","toughness":"韧性","impact":"抗冲击性能","ductility":"延展性","elasticity":"弹性",
    "corrosion":"耐腐蚀性","lightweight":"轻量化","machinability":"加工性能","weldability":"焊接性能",
    "casting":"铸造性能","forging":"锻造性能","stamping":"冲压性能","heat_treatment":"热处理性能",
    "surface_treatment":"表面处理性能","cost":"成本","maintenance_cost":"维护成本","high_temp":"高温性能",
    "low_temp":"低温性能","conductivity":"导电性能","thermal_conductivity":"导热性能",
    "thermal_expansion":"热膨胀性能","insulation":"绝缘性能","magnetic":"无磁性能",
    "specific_stiffness":"比刚度(E/ρ)","specific_strength":"比强度(σ/ρ)","specific_resilience":"弹性比能指数",
}

CONDITION_ALIASES = {
    "strength": "strength", "强度": "strength", "满足强度": "strength", "必须满足强度": "strength",
    "hardness": "hardness", "硬度": "hardness",
    "stiffness": "stiffness", "刚度": "stiffness",
    "stability": "stability", "稳定性": "stability",
    "fatigue": "fatigue", "疲劳": "fatigue", "疲劳性能": "fatigue",
    "wear": "wear", "耐磨": "wear", "耐磨性": "wear",
    "toughness": "toughness", "韧性": "toughness",
    "impact": "impact", "抗冲击": "impact", "冲击": "impact",
    "ductility": "ductility", "延展": "ductility", "延展性": "ductility", "塑性": "ductility",
    "elasticity": "elasticity", "弹性": "elasticity",
    "corrosion": "corrosion", "耐蚀": "corrosion", "耐腐蚀": "corrosion", "耐腐蚀性": "corrosion",
    "lightweight": "lightweight", "轻量": "lightweight", "轻量化": "lightweight", "低密度": "lightweight",
    "machinability": "machinability", "加工": "machinability", "加工性": "machinability", "加工性能": "machinability",
    "weldability": "weldability", "焊接": "weldability", "焊接性": "weldability", "可焊": "weldability",
    "casting": "casting", "铸造": "casting", "铸造性": "casting",
    "forging": "forging", "锻造": "forging", "锻造性": "forging",
    "stamping": "stamping", "冲压": "stamping", "冲压性": "stamping",
    "heat_treatment": "heat_treatment", "热处理": "heat_treatment", "热处理性": "heat_treatment",
    "surface_treatment": "surface_treatment", "表面处理": "surface_treatment",
    "cost": "cost", "成本": "cost", "价格": "cost", "低价": "cost",
    "maintenance_cost": "maintenance_cost", "维护": "maintenance_cost", "维护成本": "maintenance_cost",
    "high_temp": "high_temp", "高温": "high_temp", "耐高温": "high_temp", "耐热": "high_temp", "高温性能": "high_temp",
    "low_temp": "low_temp", "低温": "low_temp", "耐低温": "low_temp", "低温性能": "low_temp",
    "conductivity": "conductivity", "导电": "conductivity", "导电性": "conductivity", "导电性能": "conductivity",
    "thermal_conductivity": "thermal_conductivity", "导热": "thermal_conductivity", "导热性": "thermal_conductivity", "导热性能": "thermal_conductivity",
    "thermal_expansion": "thermal_expansion", "热膨胀": "thermal_expansion", "低膨胀": "thermal_expansion", "热膨胀性能": "thermal_expansion",
    "insulation": "insulation", "绝缘": "insulation", "绝缘性": "insulation", "绝缘性能": "insulation",
    "magnetic": "magnetic", "无磁": "magnetic", "磁性": "magnetic", "无磁性能": "magnetic",
}

def _canonical_metric(token):
    text = str(token or "").strip()
    if not text:
        return None
    if text in METRICS:
        return text
    lowered = text.lower()
    if lowered in METRICS:
        return lowered
    for key, label in METRIC_NAMES.items():
        if text == label:
            return key
    return CONDITION_ALIASES.get(text) or CONDITION_ALIASES.get(lowered)

def normalize_conditions(raw):
    canon, unknown = [], []
    for item in (raw or []):
        if item is None:
            continue
        text = str(item).strip()
        if not text:
            continue
        key = _canonical_metric(text)
        if key:
            if key not in canon:
                canon.append(key)
        else:
            unknown.append(text)
    return canon, unknown

def _hard_strength_present(vals, strength_basis):
    if strength_basis == "yield":
        return vals.get("yield_strength_mpa") is not None
    return vals.get("tensile_strength_mpa") is not None

def _num(v):
    if isinstance(v, bool): return None
    if isinstance(v, (int, float)): return float(v)
    m = _NUM_RE.search(str(v or ""))
    return float(m.group()) if m else None

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
_NUM_FIND_RE = re.compile(r"\d+(?:\.\d+)?")
_RANGE_SPLIT_RE = re.compile(r"[-~～—–至]\s*\d")

def load_weights(path=WEIGHTS_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))

def load_profiles(path=PROFILES_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))

def get_part_profile(part_type, profiles=None):
    profiles = profiles if profiles is not None else load_profiles()
    families = profiles.get("families", {})
    name = (part_type or "").strip()
    for key, raw in families.items():
        if name and (name == raw.get("name") or name in raw.get("aliases", [])):
            profile = dict(raw)
            profile["_key"] = key
            profile["_process_weights"] = profiles.get("process_weights", {})
            profile["_directions"] = profiles.get("directions", {})
            return profile
    profile = dict(families.get("generic", {}))
    profile["_key"] = "generic"
    profile["_process_weights"] = profiles.get("process_weights", {})
    profile["_directions"] = profiles.get("directions", {})
    return profile

def effective_weights(req, weights, profile=None):
    """零件族默认权重 + 载荷/制造增量 + 用户显式权重。

    显式权重仅对可量化指标生效：0（界面“不考虑”）把该指标连同零件族默认与增量一起归零，
    正档位覆盖对应指标；负数、空值、非数字忽略。权重归零不影响 must_have 硬性条件。
    """
    profile = profile if profile is not None else get_part_profile(req.get("part_type", ""))
    explicit = req.get("weights", {}) or {}
    if profile and not profile.get("generic"):
        result = dict(profile.get("weights", {}))
        for load in req.get("loads", []):
            for k, v in weights.get("loads", {}).get(load, {}).items():
                result[k] = min(5, result.get(k, 0) + v)
        for process in req.get("processes", []):
            for k, v in (profile.get("_process_weights") or {}).get(process, {}).items():
                result[k] = min(5, result.get(k, 0) + v)
    else:
        result = dict(weights["base"])
        result.update(weights.get("part_types", {}).get(req.get("part_type",""), {}))
        for load in req.get("loads", []):
            for k, v in weights.get("loads", {}).get(load, {}).items():
                result[k] = min(5, result.get(k, 0) + v)
    for k, v in explicit.items():
        if k not in QUANTIFIED_METRICS:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        if v is None:
            continue
        try:
            iv = int(v)
        except (TypeError, ValueError):
            continue
        if iv < 0:
            continue
        result[k] = min(5, iv)
    return {k: v for k, v in result.items() if v > 0}

def _interp_table(table, value):
    if value <= table[0][0]:
        return float(table[0][1])
    if value >= table[-1][0]:
        return float(table[-1][1])
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x0 <= value <= x1:
            return y0 + (y1 - y0) * (value - x0) / (x1 - x0)
    return None

_HRC_HB = [(20, 238), (25, 266), (30, 302), (35, 341), (40, 392), (45, 446),
           (50, 513), (55, 595), (60, 697), (65, 832), (70, 1000)]
_HRB_HB = [(60, 115), (70, 130), (80, 150), (90, 180), (95, 210), (100, 240)]

# 近似换算适用条件：仅在范围内换算；超出范围或标尺不可比时保留原始要求并转待核实。
_HARDNESS_SCALE_LABELS = {
    "HB": "HB", "HRC": "HRC", "HRB": "HRB", "HV": "HV", "HRA": "HRA",
    "SHORE_A": "Shore A", "SHORE_D": "Shore D", "SHORE": "Shore",
    "ROCKWELL": "Rockwell", "BARCOL": "Barcol", "LEEB": "里氏",
}
_HARDNESS_SCALE_ALIASES = {
    "HB": "HB", "HBS": "HB", "HBW": "HB", "BRINELL": "HB", "布氏": "HB",
    "HRC": "HRC", "ROCKWELLC": "HRC", "洛氏C": "HRC",
    "HRB": "HRB", "ROCKWELLB": "HRB", "洛氏B": "HRB",
    "HV": "HV", "VICKERS": "HV", "维氏": "HV",
    "HRA": "HRA", "ROCKWELLA": "HRA", "洛氏A": "HRA",
    "SHOREA": "SHORE_A", "SHA": "SHORE_A", "邵氏A": "SHORE_A",
    "SHORED": "SHORE_D", "SHD": "SHORE_D", "邵氏D": "SHORE_D",
    "SHORE": "SHORE", "HS": "SHORE", "邵氏": "SHORE",
    "ROCKWELL": "ROCKWELL", "洛氏": "ROCKWELL",
    "BARCOL": "BARCOL", "巴氏": "BARCOL",
    "LEEB": "LEEB", "HL": "LEEB", "HLD": "LEEB", "里氏": "LEEB",
}

def _normalize_hardness_text(text):
    """把全角数字/运算符归一化，便于解析 ＜、＞、～ 等输入。"""
    out = []
    for ch in str(text or "").strip():
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        elif ch == "\u3000":
            out.append(" ")
        elif ch == "≦":
            out.append("≤")
        elif ch == "≧":
            out.append("≥")
        else:
            out.append(ch)
    return "".join(out)

_HARDNESS_STRIP_RE = re.compile(r"[\s_\-]+")
_HARDNESS_SCALE_ALIASES_COMPACT = {_HARDNESS_STRIP_RE.sub("", k).upper(): v for k, v in _HARDNESS_SCALE_ALIASES.items()}

def _normalize_hardness_scale(scale):
    """硬度标尺归一化；未识别的显式标尺返回大写原文，随后按不可靠换算处理。"""
    raw = _normalize_hardness_text(scale)
    if not raw:
        return ""
    compact = _HARDNESS_STRIP_RE.sub("", raw).upper()
    return _HARDNESS_SCALE_ALIASES_COMPACT.get(compact, compact)

def _hardness_scale_display(scale):
    key = _normalize_hardness_scale(scale) if scale else ""
    if not key:
        return ""
    return _HARDNESS_SCALE_LABELS.get(key, key)

_HARDNESS_SCALE_PATTERNS = [
    (re.compile(r"(?<![A-Z])ROCKWELL\s*C(?![A-Z])", re.I), "HRC"),
    (re.compile(r"(?<![A-Z])ROCKWELL\s*B(?![A-Z])", re.I), "HRB"),
    (re.compile(r"(?<![A-Z])ROCKWELL\s*A(?![A-Z])", re.I), "HRA"),
    (re.compile(r"(?<![A-Z])HRC(?![A-Z])", re.I), "HRC"),
    (re.compile(r"(?<![A-Z])HRB(?![A-Z])", re.I), "HRB"),
    (re.compile(r"(?<![A-Z])(HRA|HRD|HRE|HRF|HRG|HRH|HRK|HR15N|HR30N|HR45N|HR15T|HR30T|HR45T)(?![A-Z])", re.I), None),
    (re.compile(r"(?<![A-Z])ROCKWELL(?![A-Z])", re.I), "ROCKWELL"),
    (re.compile(r"(?<![A-Z])SHORE\s*A(?![A-Z])|(?<![A-Z])SHA(?![A-Z])", re.I), "SHORE_A"),
    (re.compile(r"(?<![A-Z])SHORE\s*D(?![A-Z])|(?<![A-Z])SHD(?![A-Z])", re.I), "SHORE_D"),
    (re.compile(r"(?<![A-Z])SHORE(?![A-Z])|(?<![A-Z])HS(?![A-Z])", re.I), "SHORE"),
    (re.compile(r"(?<![A-Z])BARCOL(?![A-Z])", re.I), "BARCOL"),
    (re.compile(r"(?<![A-Z])VICKERS(?![A-Z])", re.I), "HV"),
    (re.compile(r"(?<![A-Z])HV(?![A-Z])", re.I), "HV"),
    (re.compile(r"(?<![A-Z])BRINELL(?![A-Z])", re.I), "HB"),
    (re.compile(r"(?<![A-Z])(HBS|HBW|HB)(?![A-Z])", re.I), "HB"),
    (re.compile(r"(?<![A-Z])HLD?(?![A-Z])", re.I), "LEEB"),
    (re.compile(r"洛氏\s*C", re.I), "HRC"),
    (re.compile(r"洛氏\s*B", re.I), "HRB"),
    (re.compile(r"洛氏\s*A", re.I), "HRA"),
    (re.compile(r"洛氏"), "ROCKWELL"),
    (re.compile(r"邵氏\s*A"), "SHORE_A"),
    (re.compile(r"邵氏\s*D"), "SHORE_D"),
    (re.compile(r"邵氏"), "SHORE"),
    (re.compile(r"布氏"), "HB"),
    (re.compile(r"维氏"), "HV"),
    (re.compile(r"巴氏"), "BARCOL"),
    (re.compile(r"里氏"), "LEEB"),
]

def _extract_hardness_scale(text):
    """从自由文本中识别硬度标尺（支持无空格的 60HRC/300HV 等写法）；未识别返回空串。"""
    normalized = _normalize_hardness_text(text)
    for pattern, key in _HARDNESS_SCALE_PATTERNS:
        m = pattern.search(normalized)
        if not m:
            continue
        return key if key is not None else m.group(1).upper()
    return ""

def _convert_hardness_to_hb(value, scale):
    """把硬度数值按标尺换算为近似 HB，返回 (hb, status, note)。

    status: native（本身为 HB）、converted（近似换算）、unverifiable（无法可靠换算）。
    """
    try:
        val = float(value)
    except (TypeError, ValueError):
        return None, "unverifiable", "硬度数值无效"
    if isinstance(value, bool) or not math.isfinite(val) or val < 0:
        return None, "unverifiable", "硬度数值必须为有限非负数"
    key = _normalize_hardness_scale(scale)
    label = _hardness_scale_display(key) if key else "HB"
    if key in ("", "HB"):
        return round(val, 1), "native", ""
    if key == "HRC":
        if not 20.0 <= val <= 70.0:
            return None, "unverifiable", f"{label} {val:g} 超出可靠换算范围 20–70 HRC"
        return round(_interp_table(_HRC_HB, val), 1), "converted", "HRC→HB 近似换算（适用 20–70 HRC）"
    if key == "HRB":
        if not 60.0 <= val <= 100.0:
            return None, "unverifiable", f"{label} {val:g} 超出可靠换算范围 60–100 HRB"
        return round(_interp_table(_HRB_HB, val), 1), "converted", "HRB→HB 近似换算（适用 60–100 HRB）"
    if key == "HV":
        if not 100.0 <= val <= 650.0:
            return None, "unverifiable", f"{label} {val:g} 超出可靠换算范围 100–650 HV"
        return round(val * 0.95, 1), "converted", "HV→HB 近似换算（HV×0.95，适用 100–650 HV）"
    if key in ("HRA", "ROCKWELL", "SHORE_A", "SHORE_D", "SHORE", "BARCOL", "LEEB"):
        return None, "unverifiable", f"{label} 暂无可靠 HB 换算"
    return None, "unverifiable", f"无法识别或不支持的硬度标尺 {label}"

def _looks_like_metal(category, identity, density=None, tensile=None):
    if "金属" in (category or ""):
        return True
    if any(k in identity for k in HARD_TOOL_KEYWORDS) or _HARD_TOOL_GRADE_RE.search(identity or ""):
        return True
    return (density or 0) >= 4.5 and (tensile or 0) >= 250

def _is_hard_tool_steel(identity):
    return any(k in (identity or "") for k in HARD_TOOL_KEYWORDS) or bool(_HARD_TOOL_GRADE_RE.search(identity or ""))

def _hardness_to_hb(raw, category="", identity="", density=None, tensile=None):
    """把常见硬度表示换算为近似 HB 值；不可比标尺或超出可靠范围返回 None。"""
    if raw is None or str(raw).strip() == "":
        return None
    text = _normalize_hardness_text(str(raw))
    nums = [float(x) for x in _NUM_FIND_RE.findall(text)]
    if not nums:
        return None
    value = sum(nums[:2]) / 2.0 if len(nums) >= 2 and _RANGE_SPLIT_RE.search(text) else nums[0]
    scale = _extract_hardness_scale(text)
    if scale:
        hb, _status, _note = _convert_hardness_to_hb(value, scale)
        return hb
    if not _looks_like_metal(category, identity, density, tensile):
        return None
    if value <= 70 and _is_hard_tool_steel(identity):
        hb, _status, _note = _convert_hardness_to_hb(value, "HRC")
        return hb
    return round(value, 1)

def _strength_value(vals, profile):
    basis = (profile or {}).get("strength_basis", "tensile")
    if basis == "yield":
        sy = vals.get("yield_strength_mpa")
        if sy is not None and sy > 0:
            return sy, "yield"
        st = vals.get("tensile_strength_mpa")
        return (st / 2.5, "tensile_fallback") if st is not None and st > 0 else (None, None)
    st = vals.get("tensile_strength_mpa")
    return st, ("tensile" if st is not None else None)

def _metric_value(metric, vals, profile):
    if metric in DERIVED_METRICS:
        e = vals.get("elastic_modulus_gpa")
        rho = vals.get("density_g_cm3")
        if metric == "specific_stiffness":
            return e / rho if e is not None and rho and rho > 0 else None
        strength = _strength_value(vals, profile)[0]
        if strength is None or rho is None or rho <= 0:
            return None
        if metric == "specific_strength":
            return strength / rho
        if metric == "specific_resilience":
            return strength * strength / (e * rho) if e and e > 0 else None
        return None
    if metric == "strength":
        return _strength_value(vals, profile)[0]
    if metric in FIELD_MAP:
        return vals.get(FIELD_MAP[metric])
    return None

def _metric_scale(metric, value):
    """归一化前对跨量级指标做变换（成本用 log10）。"""
    if value is None:
        return None
    if metric in LOG_METRICS:
        return math.log10(value) if value > 0 else None
    return value

_TARGET_SCORE_CACHE = {}

def _target_score(metric, scaled_value):
    """按稳定工程目标区间打分；仅对未配置区间的指标回退到候选池。"""
    if scaled_value is None:
        return None
    key = (metric, scaled_value)
    cache = _TARGET_SCORE_CACHE
    if key in cache:
        return cache[key]
    if len(cache) > 200000:
        cache.clear()
    target = ENGINEERING_TARGETS.get(metric)
    if target is None:
        cache[key] = None
        return None
    lo_raw, hi_raw, direction = target
    lo = _metric_scale(metric, lo_raw)
    hi = _metric_scale(metric, hi_raw)
    if lo is None or hi is None or scaled_value is None:
        cache[key] = None
        return None
    s = 50.0 if hi == lo else (scaled_value - lo) / (hi - lo) * 100.0
    if direction == "min":
        s = 100.0 - s
    result = max(0.0, min(100.0, s))
    cache[key] = result
    return result

def _screen_ok(op, value, target):
    if value is None or target is None:
        return True
    if op == ">=": return value >= target
    if op == ">": return value > target
    if op == "<=": return value <= target
    if op == "<": return value < target
    if op == "==": return value == target
    return True

def _hardness_identity(material):
    return f"{material.get('name') or ''} {material.get('grade') or ''}"

_PARAM_LABELS = {
    "tensile_strength_mpa": "抗拉强度", "yield_strength_mpa": "屈服强度",
    "elastic_modulus_gpa": "弹性模量", "density_g_cm3": "密度", "temperature_max_c": "最高工作温度",
    "hardness_hb": "硬度(近似HB)", "elongation_percent": "延伸率", "fatigue_strength_mpa": "疲劳强度",
    "thermal_conductivity_w_mk": "热导率", "thermal_expansion_um_mk": "热膨胀系数",
    "electrical_conductivity_iacs": "导电率", "price_cny_per_kg": "参考单价",
}
_PARAM_UNITS = {
    "tensile_strength_mpa": "MPa", "yield_strength_mpa": "MPa", "elastic_modulus_gpa": "GPa",
    "density_g_cm3": "g/cm³", "temperature_max_c": "℃", "hardness_hb": "HB", "elongation_percent": "%",
    "fatigue_strength_mpa": "MPa", "thermal_conductivity_w_mk": "W/(m·K)",
    "thermal_expansion_um_mk": "µm/(m·K)", "electrical_conductivity_iacs": "%IACS", "price_cny_per_kg": "元/kg",
}
_CONF_RANK = {"high": 3, "medium": 2, "low": 1}
_CONF_LABEL = {3: "高", 2: "中", 1: "低"}
_ACCEPTED_PARAM_KEYS = set(VALUE_FIELDS) | {"hardness_brinell", "hardness_hb", "hardness"}

def _raw_record(m):
    raw = {}
    for f in VALUE_FIELDS:
        v = _num(m.get(f))
        if v is not None:
            raw[f] = v
    hb = _hardness_to_hb(m.get("hardness"), m.get("category") or "", _hardness_identity(m),
                         raw.get("density_g_cm3"), raw.get("tensile_strength_mpa"))
    if hb is not None:
        raw["hardness_hb"] = hb
    return raw

def _param_meta(value, unit, origin, source_name="", source_url="", source_type="", confidence="medium",
                condition="", raw_text=""):
    rank = _CONF_RANK.get(str(confidence or "medium").lower(), 2)
    return {
        "value": value, "unit": unit, "origin": origin,
        "source_name": source_name or ("材料表" if origin == "material_table" else ""),
        "source_url": source_url or "", "source_type": source_type or origin,
        "confidence": str(confidence or "medium").lower(),
        "confidence_label": _CONF_LABEL.get(rank, "中"),
        "condition": condition or "", "raw_text": raw_text or "",
    }

def _load_source_aux(conn):
    """读取已采纳参数与材料状态（parameter_states 两表）。

    返回 (accepted, conflicts, states_by_mid)。每次调用都直接查询数据库，
    保证数据库被外部工具（导入/清理）修改后下一次推荐立即生效。
    """
    if conn is None:
        return {}, {}, {}
    try:
        rows = conn.execute(
            "select id, material_id, parameter_key, normalized_value, normalized_unit, original_unit, "
            "source_name, source_url, source_type, material_condition, confidence, original_value "
            "from parameter_sources where status='accepted' order by id"
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    try:
        srows = conn.execute(
            "select material_id, grade, heat_treatment, supply_state, size_state, condition_text, is_default "
            "from material_states order by material_id, is_default desc, id"
        ).fetchall()
    except sqlite3.OperationalError:
        srows = []
    accepted = {}
    conflicts = {}
    states_by_mid = {}
    for row in srows:
        states_by_mid.setdefault(row[0], []).append({
            "grade": row[1], "heat_treatment": row[2], "supply_state": row[3],
            "size_state": row[4], "condition_text": row[5], "is_default": bool(row[6]),
            "recorded": True,
        })
    for row in rows:
        pid, mid, key_ = row[0], row[1], row[2]
        if key_ not in _ACCEPTED_PARAM_KEYS:
            continue
        rec = {
            "id": pid, "key": key_, "value": row[3], "unit": row[4] or row[5] or "",
            "source_name": row[6] or "", "source_url": row[7] or "", "source_type": row[8] or "",
            "condition": row[9] or "", "confidence": (row[10] or "medium").lower(),
            "original_value": row[11] if row[11] is not None else row[3],
        }
        existing = accepted.setdefault(mid, {}).setdefault(key_, [])
        existing.append(rec)
    for mid, keymap in accepted.items():
        for key_, recs in keymap.items():
            best = max(recs, key=lambda r: (_CONF_RANK.get(r["confidence"], 2), r["id"]))
            if len(recs) > 1:
                distinct = {round(_num(r["value"]) or 0.0, 6) for r in recs}
                if len(distinct) > 1:
                    conflicts.setdefault(mid, []).append({
                        "field": key_,
                        "values": [r["value"] for r in recs],
                        "sources": [r["source_name"] for r in recs],
                    })
            keymap[key_] = [best]
    return accepted, conflicts, states_by_mid

def _source_model(materials, conn=None):
    """统一参数读取：材料表原始字段 + 已采纳的参数级来源，返回逐项取值与来源元数据。

    返回值列表与输入材料一一对应；每条记录包含 values/meta/source_overrides/source_conflicts/
    conditions/condition_status/source_confidence/source_confidence_label/sources。
    """
    accepted, conflicts, states_by_mid = _load_source_aux(conn)
    records = []
    for m in materials:
        if isinstance(m.get("_resolution"), dict) and m["_resolution"].get("values") is not None:
            records.append(m["_resolution"])
            continue
        raw_values = _raw_record(m)
        values = dict(raw_values)
        cleared = set()
        meta = {}
        for f in VALUE_FIELDS:
            if f in raw_values:
                meta[f] = _param_meta(raw_values[f], _PARAM_UNITS.get(f, ""), "material_table",
                                      m.get("source") or "材料表", confidence="medium")
            elif m.get(f) not in (None, ""):
                raw_v = _num(m.get(f))
                if raw_v is None:
                    cleared.add(f)
        if "hardness_hb" in raw_values:
            meta["hardness_hb"] = _param_meta(raw_values["hardness_hb"], "HB(近似)", "material_table",
                                              f"材料表硬度：{m.get('hardness')}", confidence="medium")
        amap = accepted.get(m.get("id"), {})
        for f in VALUE_FIELDS:
            if f not in amap:
                continue
            rec = amap[f][0]
            v = _num(rec["value"])
            if v is None:
                values.pop(f, None)
                meta.pop(f, None)
                cleared.add(f)
                continue
            values[f] = v
            meta[f] = _param_meta(v, rec["unit"] or _PARAM_UNITS.get(f, ""), "parameter_source",
                                  rec["source_name"], rec["source_url"], rec["source_type"],
                                  rec["confidence"], rec["condition"], str(rec["original_value"] or ""))
        hardness_keys = [k for k in ("hardness_brinell", "hardness_hb", "hardness") if k in amap]
        if hardness_keys:
            hb = None
            chosen = None
            for hk in hardness_keys:
                rec = amap[hk][0]
                rawtxt = f"{rec['value']} {rec['unit'] or ''}".strip()
                hb = _hardness_to_hb(rawtxt, m.get("category") or "", _hardness_identity(m),
                                     values.get("density_g_cm3"), values.get("tensile_strength_mpa"))
                if hb is not None:
                    chosen = rec
                    break
            if hb is None:
                values.pop("hardness_hb", None)
                meta.pop("hardness_hb", None)
                cleared.add("hardness_hb")
            else:
                values["hardness_hb"] = hb
                rawtxt = f"{chosen['value']} {chosen['unit'] or ''}".strip()
                meta["hardness_hb"] = _param_meta(hb, "HB(近似)", "parameter_source",
                                                  chosen["source_name"], chosen["source_url"], chosen["source_type"],
                                                  chosen["confidence"], chosen["condition"], rawtxt)
        overrides = []
        for f, mrec in meta.items():
            if mrec.get("origin") != "parameter_source":
                continue
            raw_v = raw_values.get(f)
            if raw_v is None:
                continue
            tol = 0.5 if f == "hardness_hb" else max(1e-6, abs(raw_v) * 1e-4)
            if abs(raw_v - mrec["value"]) > tol:
                overrides.append({
                    "field": f, "label": _PARAM_LABELS.get(f, f),
                    "material_table_value": raw_v, "accepted_value": mrec["value"],
                    "unit": mrec.get("unit") or _PARAM_UNITS.get(f, ""),
                    "source_name": mrec.get("source_name", ""),
                })
        conditions = []
        for f, mrec in meta.items():
            if f == "price_cny_per_kg" or mrec.get("origin") != "parameter_source":
                continue
            cond = str(mrec.get("condition") or "").strip()
            if cond and cond not in conditions:
                conditions.append(cond)
        if not conditions:
            condition_status = "未记录"
        elif any(c.lower() in ("condition_unknown", "unknown", "未知") for c in conditions):
            condition_status = "未知"
        elif len(conditions) > 1:
            condition_status = "混合/需确认"
        else:
            condition_status = conditions[0]
        ranks = [_CONF_RANK.get(str(mrec.get("confidence") or "medium").lower(), 2) for mrec in meta.values()]
        source_score = round(sum(ranks) / len(ranks) / 3 * 100) if ranks else 0
        source_label = "高" if source_score >= 80 else ("中" if source_score >= 50 else "低")
        sources = []
        seen_src = set()
        for f, mrec in meta.items():
            key = (mrec.get("source_name", ""), mrec.get("source_url", ""), mrec.get("origin", ""),
                   mrec.get("confidence_label", ""))
            if key in seen_src:
                continue
            seen_src.add(key)
            sources.append({
                "field": _PARAM_LABELS.get(f, f), "fields": [_PARAM_LABELS.get(f, f)],
                "source_name": mrec.get("source_name", ""), "source_url": mrec.get("source_url", ""),
                "origin": mrec.get("origin", ""), "confidence": mrec.get("confidence_label", ""),
                "condition": mrec.get("condition", ""),
            })
        state_records = list(states_by_mid.get(m.get("id"), []))
        if not state_records:
            state_records = [{
                "grade": m.get("grade"), "heat_treatment": m.get("heat_treatment"),
                "supply_state": None, "size_state": None, "condition_text": None,
                "is_default": True, "recorded": False,
            }]
        if len(state_records) > 1:
            state_status = "多状态需确认"
        elif any(state_records[0].get(k) for k in ("condition_text", "heat_treatment", "supply_state", "size_state")):
            state_status = "已记录"
        else:
            state_status = "未记录"
        records.append({
            "values": values, "meta": meta, "cleared": sorted(cleared),
            "source_overrides": overrides, "source_conflicts": conflicts.get(m.get("id"), []),
            "conditions": conditions, "condition_status": condition_status,
            "source_confidence": source_score, "source_confidence_label": source_label,
            "sources": sources,
            "material_states": state_records, "material_state_status": state_status,
        })
    return records

def _material_view(m, rec):
    out = dict(m)
    for f in VALUE_FIELDS:
        out[f] = rec["values"].get(f)
    out["hardness_hb"] = rec["values"].get("hardness_hb")
    out["_resolution"] = rec
    return out

def _source_values(materials, conn=None):
    """以材料表字段为基础，用已采纳的参数级来源覆盖（若有）。"""
    return {i: rec["values"] for i, rec in enumerate(_source_model(materials, conn))}

AUTO_HARD_CONDITIONS = {"high_temp", "lightweight", "strength", "hardness"}
_HARDNESS_UNIT_RE = re.compile(
    r"(?i)(?<![A-Z])(?:HRA|HRB|HRC|HRD|HRE|HRF|HRG|HRH|HRK|HR15N|HR30N|HR45N|HR15T|HR30T|HR45T|"
    r"HBS|HBW|HB|HV|HS|HLD?|ROCKWELL\s*[A-Z]?|SHORE\s*[AD]?|VICKERS|BRINELL|BARCOL)(?![A-Z])"
    r"|洛氏\s*[ABC]?|布氏|维氏|邵氏\s*[AD]?|巴氏|里氏")
_HARDNESS_HINT_RE = re.compile(
    r"硬度|hardness|HRC|HRB|HRA|HV|HBS|HBW|HB|BRINELL|SHORE|BARCOL|洛氏|布氏|维氏|邵氏|巴氏|里氏", re.I)

_HARDNESS_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:[A-Za-z]+|洛氏\s*[ABC]?|布氏|维氏|邵氏\s*[AD]?|巴氏|里氏)?\s*"
    r"(?:-|~|—|–|至|到)\s*(\d+(?:\.\d+)?)")
_HARDNESS_MIN_RE = re.compile(
    r"(>=|≥|不低于|最低|至少|大于等于|不小于|(?<!不)大于|(?<!不)>)\s*(\d+(?:\.\d+)?)")
_HARDNESS_MAX_RE = re.compile(
    r"(<=|≤|不超过|不高于|最高|至多|小于等于|不大于|(?<!不)小于|(?<!不)<)\s*(\d+(?:\.\d+)?)")
_HARDNESS_MIN_SUFFIX_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:[A-Za-z]+|洛氏\s*[ABC]?|布氏|维氏|邵氏\s*[AD]?|巴氏|里氏)?\s*(?:及以上|以上)")
_HARDNESS_MAX_SUFFIX_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:[A-Za-z]+|洛氏\s*[ABC]?|布氏|维氏|邵氏\s*[AD]?|巴氏|里氏)?\s*(?:及以下|以下|以内)")

def _finite_number(v):
    if isinstance(v, bool) or v is None or (isinstance(v, str) and v.strip() == ""):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None

# ---------------------------------------------------------------------------
# 材料经济性评价：统一单位 体积 cm³、密度 g/cm³、质量 kg、参考单价 元/kg、成本 元/件
#   材料成本 = 零件体积 × 材料密度 × 材料单价 ÷ 毛坯利用率
# 采购难度、使用寿命/维护成本以及未提供依据的工序成本一律只列参考，不赋值、不计入合计。
# ---------------------------------------------------------------------------

ECONOMY_PROCESS_FIELDS = (
    ("machining_cost_cny", "机加工成本"),
    ("heat_treatment_cost_cny", "热处理成本"),
    ("surface_treatment_cost_cny", "表面处理成本"),
)
# 库内没有可靠数据、不得随意赋值的经济性参考项
ECONOMY_REFERENCE_ITEMS = ("材料采购难度", "使用寿命与维护成本")

# 多目标推荐（补充视角）：在满足硬性条件的候选内给出不同优势方向，不改变决策分排序。
MULTI_OBJECTIVE_CATEGORIES = (
    ("balanced", "综合推荐", "性能、成本与数据可信度综合均衡"),
    ("economic", "经济型推荐", "满足硬性条件且预计成本较低（优先关键数据齐全）"),
    ("high_performance", "高性能推荐", "关键性能指标得分较高、关键数据较齐全"),
    ("lightweight", "轻量化推荐", "满足设计要求且等体积/单件质量更轻（优先关键数据齐全）"),
    ("high_confidence", "高可信度推荐", "关键数据完整、无估算/来源冲突、材料条件与状态清晰"),
)
MULTI_OBJECTIVE_CATEGORY_LIMIT = 3
MULTI_OBJECTIVE_PARETO_LIMIT = 20


def economics_inputs(requirements):
    """解析并校验经济性输入，统一换算为内部单位（cm³ / kg / 0–1 利用率 / 元每件）。"""
    req = requirements or {}

    def take(key, label):
        raw = req.get(key)
        if raw in (None, ""):
            return None
        value = _finite_number(raw)
        if value is None:
            raise ValueError(f"{label}必须为有限数字")
        return value

    volume_mm3 = take("part_volume_mm3", "零件体积(mm³)")
    volume_cm3 = take("part_volume_cm3", "零件体积(cm³)")
    if volume_mm3 is not None and volume_mm3 <= 0:
        raise ValueError("零件体积必须大于 0")
    if volume_cm3 is not None and volume_cm3 <= 0:
        raise ValueError("零件体积必须大于 0")
    if volume_mm3 is not None and volume_cm3 is not None:
        if abs(volume_mm3 / 1000.0 - volume_cm3) > max(1e-9, abs(volume_cm3) * 1e-6):
            raise ValueError("零件体积的 mm³ 与 cm³ 输入不一致")
    if volume_cm3 is None and volume_mm3 is not None:
        volume_cm3 = volume_mm3 / 1000.0

    mass_kg = take("part_mass_kg", "零件质量(kg)")
    mass_g = take("part_mass_g", "零件质量(g)")
    if mass_kg is not None and mass_kg <= 0:
        raise ValueError("零件质量必须大于 0")
    if mass_g is not None:
        if mass_g <= 0:
            raise ValueError("零件质量必须大于 0")
        if mass_kg is not None and abs(mass_g / 1000.0 - mass_kg) > max(1e-9, abs(mass_kg) * 1e-6):
            raise ValueError("零件质量的 g 与 kg 输入不一致")
        if mass_kg is None:
            mass_kg = mass_g / 1000.0

    utilization = take("material_utilization", "毛坯利用率")
    utilization_assumed = utilization is None
    if utilization is not None and not 0 < utilization <= 1:
        raise ValueError("毛坯利用率需大于 0 且不超过 100%")

    process_costs = {}
    for key, label in ECONOMY_PROCESS_FIELDS:
        value = take(key, label)
        if value is not None:
            if value < 0:
                raise ValueError(f"{label}不能为负数")
            process_costs[key] = value

    enabled = volume_cm3 is not None or mass_kg is not None
    notes = []
    if not enabled:
        notes.append("未填写零件体积或零件质量：不计算单件材料成本")
    if utilization is None:
        utilization = 1.0
        if enabled:
            notes.append("未填写毛坯利用率：按 100%（净重）计，实际毛坯成本会更高")
    return {
        "enabled": enabled,
        "volume_cm3": volume_cm3,
        "mass_kg": mass_kg,
        "utilization": utilization,
        "utilization_assumed": utilization_assumed,
        "process_costs": process_costs,
        "process_cost_cny": round(sum(process_costs.values()), 2) if process_costs else None,
        "notes": notes,
    }


def material_economics(values, inputs=None):
    """估算单件经济性；缺密度/单价/体积依据时如实标注，不臆造数值。"""
    if not (isinstance(inputs, dict) and "volume_cm3" in inputs):
        inputs = economics_inputs(inputs or {})
    vals = values or {}
    density = _num(vals.get("density_g_cm3"))
    price = _num(vals.get("price_cny_per_kg"))
    out = {
        "status": "", "volume_cm3": inputs.get("volume_cm3"), "mass_kg": inputs.get("mass_kg"),
        "density_g_cm3": density, "price_cny_per_kg": price,
        "utilization": inputs.get("utilization"), "utilization_assumed": bool(inputs.get("utilization_assumed")),
        "net_mass_kg": None, "net_mass_g": None, "blank_mass_kg": None, "blank_mass_g": None,
        "mass_source": "", "material_cost_cny": None,
        "process_costs": dict(inputs.get("process_costs") or {}),
        "process_cost_cny": inputs.get("process_cost_cny"), "total_cost_cny": None,
        "cost_basis": "", "missing": [], "notes": list(inputs.get("notes") or []),
        "reference_items": list(ECONOMY_REFERENCE_ITEMS),
    }
    if not inputs.get("enabled"):
        out["status"] = "not_enabled"
        return out

    net_kg = None
    if out["mass_kg"] is not None:
        net_kg = out["mass_kg"]
        out["mass_source"] = "输入零件质量"
        if out["volume_cm3"] is not None and density is not None:
            calc = out["volume_cm3"] * density / 1000.0
            if calc > 0 and abs(calc - net_kg) / max(calc, net_kg) > 0.01:
                out["notes"].append(
                    f"体积×密度约 {calc:.4g} kg 与输入质量 {net_kg:.4g} kg 相差超过 1%，按输入质量计")
    elif out["volume_cm3"] is not None and density is not None:
        net_kg = out["volume_cm3"] * density / 1000.0
        out["mass_source"] = "零件体积×材料密度"

    util = out["utilization"] or 1.0
    if net_kg is not None:
        out["net_mass_kg"] = round(net_kg, 4)
        out["net_mass_g"] = round(net_kg * 1000.0, 1)
        out["blank_mass_kg"] = round(net_kg / util, 4)
        out["blank_mass_g"] = round(net_kg / util * 1000.0, 1)

    missing = []
    if net_kg is None:
        if out["volume_cm3"] is None and out["mass_kg"] is None:
            missing.append("零件体积/质量")
        if density is None:
            missing.append("材料密度(g/cm³)")
    if price is None:
        missing.append("参考单价(元/kg)")
    if missing:
        out["status"] = "missing_data"
        out["missing"] = missing
        out["notes"].append("缺少 " + "、".join(missing) + "，未估算单件材料成本（不臆造数值）")
        return out

    blank_kg = net_kg / util
    material_cost = blank_kg * price
    out["material_cost_cny"] = round(material_cost, 2)
    out["status"] = "estimated"
    if out["process_cost_cny"]:
        out["total_cost_cny"] = round(material_cost + out["process_cost_cny"], 2)
        out["cost_basis"] = "材料成本+输入工序成本"
        out["notes"].append("工序成本为本次输入的 元/件 值（非库内材料数据），已计入估算合计")
    else:
        out["total_cost_cny"] = out["material_cost_cny"]
        out["cost_basis"] = "仅材料成本"
        out["notes"].append("未提供机加工/热处理/表面处理成本依据，合计仅含材料成本（不估算工序成本）")
    return out


def attach_economics(items, inputs=None):
    """为结果条目（ranked/pending/rejected）附加 economics 字段；未启用时原样返回。"""
    if not (isinstance(inputs, dict) and "volume_cm3" in inputs):
        inputs = economics_inputs(inputs or {})
    if not inputs.get("enabled"):
        return items
    for item in items or []:
        view = item.get("material") or {}
        vals = item.get("resolved_values") or (view.get("_resolution") or {}).get("values") or view
        item["economics"] = material_economics(vals, inputs)
    return items


def economics_ranking(results):
    """按单件材料成本升序整理经济性对比；算不出成本的排在后面并说明缺什么。"""
    priced, unpriced = [], []
    for item in results or []:
        m = item.get("material") or {}
        eco = item.get("economics") or {}
        row = {"name": m.get("name", ""), "grade": m.get("grade") or "",
               "net_mass_kg": eco.get("net_mass_kg"), "blank_mass_kg": eco.get("blank_mass_kg"),
               "density_g_cm3": eco.get("density_g_cm3"), "price_cny_per_kg": eco.get("price_cny_per_kg"),
               "material_cost_cny": eco.get("material_cost_cny"), "total_cost_cny": eco.get("total_cost_cny"),
               "status": eco.get("status") or "not_computed", "missing": eco.get("missing") or []}
        (priced if row["material_cost_cny"] is not None else unpriced).append(row)
    priced.sort(key=lambda x: (x["material_cost_cny"], x["name"]))
    for pos, row in enumerate(priced, 1):
        row["cost_rank"] = pos
    summary = None
    if len(priced) >= 2:
        lo, hi = priced[0], priced[-1]
        diff = None
        if lo["material_cost_cny"]:
            diff = round((hi["material_cost_cny"] - lo["material_cost_cny"]) / lo["material_cost_cny"] * 100.0, 1)
        summary = {"cheapest": lo["name"], "cheapest_cost": lo["material_cost_cny"],
                   "most_expensive": hi["name"], "most_expensive_cost": hi["material_cost_cny"],
                   "diff_pct": diff}
    return {"priced": priced, "unpriced": unpriced, "summary": summary}


def economics_request_text(req):
    """经济性输入的原始描述（报告“选型条件”）；输入非法时返回空串，不阻断导出。"""
    try:
        inputs = economics_inputs(req or {})
    except ValueError:
        return ""
    bits = []
    if inputs.get("volume_cm3") is not None:
        bits.append(f"零件体积 {inputs['volume_cm3']:g} cm³")
    if inputs.get("mass_kg") is not None:
        bits.append(f"零件质量 {inputs['mass_kg']:g} kg")
    if not inputs.get("utilization_assumed"):
        bits.append(f"毛坯利用率 {inputs['utilization'] * 100:g}%")
    for key, label in ECONOMY_PROCESS_FIELDS:
        value = (inputs.get("process_costs") or {}).get(key)
        if value is not None:
            bits.append(f"{label} {value:g} 元/件")
    return "；".join(bits)


def economics_detail_lines(economics):
    """单条材料的经济性明细文本行（详情窗口/报告说明）。"""
    if not economics:
        return []
    lines = []
    if economics.get("net_mass_kg") is not None:
        gram = f"（{economics['net_mass_g']:g} g）" if economics.get("net_mass_g") is not None else ""
        src = f"，来源：{economics['mass_source']}" if economics.get("mass_source") else ""
        lines.append(f"净质量 {economics['net_mass_kg']:g} kg{gram}{src}")
    if economics.get("blank_mass_kg") is not None:
        util = f"{(economics.get('utilization') or 1) * 100:g}%"
        if economics.get("utilization_assumed"):
            util += "（未填写，按 100% 计）"
        lines.append(f"毛坯质量 {economics['blank_mass_kg']:g} kg（利用率 {util}）")
    if economics.get("material_cost_cny") is not None:
        bits = [f"密度 {economics['density_g_cm3']:g} g/cm³" if economics.get("density_g_cm3") is not None else None,
                f"单价 {economics['price_cny_per_kg']:g} 元/kg" if economics.get("price_cny_per_kg") is not None else None]
        detail = "（" + " × ".join(b for b in bits if b) + "）" if bits else ""
        lines.append(f"单件材料成本 {economics['material_cost_cny']:g} 元/件{detail}")
    if economics.get("process_cost_cny"):
        bits = [f"{label} {value:g}" for key, label in ECONOMY_PROCESS_FIELDS
                for value in [(economics.get("process_costs") or {}).get(key)] if value is not None]
        if bits:
            total = economics.get("total_cost_cny")
            lines.append("工序成本输入：" + "、".join(bits) + " 元/件"
                         + (f" → 估算合计 {total:g} 元/件" if total is not None else ""))
    elif economics.get("cost_basis"):
        lines.append(f"成本口径：{economics['cost_basis']}")
    for note in economics.get("notes") or []:
        lines.append("经济性提示：" + note)
    if economics.get("reference_items"):
        lines.append("未赋值参考项：" + "、".join(economics["reference_items"]) + "（库内无可靠数据，不估算）")
    return lines


def economics_lines(results, req=None):
    """材料经济性评价文本（桌面窗口/日志）：含输入、假设、对比与未赋值参考项。"""
    inputs = economics_inputs(req or {})
    if not inputs.get("enabled"):
        return ["未填写零件体积或零件质量，未计算单件材料成本。",
                "公式：材料成本 = 零件体积 × 材料密度 × 材料单价 ÷ 毛坯利用率"
                "（统一单位 cm³ · g/cm³ · 元/kg → 元/件）。",
                "材料采购难度、使用寿命与维护成本在库内没有可靠数据，仅列为参考项，不参与合计与排序。"]
    head = []
    if inputs.get("volume_cm3") is not None:
        head.append(f"零件体积 {inputs['volume_cm3']:g} cm³")
    if inputs.get("mass_kg") is not None:
        head.append(f"零件质量 {inputs['mass_kg']:g} kg")
    util_txt = f"毛坯利用率 {inputs['utilization'] * 100:g}%"
    if inputs.get("utilization_assumed"):
        util_txt += "（未填写，按 100% 计）"
    head.append(util_txt)
    lines = ["输入：" + "；".join(head)]
    costs = [f"{label} {inputs['process_costs'][key]:g} 元/件"
             for key, label in ECONOMY_PROCESS_FIELDS
             if (inputs.get("process_costs") or {}).get(key) is not None]
    lines.append("工序成本输入（用户提供）：" + "；".join(costs) if costs
                 else "工序成本：未提供机加工/热处理/表面处理成本依据 → 合计只含材料成本")
    ranking = economics_ranking(results)
    priced, unpriced = ranking["priced"], ranking["unpriced"]
    for row in priced[:120]:
        extra = ""
        total = row.get("total_cost_cny")
        if total is not None and abs(total - row["material_cost_cny"]) > 1e-9:
            extra = f"，估算合计 {total:g} 元/件"
        lines.append(f"· {row['name']}（{row['grade'] or '牌号未记录'}）：净质量 {row['net_mass_kg']:g} kg，"
                     f"毛坯 {row['blank_mass_kg']:g} kg，材料成本 {row['material_cost_cny']:g} 元/件{extra}")
    if len(priced) > 120:
        lines.append(f"…（成本可算共 {len(priced)} 种，仅显示前 120 种；完整对比请导出 CSV）")
    for row in unpriced[:60]:
        why = "缺少 " + "、".join(row["missing"]) if row["missing"] else "缺少数值依据"
        lines.append(f"· {row['name']}（{row['grade'] or '牌号未记录'}）：{why} → 未计算单件成本（不臆造数值）")
    if len(unpriced) > 60:
        lines.append(f"…（缺数据共 {len(unpriced)} 种，仅显示前 60 种）")
    s = ranking.get("summary")
    if s:
        spread = f"，相差 {s['diff_pct']:g}%" if s.get("diff_pct") is not None else ""
        lines.append(f"经济性对比：最低 {s['cheapest']}（{s['cheapest_cost']:g} 元/件）～ "
                     f"最高 {s['most_expensive']}（{s['most_expensive_cost']:g} 元/件）{spread}")
    lines.append("未赋值参考项：" + "、".join(ECONOMY_REFERENCE_ITEMS)
                 + "（需询价、供应链确认与寿命/维护评估后补充，不参与合计与排序）")
    lines.append("说明：单件成本用于经济性对比与询价基础，不改变评分排序"
                 "（排序仍为性能分 × 数据质量系数 × 工程风险系数）。")
    return lines

def _hardness_bound_to_hb(num, unit):
    """兼容旧调用：返回换算后的 HB；无法可靠换算返回 None。"""
    hb, _status, _note = _convert_hardness_to_hb(num, unit)
    return hb

def _parse_hardness_token(text, default_scale=""):
    """解析单个硬度文本条件，返回原始值/换算 HB/不可靠换算说明（保留原文）。"""
    raw = str(text or "").strip()
    norm = _normalize_hardness_text(raw)
    explicit_scale = _extract_hardness_scale(norm)
    scale = explicit_scale or (_normalize_hardness_scale(default_scale) if default_scale else "")
    lo_value = hi_value = None
    lo_strict = hi_strict = False
    m_range = _HARDNESS_RANGE_RE.search(norm)
    if m_range:
        lo_value = float(m_range.group(1))
        hi_value = float(m_range.group(2))
    else:
        m_min = _HARDNESS_MIN_RE.search(norm)
        m_max = _HARDNESS_MAX_RE.search(norm)
        if m_min:
            lo_value = float(m_min.group(2))
            lo_strict = m_min.group(1) in (">", "大于")
        if m_max:
            hi_value = float(m_max.group(2))
            hi_strict = m_max.group(1) in ("<", "小于")
        if lo_value is None:
            m_suf = _HARDNESS_MIN_SUFFIX_RE.search(norm)
            if m_suf:
                lo_value = float(m_suf.group(1))
        if hi_value is None:
            m_suf = _HARDNESS_MAX_SUFFIX_RE.search(norm)
            if m_suf:
                hi_value = float(m_suf.group(1))
        if lo_value is None and hi_value is None:
            m_num = re.search(r"\d+(?:\.\d+)?", norm)
            if m_num:
                lo_value = float(m_num.group())
    lo_hb = hi_hb = None
    notes, unverifiable = [], []

    def _bound(value):
        hb, status, note = _convert_hardness_to_hb(value, scale)
        if status == "unverifiable":
            msg = (f"硬度要求「{raw}」无法可靠换算为 HB（{note}）；"
                   f"已保留原始硬度要求，需人工核实")
            if msg not in unverifiable:
                unverifiable.append(msg)
            return None
        if note and note not in notes:
            notes.append(note)
        return hb

    if lo_value is not None:
        lo_hb = _bound(lo_value)
    if hi_value is not None:
        hi_hb = _bound(hi_value)
    if lo_hb is not None and hi_hb is not None and lo_hb > hi_hb:
        lo_hb, hi_hb = hi_hb, lo_hb
        lo_value, hi_value = hi_value, lo_value
        lo_strict, hi_strict = hi_strict, lo_strict
    if unverifiable and lo_hb is None and hi_hb is None:
        status = "unverifiable"
    elif unverifiable:
        status = "partial"
    elif notes:
        status = "converted"
    else:
        status = "native"
    return {
        "raw": raw, "scale": scale, "lo_value": lo_value, "hi_value": hi_value,
        "lo_hb": lo_hb, "hi_hb": hi_hb,
        "lo_strict": bool(lo_strict) if lo_hb is not None else False,
        "hi_strict": bool(hi_strict) if hi_hb is not None else False,
        "status": status, "notes": notes, "unverifiable": unverifiable,
    }

def _parse_hardness_text(text):
    """解析文本硬度条件为 HB 上下限：支持 >=/≤/范围以及 HRC/HV/HB 单位。

    无法可靠换算的一侧返回 None（由 analyze_requirements 记录原始要求并转待核实）。
    """
    parsed = _parse_hardness_token(text)
    return parsed["lo_hb"], parsed["hi_hb"]

def analyze_requirements(requirements):
    """解析硬性条件：标准化条件、硬度范围并保留原始硬度要求，列出暂不支持的自动筛选条件。

    硬度支持结构化输入（hardness_scale + hardness_min/hardness_max）和 must_have 文本；
    仅在可靠适用范围内近似换算为 HB，超出范围或标尺不可比时保留原始要求并交 hard_filter
    转入待核实，不按裸数字当作 HB。经济性输入（零件体积/质量、毛坯利用率、工序成本）在此统一
    校验并换算为标准单位，供 recommend 估算单件成本。
    """
    requirements = requirements or {}
    raw_items = requirements.get("must_have", []) or []
    if isinstance(raw_items, str):
        raw_items = [raw_items]
    plain, hardness_tokens = [], []
    for item in raw_items:
        text = str(item or "").strip()
        if not text:
            continue
        if _HARDNESS_HINT_RE.search(text) and re.search(r"\d", text):
            hardness_tokens.append(text)
        else:
            plain.append(text)
    required, unknown = normalize_conditions(plain)

    raw_scale = requirements.get("hardness_scale")
    raw_scale_text = str(raw_scale).strip() if raw_scale not in (None, "") else ""
    explicit_scale = _normalize_hardness_scale(raw_scale_text) if raw_scale_text else ""
    raw_hmin = raw_hmax = None
    for key, label in (("hardness_min", "硬度下限"), ("hardness_max", "硬度上限")):
        raw = requirements.get(key)
        if raw in (None, ""):
            continue
        val = _finite_number(raw)
        if val is None or val < 0:
            raise ValueError(f"{label}必须为有限非负数")
        if key == "hardness_min":
            raw_hmin = val
        else:
            raw_hmax = val
    if raw_hmin is not None and raw_hmax is not None and raw_hmin > raw_hmax:
        raise ValueError("硬度下限不能高于上限")

    hmin = hmax = None
    hmin_strict = hmax_strict = False
    hardness_items, unverifiable = [], []
    has_structured = raw_hmin is not None or raw_hmax is not None
    structured_scale = explicit_scale or ("HB" if has_structured else "")
    if has_structured:
        scale_label = _hardness_scale_display(structured_scale) or "HB"
        for role, value in (("min", raw_hmin), ("max", raw_hmax)):
            if value is None:
                continue
            role_label = "最低" if role == "min" else "最高"
            raw_text = f"{scale_label} {role_label} {value:g}"
            hb, status, note = _convert_hardness_to_hb(value, structured_scale)
            item = {"source": "structured", "raw": raw_text, "scale": scale_label,
                    "role": role, "value": value, "hb": hb, "status": status}
            if status == "unverifiable":
                item["note"] = note
                msg = (f"硬度要求「{raw_text}」无法可靠换算为 HB（{note}）；"
                       f"已保留原始硬度要求，需人工核实")
                if msg not in unverifiable:
                    unverifiable.append(msg)
            elif role == "min":
                if hmin is None or hb > hmin:
                    hmin, hmin_strict = hb, False
            else:
                if hmax is None or hb < hmax:
                    hmax, hmax_strict = hb, False
            hardness_items.append(item)

    for token in hardness_tokens:
        parsed = _parse_hardness_token(token, default_scale=explicit_scale)
        if parsed["lo_hb"] is None and parsed["hi_hb"] is None and not parsed["unverifiable"]:
            raise ValueError(f"无法解析硬度条件：{token}")
        if parsed["lo_hb"] is not None:
            val, strict = parsed["lo_hb"], bool(parsed.get("lo_strict"))
            if hmin is None or val > hmin:
                hmin, hmin_strict = val, strict
            elif abs(val - hmin) <= 1e-9:
                hmin_strict = hmin_strict or strict
        if parsed["hi_hb"] is not None:
            val, strict = parsed["hi_hb"], bool(parsed.get("hi_strict"))
            if hmax is None or val < hmax:
                hmax, hmax_strict = val, strict
            elif abs(val - hmax) <= 1e-9:
                hmax_strict = hmax_strict or strict
        for msg in parsed["unverifiable"]:
            if msg not in unverifiable:
                unverifiable.append(msg)
        hardness_items.append({
            "source": "text", "raw": token,
            "scale": _hardness_scale_display(parsed["scale"]) if parsed["scale"] else "",
            "lo_value": parsed["lo_value"], "hi_value": parsed["hi_value"],
            "lo_hb": parsed["lo_hb"], "hi_hb": parsed["hi_hb"],
            "status": parsed["status"], "notes": parsed["notes"],
            "unverifiable": parsed["unverifiable"],
        })
    if hmin is not None and hmax is not None and hmin > hmax:
        raise ValueError("硬度下限不能高于上限")

    unsupported = []
    for key in required:
        if key not in AUTO_HARD_CONDITIONS:
            label = METRIC_NAMES.get(key, key)
            unsupported.append({"key": key, "label": label, "message": f"暂不支持自动筛选：{label}，需人工复核"})
    for text in unknown:
        unsupported.append({"key": text, "label": text, "message": f"暂不支持自动筛选：{text}，需人工复核"})
    effective_scale = explicit_scale or ("HB" if has_structured else "")
    return {
        "required": required, "unknown": unknown, "unsupported": unsupported,
        "hardness_min": hmin, "hardness_max": hmax,
        "hardness_min_strict": bool(hmin is not None and hmin_strict),
        "hardness_max_strict": bool(hmax is not None and hmax_strict),
        "hardness_tokens": hardness_tokens,
        "hardness_scale": _hardness_scale_display(effective_scale) if effective_scale else "",
        "hardness_items": hardness_items,
        "hardness_unverifiable": unverifiable,
        "hardness_original": {
            "scale": raw_scale_text,
            "min": raw_hmin, "max": raw_hmax,
            "tokens": list(hardness_tokens),
        },
        "economics": economics_inputs(requirements),
    }

def weights_request_text(req):
    """性能档位覆盖的原始描述（供界面/报告展示）。

    “不考虑”=0 显示为“权重归零”，正值显示档位权重；“自动匹配”（无显式覆盖）、
    文字类指标与非数字/负值不显示。
    """
    req = req or {}
    explicit = req.get("weights", {}) or {}
    items = []
    for key, value in explicit.items():
        if key not in QUANTIFIED_METRICS:
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        try:
            iv = int(value)
        except (TypeError, ValueError):
            continue
        if iv < 0:
            continue
        label = METRIC_NAMES.get(key, key)
        items.append(f"{label}（不考虑，权重归零）" if iv == 0 else f"{label}={iv}")
    return "；".join(items)

def hardness_request_text(req):
    """结构化硬度要求的原始标尺描述（用于报告/界面展示；保留输入标尺与数值）。"""
    req = req or {}
    hmin, hmax = req.get("hardness_min"), req.get("hardness_max")
    has_min = hmin not in (None, "")
    has_max = hmax not in (None, "")
    if not has_min and not has_max:
        return ""
    raw_scale = req.get("hardness_scale")
    scale = _hardness_scale_display(raw_scale) if raw_scale not in (None, "") else "HB"
    scale = scale or "HB"
    if has_min and has_max:
        return f"{scale}：最低 {hmin}，最高 {hmax}"
    if has_min:
        return f"{scale}：最低 {hmin}"
    return f"{scale}：最高 {hmax}"

def hard_filter(materials, requirements, conn=None, profile=None, records=None):
    """把硬性条件分成 满足(qualify)/待核实(pending)/不满足(rejected) 三类。

    任一明确不满足 → rejected；没有不满足但必需参数缺失或条件暂不支持自动筛选 → pending（附缺失原因）；
    全部硬性条件都能确认满足 → qualify。未启用的要求（用户没勾选、也不是零件族默认初筛）
    不会把缺数据材料拖进待核实。
    """
    profile = profile if profile is not None else get_part_profile(requirements.get("part_type", ""))
    qualify, pending, rejected = [], [], []
    raw_temp = requirements.get("temperature")
    if raw_temp in (None, "", "未填写"):
        temp = None
    else:
        temp = _finite_number(raw_temp)
        if temp is None:
            raise ValueError("使用温度必须为有限数值")
    analysis = analyze_requirements(requirements)
    required = set(analysis["required"])
    unsupported = analysis["unsupported"]
    hard_min, hard_max = analysis["hardness_min"], analysis["hardness_max"]
    hard_min_strict = bool(analysis.get("hardness_min_strict"))
    hard_max_strict = bool(analysis.get("hardness_max_strict"))
    hardness_unverifiable = analysis.get("hardness_unverifiable") or []
    has_hardness_bound = hard_min is not None or hard_max is not None
    if records is None:
        records = _source_model(materials, conn)
    vals = [rec["values"] for rec in records]
    screening = profile.get("screening", []) if profile else []
    strength_basis = (profile or {}).get("strength_basis", "tensile")
    for i, m in enumerate(materials):
        v = vals[i]
        tmax = v.get("temperature_max_c")
        density = v.get("density_g_cm3")
        fails, unknowns = [], []
        high_temp_required = "high_temp" in required or (profile or {}).get("_key") == "high_temp"
        if temp is not None:
            if tmax is None:
                unknowns.append(f"缺少最高工作温度数据，无法确认是否满足 {temp}℃")
            elif tmax < temp:
                fails.append(f"最高工作温度 {tmax}℃ 低于要求 {temp}℃")
        elif high_temp_required:
            if tmax is None:
                unknowns.append("缺少最高工作温度数据，无法确认是否满足高温零件初步要求")
            elif tmax < 450:
                fails.append("最高工作温度低于高温零件初步要求")
        if "lightweight" in required:
            if density is None:
                unknowns.append("缺少密度数据，无法确认是否满足轻量化要求")
            elif density > 7.8:
                fails.append("密度偏高，不满足轻量化初步要求")
        if "hardness" in required or has_hardness_bound or hardness_unverifiable:
            hb = v.get("hardness_hb")
            if "hardness" in required or has_hardness_bound:
                if hb is None:
                    raw_hardness = str(m.get("hardness") or "").strip()
                    if raw_hardness:
                        unknowns.append(f"硬度原始值「{raw_hardness}」无法可靠换算为 HB，无法确认硬度要求")
                    else:
                        unknowns.append("缺少硬度数据，无法确认硬度要求")
                else:
                    min_fail = hard_min is not None and (
                        hb <= hard_min + 1e-9 if hard_min_strict else hb + 1e-9 < hard_min)
                    max_fail = hard_max is not None and (
                        hb >= hard_max - 1e-9 if hard_max_strict else hb - 1e-9 > hard_max)
                    if min_fail:
                        wording = "低于要求下限（含等于）" if hard_min_strict else "低于要求下限"
                        fails.append(f"硬度约 {hb} HB，{wording} {hard_min} HB")
                    elif max_fail:
                        wording = "高于要求上限（含等于）" if hard_max_strict else "高于要求上限"
                        fails.append(f"硬度约 {hb} HB，{wording} {hard_max} HB")
            if hardness_unverifiable:
                unknowns.extend(hardness_unverifiable)
        if "strength" in required:
            if not _hard_strength_present(v, strength_basis):
                need = "屈服强度" if strength_basis == "yield" else "抗拉强度"
                unknowns.append(f"缺少{need}数据，无法确认是否满足强度要求")
        if not fails and profile.get("exclude_tool_steels") and _is_hard_tool_steel(_hardness_identity(m)):
            fails.append("工具钢/模具钢/轴承钢等专用钢种通常不作为该类零件的通用材料（初筛排除）")
        for rule in screening:
            if rule.get("on_violation") != "reject":
                continue
            value = v.get(rule.get("field"))
            if value is None:
                if rule.get("on_missing") == "reject":
                    unknowns.append(rule.get("missing_message") or f"缺少 {rule.get('field')} 数据，无法确认初筛条件")
                continue
            if not _screen_ok(rule.get("op", ">="), value, rule.get("value")):
                fails.append(rule.get("message") or f"{rule.get('field')} 不满足初筛条件")
                break
        if unsupported:
            unknowns.extend(item["message"] for item in unsupported)
        if fails:
            rejected.append({"material": m, "reason": fails[0], "unknowns": unknowns})
        elif unknowns:
            pending.append({"material": m, "reason": unknowns[0], "unknowns": unknowns})
        else:
            qualify.append(m)
    return qualify, pending, rejected

def score_materials(materials, req, weights, conn=None, profile=None, records=None):
    """按可量化指标计算匹配分、完整度与综合排序分。

    - 专用零件族以规则包默认权重为起点（界面对应“自动匹配”）；显式正档位只覆盖对应指标，显式 0（“不考虑”）把该可量化指标连同零件族默认与载荷/制造增量一起归零。
    - 强度基准、衍生指标、关键数据与方向来自规则包；权重归零不影响 must_have/温度/硬度要求等硬性条件判定。
    - 匹配分 score = Σ(指标分×权重) / Σ(有数据的可量化指标权重)，缺数据不按 0 分拉低。
    - 完整度 completeness = Σ(有数据的可量化指标权重) / Σ(本次可量化指标权重) × 100。
    - 数据质量 data_quality = 分层完整度 × 来源可信度 × 估算/来源冲突折扣（只作用于综合分一次）。
    - 综合排序分 rank_score = 匹配分 × 数据质量；工程风险（低于下限/状态/校核）只在
      decision_score = rank_score × trust 中再乘一次，避免同一风险重复扣分。
    """
    profile = profile if profile is not None else get_part_profile(req.get("part_type", ""))
    w = effective_weights(req, weights, profile)
    sw, group_info = _grouped_weights(w)
    if records is None:
        records = _source_model(materials, conn)
    vals = [rec["values"] for rec in records]
    numeric_w = {k: v for k, v in sw.items() if k in FIELD_MAP or k in DERIVED_METRICS}
    unquantified = [k for k in w if k not in FIELD_MAP and k not in DERIVED_METRICS]
    total_w = sum(numeric_w.values())
    metric_values = []
    for i in range(len(materials)):
        row = {}
        for metric in numeric_w:
            value = _metric_value(metric, vals[i], profile)
            if value is not None:
                row[metric] = value
        metric_values.append(row)
    ranges = {}
    for metric in numeric_w:
        pool = []
        for row in metric_values:
            if metric in row:
                sv = _metric_scale(metric, row[metric])
                if sv is not None:
                    pool.append(sv)
        if pool:
            ranges[metric] = (min(pool), max(pool))
    directions = (profile or {}).get("_directions") or {}
    inverse = set(INVERSE_METRICS) | {k for k, v in directions.items() if v == "inverse"}
    critical = list((profile or {}).get("critical_metrics", []))
    warnings_static = list((profile or {}).get("warnings", []))
    screening = list((profile or {}).get("screening", []))
    strength_basis = (profile or {}).get("strength_basis", "tensile")
    ranked = []
    for i, m in enumerate(materials):
        details, missing, ws, ew = [], [], 0.0, 0
        for metric, weight in numeric_w.items():
            v = metric_values[i].get(metric)
            sv = _metric_scale(metric, v)
            if v is None or sv is None:
                missing.append(metric); continue
            if metric in ENGINEERING_TARGETS:
                s = _target_score(metric, sv)
                if s is None:
                    missing.append(metric); continue
            else:
                if metric not in ranges:
                    missing.append(metric); continue
                lo, hi = ranges[metric]
                s = 50.0 if hi == lo else (sv - lo) / (hi - lo) * 100
                if metric in inverse: s = 100 - s
                s = max(0.0, min(100.0, s))
            details.append({"metric": metric, "raw_value": str(round(v, 4)), "score": round(s,1), "weight": round(weight, 3), "contribution": round(s*weight,1)})
            ws += s * weight; ew += weight
        perf = ws / ew if ew > 0 else 0.0
        comp = ew / total_w * 100 if total_w else 0.0
        critical_gaps = [k for k in critical if _metric_value(k, vals[i], profile) is None]
        cand_warnings = list(warnings_static)
        sval, sbasis = _strength_value(vals[i], profile)
        estimated_fields = []
        if sbasis == "tensile_fallback":
            strength_used = "strength" in numeric_w or bool(
                {"specific_strength", "specific_resilience"} & set(numeric_w)
            )
            if strength_used:
                estimated_fields.append("strength")
                est = f"（约 {round(sval, 1)} MPa）" if sval is not None else ""
                msg = f"屈服强度缺失，强度评分按抗拉强度/2.5 估算{est}，仅作初选参考"
                if msg not in cand_warnings:
                    cand_warnings.append(msg)
        for rule in screening:
            value = vals[i].get(rule.get("field"))
            if value is None:
                if rule.get("on_missing") == "warn":
                    msg = rule.get("missing_message") or f"缺少 {rule.get('field')} 数据"
                    if msg not in cand_warnings:
                        cand_warnings.append(msg)
            elif not _screen_ok(rule.get("op", ">="), value, rule.get("value")) and rule.get("on_violation") != "reject":
                msg = rule.get("message") or f"{rule.get('field')} 不满足初筛条件"
                if msg not in cand_warnings:
                    cand_warnings.append(msg)
        floors = _floors_for(profile)
        below_threshold, threshold_gaps = _evaluate_floors(floors, vals[i], profile)
        tiered = _tiered_completeness(numeric_w, vals[i], profile, floors)
        if below_threshold:
            names = "、".join(f"{b['label']} {b['value']}（下限 {b['floor']}）" for b in below_threshold[:3])
            msg = f"低于{ (profile or {}).get('name','该零件') }关键性能下限：{names}，需复核是否满足工况"
            if msg not in cand_warnings:
                cand_warnings.append(msg)
        if threshold_gaps:
            names = "、".join(METRIC_NAMES.get(k, k) for k in threshold_gaps[:3])
            msg = f"缺少零件族关键性能门槛数据：{names}，无法确认是否达标"
            if msg not in cand_warnings:
                cand_warnings.append(msg)
        if critical_gaps:
            data_risk = "关键数据缺失：" + "、".join(METRIC_NAMES.get(k, k) for k in critical_gaps)
        else:
            data_risk = "参数级来源不足" if missing else "参数级来源完整"
        item = {
            "material": m, "score": round(perf,1), "performance_score": round(perf,1),
            "details": details, "missing": missing, "unquantified": unquantified,
            "effective_weight": ew, "total_weight": total_w,
            "completeness": round(comp,1),
            "low_confidence": comp < 50 or bool(critical_gaps),
            "verified_metrics": sorted(vals[i]),
            "data_risk": data_risk,
            "family": (profile or {}).get("_key", "generic"),
            "profile_name": (profile or {}).get("name", "通用零件"),
            "profile_focus": (profile or {}).get("focus", ""),
            "critical_gaps": critical_gaps, "warnings": cand_warnings,
            "strength_basis_used": sbasis,
            "estimated_fields": estimated_fields,
            "resolved_values": vals[i],
            "param_meta": records[i]["meta"],
            "source_overrides": records[i]["source_overrides"],
            "source_conflicts": records[i]["source_conflicts"],
            "material_conditions": records[i]["conditions"],
            "condition_status": records[i]["condition_status"],
            "source_confidence": records[i]["source_confidence"],
            "source_confidence_label": records[i]["source_confidence_label"],
            "sources": records[i]["sources"],
            "material_states": records[i].get("material_states") or [],
            "material_state_status": records[i].get("material_state_status", "未记录"),
            "weight_groups": group_info,
            "score_weights": {k: round(v, 3) for k, v in numeric_w.items()},
            "normalization": "fixed_engineering_targets",
            "match_score": round(perf, 1), "data_completeness": round(comp, 1),
            "below_threshold": below_threshold, "threshold_gaps": threshold_gaps,
            "critical_completeness": tiered["critical_completeness"],
            "aux_completeness": tiered["aux_completeness"],
            "tiered_completeness": tiered["tiered_completeness"],
        }
        _apply_trust(item)
        item["applicability"] = material_applicability(m, profile, item)
        ranked.append(item)
    return sorted(ranked, key=lambda x: (-x["rank_score"], -x["score"], -x["completeness"], x["material"].get("name",""))), w

def _cost_detail(result):
    for d in result.get("details", []):
        if d.get("metric") == "cost":
            return d
    return None

def explain(result, req=None):
    good = sorted(result["details"], key=lambda x: x["contribution"], reverse=True)
    strengths = "、".join(METRIC_NAMES.get(x["metric"], x["metric"]) for x in good if x["score"] >= 60) or "当前有数据的指标"
    m = result["material"]
    rank_score = result.get("rank_score", result["score"])
    r = (f"{m['name']}（{m.get('grade') or '牌号未记录'}）匹配分 {result['score']}/100、"
         f"数据完整度 {result.get('completeness',0)}%、综合排序分 {rank_score}/100，"
         f"主要优势为{strengths}。")
    dq = result.get("data_quality")
    risk = result.get("engineering_risk", result.get("trust"))
    if (dq is not None and dq < 0.99) or (risk is not None and risk < 0.99):
        r += f" 数据质量系数 {dq if dq is not None else '-'}，工程风险系数 {risk if risk is not None else '-'}。"
    cd = _cost_detail(result)
    if cd is not None:
        r += f" 参考单价约 {cd['raw_value']} 元/kg，成本评分 {cd['score']}/100。"
    eco = result.get("economics") or {}
    if eco.get("material_cost_cny") is not None and eco.get("net_mass_kg") is not None:
        r += (f" 按零件体积/质量与毛坯利用率估算，单件材料成本约 {eco['material_cost_cny']} 元"
              f"（净重 {eco['net_mass_kg']} kg）。")
    if result["missing"]:
        r += " 缺少可量化数据：" + "、".join(METRIC_NAMES.get(k,k) for k in result["missing"]) + "，建议在定案前确认。"
    soft = result.get("unquantified") or []
    if soft:
        names = "、".join(METRIC_NAMES.get(k, k) for k in soft[:4])
        suffix = f" 等{len(soft)}项" if len(soft) > 4 else ""
        r += f" {names}{suffix}为文字类指标，未参与数值评分。"
    gaps = result.get("critical_gaps") or []
    if gaps:
        r += " 关键数据缺口：" + "、".join(METRIC_NAMES.get(k, k) for k in gaps) + "，定案前需核实。"
    warnings = result.get("warnings") or []
    if warnings:
        r += " " + warnings[0]
    grade = result.get("recommendation_grade") or {}
    if grade:
        r += f" 推荐等级：{grade.get('label', grade.get('grade', ''))}"
        if grade.get("reasons"):
            r += "（" + "；".join(grade["reasons"][:2]) + "）"
        r += "。"
    app = result.get("applicability") or {}
    if app:
        r += f" 零件适用性：{app.get('label', '')}（依据：{'；'.join(app.get('basis', [])[:3])}）。"
    dec = result.get("decision_score")
    if dec is not None:
        r += f" 决策分 {dec}/100（综合分 × 工程风险系数 {result.get('trust')}）。"
    crit = result.get("critical_completeness")
    aux = result.get("aux_completeness")
    if crit is not None and aux is not None:
        r += f" 关键指标完整度 {crit}%、辅助指标完整度 {aux}%。"
    if result.get("comparison_text"):
        r += " " + result["comparison_text"]
    return r

def result_sections(result, req=None):
    details = sorted(result["details"], key=lambda x: x["contribution"], reverse=True)
    limitations = list(result["missing"])
    for key in result.get("critical_gaps", []):
        if key not in limitations:
            limitations.append(key)
    return {
        "advantages": [METRIC_NAMES.get(x["metric"], x["metric"]) for x in details[:3]],
        "limitations": [METRIC_NAMES.get(k,k)+"：暂无数据" for k in limitations[:3]],
        "reason": explain(result, req),
        "calculation": details,
        "recommendation_grade": result.get("recommendation_grade"),
        "applicability": result.get("applicability"),
        "comparison": result.get("comparison_text"),
        "weight_groups": result.get("weight_groups"),
        "decision_score": result.get("decision_score"),
        "trust": result.get("trust"),
        "engineering_risk": result.get("engineering_risk", result.get("trust")),
        "trust_factors": result.get("trust_factors"),
        "data_quality": result.get("data_quality"),
        "data_quality_factors": result.get("data_quality_factors"),
        "decision_rank": result.get("decision_rank"),
        "tiered_completeness": result.get("tiered_completeness"),
        "critical_completeness": result.get("critical_completeness"),
        "aux_completeness": result.get("aux_completeness"),
        "below_threshold": result.get("below_threshold"),
        "threshold_gaps": result.get("threshold_gaps"),
    }

def temp_tiers(conn):
    if isinstance(conn, (str, Path)):
        c = sqlite3.connect(str(conn))
        vals = sorted(r[0] for r in c.execute("select temperature_max_c from materials where temperature_max_c is not null"))
        c.close()
    else:
        vals = sorted(r[0] for r in conn.execute("select temperature_max_c from materials where temperature_max_c is not null"))
    def band(lo, hi, name):
        items = [v for v in vals if lo <= v <= hi]
        label = f"{name}（≤{int(hi)}℃）" if lo == 0 else f"{name}（{int(lo)+1}~{int(hi)}℃）"
        if items: label += f" · 库内 {int(min(items))}~{int(max(items))}℃"
        return {"label": label, "value": hi}
    return [
        band(0, 100, "低温"), band(100, 250, "常用温度"), band(250, 450, "中温"),
        band(450, 700, "高温"), band(700, max(int(max(vals or [930])), 700), "超高温"),
    ]

def get_materials(db_path=DB_PATH):
    conn = sqlite3.connect(str(db_path)); conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("select * from materials order by section,id")]
    conn.close()
    return rows

# ================= 强度校核 =================
@dataclass
class CheckResult:
    part_type: str
    check_item: str
    calculated_stress: float
    allowable_stress: float
    safety_factor: float
    passed: bool
    formula: str
    note: str
    estimated: bool = False
    basis_used: str = ""
    basis_field: str = ""
    basis_value: float = 0.0

def _strength_info(material):
    """许用应力与实际安全系数共用的强度基准；返回基准来源与是否估算。"""
    sy = _finite_number(material.get("yield_strength_mpa"))
    if sy is not None and sy > 0:
        return {
            "value": sy, "field": "yield_strength_mpa", "label": "屈服强度",
            "basis_used": "yield", "estimated": False, "formula": "屈服强度",
            "source_value": sy, "limitation": "",
        }
    st = _finite_number(material.get("tensile_strength_mpa"))
    if st is not None and st > 0:
        return {
            "value": st / 2.5, "field": "tensile_strength_mpa", "label": "抗拉强度/2.5（估算）",
            "basis_used": "tensile_fallback", "estimated": True, "formula": "抗拉强度/2.5",
            "source_value": st, "limitation": "仅作参考，不能替代实测屈服强度用于强制校核",
        }
    return None

def _strength_basis(material):
    info = _strength_info(material)
    return info["value"] if info is not None else None

def _sigma_allow(material, sf_req=1.5):
    info = _strength_info(material)
    sf = _finite_number(sf_req)
    if info is None or sf is None or sf <= 0:
        return None
    return info["value"] / sf

def _positive_param(value, label, allow_abs=False):
    f = _finite_number(value)
    if f is None:
        return None, f"{label}必须为有限数值"
    if allow_abs:
        if f == 0:
            return None, f"{label}不能为0"
        return abs(f), ""
    if f <= 0:
        return None, f"{label}必须大于0"
    return f, ""

def _basis_fields(info):
    if info is None:
        return {"estimated": False, "basis_used": "", "basis_field": "", "basis_value": 0.0}
    return {
        "estimated": info["estimated"], "basis_used": info["basis_used"],
        "basis_field": info["field"], "basis_value": round(info["value"], 2),
    }

def _estimate_suffix(info):
    if info and info["estimated"]:
        return f"；强度基准按{info['formula']}估算（{round(info['value'], 2)} MPa），{info['limitation']}"
    return ""

def shaft_torsion(material, torque_nm, diameter_mm, sf_req=1.5, keyway_factor=1.0):
    d, err = _positive_param(diameter_mm, "直径")
    if d is None:
        note = "直径必须大于0" if _finite_number(diameter_mm) is not None else err
        return CheckResult("轴", "扭转强度", 0, 0, 0, False, "", note)
    torque, err = _positive_param(torque_nm, "扭矩", allow_abs=True)
    if torque is None:
        return CheckResult("轴", "扭转强度", 0, 0, 0, False, "", err)
    sf_req, err = _positive_param(sf_req, "安全系数")
    if sf_req is None:
        return CheckResult("轴", "扭转强度", 0, 0, 0, False, "", err)
    kf = _finite_number(keyway_factor)
    if kf is None or kf < 1:
        return CheckResult("轴", "扭转强度", 0, 0, 0, False, "", "键槽系数必须为不小于1的有限数值")
    T = torque * 1000.0
    tau = 16.0 * T / (math.pi * d**3) * kf
    info = _strength_info(material)
    if info is None:
        return CheckResult("轴", "扭转强度", tau, 0, 0, False, "τ=16T/(πd³)·K", "材料缺少强度参数")
    basis = info["value"]
    tau_basis = basis * 0.5
    ta = tau_basis / sf_req
    sf = tau_basis / tau if tau > 0 else float("inf")
    note = ("已考虑键槽应力集中" if kf > 1 else "光轴") + _estimate_suffix(info)
    return CheckResult("轴", "扭转强度", round(tau, 2), round(ta, 2), round(sf, 2), sf >= sf_req - 1e-9,
                       "τ=16T/(πd³)·K", note, **_basis_fields(info))

def bolt_tension(material, axial_load_n, diameter_mm, sf_req=2.0, root_factor=0.75):
    d, err = _positive_param(diameter_mm, "直径")
    if d is None:
        note = "直径必须大于0" if _finite_number(diameter_mm) is not None else err
        return CheckResult("螺栓", "拉伸强度", 0, 0, 0, False, "", note)
    load, err = _positive_param(axial_load_n, "轴向载荷")
    if load is None:
        return CheckResult("螺栓", "拉伸强度", 0, 0, 0, False, "", err)
    sf_req, err = _positive_param(sf_req, "安全系数")
    if sf_req is None:
        return CheckResult("螺栓", "拉伸强度", 0, 0, 0, False, "", err)
    rf = _finite_number(root_factor)
    if rf is None or rf <= 0 or rf > 1:
        return CheckResult("螺栓", "拉伸强度", 0, 0, 0, False, "", "螺纹根部系数必须在(0,1]之间")
    A = math.pi / 4 * (d * rf) ** 2
    sig = load / A
    info = _strength_info(material)
    if info is None:
        return CheckResult("螺栓", "拉伸强度", sig, 0, 0, False, "", "材料缺少强度参数")
    basis = info["value"]
    sa = basis / sf_req
    sf = basis / sig if sig > 0 else float("inf")
    note = "未考虑预紧力、弯曲与松动" + _estimate_suffix(info)
    return CheckResult("螺栓", "轴向拉伸强度", round(sig, 2), round(sa, 2), round(sf, 2), sf >= sf_req - 1e-9,
                       "σ=F/A_eff, A_eff=π/4·(0.75d)²", note, **_basis_fields(info))

BEAM_SECTION_LABELS = {"rect": "矩形", "circle": "圆形", "hollow_circle": "空心圆", "custom": "自定义"}
_BEAM_SECTION_ALIASES = {
    "rect": "rect", "rectangle": "rect", "rectangular": "rect", "矩形": "rect",
    "circle": "circle", "circular": "circle", "round": "circle", "圆形": "circle",
    "hollow_circle": "hollow_circle", "hollow": "hollow_circle", "tube": "hollow_circle",
    "pipe": "hollow_circle", "空心圆": "hollow_circle", "圆管": "hollow_circle",
    "custom": "custom", "自定义": "custom", "section_modulus": "custom",
}

def _normalize_beam_section(value):
    text = str(value or "").strip()
    if not text:
        return None
    return _BEAM_SECTION_ALIASES.get(text) or _BEAM_SECTION_ALIASES.get(text.lower())

def _beam_section_value(raw, label, missing, errors):
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        missing.append(label)
        return None
    f = _finite_number(raw)
    if f is None:
        errors.append(f"{label}必须为有限数值")
        return None
    if f <= 0:
        errors.append(f"{label}必须大于0")
        return None
    return f

def beam_section_modulus(section_type="custom", *, width_mm=None, height_mm=None, diameter_mm=None,
                         outer_diameter_mm=None, inner_diameter_mm=None, section_modulus_mm3=None):
    """按截面类型计算抗弯截面模量 W（mm³），不依赖跨度，也不用候选池数据。"""
    missing, errors = [], []
    st = _normalize_beam_section(section_type)
    if st is None:
        st = "custom" if section_type in (None, "") else None
    if st is None:
        errors.append(f"截面类型不受支持：{section_type}")
        return {"section_type": None, "label": "未知", "section_modulus_mm3": None,
                "missing": missing, "errors": errors}
    W = None
    if st == "rect":
        b = _beam_section_value(width_mm, "截面宽度", missing, errors)
        h = _beam_section_value(height_mm, "截面高度", missing, errors)
        if b is not None and h is not None:
            W = b * h * h / 6.0
    elif st == "circle":
        d = _beam_section_value(diameter_mm, "直径", missing, errors)
        if d is not None:
            W = math.pi * d ** 3 / 32.0
    elif st == "hollow_circle":
        D = _beam_section_value(outer_diameter_mm, "外径", missing, errors)
        d = _beam_section_value(inner_diameter_mm, "内径", missing, errors)
        if D is not None and d is not None:
            if d >= D:
                errors.append("空心圆内径必须小于外径")
            else:
                W = math.pi * (D ** 4 - d ** 4) / (32.0 * D)
    else:
        W = _beam_section_value(section_modulus_mm3, "抗弯截面模量", missing, errors)
    return {"section_type": st, "label": BEAM_SECTION_LABELS.get(st, st), "section_modulus_mm3": W,
            "missing": missing, "errors": errors}

def _infer_beam_section_type(spec):
    raw = spec.get("section_type")
    if raw not in (None, ""):
        return _normalize_beam_section(raw) or raw
    if spec.get("section_modulus_mm3") not in (None, ""):
        return "custom"
    if spec.get("width_mm") not in (None, "") or spec.get("height_mm") not in (None, ""):
        return "rect"
    if spec.get("outer_diameter_mm") not in (None, "") or spec.get("inner_diameter_mm") not in (None, ""):
        return "hollow_circle"
    if spec.get("diameter_mm") not in (None, ""):
        return "circle"
    return "custom"

def beam_bending(material, load_n, span_mm, section_modulus_mm3=None, sf_req=1.5, *,
                 section_type=None, width_mm=None, height_mm=None, diameter_mm=None,
                 outer_diameter_mm=None, inner_diameter_mm=None):
    load, err = _positive_param(load_n, "载荷")
    if load is None:
        return CheckResult("梁/连杆", "弯曲强度", 0, 0, 0, False, "", err)
    span, err = _positive_param(span_mm, "跨度")
    if span is None:
        note = "跨度或抗弯模量必须大于0" if _finite_number(span_mm) is not None else err
        return CheckResult("梁/连杆", "弯曲强度", 0, 0, 0, False, "", note)
    sf_req, err = _positive_param(sf_req, "安全系数")
    if sf_req is None:
        return CheckResult("梁/连杆", "弯曲强度", 0, 0, 0, False, "", err)
    if section_type in (None, ""):
        if section_modulus_mm3 is not None:
            section_type = "custom"
        elif width_mm is not None or height_mm is not None:
            section_type = "rect"
        elif outer_diameter_mm is not None or inner_diameter_mm is not None:
            section_type = "hollow_circle"
        elif diameter_mm is not None:
            section_type = "circle"
        else:
            section_type = "custom"
    sec = beam_section_modulus(section_type, width_mm=width_mm, height_mm=height_mm, diameter_mm=diameter_mm,
                               outer_diameter_mm=outer_diameter_mm, inner_diameter_mm=inner_diameter_mm,
                               section_modulus_mm3=section_modulus_mm3)
    if sec["errors"]:
        if sec["section_type"] == "custom" and _finite_number(section_modulus_mm3) is not None:
            note = "跨度或抗弯模量必须大于0"
        else:
            note = sec["errors"][0]
        return CheckResult("梁/连杆", "弯曲强度", 0, 0, 0, False, "", note)
    if sec["missing"] or sec["section_modulus_mm3"] is None or sec["section_modulus_mm3"] <= 0:
        note = "跨度或抗弯模量必须大于0" if sec["section_type"] == "custom" else "缺少" + "、".join(sec["missing"])
        return CheckResult("梁/连杆", "弯曲强度", 0, 0, 0, False, "", note)
    W = sec["section_modulus_mm3"]
    M = load * span / 4.0
    sig = M / W
    info = _strength_info(material)
    if info is None:
        return CheckResult("梁/连杆", "弯曲强度", sig, 0, 0, False, "", "材料缺少强度参数")
    basis = info["value"]
    sa = basis / sf_req
    sf = basis / sig if sig > 0 else float("inf")
    note = (f"截面：{sec['label']}，W={round(W, 1)} mm³；简支梁跨中集中力，未考虑自重与剪切"
            + _estimate_suffix(info))
    return CheckResult("梁/连杆", "弯曲强度", round(sig, 2), round(sa, 2), round(sf, 2), sf >= sf_req - 1e-9,
                       "σ=M/W, M=F·L/4", note, **_basis_fields(info))

def run_checks(material, checks):
    out = []
    for c in checks:
        t = c.get("type"); sf_req = c.get("safety_factor_req", 1.5)
        if t == "shaft_torsion":
            out.append(shaft_torsion(material, c.get("torque_nm"), c.get("diameter_mm"), sf_req, c.get("keyway_factor", 1.0)))
        elif t == "bolt_tension":
            out.append(bolt_tension(material, c.get("axial_load_n"), c.get("diameter_mm"), sf_req, c.get("thread_root_factor", 0.75)))
        elif t == "beam_bending":
            out.append(beam_bending(material, c.get("load_n"), c.get("span_mm"), c.get("section_modulus_mm3"), sf_req,
                                    section_type=c.get("section_type"), width_mm=c.get("width_mm"),
                                    height_mm=c.get("height_mm"), diameter_mm=c.get("diameter_mm"),
                                    outer_diameter_mm=c.get("outer_diameter_mm"), inner_diameter_mm=c.get("inner_diameter_mm")))
    return out

STRENGTH_CHECK_LABELS = {
    "min_strength_mpa": "最低强度阈值", "torque_nm": "扭矩", "axial_load_n": "轴向载荷",
    "load_n": "载荷", "diameter_mm": "直径", "span_mm": "跨度",
    "section_modulus_mm3": "抗弯截面模量", "safety_factor_req": "安全系数",
    "width_mm": "截面宽度", "height_mm": "截面高度", "outer_diameter_mm": "外径", "inner_diameter_mm": "内径",
    "keyway_factor": "键槽集中系数", "thread_root_factor": "螺纹根部系数",
}
STRENGTH_CHECK_REQUIRED = {
    "shaft_torsion": ("torque_nm", "diameter_mm", "safety_factor_req"),
    "bolt_tension": ("axial_load_n", "diameter_mm", "safety_factor_req"),
    "beam_bending": ("load_n", "span_mm", "safety_factor_req"),
}
STRENGTH_CHECK_MODES = {"initial": "普通初选", "reference": "参考校核", "enforce": "强制校核"}
_STRENGTH_MODE_ALIASES = {
    "initial": "initial", "普通初选": "initial", "初选": "initial", "不校核": "initial", "off": "initial",
    "reference": "reference", "参考校核": "reference", "参考": "reference",
    "enforce": "enforce", "强制校核": "enforce", "强制": "enforce",
}

def strength_check_mode(req=None, spec=None):
    """解析强度校核模式；已有校核条件但未指定模式时默认强制校核。"""
    req = req or {}
    if spec is None:
        spec = req.get("strength_check")
    if not spec:
        return "initial"
    raw = req.get("strength_check_mode")
    if (raw in (None, "")) and isinstance(spec, dict):
        raw = spec.get("mode") or spec.get("check_mode")
    if raw in (None, ""):
        return "enforce"
    return _STRENGTH_MODE_ALIASES.get(str(raw).strip()) or _STRENGTH_MODE_ALIASES.get(str(raw).strip().lower()) or "enforce"

def _check_mode_for_eval(spec, mode=None):
    if mode in STRENGTH_CHECK_MODES:
        return mode
    if isinstance(spec, dict):
        raw = spec.get("mode") or spec.get("check_mode")
        if raw not in (None, ""):
            return _STRENGTH_MODE_ALIASES.get(str(raw).strip()) or _STRENGTH_MODE_ALIASES.get(str(raw).strip().lower()) or "enforce"
    return "enforce"

def _strength_result(status, check_mode, mode, missing=None, errors=None, note="", **extra):
    out = {"status": status, "mode": mode, "check_mode": check_mode,
           "mode_label": STRENGTH_CHECK_MODES.get(check_mode, check_mode),
           "missing": list(missing or []), "errors": list(errors or []), "note": note}
    out.update(extra)
    return out

def evaluate_strength_check(material, spec, profile=None, mode=None):
    """按用户要求给出强度校核状态：合格 / 不合格 / 未校核 / 输入无效。

    - 校核模式：普通初选(initial)/参考校核(reference)/强制校核(enforce)，默认 enforce；
    - 强度基准优先屈服强度；缺失时仅按抗拉强度/2.5估算并明确标记 estimated=True，
      估算结果在强制模式下不能作为合格依据（由 recommend 转入待核实）；
    - 输入必须为有限数值：负直径/负跨度/负载荷/负截面模量等判为输入无效；负扭矩取幅值。
    """
    check_mode = _check_mode_for_eval(spec, mode)
    if not spec:
        return _strength_result("未校核", "initial", None, note="未要求强度校核，仅做材料初选")
    if check_mode == "initial":
        return _strength_result("未校核", "initial", None, note="普通初选不进行强度校核")
    if not isinstance(spec, dict):
        return _strength_result("输入无效", check_mode, None, errors=["校核条件格式无效"], note="校核条件格式无效")
    if "min_strength_mpa" in spec:
        raw_threshold = spec.get("min_strength_mpa")
        missing, errors = [], []
        if raw_threshold in (None, ""):
            missing.append(STRENGTH_CHECK_LABELS["min_strength_mpa"])
            threshold = None
        else:
            threshold = _finite_number(raw_threshold)
            if threshold is None or threshold <= 0:
                errors.append("最低强度阈值必须为有限正数")
                threshold = None
        if missing or errors:
            return _strength_result("输入无效" if errors else "未校核", check_mode, "threshold",
                                    missing=missing, errors=errors,
                                    note="；".join(errors) if errors else "缺少最低强度阈值")
        basis = (profile or {}).get("strength_basis", "tensile")
        field = "yield_strength_mpa" if basis == "yield" else "tensile_strength_mpa"
        label = "屈服强度" if basis == "yield" else "抗拉强度"
        info = _strength_info(material)
        strength = _finite_number(material.get(field))
        if strength is None or strength <= 0:
            est = None
            if field == "yield_strength_mpa":
                st = _finite_number(material.get("tensile_strength_mpa"))
                if st is not None and st > 0:
                    est = {
                        "value": round(st / 2.5, 2), "formula": "抗拉强度/2.5", "source_value": st,
                        "limitation": "仅作参考，不能作为强制校核合格依据；需补充实测屈服强度",
                    }
            extra = {"estimated": bool(est), "estimate": est}
            if info is not None:
                extra["strength_basis"] = {
                    "field": info["field"], "label": info["label"], "value": round(info["value"], 2),
                    "source_value": info["source_value"], "basis_used": info["basis_used"],
                    "formula": info["formula"], "estimated": info["estimated"],
                }
            if est is not None:
                note = (f"缺少{label}；按抗拉强度/2.5 估算约 {est['value']} MPa，"
                        "仅作参考，不能作为强制校核合格依据")
            else:
                note = f"材料缺少{label}数据"
            return _strength_result("未校核", check_mode, "threshold", missing=[f"材料{label}"], note=note, **extra)
        ok = strength >= threshold
        sc = _strength_result("合格" if ok else "不合格", check_mode, "threshold",
                              note=f"{label} {strength} MPa {'≥' if ok else '<'} 阈值 {threshold} MPa",
                              estimated=False, estimate=None,
                              strength_basis={"field": field, "label": label, "value": strength,
                                              "source_value": strength, "basis_used": "yield" if basis == "yield" else "tensile",
                                              "formula": label, "estimated": False})
        return sc
    ctype = spec.get("type")
    if ctype not in STRENGTH_CHECK_REQUIRED:
        return _strength_result("未校核", check_mode, ctype, missing=["校核类型"], note="缺少校核类型或类型不受支持")
    missing, errors, params = [], [], {}
    for key in STRENGTH_CHECK_REQUIRED[ctype]:
        raw = spec.get(key)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            missing.append(STRENGTH_CHECK_LABELS.get(key, key))
            continue
        f = _finite_number(raw)
        if f is None:
            errors.append(f"{STRENGTH_CHECK_LABELS.get(key, key)}必须为有限数值")
            continue
        if key == "torque_nm":
            if f == 0:
                errors.append("扭矩不能为0")
            else:
                params[key] = abs(f)
        elif f <= 0:
            errors.append(f"{STRENGTH_CHECK_LABELS.get(key, key)}必须大于0")
        else:
            params[key] = f
    if ctype == "shaft_torsion":
        raw_k = spec.get("keyway_factor")
        if raw_k not in (None, ""):
            kf = _finite_number(raw_k)
            if kf is None or kf < 1:
                errors.append("键槽集中系数必须为不小于1的有限数值")
            else:
                params["keyway_factor"] = kf
        else:
            params["keyway_factor"] = 1.0
    elif ctype == "bolt_tension":
        raw_r = spec.get("thread_root_factor")
        if raw_r not in (None, ""):
            rf = _finite_number(raw_r)
            if rf is None or rf <= 0 or rf > 1:
                errors.append("螺纹根部系数必须在(0,1]之间")
            else:
                params["thread_root_factor"] = rf
        else:
            params["thread_root_factor"] = 0.75
    elif ctype == "beam_bending":
        st = _infer_beam_section_type(spec)
        sec = beam_section_modulus(st, width_mm=spec.get("width_mm"), height_mm=spec.get("height_mm"),
                                   diameter_mm=spec.get("diameter_mm"),
                                   outer_diameter_mm=spec.get("outer_diameter_mm"),
                                   inner_diameter_mm=spec.get("inner_diameter_mm"),
                                   section_modulus_mm3=spec.get("section_modulus_mm3"))
        for label in sec["missing"]:
            if label not in missing:
                missing.append(label)
        for err in sec["errors"]:
            if err not in errors:
                errors.append(err)
        if sec["section_modulus_mm3"] is not None:
            params["section_modulus_mm3"] = sec["section_modulus_mm3"]
            params["_beam_skip_w"] = True
        params["section_type"] = sec["section_type"]
        params["section_label"] = sec["label"]
    if errors:
        return _strength_result("输入无效", check_mode, ctype, missing=missing, errors=errors,
                                note="；".join(errors))
    if missing:
        return _strength_result("未校核", check_mode, ctype, missing=missing,
                                note="缺少 " + "、".join(missing))
    info = _strength_info(material)
    if info is None:
        return _strength_result("未校核", check_mode, ctype, missing=["材料强度数据"], note="材料缺少强度参数")
    params.pop("_beam_skip_w", None)
    params["type"] = ctype
    res = run_checks(material, [params])[0]
    basis_meta = {
        "field": info["field"], "label": info["label"], "value": round(info["value"], 2),
        "source_value": info["source_value"], "basis_used": info["basis_used"],
        "formula": info["formula"], "estimated": info["estimated"], "limitation": info["limitation"],
    }
    note = (f"{res.check_item}：计算应力 {res.calculated_stress} MPa、许用应力 {res.allowable_stress} MPa、"
            f"安全系数 {res.safety_factor}（要求 ≥ {params['safety_factor_req']}）")
    if ctype == "beam_bending":
        note += f"；截面：{params.get('section_label','')}，W={round(params['section_modulus_mm3'], 1)} mm³"
    elif res.note:
        note += f"；{res.note}"
    extra = {
        "estimated": res.estimated, "estimate": None,
        "strength_basis": basis_meta,
        "formula": res.formula, "calculated_stress": res.calculated_stress,
        "allowable_stress": res.allowable_stress, "safety_factor": res.safety_factor,
        "required_safety_factor": params["safety_factor_req"],
    }
    if ctype == "beam_bending":
        extra["section_type"] = params.get("section_type")
        extra["section_modulus_mm3"] = round(params["section_modulus_mm3"], 2)
    if res.estimated:
        extra["estimate"] = {
            "value": round(info["value"], 2), "formula": info["formula"], "source_value": info["source_value"],
            "limitation": info["limitation"],
        }
        note += f"；强度基准为估算（{info['formula']}≈{round(info['value'], 2)} MPa），仅作参考，不能作为强制校核合格依据"
    return _strength_result("合格" if res.passed else "不合格", check_mode, ctype, note=note, **extra)

def validate_strength_spec(spec):
    """独立校验校核输入（不依赖具体材料），供桌面在提交前给出一致错误。"""
    if not spec:
        return {"missing": [], "errors": []}
    dummy = {"yield_strength_mpa": 1e12, "tensile_strength_mpa": 1e12}
    sc = evaluate_strength_check(dummy, spec, {"strength_basis": "yield"}, mode="reference")
    return {"missing": list(sc.get("missing") or []), "errors": list(sc.get("errors") or [])}

def strength_check_display(sc):
    """桌面/报告共用的校核状态文本。"""
    sc = sc or {}
    text = sc.get("status") or "未校核"
    if sc.get("estimated"):
        text += "（估算）"
    if sc.get("errors"):
        text += "（输入无效：" + "；".join(str(x) for x in sc["errors"]) + "）"
    elif sc.get("missing"):
        text += "（缺少：" + "、".join(str(x) for x in sc["missing"]) + "）"
    elif sc.get("note"):
        text += "（" + str(sc["note"]) + "）"
    return text

APPLICABILITY_LABELS = {
    "applicable": "适用",
    "conditional": "有条件适用",
    "review": "需复核",
    "unsuitable": "不适用",
}
_FAMILY_NEEDS = {
    "generic": (("tensile_strength_mpa", "抗拉强度"),),
    "shaft": (("yield_strength_mpa", "屈服强度"), ("fatigue_strength_mpa", "疲劳强度")),
    "gear": (("tensile_strength_mpa", "抗拉强度"), ("hardness_hb", "硬度"), ("fatigue_strength_mpa", "疲劳强度")),
    "fastener": (("yield_strength_mpa", "屈服强度"), ("elongation_percent", "延伸率")),
    "spring": (("yield_strength_mpa", "屈服强度"), ("fatigue_strength_mpa", "疲劳强度"), ("elastic_modulus_gpa", "弹性模量")),
    "structure": (("yield_strength_mpa", "屈服强度"), ("elastic_modulus_gpa", "弹性模量")),
    "enclosure": (("elastic_modulus_gpa", "弹性模量"), ("tensile_strength_mpa", "抗拉强度")),
    "guide": (("hardness_hb", "硬度"), ("yield_strength_mpa", "屈服强度")),
    "casting": (("tensile_strength_mpa", "抗拉强度"),),
    "forging": (("yield_strength_mpa", "屈服强度"), ("elongation_percent", "延伸率")),
    "stamping": (("tensile_strength_mpa", "抗拉强度"), ("elongation_percent", "延伸率")),
    "high_temp": (("temperature_max_c", "最高工作温度"), ("yield_strength_mpa", "屈服强度")),
    "low_temp": (("elongation_percent", "延伸率"),),
}
_FAMILY_PROCESS_NOTES = {
    "casting": "铸造工艺性能及内部缺陷控制缺少量化记录，需结合工艺复核",
    "forging": "锻造工艺性能及流线/缺陷控制缺少量化记录，需结合工艺复核",
    "stamping": "冲压成形性能缺少量化记录，需结合牌号、状态与模具工艺复核",
    "guide": "耐磨性为文字类指标，缺少量化磨损数据，需复核表面处理与工况",
    "enclosure": "焊接/铸造/机加工等工艺性能缺少量化数据，需结合制造工艺复核",
    "high_temp": "高温持久/蠕变等长期性能未量化，需复核服役温度与寿命要求",
    "low_temp": "低温冲击韧性缺少量化数据，需复核最低服役温度与冲击要求",
}

def material_applicability(material, profile, result=None):
    """给出材料对当前零件类型的适用性等级、依据与需复核项（第 12 项）。"""
    profile = profile or {}
    key = profile.get("_key") or "generic"
    family_name = profile.get("name") or "通用零件"
    vals = {k: material.get(k) for k in VALUE_FIELDS}
    if "_resolution" in material:
        vals.update(material["_resolution"].get("values") or {})
    result = result or {}
    basis = []
    review = []
    conditional = []
    needs = _FAMILY_NEEDS.get(key, _FAMILY_NEEDS["generic"])
    for field, label in needs:
        value = vals.get(field)
        if value is None:
            review.append(f"缺少{label}数据")
            basis.append(f"{label}未记录，无法确认对{family_name}的适用性")
        else:
            unit = _PARAM_UNITS.get(field, "")
            basis.append(f"{label} {round(value, 3)}{unit}")
    basis_strength = profile.get("strength_basis")
    if basis_strength == "yield":
        sy, su = vals.get("yield_strength_mpa"), vals.get("tensile_strength_mpa")
        if sy is None and su is not None:
            review.append("缺少屈服强度，无法按轴/传动件屈服基准校核")
        elif sy is not None:
            basis.append("以屈服强度为强度基准")
    elif basis_strength == "tensile":
        if vals.get("tensile_strength_mpa") is not None:
            basis.append("以抗拉强度为强度基准")
    if result.get("critical_gaps"):
        missing = "、".join(METRIC_NAMES.get(k, k) for k in result["critical_gaps"])
        review.append(f"关键指标缺失：{missing}")
    if result.get("source_conflicts"):
        review.append("参数来源存在冲突，需人工确认采用值")
    if result.get("condition_status") in ("未知", "混合/需确认"):
        review.append(f"材料状态/热处理条件为“{result['condition_status']}”")
    est = [k for k in (result.get("estimated_fields") or [])
           if k in {"strength", "hardness", "stiffness", "fatigue", "high_temp"}]
    if est:
        conditional.append("含估算强度/硬度等关键数据：" + "、".join(METRIC_NAMES.get(k, k) for k in est))
    note = _FAMILY_PROCESS_NOTES.get(key)
    if note:
        conditional.append(note)
    basis.extend(conditional)
    if review:
        level = "review"
        basis.extend(review)
    elif conditional:
        level = "conditional"
    else:
        level = "applicable"
    if result.get("_rejected_reason"):
        level = "unsuitable"
        basis = [f"硬性条件/校核不满足：{result['_rejected_reason']}"] + basis
    return {"level": level, "label": APPLICABILITY_LABELS[level], "family": key,
            "family_name": family_name, "basis": basis, "review_items": review,
            "conditional_items": conditional}

def recommendation_grade(result):
    """按最终决策分给出 A-D 推荐等级（描述性，不反向修改分数）。

    三层已分别计算：性能分 score、数据质量 data_quality、工程风险 trust。
    等级只对 decision_score 分档，同一缺失/风险不会在等级里再次扣分；
    reasons 仅说明各层扣分来源，供报告解释。
    """
    perf = float(result.get("performance_score", result.get("score")) or 0.0)
    dq = result.get("data_quality")
    if dq is None:
        comp = float(result.get("completeness") or 0.0)
        dq = min(1.0, max(0.0, comp / 100.0))
        src = result.get("source_confidence")
        if isinstance(src, (int, float)):
            dq *= 0.7 + 0.3 * min(1.0, max(0.0, float(src) / 100.0))
        if result.get("estimated_fields"):
            dq *= 0.85
        conflicts = result.get("source_conflicts") or []
        if conflicts:
            dq *= 0.85 ** min(len(conflicts), 2)
        dq = round(max(0.2, min(1.0, dq)), 3)
    dq = float(dq)
    risk = result.get("engineering_risk")
    if risk is None:
        risk = result.get("trust")
    if risk is None:
        risk, _ = _trust_breakdown(result)
    risk = float(risk)
    decision = result.get("decision_score")
    if decision is None:
        decision = perf * dq * risk
    decision = float(decision)

    if decision >= 62:
        level = 3
    elif decision >= 48:
        level = 2
    elif decision >= 25:
        level = 1
    else:
        level = 0

    reasons = []
    if perf < 50:
        reasons.append(f"性能匹配分 {round(perf, 1)}，性能匹配偏低")
    if dq < 0.75:
        src = result.get("source_confidence")
        src_txt = f"，来源可信度 {src}" if isinstance(src, (int, float)) else ""
        reasons.append(f"数据质量系数 {dq:.2f}（完整度 {round(float(result.get('completeness') or 0), 1)}%{src_txt}）")
    if result.get("critical_gaps"):
        reasons.append("关键指标缺失：" + "、".join(METRIC_NAMES.get(k, k) for k in result["critical_gaps"]))
    if result.get("estimated_fields"):
        names = "、".join(METRIC_NAMES.get(k, k) for k in result["estimated_fields"][:3])
        reasons.append("含估算参数：" + names)
    if result.get("source_conflicts"):
        reasons.append("同一参数存在不同来源冲突值，需人工确认")
    if result.get("below_threshold"):
        names = "、".join(b["label"] for b in result["below_threshold"][:3])
        reasons.append(f"低于零件族关键性能下限：{names}，单项高分不宜直接选用")
    if result.get("threshold_gaps"):
        reasons.append("缺少零件族关键性能门槛数据：" + "、".join(
            METRIC_NAMES.get(k, k) for k in result["threshold_gaps"][:3]))
    cond = result.get("condition_status")
    if cond == "未知":
        reasons.append("材料状态/热处理条件未知")
    elif cond == "混合/需确认":
        reasons.append("材料状态/热处理条件混合，需确认")
    elif cond == "未记录":
        reasons.append("材料状态/热处理条件未记录，需确认")
    mstate = result.get("material_state_status")
    if mstate == "多状态需确认":
        reasons.append("存在多条材料状态记录（牌号/热处理/供应/尺寸），需确认选用状态")
    elif mstate == "未记录":
        reasons.append("牌号/热处理/供应/尺寸状态未结构化记录")
    sc = result.get("strength_check") or {}
    if sc:
        status = sc.get("status")
        if status == "输入无效":
            reasons.append("强度校核输入无效")
        elif status == "不合格":
            reasons.append("强度校核不合格，仅可参考")
        elif sc.get("estimated") or status == "估算":
            reasons.append("强度校核依据为估算值")
        elif status == "未校核" and sc.get("check_mode") in ("enforce", "reference"):
            reasons.append("强度校核尚未完成")
    grade_table = (
        ("D", "D（不推荐/信息不足）"),
        ("C", "C（有条件可用）"),
        ("B", "B（推荐，需确认条件）"),
        ("A", "A（优先推荐）"),
    )
    grade, label = grade_table[level]
    return {"grade": grade, "label": label, "level": level,
            "reasons": reasons, "capped": bool(reasons)}

def _metric_diff_text(a, b, limit=2):
    da = {d["metric"]: d for d in a.get("details", [])}
    db = {d["metric"]: d for d in b.get("details", [])}
    ahead, behind = [], []
    for metric in sorted(set(da) | set(db)):
        name = METRIC_NAMES.get(metric, metric)
        xa, xb = da.get(metric), db.get(metric)
        if xa and xb:
            gap = xa["contribution"] - xb["contribution"]
            if abs(gap) < 0.05:
                continue
            text = f"{name}（{xa['score']:.1f} vs {xb['score']:.1f}，贡献差 {gap:+.1f}）"
            (ahead if gap > 0 else behind).append((abs(gap), text, gap))
        elif xa and not xb:
            ahead.append((xa["contribution"], f"{name}（本方有数据，对方缺失）", xa["contribution"]))
        elif xb and not xa:
            behind.append((xb["contribution"], f"{name}（对方有数据，本方缺失）", -xb["contribution"]))
    ahead.sort(reverse=True)
    behind.sort(reverse=True)
    parts = []
    if ahead:
        parts.append("领先项：" + "、".join(x[1] for x in ahead[:limit]))
    if behind:
        parts.append("落后项：" + "、".join(x[1] for x in behind[:limit]))
    return "；".join(parts) or "两者指标贡献接近"

def compare_results(a, b):
    """比较两个结果，解释分差与主要领先/落后指标（第 13 项）；优先用决策分对齐最终排序。"""
    na = a["material"].get("name", "")
    nb = b["material"].get("name", "")
    da, db = a.get("decision_score"), b.get("decision_score")
    if da is not None and db is not None:
        sa, sb, label = da, db, "决策分"
    else:
        sa = a.get("rank_score", a.get("score", 0.0))
        sb = b.get("rank_score", b.get("score", 0.0))
        label = "综合排序分"
    gap = sa - sb
    relation = "领先" if gap > 0 else ("落后" if gap < 0 else "持平")
    return (f"{na} 相对 {nb} {label}{relation} {abs(gap):.2f} 分（{sa:.2f} vs {sb:.2f}）；"
            + _metric_diff_text(a, b) + "。")

def recommend(db_path=DB_PATH, weights_path=WEIGHTS_PATH, req=None, top=None):
    """返回 (ranked, pending, rejected, weights)。

    先按硬性条件分流，再执行强度校核（强制模式不合格/输入无效→rejected，缺数据/仅估算→pending），
    最后才评分排序。ranked 中附带 strength_check、材料条件/来源元数据；填写零件体积或质量时，
    三类结果还会附带 economics（单件材料成本估算，统一单位，不改变排序）。top=None 时不截断。
    """
    if req is None: req = {}
    weights = load_weights(weights_path)
    profile = get_part_profile((req or {}).get("part_type", ""))
    eco_inputs = economics_inputs(req)
    materials = get_materials(db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        records = _source_model(materials, conn)
        views = [_material_view(m, rec) for m, rec in zip(materials, records)]
        kept, pending, rejected = hard_filter(views, req, conn=conn, profile=profile, records=records)
        spec = req.get("strength_check")
        mode = strength_check_mode(req, spec)
        # 同一次推荐内，同一材料+同一校核条件的结果唯一，避免筛选与收尾两处重复校核
        sc_cache = {}
        spec_key = json.dumps(spec, sort_keys=True) if spec is not None else None
        def _check(m):
            ckey = (id(m), spec_key, mode)
            hit = sc_cache.get(ckey)
            if hit is None:
                hit = evaluate_strength_check(m, spec, profile, mode=mode)
                sc_cache[ckey] = hit
            return hit
        extra_pending, extra_rejected = [], []
        new_kept = []
        for m in kept:
            if not spec or mode == "initial":
                new_kept.append(m)
                continue
            sc = _check(m)
            if mode == "reference":
                new_kept.append(m)
                continue
            if sc["status"] == "合格" and not sc.get("estimated"):
                new_kept.append(m)
            elif sc["status"] == "输入无效":
                extra_rejected.append({"material": m, "reason": "强度校核输入无效：" + sc["note"],
                                       "unknowns": [], "strength_check": sc})
            elif sc.get("estimated"):
                extra_pending.append({"material": m, "reason": "强度校核仅得到估算结果，需补充实测强度后再判定",
                                      "unknowns": [sc["note"]], "strength_check": sc})
            elif sc["status"] == "未校核":
                extra_pending.append({"material": m, "reason": "强度校核待补充数据：" + sc["note"],
                                      "unknowns": sc.get("missing") or [], "strength_check": sc})
            else:
                extra_rejected.append({"material": m, "reason": "强度校核不合格：" + sc["note"],
                                       "unknowns": [], "strength_check": sc})
        kept = new_kept
        pending = list(pending) + extra_pending
        rejected = list(rejected) + extra_rejected
        attach_economics(pending, eco_inputs)
        attach_economics(rejected, eco_inputs)
        kept_records = [v["_resolution"] for v in kept]
        ranked, w = score_materials(kept, req, weights, conn=conn, profile=profile, records=kept_records)
        attach_economics(ranked, eco_inputs)
    finally:
        conn.close()
    for item in ranked:
        sc = _check(item["material"])
        item["strength_check"] = sc
        if mode == "reference" and sc.get("estimated"):
            msg = "强度依据为估算值，仅供参考，不作为强制合格依据"
            if msg not in item.setdefault("warnings", []):
                item["warnings"].append(msg)
        _apply_trust(item)
        item["recommendation_grade"] = recommendation_grade(item)
        item["applicability"] = material_applicability(item["material"], profile, item)
    # #6 信任门控重排：用 decision_score 作为最终推荐顺序，避免高综合分但低可信材料排在第一位。
    ranked.sort(key=lambda x: (-(x.get("decision_score") or 0.0), -x["rank_score"], -x["score"],
                               x["material"].get("name", "")))
    for i, item in enumerate(ranked):
        item["decision_rank"] = i + 1
        if i == 0 and len(ranked) > 1:
            item["comparison_text"] = "与第2名：" + compare_results(item, ranked[1])
        elif i > 0:
            item["comparison_text"] = f"与第{i}名：" + compare_results(item, ranked[i - 1])
        else:
            item["comparison_text"] = "当前仅有一个通过筛选的候选材料"
    for item in pending:
        if "strength_check" not in item:
            item["strength_check"] = evaluate_strength_check(item["material"], spec, profile, mode=mode)
        item["applicability"] = material_applicability(
            item["material"], profile,
            {"condition_status": (item["material"].get("_resolution") or {}).get("condition_status"),
             "_pending_reason": item.get("reason")},
        )
        if item["applicability"]["level"] in ("applicable", "conditional"):
            item["applicability"]["level"] = "review"
            item["applicability"]["label"] = APPLICABILITY_LABELS["review"]
            item["applicability"]["review_items"].append(item.get("reason", "存在待核实条件"))
    for item in rejected:
        if "strength_check" not in item:
            item["strength_check"] = evaluate_strength_check(item["material"], spec, profile, mode=mode)
        item["applicability"] = material_applicability(
            item["material"], profile, {"_rejected_reason": item.get("reason", "")},
        )
    return (ranked if top is None else ranked[:top]), pending, rejected, w

def weight_sensitivity(db_path=DB_PATH, weights_path=WEIGHTS_PATH, req=None, top=5, seed=7, samples=None, conn=None):
    """#7 权重敏感性：对每个可量化指标做 ±1 整数扰动与多轮随机扰动，估计排名稳定性。

    仅在硬性筛选通过的候选集内重排，输出 Top-1 稳定率、Top-k 重合率、Spearman 相关、
    最敏感指标等；app 权重为 1~5 整数，故扰动采用 ±1 取整、贴合实际调权操作。
    """
    import random
    req = req or {}
    weights = load_weights(weights_path)
    profile = get_part_profile(req.get("part_type", ""))
    materials = get_materials(db_path)
    own = conn is None
    conn = conn or sqlite3.connect(str(db_path))
    try:
        records = _source_model(materials, conn)
        views = [_material_view(m, rec) for m, rec in zip(materials, records)]
        kept, _, _ = hard_filter(views, req, conn=conn, profile=profile, records=records)
        kept_records = [v.get("_resolution") for v in kept]
        base_ranked, _ = score_materials(kept, req, weights, conn=conn, profile=profile, records=kept_records)

        def _names(ranked_list):
            ordered = sorted(ranked_list, key=lambda it: (
                -(it.get("decision_score") if it.get("decision_score") is not None else it.get("rank_score", 0.0)),
                -it.get("rank_score", 0.0), it["material"].get("name", "")))
            return [it["material"].get("name", "") for it in ordered]

        base_order = _names(base_ranked)
        n = len(base_order)
        if n < 2:
            return {"candidates": n, "top1_stability": 1.0, "top_overlap": 1.0, "spearman": 1.0,
                    "most_influential": None, "per_metric": {}, "samples": 0,
                    "stability_label": "样本不足", "note": "候选不足 2 项，无法评估排名稳定性"}
        k = min(top, n)
        base_top = base_order[:k]
        base_pos = {nm: i for i, nm in enumerate(base_order)}
        numeric_w = {kk: vv for kk, vv in effective_weights(req, weights, profile).items() if vv > 0}

        def order_for(overrides):
            r = dict(req)
            wmap = dict(req.get("weights") or {})
            wmap.update(overrides or {})
            r["weights"] = wmap
            ranked, _ = score_materials(kept, r, weights, conn=conn, profile=profile, records=kept_records)
            return _names(ranked)

        def spearman(order):
            pos = {nm: i for i, nm in enumerate(order)}
            d2 = sum((base_pos[nm] - pos.get(nm, n - 1)) ** 2 for nm in base_order)
            return 1 - 6 * d2 / (n * (n * n - 1)) if n > 1 else 1.0

        per_metric = {}
        for metric, weight in numeric_w.items():
            flips, overlaps = 0, []
            for new in sorted({max(1, int(round(weight)) - 1), min(5, int(round(weight)) + 1)}):
                if new == int(round(weight)):
                    continue
                o = order_for({metric: new})
                if o and o[0] != base_order[0]:
                    flips += 1
                overlaps.append(len(set(o[:k]) & set(base_top)) / k)
            per_metric[metric] = {"flips": flips, "avg_top_overlap": round(sum(overlaps)/len(overlaps), 3) if overlaps else 1.0}

        rng = random.Random(seed)
        runs = samples if samples else max(8, min(40, 6 * n))
        metric_keys = list(numeric_w)
        flip1, overlap_sum, rho_sum = 0, 0.0, 0.0
        for _ in range(runs):
            ov = {}
            for m in metric_keys:
                step = rng.choice([-1, 0, 1]) if rng.random() < 0.7 else 0
                ov[m] = max(1, min(5, int(round(numeric_w[m])) + step))
            o = order_for(ov)
            if o and o[0] != base_order[0]:
                flip1 += 1
            overlap_sum += len(set(o[:k]) & set(base_top)) / k
            rho_sum += spearman(o)
        top1_stability = 1 - flip1 / runs
        most = max(per_metric, key=lambda m: per_metric[m]["flips"]) if per_metric else None
        return {"candidates": n, "top_k": k, "samples": runs,
                "top1_stability": round(top1_stability, 3),
                "top_overlap": round(overlap_sum / runs, 3),
                "spearman": round(rho_sum / runs, 3),
                "most_influential": most,
                "most_influential_label": METRIC_NAMES.get(most, most) if most else None,
                "most_influential_flips": per_metric.get(most, {}).get("flips") if most else None,
                "per_metric": per_metric,
                "stability_label": ("稳定" if top1_stability >= 0.8 else "较敏感" if top1_stability >= 0.5 else "敏感-需复核")}
    finally:
        if own:
            conn.close()


def _mo_num_text(value, digits=6):
    if value is None:
        return "—"
    return f"{float(value):.{digits}g}"


def _mo_cost_text(value, basis):
    if value is None:
        return "—"
    if basis == "part_cost":
        return f"{_mo_num_text(value)} 元/件"
    if basis == "unit_price":
        return f"{_mo_num_text(value)} 元/kg"
    return _mo_num_text(value)


def _mo_mass_text(value, basis):
    if value is None:
        return "—"
    if basis == "net_mass":
        return f"{_mo_num_text(value)} kg"
    if basis == "density":
        return f"{_mo_num_text(value)} g/cm³"
    return _mo_num_text(value)


def _mo_relative_lower_score(value, lo, hi, log=False):
    if value is None or lo is None or hi is None:
        return None
    if hi - lo <= 1e-12:
        return 100.0
    if log and lo > 0 and hi > 0 and value > 0:
        lv, llo, lhi = math.log10(value), math.log10(lo), math.log10(hi)
        if lhi - llo > 1e-12:
            return round(max(0.0, min(100.0, 100.0 * (lhi - lv) / (lhi - llo))), 1)
    return round(max(0.0, min(100.0, 100.0 * (hi - value) / (hi - lo))), 1)


def _mo_critical_metrics(profile):
    floors = _floors_for(profile)
    critical = set((profile or {}).get("critical_metrics", [])) | set(floors)
    if (profile or {}).get("strength_basis"):
        critical.add("strength")
    return critical


def _mo_key_performance(item, profile):
    critical = _mo_critical_metrics(profile)
    used, ws, ew = [], 0.0, 0.0
    for d in item.get("details") or []:
        metric = d.get("metric")
        if metric not in critical:
            continue
        score = _num(d.get("score"))
        if score is None:
            continue
        weight = _num(d.get("weight"))
        weight = weight if weight and weight > 0 else 1.0
        used.append(metric)
        ws += score * weight
        ew += weight
    raw = ws / ew if ew > 0 else (_num(item.get("score")) or 0.0)
    return round(max(0.0, min(100.0, raw)), 1), [METRIC_NAMES.get(k, k) for k in used]


def _mo_credibility(item, dq):
    tf = item.get("trust_factors")
    if not isinstance(tf, dict):
        _, tf = _trust_breakdown(item)
    condition = item.get("condition_status")
    if condition in (None, "", "未记录"):
        cond_factor = 0.9
    elif condition == "未知":
        cond_factor = 0.65
    elif condition == "混合/需确认":
        cond_factor = 0.85
    else:
        cond_factor = 1.0
    mstate = item.get("material_state_status")
    if mstate in (None, "", "未记录"):
        mstate_factor = 0.9
    elif mstate == "多状态需确认":
        mstate_factor = 0.85
    else:
        mstate_factor = 1.0
    extra = float(tf.get("below_threshold", 1.0)) * float(tf.get("strength_check", 1.0))
    return round(max(0.0, min(100.0, 100.0 * float(dq) * cond_factor * mstate_factor * extra)), 1)


def _mo_state_clear(record):
    return (record["condition_status"] not in ("未记录", "未知", "混合/需确认")
            and record["material_state_status"] not in ("未记录", "多状态需确认"))


def multi_objective_analysis(results, req=None):
    """多目标推荐（补充视角）：不改变 ranked 的决策分排序。

    目标口径：
    - 性能 performance = 匹配分 score（0–100，固定工程目标区间，越高越好）。
    - 成本 cost / 质量 mass：全池只采用一种口径，避免混比。任一候选有经济性单件材料成本时
      统一用单件材料成本（元/件），否则有参考单价时统一用单价（元/kg）；任一候选有净质量
      （零件体积×材料密度）时统一用单件净质量（kg），否则有密度时统一用密度（g/cm³）。
    - 成本分/质量分为候选池内相对 0–100（越高越优），成本按 log10 归一以缓解极端价差。
    - 可信度 credibility = 数据质量系数 × 材料状态清晰度 × 下限/校核风险（0–100）。
    - 关键性能 key_performance = 零件族关键指标（关键项+性能下限+强度基准）的加权归一化分。
    - 综合均衡 balanced = 性能、成本分、可信度等权平均（无成本数据时只平均后两项）。

    类别仅在满足硬性条件的候选（results）内产生；经济型/轻量化优先关键数据齐全的候选，
    高可信度优先关键数据完整、无估算/来源冲突且状态清晰的候选，不足时回退并在 note 注明。
    帕累托前沿优先纳入口径完整、可信的候选（关键数据齐全、无估算/来源冲突）；
    在其上保留性能↑/成本↓/质量↓三维互不支配的候选，无齐全候选时回退并注明。
    所有输出均为可 JSON 序列化的基础类型，不修改传入的结果对象。
    """
    req = req or {}
    items = [r for r in (results or []) if isinstance(r, dict)]
    profile = get_part_profile(req.get("part_type", ""))
    records = []
    for item in items:
        m = item.get("material") or {}
        resolved = item.get("resolved_values") or {}

        def pick_num(*vals):
            for v in vals:
                n = _num(v)
                if n is not None:
                    return n
            return None

        perf = _num(item.get("score"))
        perf = round(max(0.0, min(100.0, perf)), 1) if perf is not None else 0.0
        dq_val = item.get("data_quality")
        if dq_val is None:
            dq_val, _ = _data_quality_breakdown(item)
        dq_val = float(dq_val)
        key_perf, key_names = _mo_key_performance(item, profile)
        price = pick_num(resolved.get("price_cny_per_kg"), item.get("price_cny_per_kg"),
                         m.get("price_cny_per_kg"))
        density = pick_num(resolved.get("density_g_cm3"), item.get("density_g_cm3"),
                           m.get("density_g_cm3"))
        eco = item.get("economics") if isinstance(item.get("economics"), dict) else {}
        eco_cost = _num(eco.get("material_cost_cny"))
        eco_net_mass = None
        if eco.get("net_mass_kg") is not None and eco.get("mass_source") == "零件体积×材料密度":
            eco_net_mass = _num(eco.get("net_mass_kg"))
        grade_info = item.get("recommendation_grade") or {}
        dscore = _num(item.get("decision_score"))
        if dscore is None:
            dscore = _num(item.get("rank_score"))
        if dscore is None:
            dscore = perf
        records.append({
            "item": item, "name": m.get("name") or "", "grade": m.get("grade") or "",
            "decision_rank": item.get("decision_rank"), "decision_score": dscore,
            "grade_label": grade_info.get("label") or grade_info.get("grade") or "",
            "performance": perf, "data_quality": round(dq_val, 3),
            "credibility": _mo_credibility(item, dq_val),
            "key_performance": key_perf, "key_metrics_used": key_names,
            "critical_completeness": item.get("critical_completeness"),
            "cost_raw": None, "cost_basis": "unavailable", "cost_label": None,
            "mass_raw": None, "mass_basis": "unavailable", "mass_label": None,
            "critical_gaps": list(item.get("critical_gaps") or []),
            "source_conflicts": list(item.get("source_conflicts") or []),
            "estimated_fields": list(item.get("estimated_fields") or []),
            "below_threshold": list(item.get("below_threshold") or []),
            "condition_status": item.get("condition_status") or "未记录",
            "material_state_status": item.get("material_state_status") or "未记录",
            "_price": price, "_density": density, "_eco_cost": eco_cost,
            "_eco_net_mass": eco_net_mass, "_has_eco": bool(eco),
        })

    # 成本与质量各自在全池只采用一种口径，避免元/件与元/kg、净质量与密度混比。
    has_economics = any(r["_has_eco"] for r in records)
    if any(r["_eco_cost"] is not None for r in records):
        cost_basis_global, cost_label_global = "part_cost", "材料成本(元/件)"
        for r in records:
            if r["_eco_cost"] is not None:
                r["cost_raw"], r["cost_basis"], r["cost_label"] = (
                    float(r["_eco_cost"]), cost_basis_global, cost_label_global)
    elif any(r["_price"] is not None for r in records):
        cost_basis_global, cost_label_global = "unit_price", "参考单价(元/kg)"
        for r in records:
            if r["_price"] is not None:
                r["cost_raw"], r["cost_basis"], r["cost_label"] = (
                    float(r["_price"]), cost_basis_global, cost_label_global)
    else:
        cost_basis_global, cost_label_global = "unavailable", "成本（无数据）"

    if any(r["_eco_net_mass"] is not None for r in records):
        mass_basis_global, mass_label_global = "net_mass", "单件净质量(kg)"
        for r in records:
            if r["_eco_net_mass"] is not None:
                r["mass_raw"], r["mass_basis"], r["mass_label"] = (
                    float(r["_eco_net_mass"]), mass_basis_global, mass_label_global)
    elif any(r["_density"] is not None for r in records):
        mass_basis_global, mass_label_global = "density", "密度(g/cm³)"
        for r in records:
            if r["_density"] is not None:
                r["mass_raw"], r["mass_basis"], r["mass_label"] = (
                    float(r["_density"]), mass_basis_global, mass_label_global)
    else:
        mass_basis_global, mass_label_global = "unavailable", "质量（无数据）"

    for r in records:
        for key in ("_price", "_density", "_eco_cost", "_eco_net_mass", "_has_eco"):
            r.pop(key, None)

    cost_pool = [r["cost_raw"] for r in records if r["cost_raw"] is not None]
    mass_pool = [r["mass_raw"] for r in records if r["mass_raw"] is not None]
    cost_min = min(cost_pool) if cost_pool else None
    cost_max = max(cost_pool) if cost_pool else None
    mass_min = min(mass_pool) if mass_pool else None
    mass_max = max(mass_pool) if mass_pool else None
    log_cost = bool(cost_pool) and cost_min > 0
    for r in records:
        r["cost_score"] = _mo_relative_lower_score(r["cost_raw"], cost_min, cost_max, log=log_cost)
        r["mass_score"] = _mo_relative_lower_score(r["mass_raw"], mass_min, mass_max, log=False)
    has_cost = bool(cost_pool)
    for r in records:
        components = [r["performance"], r["credibility"]]
        if has_cost:
            components.append(r["cost_score"] if r["cost_score"] is not None else 0.0)
        r["balanced"] = round(sum(components) / len(components), 1)

    def objectives_of(r):
        return {
            "performance": r["performance"], "cost": r["cost_raw"],
            "cost_score": r["cost_score"], "cost_label": r["cost_label"] or "",
            "mass": r["mass_raw"], "mass_score": r["mass_score"],
            "mass_label": r["mass_label"] or "", "credibility": r["credibility"],
            "key_performance": r["key_performance"], "balanced": r["balanced"],
        }

    def pick(r, rank, reason):
        return {
            "category_rank": rank, "name": r["name"], "grade": r["grade"],
            "decision_rank": r["decision_rank"], "decision_score": r["decision_score"],
            "match_score": r["performance"], "grade_label": r["grade_label"],
            "objectives": objectives_of(r), "reason": reason,
        }

    def balanced_reason(r):
        if has_cost:
            cost_bit = (f"成本分 {_mo_num_text(r['cost_score'])}（{_mo_cost_text(r['cost_raw'], r['cost_basis'])}）"
                        if r["cost_score"] is not None else "成本分 0（缺少成本依据）")
        else:
            cost_bit = "成本未计入（无成本数据）"
        return (f"综合均衡分 {_mo_num_text(r['balanced'])}（性能 {_mo_num_text(r['performance'])}、"
                f"{cost_bit}、可信度 {_mo_num_text(r['credibility'])}）；"
                f"决策分 {_mo_num_text(r['decision_score'])}")

    def cost_reason(r):
        if r["cost_basis"] == "part_cost":
            prefix = f"单件材料成本 {_mo_cost_text(r['cost_raw'], r['cost_basis'])}"
        elif has_economics:
            prefix = (f"参考单价 {_mo_cost_text(r['cost_raw'], r['cost_basis'])}"
                      "（经济性输入未能估算单件材料成本，暂按单价对比）")
        else:
            prefix = f"参考单价 {_mo_cost_text(r['cost_raw'], r['cost_basis'])}（未填零件体积/质量，按单价对比）"
        return (f"{prefix}（成本分 {_mo_num_text(r['cost_score'])}）；"
                f"可信度 {_mo_num_text(r['credibility'])}、决策分 {_mo_num_text(r['decision_score'])}")

    def perf_reason(r):
        names = r["key_metrics_used"]
        metric_txt = "、".join(names[:5]) + ("…" if len(names) > 5 else "") if names else "无关键指标明细，按匹配分"
        return (f"关键性能得分 {_mo_num_text(r['key_performance'])}（{metric_txt}）；"
                f"匹配分 {_mo_num_text(r['performance'])}、决策分 {_mo_num_text(r['decision_score'])}")

    def mass_reason(r):
        if r["mass_basis"] == "net_mass":
            prefix = f"单件净质量 {_mo_mass_text(r['mass_raw'], r['mass_basis'])}（质量分 {_mo_num_text(r['mass_score'])}）"
        else:
            prefix = f"密度 {_mo_mass_text(r['mass_raw'], r['mass_basis'])}（等体积更轻；质量分 {_mo_num_text(r['mass_score'])}）"
        return f"{prefix}；可信度 {_mo_num_text(r['credibility'])}、决策分 {_mo_num_text(r['decision_score'])}"

    def conf_reason(r):
        crit = "—" if r["critical_completeness"] is None else f"{_mo_num_text(r['critical_completeness'])}%"
        return (f"可信度评分 {_mo_num_text(r['credibility'])}（数据质量 {_mo_num_text(r['data_quality'])}、"
                f"关键完整度 {crit}、条件状态 {r['condition_status']}、材料状态 {r['material_state_status']}）；"
                f"决策分 {_mo_num_text(r['decision_score'])}")

    categories = []

    def add_category(key, label, description, pool, sort_key, reason_fn, note=""):
        ordered = sorted(pool, key=sort_key)
        category_picks = [pick(r, i, reason_fn(r))
                          for i, r in enumerate(ordered[:MULTI_OBJECTIVE_CATEGORY_LIMIT], 1)]
        categories.append({"key": key, "label": label, "description": description,
                           "picks": category_picks, "eligible": len(pool), "note": note})

    for key, label, desc in MULTI_OBJECTIVE_CATEGORIES:
        if key == "balanced":
            note = ""
            if has_cost and any(r["cost_raw"] is None for r in records):
                missing = sum(1 for r in records if r["cost_raw"] is None)
                note = f"{missing} 种候选缺少成本依据，综合均衡分中成本项按 0 分计。"
            elif not has_cost and records:
                note = "未取得任何成本数据，综合均衡分按性能与可信度等权平均。"
            add_category(key, label, desc, records,
                         lambda r: (-r["balanced"], -(r["decision_score"] or 0), -r["credibility"], r["name"]),
                         balanced_reason, note)
        elif key == "economic":
            priced = [r for r in records if r["cost_raw"] is not None]
            credible = [r for r in priced if not r["critical_gaps"]]
            pool = credible or priced
            bits = []
            if not records:
                bits.append("无通过硬性筛选的候选。")
            elif not priced:
                bits.append("所有候选均缺少成本依据（参考单价或单件材料成本），未给出经济型推荐。")
            else:
                if credible and len(credible) < len(priced):
                    bits.append(f"优先在关键数据齐全且有成本数据的 {len(credible)} 种候选中排序"
                                f"（其余 {len(priced) - len(credible)} 种有成本依据但存在关键数据缺口，未作为主推）。")
                elif not credible:
                    bits.append(f"没有关键数据齐全的成本候选，暂按全部 {len(priced)} 种有成本数据的候选排序，"
                                "使用前需核实关键数据缺口。")
                if cost_basis_global == "unit_price":
                    if has_economics:
                        bits.append("已填写经济性输入但无法估算单件材料成本（缺少密度/单价），"
                                    "经济型暂按参考单价（元/kg）对比；补齐数据后可改按单件材料成本对比。")
                    else:
                        bits.append("未填写零件体积/质量，经济型按参考单价（元/kg）对比；填写后可改按单件材料成本对比。")
                if len(priced) < len(records):
                    bits.append(f"{len(records) - len(priced)} 种候选缺少成本依据，未参与经济型排序。")
            add_category(key, label, desc, pool,
                         lambda r: (r["cost_raw"], -(r["decision_score"] or 0), -r["credibility"], r["name"]),
                         cost_reason, " ".join(bits))
        elif key == "high_performance":
            clean = [r for r in records if not r["critical_gaps"]]
            pool = clean or records
            note = ""
            if records and not clean:
                note = "没有关键数据齐全的候选，以下按现有数据的关键性能得分排序，需补齐关键数据后复核。"
            elif len(clean) < len(records):
                note = f"优先在无关键数据缺口的 {len(clean)} 种候选中排序（其余 {len(records) - len(clean)} 种存在关键数据缺口）。"
            add_category(key, label, desc, pool,
                         lambda r: (-r["key_performance"], -(r["decision_score"] or 0), -r["credibility"], r["name"]),
                         perf_reason, note)
        elif key == "lightweight":
            mass_ready = [r for r in records if r["mass_raw"] is not None]
            credible = [r for r in mass_ready if not r["critical_gaps"]]
            pool = credible or mass_ready
            bits = []
            if not records:
                bits.append("无通过硬性筛选的候选。")
            elif not mass_ready:
                bits.append("所有候选均缺少密度/质量数据，未给出轻量化推荐。")
            else:
                if credible and len(credible) < len(mass_ready):
                    bits.append(f"优先在关键数据齐全且有密度/质量数据的 {len(credible)} 种候选中排序"
                                f"（其余 {len(mass_ready) - len(credible)} 种有质量数据但存在关键数据缺口，未作为主推）。")
                elif not credible:
                    bits.append(f"没有关键数据齐全的轻量化候选，暂按全部 {len(mass_ready)} 种有质量数据的候选排序，"
                                "使用前需核实关键数据缺口。")
                if mass_basis_global == "density":
                    bits.append("未填写零件体积（或净质量不可直接比较），轻量化按密度（等体积下质量更轻）对比；"
                                "填写体积后可改按单件净质量对比。")
                if len(mass_ready) < len(records):
                    bits.append(f"{len(records) - len(mass_ready)} 种候选缺少密度/质量数据，未参与轻量化排序。")
            add_category(key, label, desc, pool,
                         lambda r: (r["mass_raw"], -r["credibility"], -(r["decision_score"] or 0), r["name"]),
                         mass_reason, " ".join(bits))
        elif key == "high_confidence":
            clean = [r for r in records
                     if not r["critical_gaps"] and not r["source_conflicts"] and not r["estimated_fields"]]
            clear = [r for r in clean if _mo_state_clear(r)]
            pool = clear or clean or records
            bits = []
            if not records:
                bits.append("无通过硬性筛选的候选。")
            elif clear:
                bits.append(f"优先在关键数据完整、无估算/来源冲突且材料条件与状态清晰的 {len(clear)} 种候选中排序。")
                if len(clean) > len(clear):
                    bits.append(f"另有 {len(clean) - len(clear)} 种关键数据完整但条件状态或材料状态未明确，未作为主推。")
            elif clean:
                bits.append(f"关键数据完整且无估算/来源冲突的候选有 {len(clean)} 种，但条件状态或材料状态均未明确；"
                            "以下按可信度评分排序，建议先核实材料状态。")
            else:
                bits.append("没有关键数据完整且无估算/来源冲突的候选，以下按可信度评分排序，需核对缺失项。")
            add_category(key, label, desc, pool,
                         lambda r: (-r["credibility"], -(r["critical_completeness"] or 0),
                                    -(r["decision_score"] or 0), r["name"]),
                         conf_reason, " ".join(bits))

    ready = [r for r in records if r["cost_raw"] is not None and r["mass_raw"] is not None]
    verified = [r for r in ready
                if not r["critical_gaps"] and not r["source_conflicts"] and not r["estimated_fields"]]
    eligible = verified or ready
    groups = {}
    for r in eligible:
        key = (round(r["performance"], 2), round(r["cost_raw"], 4), round(r["mass_raw"], 4))
        group = groups.get(key)
        if group is None:
            groups[key] = {"perf": key[0], "cost": key[1], "mass": key[2], "rec": r, "count": 1}
        else:
            group["count"] += 1
            rep = group["rec"]
            if (r["decision_score"], r["credibility"]) > (rep["decision_score"], rep["credibility"]):
                group["rec"] = r
    points = list(groups.values())

    def dominates(a, b):
        return (a["perf"] >= b["perf"] and a["cost"] <= b["cost"] and a["mass"] <= b["mass"]
                and (a["perf"] > b["perf"] or a["cost"] < b["cost"] or a["mass"] < b["mass"]))

    front_points = [p for p in points if not any(dominates(q, p) for q in points if q is not p)]
    max_perf = max((p["perf"] for p in front_points), default=None)
    min_cost = min((p["cost"] for p in front_points), default=None)
    min_mass = min((p["mass"] for p in front_points), default=None)
    max_bal = max((p["rec"]["balanced"] for p in front_points), default=None)

    def advantages(p):
        adv = []
        if p["perf"] == max_perf:
            adv.append("性能最高")
        if p["cost"] == min_cost:
            adv.append("成本最低")
        if p["mass"] == min_mass:
            adv.append("最轻")
        if p["rec"]["balanced"] == max_bal:
            adv.append("综合均衡最佳")
        if not adv:
            adv.append("性能/成本/质量折中")
        return adv

    front_points.sort(key=lambda p: (-p["rec"]["balanced"], -(p["rec"]["decision_score"] or 0), p["rec"]["name"]))
    front = []
    for i, p in enumerate(front_points, 1):
        r = p["rec"]
        adv = advantages(p)
        summary = (f"性能 {_mo_num_text(p['perf'])}、成本 {_mo_cost_text(p['cost'], r['cost_basis'])}、"
                   f"质量 {_mo_mass_text(p['mass'], r['mass_basis'])}；优势：{'、'.join(adv)}；"
                   f"决策分 {_mo_num_text(r['decision_score'])}")
        front.append({
            "pareto_rank": i, "name": r["name"], "grade": r["grade"],
            "decision_rank": r["decision_rank"], "decision_score": r["decision_score"],
            "grade_label": r["grade_label"],
            "performance": p["perf"], "cost": p["cost"], "cost_basis": r["cost_basis"],
            "cost_text": _mo_cost_text(p["cost"], r["cost_basis"]),
            "mass": p["mass"], "mass_basis": r["mass_basis"],
            "mass_text": _mo_mass_text(p["mass"], r["mass_basis"]),
            "balanced": r["balanced"], "credibility": r["credibility"],
            "key_performance": r["key_performance"],
            "advantages": adv, "same_objectives_count": p["count"], "summary": summary,
        })

    extremes = {}
    if front:
        hit_p = next(e for e in front if e["performance"] == max(e["performance"] for e in front))
        hit_c = next(e for e in front if e["cost"] == min(e["cost"] for e in front))
        hit_m = next(e for e in front if e["mass"] == min(e["mass"] for e in front))
        hit_b = next(e for e in front if e["balanced"] == max(e["balanced"] for e in front))
        extremes = {
            "performance": {"name": hit_p["name"], "grade": hit_p["grade"],
                            "text": _mo_num_text(hit_p["performance"])},
            "cost": {"name": hit_c["name"], "grade": hit_c["grade"], "text": hit_c["cost_text"]},
            "mass": {"name": hit_m["name"], "grade": hit_m["grade"], "text": hit_m["mass_text"]},
            "balanced": {"name": hit_b["name"], "grade": hit_b["grade"],
                         "text": _mo_num_text(hit_b["balanced"])},
        }

    pareto_notes = []
    excluded_missing = len(records) - len(ready)
    excluded_unverified = len(ready) - len(eligible)
    if not ready:
        if not records:
            pareto_notes.append("无通过硬性筛选的候选，无法计算帕累托前沿。")
        else:
            pareto_notes.append("缺少成本或质量数据，无法计算帕累托前沿。")
    else:
        if verified:
            pareto_notes.append(
                f"帕累托前沿优先仅纳入关键数据齐全、无估算/来源冲突且有成本/质量数据的 {len(eligible)} 种候选；"
                "在其上保留性能（越高越好）、成本（越低越好）、质量（越低越好）上不被其他候选全面占优的材料；"
                "同一目标组合仅保留决策分较高者。")
            if excluded_unverified:
                pareto_notes.append(f"{excluded_unverified} 种候选虽有成本/质量数据，但存在关键数据缺口、估算字段或来源冲突，"
                                    "未纳入前沿。")
        else:
            pareto_notes.append("没有关键数据齐全、无估算/来源冲突的候选；前沿暂在全部有成本/质量数据的候选中计算，"
                                "使用前需核实关键数据。")
            pareto_notes.append("帕累托前沿保留在性能（越高越好）、成本（越低越好）、质量（越低越好）上"
                                "不被其他候选全面占优的材料；同一目标组合仅保留决策分较高者。")
        if excluded_missing:
            pareto_notes.append(f"{excluded_missing} 种候选因缺少成本或质量数据未参与。")
    critical_names = [METRIC_NAMES.get(k, k) for k in sorted(_mo_critical_metrics(profile))]
    objectives = {
        "performance": {"label": "性能", "field": "score", "direction": "max",
                        "scale": "匹配分 0–100（固定工程目标区间）"},
        "cost": {"label": "成本", "direction": "min", "basis": cost_basis_global,
                 "value_label": cost_label_global,
                 "scale": "候选池内相对 0–100，越高越省成本" + ("（log10 归一）" if log_cost else ""),
                 "available": len(cost_pool)},
        "mass": {"label": "质量（轻量化）", "direction": "min", "basis": mass_basis_global,
                 "value_label": mass_label_global,
                 "scale": "候选池内相对 0–100，越高越轻", "available": len(mass_pool)},
        "credibility": {"label": "可信度评分", "direction": "max",
                        "scale": "0–100 = 数据质量系数 × 材料状态清晰度 × 下限/校核风险"},
        "key_performance": {"label": "关键性能得分", "direction": "max",
                            "scale": "0–100 = 零件族关键指标加权归一化分（无关键指标明细时取匹配分）",
                            "key_metrics": critical_names},
        "balanced": {"label": "综合均衡分", "direction": "max",
                     "scale": ("性能、成本分、可信度等权平均（成本分缺失按 0 计）" if has_cost
                               else "性能与可信度等权平均（无成本数据）")},
    }
    notes = ["多目标推荐仅作为补充视角，不改变决策分排序；经济型/轻量化/高可信度与帕累托前沿优先关键数据齐全、"
             "无估算/来源冲突的候选，无齐全候选时才回退并注明；成本分与质量分为候选池内相对分（0–100），"
             "不代表绝对物理量，定案仍需结合载荷、标准与供应商数据复核。"]
    if records and cost_basis_global == "unit_price":
        if has_economics:
            notes.append("已填写经济性输入，但未能估算任何单件材料成本（缺少密度或参考单价）："
                         "成本暂按参考单价（元/kg）对比，质量按密度（等体积）对比；补齐数据后可改按单件成本与净质量对比。")
        else:
            notes.append("未填写零件体积/质量：成本按参考单价（元/kg）对比，轻量化按密度（等体积）对比；"
                         "填写后可改按单件材料成本与净质量对比。")
    if has_cost:
        missing_cost = sum(1 for r in records if r["cost_raw"] is None)
        if missing_cost:
            notes.append(f"{missing_cost} 种候选缺少成本依据，综合均衡分中成本项按 0 分计，"
                         "且不参与经济型推荐与帕累托前沿。")
    if mass_pool and len(mass_pool) < len(records):
        notes.append(f"{len(records) - len(mass_pool)} 种候选缺少密度/质量数据，"
                     "不参与轻量化推荐与帕累托前沿。")
    if cost_basis_global == "part_cost":
        cost_basis_text = "单件材料成本（元/件，来自经济性输入/估算）"
    elif cost_basis_global == "unit_price":
        cost_basis_text = ("参考单价（元/kg，经济性输入未能估算单件成本）" if has_economics
                           else "参考单价（元/kg，未填零件体积/质量）")
    else:
        cost_basis_text = "无成本数据"
    mass_basis_text = {"net_mass": "单件净质量（kg，零件体积×密度）",
                       "density": "密度（g/cm³，等体积比较）",
                       "unavailable": "无质量数据"}[mass_basis_global]
    notes.append(f"当前口径：成本={cost_basis_text}；质量={mass_basis_text}。")
    pareto = {
        "objectives": ["performance", "cost", "mass"],
        "directions": {"performance": "max", "cost": "min", "mass": "min"},
        "eligible": len(eligible), "ready": len(ready),
        "excluded_missing": excluded_missing, "excluded_unverified": excluded_unverified,
        "pool_scope": "verified_candidates" if verified else ("all_cost_mass" if ready else "none"),
        "unique_objectives": len(points), "front_size": len(front),
        "front": front, "extremes": extremes, "note": " ".join(pareto_notes),
        "cost_basis": cost_basis_global, "cost_label": cost_label_global,
        "mass_basis": mass_basis_global, "mass_label": mass_label_global,
    }
    return {"enabled": bool(records), "candidate_count": len(records),
            "objectives": objectives, "categories": categories,
            "pareto": pareto, "notes": notes}


def multi_objective_lines(results, req=None):
    """多目标推荐文本（桌面窗口/日志）：五类推荐与帕累托前沿，注明口径与限制。"""
    mo = multi_objective_analysis(results, req)
    if not mo["enabled"]:
        return ["无满足硬性条件的候选材料，无法生成多目标推荐。"]
    par = mo["pareto"]
    lines = [f"多目标推荐（在 {mo['candidate_count']} 种满足硬性条件的候选中给出补充视角；"
             f"不改变上方决策分排序）", ""]
    for note in mo.get("notes") or []:
        lines.append("说明：" + note)
    lines.append("")
    for cat in mo["categories"]:
        lines.append(f"【{cat['label']}】{cat['description']}")
        if cat.get("note"):
            lines.append("  " + cat["note"])
        if not cat["picks"]:
            lines.append("  （无可用候选）")
        for p in cat["picks"]:
            tag = "主推" if p["category_rank"] == 1 else f"备选 {p['category_rank'] - 1}"
            lines.append(f"  {tag}：{p['name']}（{p['grade'] or '牌号未记录'}）｜{p['reason']}")
        lines.append("")
    lines.append(f"【帕累托最优（性能↑ / 成本↓ / 质量↓）】前沿 {par['front_size']} 种 / "
                 f"可评估 {par['eligible']} 种 / 候选 {mo['candidate_count']} 种")
    if par.get("note"):
        lines.append("  " + par["note"])
    if par.get("extremes"):
        ex = par["extremes"]
        lines.append("  各目标代表：" + "；".join(
            f"{label} {ex[key]['name']}（{ex[key]['text']}）"
            for key, label in (("performance", "性能最高"), ("cost", "成本最低"),
                               ("mass", "最轻"), ("balanced", "综合均衡最佳"))
            if key in ex))
    for e in par["front"][:MULTI_OBJECTIVE_PARETO_LIMIT]:
        lines.append(f"  {e['pareto_rank']}. {e['name']}（{e['grade'] or '牌号未记录'}）｜{e['summary']}")
    if len(par["front"]) > MULTI_OBJECTIVE_PARETO_LIMIT:
        lines.append(f"  …（仅显示前 {MULTI_OBJECTIVE_PARETO_LIMIT} 种，完整前沿 {par['front_size']} 种"
                     "请导出报告/JSON 或按类别查看）")
    return lines

