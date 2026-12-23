import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run


class RunCliTests(unittest.TestCase):
    def test_enrich_preview_is_clean_and_read_only(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = run.main(["--enrich"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("材料更新 0 行", out)
        self.assertIn("预览模式", out)

    def test_clean_db_preview_is_clean(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = run.main(["--clean-db"])
        self.assertEqual(code, 0)
        self.assertIn("需要更新的行: 0", buf.getvalue())

    def test_apply_requires_maintenance_action(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = run.main(["--apply"])
        self.assertEqual(code, 2)
        self.assertIn("--apply", err.getvalue())

    def test_multiple_actions_rejected(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = run.main(["--enrich", "--clean-db"])
        self.assertEqual(code, 2)
        self.assertIn("一次只能执行一个操作", err.getvalue())


if __name__ == "__main__":
    unittest.main()
