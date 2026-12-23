r"""
智哥选型 - 统一程序入口
用法：
  python run.py                  启动桌面界面
  python run.py --import-doc "C:\路径\材料文档.docx"   导入 DOCX 材料库
  python run.py --import-xls "C:\路径\500种材料属性表.xls"   导入 XLS 材料库
  python run.py --enrich         预览 DOCX 导入材料性能补全
  python run.py --enrich --apply 备份并应用 DOCX 材料性能补全
  python run.py --clean-db       预览历史数据清理
  python run.py --clean-db --apply  备份并应用历史数据清理
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

from version import APP_DISPLAY_NAME


def build_parser():
    parser = argparse.ArgumentParser(description=f"{APP_DISPLAY_NAME} - 机械材料智能选型辅助系统")
    parser.add_argument("--version", action="version", version=APP_DISPLAY_NAME)
    parser.add_argument("--import-doc", metavar="DOCX", help="导入 DOCX 材料文档")
    parser.add_argument("--import-xls", metavar="XLS", help="导入 XLS 材料属性表")
    parser.add_argument("--enrich", action="store_true", help="预览 DOCX 导入材料性能补全")
    parser.add_argument("--clean-db", action="store_true", help="预览历史脏数据清理")
    parser.add_argument("--apply", action="store_true", help="配合 --enrich 或 --clean-db 写库（自动备份）")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    db = ROOT / "data" / "materials.db"
    actions = [bool(args.import_doc), bool(args.import_xls), args.enrich, args.clean_db]
    if sum(actions) > 1:
        print("一次只能执行一个操作，请分开调用。", file=sys.stderr)
        return 2
    if args.apply and not (args.enrich or args.clean_db):
        print("--apply 需配合 --enrich 或 --clean-db 使用。", file=sys.stderr)
        return 2

    if args.import_doc:
        from data.import_data import import_docx
        print(import_docx(args.import_doc, str(db)))
        return 0

    if args.import_xls:
        from data.import_data import import_xls
        import_xls(args.import_xls, str(db))
        return 0

    if args.enrich:
        from data.enrich_docx_materials import main as enrich_main
        return enrich_main(apply=args.apply)

    if args.clean_db:
        from data.clean_database import clean_database
        clean_database(apply=args.apply)
        return 0

    from desktop import App
    App().mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
