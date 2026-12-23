"""
智哥选型 - 报告生成器
输出 HTML（浏览器可打印为 PDF）和 CSV，方便导入 Excel/SolidWorks
"""

import csv, json
from datetime import datetime
from html import escape
from pathlib import Path
from typing import List, Optional, Any
from core import (
    explain, METRIC_NAMES, strength_check_display, hardness_request_text, weights_request_text,
    economics_request_text, economics_ranking, multi_objective_analysis, MULTI_OBJECTIVE_PARETO_LIMIT,
)

def _e(v): return escape(str(v) if v is not None else "")

def _join(values, empty):
    if isinstance(values, (list, tuple, set)):
        items = [str(v).strip() for v in values if str(v).strip()]
    else:
        text = str(values or "").strip()
        items = [text] if text else []
    return ", ".join(items) if items else empty

def _resolved(r):
    m = r.get("material") or {}
    vals = r.get("resolved_values") or {}
    if vals:
        out = dict(m)
        out.update(vals)
    else:
        out = dict(m)
    if "_resolution" in m:
        out["hardness_hb"] = (m["_resolution"].get("values") or {}).get("hardness_hb")
    return out

def _cost_of(r):
    m = _resolved(r)
    price = m.get("price_cny_per_kg")
    cscore = None
    for d in r.get("details", []) or []:
        if d.get("metric") == "cost":
            cscore = d.get("score")
            if price in (None, ""):
                price = d.get("raw_value")
            break
    return price, cscore

def _check_text(r):
    sc = r.get("strength_check") or {}
    return strength_check_display(sc) if sc else "未校核"

def _state_text(r):
    states = r.get("material_states") or []
    status = r.get("material_state_status") or "未记录"
    if states:
        first = states[0]
        bits = [str(first.get(k) or "未记录") for k in ("grade", "heat_treatment", "supply_state", "size_state")]
        conds = sorted({str(s.get("condition_text") or "").strip() for s in states if str(s.get("condition_text") or "").strip()})
        text = " / ".join(bits)
        if conds:
            text += "；条件：" + "、".join(conds)
        if len(states) > 1:
            text += f"（共 {len(states)} 条状态记录）"
        return f"{status}：{text}"
    return status


