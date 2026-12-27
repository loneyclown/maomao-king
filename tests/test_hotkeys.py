import unittest
from unittest.mock import Mock, patch

from maomao.windows.hotkeys import GlobalHotkey
from maomao.ui.bridge import Bridge


class HotkeyTests(unittest.TestCase):
    def test_f6_registered_only_while_switch_enabled(self):
        clicker = Mock()
        clicker.status.side_effect = [dict(enabled=False), dict(enabled=True), dict(enabled=False)]
        hotkey = GlobalHotkey(Mock(), Mock(state="idle"), clicker)
        hotkey.stop = Mock()
        hotkey.stop.wait.side_effect = [False, False, False, True]
        user = Mock()
        messages = iter([False, True, False, False])
        def peek(pointer, *_):
            pointer._obj.wParam = 2
            return next(messages)
        user.PeekMessageW.side_effect = peek
        with patch("maomao.windows.hotkeys.ctypes.WinDLL", return_value=user):
            hotkey._run()
        self.assertEqual(user.RegisterHotKey.call_args_list, [unittest.mock.call(None, 1, 0x4003, 121),
                                                            unittest.mock.call(None, 2, 0x4000, 117)])
        clicker.toggle.assert_called_once()
        user.UnregisterHotKey.assert_any_call(None, 2)

    def test_global_chord_uses_windows_messages_and_survives_stop_failure(self):
        recorder = Mock(state="idle")
        callback = Mock(side_effect=[RuntimeError("disk error"), None])
        hotkey = GlobalHotkey(callback, recorder)
        user = Mock()
        hotkey.stop = Mock()
        hotkey.stop.wait.side_effect = [False, True]
        messages = iter([True, True, False])
        def peek(pointer, *_):
            pointer._obj.wParam = 1
            return next(messages)
        user.PeekMessageW.side_effect = peek
        with patch("maomao.windows.hotkeys.ctypes.WinDLL", return_value=user), self.assertLogs(level="ERROR"):
            hotkey._run()
        user.RegisterHotKey.assert_called_once_with(None, 1, 0x4003, 121)
        self.assertEqual(callback.call_count, 2)
        recorder.finish.assert_not_called()
        user.UnregisterHotKey.assert_called_once_with(None, 1)

    def test_f8_in_countdown_only_finishes_recording(self):
        recorder = Mock(state="countdown")
        callback = Mock()
        hotkey = GlobalHotkey(callback, recorder)
        hotkey.stop = Mock()
        hotkey.stop.wait.side_effect = [False, True]
        user = Mock()
        user.PeekMessageW.return_value = False
        user.GetAsyncKeyState.return_value = 0x8000
        with patch("maomao.windows.hotkeys.ctypes.WinDLL", return_value=user):
            hotkey._run()
        recorder.finish.assert_called_once()
        callback.assert_not_called()

    def test_registration_failure_is_reported_to_startup(self):
        hotkey = GlobalHotkey(Mock(), Mock())
        user = Mock()
        user.RegisterHotKey.return_value = False
        with patch("maomao.windows.hotkeys.ctypes.WinDLL", return_value=user), self.assertLogs(level="ERROR"):
            with self.assertRaisesRegex(RuntimeError, "Ctrl\\+Alt\\+F10"):
                hotkey.start()
            hotkey.close()
        user.UnregisterHotKey.assert_not_called()

    def test_all_modules_receive_stop_even_when_checkpoint_cleanup_fails(self):
        bridge = Bridge.__new__(Bridge)
        bridge._guard, bridge._automation, bridge._memory = Mock(), Mock(), Mock()
        bridge._chat = Mock()
        bridge._clicker = Mock()
        bridge._familiar = Mock()
        bridge._boss_drops = Mock()
        bridge._automation.stop.side_effect = PermissionError("checkpoint locked")
        result = bridge.stop_all()
        self.assertFalse(result["ok"])
        self.assertIn("checkpoint locked", result["error"])
        bridge._guard.stop.assert_called_once()
        bridge._clicker.close.assert_called_once()
        bridge._automation.actions.recorder.finish.assert_called_once()
        bridge._memory.stop.assert_called_once()
        bridge._chat.stop.assert_called_once()
        bridge._familiar.stop.assert_called_once()
        bridge._boss_drops.stop.set.assert_called_once()
