from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import psutil
import win32event

from maomao.memory import residual
from maomao.windows.process import terminate_process


class ResidualProcessTests(unittest.TestCase):
    game = r"C:\Game\MapleStory.exe"
    pid = 123

    def setUp(self):
        self.process = Mock(pid=self.pid)
        self.process.exe.return_value = self.game
        self.process.create_time.return_value = 100
        self.process.num_threads.return_value = 2
        self.process.parent.return_value = None
        self.process.net_connections.return_value = []
        self.owners = set()
        self.log = Mock()
        self.monitor = residual.ResidualMonitor()

    def patch(self, target, **kwargs):
        patcher = patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_continuous_confirmation_restarts_after_activity_and_pid_reuse(self):
        self.patch("maomao.memory.residual.running_processes", return_value=[self.process])
        self.patch("maomao.memory.residual.window_pids", return_value=self.owners)
        self.patch("psutil.Process", return_value=self.process)
        self.patch("win32ts.ProcessIdToSessionId", return_value=3)
        clock = self.patch("maomao.memory.residual.time.monotonic")
        self.patch("maomao.memory.residual.time.time", return_value=1000)
        terminate = self.patch("maomao.memory.residual.terminate", return_value=True)

        for clock.return_value in range(0, 91, 5):
            if clock.return_value == 30:
                self.owners.add(self.pid)
            elif clock.return_value == 35:
                self.owners.clear()
            elif clock.return_value == 65:
                self.process.net_connections.return_value = [SimpleNamespace(status=psutil.CONN_ESTABLISHED)]
            elif clock.return_value == 70:
                self.process.net_connections.return_value = []
            elif clock.return_value == 90:
                self.process.create_time.return_value = 200
            self.assertFalse(self.monitor.check(self.game, self.log))
        terminate.assert_not_called()

        for clock.return_value in range(95, 155, 5):
            self.assertEqual(self.monitor.check(self.game, self.log), clock.return_value == 150)
        terminate.assert_called_once_with((self.pid, 200), residual.path_key(self.game), 3, False)
        self.assertIn("已结束", self.log.call_args.args[0])

    def test_threads_startup_and_parent_protect_unseen_processes(self):
        with patch("maomao.memory.residual.time.time", return_value=200):
            self.assertFalse(residual.is_residual(self.process, False))
        self.process.parent.return_value = Mock()
        self.assertFalse(residual.is_residual(self.process, False))
        self.assertTrue(residual.is_residual(self.process, True))
        self.process.num_threads.return_value = 0
        self.assertFalse(residual.is_residual(self.process, True))

    def test_terminate_revalidates_pinned_identity_path_session_and_windows(self):
        handle = Mock()
        self.patch("win32api.OpenProcess", return_value=handle)
        kill = self.patch("win32api.TerminateProcess")
        wait = self.patch("win32event.WaitForSingleObject", return_value=win32event.WAIT_TIMEOUT)
        self.patch("psutil.Process", return_value=self.process)
        session = self.patch("win32ts.ProcessIdToSessionId", return_value=3)
        self.patch("maomao.memory.residual.window_pids", return_value=self.owners)
        expected = residual.path_key(self.game)

        self.assertFalse(residual.terminate((self.pid, 99), expected, 3, False))
        self.assertFalse(residual.terminate((self.pid, 100), "other.exe", 3, False))
        session.return_value = 4
        self.assertFalse(residual.terminate((self.pid, 100), expected, 3, False))
        session.return_value = 3
        self.owners.add(self.pid)
        self.assertFalse(residual.terminate((self.pid, 100), expected, 3, False))
        kill.assert_not_called()

        self.owners.clear()
        wait.side_effect = [win32event.WAIT_TIMEOUT, win32event.WAIT_OBJECT_0]
        self.assertTrue(residual.terminate((self.pid, 100), expected, 3, False))
        kill.assert_called_once_with(handle, 0)
        self.assertEqual(handle.Close.call_count, 5)

    def test_manual_termination_cannot_report_success_without_confirming_exit(self):
        handle = Mock()
        self.patch("win32api.OpenProcess", return_value=handle)
        kill = self.patch("win32api.TerminateProcess")
        wait = self.patch("win32event.WaitForSingleObject", return_value=win32event.WAIT_TIMEOUT)
        self.patch("psutil.Process", return_value=self.process)
        self.patch("win32ts.ProcessIdToSessionId", return_value=3)
        with self.assertRaisesRegex(TimeoutError, "未确认进程退出"):
            terminate_process((self.pid, 100), residual.path_key(self.game), 3)
        kill.assert_called_once_with(handle, 0)
        wait.assert_called_with(handle, 5000)
        handle.Close.assert_called_once()