def _multi_objective_html(mo):
    heading = "<h2>多目标推荐（补充视角，不改变决策分排序）</h2>"
    if not mo or not mo.get("enabled"):
        return heading + '<p class="note">无满足硬性条件的候选材料，无法生成多目标推荐。</p>'
    notes_html = "".join(f"<li>{_e(n)}</li>" for n in (mo.get("notes") or []))
    rows = ""
    for cat in mo.get("categories") or []:
        picks = cat.get("picks") or []
        note_html = f'<div class="sub">{_e(cat.get("note"))}</div>' if cat.get("note") else ""
        cat_html = (f"<b>{_e(cat.get('label'))}</b>"
                    f'<div class="sub">{_e(cat.get("description"))}</div>{note_html}')
        if not picks:
            rows += f"<tr><td>{cat_html}</td><td colspan=\"5\">无可用候选</td></tr>"
            continue
        for idx, p in enumerate(picks):
            pos = "主推" if p.get("category_rank") == 1 else f"备选 {p.get('category_rank', 1) - 1}"
            first = f'<td rowspan="{len(picks)}">{cat_html}</td>' if idx == 0 else ""
            rows += (
                "<tr>"
                f"{first}"
                f"<td>{_e(pos)}</td>"
                f"<td>{_e(p.get('name'))}</td>"
                f"<td>{_e(p.get('grade') or '—')}</td>"
                f"<td>{_e(p.get('grade_label') or '—')}</td>"
                f"<td>{_e(p.get('reason'))}</td>"
                "</tr>"
            )
    categories_html = (
        "<h3>分类推荐</h3><table><tr><th>类别与口径</th><th>序位</th><th>材料</th>"
        f"<th>牌号</th><th>推荐等级</th><th>目标与理由摘要</th></tr>{rows}</table>"
    )

    par = mo.get("pareto") or {}
    scope_txt = ("关键数据齐全、无估算/来源冲突的候选"
                 if par.get("pool_scope") == "verified_candidates"
                 else "全部有成本/质量数据的候选（未核实，需复核）" if par.get("ready") else "无可评估候选")
    scale_html = (
        f"<p>前沿 {_e(par.get('front_size', 0))} 种；纳入 {_e(par.get('eligible', 0))} 种（{scope_txt}）；"
        f"有成本/质量数据 {_e(par.get('ready', 0))} 种；缺成本/质量 {_e(par.get('excluded_missing', 0))} 种；"
        f"因关键数据缺口/估算/来源冲突未纳入 {_e(par.get('excluded_unverified', 0))} 种。</p>"
    )
    ex = par.get("extremes") or {}
    ex_html = ""
    if ex:
        labels = (("performance", "性能最高"), ("cost", "成本最低"), ("mass", "最轻"), ("balanced", "综合均衡最佳"))
        ex_html = "<p>各目标代表：" + "；".join(
            f"{label} {_e(ex[k].get('name'))}（{_e(ex[k].get('text'))}）" for k, label in labels if k in ex
        ) + "</p>"
    front_rows = ""
    front = par.get("front") or []
    for e in front[:MULTI_OBJECTIVE_PARETO_LIMIT]:
        front_rows += (
            "<tr>"
            f"<td>{_e(e.get('pareto_rank'))}</td>"
            f"<td>{_e(e.get('name'))}</td>"
            f"<td>{_e(e.get('grade') or '—')}</td>"
            f"<td>{_e(e.get('performance'))}</td>"
            f"<td>{_e(e.get('cost_text'))}</td>"
            f"<td>{_e(e.get('mass_text'))}</td>"
            f"<td>{_e(e.get('balanced'))}</td>"
            f"<td>{_e(e.get('credibility'))}</td>"
            f"<td>{_e('、'.join(e.get('advantages') or []))}</td>"
            f"<td>{_e(e.get('decision_score'))}</td>"
            "</tr>"
        )
    if front_rows:
        front_html = (
            "<table><tr><th>前沿序号</th><th>材料</th><th>牌号</th><th>性能(0–100)</th><th>成本</th>"
            "<th>质量(轻量化)</th><th>综合均衡分</th><th>可信度</th><th>优势</th><th>决策分</th></tr>"
            f"{front_rows}</table>"
        )
        if len(front) > MULTI_OBJECTIVE_PARETO_LIMIT:
            front_html += f'<p class="note">仅显示前 {MULTI_OBJECTIVE_PARETO_LIMIT} 种，完整前沿共 {len(front)} 种，见 JSON 导出。</p>'
    else:
        front_html = '<p class="note">无可计算的前沿候选。</p>'
    par_html = (
        "<h3>帕累托前沿（性能↑ / 成本↓ / 质量↓）</h3>"
        f"{scale_html}{ex_html}{front_html}"
        + (f'<p class="note">{_e(par.get("note"))}</p>' if par.get("note") else "")
    )
    return heading + f"<ul>{notes_html}</ul>{categories_html}{par_html}"

