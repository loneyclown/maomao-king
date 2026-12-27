import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from maomao.memory.service import DEFAULT, GB, MB, MemoryService, validate
from maomao.ui.bridge import Bridge
from maomao.memory.widget import register_widgets
from maomao.widgets import WidgetRegistry


class MemoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.service = MemoryService(Path(directory.name))
        self.addCleanup(self.service.close)
        self.snapshot = {"available": 10 * GB, "total": 32 * GB, "processes": [
            {"pid": 123, "working_set": 9000 * MB, "private": 10000 * MB, "error": ""}]}
        sample = patch("maomao.memory.service.native.sample", side_effect=lambda: deepcopy(self.snapshot))
        trim = patch("maomao.memory.service.native.trim")
        sample.start()
        self.trim = trim.start()
        self.addCleanup(sample.stop)
        self.addCleanup(trim.stop)

    def test_threshold_cooldown_and_manual_bypass(self):
        self.service.release(False)
        self.trim.assert_called_once_with(123)
        self.service.release(False)
        self.trim.assert_called_once()
        self.service.release()
        self.assertEqual(self.trim.call_count, 2)
        self.service.release(False)
        self.assertEqual(self.trim.call_count, 2)

    def test_idle_logs_values_and_heartbeat_without_five_second_spam(self):
        self.snapshot["processes"][0]["working_set"] = 2000 * MB
        with patch("maomao.memory.service.time.monotonic", return_value=100) as clock:
            self.service.release(False)
            message = self.service.logs[-1]
            self.assertIn("系统可用 10.00 GB", message)
            self.assertIn("PID 123：工作集 2000.0 MB", message)
            self.assertIn("未达到", message)
            clock.return_value = 105
            self.service.release(False)
            self.assertEqual(len(self.service.logs), 1)
            clock.return_value = 160
            self.service.release(False)
            self.assertEqual(len(self.service.logs), 2)
            self.snapshot["processes"] = []
            clock.return_value = 165
            self.service.release(False)
            self.assertIn("未找到 MapleStory.exe", self.service.logs[-1])

    def test_cooldown_logs_remaining_time_and_small_process_reason(self):
        with patch("maomao.memory.service.time.monotonic", return_value=100):
            self.service.last_trim = 40
            self.service.release(False)
            self.assertIn("冷却中，剩余 120 秒", self.service.logs[-1])
            self.trim.assert_not_called()
            self.service.last_trim = float("-inf")
            self.snapshot["processes"][0]["working_set"] = 1000 * MB
            self.service.release(False)
            self.assertIn("不足 1500 MB，跳过", self.service.logs[-1])

    def test_success_logs_trigger_and_observed_before_after(self):
        def trim(pid):
            self.snapshot["processes"][0]["working_set"] = 200 * MB
            self.snapshot["available"] = 12 * GB
        self.trim.side_effect = trim
        self.service.release(False)
        messages = "\n".join(self.service.logs)
        self.assertIn("工作集达到 8000 MB", messages)
        self.assertIn("9000.0 → 200.0 MB，观测减少 8800.0 MB", messages)
        self.assertIn("成功 1/1 个；系统可用 10.00 → 12.00 GB", messages)

    def test_successful_trim_with_missing_after_sample_does_not_invent_freed_bytes(self):
        self.trim.side_effect = lambda pid: self.snapshot["processes"].clear()
        self.service.release()
        messages = "\n".join(self.service.logs)
        self.assertIn("手动强制释放", messages)
        self.assertIn("进程已退出或无法读取释放后工作集", messages)
        self.assertNotIn("观测减少", messages)

    def test_available_condition_and_small_process_skip(self):
        self.snapshot["processes"][0]["working_set"] = 2000 * MB
        self.service.release(False)
        self.trim.assert_not_called()
        self.snapshot["available"] = GB
        self.service.release(False)
        self.trim.assert_called_once_with(123)
        self.snapshot["processes"][0]["working_set"] = 1000 * MB
        self.service.release()
        self.trim.assert_called_once()

    def test_three_ineffective_attempts_stop_auto(self):
        self.service.running = True
        self.snapshot["available"] = GB
        for _ in range(3):
            self.service.last_trim = float("-inf")
            self.service.release(False)
        self.assertFalse(self.service.running)
        self.assertEqual(self.trim.call_count, 3)
        self.assertTrue(any("重启" in log for log in self.service.logs))

    def test_three_rapid_rebounds_stop_during_cooldown_and_reach_dashboard(self):
        self.service.running = True
        self.snapshot["processes"][0].update(working_set=16000 * MB, private=18000 * MB, started_at=1)
        def trim(pid):
            self.snapshot["processes"][0]["working_set"] = 300 * MB
            self.snapshot["available"] = 12 * GB
        self.trim.side_effect = trim
        with patch("maomao.memory.service.time.monotonic", return_value=0) as clock:
            for round in range(3):
                clock.return_value = round * 180
                self.snapshot["processes"][0]["working_set"] = 16000 * MB
                self.service.release(False)
                self.assertTrue(self.service.running)
                self.snapshot["processes"][0]["working_set"] = 16000 * MB
                clock.return_value += 60
                self.service.release(False)
                self.assertEqual(self.service._rebound_runs, round + 1)
                self.service.release(False)
                self.assertEqual(self.service._rebound_runs, round + 1)
            self.assertFalse(self.service.running)
            self.assertEqual(self.trim.call_count, 3)
            messages = "\n".join(self.service.logs)
            self.assertIn("60 秒快速回涨", messages)
            self.assertIn("私有提交 18000.0 → 18000.0 MB", messages)
            registry = WidgetRegistry(self.service.store.path.parent)
            register_widgets(registry, self.service)
            state = registry.snapshots()["widgets"]["memory.overview"]
            self.assertIn("连续 3 轮快速回涨", state["message"])
            self.assertFalse(state["active"])
            self.service.release()
            self.assertEqual(self.trim.call_count, 4)

    def test_sustained_improvement_resets_rebound_count(self):
        self.service.running = True
        self.service._rebound_runs = 2
        self.trim.side_effect = lambda pid: self.snapshot["processes"][0].update(working_set=300 * MB)
        with patch("maomao.memory.service.time.monotonic", return_value=0) as clock:
            self.service.release(False)
            clock.return_value = 95
            self.service.release(False)
            self.assertEqual(self.service._rebound_runs, 0)
            self.assertTrue(self.service.running)
            self.trim.assert_called_once()

    def test_replaced_or_unreadable_process_does_not_count_as_rebound(self):
        self.service.running = True
        self.snapshot["processes"][0]["started_at"] = 1
        self.trim.side_effect = lambda pid: self.snapshot["processes"][0].update(working_set=300 * MB)
        with patch("maomao.memory.service.time.monotonic", return_value=0) as clock:
            self.service.release(False)
            self.snapshot["processes"][0].update(working_set=16000 * MB, error="unreadable")
            clock.return_value = 5
            self.service.release(False)
            self.assertEqual(self.service._rebound_runs, 0)
            self.snapshot["processes"][0].update(error="", started_at=2)
            clock.return_value = 10
            self.service.release(False)
            self.assertEqual(self.service._rebound_runs, 0)
            self.assertTrue(self.service.running)

    def test_no_game_does_not_count_as_failed_cleanup(self):
        self.snapshot["available"] = GB
        self.snapshot["processes"] = []
        for _ in range(4):
            self.service.release(False)
        self.assertEqual(self.service.failures, 0)
        self.assertEqual(self.service.last_trim, float("-inf"))

    def test_permission_failure_is_logged_and_cooled_down(self):
        self.trim.side_effect = OSError(5, "Access denied")
        self.service.release(False)
        self.service.release(False)
        self.trim.assert_called_once()
        self.assertTrue(any("管理员" in log for log in self.service.logs))

    def test_config_persistence_validation_and_explicit_start(self):
        config = dict(DEFAULT, working_set_mb=10000, available_gb=8, cooldown_minutes=10)
        saved = self.service.save(config, "")
        self.assertEqual(self.service.store.read(), saved)
        with self.assertRaises(ValueError):
            self.service.save(config, "")
        for key, value in (("working_set_mb", True), ("available_gb", float("nan")),
                           ("cooldown_minutes", 0), ("use_available", 1)):
            with self.assertRaises(ValueError):
                validate(dict(DEFAULT, **{key: value}))
        self.service.save(dict(config, use_working_set=False, use_available=False), saved["revision"])
        with self.assertRaises(ValueError):
            self.service.start()
        self.assertFalse(self.service.running)

    def test_residual_only_mode_reads_legacy_config_and_stops(self):
        legacy = {key: value for key, value in DEFAULT.items() if key != "clean_residual"}
        self.assertFalse(validate(legacy)["clean_residual"])
        self.service.save(dict(legacy, clean_residual=True, use_working_set=False, use_available=False), "")
        with self.assertRaisesRegex(ValueError, "MapleStory"):
            self.service.start()
        self.service.game_exe = lambda: r"C:\Game\MapleStory.exe"
        with patch.object(self.service._shutdown, "wait", return_value=True), \
                patch.object(self.service._residual, "check", return_value=True) as check, \
                patch("maomao.memory.service.threading.Thread"):
            self.service.start()
            self.service._run()
            check.assert_called_once_with(self.service.game_exe(), self.service._log)
            state = self.service.status()
            self.assertTrue(state["running"] and state["cleaning_residual"])
            self.assertFalse(state["releasing"])
            self.trim.assert_not_called()
            self.service.stop()
            self.service._run()
            check.assert_called_once()
            self.assertFalse(self.service.status()["running"])
            self.service._worker = None

    def test_start_stop_worker_without_guard_and_close(self):
        with patch("maomao.memory.service.threading.Thread") as thread:
            worker = Mock()
            thread.return_value = worker
            self.service.start()
            self.service.start()
            worker.start.assert_called_once()
            with self.assertRaises(ValueError):
                self.service.save(DEFAULT, "")
            self.service.stop()
            self.service.start()
            worker.start.assert_called_once()
            self.service.close()
            self.assertFalse(self.service.running)
            worker.join.assert_called_once()
            with self.assertRaises(ValueError):
                self.service.start()
            self.service._worker = None

    def test_stopping_guard_does_not_stop_memory(self):
        guard, memory = Mock(), Mock()
        automation = Mock()
        automation.store.path = self.service.store.path.parent / "automation.json"
        bridge = Bridge(guard, Mock(), Mock(), automation, memory)
        self.assertTrue(bridge.stop_guard()["ok"])
        guard.stop.assert_called_once()
        memory.close.assert_not_called()
        memory.stop.assert_not_called()
        bridge._close_app()
        memory.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
