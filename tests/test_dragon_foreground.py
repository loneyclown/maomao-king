import threading
import unittest
from unittest.mock import Mock, call, patch

from maomao.familiar.input import ForegroundUnavailable
from maomao.party.dragon_foreground import DragonForegroundIO
from maomao.party.dragon_rider import DragonRider, MAPS


class DragonForegroundTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.size = dict(hwnd=7, width=1920, height=1080, dpi=96)
        self.reader = Mock(base=0, process_identity=(99, 1.0))
        self.reader.position.return_value = {'map_id': MAPS[0]}
        self.reader.qword.return_value = 0
        self.native = Mock()
        module = 'maomao.party.dragon_foreground'
        self.enterContext(patch(module+'.geometry', return_value=self.size))
        self.enterContext(patch('maomao.party.pirate.geometry', return_value=self.size))
        self.enterContext(patch(module+'.NativeInput', return_value=self.native))
        self.foreground = self.enterContext(patch(module+'.win32gui.GetForegroundWindow', return_value=7))
        self.enterContext(patch(module+'.foreground_pid', return_value=100))
        self.pressed = self.enterContext(patch(module+'.win32api.GetAsyncKeyState', return_value=0))
        self.io = DragonForegroundIO(self.reader, MAPS[0], self.stop, Mock())

    def test_switching_away_releases_the_held_key_before_handoff(self):
        with self.assertRaises(ForegroundUnavailable):
            with self.io.motion() as keys:
                keys.key(0x27, True)
                self.foreground.return_value = 10
                keys.key(0x70, True)
        self.assertEqual(self.native.key.call_args_list, [call(0x27, True, 0, False), call(0x27, False, 0, False)])

    def test_modifier_prevents_foreground_input(self):
        self.pressed.side_effect = lambda key: 0x8000 if key == 0x12 else 0
        with self.assertRaises(ForegroundUnavailable):
            with self.io.motion():
                self.fail('Alt+Tab must interrupt before sending input')
        self.native.key.assert_not_called()

    def test_foreground_npc_click_uses_calibrated_client_point(self):
        module = 'maomao.party.dragon_foreground.win32gui'
        with (patch(module+'.ClientToScreen', return_value=(644, 802)) as point,
              patch(module+'.GetCursorPos', return_value=(644, 802)),
              patch(module+'.WindowFromPoint', return_value=7),
              patch(module+'.GetAncestor', return_value=7)):
            self.io.click_entry(544, 702, self.size)
        point.assert_called_with(7, (544, 702))
        self.native.move.assert_called_once_with(644, 802)
        self.assertEqual(self.native.mouse.call_args_list, [call('left', True), call('left', False)])

    def test_focus_switch_after_moving_cursor_never_publishes_mouse_down(self):
        module = 'maomao.party.dragon_foreground.win32gui'
        self.native.move.side_effect = lambda *_: setattr(self.foreground, 'return_value', 10)
        with (patch(module+'.ClientToScreen', return_value=(644, 802)),
              patch(module+'.WindowFromPoint', return_value=7),
              patch(module+'.GetAncestor', return_value=7)):
            with self.assertRaises(ForegroundUnavailable):
                self.io.click_entry(544, 702, self.size)
        self.native.mouse.assert_not_called()

    def test_route_selects_backend_after_each_focus_handoff(self):
        route = DragonRider(self.reader, self.stop, Mock(), adaptive=True)
        with (patch('maomao.party.dragon_rider.foreground_pid', side_effect=[99, 100]),
              patch('maomao.party.dragon_rider.PirateIO') as background):
            route.bind(MAPS[0])
            self.assertIsInstance(route.io, DragonForegroundIO)
            route.bind(MAPS[0])
            self.assertIs(route.io, background.return_value)
