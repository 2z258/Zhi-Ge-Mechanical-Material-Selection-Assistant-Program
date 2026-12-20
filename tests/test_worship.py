import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import desktop


class WorshipTests(unittest.TestCase):
    def test_worship_copy(self):
        self.assertEqual(desktop.WORSHIP_TITLE, "请膜拜智哥")
        self.assertEqual(desktop.WORSHIP_BUTTON, "点击开始膜拜")
        self.assertEqual(desktop.WORSHIP_FAIL_TEXT, "你膜拜的不够虔诚")
        self.assertEqual(desktop.WORSHIP_RETRY, "重新膜拜")

    def test_probability_is_configured_between_zero_and_one(self):
        self.assertGreater(desktop.WORSHIP_PROBABILITY, 0)
        self.assertLess(desktop.WORSHIP_PROBABILITY, 1)

    def test_insufficient_boundary(self):
        self.assertTrue(desktop.worship_insufficient(0.0))
        self.assertTrue(desktop.worship_insufficient(desktop.WORSHIP_PROBABILITY - 0.0001))
        self.assertFalse(desktop.worship_insufficient(desktop.WORSHIP_PROBABILITY))
        self.assertFalse(desktop.worship_insufficient(0.999))

    def test_omitted_roll_uses_random(self):
        with patch.object(desktop.random, "random", return_value=0.0):
            self.assertTrue(desktop.worship_insufficient())
        with patch.object(desktop.random, "random", return_value=0.999):
            self.assertFalse(desktop.worship_insufficient())


if __name__ == "__main__":
    unittest.main()
