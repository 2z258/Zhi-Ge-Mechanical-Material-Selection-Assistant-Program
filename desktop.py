"""
智哥选型 - 桌面界面 (Tkinter + Pillow)

视觉体系 v4.0：Apple macOS / iOS Liquid Glass + 现代工业科技风
- 全局设计令牌：任务书浅色色板，F3F6FA / #3478D4。
- 玻璃参数（单一来源）：
- 真实 Liquid Glass：分层背景场景（渐变+色晕+工程等高线），每个玻璃面板对其背后真实背景区域做高斯模糊
  + 白色透射 + 边缘高光 + 柔和阴影（非伪折射）
- 玻璃层级：GlassSidebar / GlassToolbar(标题栏) / GlassPanel(卡片) / GlassDialog / GlassButton
- 组件库：GlassCard / MacButton / Chip / Segmented / Pill / ScoreChart /
  Spinner / NavItem / GlassDialog（毛玻璃、焦点环、键盘可达、淡入动效）
- 页面：材料选型（双栏响应式）/ 材料数据库 / 历史记录 / 关于
- 降级：ZG_FLAT=1 或无 Pillow 时回退扁平卡片；系统关闭动画时跳过动效
"""

import ctypes, math, os, queue, re, sqlite3, threading, time, tkinter as tk, tkinter.font as tkfont, weakref, webbrowser
from tkinter import ttk
from tkinter.filedialog import asksaveasfilename

from core import (
    analyze_requirements, evaluate_strength_check, get_materials, temp_tiers, explain, run_checks, PARAM_SPECS,
    recommend, get_part_profile, strength_check_display, validate_strength_spec, METRIC_NAMES, QUANTIFIED_METRICS,
    weight_sensitivity, check_assumptions, economics_lines, economics_detail_lines, ECONOMY_PROCESS_FIELDS,
    multi_objective_lines,
)
from pathlib import Path

from version import (
    APP_NAME, APP_VERSION, APP_DISPLAY_NAME, APP_TITLEBAR_SUBTITLE, APP_TYPE, APP_SUBTITLE,
    APP_PLATFORM, APP_STATUS, APP_TAGLINE, APP_CHANGELOG, APP_ICON_PNG, APP_ICON_ICO,
)

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "materials.db"
WEIGHTS = ROOT / "rules" / "weights.json"

# ═══════════════════════════ 设计令牌（单一来源） ═══════════════════════════
# 色彩：浅色主题（任务书色板）+ Apple 科技蓝；正文对比度按 WCAG 2.x 校验 ≥ 4.5:1
BG = "#d8e4ef"
SIDEBAR_BG = "#c4d5e5"
BG_2 = SIDEBAR_BG
SCENE_BASE = "#d2e0ed"
SURFACE = "#edf3f9"
SURFACE_2 = "#dce8f3"
GLASS_BODY = "#d9e6f2"
INPUT_BG = "#e7eff7"
INPUT_BORDER = "#aebfd2"
BORDER = "#bfcedf"
BORDER_STRONG = "#9badc2"
TEXT = "#202938"             # 主文本（任务书 #202938）
MUTED = "#495c72"
HINT = "#50647b"
TERTIARY = "#a8b5c5"         # 辅助色（装饰：图标/分隔/禁用）
ACCENT = "#3478d4"           # 主色（任务书 #3478D4）
ACCENT_DEEP = "#2563b0"      # 按下态
ACCENT_SOFT = "#e3edf9"      # 选中浅底
ACCENT_BORDER = "#b7d2f0"    # 选中边框
ON_ACCENT = "#ffffff"
SELECT_BG = "#d8e7f8"        # 表格选中行（深字）
SELECT_TEXT = "#16324c"
STRIPE = "#e3edf7"
SUCCESS = "#126538"
SUCCESS_SOFT = "#e2f2ea"
WARN = "#8e400c"
WARN_SOFT = "#fbf0e0"
ERROR = "#a52f25"
ERROR_SOFT = "#fae9e7"
GRADE_COLORS = {"A": SUCCESS, "B": ACCENT_DEEP, "C": WARN, "D": ERROR}
GRADE_SOFT = {"A": SUCCESS_SOFT, "B": ACCENT_SOFT, "C": WARN_SOFT, "D": ERROR_SOFT}
TRAFFIC = {"close": "#ff5f57", "min": "#febc2e", "zoom": "#28c840"}
TRAFFIC_SYMBOL = {"close": "#7a2a26", "min": "#8a6a1f", "zoom": "#1f7a33"}
TRAFFIC_OFF = "#c2cfd9"
BTN_DISABLED = "#a3b4c2"


# 圆角（逻辑 px）
R_CARD = 14
R_INNER = 10
R_CTRL = 8

# 字体（Windows 11 界面字体 + Consolas 数据字）
FONT = "Microsoft YaHei UI"
F_NUM = "Consolas"
F_TITLEBAR = (FONT, 11, "bold")
F_SUB = (FONT, 9)
F_TITLE = (FONT, 15, "bold")
F_SECTION = (FONT, 12, "bold")
F_LABEL = (FONT, 11)
F_CTRL = (FONT, 12)
F_BODY = (FONT, 12)
F_HEAD = (FONT, 11, "bold")
F_TABLE = (FONT, 11)
F_HINT = (FONT, 10)
F_RESULTS = (FONT, 16, "bold")
F_DLG = (FONT, 13, "bold")
F_NUM_S = (F_NUM, 11)
F_NUM_B = (F_NUM, 11, "bold")
F_NUM_L = (F_NUM, 13, "bold")

# 动效时长（毫秒）；系统关闭动画效果时全部跳过
DUR_FAST = 120
DUR = 180
DUR_SLOW = 260


def _reduce_motion():
    """读取 Windows「动画效果」偏好；环境变量 ZG_NO_MOTION=1 可强制关闭动效。"""
    if os.environ.get("ZG_NO_MOTION"):
        return True
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop")
        mask, _ = winreg.QueryValueEx(k, "UserPreferenceMask")
        winreg.CloseKey(k)
        return not (mask & 0x80)
    except Exception:
        return False


ANIM = not _reduce_motion()


def _enable_dpi_awareness():
    """进程 DPI 感知：必须在创建 Tk 根窗口之前调用，否则高分屏下窗口会被位图放大而发虚。"""
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _dpi_scale():
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi > 0:
            return max(0.75, min(3.0, dpi / 96.0))
    except Exception:
        pass
    return 1.0


_enable_dpi_awareness()
S = _dpi_scale()                     # 逻辑像素 → 物理像素倍率：100% 屏为 1.0，150% 屏为 1.5。

def px(v):
    """逻辑像素 → 物理像素。"""
    return int(round(v * S))


try:
    from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageTk
    _PIL_OK = True
except Exception:
    _PIL_OK = False


# 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?图像基础工具 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?
def _rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def _hx(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in rgb)


def _mix(c1, c2, t):
    a = c1 if isinstance(c1, tuple) else _rgb(c1)
    b = c2 if isinstance(c2, tuple) else _rgb(c2)
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


_VGRAD_CACHE = {}


def _vgrad(w, h, top, bottom):
    """纵向线性渐变 RGB 图（按尺寸与端点色缓存）。"""
    w, h = max(1, int(w)), max(1, int(h))
    a = top if isinstance(top, tuple) else _rgb(top)
    b = bottom if isinstance(bottom, tuple) else _rgb(bottom)
    key = (w, h, a, b)
    hit = _VGRAD_CACHE.get(key)
    if hit is not None:
        return hit
    strip = Image.new("RGB", (1, h))
    p = strip.load()
    den = max(1, h - 1)
    for y in range(h):
        t = y / den
        p[0, y] = (int(a[0] + (b[0] - a[0]) * t), int(a[1] + (b[1] - a[1]) * t), int(a[2] + (b[2] - a[2]) * t))
    img = strip.resize((w, h), Image.BILINEAR)
    if len(_VGRAD_CACHE) > 512:
        _VGRAD_CACHE.clear()
    _VGRAD_CACHE[key] = img
    return img


_CORNER_MASK_CACHE = {}


