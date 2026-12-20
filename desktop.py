"""
智哥选型 - 桌面界面 (Tkinter)
精简版：合并布局，减少冗余样式，功能与原版一致
"""

import math, random, sqlite3, tkinter as tk, tkinter.font as tkfont, webbrowser
from tkinter import messagebox, ttk
from tkinter.filedialog import asksaveasfilename

from core import (
    analyze_requirements, evaluate_strength_check, get_materials, temp_tiers, explain, run_checks, PARAM_SPECS,
    recommend, get_part_profile, strength_check_display, validate_strength_spec, METRIC_NAMES, QUANTIFIED_METRICS,
    weight_sensitivity, check_assumptions, economics_lines, economics_detail_lines, ECONOMY_PROCESS_FIELDS,
    multi_objective_lines,
)
from report import generate_html, export_csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "materials.db"
WEIGHTS = ROOT / "rules" / "weights.json"

BG = "#151a23"
SURFACE = "#1d2431"
SURFACE_2 = "#263042"
SURFACE_3 = "#2f3b50"
STRIPE = "#1a212d"
NAVY = "#0d1625"
TEXT = "#e8eef7"
MUTED = "#93a4b8"
BORDER = "#354257"
GOLD = "#e2a63a"
GOLD_HOVER = "#f2bd58"
ACCENT_TEXT = "#f0bd58"
SELECT_BG = "#31557a"
DARK_TEXT = "#15202e"
ERROR = "#ff7d7d"
WARN_BG = "#2a2318"
WARN_TEXT = "#ffd27a"
WARN_MUTED = "#c9b992"

WORSHIP_PROBABILITY = 0.3
WORSHIP_TITLE = "请膜拜智哥"
WORSHIP_BUTTON = "点击开始膜拜"
WORSHIP_FAIL_TEXT = "你膜拜的不够虔诚"
WORSHIP_RETRY = "重新膜拜"

TOP_DISPLAY = 5  # 推荐结果表默认显示前 N 名，其余通过“展开全部”查看


def _fmt_param(value, unit="", missing="暂无数据"):
    if value in (None, ""):
        return missing
    return f"{value} {unit}".strip()


def worship_insufficient(roll=None):
    value = random.random() if roll is None else roll
    return value < WORSHIP_PROBABILITY

PARTS = ["轴","齿轮","齿轮轴","销轴","连杆","曲轴","凸轮","丝杠","蜗杆","底板","支架","框架","机架","法兰","套筒","轴承座","滑块","导轨","外壳","箱体","螺栓","螺母","紧固件","弹簧","焊接结构件","铸件","锻件","冲压件","耐磨件","高温件","低温件","其他","自定义…"]
LOADS = ["拉伸","压缩","弯曲","扭转","剪切","冲击","振动","疲劳","接触","摩擦","静载","动载","综合载荷"]
PROCESSES = ["机加工","车削","铣削","磨削","钻削","焊接","铸造","锻造","冲压","热处理","表面处理"]
LEVELS = ["自动匹配","不考虑","较低","一般","较高","很高"]
AUTO_LEVEL = "自动匹配"
LEVEL_W = {"不考虑":0,"较低":1,"一般":2,"较高":4,"很高":5}
HARD = ["必须耐高温","必须满足强度","必须轻量化","必须耐腐蚀","必须耐磨"]
HARD_MAP = {"必须耐高温":"high_temp","必须满足强度":"strength","必须轻量化":"lightweight",
            "必须耐腐蚀":"corrosion","必须耐磨":"wear"}
CHECK_TYPES = {"轴扭转":"shaft_torsion","螺栓拉伸":"bolt_tension","梁弯曲":"beam_bending"}
CHECK_MODES = {"普通初选":"initial","参考校核":"reference","强制校核":"enforce"}
BEAM_SECTIONS = {"矩形":"rect","圆形":"circle","空心圆":"hollow_circle","自定义":"custom"}
HARDNESS_SCALES = ["HB", "HRC", "HRB", "HV", "HRA", "Shore A", "Shore D"]
DEFAULT_HARDNESS_SCALE = "HRC"

def build_explicit_weights(selections):
    """性能档位 → 显式权重：自动匹配不覆盖；不考虑=0（真正归零）；其余档位覆盖权重。

    仅可量化指标参与；文字类指标（数值口径不可靠）忽略任何档位设置。
    """
    out = {}
    for key, level in (selections or {}).items():
        if key not in QUANTIFIED_METRICS:
            continue
        text = (level or AUTO_LEVEL).strip()
        if text == AUTO_LEVEL:
            continue
        if text in LEVEL_W:
            out[key] = LEVEL_W[text]
    return out

VOLUME_UNITS = ("cm³", "mm³")

def parse_economics_inputs(volume_text="", volume_unit="cm³", mass_text="", utilization_text="",
                           machining_text="", heat_treatment_text="", surface_treatment_text=""):
    """桌面经济性输入 → req 字段（体积统一 cm³、质量 kg、利用率 0–1、成本 元/件）。

    空值不写入 req；范围校验交给 core.economics_inputs（经 analyze_requirements 触发）。
    """
    def number(text, label, hint):
        raw = str(text or "").replace(",", "").strip()
        if not raw:
            return None
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f"{label}请输入数字{hint}")
        if not math.isfinite(value):
            raise ValueError(f"{label}必须为有限数字")
        return value

    out = {}
    volume = number(volume_text, "零件体积", "（mm³ 或 cm³）")
    if volume is not None:
        if volume <= 0:
            raise ValueError("零件体积必须大于 0")
        factor = 0.001 if str(volume_unit or "cm³").strip() == "mm³" else 1.0
        out["part_volume_cm3"] = round(volume * factor, 6)
    mass = number(mass_text, "零件质量", "（kg）")
    if mass is not None:
        out["part_mass_kg"] = mass
    utilization = number(utilization_text, "毛坯利用率", "（0–100 的百分数）")
    if utilization is not None:
        out["material_utilization"] = utilization / 100.0
    for key, label, text in (("machining_cost_cny", "机加工成本", machining_text),
                             ("heat_treatment_cost_cny", "热处理成本", heat_treatment_text),
                             ("surface_treatment_cost_cny", "表面处理成本", surface_treatment_text)):
        value = number(text, label, "（元/件）")
        if value is not None:
            out[key] = value
    return out

def make_strength_spec(check_label, load, dim, sf_req, beam_section="矩形", sec_a="", sec_b="",
                       mode_label=None, keyway_factor=1.3):
    """把桌面表单输入组装为统一校核 spec；梁截面不从跨度推算 W。"""
    ctype = CHECK_TYPES.get(check_label)
    if not ctype:
        raise ValueError("请选择校核类型")
    spec = {"type": ctype}
    if mode_label:
        mode = CHECK_MODES.get(mode_label)
        if not mode:
            raise ValueError("请选择校核模式")
        spec["mode"] = mode
    load = str(load).strip(); dim = str(dim).strip(); sf_req = str(sf_req).strip()
    if ctype == "shaft_torsion":
        spec.update({"torque_nm": load, "diameter_mm": dim, "safety_factor_req": sf_req,
                     "keyway_factor": keyway_factor})
    elif ctype == "bolt_tension":
        spec.update({"axial_load_n": load, "diameter_mm": dim, "safety_factor_req": sf_req})
    else:
        st = BEAM_SECTIONS.get(beam_section, beam_section)
        spec.update({"load_n": load, "span_mm": dim, "safety_factor_req": sf_req, "section_type": st})
        a = str(sec_a).strip(); b = str(sec_b).strip()
        if st == "rect" or st == "hollow_circle":
            if st == "rect":
                spec.update({"width_mm": a, "height_mm": b})
            else:
                spec.update({"outer_diameter_mm": a, "inner_diameter_mm": b})
        elif st == "circle":
            spec.update({"diameter_mm": a})
        else:
            spec.update({"section_modulus_mm3": a})
    return spec

