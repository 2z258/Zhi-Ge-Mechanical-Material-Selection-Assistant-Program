"""智哥选型 - 产品版本与品牌信息（单一来源）。

桌面界面、启动入口与文档统一从本模块读取产品名称、版本号、平台与更新说明；
数据管线脚本内部的 PROGRAM_VERSION 为数据/算法口径版本，与此处产品版本无关。
"""

from pathlib import Path

APP_NAME = "智哥选型"
APP_VERSION = "V3.1"
APP_VERSION_NUM = "3.1"
APP_DISPLAY_NAME = f"{APP_NAME} {APP_VERSION}"
APP_TITLEBAR_SUBTITLE = "机械材料智能选型助手"
APP_TYPE = "机械材料辅助选型工具"
APP_SUBTITLE = "机械材料智能辅助选型软件"
APP_PLATFORM = "Windows 桌面端"
APP_STATUS = "正式版本"
APP_TAGLINE = "专注于机械材料辅助选型与工程决策。"

APP_ICON_DIR = Path(__file__).resolve().parent / "assets" / "icons"
APP_ICON_PNG = APP_ICON_DIR / "app_icon.png"
APP_ICON_ICO = APP_ICON_DIR / "app.ico"

APP_CHANGELOG = (
    f"{APP_DISPLAY_NAME} 版本更新说明\n"
    "\n"
    "本次更新\n"
    "· 版本号统一升级至 V3.1：窗口标题、自定义标题栏、侧栏、关于页与文档均由同一版本配置读取。\n"
    "· 全新应用图标：以齿轮、六边形与材料方块为元素的品牌图标，统一应用于窗口与任务栏图标、"
    "标题栏、侧栏品牌区及「关于」页面。\n"
    "· 全新「关于」页面：采用 Liquid Glass 冰川蓝灰风格，重新梳理品牌展示、软件简介、"
    "核心功能与版本信息，支持默认窗口与较小窗口自适应。\n"
    "\n"
    "说明\n"
    "· 本次更新不改变材料数据库、推荐算法、评分规则与现有业务流程，原有选型结果与数据文件保持兼容。\n"
)
