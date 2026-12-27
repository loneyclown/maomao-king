import threading
import unittest
from unittest.mock import Mock, call, patch

from maomao.actions.clicker import Clicker
from maomao.windows.control import InputGate


class ClickerTests(unittest.TestCase):
    def test_disabled_hotkey_does_not_start_worker(self):
        clicker = Clicker(InputGate())
        clicker.toggle()
        self.assertIsNone(clicker.worker)
        with self.assertRaises(ValueError):
            clicker.configure("true")

    def test_100_clicks_per_second_without_any_pointer_movement(self):
        clicker = Clicker(InputGate())
        clock = [0.]
        def sleep(seconds):
            clock[0] += seconds
            if clock[0] >= .999999:
                clicker.stop.set()
        native = Mock()
        with patch("maomao.actions.clicker.NativeInput", return_value=native), \
                patch("maomao.actions.clicker.time.monotonic", side_effect=lambda: clock[0]), \
                patch("maomao.actions.clicker.time.sleep", side_effect=sleep):
            clicker._run(0)
        self.assertEqual(native.mock_calls, [call.mouse("left", True), call.mouse("left", False)] * 100)
        self.assertAlmostEqual(clock[0], 1.)

    def test_failed_down_still_releases_button_and_input_lock(self):
        gate = InputGate()
        clicker = Clicker(gate)
        native = Mock()
        native.mouse.side_effect = [RuntimeError("input denied"), None]
        with patch("maomao.actions.clicker.NativeInput", return_value=native), self.assertLogs(level="ERROR"):
            clicker._run(0)
        self.assertEqual(native.mock_calls, [call.mouse("left", True), call.mouse("left", False)])
        self.assertIn("input denied", clicker.status()["message"])
        acquired = []
        def check_lock():
            acquired.append(gate.lock.acquire(blocking=False))
            if acquired[-1]:
                gate.lock.release()
        thread = threading.Thread(target=check_lock)
        thread.start()
        thread.join()
        self.assertEqual(acquired, [True])

    def test_disable_and_second_f6_stop_existing_worker(self):
        clicker = Clicker(InputGate())
        clicker.configure(True)
        clicker.worker = Mock()
        clicker.worker.is_alive.return_value = True
        clicker.toggle()
        self.assertTrue(clicker.stop.is_set())
        clicker.stop.clear()
        clicker.configure(False)
        self.assertTrue(clicker.stop.is_set())
        self.assertFalse(clicker.status()["enabled"])

    def test_recovery_prevents_clicks(self):
        gate = InputGate()
        gate.recovering.set()
        clicker = Clicker(gate)
        with patch("maomao.actions.clicker.NativeInput") as native:
            clicker._run(0)
        native.return_value.mouse.assert_not_called()

    def test_busy_input_does_not_queue_delayed_clicking(self):
        gate = InputGate()
        clicker = Clicker(gate)
        with gate.lock, patch("maomao.actions.clicker.NativeInput") as native:
            worker = threading.Thread(target=clicker._run, args=(0,))
            worker.start()
            worker.join(1)
            self.assertFalse(worker.is_alive())
        native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