def _corner_mask(w, h, r, corners=(True, True, True, True), ss=2):
    """抗锯齿圆角遮罩（L）；corners=(左上, 右上, 右下, 左下)，False 表示该角保持直角。"""
    w, h = max(1, int(w)), max(1, int(h))
    key = (w, h, int(round(r)), tuple(corners))
    hit = _CORNER_MASK_CACHE.get(key)
    if hit is not None:
        return hit
    W, H = w * ss, h * ss
    R = max(0, min(int(round(r * ss)), W // 2, H // 2))
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=255)
    if R > 0:
        for on, box in zip(corners, ((0, 0, R, R), (W - R, 0, W, R), (W - R, H - R, W, H), (0, H - R, R, H))):
            if not on:
                d.rectangle(box, fill=255)
    img = m.resize((w, h), Image.BILINEAR)
    if len(_CORNER_MASK_CACHE) > 1024:
        _CORNER_MASK_CACHE.clear()
    _CORNER_MASK_CACHE[key] = img
    return img


def _add_glow(img, box, color, alpha):
    """在 RGB 图上叠加一块椭圆形柔光。"""
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    if x1 - x0 < 2 or y1 - y0 < 2 or alpha <= 0:
        return
    sw, sh = 48, 24
    mask = Image.new("L", (sw, sh), 0)
    p = mask.load()
    for yy in range(sh):
        dy = (yy + 0.5) / sh * 2 - 1
        for xx in range(sw):
            dx = (xx + 0.5) / sw * 2 - 1
            dist = math.hypot(dx, dy)
            if dist < 1.0:
                p[xx, yy] = int(255 * alpha * (1 - dist) ** 2)
    mask = mask.resize((x1 - x0, y1 - y0), Image.BICUBIC)
    rgb = color if isinstance(color, tuple) else _rgb(color)
    layer = Image.new("RGB", (x1 - x0, y1 - y0), rgb)
    ix0, iy0 = max(0, x0), max(0, y0)
    ix1, iy1 = min(img.width, x1), min(img.height, y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return
    crop = (ix0 - x0, iy0 - y0, ix1 - x0, iy1 - y0)
    img.paste(layer.crop(crop), (ix0, iy0), mask.crop(crop))


_FONT_OBJS = {}


def _font_obj(spec):
    fam = spec[0]
    size = spec[1]
    weight = "bold" if len(spec) > 2 and spec[2] == "bold" else "normal"
    key = (fam, size, weight)
    f = _FONT_OBJS.get(key)
    if f is None:
        f = tkfont.Font(family=fam, size=size, weight=weight)
        if len(_FONT_OBJS) > 256:
            _FONT_OBJS.clear()
        _FONT_OBJS[key] = f
    return f


def _text_w(text, spec):
    return _font_obj(spec).measure(str(text))


# ───────────────────── Liquid Glass 引擎 ─────────────────────
# 真实背景模糊：窗口内绘制有层次的背景场景（渐变 + 色晕 + 工程等高线），
# 每个玻璃面板对其背后真实背景区域做高斯模糊 + 白色透射 + 边缘高光。
# ZG_FLAT=1 或无 Pillow 时降级为扁平表面。
GLASS_OK = _PIL_OK and not os.environ.get("ZG_FLAT")


class _GlassLevel:
    """玻璃层级：模糊半径(逻辑px) / 透射alpha / 边缘高光alpha / 透射色 / 阴影强度。"""

    def __init__(self, name, blur, alpha, edge, tint=(255, 255, 255), shadow=0.0):
        self.name = name
        self.blur = blur
        self.alpha = alpha
        self.edge = edge
        self.tint = tint
        self.shadow = shadow


GLASS_LEVELS = {
    "sidebar": _GlassLevel("sidebar", 26, 0.42, 0.69, tint=(235, 244, 252), shadow=0.13),
    "toolbar": _GlassLevel("toolbar", 26, 0.53, 0.76, tint=(239, 247, 253), shadow=0.14),
    "hero":    _GlassLevel("hero", 26, 0.43, 0.73, tint=(215, 234, 250), shadow=0.12),
    "card":    _GlassLevel("card", 17, 0.52, 0.63, tint=(235, 243, 250), shadow=0.09),
    "soft":    _GlassLevel("soft", 17, 0.64, 0.45, tint=(221, 234, 246)),
    "data":    _GlassLevel("data", 17, 0.78, 0.52, tint=(232, 241, 249)),
    "dialog":  _GlassLevel("dialog", 24, 0.83, 0.70, tint=(225, 237, 248)),
}


class _WeakImgDict:
    """以 id(img) 为键的弱引用缓存：PIL Image 不可哈希（也不能作 WeakKeyDictionary 的键），
    故用 id + weakref 回调清理；条目随图片被回收自动移除，id 复用时经 ref() 校验。"""

    def __init__(self):
        self._d = {}

    def get(self, img):
        item = self._d.get(id(img))
        if item is not None and item[0]() is img:
            return item[1]
        return None

    def set(self, img, value):
        key = id(img)
        d = self._d

        def _drop(ref, key=key, d=d):
            cur = d.get(key)
            if cur is not None and cur[0] is ref:
                d.pop(key, None)

        try:
            ref = weakref.ref(img, _drop)
        except TypeError:
            return
        d[key] = (ref, value)


_SCENE_CACHE = {}
_BLOB_PROTOS = {}
_BLUR_CACHE = _WeakImgDict()   # scene 图 -> {radius: 模糊后的全幅图}
_GLASS_CACHE = _WeakImgDict()  # scene 图 -> {(ox,oy,w,h,level名,radius): 玻璃图}
_SHADOW_CACHE = _WeakImgDict()  # base 图 -> {rects: 含阴影场景图}
ZG_BLUR_RADII = tuple({lv.blur * S for lv in GLASS_LEVELS.values()})


def _radial_blob(color, alpha, r):
    """径向柔光晕（RGBA），原型 128px 缓存后缩放。"""
    key = (tuple(color), round(alpha, 2))
    proto = _BLOB_PROTOS.get(key)
    if proto is None:
        s = 128
        m = Image.new("L", (s, s), 0)
        dm = ImageDraw.Draw(m)
        for i in range(s // 2, 0, -1):
            a = int(255 * (1 - i / (s / 2)) ** 1.7)
            dm.ellipse([s // 2 - i, s // 2 - i, s // 2 + i, s // 2 + i], fill=a)
        proto = Image.new("RGBA", (s, s), tuple(color) + (255,))
        proto.putalpha(m)
        _BLOB_PROTOS[key] = proto
    size = max(8, int(r * 2))
    img = proto.resize((size, size), Image.BICUBIC)
    if alpha < 1.0:
        img.putalpha(img.getchannel("A").point(lambda v: int(v * alpha)))
    return img


_SCENE_BASE_LOCK = threading.Lock()


def _scene_base(W, H):
    """按窗口尺寸缓存蓝灰底色和径向光影（跨线程加锁，避免预热与场景线程重复计算）。"""
    W, H = max(64, int(W)), max(64, int(H))
    key = (W, H)
    img = _SCENE_CACHE.get(key)
    if img is not None:
        return img
    with _SCENE_BASE_LOCK:
        img = _SCENE_CACHE.get(key)
        if img is not None:
            return img
        base = _vgrad(W, H, (201, 217, 233), (191, 207, 223)).convert("RGBA")
        blobs = [
            (0.13, 0.16, 0.54, (226, 236, 245), 0.94),
            (0.86, 0.13, 0.46, (218, 235, 249), 0.94),
            (0.53, 0.81, 0.57, (228, 235, 242), 0.88),
            (0.99, 0.95, 0.51, (140, 172, 205), 0.65),
            (0.38, 0.35, 0.34, (151, 186, 219), 0.42),
        ]
        for fx, fy, fr, color, alpha in blobs:
            r = max(48, int(fr * W))
            blob = _radial_blob(color, alpha, r)
            base.alpha_composite(blob, (int(fx * W) - r, int(fy * H) - r))
        out = base.convert("RGB")
        if len(_SCENE_CACHE) > 3:
            _SCENE_CACHE.clear()
        _SCENE_CACHE[key] = out
        return out


def _prewarm_scene(W, H):
    """后台预热指定尺寸的底色场景（供 __init__ 提前计算，不占用场景管线）。"""
    try:
        _scene_base(W, H)
    except Exception:
        pass


def _crop_scene(scene, ox, oy, w, h):
    """按窗口坐标裁剪场景区域（越界保护）。"""
    sw, sh = scene.size
    ox, oy = int(ox), int(oy)
    x0, y0 = max(0, ox), max(0, oy)
    x1, y1 = min(sw, ox + w), min(sh, oy + h)
    if x1 <= x0 or y1 <= y0:
        return Image.new("RGB", (w, h), _rgb(SCENE_BASE))
    region = scene.crop((x0, y0, x1, y1))
    if (x1 - x0, y1 - y0) != (w, h):
        full = Image.new("RGB", (w, h), _rgb(SCENE_BASE))
        full.paste(region, (x0 - ox, y0 - oy))
        region = full
    return region


def _blur_scene_image(scene, radius):
    """全幅场景高斯模糊（纯 PIL，可在后台线程调用）：半幅模糊后回放大 + 轻微提色。"""
    half_size = (max(1, scene.width // 2), max(1, scene.height // 2))
    backdrop = scene.resize(half_size, Image.Resampling.BILINEAR)
    backdrop = backdrop.filter(ImageFilter.GaussianBlur(radius / 2))
    backdrop = ImageEnhance.Color(backdrop).enhance(1.16)
    return backdrop.resize(scene.size, Image.Resampling.BILINEAR)


def _blurred_scene(scene, radius):
    entry = _BLUR_CACHE.get(scene)
    if entry is None:
        entry = {}
        _BLUR_CACHE.set(scene, entry)
    img = entry.get(radius)
    if img is None:
        img = _blur_scene_image(scene, radius)
        if len(entry) > 8:
            entry.clear()
        entry[radius] = img
    return img


def glass_image(scene, ox, oy, w, h, level, radius):
    """玻璃面板图（RGB 全不透明）：背后真实背景高斯模糊 + 透射色 + 边缘高光 + 底部内阴影。
    圆角外保留原始场景像素，与背景无缝。同一场景+矩形+层级只合成一次（缓存）。"""
    w, h = max(4, int(w)), max(4, int(h))
    r = max(0, min(int(radius), w // 2, h // 2))
    gkey = (int(ox), int(oy), w, h, level.name, r)
    entry = _GLASS_CACHE.get(scene)
    if entry is not None:
        hit = entry.get(gkey)
        if hit is not None:
            return hit
    region = _crop_scene(scene, ox, oy, w, h)
    blurred = _crop_scene(_blurred_scene(scene, level.blur * S), ox, oy, w, h) if GLASS_OK else region
    glass = Image.blend(blurred, Image.new("RGB", (w, h), level.tint), level.alpha).convert("RGBA")
    sheen_height = min(h, px(40))
    sheen_mask = Image.new("L", (1, sheen_height))
    sheen_mask.putdata([round(48 * (1 - y / sheen_height) ** 2) for y in range(sheen_height)])
    sheen = Image.new("RGBA", (w, sheen_height), (245, 250, 255))
    sheen.putalpha(sheen_mask.resize((w, sheen_height)))
    glass.alpha_composite(sheen)
    mask = _corner_mask(w, h, r)
    out = Image.composite(glass, region.convert("RGBA"), mask)
    highlights = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(highlights)
    ea = int(255 * level.edge)
    d.rounded_rectangle((0.5, 0.5, w - 1.5, h - 1.5), radius=r, outline=(255, 255, 255, ea), width=max(1, px(1)))
    if r > 0:
        d.line([(r, 1), (w - r - 1, 1)], fill=(255, 255, 255, ea), width=max(1, px(1)))
    d.line([(r, h - 2), (w - r - 1, h - 2)], fill=(62, 91, 122, 25), width=1)
    img = Image.alpha_composite(out, highlights).convert("RGB")
    if entry is None:
        entry = {}
        _GLASS_CACHE.set(scene, entry)
    if len(entry) > 128:
        entry.clear()
    entry[gkey] = img
    return img


_FLAT_CACHE = {}


def flat_panel_image(w, h, r, variant="glass"):
    """降级扁平卡片背景（RGB）：纯色面板 + 细边框，用于 ZG_FLAT 或场景未就绪时。"""
    w, h = max(4, int(w)), max(4, int(h))
    r = max(0, min(int(r), w // 2, h // 2))
    key = (w, h, r, variant)
    hit = _FLAT_CACHE.get(key)
    if hit is not None:
        return hit
    fill = _rgb(SURFACE if variant == "plain" else GLASS_BODY)
    edge = _rgb(BORDER)
    img = Image.new("RGB", (w, h), _rgb(BG))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill=fill, outline=edge, width=max(1, px(1)))
    if len(_FLAT_CACHE) > 128:
        _FLAT_CACHE.clear()
    _FLAT_CACHE[key] = img
    return img


def _scene_with_shadows(base, rects):
    """把面板柔和阴影烘焙进场景副本。rects: [(x, y, w, h, radius, alpha, ...), ...] 窗口坐标。"""
    if not rects:
        return base
    rects = tuple(rects)
    entry = _SHADOW_CACHE.get(base)
    if entry is None:
        entry = {}
        _SHADOW_CACHE.set(base, entry)
    hit = entry.get(rects)
    if hit is not None:
        return hit
    img = base.convert("RGBA")
    for x, y, w, h, r, alpha, *_ in rects:
        pad = max(6, int(12 * S))
        sw, sh = w + pad * 2, h + pad * 2
        m = Image.new("L", (sw, sh), 0)
        dm = ImageDraw.Draw(m)
        dm.rounded_rectangle((pad, pad, pad + w - 1, pad + h - 1), radius=max(0, int(r)), fill=int(255 * alpha))
        for blur, offset, strength in ((3, 1, 0.45), (8, 4, 0.65)):
            mask = m.filter(ImageFilter.GaussianBlur(max(2, px(blur))))
            mask = ImageChops.subtract(mask, m)
            shadow = Image.new("RGBA", (sw, sh), (62, 91, 122))
            shadow.putalpha(mask.point(lambda value: int(value * strength)))
            img.alpha_composite(shadow, (x - pad, y - pad + px(offset)))
    out = img.convert("RGB")
    if len(entry) > 8:
        entry.clear()
    entry[rects] = out
    return out


class SceneCanvas(tk.Canvas):
    """背景场景画布：绘制全局场景（含面板阴影）在自身窗口矩形内的区域。"""

    def __init__(self, master, **kw):
        super().__init__(master, highlightthickness=0, bd=0, **kw)
        self._photo = None
        self._key = None
        self.bind("<Configure>", lambda _e: self._paint())
        top = self.winfo_toplevel()
        reg = getattr(top, "_zg_scene_regs", None)
        if reg is not None:
            reg.append(self)

    def _paint(self):
        top = self.winfo_toplevel()
        fn = getattr(top, "_zg_scene", None)
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4 or fn is None:
            return
        try:
            scene, sid = fn()
        except Exception:
            return
        if scene is None:
            self.configure(bg=BG)
            return
        ox = self.winfo_rootx() - top.winfo_rootx()
        oy = self.winfo_rooty() - top.winfo_rooty()
        key = (sid, ox, oy, w, h)
        if key == self._key:
            return
        self._key = key
        region = _crop_scene(scene, ox, oy, w, h)
        self._photo = ImageTk.PhotoImage(region, master=self)
        self.delete("zg_scene")
        self.create_image(0, 0, image=self._photo, anchor="nw", tags="zg_scene")

    def invalidate(self):
        self._key = None
        self._paint()


# 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?图标（统一线性体系，3x 超采样） 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?
_ICON_CACHE = {}
_TKICON_CACHE = {}


def timage(widget, name, size, color):
    """图标 → 常驻 PhotoImage（缓存，防止被 GC 回收导致画布崩溃）。"""
    key = (name, size, color)
    hit = _TKICON_CACHE.get(key)
    if hit is not None:
        return hit
    ph = ImageTk.PhotoImage(image=icon(name, size, color), master=widget)
    _TKICON_CACHE[key] = ph
    return ph


def icon(name, size, color, alpha=255):
    """线性图标：slider/database/info/search/check/alert/chart/doc/plus/x/crosshair/chev。"""
    key = (name, size, color, alpha)
    hit = _ICON_CACHE.get(key)
    if hit is not None:
        return hit
    ss = 3
    N = max(8, size * ss)
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = _rgb(color) + (alpha,)
    wdt = max(2, int(round(1.7 * ss)))
    m = N * 0.16
    x0, y0, x1, y1 = m, m, N - m, N - m

    def line(a, b, wd=wdt):
        d.line([a, b], fill=c, width=wd, joint="curve")
        for p in (a, b):
            r = wd / 2
            d.ellipse((p[0] - r, p[1] - r, p[0] + r, p[1] + r), fill=c)

    def dot(cx, cy, r, fill=None):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill or c)

    if name == "slider":
        for frac, kx in ((0.16, 0.32), (0.5, 0.66), (0.84, 0.44)):
            yy = y0 + (y1 - y0) * frac
            line((x0, yy), (x1, yy))
            dot(x0 + (x1 - x0) * kx, yy, wdt * 1.2)
    elif name == "database":
        eh = (y1 - y0) * 0.30
        d.ellipse((x0, y0, x1, y0 + eh), outline=c, width=wdt)
        line((x0, y0 + eh / 2), (x0, y1 - eh / 2))
        line((x1, y0 + eh / 2), (x1, y1 - eh / 2))
        d.arc((x0, y1 - eh, x1, y1), 0, 180, fill=c, width=wdt)
        d.arc((x0, (y0 + y1) / 2 - eh / 2, x1, (y0 + y1) / 2 + eh / 2), 0, 180, fill=c, width=wdt)
    elif name == "info":
        r = (x1 - x0) / 2
        d.ellipse((x0, y0, x1, y1), outline=c, width=wdt)
        dot(N / 2, y0 + r * 0.42, wdt * 0.75)
        line((N / 2, y0 + r * 0.72), (N / 2, y1 - r * 0.30))
    elif name == "search":
        r = (x1 - x0) * 0.38
        cx, cy = N * 0.44, N * 0.44
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=c, width=wdt)
        line((cx + r * 0.72, cy + r * 0.72), (x1, y1))
    elif name == "check":
        line((N * 0.20, N * 0.52), (N * 0.42, N * 0.74))
        line((N * 0.42, N * 0.74), (N * 0.82, N * 0.28))
    elif name == "alert":
        line((N * 0.5, y0 + N * 0.04), (x1, y1))
        line((x1, y1), (x0, y1))
        line((x0, y1), (N * 0.5, y0 + N * 0.04))
        dot(N * 0.5, N * 0.52, wdt * 0.62)
        line((N * 0.5, N * 0.66), (N * 0.5, N * 0.80))
    elif name == "chart":
        line((x0, y1), (x1, y1))
        line((N * 0.30, y1 - (y1 - y0) * 0.42), (N * 0.30, y1))
        line((N * 0.50, y1 - (y1 - y0) * 0.78), (N * 0.50, y1))
        line((N * 0.70, y1 - (y1 - y0) * 0.58), (N * 0.70, y1))
    elif name == "doc":
        d.rounded_rectangle((x0, y0, x1, y1), radius=wdt, outline=c, width=wdt)
        line((x0 + (x1 - x0) * 0.28, N * 0.42), (x1 - (x1 - x0) * 0.28, N * 0.42))
        line((x0 + (x1 - x0) * 0.28, N * 0.58), (x1 - (x1 - x0) * 0.28, N * 0.58))
    elif name == "plus":
        line((N * 0.5, y0 + (y1 - y0) * 0.15), (N * 0.5, y1 - (y1 - y0) * 0.15))
        line((x0 + (x1 - x0) * 0.15, N * 0.5), (x1 - (x1 - x0) * 0.15, N * 0.5))
    elif name == "x":
        o = (x1 - x0) * 0.38
        line((N * 0.5 - o, N * 0.5 - o), (N * 0.5 + o, N * 0.5 + o))
        line((N * 0.5 + o, N * 0.5 - o), (N * 0.5 - o, N * 0.5 + o))
    elif name == "chev":
        line((N * 0.30, N * 0.42), (N * 0.50, N * 0.60))
        line((N * 0.50, N * 0.60), (N * 0.70, N * 0.42))
    elif name == "crosshair":
        r = (x1 - x0) * 0.36
        d.ellipse((N / 2 - r, N / 2 - r, N / 2 + r, N / 2 + r), outline=c, width=wdt)
        line((N / 2, y0), (N / 2, y0 + (N / 2 - r - wdt)))
        line((N / 2, y1 - (N / 2 - r - wdt)), (N / 2, y1))
        line((x0, N / 2), (x0 + (N / 2 - r - wdt), N / 2))
        line((x1 - (N / 2 - r - wdt), N / 2), (x1, N / 2))
        dot(N / 2, N / 2, wdt * 0.7)
    elif name == "clock":
        r = (x1 - x0) * 0.42
        d.ellipse((N / 2 - r, N / 2 - r, N / 2 + r, N / 2 + r), outline=c, width=wdt)
        line((N / 2, N / 2), (N / 2, N / 2 - r * 0.55))
        line((N / 2, N / 2), (N / 2 + r * 0.45, N / 2 + r * 0.18))
    elif name == "trash":
        line((x0 + (x1 - x0) * 0.12, y0 + (y1 - y0) * 0.14), (x1 - (x1 - x0) * 0.12, y0 + (y1 - y0) * 0.14))
        line((N * 0.42, y0), (N * 0.58, y0))
        line((N * 0.42, y0), (N * 0.44, y1))
        line((N * 0.58, y0), (N * 0.56, y1))
        line((N * 0.44, y1), (N * 0.56, y1))
    elif name == "load":
        r = (x1 - x0) * 0.40
        d.arc((N / 2 - r, N / 2 - r, N / 2 + r, N / 2 + r), 120, 420, fill=c, width=wdt)
        ax, ay = N / 2 + r * math.cos(math.radians(120)), N / 2 + r * math.sin(math.radians(120))
        line((ax - wdt * 1.4, ay - wdt * 0.6), (ax + wdt * 0.6, ay - wdt * 1.6))
        line((ax + wdt * 0.6, ay - wdt * 1.6), (ax + wdt * 1.2, ay + wdt * 0.8))
    elif name == "target":
        c0, r = N / 2, (x1 - x0) / 2
        d.ellipse((c0 - r, c0 - r, c0 + r, c0 + r), outline=c, width=wdt)
        r2 = r * 0.56
        d.ellipse((c0 - r2, c0 - r2, c0 + r2, c0 + r2), outline=c, width=wdt)
        dot(c0, c0, wdt * 0.95)
    elif name == "shield":
        cx = N / 2
        pts = [(cx, y0), (x1, y0 + (y1 - y0) * 0.16), (x1, y0 + (y1 - y0) * 0.52),
               (cx, y1), (x0, y0 + (y1 - y0) * 0.52), (x0, y0 + (y1 - y0) * 0.16), (cx, y0)]
        for a, b in zip(pts, pts[1:]):
            line(a, b)
        line((N * 0.37, N * 0.50), (N * 0.46, N * 0.61))
        line((N * 0.46, N * 0.61), (N * 0.66, N * 0.38))
    elif name == "compare":
        d.rounded_rectangle((x0, y0 + (y1 - y0) * 0.28, N * 0.46, y1), radius=wdt, outline=c, width=wdt)
        d.rounded_rectangle((N * 0.54, y0, x1, y1), radius=wdt, outline=c, width=wdt)
    elif name == "cost":
        c0, r = N / 2, (x1 - x0) / 2
        d.ellipse((c0 - r, c0 - r, c0 + r, c0 + r), outline=c, width=wdt)
        line((N * 0.38, N * 0.30), (c0, N * 0.50))
        line((N * 0.62, N * 0.30), (c0, N * 0.50))
        line((c0, N * 0.50), (c0, N * 0.72))
        line((N * 0.39, N * 0.56), (N * 0.61, N * 0.56))
        line((N * 0.39, N * 0.66), (N * 0.61, N * 0.66))
    else:
        dot(N / 2, N / 2, wdt)
    out = img.resize((max(4, size), max(4, size)), Image.LANCZOS)
    _ICON_CACHE[key] = out
    return out


# 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?底图工厂（PIL 抗锯齿） 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?
def _rounded_img(w, h, r, fill, outline=None, ow=1, alpha=255):
    w, h = max(2, int(w)), max(2, int(h))
    r = max(0, min(int(r), w // 2, h // 2))
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fill_c = _rgb(fill) + (alpha,) if isinstance(fill, str) else tuple(fill[:3]) + (fill[3] if len(fill) > 3 else alpha,)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill=fill_c)
    if outline:
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=r, outline=_rgb(outline) + (alpha,), width=max(1, ow))
    return img


_APP_ICON_CACHE = {}


def app_icon_pil(size):
    """应用图标（RGBA 圆角白底瓦片）按物理像素尺寸缩放；唯一来源为 assets/icons/app_icon.png。"""
    size = max(8, int(size))
    hit = _APP_ICON_CACHE.get(size)
    if hit is not None:
        return hit
    if not _PIL_OK or not APP_ICON_PNG.exists():
        return None
    try:
        with Image.open(APP_ICON_PNG) as src:
            img = src.convert("RGBA")
        if img.size != (size, size):
            img = img.resize((size, size), Image.LANCZOS)
    except Exception:
        return None
    if len(_APP_ICON_CACHE) > 32:
        _APP_ICON_CACHE.clear()
    _APP_ICON_CACHE[size] = img
    return img


def app_icon_photo(widget, size):
    """应用图标 → 常驻 PhotoImage（按控件缓存，防止被 GC 回收）。"""
    size = max(8, int(size))
    cache = getattr(widget, "_zg_app_icon_cache", None)
    if cache is None:
        cache = {}
        widget._zg_app_icon_cache = cache
    if size in cache:
        return cache[size]
    img = app_icon_pil(size)
    if img is None:
        return None
    try:
        ph = ImageTk.PhotoImage(image=img, master=widget)
    except Exception:
        return None
    cache[size] = ph
    return ph


def _card_image(w, h, r, variant, header_h, edge, accent=ACCENT):
    """卡片底图（RGBA）。variant: glass=白底+玻璃标题带；soft=浅灰分区；plain=白底无标题。"""
    w, h = max(4, int(w)), max(4, int(h))
    r = max(0, min(int(r), w // 2, h // 2))
    edge = max(1, int(edge))
    if variant == "glass":
        hh = min(h, int(header_h)) if header_h > 0 else 0
        base = _vgrad(w, h, "#ffffff", "#f7fafc").convert("RGB")
        if hh:
            base.paste(_vgrad(w, hh, "#f9fcfe", "#edf3f8"), (0, 0))
            _add_glow(base, (w * 0.04 - hh * 2, -hh, w * 0.04 + min(w * 0.5, hh * 9), hh * 1.6), (255, 255, 255), 0.5)
            base.paste(Image.new("RGB", (w, 1), (219, 231, 240)), (0, hh - 1))
        else:
            _add_glow(base, (w * 0.05 - h, -h * 0.5, w * 0.05 + w * 0.4, h), (255, 255, 255), 0.35)
    elif variant == "soft":
        base = _vgrad(w, h, "#f7fafc", "#eef3f8").convert("RGB")
    else:
        base = _vgrad(w, h, "#ffffff", "#f8fafc").convert("RGB")
    shade_h = max(2, min(h, px(10)))
    strip = Image.new("L", (1, shade_h))
    sp = strip.load()
    for y in range(shade_h):
        sp[0, y] = int(18 * (y / max(1, shade_h - 1)) ** 1.6)
    base.paste(Image.new("RGB", (w, shade_h), (110, 138, 160)), (0, h - shade_h), strip.resize((w, shade_h), Image.BILINEAR))
    mask = _corner_mask(w, h, r)
    iw, ih = max(1, w - 2 * edge), max(1, h - 2 * edge)
    ring = Image.new("L", (w, h), 0)
    ring.paste(_corner_mask(iw, ih, max(0, r - edge)), (edge, edge))
    ring = ImageChops.subtract(mask, ring).point(lambda v: int(v * 0.92))
    ring_col = "#e2e9ef" if variant == "soft" else "#e6edf3"
    base.paste(Image.new("RGB", (w, h), _rgb(ring_col)), (0, 0), ring)
    out = base.convert("RGBA")
    out.putalpha(mask)
    return out


_PILL_CACHE = {}


def _pill_image(w, h, kind, state, bg):
    """胶囊按钮底图（RGBA）。kind: primary/secondary/ghost。"""
    key = (int(w), int(h), kind, state, bg)
    cached = _PILL_CACHE.get(key)
    if cached is not None:
        return cached
    w, h = max(2, key[0]), max(2, key[1])
    rad = h / 2
    mask = _corner_mask(w, h, rad)
    if kind == "ghost":
        ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        a = {"disabled": 0, "normal": 110, "hover": 180, "pressed": 225}.get(state, 110)
        if a:
            d = ImageDraw.Draw(ov)
            d.rounded_rectangle((0, 0, w - 1, h - 1), radius=rad, fill=(255, 255, 255, a))
            if state in ("hover", "pressed"):
                d.rounded_rectangle((0, 0, w - 1, h - 1), radius=rad, outline=(197, 211, 222, 255), width=max(1, px(1)))
        ov.putalpha(ImageChops.multiply(ov.split()[3], mask))
        _PILL_CACHE[key] = ov
        return ov
    pal = {
        "primary": {
            "normal": ("#2e7ed6", "#1260b4"),
            "hover": ("#3d8be0", "#1a68c0"),
            "pressed": ("#0e549f", "#0a478c"),
        },
        "secondary": {
            "normal": (_mix(bg, "#ffffff", 0.86), _mix(bg, "#ffffff", 0.66)),
            "hover": (_mix(bg, "#ffffff", 0.97), _mix(bg, "#ffffff", 0.82)),
            "pressed": (_mix(bg, "#6d8ea8", 0.22), _mix(bg, "#6d8ea8", 0.34)),
        },
    }
    if state == "disabled":
        top, bottom = _mix(bg, "#ffffff", 0.42), _mix(bg, "#ffffff", 0.30)
    else:
        top, bottom = pal[kind].get(state, pal[kind]["normal"])
    fill = _vgrad(w, h, top, bottom).convert("RGBA")
    if state != "disabled":
        gh = max(1, int(h * 0.46))
        strip = Image.new("L", (1, gh))
        gp = strip.load()
        hi = 40 if state == "pressed" else (80 if kind == "primary" else 100)
        for y in range(gh):
            gp[0, y] = int(hi * (1 - y / max(1, gh - 1)) ** 2.0)
        fill.paste(Image.new("RGB", (w, gh), (255, 255, 255)), (0, 0), strip.resize((w, gh), Image.BILINEAR))
        bh = max(1, int(h * 0.34))
        s2 = Image.new("L", (1, bh))
        sp = s2.load()
        for y in range(bh):
            sp[0, y] = int((40 if state == "pressed" else 24) * (y / max(1, bh - 1)) ** 1.9)
        fill.paste(Image.new("RGB", (w, bh), (42, 74, 104)), (0, h - bh), s2.resize((w, bh), Image.BILINEAR))
    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    if kind == "primary":
        ea = {"disabled": 120, "pressed": 160, "normal": 230, "hover": 240}.get(state, 230)
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=rad, outline=(255, 255, 255, ea), width=max(1, px(1)))
    else:
        ea = {"disabled": 140, "pressed": 170, "normal": 235, "hover": 245}.get(state, 235)
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=rad, outline=(255, 255, 255, ea), width=max(1, px(1)))
    out = Image.alpha_composite(fill, ov)
    out.putalpha(mask)
    _PILL_CACHE[key] = out
    return out


_CHIP_CACHE = {}


def _chip_image(w, h, on, hover, bg):
    """选择胶囊底图（RGBA）。"""
    key = (int(w), int(h), bool(on), bool(hover), bg)
    hit = _CHIP_CACHE.get(key)
    if hit is not None:
        return hit
    if on:
        fill, outline = ACCENT_SOFT, ACCENT_BORDER
    else:
        fill = _hx(_mix(bg, SURFACE, 0.76 if hover else 0.43))
        outline = BORDER_STRONG if hover else BORDER
    img = _rounded_img(w, h, h / 2, fill, outline=outline, ow=max(1, px(1)))
    if on:
        gh = max(1, int(h * 0.4))
        strip = Image.new("L", (1, gh))
        gp = strip.load()
        for y in range(gh):
            gp[0, y] = int(120 * (1 - y / max(1, gh - 1)) ** 2.0)
        img.paste(Image.new("RGBA", (w, gh), (255, 255, 255, 255)), (0, 0), strip.resize((w, gh), Image.BILINEAR))
    if len(_CHIP_CACHE) > 512:
        _CHIP_CACHE.clear()
    _CHIP_CACHE[key] = img
    return img


_SEG_CACHE = {}


def _seg_image(w, h, n, sel):
    """分段控件底图（RGBA）：浅灰轨道 + 白色选中块。"""
    key = (int(w), int(h), n, sel)
    hit = _SEG_CACHE.get(key)
    if hit is not None:
        return hit
    img = _rounded_img(w, h, h / 2, SURFACE_2, outline=BORDER, ow=max(1, px(1)))
    if 0 <= sel < n:
        pad = max(2, px(2))
        inner_w = w - 2 * pad
        sw_ = inner_w // n
        rem = inner_w - sw_ * n
        x0 = pad + sel * sw_ + min(sel, rem)
        x1 = x0 + sw_ + (1 if sel >= rem else 0)
        box = (x0 + 1, pad, min(w - pad, x1), h - pad)
        sel_img = _rounded_img(max(2, box[2] - box[0]), h - 2 * pad, (h - 2 * pad) / 2, SURFACE,
                               outline=BORDER_STRONG, ow=max(1, px(1)))
        img.alpha_composite(sel_img, (box[0], pad))
    if len(_SEG_CACHE) > 256:
        _SEG_CACHE.clear()
    _SEG_CACHE[key] = img
    return img


_BAR_CACHE = {}


def _bar_image(w, h, r, frac, color):
    """数据条（渐变填充，圆角）。"""
    w, h = max(4, int(w)), max(4, int(h))
    r = min(int(r), h // 2)
    fw = max(2 * r, int(w * max(0.0, min(1.0, frac))))
    key = (w, h, r, fw, color)
    hit = _BAR_CACHE.get(key)
    if hit is not None:
        return hit
    img = _rounded_img(w, h, r, SURFACE_2, outline=BORDER, ow=max(1, px(1)))
    if fw >= 2 * r:
        top = _hx(_mix(color, "#ffffff", 0.30))
        bar = _vgrad(fw, h, top, color).convert("RGBA")
        bar.putalpha(_corner_mask(fw, h, r))
        img.alpha_composite(bar, (0, 0))
    if len(_BAR_CACHE) > 512:
        _BAR_CACHE.clear()
    _BAR_CACHE[key] = img
    return img


_BADGE_CACHE = {}


def _badge_image(text, fg, bg, size, r=None):
    """等级徽章（RGBA）。"""
    size = max(12, int(size))
    r = r or max(4, int(size * 0.24))
    key = (str(text), fg, bg, size, r)
    hit = _BADGE_CACHE.get(key)
    if hit is not None:
        return hit
    img = _rounded_img(size, size, r, bg)
    f = ImageFont_truetype(size)
    d = ImageDraw.Draw(img)
    bb = d.textbbox((0, 0), str(text), font=f)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    d.text(((size - tw) / 2 - bb[0], (size - th) / 2 - bb[1] - 1), str(text), font=f, fill=_rgb(fg) + (255,))
    if len(_BADGE_CACHE) > 256:
        _BADGE_CACHE.clear()
    _BADGE_CACHE[key] = img
    return img


def ImageFont_truetype(size):
    try:
        from PIL import ImageFont
        for path in (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"):
            if os.path.exists(path):
                return ImageFont.truetype(path, max(8, int(size * 0.62)))
        return ImageFont.load_default()
    except Exception:
        from PIL import ImageFont
        return ImageFont.load_default()


def _draw_light(img, cx, cy, r, kind, enabled=True, hover=False):
    """在 RGBA 图上叠加一颗玻璃质感红绿灯（超采样绘制）。"""
    ss = 4
    R = max(2, int(round(r * ss)))
    size = 2 * R + 4
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    c = size // 2
    if enabled:
        d.ellipse((c - R - int(R * 0.16), c - R + int(R * 0.04), c + R + int(R * 0.16), c + R + int(R * 0.30)), fill=(36, 66, 92, 54))
    else:
        d.ellipse((c - R - int(R * 0.12), c - R + int(R * 0.04), c + R + int(R * 0.12), c + R + int(R * 0.24)), fill=(36, 66, 92, 26))
    if not enabled:
        d.ellipse((c - R, c - R, c + R, c + R), fill=_rgb(TRAFFIC_OFF) + (235,))
    else:
        base = _rgb(TRAFFIC[kind])
        rim = tuple(int(v * 0.72) for v in base)
        d.ellipse((c - R, c - R, c + R, c + R), fill=rim + (255,))
        r2 = int(R * 0.9)
        d.ellipse((c - r2, c - r2, c + r2, c + r2), fill=base + (255,))
        hi = tuple(min(255, int(v + (255 - v) * 0.5)) for v in base)
        r3 = int(R * 0.74)
        d.ellipse((c - r3, c - r3 - int(R * 0.1), c + int(r3 * 0.55), c + int(r3 * 0.55)), fill=hi + (200,))
        r4 = int(R * 0.34)
        d.ellipse((c - int(R * 0.52), c - int(R * 0.62), c - int(R * 0.52) + 2 * r4, c - int(R * 0.62) + int(1.25 * r4)), fill=(255, 255, 255, 160))
    if hover and enabled:
        sym = _rgb(TRAFFIC_SYMBOL[kind])
        wd = max(ss, int(R * 0.17))
        if kind == "close":
            o = int(R * 0.36)
            d.line((c - o, c - o, c + o, c + o), fill=sym + (255,), width=wd)
            d.line((c + o, c - o, c - o, c + o), fill=sym + (255,), width=wd)
        elif kind == "min":
            o = int(R * 0.42)
            d.line((c - o, c, c + o, c), fill=sym + (255,), width=wd)
        else:
            o = int(R * 0.42)
            d.polygon([(c - o, c - o), (c - o, c + int(o * 0.2)), (c + int(o * 0.2), c - o)], fill=sym + (255,))
            d.polygon([(c + o, c + o), (c + o, c - int(o * 0.2)), (c - int(o * 0.2), c + o)], fill=sym + (255,))
    tile = tile.resize((size // ss, size // ss), Image.LANCZOS)
    img.alpha_composite(tile, (int(round(cx - tile.width / 2)), int(round(cy - tile.height / 2))))


def _titlebar_image(w, h, radius):
    """玻璃标题栏底图（RGBA）：冷白磨砂渐变、顶部白光泽、底部发丝线。"""
    w, h = max(8, int(w)), max(8, int(h))
    edge = max(1, px(1))
    base = _vgrad(w, h, "#f6f9fc", "#e7edf3").convert("RGB")
    _add_glow(base, (w * 0.06 - h * 3, -h * 1.5, w * 0.06 + max(h * 11, w * 0.34), h * 1.5), (255, 255, 255), 0.62)
    _add_glow(base, (w * 0.42, -h * 2, w * 0.76, h * 1.3), (235, 245, 253), 0.40)
    _add_glow(base, (w * 0.74, -h, w * 1.04, h * 1.3), (255, 255, 255), 0.30)
    gh = max(1, int(h * 0.55))
    strip = Image.new("L", (1, gh))
    gp = strip.load()
    for y in range(gh):
        gp[0, y] = int(90 * (1 - y / max(1, gh - 1)) ** 1.7)
    base.paste(Image.new("RGB", (w, gh), (255, 255, 255)), (0, 0), strip.resize((w, gh), Image.BILINEAR))
    base.paste(Image.new("RGB", (w, edge), (255, 255, 255)), (0, h - 2 * edge))
    lm = Image.new("L", (w, edge), 170)
    base.paste(Image.new("RGB", (w, edge), (213, 226, 236)), (0, h - edge), lm)
    img = base.convert("RGBA")
    img.putalpha(_corner_mask(w, h, radius, corners=(True, True, False, False)))
    return img


# 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?基础组件 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?
class GlassCard(tk.Canvas):
    """玻璃面板（GlassPanel）：背后真实背景模糊 + 透射 + 边缘高光。
    variant: glass=玻璃标题带+内容面；soft=浅蓝玻璃分区（嵌套层级）；plain=整面玻璃无标题。
    内容放入 .body（置于玻璃之上）。shadow=True 时向场景注册柔和投影。"""

    def __init__(self, master, text="", icon_name=None, hint="", variant="glass", padding=(16, 12),
                 header_h=34, radius=R_CARD, accent=ACCENT, shadow=False, level=None,
                 local_surface=None, top_inset=0, **kw):
        super().__init__(master, highlightthickness=0, bd=0, bg=GLASS_BODY, **kw)
        self._text = text
        self._icon_name = icon_name
        self._hint = hint
        self._variant = variant
        self._radius = px(radius)
        self._header_h = px(header_h) if (variant == "glass" and text) else 0
        self._level = GLASS_LEVELS[level or ("soft" if variant == "soft" else "card")]
        self._shadow = shadow
        self._padx, self._pady = px(padding[0]), px(padding[1])
        self._local_surface = local_surface
        self._top_inset = px(top_inset)
        if local_surface is not None:
            self.configure(bg=master.cget("background"))
        self._photo = None
        self._key = None
        self._size = None
        self._pending = None
        self._body_win = None
        self._fit_job = None
        self._req_h = None
        self._body_tint = GLASS_BODY
        self._hoverable = False
        self._hovered = False
        self._hover_job = None
        self._hover_photo = None
        self.body = tk.Frame(self, bg=local_surface or GLASS_BODY)
        self.body.bind("<Configure>", self._queue_fit, add="+")
        self.bind("<Configure>", self._on_configure)
        top = self.winfo_toplevel()
        reg = getattr(top, "_zg_panels", None)
        if reg is not None and local_surface is None:
            reg[id(self)] = self

    def set_hoverable(self):
        """启用轻量悬停反馈：指针位于卡片（含全部子控件）上时沿边缘绘制白色高光描边。"""
        if self._hoverable:
            return
        self._hoverable = True
        stack = [self, self.body]
        while stack:
            w = stack.pop()
            try:
                w.bind("<Enter>", self._on_hover_enter, add="+")
                w.bind("<Leave>", self._on_hover_leave, add="+")
            except tk.TclError:
                pass
            stack.extend(w.winfo_children())

    def _on_hover_enter(self, _e=None):
        if not self._hoverable:
            return
        if self._hover_job is not None:
            try:
                self.after_cancel(self._hover_job)
            except Exception:
                pass
            self._hover_job = None
        if not self._hovered:
            self._hovered = True
            self._paint_hover()

    def _on_hover_leave(self, _e=None):
        if not self._hoverable or not self._hovered or self._hover_job is not None:
            return
        try:
            self._hover_job = self.after(40, self._hover_settle)
        except tk.TclError:
            self._hover_job = None

    def _hover_settle(self):
        self._hover_job = None
        if not self._hovered or not self._hoverable:
            return
        try:
            w = self.winfo_containing(self.winfo_pointerx(), self.winfo_pointery())
        except Exception:
            w = None
        inside = False
        while w is not None:
            if w is self:
                inside = True
                break
            w = getattr(w, "master", None)
        if not inside:
            self._hovered = False
            self._paint_hover()

    def _paint_hover(self):
        try:
            self.delete("zg_hover")
        except tk.TclError:
            return
        self._hover_photo = None
        if not self._hovered or not self._hoverable or not _PIL_OK:
            return
        try:
            w, h = self.winfo_width(), self.winfo_height()
            if w < 8 or h < 8:
                return
            inset = max(1, px(1))
            rad = max(1, self._radius - inset)
            ov = _rounded_img(w - 2 * inset, h - 2 * inset, rad, (255, 255, 255, 0),
                              outline="#8EB8EE" if self._local_surface is not None else "#ffffff",
                              ow=max(1, px(1)), alpha=255)
            self._hover_photo = ImageTk.PhotoImage(image=ov, master=self)
            self.create_image(w / 2, h / 2, image=self._hover_photo, tags="zg_hover")
            self.tag_raise("zg_hover")
        except Exception:
            self._hover_photo = None

    def _apply_body_tint(self, image, x, y):
        red, green, blue = image.getpixel((x, y))
        tint = _hx((red, green, blue))
        previous = self._body_tint
        self._body_tint = tint
        pending = [self.body]
        while pending:
            widget = pending.pop()
            if isinstance(widget, GlassCard):
                continue
            if isinstance(widget, (tk.Frame, tk.Label, ttk.Label)):
                background = str(widget.cget("background"))
                if background in (GLASS_BODY, previous) or (
                    isinstance(widget, ttk.Label) and not background and str(widget.cget("style")) == "Card.TLabel"
                ):
                    widget.configure(background=tint)
            elif isinstance(widget, Pill) and widget._frame_bg in (GLASS_BODY, previous):
                widget._frame_bg = tint
                tk.Canvas.configure(widget, background=tint)
            elif isinstance(widget, (MacButton, Chip)) and widget._bg in (GLASS_BODY, previous):
                widget._bg = tint
                tk.Canvas.configure(widget, background=tint)
                if isinstance(widget, MacButton):
                    widget._draw()
                else:
                    widget._paint()
            pending.extend(widget.winfo_children())

    def _on_configure(self, event):
        w, h = int(event.width), int(event.height)
        if w < 8 or h < 8:
            return
        if (w, h) == self._size:
            return
        if self._pending is not None:
            try:
                self.after_cancel(self._pending)
            except Exception:
                pass
        self._pending = self.after(60, lambda ww=w, hh=h: self._render(ww, hh))

    def _scene(self):
        if self._local_surface is not None:
            return None, 0
        top = self.winfo_toplevel()
        fn = getattr(top, "_zg_scene", None)
        if fn is None:
            return None, 0
        try:
            return fn()
        except Exception:
            return None, 0

    def _queue_fit(self, _e=None):
        """内容需求高度变化时，重新计算卡片请求高度（自适应内容）。"""
        if self._fit_job is not None:
            return
        try:
            self._fit_job = self.after_idle(self._fit_height)
        except tk.TclError:
            self._fit_job = None

    def _fit_height(self):
        self._fit_job = None
        if not self.winfo_exists():
            return
        try:
            rh = self.body.winfo_reqheight()
        except tk.TclError:
            return
        if self._variant == "glass" and self._header_h:
            y0 = self._header_h
        elif self._variant == "soft" and self._text:
            y0 = px(30)
        else:
            y0 = 0
        need = max(px(24), y0 + self._top_inset + rh + self._pady)
        if need != self._req_h:
            self._req_h = need
            try:
                self.configure(height=need)
            except tk.TclError:
                return
            m = self.master
            while m is not None and not isinstance(m, GlassCard):
                m = getattr(m, "master", None)
            if m is not None:
                try:
                    m.after(20, m._queue_fit)
                except tk.TclError:
                    pass

    def _render(self, w=None, h=None, force=False):
        self._pending = None
        w = int(w if w is not None else self.winfo_width())
        h = int(h if h is not None else self.winfo_height())
        if w < 8 or h < 8:
            return
        self._size = (w, h)
        scene, sid = self._scene()
        ox = self.winfo_rootx() - self.winfo_toplevel().winfo_rootx()
        oy = self.winfo_rooty() - self.winfo_toplevel().winfo_rooty()
        key = (sid, ox, oy, w, h, self._level.name, self._radius, self._variant,
               self._text, self._hint, self._icon_name)
        if not force and key == self._key:
            return
        self._key = key
        try:
            if scene is not None:
                top = self.winfo_toplevel()
                pre = top._zg_glass.get((ox, oy, w, h, self._level.name, self._radius)) \
                    if hasattr(top, "_zg_glass") else None
                img = pre if pre is not None else glass_image(scene, ox, oy, w, h, self._level, self._radius)
            elif _PIL_OK and self._local_surface is not None:
                img = _rounded_img(w, h, self._radius, self._local_surface, outline="#D1DDEB")
            elif _PIL_OK:
                img = flat_panel_image(w, h, self._radius, self._variant)
            else:
                img = None
            self.delete("all")
            self._body_win = None
            if img is not None:
                self._photo = ImageTk.PhotoImage(image=img, master=self)
                self.create_image(0, 0, image=self._photo, anchor="nw")
            else:
                self._photo = None
                self.configure(bg=self._local_surface or (GLASS_BODY if self._variant != "plain" else SURFACE))
            if self._variant == "glass" and self._header_h and self._text:
                x = self._padx
                cy = self._header_h / 2
                if self._icon_name:
                    ic = timage(self, self._icon_name, px(16), ACCENT)
                    self.create_image(x + px(8), cy, image=ic, anchor="center")
                    x += px(24)
                self.create_text(x, cy, text=self._text, anchor="w", fill=TEXT, font=F_SECTION)
                if self._hint:
                    title_end = x + _text_w(self._text, F_SECTION)
                    hint_w = _text_w(self._hint, F_HINT)
                    if w - self._padx - hint_w > title_end + px(12):
                        self.create_text(w - self._padx, cy, text=self._hint, anchor="e", fill=HINT, font=F_HINT)
            elif self._variant == "soft" and self._text:
                self.create_oval(self._padx, px(13), self._padx + px(6), px(13) + px(6), fill=ACCENT, outline="")
                self.create_text(self._padx + px(12), px(16), text=self._text, anchor="w",
                                 fill=TEXT, font=(FONT, 11, "bold"))
            # 内容面（置于玻璃之上，四周留玻璃边距）
            if self._variant == "glass" and self._header_h:
                y0 = self._header_h
            elif self._variant == "soft" and self._text:
                y0 = px(30)
            else:
                y0 = 0
            y0 += self._top_inset
            bw = max(1, w - 2 * self._padx)
            bh = max(1, h - y0 - self._pady)
            if scene is not None and w > px(14) and h > px(14):
                self._apply_body_tint(img, w // 2, min(h - 2, y0 + bh // 2))
            self._body_win = self.create_window(self._padx, y0, window=self.body, anchor="nw",
                                                width=bw, height=bh)
            if self._hovered:
                self._paint_hover()
            self._queue_fit()
            # 始终上报矩形（无阴影卡片 alpha=0，不影响阴影烘焙），供后台预合成玻璃
            if self._local_surface is None:
                self._report_rect()
        except Exception:
            self.delete("all")
            self._body_win = None

    def _report_rect(self):
        top = self.winfo_toplevel()
        fn = getattr(top, "_zg_panel_rect", None)
        if fn is None:
            return
        try:
            ox = self.winfo_rootx() - top.winfo_rootx()
            oy = self.winfo_rooty() - top.winfo_rooty()
            fn(id(self), (ox, oy, self.winfo_width(), self.winfo_height(),
                          self._radius, self._level.shadow, self._level.name))
        except Exception:
            pass

    def invalidate(self):
        self._key = None
        self._size = None
        self._render(force=True)


class MacButton(tk.Canvas):
    """玻璃胶囊按钮：primary/secondary/ghost × sm/md/lg；支持焦点环与键盘操作。"""

    SIZES = {"sm": (26, 10, 11), "md": (32, 14, 11), "lg": (40, 18, 12)}

    def __init__(self, master, text="", command=None, kind="secondary", size="md", icon_name=None,
                 state="normal", **kw):
        self._command = command
        self._text = text
        self._kind = kind
        self._size_key = size
        self._icon_name = icon_name
        self._state = "disabled" if state == "disabled" else "normal"
        self._bg = kw.pop("bg", BG)
        self._photo = None
        self._focused = False
        h, self._padx, fsize = self.SIZES[size]
        self._h = px(h)
        self._fsize = fsize
        super().__init__(master, height=self._h, highlightthickness=0, bd=0, bg=self._bg, takefocus=1, **kw)
        self._draw()
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<space>", self._key)
        self.bind("<Return>", self._key)

    def _set_focus(self, on):
        if self._focused != on:
            self._focused = on
            self._draw()

    def _key(self, e):
        if self._state != "disabled" and self._command:
            self._command()
        return "break"

    def _draw(self):
        self.delete("all")
        h = self._h
        weight = "bold" if self._kind == "primary" else "normal"
        font = (FONT, self._fsize, weight)
        tw = _text_w(self._text, font)
        iw = px(16) + px(6) if self._icon_name else 0
        w = tw + iw + 2 * self._padx + px(4)
        tk.Canvas.configure(self, width=w)
        if self._state == "disabled":
            fg = BTN_DISABLED
        elif self._kind == "primary":
            fg = ON_ACCENT
        elif self._kind == "ghost" and self._state == "hover":
            fg = ACCENT
        else:
            fg = TEXT
        if _PIL_OK:
            img = _pill_image(w, h, self._kind, self._state, self._bg)
            self._photo = ImageTk.PhotoImage(image=img, master=self)
            self.create_image(0, 0, image=self._photo, anchor="nw")
        if self._focused:
            self.create_rectangle(px(1), px(1), w - px(1) - 1, h - px(1) - 1, outline=ACCENT, width=max(1, px(2)))
        x = self._padx
        cy = h / 2
        if self._icon_name:
            ic = timage(self, self._icon_name, px(16), fg)
            self.create_image(x + px(8), cy, image=ic, anchor="center")
            x += iw
        self.create_text(x + tw / 2, cy, text=self._text, fill=fg, font=font)
        tk.Canvas.configure(self, cursor="arrow" if self._state == "disabled" else "hand2")

    def _enter(self, _e):
        if self._state == "normal":
            self._state = "hover"
            self._draw()

    def _leave(self, _e):
        if self._state == "hover":
            self._state = "normal"
            self._draw()

    def _press(self, _e):
        if self._state != "disabled":
            self._state = "pressed"
            self._draw()

    def _release(self, _e):
        if self._state == "pressed":
            self._state = "hover"
            self._draw()
            if self._command:
                self._command()

    def configure(self, **kw):
        if "text" in kw:
            self._text = kw.pop("text")
        if "state" in kw:
            self._state = "disabled" if kw.pop("state") == "disabled" else "normal"
        if kw:
            super().configure(**kw)
        self._draw()


class Chip(tk.Canvas):
    """选择胶囊（多选）：绑定 BooleanVar；选中=浅蓝底+勾；键盘 space 切换。"""

    def __init__(self, master, text, variable, command=None, **kw):
        self._text = text
        self._var = variable
        self._command = command
        self._bg = kw.pop("bg", SURFACE)
        self._hover = False
        self._focused = False
        self._photo = None
        self._h = px(26)
        self._cw = _text_w(text, (FONT, 11)) + px(44)
        super().__init__(master, width=self._cw, height=self._h, highlightthickness=0, bd=0, bg=self._bg, takefocus=1, **kw)
        self._paint()
        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<space>", lambda _e: self._toggle(_e))

    def _set_hover(self, on):
        if self._hover != on:
            self._hover = on
            self._paint()

    def _set_focus(self, on):
        if self._focused != on:
            self._focused = on
            self._paint()

    def _toggle(self, _e=None):
        self._var.set(not self._var.get())
        if self._command:
            self._command()
        self._paint()
        return "break"

    def _paint(self):
        self.delete("all")
        on = bool(self._var.get())
        if _PIL_OK:
            img = _chip_image(self._cw, self._h, on, self._hover, self._bg)
            self._photo = ImageTk.PhotoImage(image=img, master=self)
            self.create_image(0, 0, image=self._photo, anchor="nw")
        if self._focused:
            self.create_rectangle(px(1), px(1), self._cw - px(1) - 1, self._h - px(1) - 1,
                                  outline=ACCENT, width=max(1, px(2)))
        cy = self._h / 2
        if on:
            ic = timage(self, "check", px(13), ACCENT)
            self.create_image(px(13), cy, image=ic, anchor="center")
            self.create_text(px(26), cy, text=self._text, anchor="w", fill=ACCENT, font=(FONT, 11))
        else:
            self.create_text(px(13), cy, text=self._text, anchor="w", fill=MUTED, font=(FONT, 11))


class Segmented(tk.Canvas):
    """分段控件（单选）：绑定 StringVar；方向键切换。"""

    def __init__(self, master, values, variable, width=None, on_change=None, **kw):
        self._values = list(values)
        self._var = variable
        self._bg = kw.pop("bg", BG)
        self._on_change = on_change
        self._focused = False
        self._photo = None
        self._h = px(30)
        f = (FONT, 11)
        self._ws = [_text_w(v, f) + px(26) for v in self._values]
        n = len(self._values)
        total = sum(self._ws)
        if width:
            extra = max(0, int(width) - total)
            self._ws = [w + extra // n + (1 if i < extra % n else 0) for i, w in enumerate(self._ws)]
        self._cw = sum(self._ws)
        super().__init__(master, width=self._cw, height=self._h, highlightthickness=0, bd=0, bg=self._bg, takefocus=1, **kw)
        self._var.trace_add("write", lambda *_: self._render())
        self.bind("<Button-1>", self._click)
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self._render()

    def _set_focus(self, on):
        if self._focused != on:
            self._focused = on
            self._render()

    def _index(self):
        try:
            return self._values.index(self._var.get())
        except ValueError:
            return -1

    def _step(self, d):
        i = (self._index() + d) % len(self._values)
        self._var.set(self._values[i])
        return "break"

    def _click(self, e):
        x = e.x
        acc = 0
        for i, w in enumerate(self._ws):
            if x <= acc + w:
                self._var.set(self._values[i])
                if self._on_change:
                    self._on_change()
                break
            acc += w

    def _render(self, *_a):
        self.delete("all")
        sel = self._index()
        if _PIL_OK:
            img = _seg_image(self._cw, self._h, len(self._values), sel)
            self._photo = ImageTk.PhotoImage(image=img, master=self)
            self.create_image(0, 0, image=self._photo, anchor="nw")
        if self._focused:
            self.create_rectangle(px(1), px(1), self._cw - px(1) - 1, self._h - px(1) - 1,
                                  outline=ACCENT, width=max(1, px(2)))
        acc = 0
        for i, w in enumerate(self._ws):
            on = (i == sel)
            self.create_text(acc + w / 2, self._h / 2, text=self._values[i],
                             fill=TEXT if on else MUTED,
                             font=(FONT, 11, "bold" if on else "normal"))
            acc += w


class Pill(tk.Canvas):
    """静态圆角标签（KPI/徽章/版本）：可选前置圆点。"""

    def __init__(self, master, text="", fg=TEXT, bg=SURFACE_2, border=BORDER, dot=None,
                 font=F_HINT, h=22, padx=10, bg_frame=BG, **kw):
        self._text = text
        self._fg = fg
        self._bg = bg
        self._border = border
        self._dot = dot
        self._font = font
        self._h = px(h)
        self._padx = px(padx)
        self._frame_bg = bg_frame
        self._photo = None
        tw = _text_w(text, font)
        self._pw = tw + 2 * self._padx + (px(14) if dot else 0)
        super().__init__(master, width=self._pw, height=self._h, highlightthickness=0, bd=0, bg=bg_frame, **kw)
        self._paint()

    def set(self, text, dot=None):
        self._text = text
        self._dot = dot
        tw = _text_w(text, self._font)
        self._pw = tw + 2 * self._padx + (px(14) if dot else 0)
        tk.Canvas.configure(self, width=self._pw)
        self._paint()

    def _paint(self):
        self.delete("all")
        if _PIL_OK:
            img = _rounded_img(self._pw, self._h, self._h / 2, self._bg, outline=self._border,
                               ow=max(1, px(1)))
            if self._dot:
                d = ImageDraw.Draw(img)
                cx = self._padx + px(4)
                cy = self._h // 2
                d.ellipse((cx - px(3), cy - px(3), cx + px(3), cy + px(3)), fill=_rgb(self._dot) + (255,))
            self._photo = ImageTk.PhotoImage(image=img, master=self)
            self.create_image(0, 0, image=self._photo, anchor="nw")
        x = self._padx + (px(14) if self._dot else 0)
        self.create_text(x, self._h / 2, text=self._text, anchor="w", fill=self._fg, font=self._font)


class Spinner(tk.Canvas):
    """轻量加载指示（旋转弧）。"""

    def __init__(self, master, size=14, color=ACCENT, **kw):
        self._color = color
        self._job = None
        self._a0 = 90
        kw.setdefault("bg", BG)
        super().__init__(master, width=px(size), height=px(size), highlightthickness=0, bd=0, **kw)

    def start(self):
        if self._job is not None:
            return
        self._a0 = 90
        self._tick()

    def stop(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        self.delete("all")

    def _tick(self):
        self.delete("all")
        r = self.winfo_width() / 2 - 1.5
        if r > 2:
            self.create_arc(px(2), px(2), self.winfo_width() - px(2), self.winfo_height() - px(2),
                            start=self._a0, extent=250, style="arc", outline=self._color, width=max(2, px(2)))
        self._a0 = (self._a0 - 28) % 360
        self._job = self.after(45, self._tick)


class NavItem(tk.Canvas):
    """侧栏导航项：图标 + 文本；选中=白色玻璃块；键盘可达。"""

    def __init__(self, master, text, icon_name, on_select, **kw):
        self._text = text
        self._icon_name = icon_name
        self._on_select = on_select
        self._selected = False
        self._hover = False
        self._focused = False
        self._photo = None
        self._h = px(38)
        super().__init__(master, height=self._h, highlightthickness=0, bd=0, bg=BG_2, takefocus=1, **kw)
        self._redraw()
        self.bind("<Configure>", lambda _event: self._redraw())
        self.bind("<Enter>", lambda _e: self._set(True))
        self.bind("<Leave>", lambda _e: self._set(False))
        self.bind("<Button-1>", self._fire)
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<space>", self._fire)
        self.bind("<Return>", self._fire)

    def _set(self, on):
        if self._hover != on:
            self._hover = on
            self._redraw()

    def _set_focus(self, on):
        if self._focused != on:
            self._focused = on
            self._redraw()

    def _fire(self, _e=None):
        self._on_select()
        return "break"

    def set_selected(self, on):
        if self._selected != on:
            self._selected = on
            self._redraw()

    def _redraw(self):
        w = max(self.winfo_width(), px(32))
        self.delete("all")
        self._photo = None
        inset = px(10)
        if self._selected or self._hover:
            fill = ACCENT_SOFT if self._selected else SURFACE_2
            border = ACCENT_BORDER if self._selected else None
            if _PIL_OK:
                img = _rounded_img(w - 2 * inset, self._h - px(8), (self._h - px(8)) / 2, fill,
                                   outline=border, ow=max(1, px(1)))
                self._photo = ImageTk.PhotoImage(image=img, master=self)
                self.create_image(inset, px(4), image=self._photo, anchor="nw")
        fg_icon = ACCENT if self._selected else (TEXT if self._hover else MUTED)
        fg_text = ACCENT_DEEP if self._selected else TEXT if self._hover else MUTED
        if self._focused:
            self.create_rectangle(px(1), px(1), w - px(1) - 1, self._h - px(1) - 1, outline=ACCENT, width=max(1, px(2)))
        ic = timage(self, self._icon_name, px(18), fg_icon)
        self.create_image(px(16), self._h / 2, image=ic, anchor="w")
        self.create_text(px(16) + px(22), self._h / 2, text=self._text, anchor="w",
                         fill=fg_text, font=(FONT, 12, "bold" if self._selected else "normal"))


class MacTitleBar(tk.Canvas):
    """玻璃标题栏：玻璃质感红黄绿灯 + 居中标题 + 拖动移动 + 双击缩放 + 顶边拖动缩放。"""

    ORDER = ("close", "min", "zoom")
    HEIGHT = px(38)
    CONTROL_WIDTH = 0

    def __init__(self, master, title="", subtitle="", enabled=("close", "min", "zoom"),
                 on_close=None, on_minimize=None, on_zoom=None):
        super().__init__(master, height=self.HEIGHT, bg=BG, highlightthickness=0, bd=0)
        self.win = master
        self._title = title
        self._subtitle = subtitle
        self._handlers = {"close": on_close, "min": on_minimize, "zoom": on_zoom}
        self._enabled = tuple(enabled)
        self._hover = None
        self._photo = None
        self._size = None
        self._drag_off = None
        self._resize_sides = None
        self.bind("<Configure>", lambda e: self._redraw(e.width, e.height))
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Double-Button-1>", self._on_double)

    def _lights(self):
        return [(kind, kind in self._enabled and bool(self._handlers.get(kind))) for kind in self.ORDER]

    def _light_center(self, i, h):
        return px(18) + i * px(15), h / 2.0

    def _redraw(self, w=None, h=None):
        w = int(w if w is not None else self.winfo_width())
        h = int(h if h is not None else self.winfo_height())
        if w < 8 or h < 8:
            return
        if (w, h) != self._size:
            self._size = (w, h)
            if _PIL_OK:
                try:
                    img = None
                    top = self.winfo_toplevel()
                    fn = getattr(top, "_zg_scene", None)
                    if fn is not None:
                        scene, _sid = fn()
                        if scene is not None:
                            ox = self.winfo_rootx() - top.winfo_rootx()
                            oy = self.winfo_rooty() - top.winfo_rooty()
                            # 拷贝：红绿灯会在图上就地绘制，不能污染玻璃缓存
                            img = glass_image(scene, ox, oy, w, h, GLASS_LEVELS["toolbar"], 0).copy()
                    if img is None:
                        img = _titlebar_image(w, h, px(12)).convert("RGB")
                    r = max(2, px(6))
                    for i, (kind, active) in enumerate(self._lights()):
                        cx, cy = self._light_center(i, h)
                        _draw_light(img, cx, cy, r, kind, active, self._hover == i)
                    self._photo = ImageTk.PhotoImage(image=img, master=self)
                except Exception:
                    self._photo = None
        self.delete("all")
        if _PIL_OK and self._photo is not None:
            self.create_image(0, 0, image=self._photo, anchor="nw")
        else:
            self.create_rectangle(0, 0, w, h, fill=BG, outline="")
            r = px(6)
            for i, (kind, active) in enumerate(self._lights()):
                cx, cy = self._light_center(i, h)
                self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=TRAFFIC[kind] if active else TRAFFIC_OFF, outline="")
                if active and self._hover == i:
                    sym = TRAFFIC_SYMBOL[kind]
                    if kind == "close":
                        self.create_line(cx - px(2), cy - px(2), cx + px(2), cy + px(2), fill=sym)
                        self.create_line(cx + px(2), cy - px(2), cx - px(2), cy + px(2), fill=sym)
                    elif kind == "min":
                        self.create_line(cx - px(2.5), cy, cx + px(2.5), cy, fill=sym)
                    else:
                        self.create_polygon(cx - px(3), cy - px(3), cx - px(3), cy + px(1.5), cx + px(1.5), cy - px(3), fill=sym, outline=sym)
                        self.create_polygon(cx + px(3), cy + px(3), cx + px(3), cy - px(1.5), cx - px(1.5), cy + px(3), fill=sym, outline=sym)
        self._draw_caption(w, h)

    def _draw_caption(self, w, h):
        self.create_text(w / 2, h / 2, text=self._title, fill=TEXT, font=F_TITLEBAR)
        if self._subtitle:
            self.create_text(w - self.CONTROL_WIDTH - px(16), h / 2,
                             text=self._subtitle, fill=MUTED, font=F_SUB, anchor="e")

    def _light_at(self, x, y):
        h = self.winfo_height()
        rad = px(8)
        for i, (kind, active) in enumerate(self._lights()):
            if not active:
                continue
            cx, cy = self._light_center(i, h)
            if (x - cx) ** 2 + (y - cy) ** 2 <= rad * rad:
                return i, kind
        return None, None

    def _set_hover(self, idx):
        if idx != self._hover:
            self._hover = idx
            self._size = None
            self._redraw()

    def _on_motion(self, e):
        idx, _ = self._light_at(e.x, e.y)
        self._set_hover(idx)
        self.configure(cursor="hand2" if idx is not None else "")

    def _on_leave(self, _e):
        self._set_hover(None)
        self.configure(cursor="")

    def _on_press(self, e):
        idx, kind = self._light_at(e.x, e.y)
        if idx is not None:
            cb = self._handlers.get(kind)
            if cb:
                cb()
            return
        if getattr(self.win, "_zoomed", False):
            return
        if hasattr(self.win, "_resize_begin") and e.y < px(5):
            sides = ["top"]
            if e.x < px(12):
                sides.insert(0, "left")
            elif e.x > self.winfo_width() - px(12):
                sides.append("right")
            self._resize_sides = tuple(sides)
            self.win._resize_begin(self._resize_sides)
            return
        self._drag_off = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())

    def _on_drag(self, e):
        if self._resize_sides:
            self.win._resize_move(e, self._resize_sides)
            return
        if self._drag_off and not getattr(self.win, "_zoomed", False):
            ox, oy = self._drag_off
            self.win.geometry(f"+{e.x_root - ox}+{e.y_root - oy}")

    def _on_release(self, _e):
        self._drag_off = None
        self._resize_sides = None

    def _on_double(self, e):
        if getattr(self.win, "_zoomed", False):
            return
        if self._light_at(e.x, e.y)[0] is not None:
            return
        if "zoom" in self._enabled and self._handlers.get("zoom"):
            self._handlers["zoom"]()


class WindowsTitleBar(MacTitleBar):
    ORDER = ("min", "zoom", "close")
    BUTTON_WIDTH = px(46)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._controls = tuple(kind for kind in self.ORDER
                               if kind in self._enabled and self._handlers.get(kind))
        self.CONTROL_WIDTH = len(self._controls) * self.BUTTON_WIDTH

    def _lights(self):
        return ()

    def _draw_caption(self, w, h):
        if self._title != APP_DISPLAY_NAME or not self._subtitle:
            super()._draw_caption(w, h)
            return
        icon = app_icon_photo(self, px(24))
        left = px(14)
        if icon is not None:
            self.create_image(left, h / 2, image=icon, anchor="w")
            left += px(32)
        caption = self.create_text(left, h / 2, text=APP_NAME, fill=TEXT, font=F_TITLEBAR, anchor="w")
        badge_left = self.bbox(caption)[2] + px(9)
        badge_width = tkfont.Font(root=self, font=F_NUM_B).measure(APP_VERSION) + px(14)
        self.create_rectangle(badge_left, h / 2 - px(10), badge_left + badge_width,
                              h / 2 + px(10), fill=ACCENT_SOFT, outline="")
        self.create_text(badge_left + badge_width / 2, h / 2, text=APP_VERSION,
                         fill=ACCENT_DEEP, font=F_NUM_B)
        self.create_text(w - self.CONTROL_WIDTH - px(16), h / 2,
                         text=self._subtitle, fill=MUTED, font=F_SUB, anchor="e")

    def _light_at(self, x, y):
        offset = x - (self.winfo_width() - self.CONTROL_WIDTH)
        if 0 <= offset < self.CONTROL_WIDTH and 0 <= y < self.winfo_height():
            index = offset // self.BUTTON_WIDTH
            return index, self._controls[index]
        return None, None

    def _set_hover(self, idx):
        if idx != self._hover:
            self._hover = idx
            self._redraw()

    def _redraw(self, w=None, h=None):
        width = self.winfo_width() if w is None else w
        height = self.winfo_height() if h is None else h
        super()._redraw(width, height)
        if width < self.CONTROL_WIDTH or height < px(12):
            return
        middle = height // 2
        app_ic = app_icon_photo(self, px(19))
        if app_ic is not None:
            self.create_image(px(11), middle, image=app_ic, anchor="w")
        half_icon = px(5)
        for index, kind in enumerate(self._controls):
            left = width - self.CONTROL_WIDTH + index * self.BUTTON_WIDTH
            center = left + self.BUTTON_WIDTH // 2
            color = TEXT
            if self._hover == index:
                fill = "#C42B1C" if kind == "close" else "#CFDCE9"
                self.create_rectangle(left, 0, left + self.BUTTON_WIDTH, height, fill=fill, outline="")
                if kind == "close":
                    color = "#FFFFFF"
            bounds = (center - half_icon, middle - half_icon, center + half_icon, middle + half_icon)
            x1, y1, x2, y2 = bounds
            if kind == "min":
                self.create_line(x1, middle, x2, middle, fill=color)
            elif kind == "close":
                self.create_line(x1, y1, x2, y2, fill=color)
                self.create_line(x1, y2, x2, y1, fill=color)
            elif self.win._zoomed:
                step = px(2)
                self.create_line(x1 + step, y1, x1 + step, y1 - step,
                                 x2 + step, y1 - step, x2 + step, y2 - step, x2, y2 - step, fill=color)
                self.create_rectangle(*bounds, outline=color)
            else:
                self.create_rectangle(*bounds, outline=color)


# ───────────────────── 业务常量与纯函数（保持原 API） ─────────────────────
TOP_DISPLAY = 5  # 推荐结果表默认显示前 N 名，其余通过“展开全部”查看

def _fmt_param(value, unit="", missing="暂无数据"):
    if value in (None, ""):
        return missing
    return f"{value} {unit}".strip()


def _clip(text, n):
    text = str(text)
    return text if len(text) <= n else text[: max(0, n - 1)] + "…"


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

VOLUME_UNITS = ("cm3", "mm3")

def parse_economics_inputs(volume_text="", volume_unit="cm3", mass_text="", utilization_text="",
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
    volume = number(volume_text, "零件体积", "（mm3 或 cm³）")
    if volume is not None:
        if volume <= 0:
            raise ValueError("零件体积必须大于 0")
        unit = str(volume_unit or "cm3").strip().lower().replace("³", "3")
        if unit not in VOLUME_UNITS:
            raise ValueError("零件体积单位必须为 cm³ 或 mm³")
        factor = 0.001 if unit == "mm3" else 1.0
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

# 性能要求：仅保留可量化、参与评分的指标（QUANTIFIED_METRICS）。
GROUPS = {
    "力学性能":[("strength","强度"),("hardness","硬度"),("stiffness","刚度"),("fatigue","疲劳"),("ductility","延展性")],
    "环境性能":[("lightweight","轻量化"),("high_temp","高温"),("conductivity","导电"),("thermal_conductivity","导热"),("thermal_expansion","热膨胀")],
    "经济性":[("cost","材料成本")],
}


class ScoreChart(tk.Canvas):
    """带公共零点和单位的候选材料横向条形图。"""

    ROW_H = 24
    GAP = 7

    def __init__(self, master, **kw):
        super().__init__(master, bg=SURFACE, highlightthickness=0, bd=0, **kw)
        self._items = []
        self._photos = []
        self._unit = ""
        self.bind("<Configure>", self._on_conf)

    def set_items(self, items, unit=""):
        self._items = list(items)
        self._unit = unit
        self._render()

    def _on_conf(self, _e):
        if self.winfo_width() > 10 and self._items:
            self._render()

    def _render(self):
        self.delete("all")
        self._photos.clear()
        n = len(self._items)
        if not n:
            return
        rh, gap = px(self.ROW_H), px(self.GAP)
        self.configure(height=n * rh + (n - 1) * gap + px(4))
        avail = self.winfo_width()
        rank_w = px(24)
        label_w = min(px(170), int(avail * 0.34))
        val_w = px(98)
        bar_x = rank_w + label_w
        bar_w = max(1, avail - bar_x - val_w)
        scale = 100 if self._unit == "/100" else max((val or 0 for _, _, val in self._items), default=0)
        for i, (rank, name, val) in enumerate(self._items):
            y = px(4) + i * (rh + gap)
            cy = y + rh / 2
            while len(name) > 1 and _text_w(name, F_CTRL) > label_w - px(8):
                name = name[:-2].rstrip("…") + "…"
            self.create_text(rank_w - px(8), cy, text=str(rank), anchor="e", fill=HINT, font=F_HINT)
            self.create_text(rank_w, cy, text=name, anchor="w", fill=TEXT, font=F_CTRL)
            bh = px(10)
            fraction = max(0.0, min(1.0, val / scale)) if val is not None and scale else 0
            color = ACCENT if rank == 1 else "#7198c5"
            if _PIL_OK and bar_w >= bh:
                img = _bar_image(bar_w, bh, bh / 2, fraction, color)
                photo = ImageTk.PhotoImage(image=img, master=self)
                self._photos.append(photo)
                self.create_image(bar_x, cy - bh / 2, image=photo, anchor="nw")
            else:
                self.create_rectangle(bar_x, cy - bh / 2, bar_x + bar_w, cy + bh / 2, fill=SURFACE_2, outline=BORDER)
                fw = int(bar_w * fraction)
                if fw > 2:
                    self.create_rectangle(bar_x, cy - bh / 2, bar_x + fw, cy + bh / 2, fill=color, outline="")
            txt = "缺数据" if val is None else f"{val:g}{self._unit}"
            self.create_text(bar_x + bar_w + px(8), cy, text=txt, anchor="w", fill=MUTED, font=F_NUM_B)


class PlaceholderEntry(tk.Entry):
    """带占位文本的扁平输入框；value() 返回占位感知值。"""

    def __init__(self, master, width=10, placeholder="", **kw):
        self._ph = placeholder
        self._showing_ph = False
        super().__init__(master, width=width, bg=INPUT_BG, fg=TEXT, insertbackground=TEXT,
                          relief="flat", bd=0, highlightthickness=1, highlightbackground=INPUT_BORDER,
                          highlightcolor=ACCENT, font=F_CTRL, disabledbackground=INPUT_BG, disabledforeground=HINT, **kw)
        self.bind("<FocusIn>", self._fi)
        self.bind("<FocusOut>", self._fo)
        self._paint()

    def _paint(self):
        if self._ph and not str(self.get()).strip() and str(self["state"]) != "disabled":
            self.delete(0, "end")
            self.insert(0, self._ph)
            self.configure(fg=HINT)
            self._showing_ph = True
        elif self._showing_ph:
            self.delete(0, "end")
            self.configure(fg=TEXT)
            self._showing_ph = False

    def _fi(self, _e):
        self.configure(bg=SURFACE)
        if self._showing_ph:
            self.delete(0, "end")
            self.configure(fg=TEXT)
            self._showing_ph = False

    def _fo(self, _e):
        self.configure(bg=INPUT_BG)
        if not str(self.get()).strip() and str(self["state"]) != "disabled" and self._ph:
            self.delete(0, "end")
            self.insert(0, self._ph)
            self.configure(fg=HINT)
            self._showing_ph = True

    def value(self):
        if self._showing_ph:
            return ""
        v = str(self.get()).strip()
        return v


class GlassDialog(tk.Toplevel):
    """玻璃对话框：Windows 标题栏、图标头部、内容区及底部按钮。"""

    def __init__(self, master, title, subtitle="", w=760, h=560, icon_name="info",
                 icon_color=ACCENT, icon_soft=ACCENT_SOFT, show_footer=True):
        super().__init__(master)
        self._app = master
        self._title = title
        self._subtitle = subtitle
        self._dw, self._dh = px(w), px(h)
        self._icon_name = icon_name
        self._icon_color = icon_color
        self._icon_soft = icon_soft
        self._closed = False
        self._scrim = None
        self._result = None
        self._glass_photo = None
        self.overrideredirect(True)
        self.configure(bg=GLASS_BODY)
        self._place()
        self._glass_canvas = tk.Canvas(self, bg=GLASS_BODY, highlightthickness=0, bd=0)
        self._glass_canvas.place(x=0, y=0)
        self.tk.call("lower", self._glass_canvas._w)
        WindowsTitleBar(self, title=title, enabled=("close",), on_close=self.close).pack(fill="x", side="top")
        head = tk.Frame(self, bg=GLASS_BODY)
        head.pack(fill="x", side="top")
        ico = tk.Canvas(head, width=px(34), height=px(34), bg=GLASS_BODY, highlightthickness=0, bd=0)
        ico.pack(side="left", padx=(px(16), px(12)), pady=px(12))
        if _PIL_OK:
            im = _rounded_img(px(34), px(34), px(10), icon_soft)
            self._ico_img = ImageTk.PhotoImage(image=im, master=ico)
            ico.create_image(0, 0, image=self._ico_img, anchor="nw")
            gi = timage(ico, icon_name, px(19), icon_color)
            ico.create_image(px(17), px(17), image=gi, anchor="center")
        else:
            ico.create_oval(2, 2, px(32), px(32), fill=icon_soft, outline="")
        tt = tk.Frame(head, bg=GLASS_BODY)
        tt.pack(side="left", pady=px(10))
        ttk.Label(tt, text=title, style="Card.TLabel", font=F_DLG).pack(anchor="w")
        if subtitle:
            ttk.Label(tt, text=subtitle, font=F_HINT, foreground=HINT, background=GLASS_BODY).pack(anchor="w", pady=(px(2), 0))
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", side="top")
        self._body_area = tk.Frame(self, bg=GLASS_BODY)
        self._body_area.pack(fill="both", expand=True, padx=px(14), pady=px(12))
        self.body = None
        if show_footer:
            tk.Frame(self, bg=BORDER, height=1).pack(fill="x", side="bottom")
            self._footer = tk.Frame(self, bg=GLASS_BODY)
            self._footer.pack(fill="x", side="bottom", padx=px(16), pady=px(10))
        else:
            self._footer = None
        self._footer_buttons = []
        self.bind("<Escape>", lambda _e: self.close())
        self.after(30, self._open_anim)

    def _paint_glass(self, W, H):
        """对话框玻璃：对父窗口场景在对话框背后区域的真实模糊 + 更强透射。"""
        if not _PIL_OK:
            return
        app = self._app
        fn = getattr(app, "_zg_scene", None)
        if fn is None:
            return
        try:
            scene, _sid = fn()
            if scene is None:
                return
            ox = self.winfo_x() - app.winfo_x()
            oy = self.winfo_y() - app.winfo_y()
            img = glass_image(scene, ox, oy, W, H, GLASS_LEVELS["dialog"], 0)
            self._glass_photo = ImageTk.PhotoImage(image=img, master=self._glass_canvas)
            self._glass_canvas.configure(width=W, height=H)
            self._glass_canvas.delete("all")
            self._glass_canvas.create_image(0, 0, image=self._glass_photo, anchor="nw")
        except Exception:
            pass

    def _place(self):
        try:
            ax, ay = self._app.winfo_x(), self._app.winfo_y()
            aw, ah = self._app.winfo_width(), self._app.winfo_height()
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            w, h = min(self._dw, sw - px(32)), min(self._dh, sh - px(32))
            x = ax + max(0, (aw - w) // 2)
            y = ay + max(0, (ah - h) // 2)
            x = max(0, min(x, sw - w - px(8)))
            y = max(0, min(y, sh - h - px(8)))
            self.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            self.geometry(f"{self._dw}x{self._dh}")

    def _open_anim(self):
        if self._closed:
            return
        try:
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass
        app = self._app
        if not ANIM or not hasattr(app, "_zoomed"):
            self._make_scrim()
            self._paint_glass(self.winfo_width(), self.winfo_height())
            return
        self._make_scrim()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        cx = self.winfo_x() + self.winfo_width() / 2
        cy = self.winfo_y() + self.winfo_height() / 2
        W, H = self.winfo_width(), self.winfo_height()
        self._paint_glass(W, H)
        self.attributes("-alpha", 0.0)

        def step(i):
            if self._closed or not self.winfo_exists():
                return
            t = i / 7.0
            sc = 0.94 + 0.06 * t
            w, h = int(W * sc), int(H * sc)
            self.geometry(f"{w}x{h}+{int(cx - w / 2)}+{int(cy - h / 2)}")
            self.attributes("-alpha", t)
            if i < 7:
                self.after(26, step, i + 1)
            else:
                self.geometry(f"{W}x{H}+{int(cx - W / 2)}+{int(cy - H / 2)}")
                self.attributes("-alpha", 1.0)

        step(0)

    def _make_scrim(self):
        try:
            app = self._app
            if getattr(app, "_zoomed", False):
                sw, sh = app.winfo_screenwidth(), app.winfo_screenheight()
                x, y, w, h = 0, 0, sw, sh
            else:
                x, y = app.winfo_x(), app.winfo_y()
                w, h = app.winfo_width(), app.winfo_height()
            scrim = tk.Toplevel(app)
            scrim.overrideredirect(True)
            scrim.configure(bg="#101820")
            scrim.geometry(f"{w}x{h}+{x}+{y}")
            scrim.attributes("-alpha", 0.16)
            scrim.lower(self)
            self._scrim = scrim
        except Exception:
            self._scrim = None

    def text(self, lines):
        """内容区：滚动 Text。lines Ϊ str 或 [(tag, line), ...]。"""
        area = self._body_area
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        card = GlassCard(area, variant="plain", padding=(2, 2), radius=R_INNER)
        card.grid(row=0, column=0, sticky="nsew")
        inner = card.body
        inner.columnconfigure(0, weight=1)
        inner.rowconfigure(0, weight=1)
        txt = tk.Text(inner, wrap="char", font=F_BODY, bg=SURFACE, fg=TEXT, insertbackground=TEXT,
                      selectbackground=SELECT_BG, selectforeground=SELECT_TEXT, relief="flat",
                      bd=0, highlightthickness=0, padx=px(10), pady=px(8), spacing1=px(1))
        txt.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(inner, orient="vertical", command=txt.yview)
        bar.grid(row=0, column=1, sticky="ns")
        txt.configure(yscrollcommand=bar.set)
        txt.tag_configure("title", font=(FONT, 12, "bold"), foreground=TEXT, spacing1=0, spacing3=px(8))
        txt.tag_configure("head", font=(FONT, 11, "bold"), foreground=TEXT, spacing1=px(10), spacing3=px(2))
        txt.tag_configure("body", font=F_BODY, foreground=TEXT)
        txt.tag_configure("muted", font=F_BODY, foreground=MUTED)
        txt.tag_configure("warn", font=F_BODY, foreground=WARN)
        if isinstance(lines, str):
            txt.insert("1.0", lines)
        else:
            for tag, line in lines:
                txt.insert("end", line, (tag,))
                txt.insert("end", "\n")
        txt.configure(state="disabled")
        self.body = txt
        return txt

    def custom(self, builder):
        builder(self._body_area)
        return self._body_area

    def add_button(self, text, kind="secondary", command=None):
        if self._footer is None:
            return
        def act():
            if command:
                self._result = command()
            else:
                self._result = True
            self.close()
        b = MacButton(self._footer, text=text, kind=kind, command=act, bg=GLASS_BODY)
        b.pack(side="right", padx=(px(8), 0))
        self._footer_buttons.append(b)

    def add_label(self, text, **kw):
        if self._footer is not None:
            lab = ttk.Label(self._footer, text=text, font=F_HINT, foreground=HINT, background=GLASS_BODY)
            lab.pack(side="left")
            return lab
        return None

    def wait_closed(self):
        try:
            self.wait_window(self)
        except tk.TclError:
            pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.grab_release()
        except tk.TclError:
            pass

        def finish():
            try:
                if self._scrim is not None:
                    self._scrim.destroy()
            except Exception:
                pass
            try:
                self.destroy()
            except Exception:
                pass

        if not ANIM:
            finish()
            return
        try:
            self.attributes("-alpha", 0.55)
            self.after(90, lambda: (self.attributes("-alpha", 0.0), self.after(70, finish)))
        except tk.TclError:
            finish()


class Toast(tk.Toplevel):
    """轻量提示浮层：顶部居中，淡入淡出，自动消失。"""

    def __init__(self, master, text, kind="info"):
        super().__init__(master)
        self._app = master
        self._gone = False
        conf = {
            "info": (ACCENT, ACCENT_SOFT, "info"),
            "success": (SUCCESS, SUCCESS_SOFT, "check"),
            "warn": (WARN, WARN_SOFT, "alert"),
            "error": (ERROR, ERROR_SOFT, "alert"),
        }
        color, soft, glyph = conf.get(kind, conf["info"])
        self.overrideredirect(True)
        self.configure(bg=BG)
        f = (FONT, 11)
        tw = _text_w(text, f)
        w = tw + px(58)
        h = px(34)
        ax, ay = master.winfo_x(), master.winfo_y()
        aw = master.winfo_width()
        x = ax + max(px(8), (aw - w) // 2)
        y = ay + px(52)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self._photo = None
        canvas = tk.Canvas(self, width=w, height=h, bg=BG, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        if _PIL_OK:
            img = _rounded_img(w, h, h / 2, SURFACE, outline=BORDER, ow=max(1, px(1)))
            d = ImageDraw.Draw(img)
            cx, cy = px(18), h // 2
            d.ellipse((cx - px(9), cy - px(9), cx + px(9), cy + px(9)), fill=_rgb(soft) + (255,))
            self._photo = ImageTk.PhotoImage(image=img, master=canvas)
            canvas.create_image(0, 0, image=self._photo, anchor="nw")
            gi = timage(canvas, glyph, px(13), color)
            canvas.create_image(cx, cy, image=gi, anchor="center")
        canvas.create_text(px(38), h / 2, text=text, anchor="w", fill=TEXT, font=f)
        self.attributes("-alpha", 0.0)
        self._step(0, 4, 28, self._hold)

    def _step(self, i, n, ms, done):
        if self._gone or not self.winfo_exists():
            return
        self.attributes("-alpha", i / n)
        if i < n:
            self.after(ms, self._step, i + 1, n, ms, done)
        else:
            done()

    def _hold(self):
        if self._gone or not self.winfo_exists():
            return
        self.after(2000, self._fade_out)

    def _fade_out(self):
        if self._gone or not self.winfo_exists():
            return
        self._step(3, 4, 24, self._kill)

    def _kill(self):
        self._gone = True
        try:
            self.destroy()
        except Exception:
            pass

    def dismiss(self):
        if not self._gone:
            self._gone = True
            try:
                self.destroy()
            except Exception:
                pass


# 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?侧栏 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?
class Sidebar(tk.Frame):
    """左侧玻璃导航栏（GlassSidebar）：品牌区 + 导航项 + 版本信息；背后真实背景模糊。"""

    WIDTH = px(166)

    def __init__(self, master, on_nav):
        super().__init__(master, bg=SIDEBAR_BG, width=self.WIDTH)
        self.pack_propagate(False)
        self.on_nav = on_nav
        self._photo = None
        self._key = None
        if _PIL_OK:
            self._bg_canvas = tk.Canvas(self, bg=SIDEBAR_BG, highlightthickness=0, bd=0)
            self._bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)
            self.tk.call("lower", self._bg_canvas._w)
            self.bind("<Configure>", self._on_conf)
            top = self.winfo_toplevel()
            reg = getattr(top, "_zg_panels", None)
            if reg is not None:
                reg[id(self)] = self
        brand = tk.Frame(self, bg=SIDEBAR_BG)
        brand.pack(fill="x", padx=px(14), pady=(px(14), px(18)))
        brand_icon = app_icon_photo(brand, px(32))
        if brand_icon is not None:
            mk = tk.Label(brand, image=brand_icon, bg=SIDEBAR_BG, bd=0, highlightthickness=0)
        else:
            mk = tk.Label(brand, text="智", bg=ACCENT, fg=ON_ACCENT, font=(FONT, 14, "bold"),
                          width=2, bd=0, highlightthickness=0)
        mk.pack(side="left")
        tt = tk.Frame(brand, bg=SIDEBAR_BG)
        tt.pack(side="left", padx=(px(10), 0))
        ttk.Label(tt, text="智哥选型", font=(FONT, 13, "bold"), foreground=TEXT, background=SIDEBAR_BG).pack(anchor="w")
        nav = tk.Frame(self, bg=SIDEBAR_BG)
        nav.pack(fill="x", padx=px(10), pady=(px(4), 0))
        self.items = []
        for key, label, ic in (("sel", "材料选型", "slider"), ("db", "材料数据库", "database"),
                               ("hist", "历史记录", "clock"), ("about", "关于", "info")):
            it = NavItem(nav, label, ic, lambda k=key: self.on_nav(k))
            it.pack(fill="x", pady=px(2))
            self.items.append((key, it))
        foot = tk.Frame(self, bg=SIDEBAR_BG)
        foot.pack(side="bottom", fill="x", padx=px(16), pady=(0, px(14)))
        ttk.Label(foot, text=f"{APP_VERSION} · 数据本地存储", font=F_SUB, foreground=HINT, background=SIDEBAR_BG).pack(anchor="w")
        self.sel("sel")

    def _on_conf(self, _e):
        self._render()

    def _render(self):
        if not _PIL_OK:
            return
        w, h = self.winfo_width(), self.winfo_height()
        if w < 8 or h < 8:
            return
        top = self.winfo_toplevel()
        fn = getattr(top, "_zg_scene", None)
        if fn is None:
            return
        try:
            scene, sid = fn()
        except Exception:
            return
        if scene is None:
            return
        ox = self.winfo_rootx() - top.winfo_rootx()
        oy = self.winfo_rooty() - top.winfo_rooty()
        key = (sid, ox, oy, w, h)
        if key == self._key:
            return
        self._key = key
        try:
            level = GLASS_LEVELS["sidebar"]
            radius = px(R_CARD)
            top._zg_panel_rect(id(self), (ox, oy, w, h, radius, level.shadow, level.name))
            img = top._zg_glass.get((ox, oy, w, h, level.name, radius)) if hasattr(top, "_zg_glass") else None
            if img is None:
                img = glass_image(scene, ox, oy, w, h, level, radius)
            self._photo = ImageTk.PhotoImage(image=img, master=self._bg_canvas)
            self._bg_canvas.delete("all")
            self._bg_canvas.create_image(0, 0, image=self._photo, anchor="nw")
            pending = [child for child in self.winfo_children() if child is not self._bg_canvas]
            origin = self.winfo_rooty()
            while pending:
                widget = pending.pop()
                sample_y = max(radius, min(h - 1 - radius,
                                           widget.winfo_rooty() - origin + widget.winfo_height() // 2))
                tint = _hx(img.getpixel((w // 2, sample_y)))
                if str(widget.cget("background")) != tint:
                    widget.configure(background=tint)
                pending.extend(widget.winfo_children())
        except Exception:
            pass

    def invalidate(self):
        self._key = None
        self._render()

    def sel(self, key):
        for k, it in self.items:
            it.set_selected(k == key)


# 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?表单辅助 鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺愨晲鈺?
def _fieldbox(parent, text, required=False):
    """标签在上 + 控件行的字段容器；返回 (容器, 控件行, 标签StringVar)。"""
    box = tk.Frame(parent, bg=GLASS_BODY)
    lab_var = tk.StringVar(value=text + (" *" if required else ""))
    lab = ttk.Label(box, textvariable=lab_var, style="Card.TLabel")
    lab._zg_var = lab_var
    lab.pack(anchor="w", pady=(0, px(3)))
    row = tk.Frame(box, bg=GLASS_BODY)
    row.pack(fill="x")
    return box, row, lab_var


def _hint(parent, text, wrap=330):
    lab = ttk.Label(parent, text=text, font=F_HINT, foreground=HINT, background=GLASS_BODY,
                    anchor="w", justify="left", wraplength=px(wrap))
    return lab


class App(tk.Tk):
    MIN_W, MIN_H = px(1020), px(640)
    WIDE_MIN = px(650)
    FORM_W = px(404)

    def __init__(self):
        super().__init__()
        self.configure(bg=BG)
        self.overrideredirect(True)
        self._style()
        self.title(APP_DISPLAY_NAME)
        self._apply_app_icon()
        self.results = []
        self.compare = []
        self.req = {}
        self.last_ranked = []
        self.rejected = []
        self.pending = []
        self.show_all = False
        self._history = []
        self._zoomed = False
        self._saved_geom = None
        self._busy = False
        self._spinner = None
        self._pending_req = {}
        self._res_q = queue.Queue()
        self._row_tags = {}
        self._current_page = None
        self._layout_job = None
        self._toast_win = None
        # Liquid Glass 场景状态
        self._zg_scene_regs = []      # SceneCanvas 列表
        self._zg_panels = {}          # id -> 玻璃面板（GlassCard/Sidebar）
        self._zg_rects = {}           # id -> (x, y, w, h, radius, alpha, 层级名) 阴影烘焙
        self._zg_ready_key = None     # 已就绪场景的 (w, h, rects)
        self._zg_img = None
        self._zg_sid = 0
        self._zg_bump_job = None
        self._zg_launch_job = None    # 场景合成启动防抖（布局抖动时不启动过期任务）
        # 场景重合成在后台线程完成（重模糊/阴影烘焙不阻塞主线程）
        self._zg_req_key = None        # 最新请求的 (w, h, rects)
        self._zg_worker_key = None     # 工作线程正在合成的 key（None=无工作线程）
        self._zg_q = queue.Queue()
        self._zg_poll_job = None
        self._zg_glass = {}           # (ox, oy, w, h, 层级名, radius) -> 预合成玻璃图
        # 导出报告后台化（weight_sensitivity + generate_html 不阻塞主线程）
        self._exp_q = queue.Queue()
        self._exp_poll_job = None
        self._exporting = False
        self._center_window(px(1280), px(780))
        self._build_chrome()
        self._build_shell()
        self.bind("<Configure>", lambda _e: self._zg_bump())
        if GLASS_OK:
            try:
                # 窗口尺寸已知（px(1280)×px(780)）：控件创建期间后台预热底色场景（不占场景管线）
                threading.Thread(target=_prewarm_scene, args=(px(1280), px(780)), daemon=True).start()
            except Exception:
                pass
        self.after_idle(self._taskbar_fix)
        self.after_idle(self._window_fx)
        self.after_idle(self._apply_native_icons)
        self.after_idle(self._darken_comboboxes)
        self.after(60, lambda: (self.lift(), self.focus_force()))

    # ───────────────────── Liquid Glass 场景管理 ─────────────────────

    def _zg_scene(self):
        """返回 (含阴影的场景图, 版本号)；布局变化时启动后台重合成，先返回已就绪的旧场景（或 None）。"""
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10 or not GLASS_OK:
            return None, 0
        rects = tuple(sorted(rect for panel_id, rect in self._zg_rects.items()
                             if self._zg_panels[panel_id].winfo_ismapped()))
        key = (w, h, rects)
        if key != self._zg_ready_key:
            if key != self._zg_req_key:
                self._zg_req_key = key
                if self._zg_worker_key is None:
                    self._zg_schedule_launch()
        elif self._zg_req_key is not None:
            # 当前布局已与已就绪场景一致：撤销待合成目标（在途旧计算将提前放弃）
            self._zg_req_key = None
        return self._zg_img, self._zg_sid

    def _zg_schedule_launch(self):
        """防抖启动场景合成：布局仍在变化时不急于启动工作线程。"""
        if self._zg_launch_job is not None:
            try:
                self.after_cancel(self._zg_launch_job)
            except Exception:
                pass
        self._zg_launch_job = self.after(70, self._zg_launch)

    def _zg_launch(self):
        self._zg_launch_job = None
        if self._zg_worker_key is not None:
            return
        key = self._zg_req_key
        if key is None or key == self._zg_ready_key:
            return
        self._zg_request(key)

    def _zg_panel_rect(self, pid, rect):
        """玻璃面板上报自身窗口矩形（用于阴影烘焙）。"""
        if self._zg_rects.get(pid) != rect:
            self._zg_rects[pid] = rect
            self._zg_bump()

    def _zg_bump(self):
        """场景/面板布局变化：防抖后触发后台场景重建。"""
        if not GLASS_OK:
            return
        if self._zg_bump_job is not None:
            try:
                self.after_cancel(self._zg_bump_job)
            except Exception:
                pass
        self._zg_bump_job = self.after(90, self._zg_apply)

    def _zg_apply(self):
        self._zg_bump_job = None
        try:
            self._zg_scene()
        except Exception:
            return

    def _zg_request(self, key):
        """为 (w, h, rects) 启动后台场景合成；同一时刻仅一个工作线程，始终只保留最新版本。

        状态机：_zg_worker_key 表示正在合成的 key；_zg_req_key 表示最新目标。
        若已有工作线程在合成别的 key，则只更新 _zg_req_key，待其结束由 _zg_poll 接力。
        工作线程在各阶段检查 _zg_req_key，若目标已变则提前放弃（"stale"）。
        """
        if key == self._zg_worker_key:
            return
        if self._zg_worker_key is not None:
            # 已有工作线程在合成旧 key：记录新目标，等待其结束后由 _zg_poll 接力
            self._zg_req_key = key
            return
        self._zg_req_key = key
        self._zg_worker_key = key
        w, h, rects = key

        def _stale():
            return self._zg_req_key != key

        def _job():
            try:
                if _stale():
                    self._zg_q.put(("stale", key))
                    return
                base = _scene_base(w, h)
                if _stale():
                    self._zg_q.put(("stale", key))
                    return
                img = _scene_with_shadows(base, rects) if rects else base
                for r in ZG_BLUR_RADII:
                    if _stale():
                        self._zg_q.put(("stale", key))
                        return
                    _blurred_scene(img, r)
                if _stale():
                    self._zg_q.put(("stale", key))
                    return
                glass = {}
                for rect in rects:
                    rx, ry, rw, rh, rr, _alpha, lname = rect[:7]
                    lvl = GLASS_LEVELS.get(lname)
                    if lvl is None:
                        continue
                    try:
                        glass[(rx, ry, rw, rh, lname, rr)] = glass_image(img, rx, ry, rw, rh, lvl, rr)
                    except Exception:
                        pass
                self._zg_q.put(("ready", key, img, glass))
            except Exception:
                self._zg_q.put(("error", key))

        threading.Thread(target=_job, daemon=True).start()
        self._zg_ensure_poll()

    def _zg_ensure_poll(self):
        if self._zg_poll_job is None:
            self._zg_poll_job = self.after(25, self._zg_poll)

    def _zg_poll(self):
        self._zg_poll_job = None
        published = False
        worker_done = False
        try:
            while True:
                msg = self._zg_q.get_nowait()
                kind, key = msg[0], msg[1]
                # 该 key 对应的工作线程已结束（同一时刻仅一个工作线程）
                if key == self._zg_worker_key:
                    worker_done = True
                    self._zg_worker_key = None
                # 只采纳最新目标的结果，旧 key 的结果直接丢弃
                if kind == "ready" and key == self._zg_req_key:
                    _kind, _key, img, glass = msg
                    self._zg_img = img
                    self._zg_ready_key = key
                    self._zg_glass = glass
                    self._zg_sid += 1
                    self._zg_req_key = None
                    published = True
                elif kind == "error" and key == self._zg_req_key:
                    self._zg_fallback_sync()
                    self._zg_req_key = None
                    published = True
        except queue.Empty:
            pass
        # 工作线程刚结束：若有未就绪的新目标则防抖后接力启动
        if worker_done and self._zg_req_key is not None \
                and self._zg_req_key != self._zg_ready_key and self._zg_worker_key is None:
            self._zg_schedule_launch()
        if published:
            for cv in list(self._zg_scene_regs):
                try:
                    cv.invalidate()
                except Exception:
                    pass
            for p in list(self._zg_panels.values()):
                try:
                    p.invalidate()
                except Exception:
                    pass
        if self._zg_worker_key is not None:
            self._zg_ensure_poll()

    def _zg_fallback_sync(self):
        """后台合成失败时回退为同步合成，保证界面可用（与旧行为一致）。"""
        try:
            w, h = self.winfo_width(), self.winfo_height()
            if w < 10 or h < 10:
                return
            rects = tuple(sorted(rect for panel_id, rect in self._zg_rects.items()
                                 if self._zg_panels[panel_id].winfo_ismapped()))
            key = (w, h, rects)
            if key == self._zg_ready_key:
                return
            base = _scene_base(w, h)
            self._zg_img = _scene_with_shadows(base, rects) if rects else base
            self._zg_ready_key = key
            self._zg_req_key = None
            self._zg_glass = {}
            self._zg_sid += 1
        except Exception:
            pass

    def _window_fx(self, win=None):
        """Win11 圆角偏好 + 浅色窗口属性（失败则忽略）。"""
        win = win or self
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
            dwm = ctypes.windll.dwmapi
            corner = ctypes.c_int(2)
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
            dark = ctypes.c_int(0)
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        except Exception:
            pass

    def _taskbar_fix(self, win=None):
        """overrideredirect 窗口在 Windows 上恢复任务栏按钮（WS_EX_APPWINDOW）。"""
        win = win or self
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
            ex = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, ex | 0x00040000)
        except Exception:
            pass

    def _apply_app_icon(self):
        """窗口与任务栏图标：统一使用 assets/icons 下的应用图标资源。"""
        ico = str(APP_ICON_ICO)
        if os.path.exists(ico):
            try:
                self.iconbitmap(ico)
            except Exception:
                pass
            try:
                self.iconbitmap(default=ico)
            except Exception:
                pass
        ph = app_icon_photo(self, px(64))
        if ph is not None:
            self._app_icon_photo = ph
            if not os.path.exists(ico):
                try:
                    self.iconphoto(True, ph)
                except Exception:
                    pass

    def _apply_native_icons(self, win=None):
        """显式向 Windows 发送 WM_SETICON（大/小图标），确保任务栏、Alt+Tab 与窗口使用新 ICO。"""
        win = win or self
        ico = str(APP_ICON_ICO)
        if not os.path.exists(ico):
            return
        try:
            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = [ctypes.c_void_p]
            user32.GetParent.restype = ctypes.c_void_p
            user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                          ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            user32.LoadImageW.restype = ctypes.c_void_p
            user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            user32.DestroyIcon.argtypes = [ctypes.c_void_p]
            hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
            if not hwnd:
                return
            cx = user32.GetSystemMetrics(11) or 32
            cy = user32.GetSystemMetrics(12) or 32
            scx = user32.GetSystemMetrics(49) or 16
            scy = user32.GetSystemMetrics(50) or 16
            big = user32.LoadImageW(None, ico, 1, cx, cy, 0x10)
            small = user32.LoadImageW(None, ico, 1, scx, scy, 0x10)
            for old in getattr(self, "_app_hicons", ()):
                if old:
                    try:
                        user32.DestroyIcon(old)
                    except Exception:
                        pass
            self._app_hicons = (big, small)
            if big:
                user32.SendMessageW(hwnd, 0x80, 1, big)
            if small:
                user32.SendMessageW(hwnd, 0x80, 0, small)
        except Exception:
            pass

    def _center_window(self, w, h):
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(w, sw - px(16))
        h = min(h, sh - px(40))
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - px(8))}")

    def _build_chrome(self):
        self.titlebar = WindowsTitleBar(
            self, title=APP_DISPLAY_NAME, subtitle=APP_TITLEBAR_SUBTITLE,
            enabled=("close", "min", "zoom"),
            on_close=self.destroy, on_minimize=self._minimize, on_zoom=self._zoom_toggle)
        self.titlebar.pack(fill="x", side="top")
        self._install_grips()

    def _install_grips(self):
        """安装左/右/下与下角的窗口缩放手柄；顶边与上角由玻璃标题栏直接处理。"""
        specs = [
            (dict(relx=0.0, rely=1.0, y=-px(4), relwidth=1.0, height=px(4)), "size_ns", ("bottom",), BG),
            (dict(relx=0.0, rely=0.0, y=px(38), relheight=1.0, height=-px(46), width=px(4)), "size_we", ("left",), BG),
            (dict(relx=1.0, x=-px(4), rely=0.0, y=px(38), relheight=1.0, height=-px(46), width=px(4)), "size_we", ("right",), BG),
            (dict(relx=0.0, rely=1.0, y=-px(12), width=px(12), height=px(12)), "size_ne_sw", ("left", "bottom"), BG),
            (dict(relx=1.0, x=-px(12), rely=1.0, y=-px(12), width=px(12), height=px(12)), "size_nw_se", ("right", "bottom"), BG),
        ]
        self._grips = []
        self._grip_opts = []
        for opts, cursor, sides, gbg in specs:
            c = tk.Canvas(self, bg=gbg, highlightthickness=0, bd=0, cursor=cursor)
            c.place(**opts)
            c.bind("<Button-1>", lambda _e, s=sides: self._resize_begin(s))
            c.bind("<B1-Motion>", lambda e, s=sides: self._resize_move(e, s))
            self._grips.append(c)
            self._grip_opts.append((c, opts))

    def _resize_begin(self, sides):
        self._r_sides = sides
        self._r_x0 = self.winfo_x(); self._r_y0 = self.winfo_y()
        self._r_w0 = self.winfo_width(); self._r_h0 = self.winfo_height()

    def _resize_move(self, e, sides):
        dx = e.x_root - self._r_x0
        dy = e.y_root - self._r_y0
        x, y, w, h = self._r_x0, self._r_y0, self._r_w0, self._r_h0
        if "left" in sides:
            x += dx; w -= dx
        if "right" in sides:
            w += dx
        if "top" in sides:
            y += dy; h -= dy
        if "bottom" in sides:
            h += dy
        if w < self.MIN_W:
            if "left" in sides:
                x -= self.MIN_W - w
            w = self.MIN_W
        if h < self.MIN_H:
            if "top" in sides:
                y -= self.MIN_H - h
            h = self.MIN_H
        self.geometry(f"{int(w)}x{int(h)}+{int(x)}+{int(y)}")

    def _minimize(self):
        if self.tk.call("tk", "windowingsystem") == "win32":
            user32 = ctypes.windll.user32
            hwnd = self.winfo_id()
            user32.ShowWindow(user32.GetParent(hwnd) or hwnd, 6)
            return
        self.iconify()

    def _zoom_toggle(self):
        if self._zoomed:
            self._zoomed = False
            self.geometry(self._saved_geom or f"{px(1280)}x{px(780)}")
            for c, opts in self._grip_opts:
                c.place(**opts)
        else:
            self._saved_geom = self.geometry()
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            self.geometry(f"{sw}x{sh - px(40)}+0+0")
            self._zoomed = True
            for c in self._grips:
                c.place_forget()

    def _style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=SCENE_BASE)
        style.configure("Card.TFrame", background=GLASS_BODY)
        style.configure("TLabel", background=SCENE_BASE, foreground=TEXT, font=F_LABEL)
        style.configure("Card.TLabel", background=GLASS_BODY, foreground=TEXT, font=F_LABEL)
        style.configure("TCheckbutton", background=SURFACE, foreground=TEXT, font=F_LABEL,
                        indicatorbackground=INPUT_BG, indicatorforeground=TEXT,
                        upperbordercolor=BORDER_STRONG, lowerbordercolor=BORDER_STRONG, focuscolor=SURFACE,
                        padding=(0, 0, px(10), 0))
        style.map("TCheckbutton",
                  background=[("active", SURFACE)],
                  foreground=[("disabled", MUTED)],
                  indicatorbackground=[("selected", ACCENT), ("active", SURFACE_2), ("!selected", INPUT_BG)],
                  indicatorforeground=[("selected", ON_ACCENT), ("!selected", TEXT)],
                  upperbordercolor=[("selected", ACCENT), ("!selected", BORDER_STRONG)],
                  lowerbordercolor=[("selected", ACCENT), ("!selected", BORDER_STRONG)])
        style.configure("TEntry", fieldbackground=INPUT_BG, foreground=TEXT, insertcolor=TEXT,
                        bordercolor=INPUT_BORDER, lightcolor=INPUT_BG, darkcolor=INPUT_BG,
                        padding=(px(6), px(4)), font=F_CTRL)
        style.map("TEntry",
                  fieldbackground=[("disabled", "#e3ebf1")],
                  foreground=[("disabled", MUTED)],
                  bordercolor=[("focus", ACCENT)])
        style.configure("TCombobox", fieldbackground=INPUT_BG, background=INPUT_BG, foreground=TEXT,
                        arrowcolor=MUTED, bordercolor=INPUT_BORDER, lightcolor=INPUT_BG, darkcolor=INPUT_BG,
                        padding=(px(6), px(4)), font=F_CTRL)
        style.map("TCombobox",
                  fieldbackground=[("readonly", INPUT_BG), ("disabled", "#e3ebf1")],
                  foreground=[("readonly", TEXT), ("disabled", MUTED)],
                  background=[("active", SURFACE_2), ("pressed", SURFACE_2), ("readonly", INPUT_BG)],
                  arrowcolor=[("disabled", HINT), ("!disabled", MUTED)],
                  bordercolor=[("focus", ACCENT), ("hover", BORDER_STRONG)],
                  selectbackground=[("readonly", INPUT_BG)],
                  selectforeground=[("readonly", TEXT)])
        if _PIL_OK:
            size = px(24)
            border = px(R_CTRL)
            fields = (
                (INPUT_BG, INPUT_BORDER),
                (SURFACE, ACCENT),
                (SURFACE_2, BORDER),
            )
            self._combo_images = [
                ImageTk.PhotoImage(_rounded_img(size, size, border, fill, outline=outline), master=self)
                for fill, outline in fields
            ]
            normal, focus, disabled = self._combo_images
            style.element_create("Glacier.Combobox.field", "image", normal,
                                 ("disabled", disabled), ("focus", focus), border=border,
                                 padding=px(2), sticky="nsew")
            layout = style.layout("TCombobox")
            style.layout("TCombobox", [
                ("Glacier.Combobox.field" if element.endswith(".field") else element, options)
                for element, options in layout
            ])
        style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT,
                        bordercolor=BORDER, lightcolor=SURFACE, darkcolor=SURFACE, rowheight=px(28), font=F_TABLE)
        style.map("Treeview", background=[("selected", SELECT_BG)], foreground=[("selected", SELECT_TEXT)])
        style.configure("Treeview.Heading", background=SURFACE_2, foreground=MUTED, font=F_HEAD,
                        relief="flat", bordercolor=BORDER, lightcolor=SURFACE_2, darkcolor=SURFACE_2,
                        padding=(px(5), px(6)))
        style.map("Treeview.Heading", background=[("active", SURFACE_2)], foreground=[("active", TEXT)],
                  lightcolor=[("active", SURFACE_2)])
        for orient in ("Vertical", "Horizontal"):
            name = f"{orient}.TScrollbar"
            style.configure(name, background="#cbd8e2", troughcolor=BG, bordercolor=BG,
                            lightcolor="#cbd8e2", darkcolor="#cbd8e2", arrowcolor=MUTED,
                            gripcount=0, arrowsize=px(10))
            style.map(name, background=[("pressed", "#a8bccb"), ("active", "#b6c8d6")],
                      arrowcolor=[("disabled", HINT)])
        self.option_add("*TCombobox*Listbox.background", SURFACE)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", SELECT_BG)
        self.option_add("*TCombobox*Listbox.selectForeground", SELECT_TEXT)
        self.option_add("*TCombobox*Listbox.highlightThickness", 0)
        self.option_add("*TCombobox*Listbox.borderWidth", 0)
        self.option_add("*TCombobox*Listbox.font", F_CTRL)

    def _build_shell(self):
        shell = SceneCanvas(self)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(1, weight=1)
        shell.rowconfigure(0, weight=1)
        self.sidebar = Sidebar(shell, self._show_page)
        self.sidebar.grid(row=0, column=0, sticky="ns", padx=(px(8), 0), pady=(px(5), px(10)))
        self._content = SceneCanvas(shell)
        self._content.grid(row=0, column=1, sticky="nsew")
        self._content.columnconfigure(0, weight=1)
        self._content.rowconfigure(0, weight=1)
        self._pages = {}
        for name in ("sel", "db", "hist", "about"):
            pg = SceneCanvas(self._content)
            pg.grid(row=0, column=0, sticky="nsew")
            self._pages[name] = pg
        self.pg_sel = self._pages["sel"]
        self.pg_db = self._pages["db"]
        self.pg_hist = self._pages["hist"]
        self.pg_about = self._pages["about"]
        self._build_select()
        self._page_builders = {
            "db": self._build_db, "hist": self._build_hist, "about": self._build_about,
        }
        for name in ("db", "hist", "about"):
            self._pages[name].grid_remove()
        self._current_page = "sel"
        self._content.bind("<Configure>", self._relayout)
        self._do_relayout()

    def _show_page(self, name, animate=True):
        if name not in self._pages or name == self._current_page:
            return

        def swap():
            builder = self._page_builders.get(name)
            if builder is not None:
                builder()
                del self._page_builders[name]
                self._darken_comboboxes(self._pages[name])
            try:
                self._pages[self._current_page].grid_remove()
                self._pages[name].grid()
            except tk.TclError:
                return
            self.sidebar.sel(name)
            self._current_page = name
            self._do_relayout()
            self._zg_bump()

        if ANIM and animate:
            self._fade_overlay(swap)
        else:
            swap()

    def _fade_overlay(self, swap):
        cf = self._content
        try:
            cx, cy = cf.winfo_rootx(), cf.winfo_rooty()
            cw, ch = cf.winfo_width(), cf.winfo_height()
        except Exception:
            cw = ch = 0
        if cw < 50 or ch < 50:
            swap()
            return
        ov = tk.Toplevel(self)
        ov.overrideredirect(True)
        ov.configure(bg=BG)
        ov.geometry(f"{cw}x{ch}+{cx}+{cy}")
        ov.attributes("-alpha", 0.0)
        ov.lift()
        ov.update_idletasks()

        def up(i):
            if not ov.winfo_exists():
                return
            ov.attributes("-alpha", min(1.0, i / 5))
            if i < 5:
                ov.after(26, up, i + 1)
            else:
                try:
                    swap()
                except Exception:
                    pass

                def down(j):
                    if not ov.winfo_exists():
                        return
                    ov.attributes("-alpha", 1 - j / 6)
                    if j < 6:
                        ov.after(22, down, j + 1)
                    else:
                        try:
                            ov.destroy()
                        except Exception:
                            pass
                down(0)
        up(0)

    def _toast(self, text, kind="info"):
        if self._toast_win is not None:
            self._toast_win.dismiss()
        self._toast_win = Toast(self, text, kind)

    def _relayout(self, _e=None):
        if self._layout_job is not None:
            try:
                self.after_cancel(self._layout_job)
            except Exception:
                pass
        self._layout_job = self.after(180, self._do_relayout)

    def _do_relayout(self):
        self._layout_job = None
        try:
            wide = self._content.winfo_width() >= self.WIDE_MIN
        except Exception:
            wide = False
        if wide:
            self.formwrap.configure(width=min(self.FORM_W, max(px(294), int(self._content.winfo_width() * 0.37))))
        self._fit_candidate_rows()
        if wide == getattr(self, "_wide", None):
            return
        self._wide = wide
        p = self.pg_sel
        if wide:
            p.columnconfigure(0, weight=0)
            p.columnconfigure(1, weight=1)
            p.rowconfigure(0, weight=1)
            p.rowconfigure(1, weight=0)
            self.formwrap.grid(row=0, column=0, sticky="ns", padx=(px(14), px(7)))
            self.results_frame.grid(row=0, column=1, sticky="nsew", padx=(px(7), px(14)), pady=(px(2), px(12)))
            self.form_canvas.configure(height=150)
        else:
            p.columnconfigure(0, weight=1)
            p.columnconfigure(1, weight=0)
            p.rowconfigure(0, weight=11)
            p.rowconfigure(1, weight=9)
            self.formwrap.grid(row=0, column=0, sticky="nsew", padx=px(14))
            self.formwrap.configure(width=0)
            self.results_frame.grid(row=1, column=0, sticky="nsew", padx=px(14), pady=(px(12), px(12)))
            self.form_canvas.configure(height=max(220, int(self._content.winfo_height() * 0.36)))

    def _fit_candidate_rows(self):
        if not hasattr(self, "tree"):
            return
        height = self.results_frame.winfo_height()
        occupied = sum(card.winfo_reqheight() for card in self._result_fixed_cards if card.winfo_manager())
        limit = max(1, min(TOP_DISPLAY, (height - occupied - px(209)) // px(28)))
        rows = max(1, min(len(self.tree.get_children()), limit))
        if int(self.tree["height"]) != rows:
            self.tree.configure(height=rows)
        chart_height = max(px(29), min(px(155), height - occupied - rows * px(28) - px(101)))
        if int(self.chart_viewport["height"]) != chart_height:
            self.chart_viewport.configure(height=chart_height)

    # ───────────────────── 材料选型页：表单 ─────────────────────

    def _build_select(self):
        p = self.pg_sel
        p.columnconfigure(0, weight=1)
        p.rowconfigure(0, weight=1)
        self.formwrap = SceneCanvas(p)
        self.results_frame = SceneCanvas(p)
        self._build_form()
        self._build_results()

    def _build_form(self):
        fw = self.formwrap
        fw.grid_propagate(False)
        fw.columnconfigure(0, weight=1)
        fw.rowconfigure(0, weight=1)
        c = tk.Canvas(fw, highlightthickness=0, bd=0, bg=SCENE_BASE)
        self.form_canvas = c
        vbar = ttk.Scrollbar(fw, orient="vertical", command=c.yview)
        c.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")
        c.configure(yscrollcommand=vbar.set)

        def wheel(ev):
            c.yview_scroll(int(-ev.delta / 120), "units")
            on_scroll()

        fw.bind("<Enter>", lambda _e: c.bind_all("<MouseWheel>", wheel))
        fw.bind("<Leave>", lambda _e: c.unbind_all("<MouseWheel>"))
        inner = SceneCanvas(c)
        inner.columnconfigure(0, weight=1)
        win_id = c.create_window((0, 0), window=inner, anchor="nw")

        def fit_content(_event=None):
            c.itemconfigure(win_id, width=c.winfo_width())
            c.configure(scrollregion=c.bbox("all"))

        def on_scroll(*_a):
            inner.invalidate()

        c.bind("<Configure>", fit_content)
        inner.bind("<Configure>", lambda _e: c.configure(scrollregion=c.bbox("all")))
        vbar.configure(command=lambda *a: (c.yview(*a), on_scroll()))

        frm_card = GlassCard(inner, text="使用需求", icon_name="slider", padding=(16, 12), shadow=True)
        frm_card.pack(fill="x", pady=(px(2), px(12)))
        frm = frm_card.body

        box, row, _ = _fieldbox(frm, "零件样式", required=True)
        box.pack(fill="x", pady=(0, px(10)))
        self.part = tk.StringVar(value="轴")
        ttk.Combobox(row, textvariable=self.part, values=PARTS, state="readonly", width=17).pack(side="left")
        self.custom_part = PlaceholderEntry(row, width=10, placeholder="自定义样式")
        self.custom_part.pack(side="left", fill="x", expand=True, padx=(px(8), 0), ipady=px(3))
        self.custom_part.configure(state="disabled")

        box, row, _ = _fieldbox(frm, "工作温度", required=True)
        box.pack(fill="x", pady=(0, px(10)))
        conn = sqlite3.connect(str(DB))
        tiers = temp_tiers(conn)
        conn.close()
        self.tiers = tiers
        self.temp = tk.StringVar(value="请选择温度档位")
        self.tempbox = ttk.Combobox(row, textvariable=self.temp,
                                    values=["请选择温度档位"] + [t["label"] for t in tiers] + ["自定义…"],
                                    state="readonly", width=17)
        self.tempbox.pack(side="left")
        self.custom_temp = PlaceholderEntry(row, width=6, placeholder="℃")
        self.custom_temp.pack(side="left", fill="x", expand=True, padx=(px(8), 0), ipady=px(3))
        self.custom_temp.configure(state="disabled")

        box, row, _ = _fieldbox(frm, "载荷类型")
        box.pack(fill="x", pady=(0, px(10)))
        self.tagvars = {}
        for v in LOADS:
            self.tagvars[v] = tk.BooleanVar()
        self._chip_flow(row, LOADS, self.tagvars)

        box, row, _ = _fieldbox(frm, "制造方式")
        box.pack(fill="x", pady=(0, px(10)))
        for v in PROCESSES:
            self.tagvars[v] = tk.BooleanVar()
        self._chip_flow(row, PROCESSES, self.tagvars)

        box, row, _ = _fieldbox(frm, "硬性条件")
        box.pack(fill="x", pady=(0, px(10)))
        self.hardvars = {}
        for v in HARD:
            self.hardvars[v] = tk.BooleanVar()
        self._chip_flow(row, HARD, self.hardvars)

        constraints = self._form_section(inner, "补充条件与硬度")
        box, row, _ = _fieldbox(constraints, "补充条件")
        box.pack(fill="x", pady=(0, px(4)))
        self.must = PlaceholderEntry(row, width=30, placeholder="例如：GB/T 3077、调质态")
        self.must.pack(side="left", fill="x", expand=True)
        _hint(constraints, "多个条件用逗号分隔（耐腐蚀/耐磨暂不支持自动筛选，会列入待核实）", wrap=264).pack(fill="x", pady=(px(4), px(10)))

        box, row, _ = _fieldbox(constraints, "硬度要求")
        box.pack(fill="x")
        ttk.Label(row, text="标尺", style="Card.TLabel").pack(side="left")
        self.hard_scale = tk.StringVar(value=DEFAULT_HARDNESS_SCALE)
        ttk.Combobox(row, textvariable=self.hard_scale, values=HARDNESS_SCALES,
                     state="readonly", width=7).pack(side="left", padx=(px(4), px(12)))
        ttk.Label(row, text="最低", style="Card.TLabel").pack(side="left")
        self.hard_min = PlaceholderEntry(row, width=6, placeholder="不限")
        self.hard_min.pack(side="left", padx=(px(4), px(10)))
        ttk.Label(row, text="最高", style="Card.TLabel").pack(side="left")
        self.hard_max = PlaceholderEntry(row, width=6, placeholder="不限")
        self.hard_max.pack(side="left", padx=(px(4), 0))

        perf_card = GlassCard(self._form_section(inner, "性能权重"), text="性能要求", icon_name="chart",
                              hint="自动匹配=沿用族权重；不考虑=归零", padding=(14, 10))
        perf_card.pack(fill="x", pady=(0, px(12)))
        perf = perf_card.body
        self.metric = {}
        for g, items in GROUPS.items():
            bcard = GlassCard(perf, text=g, variant="soft", radius=R_INNER, padding=(12, 10))
            bcard.pack(fill="x", pady=(0, px(8)))
            box = bcard.body
            box.columnconfigure(1, weight=1)
            box.columnconfigure(3, weight=1)
            for j, (k, lab_) in enumerate(items):
                self.metric[k] = tk.StringVar(value=AUTO_LEVEL)
                r_, c_ = divmod(j, 2)
                tk.Label(box, text=lab_, bg=SURFACE_2, fg=TEXT, font=F_LABEL, anchor="w").grid(
                    row=r_, column=c_ * 2, sticky="w", padx=(0, px(6)), pady=px(3))
                ttk.Combobox(box, textvariable=self.metric[k], values=LEVELS,
                             state="readonly", width=7).grid(row=r_, column=c_ * 2 + 1, sticky="ew", pady=px(3))

        eco_card = GlassCard(self._form_section(inner, "经济性输入"), text="经济性输入", icon_name="doc", hint="留空不计入", padding=(16, 12))
        eco_card.pack(fill="x", pady=(0, px(12)))
        eco = eco_card.body
        eco.columnconfigure(0, weight=1)
        eco.columnconfigure(1, weight=1)
        b1, r1, _ = _fieldbox(eco, "零件体积")
        b1.grid(row=0, column=0, sticky="ew", padx=(0, px(10)), pady=(0, px(10)))
        self.eco_vol = PlaceholderEntry(r1, width=7, placeholder="留空")
        self.eco_vol.pack(side="left")
        self.eco_unit = tk.StringVar(value="cm3")
        ttk.Combobox(r1, textvariable=self.eco_unit, values=VOLUME_UNITS,
                     state="readonly", width=5).pack(side="left", padx=(px(4), 0))
        b2, r2, _ = _fieldbox(eco, "零件质量")
        b2.grid(row=0, column=1, sticky="ew", padx=(px(10), 0), pady=(0, px(10)))
        self.eco_mass = PlaceholderEntry(r2, width=7, placeholder="留空")
        self.eco_mass.pack(side="left")
        tk.Label(r2, text="kg", bg=SURFACE, fg=HINT, font=F_HINT).pack(side="left", padx=(px(4), 0))
        b3, r3, _ = _fieldbox(eco, "毛坯利用率")
        b3.grid(row=1, column=0, sticky="ew", padx=(0, px(10)), pady=(0, px(10)))
        self.eco_util = PlaceholderEntry(r3, width=7, placeholder="留空")
        self.eco_util.pack(side="left")
        tk.Label(r3, text="%", bg=SURFACE, fg=HINT, font=F_HINT).pack(side="left", padx=(px(4), 0))
        _hint(eco, "单件材料成本 = 体积 × 密度 × 单价 ÷ 利用率（推荐时自动计算）", wrap=172).grid(
            row=1, column=1, sticky="new", padx=(px(10), 0), pady=(0, px(10)))
        ttk.Label(eco, text="工序成本（元/件）", style="Card.TLabel").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(px(2), 0))
        costf = tk.Frame(eco, bg=SURFACE)
        costf.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(px(4), 0))
        self.eco_costs = {}
        for key, label in ECONOMY_PROCESS_FIELDS:
            short = label.replace("成本", "")
            tk.Label(costf, text=short, bg=SURFACE, fg=TEXT, font=F_LABEL).pack(side="left", padx=(0, px(4)))
            e = PlaceholderEntry(costf, width=6, placeholder="留空")
            e.pack(side="left", padx=(0, px(12)))
            self.eco_costs[key] = e

        sf_card = GlassCard(self._form_section(inner, "强度校核"), text="强度校核", icon_name="check",
                            hint="选中材料后计算；推荐时按所选模式校核", padding=(16, 12))
        sf_card.pack(fill="x")
        sf = sf_card.body
        sf.columnconfigure(0, weight=1)
        sf.columnconfigure(1, weight=1)
        sf.columnconfigure(2, weight=1)
        ttk.Label(sf, text="校核类型", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.check_type = tk.StringVar(value="轴扭转")
        self.check_type_seg = Segmented(sf, ["轴扭转", "螺栓拉伸", "梁弯曲"], self.check_type, bg=SURFACE)
        self.check_type_seg.grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(3), px(10)))

        b1, r1, self._sf_load_lab = _fieldbox(sf, "扭矩 (N·m)", required=True)
        b1.grid(row=2, column=0, sticky="ew", padx=(0, px(8)), pady=(0, px(4)))
        self.sf_load = PlaceholderEntry(r1, width=8)
        self.sf_load.insert(0, "1000")
        self.sf_load.pack(side="left", fill="x", expand=True)
        b2, r2, self._sf_dim_lab = _fieldbox(sf, "直径 (mm)", required=True)
        b2.grid(row=2, column=1, sticky="ew", padx=(px(4), px(8)), pady=(0, px(4)))
        self.sf_dim = PlaceholderEntry(r2, width=8)
        self.sf_dim.insert(0, "20")
        self.sf_dim.pack(side="left", fill="x", expand=True)
        b3, r3, _ = _fieldbox(sf, "安全系数", required=True)
        b3.grid(row=2, column=2, sticky="ew", padx=(px(4), 0), pady=(0, px(4)))
        self.sf_req = PlaceholderEntry(r3, width=8)
        self.sf_req.insert(0, "1.5")
        self.sf_req.pack(side="left", fill="x", expand=True)

        fm = tk.Frame(sf, bg=SURFACE)
        fm.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(px(6), px(4)))
        ttk.Label(fm, text="校核模式", style="Card.TLabel").pack(side="left")
        self.check_mode = tk.StringVar(value="强制校核")
        ttk.Combobox(fm, textvariable=self.check_mode, values=["普通初选", "参考校核", "强制校核"],
                     state="readonly", width=9).pack(side="left", padx=(px(6), px(16)))
        ttk.Label(fm, text="梁截面", style="Card.TLabel").pack(side="left")
        self.beam_section = tk.StringVar(value="矩形")
        self.beam_section_cb = ttk.Combobox(fm, textvariable=self.beam_section,
                                            values=["矩形", "圆形", "空心圆", "自定义"], state="disabled", width=9)
        self.beam_section_cb.pack(side="left", padx=(px(6), 0))

        b1, r1, self.sf_sec1_label = _fieldbox(sf, "截面宽 b mm")
        b1.grid(row=4, column=0, columnspan=2, sticky="ew", padx=(0, px(8)), pady=(0, px(4)))
        self.sf_sec1 = PlaceholderEntry(r1, width=8)
        self.sf_sec1.insert(0, "20")
        self.sf_sec1.pack(side="left", fill="x", expand=True)
        self.sf_sec1.configure(state="disabled")
        b2, r2, self.sf_sec2_label = _fieldbox(sf, "截面高 h mm")
        b2.grid(row=4, column=2, sticky="ew", padx=(px(4), 0), pady=(0, px(4)))
        self.sf_sec2 = PlaceholderEntry(r2, width=8)
        self.sf_sec2.insert(0, "30")
        self.sf_sec2.pack(side="left", fill="x", expand=True)
        self.sf_sec2.configure(state="disabled")

        self.do_check = tk.BooleanVar(value=False)
        ttk.Checkbutton(sf, text="推荐时校核强度", variable=self.do_check).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(px(8), 0))
        MacButton(sf, text="计算校核", kind="secondary", size="sm", icon_name="chart",
                  command=self.strength_check, bg=SURFACE).grid(row=5, column=2, sticky="e", pady=(px(8), 0))
        _hint(sf, "勾选=按上方模式校核；不勾选=普通初选。强制模式下不合格/仅估算不进入推荐，缺数据进入待核实。").grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(px(4), 0))

        self.part.trace_add("write", lambda *_: self._part_changed())
        self.temp.trace_add("write", lambda *_: self._toggle())
        self.check_type.trace_add("write", lambda *_: self._toggle_strength_fields())
        self.beam_section.trace_add("write", lambda *_: self._toggle_strength_fields())
        self._toggle_strength_fields()

    def _form_section(self, parent, title):
        section = tk.Frame(parent, bg=BG)
        section.pack(fill="x", pady=(0, px(9)))
        body = tk.Frame(section, bg=BG)

        def toggle():
            if body.winfo_manager():
                body.pack_forget()
                button.configure(text=f"＋  {title}")
            else:
                body.pack(fill="x", pady=(px(6), 0))
                button.configure(text=f"−  {title}")

        button = MacButton(section, text=f"＋  {title}", kind="secondary", size="sm",
                           command=toggle, bg=BG)
        button.pack(anchor="w")
        return body

    def _chip_flow(self, parent, items, varmap):
        chips = [Chip(parent, text, varmap[text], bg=GLASS_BODY) for text in items]
        gap = px(6)

        def layout(event):
            left = top = 0
            height = chips[0].winfo_reqheight() + gap
            for chip in chips:
                width = chip.winfo_reqwidth()
                if left and left + width > event.width:
                    top += height
                    left = 0
                chip.place(x=left, y=top)
                left += width + gap
            parent.configure(height=top + height)

        parent.configure(height=px(30))
        parent.bind("<Configure>", layout)

    def _part_changed(self):
        self._toggle()
        if self.results:
            self.status.configure(text="零件样式已变更，当前仍显示上一次推荐结果，请重新点击「开始推荐」。", foreground=WARN)

    def _toggle(self):
        self.custom_part.configure(state="normal" if self.part.get() == "自定义…" else "disabled")
        self.custom_temp.configure(state="normal" if self.temp.get() == "自定义…" else "disabled")

    def _toggle_strength_fields(self):
        if not hasattr(self, "beam_section_cb"):
            return
        is_beam = self.check_type.get() == "梁弯曲"
        sec = self.beam_section.get()
        labels = {"矩形": ("截面宽 b mm", "截面高 h mm", True),
                  "圆形": ("直径 d mm", "（不需要）", False),
                  "空心圆": ("外径 D mm", "内径 d mm", True),
                  "自定义": ("抗弯模量 W mm3", "（不需要）", False)}
        lab1, lab2, use_second = labels.get(sec, labels["矩形"])
        self.beam_section_cb.configure(state="readonly" if is_beam else "disabled")
        self.sf_sec1_label.set(lab1)
        self.sf_sec2_label.set(lab2)
        self.sf_sec1.configure(state="normal" if is_beam else "disabled")
        self.sf_sec2.configure(state="normal" if (is_beam and use_second) else "disabled")
        t = self.check_type.get()
        self._sf_load_lab.set({"轴扭转": "扭矩 (N·m)", "螺栓拉伸": "轴向拉力 (N)"}.get(t, "载荷 (N)"))
        self._sf_dim_lab.set({"轴扭转": "直径 (mm)", "螺栓拉伸": "直径 (mm)"}.get(t, "跨度 (mm)"))

    # ───────────────────── 材料选型页：结果区 ─────────────────────

    def _build_results(self):
        p = self.results_frame
        p.columnconfigure(0, weight=1)
        p.rowconfigure(3, weight=1)
        toolbar = GlassCard(p, level="toolbar", padding=(12, 6), shadow=True)
        toolbar.grid(row=0, column=0, sticky="ew")
        head = toolbar.body
        title = tk.Frame(head, bg=GLASS_BODY)
        title.pack(fill="x")
        ttk.Label(title, text="推荐结果", font=F_RESULTS, foreground=TEXT, background=GLASS_BODY).pack(side="left")
        self.kpi = tk.Frame(title, bg=GLASS_BODY)
        self.kpi.pack(side="left", padx=(px(10), 0))
        self.busybox = tk.Frame(title, bg=GLASS_BODY)
        self.busybox.pack(side="right")
        self.expand_btn = MacButton(head, text="展开全部", kind="ghost", size="sm",
                                    command=self.toggle_expand, state="disabled", bg=GLASS_BODY)
        self.expand_btn.pack(side="right", pady=(px(2), 0))
        self.status = ttk.Label(head, text="请选择条件后开始推荐。", font=F_HINT,
                                foreground=HINT, background=GLASS_BODY, anchor="w")
        self.status.pack(side="left", fill="x", expand=True)

        self.summary_card = GlassCard(p, level="hero", padding=(14, 7), shadow=True)
        self.summary_card.grid(row=1, column=0, sticky="ew", pady=(px(8), 0))
        summary = self.summary_card.body
        self.summary_name = tk.Label(summary, bg=GLASS_BODY, fg=TEXT, font=F_TITLE, anchor="w", justify="left")
        self.summary_name.pack(fill="x")
        self.summary_scores = tk.Label(summary, bg=GLASS_BODY, fg=ACCENT_DEEP, font=F_NUM_B, anchor="w")
        self.summary_scores.pack(fill="x", pady=(px(3), 0))
        self.summary_values = tk.Label(summary, bg=GLASS_BODY, fg=TEXT, font=F_HINT, anchor="w", justify="left")
        self.summary_values.pack(fill="x", pady=(px(5), 0))
        self.summary_reason = tk.Label(summary, bg=GLASS_BODY, fg=MUTED, font=F_HINT, anchor="w", justify="left")
        self.summary_reason.pack(fill="x")

        def wrap_summary(event):
            for label in (self.summary_name, self.summary_scores, self.summary_values, self.summary_reason):
                label.configure(wraplength=max(px(160), event.width))

        summary.bind("<Configure>", wrap_summary)
        self.summary_card.grid_remove()

        self.chart_card = GlassCard(p, variant="plain", level="data", padding=(14, 10), radius=R_INNER)
        self.chart_card.grid(row=3, column=0, sticky="new", pady=(px(8), 0))
        chart_body = self.chart_card.body
        chart_body.columnconfigure(0, weight=1)
        chart_body.rowconfigure(1, weight=1)
        chart_header = tk.Frame(chart_body, bg=SURFACE)
        chart_header.grid(row=0, column=0, sticky="ew", pady=(0, px(5)))
        tk.Label(chart_header, text="候选材料性能对比", font=F_HEAD, fg=TEXT, bg=SURFACE).pack(side="left")
        self.chart_metric = tk.StringVar(value="决策分")
        picker = ttk.Combobox(chart_header, textvariable=self.chart_metric, state="readonly", width=10,
                              values=("决策分", *self.CHART_METRICS))
        picker.pack(side="right")
        picker.bind("<<ComboboxSelected>>", lambda _event: self._render_chart())
        chart_area = tk.Frame(chart_body, bg=SURFACE)
        chart_area.grid(row=1, column=0, sticky="nsew")
        chart_area.rowconfigure(0, weight=1)
        chart_area.columnconfigure(0, weight=1)
        viewport = tk.Canvas(chart_area, bg=SURFACE, highlightthickness=0, height=px(18))
        self.chart_viewport = viewport
        viewport.grid(row=0, column=0, sticky="nsew")
        chart_scroll = ttk.Scrollbar(chart_area, orient="vertical", command=viewport.yview)
        chart_scroll.grid(row=0, column=1, sticky="ns")
        viewport.configure(yscrollcommand=lambda first, last: self._sync_scroll(chart_scroll, first, last))
        self.chart = ScoreChart(viewport)
        chart_window = viewport.create_window(0, 0, window=self.chart, anchor="nw")
        viewport.bind("<Configure>", lambda event: viewport.itemconfigure(chart_window, width=event.width))
        self.chart.bind("<Configure>", lambda _event: viewport.configure(scrollregion=viewport.bbox("all")), add="+")
        self.chart.bind("<MouseWheel>", lambda event: viewport.yview_scroll(-int(event.delta / 120), "units"))
        preview = tk.Frame(chart_body, bg=SURFACE_2, width=px(235))
        preview.pack_propagate(False)
        preview.grid(row=0, rowspan=2, column=1, sticky="nsew", padx=(px(16), 0))
        self.selection_preview = tk.Label(preview, bg=SURFACE_2, fg=TEXT, font=F_HINT, justify="left",
                                         anchor="nw", wraplength=px(209), padx=px(12), pady=px(9))
        self.selection_preview.pack(fill="both", expand=True)
        preview.grid_remove()

        def fit_preview(event):
            if event.width >= px(610):
                preview.grid()
            else:
                preview.grid_remove()

        chart_body.bind("<Configure>", fit_preview)
        self.chart_card.grid_remove()

        tcard = GlassCard(p, variant="plain", level="data", padding=(10, 8), radius=R_CARD)
        tcard.grid(row=2, column=0, sticky="ew", pady=(px(8), 0))
        frame = tcard.body
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=("rank", "material", "grade", "score", "complete", "rank_score",
                                                 "decision", "confidence", "check", "cost", "reason"),
                                 show="headings", height=1)
        for k, t, wdt, stretch, anchor in [("rank", "排名", 42, False, "center"),
                                           ("material", "材料/牌号", 170, False, "w"),
                                           ("grade", "等级", 38, False, "center"),
                                           ("score", "匹配分", 64, False, "center"),
                                           ("complete", "完整度", 56, False, "center"),
                                           ("rank_score", "综合分", 72, False, "center"),
                                           ("decision", "决策分", 92, False, "center"),
                                           ("confidence", "数据质量", 64, False, "center"),
                                           ("check", "强度校核", 88, False, "center"),
                                           ("cost", "单件材料成本", 84, False, "center"),
                                           ("reason", "推荐理由", 200, True, "w")]:
            self.tree.heading(k, text=t, command=lambda column=k: self._sort_candidates(column))
            self.tree.column(k, width=px(wdt), stretch=stretch, anchor=anchor)
        self.tree.tag_configure("hover", background=ACCENT_SOFT)
        self.tree.tag_configure("first", background=SURFACE_2)
        self.tree.tag_configure("odd", background=STRIPE)
        self.tree.tag_configure("even", background=SURFACE)
        self.tree.tag_configure("flash", background="#e8f1fd")
        for g, color in GRADE_COLORS.items():
            self.tree.tag_configure(f"grade_{g}", foreground=color)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vbar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        vbar.grid(row=0, column=1, sticky="ns")
        hbar = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        hbar.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=lambda first, last: self._sync_scroll(vbar, first, last),
                            xscrollcommand=lambda first, last: self._sync_scroll(hbar, first, last))
        self.tree.bind("<Double-1>", lambda e: self.detail())
        self.tree.bind("<Return>", lambda _event: self.detail())
        self.tree.bind("<Motion>", lambda event: self._hover_candidate(self.tree.identify_row(event.y)))
        self.tree.bind("<Leave>", lambda _event: self._hover_candidate(""))
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._render_selection_preview())
        self.tree.bind("<MouseWheel>", lambda e: self.tree.yview_scroll(int(-e.delta / 120), "units"))

        def fit_tree(_e=None):
            avail = self.tree.winfo_width()
            if avail <= 1:
                return
            fixed = sum(self.tree.column(k, "width") for k in ("rank", "material", "grade", "score", "complete",
                                                               "rank_score", "decision", "confidence", "check", "cost"))
            self.tree.column("reason", width=max(px(120), avail - fixed - px(2)))

        self.tree.bind("<Configure>", fit_tree)

        self.empty = tk.Frame(frame, bg=SURFACE)
        eic = tk.Canvas(self.empty, width=px(30), height=px(30), bg=SURFACE, highlightthickness=0)
        if _PIL_OK:
            gi = timage(eic, "chart", px(28), BORDER_STRONG)
            eic.create_image(0, 0, image=gi, anchor="nw")
        eic.pack()
        tk.Label(self.empty, text="选择条件后点击「开始推荐」", bg=SURFACE, fg=MUTED,
                 font=(FONT, 12)).pack(pady=(px(10), 0))
        tk.Label(self.empty, text="支持强度校核、经济性估算与多目标推荐", bg=SURFACE, fg=HINT,
                 font=F_HINT).pack()
        self.empty.grid(row=2, column=0, sticky="ew", pady=px(12))

        actions = GlassCard(p, level="toolbar", padding=(10, 6), shadow=True)
        self._result_fixed_cards = (toolbar, self.summary_card, actions)
        actions.grid(row=4, column=0, sticky="ew", pady=(px(8), 0))
        bar1 = tk.Frame(actions.body, bg=GLASS_BODY)
        bar1.pack(fill="x", pady=(0, px(4)))
        MacButton(bar1, text="导出 CSV", kind="ghost", size="sm", command=self.export_csv, bg=GLASS_BODY).pack(side="right")
        MacButton(bar1, text="导出 HTML", kind="ghost", size="sm", command=self.export_html,
                  bg=GLASS_BODY).pack(side="right", padx=(0, px(6)))
        self.recommend_btn = MacButton(bar1, text="开始推荐", kind="primary", size="sm", icon_name="chart",
                                       command=self.recommend, bg=GLASS_BODY)
        self.recommend_btn.pack(side="left")

        bar2 = tk.Frame(actions.body, bg=GLASS_BODY)
        bar2.pack(fill="x")
        commands = (("查看详情", self.detail), ("加入对比", self.add_compare),
                    ("查看对比", self.show_compare), ("待核实", self.show_pending),
                    ("淘汰材料", self.show_rejected), ("经济性评价", self.show_economics),
                    ("多目标推荐", self.show_multi_objective))
        buttons = [MacButton(bar2, text=label, kind="secondary", size="sm", command=command, bg=GLASS_BODY)
                   for label, command in commands]
        menu = tk.Menu(bar2, tearoff=False)
        more = MacButton(bar2, text="更多操作 ▾", kind="secondary", size="sm", bg=GLASS_BODY,
                         command=lambda: menu.tk_popup(more.winfo_rootx(), more.winfo_rooty() + more.winfo_height()))
        for label, command in commands[2:]:
            menu.add_command(label=label, command=command)

        def wrap_actions(event):
            compact = sum(button.winfo_reqwidth() + px(5) for button in buttons) > event.width
            visible = [*buttons[:2], more] if compact else buttons
            for button in (*buttons, more):
                if button not in visible:
                    button.grid_remove()
            for column, button in enumerate(visible):
                button.grid(row=0, column=column, sticky="w", padx=(0, px(5)), pady=px(1))

        bar2.bind("<Configure>", wrap_actions)
        for card in (*self._result_fixed_cards, p):
            card.bind("<Configure>", lambda _event: self.after_idle(self._fit_candidate_rows), add="+")

    CHART_METRICS = {
        "抗拉强度": ("tensile_strength_mpa", " MPa"),
        "屈服强度": ("yield_strength_mpa", " MPa"),
        "弹性模量": ("elastic_modulus_gpa", " GPa"),
        "密度": ("density_g_cm3", " g/cm³"),
        "硬度": ("hardness_hb", " HB"),
    }

    @staticmethod
    def _sync_scroll(bar, first, last):
        bar.set(first, last)
        if float(first) > 0 or float(last) < 1:
            if not bar.winfo_manager():
                bar.grid()
        elif bar.winfo_manager():
            bar.grid_remove()

    def _sort_candidates(self, column):
        reverse = getattr(self, "_candidate_sort", None) == (column, False)
        self._candidate_sort = (column, reverse)

        def key(iid):
            if column == "rank" and iid.isdigit():
                return (0, int(iid))
            value = self.tree.set(iid, column)
            match = re.match(r"^[+-]?\d+(?:\.\d+)?", value)
            return (0, float(match[0])) if match else (1, value.casefold())

        for index, iid in enumerate(sorted(self.tree.get_children(), key=key, reverse=reverse)):
            self.tree.move(iid, "", index)

    def _hover_candidate(self, iid):
        previous = getattr(self, "_hovered_candidate", "")
        if iid == previous:
            return
        if previous and self.tree.exists(previous):
            self.tree.item(previous, tags=[tag for tag in self.tree.item(previous, "tags") if tag != "hover"])
        self._hovered_candidate = iid
        if iid and iid in self._row_tags:
            self.tree.item(iid, tags=(*self.tree.item(iid, "tags"), "hover"))

    def _render_chart(self):
        metric, unit = self.CHART_METRICS.get(self.chart_metric.get(), (None, "/100"))
        items = []
        for rank, result in enumerate(self.results[:TOP_DISPLAY], 1):
            value = ((result.get("resolved_values") or {}).get(metric) if metric
                     else result.get("decision_score", result["rank_score"]))
            items.append((rank, result["material"]["name"], value))
        self.chart.set_items(items, unit)

    def _render_summary(self, result):
        material = result["material"]
        grade = (result.get("recommendation_grade") or {}).get("grade") or "—"
        self.summary_name.configure(text=f"首推 · {material['name']} / {material.get('grade') or '牌号未记录'}")
        self.summary_scores.configure(text=f"综合 {result['rank_score']}/100   匹配 {result['score']}/100   等级 {grade}")
        values = result.get("resolved_values") or {}
        metrics = [f"{label} {values[key]:g}{unit}" for label, (key, unit) in self.CHART_METRICS.items()
                   if values.get(key) is not None]
        self.summary_values.configure(text="   ·   ".join(metrics[:3]) or "关键性能数据待核实")
        reason = explain(result, self.req)
        advantage = re.search(r"主要优势为[^。]+", reason)
        self.summary_reason.configure(text=advantage[0] if advantage else reason.split("。", 1)[0])
        self.summary_card.grid()

    def _render_selection_preview(self):
        if not self.results:
            return
        result = self._current() or self.results[0]
        material = result["material"]
        grade = (result.get("recommendation_grade") or {}).get("grade") or "—"
        check = strength_check_display(result.get("strength_check") or {})
        reason = explain(result, self.req)
        conclusions = reason.split("。", 2)
        lines = [
            f"{material['name']} / {material.get('grade') or '牌号未记录'}",
            f"推荐等级 {grade}   ·   完整度 {result['completeness']}%",
            "",
            f"强度校核 · {check}",
            "",
            conclusions[min(1, len(conclusions) - 1)].strip(),
        ]
        self.selection_preview.configure(text="\n".join(lines))

    # ───────────────────── 材料数据库页 ─────────────────────

    def _build_db(self):
        t = self.pg_db
        t.columnconfigure(0, weight=1)
        t.rowconfigure(1, weight=1)
        top = GlassCard(t, variant="plain", padding=(12, 10), radius=R_INNER)
        top.grid(row=0, column=0, sticky="ew", padx=px(14), pady=(px(2), px(10)))
        tb = top.body
        row = tk.Frame(tb, bg=SURFACE)
        row.pack(fill="x")
        ico = tk.Canvas(row, width=px(18), height=px(18), bg=SURFACE, highlightthickness=0)
        ico.pack(side="left", padx=(px(4), px(8)))
        if _PIL_OK:
            gi = timage(ico, "search", px(16), MUTED)
            ico.create_image(0, 0, image=gi, anchor="nw")
        self.db_entry = PlaceholderEntry(row, width=28, placeholder="搜索材料名称或牌号，回车刷新")
        self.db_entry.pack(side="left", fill="x", expand=True)
        self.db_entry.bind("<Return>", lambda _e: self._refresh())
        self.db_count = tk.Label(row, text="", bg=SURFACE, fg=HINT, font=F_HINT)
        self.db_count.pack(side="left", padx=px(12))
        MacButton(row, text="刷新", kind="ghost", size="sm", command=self._refresh, bg=SURFACE).pack(side="left")
        MacButton(row, text="查看详情", kind="secondary", size="sm", command=self._db_detail,
                  bg=SURFACE).pack(side="left", padx=(px(6), 0))
        card = GlassCard(t, variant="plain", padding=(10, 8), radius=R_CARD)
        card.grid(row=1, column=0, sticky="nsew", padx=px(14), pady=(0, px(12)))
        frame = card.body
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.dbtree = ttk.Treeview(frame, columns=("id", "name", "grade", "tensile", "modulus", "density",
                                                   "hardness", "temp", "source"), show="headings")
        for k, tt, wdt, stretch in [("id", "ID", 45, False), ("name", "材料", 160, True),
                                    ("grade", "牌号", 100, False), ("tensile", "抗拉强度(MPa)", 118, False),
                                    ("modulus", "弹性模量(GPa)", 118, False), ("density", "密度(g/cm3)", 100, False),
                                    ("hardness", "硬度", 105, False), ("temp", "最高温度(℃)", 102, False),
                                    ("source", "数据来源", 260, True)]:
            self.dbtree.heading(k, text=tt)
            self.dbtree.column(k, width=px(wdt), stretch=stretch, minwidth=px(60),
                               anchor="w" if k in ("name", "grade", "source") else "center")
        self.dbtree.tag_configure("odd", background=STRIPE)
        self.dbtree.tag_configure("even", background=SURFACE)
        self.dbtree.grid(row=0, column=0, sticky="nsew")
        bar2 = ttk.Scrollbar(frame, orient="vertical", command=self.dbtree.yview)
        bar2.grid(row=0, column=1, sticky="ns")
        self.dbtree.configure(yscrollcommand=bar2.set)
        self.dbtree.bind("<MouseWheel>", lambda e: self.dbtree.yview_scroll(int(-e.delta / 120), "units"))

        def fit_db(_e=None):
            avail = self.dbtree.winfo_width()
            if avail <= 1:
                return
            fixed = sum(self.dbtree.column(k, "width") for k in ("id", "grade", "tensile", "modulus",
                                                                 "density", "hardness", "temp"))
            extra = avail - fixed - px(2)
            name_w = min(px(160), max(px(110), extra // 3))
            self.dbtree.column("name", width=name_w)
            self.dbtree.column("source", width=max(px(130), extra - name_w))

        self.dbtree.bind("<Configure>", fit_db)
        self._refresh()

    def _refresh(self):
        self.dbtree.delete(*self.dbtree.get_children())
        q = (self.db_entry.value() if hasattr(self, "db_entry") else "").lower()
        total = 0
        shown = 0
        for idx, m in enumerate(get_materials(str(DB)), 1):
            total += 1
            if q and q not in f"{m['name']} {m.get('grade') or ''}".lower():
                continue
            shown += 1
            values = (
                m['id'], m['name'], m.get('grade') or "暂无数据",
                _fmt_param(m.get('tensile_strength_mpa'), missing="…"),
                _fmt_param(m.get('elastic_modulus_gpa'), missing="…"),
                _fmt_param(m.get('density_g_cm3'), missing="…"),
                _fmt_param(m.get('hardness'), missing="…"),
                _fmt_param(m.get('temperature_max_c'), missing="…"),
                m.get('source') or "暂无数据",
            )
            self.dbtree.insert("", "end", iid=str(m['id']), tags=("odd" if idx % 2 else "even",), values=values)
        self.db_count.configure(text=f"共 {total} 条 · 筛选出 {shown} 条")

    def _db_detail(self):
        s = self.dbtree.selection()
        if not s:
            return
        m = next((x for x in get_materials(str(DB)) if str(x['id']) == s[0]), None)
        if not m:
            return
        lines = [f"材料：{m['name']}", f"牌号：{m.get('grade') or '暂无数据'}",
                 f"类别：{m.get('category') or '暂无数据'}", "", "关键性能参数："]
        for key, label, unit in PARAM_SPECS:
            lines.append(f"{label}：{_fmt_param(m.get(key), unit)}")
        lines += ["", f"热处理：{m.get('heat_treatment') or '暂无数据'}",
                  f"典型用途：{m.get('typical_uses') or '暂无数据'}",
                  f"来源：{m.get('source') or '暂无数据'}"]
        self._text_window("材料详情", "\n".join(lines))

    # ───────────────────── 历史记录页 ─────────────────────

    def _build_hist(self):
        t = self.pg_hist
        t.columnconfigure(0, weight=1)
        t.rowconfigure(1, weight=1)
        top = GlassCard(t, variant="plain", padding=(12, 10), radius=R_INNER)
        top.grid(row=0, column=0, sticky="ew", padx=px(14), pady=(px(2), px(10)))
        tb = top.body
        row = tk.Frame(tb, bg=SURFACE)
        row.pack(fill="x")
        ico = tk.Canvas(row, width=px(18), height=px(18), bg=SURFACE, highlightthickness=0)
        ico.pack(side="left", padx=(px(4), px(8)))
        if _PIL_OK:
            gi = timage(ico, "clock", px(16), MUTED)
            ico.create_image(0, 0, image=gi, anchor="nw")
        tk.Label(row, text="选型历史", bg=SURFACE, fg=TEXT, font=(FONT, 12, "bold")).pack(side="left")
        self.hist_count = tk.Label(row, text="", bg=SURFACE, fg=HINT, font=F_HINT)
        self.hist_count.pack(side="left", padx=px(12))
        tk.Frame(row, bg=SURFACE, width=px(8)).pack(side="left", fill="x", expand=True)
        MacButton(row, text="清空", kind="ghost", size="sm", command=self._clear_history,
                  bg=SURFACE).pack(side="left")
        MacButton(row, text="查看详情", kind="secondary", size="sm", command=self._hist_detail,
                  bg=SURFACE).pack(side="left", padx=(px(6), 0))
        card = GlassCard(t, variant="plain", padding=(10, 8), radius=R_CARD)
        card.grid(row=1, column=0, sticky="nsew", padx=px(14), pady=(0, px(12)))
        frame = card.body
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        cols = (("time", "时间", 150, False), ("part", "零件样式", 120, False),
                ("temp", "工作温度", 96, False), ("profile", "规则包", 110, False),
                ("ranked", "满足", 60, False), ("pending", "待核实", 66, False),
                ("rejected", "淘汰", 60, False), ("top", "推荐前 3 名", 320, True))
        self.histtree = ttk.Treeview(frame, columns=[c[0] for c in cols], show="headings")
        for k, tt, wdt, stretch in cols:
            self.histtree.heading(k, text=tt)
            self.histtree.column(k, width=px(wdt), stretch=stretch, minwidth=px(48),
                                 anchor="w" if k in ("part", "top") else "center")
        self.histtree.tag_configure("odd", background=STRIPE)
        self.histtree.tag_configure("even", background=SURFACE)
        self.histtree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.histtree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.histtree.configure(yscrollcommand=bar.set)
        self.histtree.bind("<MouseWheel>", lambda e: self.histtree.yview_scroll(int(-e.delta / 120), "units"))
        self.histtree.bind("<Double-1>", lambda _e: self._hist_detail())
        self.histtree.bind("<Return>", lambda _e: self._hist_detail())
        self._refresh_hist()

    def _record_history(self, req, profile, ranked, pending, rejected):
        top = []
        for x in ranked[:3]:
            m = x.get("material") or {}
            g = x.get("recommendation_grade") or {}
            score = x.get("decision_score", x.get("rank_score"))
            try:
                score = round(float(score), 1)
            except (TypeError, ValueError):
                score = "-"
            gl = f"[{g['grade']}]" if g.get("grade") else ""
            top.append(f"{m.get('name', '?')}{gl} {score}")
        temp = req.get("temperature")
        entry = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "part": req.get("part_type") or "未指定",
            "temp": f"{temp} ℃" if temp is not None else "未指定",
            "profile": profile.get("name", "通用零件"),
            "ranked": len(ranked),
            "pending": len(pending),
            "rejected": len(rejected),
            "top": " · ".join(top) if top else "—",
            "req": req,
            "rows": ranked,
        }
        self._history.insert(0, entry)
        del self._history[50:]
        self._refresh_hist()

    def _refresh_hist(self):
        tree = getattr(self, "histtree", None)
        if tree is None:
            return
        for iid in tree.get_children():
            tree.delete(iid)
        for idx, h in enumerate(getattr(self, "_history", [])):
            tree.insert("", "end", iid=str(idx), tags=("odd" if idx % 2 else "even",),
                        values=(h["time"], h["part"], h["temp"], h["profile"],
                                h["ranked"], h["pending"], h["rejected"], h["top"]))
        cnt = getattr(self, "hist_count", None)
        if cnt is not None:
            cnt.configure(text=f"共 {len(getattr(self, '_history', []))} 条（最多保留 50 条）")

    def _clear_history(self):
        if not getattr(self, "_history", None):
            return
        if not self._confirm("清空历史记录", "确定清空本次会话的全部选型历史吗？"):
            return
        self._history = []
        self._refresh_hist()
        self._toast("历史记录已清空", "info")

    def _hist_detail(self):
        sel = self.histtree.selection() if hasattr(self, "histtree") else ()
        if not sel:
            return
        try:
            h = self._history[int(sel[0])]
        except (IndexError, ValueError):
            return
        req = h.get("req") or {}
        lines = [
            f"时间：{h['time']}",
            f"零件样式：{h['part']}",
            f"工作温度：{h['temp']}",
            f"规则包：{h['profile']}",
            f"结果统计：满足 {h['ranked']} 种 / 待核实 {h['pending']} 种 / 淘汰 {h['rejected']} 种",
            "",
            "推荐前 3 名：",
        ]
        for x in h.get("rows", [])[:3]:
            m = x.get("material") or {}
            g = x.get("recommendation_grade") or {}
            score = x.get("decision_score", x.get("rank_score"))
            lines.append(f"· {m.get('name', '?')} / {m.get('grade') or '牌号未记录'}  "
                         f"决策分 {score}  等级 {g.get('grade') or '—'} {g.get('label') or ''}")
        lines += ["", "选型条件："]
        for key, label in (("loads", "载荷类型"), ("processes", "制造方式"), ("must_have", "硬性条件")):
            v = req.get(key) or []
            lines.append(f"{label}：{'、'.join(v) if v else '未指定'}")
        weights = req.get("weights") or {}
        if weights:
            lines.append("性能档位：" + "；".join(f"{METRIC_NAMES.get(k, k)}={v}" for k, v in weights.items()))
        self._text_window("历史记录详情", "\n".join(lines), "640x560", icon_name="clock")

    # ───────────────────── 关于页 ─────────────────────

    def _show_changelog(self):
        self._text_window("版本更新说明", APP_CHANGELOG, "620x430", icon_name="info",
                          subtitle=f"{APP_DISPLAY_NAME} · {APP_STATUS}")

    def _build_about(self):
        backdrop = "#EDF3F9"
        paper = "#FFFFFF"
        brand = "#DFECFA"
        page = self.pg_about
        page.columnconfigure(0, weight=1)
        page.rowconfigure(0, weight=1)
        viewport = tk.Canvas(page, bg=backdrop, highlightthickness=0, bd=0)
        viewport.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(page, orient="vertical", command=viewport.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        viewport.configure(yscrollcommand=scrollbar.set)
        t = tk.Frame(viewport, bg=backdrop)
        content = viewport.create_window(0, 0, window=t, anchor="nw")
        def sync_scroll(_event=None):
            viewport.configure(scrollregion=(0, 0, viewport.winfo_width(),
                                              max(t.winfo_height(), viewport.winfo_height())))

        def resize_viewport(event):
            viewport.itemconfigure(content, width=event.width)
            sync_scroll()

        t.bind("<Configure>", sync_scroll)
        viewport.bind("<Configure>", resize_viewport)
        t.columnconfigure(0, weight=1)
        t.columnconfigure(1, weight=0)
        t.columnconfigure(2, weight=1)
        t.rowconfigure(0, minsize=px(20))
        t.rowconfigure(6, minsize=px(16))
        self._about_col_w = px(920)
        self._about_feat_cols = 4
        t.columnconfigure(1, minsize=self._about_col_w)

        def section_header(parent, icon_name, title, hint="", action=None):
            surface = parent.cget("background")
            row = tk.Frame(parent, bg=surface)
            tk.Label(row, image=timage(row, icon_name, px(16), ACCENT), bg=surface,
                     bd=0, highlightthickness=0).pack(side="left")
            tk.Label(row, text=title, bg=surface, fg=TEXT, font=F_SECTION).pack(
                side="left", padx=(px(6), 0))
            if hint:
                tk.Label(row, text=hint, bg=surface, fg=MUTED, font=F_HINT).pack(
                    side="left", padx=(px(8), 0))
            if action is not None:
                action(row)
            return row

        # ── 品牌展示区：新应用图标 + 名称 + 版本 + 定位 ──
        hero = GlassCard(t, variant="plain", padding=(24, 18), radius=R_CARD + 4,
                         local_surface=brand, top_inset=18)
        hero.grid(row=1, column=1, sticky="ew", pady=(0, px(12)))
        hb = hero.body
        hb.columnconfigure(1, weight=1)
        ph = app_icon_photo(hb, px(72)) or timage(hb, "crosshair", px(72), ACCENT)
        tk.Label(hb, image=ph, bg=brand, bd=0, highlightthickness=0).grid(
            row=0, column=0, rowspan=2, padx=(0, px(16)))
        nam = tk.Frame(hb, bg=brand)
        nam.grid(row=0, column=1, sticky="sw")
        tk.Label(nam, text=APP_NAME, bg=brand, fg=TEXT, font=(FONT, 23, "bold"), padx=0).pack(side="left")
        Pill(nam, text=APP_VERSION, fg=ON_ACCENT, bg=ACCENT_DEEP, border="", bg_frame=brand,
             h=23, padx=10, font=F_NUM_B).pack(side="left", padx=(px(12), 0))
        tk.Label(hb, text=APP_SUBTITLE, bg=brand, fg=MUTED, font=F_LABEL, padx=0).grid(
            row=1, column=1, sticky="nw", pady=(px(4), 0))

        # ── 软件简介 ──
        intro = GlassCard(t, variant="plain", padding=(20, 12), radius=R_CARD,
                          local_surface=paper, top_inset=12)
        intro.grid(row=2, column=1, sticky="ew", pady=(0, px(12)))
        ib = intro.body
        section_header(ib, "info", "软件简介").pack(fill="x", pady=(0, px(6)))
        intro_text = (
            "智哥选型是一款面向机械设计与材料工程应用的材料辅助选型工具。"
            "\n"
            "通过整合材料性能数据、使用工况、制造工艺及经济性等因素，为用户提供材料筛选、性能匹配、"
            "综合评价和辅助决策支持，帮助用户更加高效、直观地完成机械材料选型工作。"
        )
        intro_lab = tk.Label(ib, text=intro_text, bg=paper, fg=MUTED, font=F_BODY,
                             justify="left", anchor="w", wraplength=px(720))
        intro_lab.pack(fill="x")

        def fit_intro_wrap(e, lab=intro_lab):
            if e.width > px(80):
                wl = max(px(120), min(px(740), e.width - px(4)))
                if int(lab.cget("wraplength")) != wl:
                    lab.configure(wraplength=wl)

        ib.bind("<Configure>", fit_intro_wrap, add="+")

        # ── 核心功能：4×2 自适应图标网格（软玻璃小卡 + 轻微悬停反馈） ──
        feat = GlassCard(t, variant="plain", padding=(0, 0), radius=R_CARD,
                         local_surface=backdrop, top_inset=4)
        feat.grid(row=3, column=1, sticky="ew", pady=(0, px(12)))
        fb = feat.body
        section_header(fb, "slider", "核心功能", hint="8 项内置能力").pack(fill="x", pady=(0, px(4)))
        gridf = tk.Frame(fb, bg=backdrop)
        gridf.pack(fill="x")
        feats = (
            ("slider", "智能材料推荐", "按工况与性能筛选排序"),
            ("database", "材料数据库", "本地材料库检索与详情"),
            ("chart", "多维性能匹配", "14 项量化指标加权评分"),
            ("compare", "材料性能对比", "多材料关键性能并排对比"),
            ("cost", "经济性评价", "材料与工序成本估算"),
            ("target", "多目标推荐", "五类目标视角与前沿参考"),
            ("shield", "材料强度校核", "轴扭转、螺栓与梁校核"),
            ("doc", "数据报告导出", "HTML / CSV / JSON"),
        )
        self._about_tiles = []
        self._about_feat_grid = gridf
        for i, (ic_name, title, desc) in enumerate(feats):
            tile = GlassCard(gridf, variant="plain", padding=(12, 10), radius=R_INNER,
                             local_surface=paper, top_inset=10)
            tile.grid(row=i // 4, column=i % 4, sticky="nsew", padx=px(4), pady=px(4))
            tb = tile.body
            top = tk.Frame(tb, bg=paper)
            top.pack(fill="x")
            tk.Label(top, image=timage(top, ic_name, px(18), ACCENT_DEEP), bg=ACCENT_SOFT,
                     padx=px(6), pady=px(6), bd=0, highlightthickness=0).pack(anchor="w")
            tk.Label(top, text=title, bg=paper, fg=TEXT, font=F_HEAD,
                     padx=0).pack(anchor="w", pady=(px(6), 0))
            desc_lab = tk.Label(tb, text=desc, bg=paper, fg=MUTED, font=F_LABEL,
                                anchor="w", justify="left", wraplength=px(140))
            desc_lab.pack(fill="x", pady=(px(2), 0))

            def fit_tile_wrap(e, lab=desc_lab):
                if e.width > px(40):
                    wl = max(px(60), e.width - px(4))
                    if int(lab.cget("wraplength")) != wl:
                        lab.configure(wraplength=wl)

            tb.bind("<Configure>", fit_tile_wrap, add="+")
            tile.set_hoverable()
            self._about_tiles.append(tile)
        for c in range(4):
            gridf.columnconfigure(c, weight=1, uniform="about_feat")

        # ── 版本信息 ──
        ver = GlassCard(t, variant="plain", padding=(20, 12), radius=R_CARD,
                        local_surface=paper, top_inset=12)
        ver.grid(row=4, column=1, sticky="ew", pady=(0, px(8)))
        vb = ver.body
        section_header(vb, "check", "版本信息", action=lambda row: MacButton(
            row, text="查看更新说明", kind="ghost", size="sm", icon_name="doc",
            command=self._show_changelog, bg=paper).pack(side="right")).pack(
            fill="x", pady=(0, px(8)))
        fields = tk.Frame(vb, bg=paper)
        fields.pack(fill="x")
        info = (
            ("软件名称", APP_NAME, TEXT),
            ("当前版本", APP_VERSION, ACCENT),
            ("软件类型", APP_TYPE, TEXT),
            ("运行平台", APP_PLATFORM, TEXT),
            ("版本状态", APP_STATUS, SUCCESS),
        )
        cells = []
        for i, (k, v, color) in enumerate(info):
            surface = ACCENT_SOFT if i in (1, 4) else "#F0F5FA"
            cell = tk.Frame(fields, bg=surface, padx=px(10), pady=px(6))
            cell.grid(row=0, column=i, sticky="nsew", padx=px(3), pady=px(3))
            tk.Label(cell, text=k, bg=surface, fg=MUTED, font=F_HINT, anchor="w").pack(fill="x")
            tk.Label(cell, text=v, bg=surface, fg=color, font=(FONT, 11, "bold"), anchor="w").pack(
                fill="x", pady=(px(3), 0))
            cells.append(cell)
        for c, wt in enumerate((1, 1, 2, 1, 1)):
            fields.columnconfigure(c, weight=wt)

        # ── 底部品牌信息行 ──
        self._about_footer = tk.Label(t, text=f"{APP_DISPLAY_NAME}  ·  {APP_TAGLINE}",
                                      bg=backdrop, fg=MUTED, font=F_LABEL, anchor="center",
                                      justify="center", wraplength=px(720))
        self._about_footer.grid(row=5, column=1, sticky="ew", pady=px(4))

        def reflow(event=None):
            avail = int(event.width) if event is not None else t.winfo_width()
            if avail < px(120):
                return
            col_w = max(px(320), min(px(920), avail - px(32)))
            if col_w != self._about_col_w:
                self._about_col_w = col_w
                t.columnconfigure(1, minsize=col_w)
                fl_w = max(px(160), col_w - px(34))
                if int(self._about_footer.cget("wraplength")) != fl_w:
                    self._about_footer.configure(wraplength=fl_w)
            cols = 4 if col_w >= px(700) else 2
            if cols != self._about_feat_cols:
                self._about_feat_cols = cols
                for c in range(4):
                    gridf.columnconfigure(c, weight=0, uniform="")
                for c in range(cols):
                    gridf.columnconfigure(c, weight=1, uniform="about_feat")
                for i, tile in enumerate(self._about_tiles):
                    tile.grid_configure(row=i // cols, column=i % cols)
                field_cols = 5 if cols == 4 else 2
                for column in range(5):
                    fields.columnconfigure(column, weight=(2 if column == 2 else 1) if column < field_cols else 0)
                for index, cell in enumerate(cells):
                    cell.grid_configure(row=index // field_cols, column=index % field_cols)

        t.bind("<Configure>", reflow, add="+")
        scrollbar.bind("<MouseWheel>", lambda event: viewport.yview_scroll(-int(event.delta / 120), "units"))
        descendants = [viewport]
        while descendants:
            widget = descendants.pop()
            widget.bind("<MouseWheel>", lambda event: viewport.yview_scroll(-int(event.delta / 120), "units"), add="+")
            descendants.extend(widget.winfo_children())

    # ───────────────────── 数据收集与推荐流程 ─────────────────────

    def _req(self):
        p = self.custom_part.value() if self.part.get() == "自定义…" else self.part.get()
        if not p:
            raise ValueError("请输入零件样式")
        if self.temp.get() == "自定义…":
            try:
                temp = float(self.custom_temp.value().replace("℃", "").strip())
            except ValueError:
                raise ValueError("工作温度请输入数字，例如 185")
            if not math.isfinite(temp):
                raise ValueError("工作温度必须为有限数字")
        elif self.tempbox.current() > 0:
            temp = self.tiers[self.tempbox.current()]["value"]
        else:
            temp = None
        loads = [v for v in LOADS if self.tagvars[v].get()]
        processes = [v for v in PROCESSES if self.tagvars[v].get()]
        must = [x.strip() for x in self.must.value().replace("，", ",").split(",") if x.strip()]
        must.extend(HARD_MAP[k] for k, v in self.hardvars.items() if v.get())
        weights = build_explicit_weights({k: var.get() for k, var in self.metric.items()})
        req = {"part_type": p, "temperature": temp, "loads": loads, "processes": processes, "must_have": must, "weights": weights}
        hmin = self.hard_min.value()
        hmax = self.hard_max.value()
        if hmin or hmax:
            req["hardness_scale"] = self.hard_scale.get().strip() or "HB"
            if hmin:
                req["hardness_min"] = hmin
            if hmax:
                req["hardness_max"] = hmax
        req.update(parse_economics_inputs(
            self.eco_vol.value(), self.eco_unit.get(), self.eco_mass.value(), self.eco_util.value(),
            self.eco_costs["machining_cost_cny"].value(), self.eco_costs["heat_treatment_cost_cny"].value(),
            self.eco_costs["surface_treatment_cost_cny"].value()))
        if self.do_check.get():
            spec = make_strength_spec(self.check_type.get(), self.sf_load.value(), self.sf_dim.value(), self.sf_req.value(),
                                      self.beam_section.get(), self.sf_sec1.value(), self.sf_sec2.value(),
                                      mode_label=self.check_mode.get())
            checked_spec = validate_strength_spec(spec)
            if checked_spec["errors"]:
                raise ValueError("强度校核输入有误：" + "，".join(checked_spec["errors"]))
            req["strength_check"] = spec
            req["strength_check_mode"] = spec.get("mode", "enforce")
        analyze_requirements(req)
        return req

    def recommend(self):
        try:
            req = self._req()
        except ValueError as e:
            self._alert("输入需要确认", str(e), "warn")
            return
        self._pending_req = req
        self._set_busy(True)

        def worker():
            try:
                profile = get_part_profile(req.get("part_type", ""))
                ranked, pending, rejected, _ = recommend(str(DB), str(WEIGHTS), req)
                res = {"ok": True, "profile": profile, "ranked": ranked, "pending": pending, "rejected": rejected}
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            self._res_q.put(res)

        threading.Thread(target=worker, daemon=True).start()
        self._poll_res()

    def _poll_res(self):
        try:
            while True:
                self._finish_recommend(self._res_q.get_nowait())
        except queue.Empty:
            pass
        if self._busy:
            self.after(60, self._poll_res)

    def _set_busy(self, on):
        self._busy = on
        if on:
            self.recommend_btn.configure(state="disabled")
            self._spinner = Spinner(self.busybox, size=14, bg=BG)
            self._spinner.pack(side="left", padx=(0, px(8)))
            self._spinner.start()
            self.status.configure(text="正在分析材料库…", foreground=MUTED)
        else:
            if self._spinner is not None:
                self._spinner.stop()
                try:
                    self._spinner.destroy()
                except tk.TclError:
                    pass
                self._spinner = None
            self.recommend_btn.configure(state="normal")

    def _finish_recommend(self, res):
        self._set_busy(False)
        if not res.get("ok"):
            self.status.configure(text="推荐失败：" + res["error"], foreground=ERROR)
            self._alert("推荐失败", res["error"], "error")
            return
        self._apply_recommend(self._pending_req, res["profile"], res["ranked"], res["pending"], res["rejected"])
        self._toast(f"推荐完成：{len(res['ranked'])} 种材料进入推荐", "success")

    def _apply_recommend(self, req, profile, ranked, pending, rejected):
        self.results = ranked
        self.last_ranked = ranked
        self.rejected = rejected
        self.pending = pending
        self.req = req
        self.eco_rows = list(ranked) + list(pending) + list(rejected)
        self.profile_name = profile.get("name", "通用零件")
        self.show_all = False
        self._record_history(req, profile, ranked, pending, rejected)
        self._render_tree()

    def _run_recommend(self, req):
        """同步执行（与线程 worker 相同的核心，供内部调用）。"""
        try:
            profile = get_part_profile(req.get("part_type", ""))
            ranked, pending, rejected, _ = recommend(str(DB), str(WEIGHTS), req)
            self._apply_recommend(req, profile, ranked, pending, rejected)
        except Exception as e:
            self.status.configure(text=f"推荐失败：{e}", foreground=ERROR)
            self._alert("推荐失败", str(e), "error")

    # ───────────────────── 结果渲染 ─────────────────────

    def _set_kpi(self, ok, pend, rej):
        for ch in self.kpi.winfo_children():
            ch.destroy()
        for label, count, color in (("满足", ok, ACCENT_DEEP), ("待核实", pend, WARN), ("淘汰", rej, ERROR)):
            tk.Label(self.kpi, text=f"{label} {count}", bg=GLASS_BODY, fg=color, font=F_HINT).pack(
                side="left", padx=(0, px(7)))

    def _render_tree(self):
        req = self.req
        for x in self.tree.get_children():
            self.tree.delete(x)
        self._row_tags = {}
        self._hovered_candidate = ""
        n = len(self.results)
        if not self.results:
            self.tree.insert("", "end", values=("-", "暂无匹配材料", "-", "-", "-", "-", "-", "-", "-", "-", "没有材料明确满足当前条件"))
            self.status.configure(text="无明确满足条件的材料", foreground=ERROR)
            self.expand_btn.configure(state="disabled", text="展开全部")
            self._set_kpi(0, len(self.pending), len(self.rejected))
            self.chart.set_items([])
            self.chart_card.grid_remove()
            self.summary_card.grid_remove()
            self.empty.grid()
            self._fit_candidate_rows()
            return
        self.empty.grid_remove()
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
            grade = (x.get("recommendation_grade") or {}).get("grade") or ""
            dec = x.get("decision_score", x["rank_score"])
            trust = x.get("trust", 1)
            try:
                dec_text = f"{float(dec):.1f}（{float(trust):.2f}）"
            except (TypeError, ValueError):
                dec_text = f"{dec}（{trust}）"
            reason = explain(x, req)
            cut = reason.find("主要优势为")
            if cut > 0:
                reason = reason[cut:]
            tags = [f"grade_{grade}" if grade in GRADE_COLORS else "", "odd" if (idx + 1) % 2 else "even"]
            if idx == 0:
                tags.append("first")
            self.tree.insert("", "end", iid=str(idx), tags=[t for t in tags if t],
                              values=("◆ 1" if idx == 0 else idx + 1, f"{x['material']['name']} / {x['material'].get('grade') or '牌号未记录'}",
                                      grade or "-",
                                      f"{x['score']}/100", f"{x['completeness']}%", f"{x['rank_score']}/100",
                                      dec_text,
                                      conf, check_status, cost_text, reason))
            self._row_tags[str(idx)] = [t for t in tags if t]
        if n > TOP_DISPLAY:
            self.expand_btn.configure(state="normal", text="收起" if self.show_all else "展开全部")
        else:
            self.expand_btn.configure(state="disabled", text="展开全部")
        self.status.configure(
            text=f"{getattr(self, 'profile_name', '通用零件')}  ·  显示 {limit}/{n} 种",
            foreground=MUTED)
        self._set_kpi(n, len(self.pending), len(self.rejected))
        self._render_summary(self.results[0])
        self._render_selection_preview()
        self.chart_card.grid()
        self._render_chart()
        self._fit_candidate_rows()
        if ANIM:
            for iid, tags in self._row_tags.items():
                try:
                    self.tree.item(iid, tags=tags + ["flash"])
                except tk.TclError:
                    pass
            self.after(480, self._clear_flash)

    def _clear_flash(self):
        try:
            for iid, tags in self._row_tags.items():
                if self.tree.exists(iid):
                    self.tree.item(iid, tags=tags)
        except tk.TclError:
            pass

    def toggle_expand(self):
        if len(self.results) <= TOP_DISPLAY:
            return
        self.show_all = not self.show_all
        self._render_tree()

    def _current(self):
        s = self.tree.selection()
        return self.results[int(s[0])] if s and s[0].isdigit() and int(s[0]) < len(self.results) else None

    # ───────────────────── 瀵硅瘽妗?─────────────────────

    def _alert(self, title, text, kind="info"):
        conf = {
            "info": (ACCENT, ACCENT_SOFT, "info"),
            "warn": (WARN, WARN_SOFT, "alert"),
            "error": (ERROR, ERROR_SOFT, "alert"),
            "success": (SUCCESS, SUCCESS_SOFT, "check"),
        }
        color, soft, glyph = conf.get(kind, conf["info"])
        d = GlassDialog(self, title, w=460, h=200, icon_name=glyph, icon_color=color, icon_soft=soft)
        d.custom(lambda area: tk.Label(area, text=text, bg=BG, fg=TEXT, font=F_BODY,
                                       justify="left", anchor="w", wraplength=px(380)).pack(
            fill="x", pady=(px(10), px(14))))
        d.add_button("知道了")
        d.wait_closed()

    def _confirm(self, title, text):
        result = {"v": False}
        d = GlassDialog(self, title, w=460, h=200)
        d.custom(lambda area: tk.Label(area, text=text, bg=BG, fg=TEXT, font=F_BODY,
                                       justify="left", anchor="w", wraplength=px(380)).pack(
            fill="x", pady=(px(10), px(14))))
        d.add_button("取消", kind="ghost", command=lambda: False)
        d.add_button("确定", kind="primary", command=lambda: True)
        d.wait_closed()
        result["v"] = d._result
        return result["v"]

    def _text_window(self, title, text, geometry="760x560", icon_name="doc", subtitle="",
                     icon_color=None, icon_soft=None):
        w, h = (int(v) for v in geometry.split("x"))
        d = GlassDialog(self, title, subtitle=subtitle, w=w, h=h, icon_name=icon_name,
                        icon_color=icon_color or ACCENT, icon_soft=icon_soft or ACCENT_SOFT)
        d.text(text)
        d.add_button("关闭")
        return d

    def _detail_kv(self, body, label, value, warn=False):
        rowf = tk.Frame(body, bg=SURFACE)
        rowf.pack(fill="x", pady=px(3))
        lf = tk.Frame(rowf, bg=SURFACE)
        lf.pack(side="left")
        lf.columnconfigure(0, minsize=px(132))
        tk.Label(lf, text=label, bg=SURFACE, fg=MUTED, font=F_LABEL, anchor="w", justify="left",
                 wraplength=px(126)).grid(row=0, column=0, sticky="ew")
        tk.Label(rowf, text=str(value), bg=SURFACE, fg=WARN if warn else TEXT, font=F_BODY,
                 anchor="w", justify="left", wraplength=px(520)).pack(side="left", fill="x", expand=True, padx=(px(8), 0))

    def _detail_score_row(self, body, label, val_text, frac):
        rowf = tk.Frame(body, bg=SURFACE)
        rowf.pack(fill="x", pady=px(4))
        lf = tk.Frame(rowf, bg=SURFACE)
        lf.pack(side="left")
        lf.columnconfigure(0, minsize=px(132))
        tk.Label(lf, text=label, bg=SURFACE, fg=MUTED, font=F_LABEL, anchor="w",
                 wraplength=px(126)).grid(row=0, column=0, sticky="ew")
        bc = tk.Frame(rowf, bg=SURFACE)
        bc.pack(side="left", fill="x", expand=True, padx=(px(8), px(10)))
        bc.columnconfigure(0, weight=1)
        cb = tk.Canvas(bc, height=px(8), bg=SURFACE, highlightthickness=0)
        cb.grid(row=0, column=0, sticky="ew")
        state = {"ph": None}

        def draw(_e=None):
            cb.delete("all")
            wv = cb.winfo_width()
            if wv > 12 and _PIL_OK:
                im = _bar_image(wv, px(8), px(4), frac, ACCENT)
                state["ph"] = ImageTk.PhotoImage(image=im, master=cb)
                cb.create_image(0, 0, image=state["ph"], anchor="nw")

        cb.bind("<Configure>", lambda e: draw(e))
        tk.Label(rowf, text=val_text, bg=SURFACE, fg=TEXT, font=F_NUM_B, width=10, anchor="e").pack(side="right")
        draw()

    def _build_detail(self, area, x):
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        cv = tk.Canvas(area, bg=BG, highlightthickness=0)
        bar = ttk.Scrollbar(area, orient="vertical", command=cv.yview)
        cv.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        cv.configure(yscrollcommand=bar.set)
        inner = tk.Frame(cv, bg=BG)
        win_id = cv.create_window((0, 0), window=inner, anchor="nw")

        def fit(e):
            cv.itemconfigure(win_id, width=e.width)
            cv.configure(scrollregion=cv.bbox("all"))

        cv.bind("<Configure>", fit)
        inner.bind("<Configure>", lambda _e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(int(-e.delta / 120), "units"))
        inner.columnconfigure(0, weight=1)

        m = x["material"]
        gaps = "。".join(METRIC_NAMES.get(k, k) for k in x.get("critical_gaps", [])) or "无"
        strength_used = {"yield": "屈服强度（实测/材料数据）", "tensile_fallback": "抗拉强度/2.5（估算，仅供参考，不作为强制合格依据）", "tensile": "抗拉强度"}.get(x.get("strength_basis_used"), "抗拉强度")
        sc = x.get("strength_check") or {}
        sc_line = f"强度校核（{sc.get('mode_label', '普通初选')}）：{strength_check_display(sc)}"
        cond_status = x.get("condition_status") or "未记录"
        src_label = x.get("source_confidence_label") or "低"
        src_val = x.get("source_confidence")
        grade = x.get("recommendation_grade") or {}
        app = x.get("applicability") or {}
        g = grade.get("grade") or ""

        head = GlassCard(inner, variant="plain", padding=(16, 12), radius=R_CARD)
        head.pack(fill="x", pady=(px(2), px(10)))
        hb = head.body
        hb.columnconfigure(1, weight=1)
        bd = tk.Canvas(hb, width=px(36), height=px(36), bg=SURFACE, highlightthickness=0)
        if _PIL_OK:
            letter = g if g in GRADE_COLORS else "…"
            col = GRADE_COLORS.get(g, MUTED)
            soft = GRADE_SOFT.get(g, SURFACE_2)
            im = _badge_image(letter, col, soft, px(36), r=px(10))
            self._dt_badge = ImageTk.PhotoImage(image=im, master=bd)
            bd.create_image(0, 0, image=self._dt_badge, anchor="nw")
        bd.grid(row=0, column=0, rowspan=2, padx=(0, px(12)), pady=px(2))
        tk.Label(hb, text=f"{m['name']}（{m.get('grade') or '牌号未记录'}）", bg=SURFACE, fg=TEXT,
                 font=(FONT, 14, "bold"), anchor="w").grid(row=0, column=1, sticky="w")
        sub = x.get("profile_name", "通用零件")
        if app.get("label"):
            sub += f" · 零件适用性：{app['label']}"
        tk.Label(hb, text=sub, bg=SURFACE, fg=MUTED, font=F_HINT, anchor="w").grid(row=1, column=1, sticky="w", pady=(px(2), 0))
        if grade.get("label") and g in GRADE_COLORS:
            Pill(hb, text=grade["label"], fg=GRADE_COLORS[g], bg=GRADE_SOFT[g], border="",
                 bg_frame=SURFACE, h=24).grid(row=0, column=2, rowspan=2, padx=(px(10), 0))

        def sec(title):
            card = GlassCard(inner, text=title, variant="glass", header_h=30, radius=R_INNER, padding=(14, 10))
            card.pack(fill="x", pady=(0, px(10)))
            return card.body

        b = sec("推荐理由")
        tk.Label(b, text=explain(x, self.req), bg=SURFACE, fg=TEXT, font=F_BODY,
                 justify="left", anchor="w", wraplength=px(620)).pack(fill="x")
        if x.get("comparison_text"):
            tk.Label(b, text="排名对比：" + x["comparison_text"], bg=SURFACE, fg=MUTED, font=F_HINT,
                     justify="left", anchor="w", wraplength=px(620)).pack(fill="x", pady=(px(8), 0))

        b = sec("评分与数据质量")
        self._detail_score_row(b, "匹配分", f"{x['score']}/100", x["score"] / 100)
        self._detail_score_row(b, "数据完整度", f"{x['completeness']}%", x["completeness"] / 100)
        self._detail_score_row(b, "综合排序分", f"{x['rank_score']}/100", x["rank_score"] / 100)
        try:
            decv = float(x.get("decision_score", x["rank_score"]))
        except (TypeError, ValueError):
            decv = 0
        self._detail_score_row(b, "决策分", f"{x.get('decision_score', x['rank_score'])}（风险系数 {x.get('trust', 1)}）", decv / 100)
        self._detail_kv(b, "数据质量系数", x.get("data_quality", "-"))
        self._detail_kv(b, "强度评分口径", strength_used)
        if gaps != "无":
            self._detail_kv(b, "关键数据缺口", gaps, warn=True)
        below = x.get("below_threshold") or []
        if below:
            self._detail_kv(b, "低于族性能下限", "。".join(
                f"{b2['label']} {b2['value']}（下限 {b2['floor']}）" for b2 in below), warn=True)
        tgap = x.get("threshold_gaps") or []
        if tgap:
            self._detail_kv(b, "关键性能门槛缺数据", "。".join(METRIC_NAMES.get(k, k) for k in tgap), warn=True)
        capped_groups = [g2 for g2 in (x.get("weight_groups") or []) if g2.get("capped")]
        if capped_groups:
            self._detail_kv(b, "关联指标限权", "，".join(
                f"{g2.get('label')} {g2.get('original_total')}→{g2.get('applied_total')}" for g2 in capped_groups))
        for o in (x.get("source_overrides") or m.get("_resolution", {}).get("source_overrides") or []):
            self._detail_kv(b, "参数级来源覆盖", f"{o['label']} 材料表 {o['material_table_value']} → 已采纳 {o['accepted_value']} {o.get('unit', '')}（{o.get('source_name', '')}）")
        conflicts = x.get("source_conflicts") or m.get("_resolution", {}).get("source_conflicts") or []
        if conflicts:
            self._detail_kv(b, "参数级来源冲突", f"{len(conflicts)} 项，定案前需核实", warn=True)

        b = sec("适用性与状态")
        self._detail_kv(b, "选用规则", f"{x.get('profile_name', '通用零件')} — {x.get('profile_focus', '')}")
        self._detail_kv(b, "推荐等级", (grade.get("label") or grade.get("grade") or "未评定")
                        + (f"（{'，'.join(grade.get('reasons') or [])}）" if grade.get("reasons") else ""))
        self._detail_kv(b, "零件适用性", (app.get("label") or "未评定")
                        + (f"；依据：{'，'.join(app.get('basis') or [])}" if app.get("basis") else ""))
        self._detail_kv(b, "条件状态", cond_status)
        self._detail_kv(b, "材料表热处理", m.get("heat_treatment") or "暂无数据")
        self._detail_kv(b, "结构化材料状态", x.get("material_state_status") or "未记录")
        for st in (x.get("material_states") or []):
            self._detail_kv(b, "状态记录", "· 牌号 {} / 热处理 {} / 供应状态 {} / 尺寸状态 {} / 条件 {}{}".format(
                st.get("grade") or "未记录", st.get("heat_treatment") or "未记录",
                st.get("supply_state") or "未记录", st.get("size_state") or "未记录",
                st.get("condition_text") or "未记录", "（默认）" if st.get("is_default") else ""))
        self._detail_kv(b, "来源可信度", f"{src_label}{f'（{src_val}%）' if src_val is not None else ''}")

        b = sec("关键参数（统一解析后）")
        rv = x.get("resolved_values") or {}
        for key, label, unit in PARAM_SPECS:
            if key == "hardness":
                raw_hb = rv.get("hardness_hb")
                self._detail_kv(b, label, f"{_fmt_param(m.get('hardness'), '')}（近似 {_fmt_param(raw_hb, 'HB')}，")
            else:
                self._detail_kv(b, label, _fmt_param(rv.get(key, m.get(key)), unit))
        self._detail_kv(b, "适用制造工艺", m.get("machinability") or "暂无数据")
        self._detail_kv(b, "典型用途/限制", m.get("typical_uses") or "暂无数据")

        eco_lines = economics_detail_lines(x.get("economics") or {})
        if eco_lines:
            b = sec("经济性估算")
            for l in eco_lines:
                tk.Label(b, text=l, bg=SURFACE, fg=TEXT, font=F_BODY, anchor="w").pack(fill="x", pady=px(2))

        if sc_line:
            b = sec("强度校核")
            tk.Label(b, text=sc_line, bg=SURFACE, fg=TEXT, font=F_BODY, justify="left",
                     anchor="w", wraplength=px(620)).pack(fill="x")

        if x.get("warnings"):
            b = sec("工程提示")
            for warning in x["warnings"]:
                tk.Label(b, text="· " + warning, bg=SURFACE, fg=WARN, font=F_BODY, anchor="w").pack(
                    fill="x", pady=px(2))

    def detail(self):
        x = self._current()
        if not x:
            return
        m = x["material"]
        grade = x.get("recommendation_grade") or {}
        src_label = x.get("source_confidence_label") or "低"
        d = GlassDialog(self, "材料详情",
                        subtitle=f"{m.get('grade') or '牌号未记录'} · 来源可信度 {src_label} · {x.get('profile_name', '通用零件')}",
                        w=780, h=640, icon_name="doc")
        d.custom(lambda area: self._build_detail(area, x))
        d.add_button("关闭")

    def show_rejected(self):
        rejected = getattr(self, "rejected", None)
        if rejected is None:
            self._alert("淘汰材料", "请先点击“开始推荐”，再查看被淘汰的材料。")
            return
        if not rejected:
            self._text_window("淘汰材料", "本次筛选没有淘汰任何材料，所有库内材料都进入了推荐列表。")
            return
        lines = [f"共 {len(rejected)} 种材料被硬性筛选淘汰（未进入推荐表）：", ""]
        for x in rejected:
            m = x["material"]
            lines.append(f"· {m['name']} / {m.get('grade') or '牌号未记录'}：{x.get('reason', '不满足筛选条件')}")
        self._text_window("淘汰材料", "\n".join(lines), icon_name="alert", icon_color=ERROR, icon_soft=ERROR_SOFT)

    def show_pending(self):
        pending = getattr(self, "pending", None)
        if pending is None:
            self._alert("待核实材料", "请先点击“开始推荐”，再查看待核实材料。")
            return
        if not pending:
            self._text_window("待核实材料", "本次筛选没有待核实材料，所有未淘汰的材料都已明确满足硬性条件。", icon_name="check", icon_color=SUCCESS, icon_soft=SUCCESS_SOFT)
            return
        lines = [f"共 {len(pending)} 种材料未明确淘汰，但存在必需参数缺失、暂不支持自动筛选的条件或强度校核待补充（未进入推荐表）：", ""]
        for x in pending[:120]:
            m = x["material"]
            lines.append(f"· {m['name']} / {m.get('grade') or '牌号未记录'}：{x.get('reason', '缺少必需参数')}")
        if len(pending) > 120:
            lines.append(f"…（仅显示前 120 种）")
        self._text_window("待核实材料", "\n".join(lines), icon_name="alert", icon_color=WARN, icon_soft=WARN_SOFT)

    def show_economics(self):
        rows = getattr(self, "eco_rows", None)
        if rows is None:
            self._alert("经济性评价", "请先点击“开始推荐”，再查看经济性评价。")
            return
        self._text_window("经济性评价", "\n".join(economics_lines(rows, getattr(self, "req", None))), geometry="760x560")

    def show_multi_objective(self):
        if not getattr(self, "req", None):
            self._alert("多目标推荐", "请先点击“开始推荐”，再查看多目标推荐。")
            return
        rows = getattr(self, "last_ranked", [])
        self._text_window("多目标推荐", "\n".join(multi_objective_lines(rows, self.req)), geometry="920x680")

    def add_compare(self):
        x = self._current()
        if not x:
            self._alert("加入对比", "请先选择一条推荐材料。")
            return
        if x not in self.compare:
            self.compare.append(x)
        self.status.configure(text=f"已加入对比 {len(self.compare)} 种材料", foreground=MUTED)
        self._toast(f"已加入对比 {len(self.compare)} 种材料", "info")

    def show_compare(self):
        if not self.compare:
            self._alert("材料对比", "请先从推荐结果中加入材料。")
            return
        d = GlassDialog(self, "材料横向对比", subtitle=f"{len(self.compare)} 种材料", w=960, h=520, icon_name="chart")

        def build(area):
            area.columnconfigure(0, weight=1)
            area.rowconfigure(0, weight=1)
            frame = tk.Frame(area, bg=BG)
            frame.grid(row=0, column=0, sticky="nsew")
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(0, weight=1)
            cols = ["parameter"] + [str(i) for i in range(len(self.compare))]
            tree = ttk.Treeview(frame, columns=cols, show="headings")
            tree.heading("parameter", text="参数")
            tree.column("parameter", width=px(150), stretch=False)
            tree.tag_configure("odd", background=STRIPE)
            tree.tag_configure("even", background=SURFACE)
            for i, r in enumerate(self.compare):
                mm = r["material"]
                tree.heading(str(i), text=f"{mm['name']} / {mm.get('grade') or '无牌号'}")
                tree.column(str(i), width=px(220), stretch=True)
            rows = [("匹配分", "score"), ("完整度", "completeness"), ("综合分", "rank_score"), ("抗拉强度", "tensile_strength_mpa"),
                    ("屈服强度", "yield_strength_mpa"), ("弹性模量", "elastic_modulus_gpa"), ("密度", "density_g_cm3"),
                    ("最高温度", "temperature_max_c"), ("硬度", "hardness")]
            for idx, (lab, key) in enumerate(rows, 1):
                vals = []
                for r in self.compare:
                    vals.append(r.get(key) if key in r else (r["material"].get(key) if r["material"].get(key) not in (None, "") else "暂无数据"))
                tree.insert("", "end", tags=("odd" if idx % 2 else "even",), values=(lab, *vals))
            tree.grid(row=0, column=0, sticky="nsew")
            vbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            vbar.grid(row=0, column=1, sticky="ns")
            tree.configure(yscrollcommand=vbar.set)

        d.custom(build)
        d.add_button("关闭")

    def strength_check(self):
        x = self._current()
        if not x:
            self._alert("强度校核", "请先在推荐结果中选中要校核的材料（不会自动使用第一名）。", "warn")
            return
        m = x["material"]
        try:
            spec = make_strength_spec(self.check_type.get(), self.sf_load.value(), self.sf_dim.value(), self.sf_req.value(),
                                      self.beam_section.get(), self.sf_sec1.value(), self.sf_sec2.value())
            checked = validate_strength_spec(spec)
            if checked["errors"]:
                raise ValueError("，".join(checked["errors"]))
        except ValueError as e:
            self._alert("输入错误", str(e), "error")
            return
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
            f"解析强度：屈服强度 {sy if sy is not None else '暂无'} MPa，"
            f"抗拉强度 {su if su is not None else '暂无'} MPa",
            f"校核项目：{sc.get('mode') or spec.get('type')}（{sc.get('mode_label', '强制校核')}，",
            f"状态：{sc.get('status')}{'（估算，不能作为强制校核合格依据）' if sc.get('estimated') else ''}",
        ]
        if basis:
            lines.append(f"本次采用强度基准：{basis.get('label', '')}（{basis.get('basis_used', '')}）= {basis.get('value', '')} MPa")
        if sc.get("calculated_stress") is not None:
            lines += [
                f"计算应力：{sc.get('calculated_stress')} MPa",
                f"许用应力：{sc.get('allowable_stress')} MPa",
                f"安全系数：{sc.get('safety_factor')}（要求 ≥ {sc.get('required_safety_factor')}，",
            ]
        if sc.get("section_modulus_mm3") is not None:
            lines.append(f"截面：{sc.get('section_type')}，W={sc.get('section_modulus_mm3')} mm3")
        if sc.get("errors"):
            lines.append("输入错误：" + "，".join(sc["errors"]))
        if sc.get("missing"):
            lines.append("缺少条件：" + "。".join(sc["missing"]))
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
        self._text_window("强度校核结果", "\n".join(lines), "640x460", icon_name="check")

    def export_html(self):
        if not self.results:
            self._alert("导出报告", "请先进行材料推荐。", "warn")
            return
        if self._exporting:
            self._toast("报告正在导出…", "info")
            return
        path = asksaveasfilename(defaultextension=".html", filetypes=[("HTML 文件", "*.html")], initialfile="选型报告.html")
        if not path:
            return
        try:
            x = self._current() or self.results[0]
            req = self.req
            results = self.results
            need_sens = len(results) >= 2
            self._exporting = True
            self._toast("正在生成 HTML 报告…", "info")
        except Exception as e:
            self._alert("导出失败", str(e), "error")
            return

        def _job():
            try:
                sens = None
                if need_sens:
                    try:
                        sens = weight_sensitivity(str(DB), str(WEIGHTS), req, top=5, samples=12)
                    except Exception:
                        sens = None
                from report import generate_html
                generate_html(x["material"], req, results, output_path=path, sensitivity=sens)
                self._exp_q.put(("ok", path))
            except Exception as e:
                self._exp_q.put(("err", str(e)))

        threading.Thread(target=_job, daemon=True).start()
        self._exp_ensure_poll()

    def _exp_ensure_poll(self):
        if self._exp_poll_job is None:
            self._exp_poll_job = self.after(40, self._exp_poll)

    def _exp_poll(self):
        self._exp_poll_job = None
        try:
            while True:
                kind, payload = self._exp_q.get_nowait()
                self._exporting = False
                if kind == "ok":
                    self._toast("HTML 报告已保存", "success")
                    if self._confirm("打开报告", f"HTML 报告已保存：\n{payload}\n\n是否现在在浏览器中打开？"):
                        webbrowser.open(payload)
                else:
                    self._alert("导出失败", payload, "error")
        except queue.Empty:
            pass
        if self._exporting:
            self._exp_ensure_poll()

    def export_csv(self):
        if not self.results:
            self._alert("导出 CSV", "请先进行材料推荐。", "warn")
            return
        path = asksaveasfilename(defaultextension=".csv", filetypes=[("CSV 文件", "*.csv")], initialfile="选型结果.csv")
        if not path:
            return
        try:
            from report import export_csv

            export_csv(self.results, output_path=path)
            self._toast("CSV 已保存", "success")
        except Exception as e:
            self._alert("导出失败", str(e), "error")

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
                    self.tk.call(f"{popdown}.f.l", "configure", "-background", SURFACE, "-foreground", TEXT, "-selectbackground", SELECT_BG, "-selectforeground", SELECT_TEXT, "-highlightthickness", 0, "-borderwidth", 0, "-width", width)
                except tk.TclError:
                    pass
            self._darken_comboboxes(child)


if __name__ == "__main__":
    App().mainloop()
