from contextlib import contextmanager
import struct
import unittest
from unittest.mock import Mock, call, patch

from maomao import farming
from maomao.actions.background import MovementFocusBusy, MovementModalBusy
from maomao.chat.native import SnapshotChanged
from maomao.menu_pointer import MODAL_STACK
from maomao.windows.desktop import Cancelled, Changed


class FarmingTests(unittest.TestCase):
    def test_background_empty_focus_allows_keys_but_dialog_and_ui_focus_still_block(self):
        keys = farming.FarmingKeys.__new__(farming.FarmingKeys)
        keys.reader = Mock(base=0x140000000)
        keys.stop = Mock(is_set=Mock(return_value=False))
        keys._identity = Mock()
        keys.closed, keys.held = False, set()
        keys.manager, keys.root = 0x100000, 0x200000
        values = {keys.reader.base + MODAL_STACK: 0, keys.manager + 0x280: 0, keys.root + 0x30: 0}
        keys.reader.qword.side_effect = values.__getitem__
        keys.reader.read.return_value = bytes(4)
        keys.check()

        values[keys.manager + 0x280] = 0x300000
        with self.assertRaises(MovementFocusBusy):
            keys.check()

        values[keys.manager + 0x280] = 0
        values[keys.reader.base + MODAL_STACK] = 0x400000
        with self.assertRaises(MovementModalBusy):
            keys.check()

    def run_until(self, reader, clock, duration, report, timers, blocked_until=None):
        leased = False

        @contextmanager
        def lease():
            nonlocal leased
            leased = True
            if blocked_until is not None and 180 <= clock[0] < blocked_until:
                clock[0] = blocked_until
            try:
                yield
            finally:
                leased = False

        def wait(seconds):
            self.assertFalse(leased)
            clock[0] += seconds
            return clock[0] > duration

        reader.stop.wait.side_effect = wait
        with patch.object(farming.time, 'monotonic', side_effect=lambda: clock[0]), self.assertRaises(Cancelled):
            farming.monitor(reader, report, timers, lease)

    def test_attacks_once_per_interval_and_skips_unknown_position(self):
        reader = Mock()
        clock, samples, attacks = [0], [], []

        def position():
            if clock[0] == 300:
                raise SnapshotChanged('loading')
            return dict(map_id=123)

        reader.position.side_effect = position
        reader.character_identity.return_value = (42, '角色')
        with (patch.object(farming, 'RENEW_INTERVAL', 1000),
              patch.object(farming, 'reincarnation', side_effect=lambda _: samples.append(clock[0])),
              patch.object(farming, 'press', side_effect=lambda *_: attacks.append(clock[0])) as press):
            self.run_until(reader, clock, 601, Mock(), Mock())
        self.assertEqual(press.call_args_list, [call(reader, farming.ATTACK, 123, (42, '角色'))] * 2)
        self.assertEqual(attacks, [301, 601])
        self.assertEqual(samples, [0, 60, 120, 180, 240, 360, 420, 480, 540, 600])

    def test_specified_map_change_stops_before_pressing(self):
        reader = Mock()
        reader.position.side_effect = [dict(map_id=123), dict(map_id=124)]
        reader.character_identity.return_value = (42, '角色')
        reader.stop.wait.return_value = False
        with patch.object(farming, 'press') as press, self.assertRaisesRegex(Changed, '已离开指定地图'):
            farming.monitor(reader, Mock(), Mock(), lock_map=True)
        press.assert_not_called()

    def test_unchecked_map_change_continues_on_the_new_map_with_the_same_character(self):
        reader, clock = Mock(), [0]
        reader.position.side_effect = lambda: dict(map_id=123 if clock[0] < 60 else 124)
        reader.character_identity.side_effect = lambda: (42 if clock[0] < 60 else 43, '角色')
        with (patch.object(farming, 'reincarnation', return_value=None),
              patch.object(farming, 'press') as press):
            self.run_until(reader, clock, 180, Mock(), Mock())
        press.assert_called_once_with(reader, farming.RENEW, 124, (43, '角色'))

    def test_renews_at_three_minutes_and_confirms_the_new_expiry(self):
        reader, report = Mock(), Mock()
        clock, samples, timers = [0], [], Mock()
        reader.position.return_value = dict(map_id=123)
        reader.character_identity.return_value = (42, '角色')

        def read(_):
            samples.append(clock[0])
            if clock[0] <= 180:
                return 10000, int((660 - clock[0]) * 1000)
            if clock[0] == 190:
                return 669000, 659000

        with (patch.object(farming, 'reincarnation', side_effect=read),
              patch.object(farming, 'press') as press):
            self.run_until(reader, clock, 190, report, timers)
        press.assert_called_once_with(reader, farming.RENEW, 123, (42, '角色'))
        self.assertEqual(samples, [0, 60, 120, 180, 181, 190])
        self.assertIn(call(300, 660, '生效中'), timers.call_args_list)
        self.assertIn(call(300, None, '确认中'), timers.call_args_list)
        self.assertEqual(timers.call_args, call(300, 849, '生效中'))
        self.assertIn(call('已从内存确认轮回续上'), report.call_args_list)

    def test_both_due_keys_wait_for_other_task_and_do_not_replay_missed_intervals(self):
        reader, report = Mock(), Mock()
        clock, actions = [0], []
        reader.position.return_value = dict(map_id=123)
        reader.character_identity.return_value = (42, '角色')

        with (patch.object(farming, 'reincarnation', return_value=None),
              patch.object(farming, 'press', side_effect=lambda _, key, *_args: actions.append((clock[0], key)))):
            self.run_until(reader, clock, 705, report, Mock(), blocked_until=405)
        self.assertEqual(actions, [(405, farming.ATTACK), (405, farming.RENEW),
                                   (585, farming.RENEW), (705, farming.ATTACK)])

    def test_reads_observed_reincarnation_timer_and_rejects_torn_sample(self):
        reader = Mock(base=0x140000000)
        user, stage, app, node, summon = 0x100000, 0x200000, 0x300000, 0x400000, 0x500000
        pointers = {
            reader.base + farming.LOCAL_USER: user,
            reader.base + farming.CURRENT_STAGE: stage,
            reader.base + farming.GAME_APP: app,
            user: reader.base + farming.USER_VTABLE,
            stage + 0x1C8: 0x210000,
            app: reader.base + farming.GAME_APP_VTABLE,
            summon: reader.base + farming.SUMMON_VTABLE,
        }
        timer = summon + 0x458
        data = {
            user + farming.SUMMON_LIST: struct.pack('<QQ', node, node),
            node - 0x20: struct.pack('<Q32xQ', 0, summon),
            summon + 0x40C: bytes.fromhex('fd df c4 04'),
            timer: bytes.fromhex('74 65 17 06 00 00 00 00 94 77 21 06'),
            app + 0x68: struct.pack('<I', 102851596),
        }
        reader.qword.side_effect = pointers.__getitem__
        reader.read.side_effect = lambda address, size: data[address][:size]
        self.assertEqual(farming.reincarnation(reader), (102856596, 5000))

        data[app + 0x68] = struct.pack('<I', 102856596)
        self.assertIsNone(farming.reincarnation(reader))

        def unstable_read(address, size):
            raw = data[address][:size]
            if address == timer:
                data[timer] = struct.pack('<I4xI', 102856000, 103516000)
            return raw

        reader.read.side_effect = unstable_read
        with self.assertRaises(SnapshotChanged):
            farming.reincarnation(reader)