def generate_html(material, req, results: List[dict], strength_results: Optional[List[Any]] = None, output_path: str = "选型报告.html", sensitivity: Optional[dict] = None) -> str:
    rows = ""
    for r in results:
        m = r["material"]
        reason = str(r.get("reason") or explain(r, req))
        summary = reason[:180] + ("…" if len(reason) > 180 else "")
        price, cscore = _cost_of(r)
        price_txt = f"{_e(price)}" if price not in (None, "") else "—"
        cost_txt = f"{_e(cscore)}/100" if cscore is not None else "—"
        grade = r.get("recommendation_grade") or {}
        app = r.get("applicability") or {}
        src = r.get("source_confidence")
        src_txt = f"{src}%（{r.get('source_confidence_label','')}）" if src is not None else "—"
        dq = r.get("data_quality")
        dq_txt = f"{dq:.2f}" if isinstance(dq, (int, float)) else "—"
        risk = r.get("engineering_risk", r.get("trust"))
        risk_txt = f"{risk:.2f}" if isinstance(risk, (int, float)) else "—"
        rows += (
            "<tr>"
            f"<td>{_e(m.get('name'))}</td>"
            f"<td>{_e(m.get('grade') or '暂无')}</td>"
            f"<td>{_e(r.get('score', 0))}/100</td>"
            f"<td>{_e(r.get('completeness', 0))}%</td>"
            f"<td>{_e(dq_txt)}</td>"
            f"<td>{_e(r.get('rank_score', r.get('score', 0)))}/100</td>"
            f"<td>{_e(risk_txt)}</td>"
            f"<td>{_e(r.get('decision_score', r.get('rank_score', r.get('score', 0))))}/100</td>"
            f"<td>{_e(grade.get('label') or '—')}</td>"
            f"<td>{_e(app.get('label') or '—')}</td>"
            f"<td>{_e(src_txt)}</td>"
            f"<td>{_e(_state_text(r))}</td>"
            f"<td>{_e(_check_text(r))}</td>"
            f"<td>{price_txt}</td>"
            f"<td>{cost_txt}</td>"
            f"<td>{_e(summary)}</td>"
            "</tr>"
        )

    strength_html = ""
    if strength_results:
        for s in strength_results:
            status = '<span style="color:green">✓ 通过</span>' if s.passed else '<span style="color:red">✗ 未通过</span>'
            strength_html += (
                "<tr>"
                f"<td>{_e(s.part_type)}</td><td>{_e(s.check_item)}</td>"
                f"<td>{_e(s.calculated_stress)} MPa</td><td>{_e(s.allowable_stress)} MPa</td>"
                f"<td>{_e(s.safety_factor)}</td><td>{status}</td><td>{_e(s.note)}</td>"
                "</tr>"
            )

    risk_rows = ""
    for r in results:
        m = r.get("material") or {}
        bits = []
        gaps = r.get("critical_gaps") or []
        if gaps:
            bits.append("关键数据缺口：" + "、".join(METRIC_NAMES.get(k, k) for k in gaps))
        if r.get("data_risk"):
            bits.append("数据风险：" + str(r.get("data_risk")))
        if r.get("condition_status"):
            bits.append("条件状态：" + str(r.get("condition_status")))
        if r.get("material_state_status"):
            bits.append("状态记录：" + _state_text(r))
        for ov in (r.get("source_overrides") or []):
            bits.append(f"来源覆盖：{ov.get('label', ov.get('field',''))} 材料表 {ov.get('material_table_value')} → 采用 {ov.get('accepted_value')}")
        for cf in (r.get("source_conflicts") or []):
            bits.append(f"来源冲突：{cf.get('field','')} 值 {cf.get('values')}")
        if r.get("estimated_fields"):
            bits.append("估算字段：" + "、".join(str(x) for x in r["estimated_fields"]))
        for warning in (r.get("warnings") or []):
            bits.append("工程提示：" + str(warning))
        if bits:
            risk_rows += (f"<li><b>{_e(m.get('name'))}</b>（{_e(m.get('grade') or '暂无')}）："
                          + "；".join(_e(b) for b in bits) + "</li>")
    risk_section = ""
    if risk_rows:
        risk_section = "<h3>数据缺口与工程提示</h3><ul>" + risk_rows + "</ul>"

    analysis_rows = ""
    for r in results:
        m = r.get("material") or {}
        grade = r.get("recommendation_grade") or {}
        app = r.get("applicability") or {}
        cmp_text = r.get("comparison_text") or ""
        capped = [g for g in (r.get("weight_groups") or []) if g.get("capped")]
        bits = []
        if grade:
            reasons = "；".join(grade.get("reasons") or [])
            bits.append("推荐等级：" + str(grade.get("label") or grade.get("grade") or "") + (f"（{reasons}）" if reasons else ""))
        if app:
            bits.append("适用性：" + str(app.get("label") or "") + "；依据：" + "；".join(str(x) for x in (app.get("basis") or [])[:4]))
        if cmp_text:
            bits.append(str(cmp_text))
        if capped:
            bits.append("关联指标限权：" + "；".join(f"{g.get('label')} {g.get('original_total')}→{g.get('applied_total')}" for g in capped))
        if bits:
            analysis_rows += f"<li><b>{_e(m.get('name'))}</b>：{_e(' | '.join(bits))}</li>"
    analysis_section = ""
    if analysis_rows:
        analysis_section = "<h3>推荐等级、适用性与排名对比</h3><ul>" + analysis_rows + "</ul>"

    sensitivity_section = ""
    if sensitivity and sensitivity.get("candidates", 0) >= 2:
        pm = sensitivity.get("per_metric") or {}
        top = sorted(pm.items(), key=lambda kv: kv[1].get("flips", 0), reverse=True)[:5]
        rows_s = "".join(
            "<tr><td>" + _e(METRIC_NAMES.get(k, k)) + "</td><td>" + _e(v.get("flips")) +
            "</td><td>" + _e(v.get("avg_top_overlap")) + "</td></tr>" for k, v in top)
        sensitivity_section = (
            f"<h3>权重敏感性（{sensitivity.get('samples', 0)} 次扰动，候选 {sensitivity.get('candidates')} 项）</h3>"
            f"<p>Top-1 稳定率 {_e(sensitivity.get('top1_stability'))}、Top-{_e(sensitivity.get('top_k'))} 重合率 "
            f"{_e(sensitivity.get('top_overlap'))}、排名相关 {_e(sensitivity.get('spearman'))}，"
            f"判定：<b>{_e(sensitivity.get('stability_label', ''))}</b>；最敏感指标："
            f"{_e(sensitivity.get('most_influential_label') or '—')}。</p>"
            "<table><tr><th>指标</th><th>±1 扰动后首位变动次数</th><th>Top-k 平均重合</th></tr>"
            f"{rows_s}</table>")

    profile = results[0].get("profile_name") if results else None
    profile_line = ""
    if profile:
        focus = results[0].get("profile_focus") or ""
        profile_line = f"<li>适用规则：{_e(profile)}{(' — ' + _e(focus)) if focus else ''}</li>"

    strength_section = ""
    if strength_results:
        material_label = ""
        if isinstance(material, dict) and material.get("name"):
            material_label = f"：{_e(material.get('name'))}（{_e(material.get('grade') or '暂无')}）"
        strength_section = (
            f"<h2>3. 强度校核（选定材料{material_label}）</h2><table>"
            "<tr><th>零件</th><th>校核项目</th><th>计算应力</th><th>许用应力</th>"
            "<th>安全系数</th><th>判定</th><th>备注</th></tr>"
            f"{strength_html}</table>"
        )

    temperature = req.get("temperature")
    temp_text = "未填写" if temperature in (None, "") else f"{_e(temperature)} ℃"
    hardness_req_text = hardness_request_text(req)
    hardness_line = f"<li>硬度要求（原始标尺）：{_e(hardness_req_text)}</li>" if hardness_req_text else ""
    weights_text = weights_request_text(req)
    weights_line = f"<li>性能档位覆盖：{_e(weights_text)}</li>" if weights_text else ""
    eco_text = economics_request_text(req)
    eco_line = f"<li>经济性输入：{_e(eco_text)}</li>" if eco_text else ""
    if eco_text:
        rk = economics_ranking(results)
        def _num(v): return "" if v is None else format(v, "g")
        eco_rows = "".join(
            f"<tr><td>{x['cost_rank']}</td><td>{_e(x['name'])}{_e(' / ' + x['grade']) if x['grade'] else ''}</td>"
            f"<td>{_num(x['net_mass_kg'])}</td><td>{_num(x['blank_mass_kg'])}</td>"
            f"<td>{_num(x['material_cost_cny'])}</td><td>{_num(x['total_cost_cny'])}</td></tr>"
            for x in rk["priced"])
        eco_missing = "".join(
            f"<li>{_e(x['name'])}：缺少{'、'.join(x['missing']) or '数值依据'}，未计算单件成本（不臆造数值）</li>"
            for x in rk["unpriced"][:40])
        summary = rk.get("summary")
        summary_line = ""
        if summary and summary.get("diff_pct") is not None:
            summary_line = (f"<p>成本最低 {_e(summary['cheapest'])}（{summary['cheapest_cost']:g} 元/件）～"
                            f"最高 {_e(summary['most_expensive'])}（{summary['most_expensive_cost']:g} 元/件），"
                            f"相差 {summary['diff_pct']:g}%。</p>")
        elif summary:
            summary_line = f"<p>成本最低 {_e(summary['cheapest'])}（{summary['cheapest_cost']:g} 元/件）。</p>"
        economics_section = (
            "<h3>经济性评价（单件成本估算）</h3>"
            "<table><tr><th>成本排名</th><th>材料</th><th>净质量(kg)</th><th>毛坯质量(kg)</th>"
            "<th>材料成本(元/件)</th><th>含工序合计(元/件)</th></tr>"
            f"{eco_rows}</table>{summary_line}"
            + (f"<ul>{eco_missing}</ul>" if eco_missing else "")
            + "<p class=\"note\">公式：材料成本 = 零件体积 × 密度 ÷ 1000 × 参考单价 ÷ 毛坯利用率（统一单位 cm³ · g/cm³ · 元/kg → 元/件）；"
              "毛坯利用率未填写时按 100%（净重）计；工序成本（机加工/热处理/表面处理）仅在用户填写时计入，"
              "库内没有可靠工序价格依据时不估算；材料采购难度、使用寿命与维护成本无数据支撑，仅列为参考项；"
              "经济性用于成本对比与询价基础，不改变上方评分排序。</p>")
    else:
        economics_section = ("<p class=\"note\">未填写零件体积或零件质量，未做经济性估算；"
                             "在桌面界面“经济性输入”行补充后可导出单件材料成本对比。</p>")

    multi_objective_section = _multi_objective_html(multi_objective_analysis(results, req))

    html = (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>材料选型报告</title>"
        "<style>body{font-family:'Microsoft YaHei UI',sans-serif;max-width:950px;margin:30px auto;padding:20px;color:#222}"
        "table{border-collapse:collapse;width:100%;margin:16px 0}th,td{border:1px solid #ccc;padding:8px;text-align:left}"
        "th{background:#eef3f7}h1{color:#173b5c}h2{color:#1c5d94;border-bottom:2px solid #1c5d94;padding-bottom:4px}"
        ".note{color:#666;font-size:12px;margin-top:30px}"
        ".sub{color:#666;font-size:12px;margin-top:3px}</style></head><body>"
        "<h1>机械材料选型报告</h1>"
        f"<p>生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>"
        "<h2>1. 选型条件</h2><ul>"
        f"<li>零件类型：{_e(req.get('part_type',''))}</li>"
        f"<li>工作温度：{temp_text}</li>"
        f"<li>载荷类型：{_e(_join(req.get('loads'), '未填写'))}</li>"
        f"<li>制造方式：{_e(_join(req.get('processes'), '未填写'))}</li>"
        f"<li>硬性条件：{_e(_join(req.get('must_have'), '无'))}</li>"
        f"{hardness_line}"
        f"{weights_line}"
        f"{eco_line}"
        f"{profile_line}"
        "</ul>"
        f"<h2>2. 推荐材料（硬性条件全部满足，按决策分排序，共 {len(results)} 种）</h2>"
        "<table><tr><th>材料</th><th>牌号</th><th>匹配分</th><th>完整度</th><th>数据质量系数</th><th>综合分</th><th>工程风险系数</th><th>决策分</th><th>推荐等级</th><th>适用性</th><th>来源可信度</th><th>材料状态</th><th>强度校核</th><th>参考单价(元/kg)</th><th>成本分</th><th>推荐理由（摘要）</th></tr>"
        f"{rows}</table>"
        f"{analysis_section}"
        f"{sensitivity_section}"
        f"{economics_section}"
        f"{risk_section}"
        f"{multi_objective_section}"
        "<p class=\"note\">评分说明：匹配分只在已有数据的可量化指标上加权平均；各指标按稳定的工程目标区间归一化（非候选池 min-max），"
        "成本为反向数值指标（参考单价越低分越高，按 log10 归一）；关联指标分组限权避免重复加权，权重调整见上方分组说明。"
        "完整度为这些指标权重占全部可量化要求的比例；参考单价为近 6–12 个月坯料/树脂家族锚点参考价，非采购成交价。"
        "综合分 = 匹配分 × 数据质量系数，作为决策分的基础；数据质量系数 = 分层完整度 × 来源可信度 × 估算/来源冲突折扣，同一类数据问题只在此处计一次。"
        "已知零件族会启用专用默认权重、强度口径、派生指标与初筛条件；"
        "缺失关键数据不按 0 分计入，但会降低完整度并列入数据缺口。"
        "推荐等级 A–D 只按最终决策分分档，是描述性标签（reasons 说明各层扣分来源），不再对同一缺失/风险重复降级；估算值不能作为强制合格依据。"
        "决策分 = 综合分 × 工程风险系数；工程风险系数只含低于零件族关键性能下限、材料状态/热处理条件未确认、强度校核风险，每项风险只在此乘一次，最终推荐按决策分重排。"
        "关键性能下限为工程惯例默认值（待接入 GB/ISO/AGMA/VDI 标准复核）。"
        "强度校核列为“合格/不合格/未校核/输入无效”，估算结果显示“（估算）”；未要求校核或输入不全时显示未校核并列出缺少条件。"
        "硬度要求支持结构化标尺（HB/HRC/HRB/HV/HRA/Shore 等）；仅在可靠适用范围内近似换算为 HB"
        "（HRC 20–70、HRB 60–100、HV 100–650），超出范围或不可比标尺保留原始要求并转入待核实。"
        "性能档位“自动匹配”沿用零件族默认权重，“不考虑”把该可量化指标评分权重归零，"
        "但不影响已设置的硬性条件（勾选条件、补充条件、硬度要求与工作温度仍照常判定）。</p>"
        f"{strength_section}"
        "<p class=\"note\">注：本报告由“智哥选型”辅助系统生成，仅用于材料初步筛选，"
        "最终选型需结合载荷计算、尺寸、寿命、标准及供应商数据确认。</p>"
        "</body></html>"
    )
    Path(output_path).write_text(html, encoding="utf-8")
    return str(Path(output_path).resolve())

