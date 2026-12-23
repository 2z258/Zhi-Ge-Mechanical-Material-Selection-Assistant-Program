import queue
import unittest
from unittest.mock import Mock, patch

import desktop


class DesktopRecommendTests(unittest.TestCase):
    def test_recommend_starts_worker_directly(self):
        request = {"part_type": "轴"}
        app = Mock(spec=["_req", "_pending_req", "_set_busy", "_res_q", "_poll_res"])
        app._req.return_value = request
        app._res_q = queue.Queue()

        with patch.object(desktop.threading, "Thread") as thread:
            with patch.object(desktop, "recommend", return_value=([], [], [], {})) as engine:
                thread.side_effect = lambda *, target, daemon: Mock(start=target)
                desktop.App.recommend(app)

        self.assertEqual(app._pending_req, request)
        app._set_busy.assert_called_once_with(True)
        engine.assert_called_once_with(str(desktop.DB), str(desktop.WEIGHTS), request)
        self.assertTrue(app._res_q.get_nowait()["ok"])
        app._poll_res.assert_called_once_with()