GROUPS = {
    "力学性能":[("strength","强度"),("hardness","硬度"),("stiffness","刚度"),("stability","稳定性"),("fatigue","疲劳"),("toughness","韧性"),("impact","抗冲击"),("ductility","延展性"),("elasticity","弹性")],
    "环境性能":[("wear","耐磨"),("corrosion","耐腐蚀"),("lightweight","轻量化"),("high_temp","高温"),("low_temp","低温"),("conductivity","导电"),("thermal_conductivity","导热"),("thermal_expansion","热膨胀"),("insulation","绝缘"),("magnetic","无磁")],
    "工艺性能":[("machinability","加工"),("weldability","焊接"),("casting","铸造"),("forging","锻造"),("stamping","冲压"),("heat_treatment","热处理"),("surface_treatment","表面处理")],
    "经济性":[("cost","材料成本"),("maintenance_cost","维护成本")],
}

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.configure(bg=BG)
        self._style()
        self.title("智哥选型"); self.geometry("1160x750"); self.minsize(940,620)
        self.results=[]; self.compare=[]; self.req={}; self.last_ranked=[]
        self.rejected=[]; self.pending=[]; self.show_all=False
        self._build()

    def _style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("ComboPopupFrame", background=SURFACE)
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("TLabelframe", background=BG, foreground=TEXT, bordercolor=BORDER, lightcolor=BG, darkcolor=BG, relief="solid", borderwidth=1)
        style.configure("TLabelframe.Label", background=BG, foreground=ACCENT_TEXT, font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("TCheckbutton", background=BG, foreground=TEXT, indicatorbackground=SURFACE_3, indicatorforeground=DARK_TEXT, upperbordercolor="#7c91aa", lowerbordercolor="#7c91aa", focuscolor=BG)
        style.map("TCheckbutton",
                  background=[("active", BG)],
                  foreground=[("disabled", MUTED)],
                  indicatorbackground=[("selected", GOLD), ("active", "#3d4d66"), ("!selected", "#314057")],
                  indicatorforeground=[("selected", DARK_TEXT), ("!selected", "#314057")],
                  upperbordercolor=[("selected", GOLD_HOVER), ("!selected", "#7c91aa")],
                  lowerbordercolor=[("selected", GOLD_HOVER), ("!selected", "#7c91aa")])
        style.configure("TEntry", fieldbackground=SURFACE, foreground=TEXT, insertcolor=TEXT, bordercolor=BORDER, lightcolor=SURFACE, darkcolor=SURFACE, padding=(5, 3))
        style.map("TEntry",
                  fieldbackground=[("disabled", BG), ("readonly", SURFACE)],
                  foreground=[("disabled", MUTED)],
                  bordercolor=[("focus", GOLD)])
        style.configure("TCombobox", fieldbackground=SURFACE, background=SURFACE_2, foreground=TEXT, arrowcolor=TEXT, bordercolor=BORDER, lightcolor=SURFACE, darkcolor=SURFACE, padding=(5, 3))
        style.map("TCombobox",
                  fieldbackground=[("readonly", SURFACE), ("disabled", BG)],
                  foreground=[("readonly", TEXT), ("disabled", MUTED)],
                  background=[("active", SURFACE_3), ("pressed", SURFACE_3), ("readonly", SURFACE_2)],
                  arrowcolor=[("disabled", MUTED), ("!disabled", TEXT)],
                  bordercolor=[("focus", GOLD), ("hover", GOLD)],
                  selectbackground=[("readonly", SURFACE)],
                  selectforeground=[("readonly", TEXT)])
        style.configure("TButton", background=SURFACE_2, foreground=TEXT, bordercolor=BORDER, lightcolor=SURFACE_2, darkcolor=SURFACE_2, focuscolor=SURFACE_2, padding=(10, 4), relief="flat")
        style.map("TButton",
                  background=[("pressed", SELECT_BG), ("active", SURFACE_3)],
                  foreground=[("disabled", MUTED)],
                  bordercolor=[("active", GOLD)])
        style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure("TNotebook.Tab", background=SURFACE, foreground=MUTED, padding=(16, 6), font=("Microsoft YaHei UI", 9, "bold"), bordercolor=BORDER, lightcolor=SURFACE, darkcolor=SURFACE)
        style.map("TNotebook.Tab",
                  background=[("selected", SURFACE_2), ("active", SURFACE_3)],
                  foreground=[("selected", ACCENT_TEXT), ("active", TEXT)],
                  lightcolor=[("selected", GOLD)])
        style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT, bordercolor=BORDER, lightcolor=SURFACE, darkcolor=SURFACE, rowheight=22, font=("Microsoft YaHei UI", 9))
        style.map("Treeview", background=[("selected", SELECT_BG)], foreground=[("selected", "#ffffff")])
        style.configure("Treeview.Heading", background=SURFACE_2, foreground=TEXT, font=("Microsoft YaHei UI", 9, "bold"), relief="flat", bordercolor=BORDER, lightcolor=SURFACE_2, darkcolor=SURFACE_2, padding=(4, 5))
        style.map("Treeview.Heading", background=[("active", SURFACE_3)], foreground=[("active", ACCENT_TEXT)])
        for orient in ("Vertical", "Horizontal"):
            name = f"{orient}.TScrollbar"
            style.configure(name, background=SURFACE_3, troughcolor=BG, bordercolor=BG, lightcolor=SURFACE_3, darkcolor=SURFACE_3, arrowcolor=TEXT, gripcount=0)
            style.map(name, background=[("pressed", GOLD), ("active", SELECT_BG)], arrowcolor=[("disabled", MUTED)])
        self.option_add("*TCombobox*Listbox.background", SURFACE)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", SELECT_BG)
        self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        self.option_add("*TCombobox*Listbox.highlightThickness", 0)
        self.option_add("*TCombobox*Listbox.borderWidth", 0)

    def _build(self):
        header = tk.Frame(self, bg=NAVY)
        header.pack(fill="x")
        tk.Label(header, text="智哥选型", font=("Microsoft YaHei UI", 22, "bold"), bg=NAVY, fg="#ffffff").pack(side="left", padx=(16, 10), pady=5)
        tk.Frame(header, bg=GOLD, width=3, height=26).pack(side="left", padx=(0, 10), pady=10)
        tk.Label(header, text="机械材料智能选型助手", font=("Microsoft YaHei UI", 10), bg=NAVY, fg="#c6d6e6").pack(side="left", pady=(15, 5))
        tk.Label(header, text="选材有依据 · 校核有底气", font=("Microsoft YaHei UI", 9), bg=NAVY, fg="#9fb9d2").pack(side="right", padx=16, pady=(15, 5))
        tk.Frame(self, bg=GOLD, height=3).pack(fill="x")
        self.nb = ttk.Notebook(self); self.nb.pack(fill="both", expand=True, padx=8, pady=(6,6))
        self.pick = ttk.Frame(self.nb, padding=(4,4)); self.dbtab = ttk.Frame(self.nb, padding=(4,4))
        self.nb.add(self.pick, text="材料选型"); self.nb.add(self.dbtab, text="材料数据库")
        self._sel(); self._db()
        self.after_idle(self._darken_comboboxes)

    def _darken_comboboxes(self, widget=None):
        for child in (widget or self).winfo_children():
            if isinstance(child, ttk.Combobox):
                try:
                    popdown = self.tk.call("ttk::combobox::PopdownWindow", child)
                    try:
                        values = self.tk.splitlist(child.cget("values"))
                    except tk.TclError:
                        values = ()
                    display_width = max((sum(2 if ord(ch) > 127 else 1 for ch in str(v)) for v in values), default=8) + 2
                    width = max(int(child.cget("width") or 0) + 2, display_width)
                    self.tk.call(f"{popdown}.f.l", "configure", "-background", SURFACE, "-foreground", TEXT, "-selectbackground", SELECT_BG, "-selectforeground", "#ffffff", "-highlightthickness", 0, "-borderwidth", 0, "-width", width)
                except tk.TclError:
                    pass
            self._darken_comboboxes(child)

    def _sel(self):
        p = self.pick
        p.columnconfigure(0, weight=1); p.rowconfigure(0, weight=1)
        canvas = tk.Canvas(p, highlightthickness=0, bd=0, bg=BG)
        vbar = ttk.Scrollbar(p, orient="vertical", command=canvas.yview)
        canvas.grid(row=0, column=0, sticky="nsew"); vbar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=vbar.set)
        p.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", lambda ev: canvas.yview_scroll(int(-ev.delta/120), "units")))
        p.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))
        content = ttk.Frame(canvas, padding=(4, 2))
        content.columnconfigure(0, weight=1); content.rowconfigure(3, weight=1)
        win_id = canvas.create_window((0, 0), window=content, anchor="nw")

        def sync_scroll(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def fit_content(event):
            req_h = max(content.winfo_reqheight(), 1)
            canvas.itemconfigure(win_id, width=event.width, height=max(event.height, req_h))
            sync_scroll()

        canvas.bind("<Configure>", fit_content)
        content.bind("<Configure>", sync_scroll)

        frm = ttk.LabelFrame(content, text="使用需求", padding=(6, 4)); frm.grid(row=0, column=0, sticky="ew", pady=(0,4))
        frm.columnconfigure(3, weight=1)

        ttk.Label(frm, text="零件样式 *").grid(row=0, column=0, sticky="w", padx=(0,3))
        self.part = tk.StringVar(value="轴")
        cb = ttk.Combobox(frm, textvariable=self.part, values=PARTS, state="readonly", width=13)
        cb.grid(row=0, column=1, sticky="w", padx=(0,8))
        self.custom_part = ttk.Entry(frm); self.custom_part.insert(0, "自定义零件样式"); self.custom_part.configure(state="disabled")
        self.custom_part.grid(row=0, column=2, sticky="w")

        ttk.Label(frm, text="工作温度 *").grid(row=0, column=4, sticky="w", padx=(0,3))
        conn = sqlite3.connect(str(DB)); tiers = temp_tiers(conn); conn.close()
        self.tiers = tiers
        self.temp = tk.StringVar(value="请选择温度档位")
        self.tempbox = ttk.Combobox(frm, textvariable=self.temp, values=["请选择温度档位"]+[t["label"] for t in tiers]+["自定义…"], state="readonly", width=34)
        self.tempbox.grid(row=0, column=5, sticky="w", padx=(0,6))
        self.custom_temp = ttk.Entry(frm, width=8); self.custom_temp.insert(0, "℃"); self.custom_temp.configure(state="disabled")
        self.custom_temp.grid(row=0, column=6, sticky="w")

        ttk.Label(frm, text="载荷类型").grid(row=1, column=0, sticky="nw", pady=1)
        lf = ttk.Frame(frm); lf.grid(row=1, column=1, columnspan=6, sticky="ew")
        self.tagvars = {}
        for i, v in enumerate(LOADS):
            self.tagvars[v] = tk.BooleanVar()
            ttk.Checkbutton(lf, text=v, variable=self.tagvars[v]).grid(row=i//7, column=i%7, sticky="w", padx=(0, 6))

        ttk.Label(frm, text="制造方式").grid(row=2, column=0, sticky="nw", pady=1)
        pf = ttk.Frame(frm); pf.grid(row=2, column=1, columnspan=6, sticky="ew")
        for i, v in enumerate(PROCESSES):
            self.tagvars[v] = tk.BooleanVar()
            ttk.Checkbutton(pf, text=v, variable=self.tagvars[v]).grid(row=i//7, column=i%7, sticky="w", padx=(0, 6))

        ttk.Label(frm, text="硬性条件").grid(row=3, column=0, sticky="w", pady=1)
        hf = ttk.Frame(frm); hf.grid(row=3, column=1, columnspan=6, sticky="ew")
        self.hardvars = {}
        for i, o in enumerate(HARD):
            self.hardvars[o] = tk.BooleanVar()
            ttk.Checkbutton(hf, text=o, variable=self.hardvars[o]).grid(row=0, column=i, sticky="w", padx=(0, 12))

        ttk.Label(frm, text="补充条件").grid(row=4, column=0, sticky="w", pady=1)
        self.must = ttk.Entry(frm); self.must.grid(row=4, column=1, columnspan=6, sticky="ew", pady=1)
        ttk.Label(frm, text="示例：特定标准、供应状态；多个条件用逗号分隔（耐腐蚀/耐磨暂不支持自动筛选，会列入待核实）", foreground=MUTED).grid(row=5, column=1, columnspan=6, sticky="w")
        ttk.Label(frm, text="硬度要求").grid(row=6, column=0, sticky="w", pady=1)
        hardness_bar = ttk.Frame(frm); hardness_bar.grid(row=6, column=1, columnspan=6, sticky="w", pady=1)
        ttk.Label(hardness_bar, text="硬度标尺").pack(side="left")
        self.hard_scale = tk.StringVar(value=DEFAULT_HARDNESS_SCALE)
        self.hard_scale_cb = ttk.Combobox(hardness_bar, textvariable=self.hard_scale, values=HARDNESS_SCALES,
                                          state="readonly", width=9)
        self.hard_scale_cb.pack(side="left", padx=(3, 12))
        ttk.Label(hardness_bar, text="最低硬度").pack(side="left")
        self.hard_min = ttk.Entry(hardness_bar, width=9); self.hard_min.pack(side="left", padx=(3, 12))
        ttk.Label(hardness_bar, text="最高硬度").pack(side="left")
        self.hard_max = ttk.Entry(hardness_bar, width=9); self.hard_max.pack(side="left", padx=(3, 8))
        ttk.Label(hardness_bar, text="留空不限；仅可靠范围内换算 HB，其余转入待核实", foreground=MUTED).pack(side="left")

        ttk.Label(frm, text="经济性输入").grid(row=7, column=0, sticky="w", pady=1)
        eco_bar = ttk.Frame(frm); eco_bar.grid(row=7, column=1, columnspan=6, sticky="w", pady=1)
        ttk.Label(eco_bar, text="零件体积").pack(side="left")
        self.eco_vol = ttk.Entry(eco_bar, width=8); self.eco_vol.pack(side="left", padx=(3, 3))
        self.eco_unit = tk.StringVar(value="cm³")
        ttk.Combobox(eco_bar, textvariable=self.eco_unit, values=VOLUME_UNITS,
                     state="readonly", width=5).pack(side="left", padx=(0, 10))
        ttk.Label(eco_bar, text="质量(kg)").pack(side="left")
        self.eco_mass = ttk.Entry(eco_bar, width=7); self.eco_mass.pack(side="left", padx=(3, 10))
        ttk.Label(eco_bar, text="毛坯利用率(%)").pack(side="left")
        self.eco_util = ttk.Entry(eco_bar, width=6); self.eco_util.pack(side="left", padx=(3, 8))
        ttk.Label(eco_bar, text="单件材料成本 = 体积×密度×单价÷利用率", foreground=MUTED).pack(side="left")

        ttk.Label(frm, text="工序成本").grid(row=8, column=0, sticky="w", pady=1)
        eco_cost = ttk.Frame(frm); eco_cost.grid(row=8, column=1, columnspan=6, sticky="w", pady=1)
        self.eco_costs = {}
        for key, label in ECONOMY_PROCESS_FIELDS:
            short = label.replace("成本", "")
            ttk.Label(eco_cost, text=short).pack(side="left")
            entry = ttk.Entry(eco_cost, width=6); entry.pack(side="left", padx=(3, 8))
            self.eco_costs[key] = entry
        ttk.Label(eco_cost, text="元/件；留空=暂无可靠依据，只列参考不计入合计", foreground=MUTED).pack(side="left")

        perf = ttk.LabelFrame(content, text="性能要求（自动匹配=沿用零件族权重；不考虑=该指标评分权重归零）", padding=(5, 3))
        perf.grid(row=1, column=0, sticky="ew", pady=(0,4))
        self.metric = {}
        for i, (g, items) in enumerate(GROUPS.items()):
            box = ttk.LabelFrame(perf, text=g, padding=(4, 2))
            box.grid(row=0, column=i, sticky="nsew", padx=3, pady=1)
            perf.columnconfigure(i, weight=1, uniform="perf")
            box.columnconfigure(1, weight=1)
            for j, (k, lab) in enumerate(items):
                quantified = k in QUANTIFIED_METRICS
                self.metric[k] = tk.StringVar(value=AUTO_LEVEL if quantified else "不考虑")
                ttk.Label(box, text=lab if quantified else lab + "*", width=8,
                          foreground=TEXT if quantified else MUTED).grid(row=j, column=0, sticky="w", padx=(0, 2))
                ttk.Combobox(box, textvariable=self.metric[k], values=LEVELS,
                             state="readonly" if quantified else "disabled", width=6).grid(row=j, column=1, sticky="ew")
        ttk.Label(perf, text="* 暂无可靠数值口径，仅供参考，不参与评分；对应权重设置已停用。",
                  foreground=MUTED).grid(row=1, column=0, columnspan=4, sticky="w", pady=(2, 0))

        sf = ttk.LabelFrame(content, text="强度校核参数（选中材料后计算；推荐时默认强制校核）", padding=(6, 3))
        sf.grid(row=2, column=0, sticky="ew", pady=(0,4))
        ttk.Label(sf, text="类型").grid(row=0, column=0, sticky="w")
        self.check_type = tk.StringVar(value="轴扭转")
        self.check_type_cb = ttk.Combobox(sf, textvariable=self.check_type, values=["轴扭转","螺栓拉伸","梁弯曲"], state="readonly", width=9)
        self.check_type_cb.grid(row=0, column=1, sticky="w", padx=(2,10))
        ttk.Label(sf, text="载荷/扭矩").grid(row=0, column=2, sticky="w", padx=(0,3))
        self.sf_load = ttk.Entry(sf, width=9); self.sf_load.insert(0, "1000"); self.sf_load.grid(row=0, column=3, sticky="w", padx=(0,10))
        ttk.Label(sf, text="尺寸/跨度 mm").grid(row=0, column=4, sticky="w", padx=(0,3))
        self.sf_dim = ttk.Entry(sf, width=9); self.sf_dim.insert(0, "20"); self.sf_dim.grid(row=0, column=5, sticky="w", padx=(0,10))
        ttk.Label(sf, text="安全系数").grid(row=0, column=6, sticky="w", padx=(0,3))
        self.sf_req = ttk.Entry(sf, width=9); self.sf_req.insert(0, "1.5"); self.sf_req.grid(row=0, column=7, sticky="w", padx=(0,8))
        ttk.Button(sf, text="计算校核", command=self.strength_check).grid(row=0, column=8, sticky="w")
        ttk.Label(sf, text="推荐校核模式").grid(row=1, column=0, sticky="w", pady=(3,0))
        self.check_mode = tk.StringVar(value="强制校核")
        ttk.Combobox(sf, textvariable=self.check_mode, values=["普通初选","参考校核","强制校核"], state="readonly", width=9).grid(row=1, column=1, sticky="w", padx=(2,10), pady=(3,0))
        ttk.Label(sf, text="梁截面").grid(row=1, column=2, sticky="w", padx=(0,3), pady=(3,0))
        self.beam_section = tk.StringVar(value="矩形")
        self.beam_section_cb = ttk.Combobox(sf, textvariable=self.beam_section, values=["矩形","圆形","空心圆","自定义"], state="disabled", width=9)
        self.beam_section_cb.grid(row=1, column=3, sticky="w", padx=(0,10), pady=(3,0))
        self.sf_sec1_label = tk.StringVar(value="截面宽 b mm")
        ttk.Label(sf, textvariable=self.sf_sec1_label).grid(row=2, column=0, sticky="w", pady=(3,0))
        self.sf_sec1 = ttk.Entry(sf, width=10); self.sf_sec1.insert(0, "20"); self.sf_sec1.configure(state="disabled")
        self.sf_sec1.grid(row=2, column=1, sticky="w", padx=(2,10), pady=(3,0))
        self.sf_sec2_label = tk.StringVar(value="截面高 h mm")
        ttk.Label(sf, textvariable=self.sf_sec2_label).grid(row=2, column=2, sticky="w", padx=(0,3), pady=(3,0))
        self.sf_sec2 = ttk.Entry(sf, width=10); self.sf_sec2.insert(0, "30"); self.sf_sec2.configure(state="disabled")
        self.sf_sec2.grid(row=2, column=3, sticky="w", padx=(0,10), pady=(3,0))
        self.do_check = tk.BooleanVar(value=False)
        ttk.Checkbutton(sf, text="推荐时校核强度（勾选=按上方模式校核；不勾选=普通初选。强制模式下不合格/仅估算不进入推荐，缺数据进入待核实）", variable=self.do_check).grid(row=3, column=0, columnspan=9, sticky="w", pady=(3,0))
        self.check_type.trace_add("write", lambda *_: self._toggle_strength_fields())
        self.beam_section.trace_add("write", lambda *_: self._toggle_strength_fields())
        self._toggle_strength_fields()

        out = ttk.Frame(content); out.grid(row=3, column=0, sticky="nsew"); out.columnconfigure(0, weight=1); out.rowconfigure(1, weight=1)
        ttk.Label(out, text="推荐结果", font=("Microsoft YaHei UI", 11, "bold"), foreground=ACCENT_TEXT).grid(row=0, column=0, sticky="w", pady=(0,2))
        frame = ttk.Frame(out, relief="solid", borderwidth=1, padding=4)
        frame.grid(row=1, column=0, sticky="nsew"); frame.columnconfigure(0, weight=1); frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=("rank","material","score","complete","rank_score","decision","confidence","check","cost","reason"), show="headings", height=6)
        for k, t, wdt, stretch in [("rank","排名",42,False),("material","材料/牌号",165,False),("score","匹配分",72,False),("complete","完整度",66,False),("rank_score","综合分",72,False),("decision","决策分",78,False),("confidence","数据质量",66,False),("check","强度校核",82,False),("cost","单件材料成本",92,False),("reason","推荐理由",400,True)]:
            self.tree.heading(k, text=t)
            self.tree.column(k, width=wdt, stretch=stretch, anchor="w" if k in ("material","reason") else "center")
        self.tree.tag_configure("odd", background=STRIPE)
        self.tree.tag_configure("even", background=SURFACE)
        self.tree.grid(row=0, column=0, sticky="nsew")
        tree_bar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        tree_bar.grid(row=0, column=1, sticky="ns"); self.tree.configure(yscrollcommand=tree_bar.set)
        self.tree.bind("<Double-1>", lambda e: self.detail())

        btns = ttk.Frame(out); btns.grid(row=2, column=0, sticky="e", pady=3)
        ttk.Button(btns, text="查看详情", command=self.detail).pack(side="left", padx=2)
        ttk.Button(btns, text="加入对比", command=self.add_compare).pack(side="left", padx=2)
        ttk.Button(btns, text="查看对比", command=self.show_compare).pack(side="left", padx=2)
        self.recommend_btn = tk.Button(btns, text="开始推荐", command=self.recommend, bg=GOLD, fg="#1f2f3f", activebackground=GOLD_HOVER, activeforeground="#1f2f3f", relief="flat", bd=0, highlightthickness=0, font=("Microsoft YaHei UI", 10, "bold"), padx=14, pady=5, cursor="hand2")
        self.recommend_btn.pack(side="left", padx=8)
        self.recommend_btn.bind("<Enter>", lambda _e: self.recommend_btn.configure(bg=GOLD_HOVER))
        self.recommend_btn.bind("<Leave>", lambda _e: self.recommend_btn.configure(bg=GOLD))
        ttk.Button(btns, text="导出HTML报告", command=self.export_html).pack(side="left", padx=2)
        ttk.Button(btns, text="导出CSV", command=self.export_csv).pack(side="left", padx=2)
        ttk.Button(btns, text="待核实材料", command=self.show_pending).pack(side="left", padx=2)
        ttk.Button(btns, text="淘汰材料", command=self.show_rejected).pack(side="left", padx=2)
        ttk.Button(btns, text="经济性评价", command=self.show_economics).pack(side="left", padx=2)
        ttk.Button(btns, text="多目标推荐", command=self.show_multi_objective).pack(side="left", padx=2)
        self.expand_btn = ttk.Button(btns, text="展开全部", command=self.toggle_expand, state="disabled")
        self.expand_btn.pack(side="left", padx=2)
        self.status = ttk.Label(out, text="请选择条件后开始推荐。", foreground=MUTED); self.status.grid(row=3, column=0, sticky="w")

        self.part.trace_add("write", lambda *_: self._part_changed())
        self.temp.trace_add("write", lambda *_: self._toggle())

    def _part_changed(self):
        self._toggle()
        if self.results:
            self.status.configure(text="零件样式已变更，当前仍显示上一次推荐结果，请重新点击「开始推荐」。", foreground=WARN_TEXT)

    def _toggle(self):
        self.custom_part.configure(state="normal" if self.part.get()=="自定义…" else "disabled")
        self.custom_temp.configure(state="normal" if self.temp.get()=="自定义…" else "disabled")

    def _toggle_strength_fields(self):
        is_beam = self.check_type.get() == "梁弯曲"
        sec = self.beam_section.get()
        labels = {"矩形": ("截面宽 b mm", "截面高 h mm", True),
                  "圆形": ("直径 d mm", "（不需要）", False),
                  "空心圆": ("外径 D mm", "内径 d mm", True),
                  "自定义": ("抗弯模量 W mm³", "（不需要）", False)}
        lab1, lab2, use_second = labels.get(sec, labels["矩形"])
        if hasattr(self, "beam_section_cb"):
            self.beam_section_cb.configure(state="readonly" if is_beam else "disabled")
        if hasattr(self, "sf_sec1_label"):
            self.sf_sec1_label.set(lab1)
            self.sf_sec2_label.set(lab2)
            self.sf_sec1.configure(state="normal" if is_beam else "disabled")
            self.sf_sec2.configure(state="normal" if (is_beam and use_second) else "disabled")

    def _req(self):
        p = self.custom_part.get().strip() if self.part.get()=="自定义…" else self.part.get()
        if not p: raise ValueError("请输入零件样式")
        if self.temp.get() == "自定义…":
            try: temp = float(self.custom_temp.get().replace("℃","").strip())
            except ValueError: raise ValueError("工作温度请输入数字，例如 185")
            if not math.isfinite(temp): raise ValueError("工作温度必须为有限数字")
        elif self.tempbox.current() > 0:
            temp = self.tiers[self.tempbox.current()]["value"]
        else:
            temp = None
        loads = [v for v in LOADS if self.tagvars[v].get()]
        processes = [v for v in PROCESSES if self.tagvars[v].get()]
        must = [x.strip() for x in self.must.get().replace("，", ",").split(",") if x.strip()]
        must.extend(HARD_MAP[k] for k, v in self.hardvars.items() if v.get())
        weights = build_explicit_weights({k: var.get() for k, var in self.metric.items()})
        req = {"part_type": p, "temperature": temp, "loads": loads, "processes": processes, "must_have": must, "weights": weights}
        hmin = self.hard_min.get().strip(); hmax = self.hard_max.get().strip()
        if hmin or hmax:
            req["hardness_scale"] = self.hard_scale.get().strip() or "HB"
            if hmin: req["hardness_min"] = hmin
            if hmax: req["hardness_max"] = hmax
        req.update(parse_economics_inputs(
            self.eco_vol.get(), self.eco_unit.get(), self.eco_mass.get(), self.eco_util.get(),
            self.eco_costs["machining_cost_cny"].get(), self.eco_costs["heat_treatment_cost_cny"].get(),
            self.eco_costs["surface_treatment_cost_cny"].get()))
        if self.do_check.get():
            spec = make_strength_spec(self.check_type.get(), self.sf_load.get(), self.sf_dim.get(), self.sf_req.get(),
                                      self.beam_section.get(), self.sf_sec1.get(), self.sf_sec2.get(),
                                      mode_label=self.check_mode.get())
            checked_spec = validate_strength_spec(spec)
            if checked_spec["errors"]:
                raise ValueError("强度校核输入有误：" + "；".join(checked_spec["errors"]))
            req["strength_check"] = spec
            req["strength_check_mode"] = spec.get("mode", "enforce")
        analyze_requirements(req)
        return req

    def recommend(self):
        try: req = self._req()
        except ValueError as e: messagebox.showwarning("输入需要确认", str(e)); return
        if not self._worship(): return
        self._run_recommend(req)

    def _screen_scale(self):
        return max(0.55, min(self.winfo_screenwidth() / 1920, self.winfo_screenheight() / 1080))

    def _fullscreen_shell(self, title, bg):
        scale = self._screen_scale()
        win = tk.Toplevel(self)
        win.title(title); win.transient(self); win.configure(bg=bg)
        win.attributes("-fullscreen", True)
        tk.Frame(win, bg=GOLD, height=max(3, round(4 * scale))).pack(side="top", fill="x")
        top = tk.Frame(win, bg=bg)
        top.pack(side="top", fill="x", padx=round(44 * scale), pady=(round(22 * scale), 0))
        tk.Label(top, text="智哥选型", font=("Microsoft YaHei UI", max(16, round(22 * scale)), "bold"), bg=bg, fg="#ffffff").pack(side="left")
        tk.Frame(top, bg=GOLD, width=max(2, round(3 * scale)), height=max(18, round(26 * scale))).pack(side="left", padx=(round(12 * scale), round(12 * scale)))
        tk.Label(top, text="机械材料智能选型助手", font=("Microsoft YaHei UI", max(9, round(12 * scale))), bg=bg, fg="#c6d6e6").pack(side="left")
        return win, scale

    def _fit_font_size(self, text, max_width, weight="bold"):
        lo, hi = 10, max(40, int(max_width / 4))
        while lo < hi:
            mid = (lo + hi + 1) // 2
            probe = tkfont.Font(family="Microsoft YaHei UI", size=mid, weight=weight)
            if probe.measure(text) <= max_width:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def _worship(self):
        while True:
            if not self._worship_round():
                return False
            if not worship_insufficient():
                return True
            if not self._show_worship_insufficient():
                return False

    def _worship_round(self):
        win, s = self._fullscreen_shell("膜拜智哥", NAVY)
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        title_size = self._fit_font_size(WORSHIP_TITLE, sw * 0.96)
        title = tk.Label(win, text=WORSHIP_TITLE, font=("Microsoft YaHei UI", title_size, "bold"), bg=NAVY, fg="#ffffff")
        title.place(relx=0.5, rely=0.5, anchor="center")
        started = {"value": False}
        def start(_e=None):
            started["value"] = True
            win.destroy()
        btn = tk.Button(win, text=WORSHIP_BUTTON, command=start, bg=GOLD, fg=DARK_TEXT, activebackground=GOLD_HOVER, activeforeground=DARK_TEXT, relief="flat", bd=0, highlightthickness=0, font=("Microsoft YaHei UI", max(13, round(24 * s)), "bold"), padx=round(64 * s), pady=round(14 * s), cursor="hand2")
        btn.bind("<Enter>", lambda _e: btn.configure(bg=GOLD_HOVER))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=GOLD))
        tk.Label(win, text="按 Enter 或点击按钮开始  ·  Esc 取消", font=("Microsoft YaHei UI", max(9, round(11 * s))), bg=NAVY, fg="#7f95ad").place(relx=0.5, rely=1.0, y=-round(32 * s), anchor="s")
        win.update_idletasks()
        bw, bh, th = btn.winfo_reqwidth(), btn.winfo_reqheight(), title.winfo_reqheight()
        margin = round(40 * s); top_clear = round(100 * s); bottom_clear = round(95 * s); gap = round(24 * s)
        bands = []
        ymax = int(sh * 0.5 - th / 2 - gap - bh)
        if ymax >= top_clear: bands.append((top_clear, ymax))
        ymin = int(sh * 0.5 + th / 2 + gap)
        ymax = int(sh - bottom_clear - bh)
        if ymin <= ymax: bands.append((ymin, ymax))
        if bands:
            ylo, yhi = random.choice(bands)
            by = random.randint(ylo, yhi)
        else:
            by = random.randint(round(20 * s), max(round(20 * s), int(sh - bh - 20 * s)))
        bx = random.randint(margin, max(margin, int(sw - margin - bw)))
        btn.place(x=bx, y=by); btn.lift()
        win.bind("<Return>", start); win.bind("<Escape>", lambda _e: win.destroy())
        try:
            win.wait_visibility(); win.focus_force(); win.grab_set()
        except tk.TclError:
            pass
        self.wait_window(win)
        return started["value"]

    def _show_worship_insufficient(self):
        win, s = self._fullscreen_shell("膜拜提示", WARN_BG)
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        title_size = self._fit_font_size(WORSHIP_FAIL_TEXT, sw * 0.96)
        retry = {"value": False}
        def again(_e=None):
            retry["value"] = True
            win.destroy()
        body = tk.Frame(win, bg=WARN_BG); body.place(relx=0.5, rely=0.5, anchor="center")
        tk.Label(body, text=WORSHIP_FAIL_TEXT, font=("Microsoft YaHei UI", title_size, "bold"), bg=WARN_BG, fg=WARN_TEXT).pack()
        btn = tk.Button(body, text=WORSHIP_RETRY, command=again, bg=GOLD, fg=DARK_TEXT, activebackground=GOLD_HOVER, activeforeground=DARK_TEXT, relief="flat", bd=0, highlightthickness=0, font=("Microsoft YaHei UI", max(13, round(24 * s)), "bold"), padx=round(64 * s), pady=round(14 * s), cursor="hand2")
        btn.pack(pady=(round(36 * s), 0))
        btn.bind("<Enter>", lambda _e: btn.configure(bg=GOLD_HOVER))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=GOLD))
        tk.Label(win, text="按 Enter 或点击「重新膜拜」  ·  Esc 取消选型", font=("Microsoft YaHei UI", max(9, round(11 * s))), bg=WARN_BG, fg="#9c8b6d").place(relx=0.5, rely=1.0, y=-round(32 * s), anchor="s")
        win.bind("<Return>", again); win.bind("<Escape>", lambda _e: win.destroy())
        try:
            win.wait_visibility(); win.focus_force(); win.grab_set()
        except tk.TclError:
            pass
        self.wait_window(win)
        return retry["value"]

    def _run_recommend(self, req):
        try:
            profile = get_part_profile(req.get("part_type", ""))
            ranked, pending, rejected, _ = recommend(str(DB), str(WEIGHTS), req)
            self.results = ranked; self.last_ranked = ranked; self.rejected = rejected; self.pending = pending; self.req = req
            self.eco_rows = list(ranked) + list(pending) + list(rejected)
            self.profile_name = profile.get("name", "通用零件")
            self.show_all = False
        except Exception as e:
            self.status.configure(text=f"推荐失败：{e}", foreground=ERROR); messagebox.showerror("推荐失败", str(e)); return
        self._render_tree()

    def _render_tree(self):
        req = self.req
        for x in self.tree.get_children(): self.tree.delete(x)
        n = len(self.results)
        if not self.results:
            self.tree.insert("", "end", values=("-", "暂无匹配材料", "-", "-", "-", "-", "-", "-", "-", "没有材料明确满足当前条件"))
            self.status.configure(text=f"{getattr(self, 'profile_name', '通用零件')}：无明确满足的材料；待核实 {len(self.pending)} 种，已淘汰 {len(self.rejected)} 种，请补充数据或放宽筛选条件。", foreground=ERROR)
            self.expand_btn.configure(state="disabled", text="展开全部")
            return
        limit = n if self.show_all else min(TOP_DISPLAY, n)
        for idx in range(limit):
            x = self.results[idx]
            dq_val = x.get("data_quality")
            conf = f"{round(float(dq_val) * 100)}%" if dq_val is not None else ("需核实" if x["low_confidence"] else ("高" if x["completeness"] >= 80 else "中"))
            sc = x.get("strength_check") or {}
            check_status = sc.get("status", "未校核")
            if sc.get("estimated"):
                check_status += "（估算）"
            elif sc.get("errors"):
                check_status = "输入无效"
            eco = x.get("economics") or {}
            if eco.get("material_cost_cny") is not None:
                cost_text = f"{eco['material_cost_cny']:g} 元/件"
            elif eco:
                cost_text = "缺数据"
            else:
                cost_text = "-"
            self.tree.insert("", "end", iid=str(idx), tags=("odd" if (idx + 1) % 2 else "even",),
                             values=(idx + 1, f"{x['material']['name']} / {x['material'].get('grade') or '牌号未记录'}",
                                     f"{x['score']}/100", f"{x['completeness']}%", f"{x['rank_score']}/100",
                                     f"{x.get('decision_score', x['rank_score'])}（{x.get('trust', 1)}）",
                                     conf, check_status, cost_text, explain(x, req)))
        if n > TOP_DISPLAY:
            self.expand_btn.configure(state="normal", text="收起" if self.show_all else f"展开全部（共 {n} 种）")
        else:
            self.expand_btn.configure(state="disabled", text="展开全部")
        hint = "" if self.show_all or n <= TOP_DISPLAY else f"，已折叠其余 {n - TOP_DISPLAY} 种（点“展开全部”查看）"
        self.status.configure(
            text=f"{getattr(self, 'profile_name', '通用零件')}规则：满足 {n} 种、待核实 {len(self.pending)} 种、淘汰 {len(self.rejected)} 种；当前显示前 {limit} 种{hint}。",
            foreground=MUTED)

    def toggle_expand(self):
        if len(self.results) <= TOP_DISPLAY:
            return
        self.show_all = not self.show_all
        self._render_tree()

    def _current(self):
        s = self.tree.selection()
        return self.results[int(s[0])] if s and s[0].isdigit() and int(s[0]) < len(self.results) else None

    def _text_window(self, title, text, geometry="720x560"):
        win = tk.Toplevel(self); win.title(title); win.geometry(geometry); win.minsize(460, 320); win.configure(bg=BG)
        win.columnconfigure(0, weight=1); win.rowconfigure(0, weight=1)
        txt = tk.Text(win, wrap="word", font=("Microsoft YaHei UI", 10), bg=SURFACE, fg=TEXT, insertbackground=TEXT, selectbackground=SELECT_BG, selectforeground="#ffffff", relief="flat", bd=0, highlightthickness=1, highlightbackground=BORDER, highlightcolor=GOLD, padx=12, pady=10)
        txt.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        bar = ttk.Scrollbar(win, orient="vertical", command=txt.yview)
        bar.grid(row=0, column=1, sticky="ns", pady=8)
        txt.configure(yscrollcommand=bar.set)
        txt.insert("1.0", text); txt.configure(state="disabled")
        return win

    def detail(self):
        x = self._current()
        if not x: return
        m = x["material"]
        gaps = "、".join(METRIC_NAMES.get(k, k) for k in x.get("critical_gaps", [])) or "无"
        strength_used = {"yield": "屈服强度（实测/材料数据）", "tensile_fallback": "抗拉强度/2.5（估算，仅供参考，不作为强制合格依据）", "tensile": "抗拉强度"}.get(x.get("strength_basis_used"), "抗拉强度")
        sc = x.get("strength_check") or {}
        sc_line = f"强度校核（{sc.get('mode_label', '普通初选')}）：{strength_check_display(sc)}"
        cond_status = x.get("condition_status") or "未记录"
        src_label = x.get("source_confidence_label") or "低"
        src_val = x.get("source_confidence")
        grade = x.get("recommendation_grade") or {}
        app = x.get("applicability") or {}
        lines = [f"{m['name']}（{m.get('grade') or '牌号未记录'}）",
                 f"选用规则：{x.get('profile_name', '通用零件')} — {x.get('profile_focus', '')}",
                 f"推荐等级：{grade.get('label') or grade.get('grade') or '未评定'}"
                 + (f"（{'；'.join(grade.get('reasons') or [])}）" if grade.get('reasons') else ""),
                 f"零件适用性：{app.get('label') or '未评定'}"
                 + (f"；依据：{'；'.join(app.get('basis') or [])}" if app.get('basis') else ""),
                 f"匹配分（已有数据的可量化指标）：{x['score']}/100",
                 f"数据完整度：{x['completeness']}%（关键指标 {x.get('critical_completeness')}% / 辅助 {x.get('aux_completeness')}%）",
                 f"数据质量系数：{x.get('data_quality', '-')}（来源可信度 {src_label}{f' {src_val}%' if src_val is not None else ''}）",
                 f"综合排序分（性能分×数据质量系数）：{x['rank_score']}/100",
                 f"决策分（综合分×工程风险系数 {x.get('trust', 1)}）：{x.get('decision_score', x['rank_score'])}/100",
                 f"强度评分口径：{strength_used}",
                 f"条件状态：{cond_status}；材料表热处理：{m.get('heat_treatment') or '暂无数据'}",
                 f"结构化材料状态：{x.get('material_state_status') or '未记录'}"]
        for st in (x.get("material_states") or []):
            lines.append("  · 牌号 {} / 热处理 {} / 供应状态 {} / 尺寸状态 {} / 条件 {}{}".format(
                st.get("grade") or "未记录", st.get("heat_treatment") or "未记录",
                st.get("supply_state") or "未记录", st.get("size_state") or "未记录",
                st.get("condition_text") or "未记录", "（默认）" if st.get("is_default") else ""))
        lines += [
                 f"来源可信度：{src_label}{f'（{src_val}%）' if src_val is not None else ''}",
                 f"关键数据缺口：{gaps}",
                 sc_line]
        eco_lines = economics_detail_lines(x.get("economics") or {})
        if eco_lines:
            lines += ["", "经济性估算："] + ["  " + l for l in eco_lines]
        below = x.get("below_threshold") or []
        if below:
            lines.append("低于零件族关键性能下限：" + "、".join(
                f"{b['label']} {b['value']}（下限 {b['floor']}）" for b in below))
        tgap = x.get("threshold_gaps") or []
        if tgap:
            lines.append("关键性能门槛缺数据：" + "、".join(METRIC_NAMES.get(k, k) for k in tgap))
        if x.get("comparison_text"):
            lines.append(f"排名对比：{x['comparison_text']}")
        capped_groups = [g for g in (x.get("weight_groups") or []) if g.get("capped")]
        if capped_groups:
            lines.append("关联指标限权：" + "；".join(
                f"{g.get('label')} {g.get('original_total')}→{g.get('applied_total')}"
                for g in capped_groups))
        for o in (x.get("source_overrides") or m.get("_resolution", {}).get("source_overrides") or []):
            lines.append(f"参数级来源覆盖：{o['label']} 材料表 {o['material_table_value']} → 已采纳 {o['accepted_value']} {o.get('unit','')}（{o.get('source_name','')}）")
        conflicts = x.get("source_conflicts") or m.get("_resolution", {}).get("source_conflicts") or []
        if conflicts:
            lines.append(f"参数级来源冲突：{len(conflicts)} 项，定案前需核实")
        lines += [f"推荐理由：{explain(x, self.req)}", "", "关键参数（统一解析后的取值）："]
        rv = x.get("resolved_values") or {}
        for key, label, unit in PARAM_SPECS:
            if key == "hardness":
                raw_hb = rv.get("hardness_hb")
                lines.append(f"{label}：{_fmt_param(m.get('hardness'), '')}（近似 {_fmt_param(raw_hb, 'HB')}）")
            else:
                lines.append(f"{label}：{_fmt_param(rv.get(key, m.get(key)), unit)}")
        lines += ["", f"适用制造工艺：{m.get('machinability') or '暂无数据'}",
                  f"典型用途/限制：{m.get('typical_uses') or '暂无数据'}"]
        for warning in x.get("warnings", []):
            lines.append(f"工程提示：{warning}")
        self._text_window("材料详情", "\n".join(lines))

    def show_rejected(self):
        rejected = getattr(self, "rejected", None)
        if rejected is None:
            messagebox.showinfo("淘汰材料", "请先点击“开始推荐”，再查看被淘汰的材料。"); return
        if not rejected:
            self._text_window("淘汰材料", "本次筛选没有淘汰任何材料，所有库内材料都进入了推荐列表。")
            return
        lines = [f"共 {len(rejected)} 种材料被硬性筛选淘汰（未进入推荐表）：", ""]
        for x in rejected:
            m = x["material"]
            lines.append(f"· {m['name']} / {m.get('grade') or '牌号未记录'}：{x.get('reason', '不满足筛选条件')}")
        self._text_window("淘汰材料", "\n".join(lines))

    def show_pending(self):
        pending = getattr(self, "pending", None)
        if pending is None:
            messagebox.showinfo("待核实材料", "请先点击“开始推荐”，再查看待核实材料。"); return
        if not pending:
            self._text_window("待核实材料", "本次筛选没有待核实材料，所有未淘汰的材料都已明确满足硬性条件。")
            return
        lines = [f"共 {len(pending)} 种材料未明确淘汰，但存在必需参数缺失、暂不支持自动筛选的条件或强度校核待补充（未进入推荐表）：", ""]
        for x in pending[:120]:
            m = x["material"]
            lines.append(f"· {m['name']} / {m.get('grade') or '牌号未记录'}：{x.get('reason', '缺少必需参数')}")
        if len(pending) > 120:
            lines.append(f"…（仅显示前 120 种）")
        self._text_window("待核实材料", "\n".join(lines))

    def show_economics(self):
        rows = getattr(self, "eco_rows", None)
        if rows is None:
            messagebox.showinfo("经济性评价", "请先点击“开始推荐”，再查看经济性评价。"); return
        self._text_window("经济性评价", "\n".join(economics_lines(rows, getattr(self, "req", None))), geometry="760x560")

    def show_multi_objective(self):
        if not getattr(self, "req", None):
            messagebox.showinfo("多目标推荐", "请先点击“开始推荐”，再查看多目标推荐。"); return
        rows = getattr(self, "last_ranked", [])
        self._text_window("多目标推荐", "\n".join(multi_objective_lines(rows, self.req)), geometry="920x680")

    def add_compare(self):
        x = self._current()
        if not x: messagebox.showinfo("加入对比", "请先选择一条推荐材料。"); return
        if x not in self.compare: self.compare.append(x)
        self.status.configure(text=f"已加入对比 {len(self.compare)} 种材料", foreground=MUTED)

    def show_compare(self):
        if not self.compare: messagebox.showinfo("材料对比", "请先从推荐结果中加入材料。"); return
        win = tk.Toplevel(self); win.title("材料横向对比"); win.geometry("960x520"); win.minsize(560, 360); win.configure(bg=BG)
        win.columnconfigure(0, weight=1); win.rowconfigure(0, weight=1)
        frame = ttk.Frame(win, padding=6); frame.grid(row=0, column=0, sticky="nsew"); frame.columnconfigure(0, weight=1); frame.rowconfigure(0, weight=1)
        cols = ["parameter"] + [str(i) for i in range(len(self.compare))]
        tree = ttk.Treeview(frame, columns=cols, show="headings"); tree.heading("parameter", text="参数"); tree.column("parameter", width=150, stretch=False)
        tree.tag_configure("odd", background=STRIPE); tree.tag_configure("even", background=SURFACE)
        for i, r in enumerate(self.compare):
            m = r["material"]; tree.heading(str(i), text=f"{m['name']} / {m.get('grade') or '无牌号'}"); tree.column(str(i), width=220, stretch=True)
        rows = [("匹配分","score"),("完整度","completeness"),("综合分","rank_score"),("抗拉强度","tensile_strength_mpa"),("屈服强度","yield_strength_mpa"),("弹性模量","elastic_modulus_gpa"),("密度","density_g_cm3"),("最高温度","temperature_max_c"),("硬度","hardness")]
        for idx, (lab, key) in enumerate(rows, 1):
            vals = []
            for r in self.compare:
                vals.append(r.get(key) if key in r else (r["material"].get(key) if r["material"].get(key) not in (None,"") else "暂无数据"))
            tree.insert("", "end", tags=("odd" if idx % 2 else "even",), values=(lab, *vals))
        tree.grid(row=0, column=0, sticky="nsew")
        vbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview); vbar.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=vbar.set)

    def strength_check(self):
        x = self._current()
        if not x:
            messagebox.showwarning("强度校核", "请先在推荐结果中选中要校核的材料（不会自动使用第一名）。"); return
        m = x["material"]
        try:
            spec = make_strength_spec(self.check_type.get(), self.sf_load.get(), self.sf_dim.get(), self.sf_req.get(),
                                      self.beam_section.get(), self.sf_sec1.get(), self.sf_sec2.get())
            checked = validate_strength_spec(spec)
            if checked["errors"]:
                raise ValueError("；".join(checked["errors"]))
        except ValueError as e:
            messagebox.showerror("输入错误", str(e)); return
        profile = get_part_profile((self.req or {}).get("part_type", ""))
        sc = evaluate_strength_check(m, spec, profile, mode="enforce")
        basis = sc.get("strength_basis") or {}
        req = self.req or {}
        temp_txt = "未指定" if req.get("temperature") in (None, "") else f"{req.get('temperature')} ℃"
        part_txt = req.get("part_type") or "未指定"
        cond_status = x.get("condition_status") or "未记录"
        rv = x.get("resolved_values") or (m.get("_resolution") or {}).get("values") or {}
        sy, su = rv.get("yield_strength_mpa"), rv.get("tensile_strength_mpa")
        lines = [
            f"材料：{m.get('name','')} / {m.get('grade') or '牌号未记录'}",
            f"选用条件：零件 {part_txt}；使用温度 {temp_txt}",
            f"材料状态/热处理：{cond_status}；材料表热处理：{m.get('heat_treatment') or '暂无数据'}",
            f"结构化状态记录：{x.get('material_state_status') or '未记录'}",
            f"解析强度：屈服强度 {sy if sy is not None else '暂无'} MPa；"
            f"抗拉强度 {su if su is not None else '暂无'} MPa",
            f"校核项目：{sc.get('mode') or spec.get('type')}（{sc.get('mode_label', '强制校核')}）",
            f"状态：{sc.get('status')}{'（估算，不能作为强制校核合格依据）' if sc.get('estimated') else ''}",
        ]
        if basis:
            lines.append(f"本次采用强度基准：{basis.get('label', '')}（{basis.get('basis_used', '')}）= {basis.get('value', '')} MPa")
        if sc.get("calculated_stress") is not None:
            lines += [
                f"计算应力：{sc.get('calculated_stress')} MPa",
                f"许用应力：{sc.get('allowable_stress')} MPa",
                f"安全系数：{sc.get('safety_factor')}（要求 ≥ {sc.get('required_safety_factor')}）",
            ]
        if sc.get("section_modulus_mm3") is not None:
            lines.append(f"截面：{sc.get('section_type')}，W={sc.get('section_modulus_mm3')} mm³")
        if sc.get("errors"):
            lines.append("输入错误：" + "；".join(sc["errors"]))
        if sc.get("missing"):
            lines.append("缺少条件：" + "、".join(sc["missing"]))
        ctype = sc.get("mode") or ("threshold" if "min_strength_mpa" in spec else spec.get("type"))
        assume = check_assumptions(ctype)
        if assume:
            lines += [
                f"适用条件（{assume['name']}）：{assume['applies']}",
                f"基本假设：{assume['assumptions']}",
                f"不适用：{assume['not_applies']}",
            ]
        lines += [
            f"说明：{sc.get('note') or '无'}",
            "",
            "注：以上为初步估算，最终设计需结合详细载荷谱、应力集中及相关标准。",
        ]
        self._text_window("强度校核结果", "\n".join(lines), "640x460")

    def export_html(self):
        if not self.results: messagebox.showwarning("导出报告", "请先进行材料推荐。"); return
        path = asksaveasfilename(defaultextension=".html", filetypes=[("HTML 文件", "*.html")], initialfile="选型报告.html")
        if not path: return
        try:
            x = self._current() or self.results[0]
            sens = None
            if len(self.results) >= 2:
                try:
                    sens = weight_sensitivity(str(DB), str(WEIGHTS), self.req, top=5, samples=12)
                except Exception:
                    sens = None
            generate_html(x["material"], self.req, self.results, output_path=path, sensitivity=sens)
            messagebox.showinfo("导出成功", f"HTML 报告已保存：\n{path}")
            if messagebox.askyesno("打开报告", "是否现在在浏览器中打开？"): webbrowser.open(path)
        except Exception as e: messagebox.showerror("导出失败", str(e))

    def export_csv(self):
        if not self.results: messagebox.showwarning("导出 CSV", "请先进行材料推荐。"); return
        path = asksaveasfilename(defaultextension=".csv", filetypes=[("CSV 文件", "*.csv")], initialfile="选型结果.csv")
        if not path: return
        try:
            export_csv(self.results, output_path=path)
            messagebox.showinfo("导出成功", f"CSV 已保存：\n{path}")
        except Exception as e: messagebox.showerror("导出失败", str(e))

    def _db(self):
        t = self.dbtab; t.columnconfigure(0, weight=1); t.rowconfigure(1, weight=1)
        bar = ttk.Frame(t); bar.grid(row=0, column=0, sticky="ew", pady=(0,4))
        ttk.Label(bar, text="搜索").pack(side="left")
        self.q = tk.StringVar(); entry = ttk.Entry(bar, textvariable=self.q, width=32)
        entry.pack(side="left", padx=6, fill="x", expand=True); entry.bind("<Return>", lambda _e: self._refresh())
        ttk.Button(bar, text="刷新", command=self._refresh).pack(side="left")
        ttk.Button(bar, text="查看详情", command=self._db_detail).pack(side="right")
        frame = ttk.Frame(t); frame.grid(row=1, column=0, sticky="nsew"); frame.columnconfigure(0, weight=1); frame.rowconfigure(0, weight=1)
        self.dbtree = ttk.Treeview(frame, columns=("id","name","grade","tensile","modulus","density","hardness","temp","source"), show="headings")
        for k, tt, wdt, stretch in [("id","ID",45,False),("name","材料",150,True),("grade","牌号",95,False),("tensile","抗拉强度(MPa)",105,False),("modulus","弹性模量(GPa)",105,False),("density","密度(g/cm³)",95,False),("hardness","硬度",105,False),("temp","最高温度(℃)",95,False),("source","数据来源",240,True)]:
            self.dbtree.heading(k, text=tt); self.dbtree.column(k, width=wdt, stretch=stretch, minwidth=60)
        self.dbtree.tag_configure("odd", background=STRIPE)
        self.dbtree.tag_configure("even", background=SURFACE)
        self.dbtree.grid(row=0, column=0, sticky="nsew")
        bar2 = ttk.Scrollbar(frame, orient="vertical", command=self.dbtree.yview)
        bar2.grid(row=0, column=1, sticky="ns"); self.dbtree.configure(yscrollcommand=bar2.set)
        self._refresh()

    def _refresh(self):
        for x in self.dbtree.get_children(): self.dbtree.delete(x)
        q = self.q.get().lower()
        for idx, m in enumerate(get_materials(str(DB)), 1):
            if q and q not in f"{m['name']} {m.get('grade') or ''}".lower(): continue
            values = (
                m['id'], m['name'], m.get('grade') or "暂无数据",
                _fmt_param(m.get('tensile_strength_mpa'), missing="—"),
                _fmt_param(m.get('elastic_modulus_gpa'), missing="—"),
                _fmt_param(m.get('density_g_cm3'), missing="—"),
                _fmt_param(m.get('hardness'), missing="—"),
                _fmt_param(m.get('temperature_max_c'), missing="—"),
                m.get('source') or "暂无数据",
            )
            self.dbtree.insert("", "end", iid=str(m['id']), tags=("odd" if idx % 2 else "even",), values=values)

    def _db_detail(self):
        s = self.dbtree.selection()
        if not s: return
        m = next((x for x in get_materials(str(DB)) if str(x['id']) == s[0]), None)
        if not m: return
        lines = [f"材料：{m['name']}", f"牌号：{m.get('grade') or '暂无数据'}",
                 f"类别：{m.get('category') or '暂无数据'}", "", "关键性能参数："]
        for key, label, unit in PARAM_SPECS:
            lines.append(f"{label}：{_fmt_param(m.get(key), unit)}")
        lines += ["", f"热处理：{m.get('heat_treatment') or '暂无数据'}",
                  f"典型用途：{m.get('typical_uses') or '暂无数据'}",
                  f"来源：{m.get('source') or '暂无数据'}"]
        self._text_window("材料详情", "\n".join(lines))

if __name__ == "__main__":
    App().mainloop()