def export_csv(results: List[dict], output_path: str = "选型结果.csv") -> str:
    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["排名","材料","牌号","匹配度","完整度","数据质量系数","强度校核","抗拉强度(MPa)","屈服强度(MPa)","弹性模量(GPa)","密度(g/cm³)","最高温度(℃)","参考单价(元/kg)","成本分",
                    "综合分","推荐等级","适用性","来源可信度","条件状态","材料状态","推荐等级原因","排名对比",
                    "决策分","工程风险系数","关键完整度","辅助完整度","低于零件族下限","门槛缺数据",
                    "净质量(kg)","毛坯质量(kg)","材料成本(元/件)","含工序合计(元/件)","经济性缺数据项"])
        for i, r in enumerate(results, 1):
            m = r["material"]
            vals = _resolved(r)
            price, cscore = _cost_of(r)
            grade = r.get("recommendation_grade") or {}
            app = r.get("applicability") or {}
            src = r.get("source_confidence")
            eco = r.get("economics") or {}
            def _eco(key):
                v = eco.get(key)
                return "" if v is None else v
            w.writerow([i, m.get("name",""), m.get("grade") or "", r.get("score",0), r.get("completeness",0),
                        r.get("data_quality", ""), _check_text(r),
                        vals.get("tensile_strength_mpa",""), vals.get("yield_strength_mpa",""),
                        vals.get("elastic_modulus_gpa",""), vals.get("density_g_cm3",""), vals.get("temperature_max_c",""),
                        price if price not in (None,"") else "", cscore if cscore is not None else "",
                        r.get("rank_score", r.get("score", 0)), grade.get("label", ""), app.get("label", ""),
                        f"{src}%（{r.get('source_confidence_label','')}）" if src is not None else "",
                        r.get("condition_status", ""), _state_text(r),
                         "；".join(grade.get("reasons") or []), r.get("comparison_text", ""),
                         r.get("decision_score", ""), r.get("trust", ""),
                         r.get("critical_completeness", ""), r.get("aux_completeness", ""),
                         "、".join(str(b.get("label")) for b in (r.get("below_threshold") or [])),
                         "、".join(METRIC_NAMES.get(k, k) for k in (r.get("threshold_gaps") or [])),
                         _eco("net_mass_kg"), _eco("blank_mass_kg"), _eco("material_cost_cny"),
                         _eco("total_cost_cny"), "、".join(eco.get("missing") or [])])
    return str(Path(output_path).resolve())

def export_json(results: List[dict], req: dict, output_path: str = "选型结果.json") -> str:
    payload = {"generated_at": datetime.now().isoformat(), "request": req, "recommendations": results,
               "multi_objective": multi_objective_analysis(results, req)}
    Path(output_path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(Path(output_path).resolve())
