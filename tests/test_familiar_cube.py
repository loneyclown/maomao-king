"""Cube snapshots from a live sample; execution and stop checks stay offline."""
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from maomao.chat.native import SnapshotChanged
from maomao.familiar.cube import CubeReader, CubeExecutor, CUBE_WINDOW
from maomao.windows.desktop import Changed, Cancelled
from tests.test_familiar_background import Memory


SAMPLE = json.loads((Path(__file__).parent / 'fixtures/familiar-cube-memory.json').read_text(encoding='utf-8'))


def reader():
    memory = Memory()
    for span in SAMPLE['reads']:
        memory.write(span['address'], bytes.fromhex(span['data']))
    value = object.__new__(CubeReader)
    value.base, value.read, value.checkpoint = memory.base, memory.read, Mock()
    return value, memory


def executor():
    value = object.__new__(CubeExecutor)
    value.reader = Mock()
    value.reader.base = 0x140000000
    value.reader.poll.return_value = deepcopy(SAMPLE['result'])
    value.check, value.wait, value.input_ready = Mock(), Mock(), Mock(return_value=True)
    return value


def three_final(snapshot):
    return len(snapshot['options']) == 3 and all(o['stat_type'] == 59 for o in snapshot['options'])


class CubeReaderTests(unittest.TestCase):
    def test_live_snapshot_reads_target_options_and_secure_quantity(self):
        r, _ = reader()
        self.assertEqual(r.poll(), SAMPLE['result'])

    def test_wrong_window_and_grade_are_not_empty_results(self):
        for field in ('window', 'grade'):
            r, memory = reader()
            window = r.qword(r.base + CUBE_WINDOW)
            if field == 'window':
                memory.put(window, 123)
            else:
                memory.write(r.qword(window + 0x13A8) + 0x35, b'\x03')
            with self.assertRaises(SnapshotChanged):
                r.poll()

    def test_secure_quantity_corruption_is_not_zero(self):
        r, memory = reader()
        context = r.qword(r.base + 0x95D34C0)
        array = r.qword(r.qword(context + 0x2410) + 0x510)
        item = r.qword(array + SAMPLE['result']['cube_slot'] * 16 + 8)
        memory.write(item + 0x55, bytes(4))
        with self.assertRaises((SnapshotChanged, ValueError)):
            r.poll()

    def test_item_validation_error_names_cube_field_not_map(self):
        r, memory = reader()
        context = r.qword(r.base + 0x95D34C0)
        array = r.qword(r.qword(context + 0x2410) + 0x510)
        item = r.qword(array + SAMPLE['result']['cube_slot'] * 16 + 8)
        field = item + 0x20
        memory.write(field + 4, bytes([r.read(field + 4, 1)[0] ^ 1]))
        with self.assertRaisesRegex(SnapshotChanged, '萌兽方块物品编号正在更新'):
            r.poll()

    def test_missing_special_override_falls_back_to_normal(self):
        r, memory = reader()
        table, head, buckets = 0x20000, 0x21000, 0x22000
        memory.put(r.base + 0x9A265A0, table)
        memory.put(table + 8, head)
        memory.put(table + 24, buckets)
        memory.put(buckets, head)
        memory.put(buckets + 8, head)
        self.assertEqual(r.option(40021, True), r.option(40021, False))

    def test_live_special_final_damage_uses_higher_definition(self):
        r, _ = reader()
        self.assertEqual(r.option(40016, False), SAMPLE['normal_final'])
        self.assertEqual(r.option(40016, True), SAMPLE['special_final'])
        self.assertEqual((SAMPLE['normal_final']['value'], SAMPLE['special_final']['value']), (20, 25))


class CubeModalTests(unittest.TestCase):
    def setup_modal(self):
        r = Memory()
        manager, address, head, window = 0x20000, 0x30000, 0x40000, 0x50000
        r.put(r.base + 0x95D4098, manager)
        r.put(r.base + 0x9A03F60, head)
        r.put(head, address)
        r.put(address, r.base + 0x8420598)
        r.write(address + 0x3C, struct.pack('<I', 35848))
        r.write(address + 0x3A8, struct.pack('<2i', 1, 0))
        r.put(manager + 0x280, address + 8)
        r.put(manager + 0x288, window + 8)
        r.poll = Mock(return_value=deepcopy(SAMPLE['result']))
        e = object.__new__(CubeExecutor)
        e.reader, e.window, e.check = r, window, Mock()
        return e, r, manager, address

    def test_background_focus_can_differ_from_hover(self):
        e, _, _, address = self.setup_modal()
        self.assertEqual(e.confirmation()['address'], address)

    def test_callback_ended_wrong_style_or_other_focus_is_rejected(self):
        for offset in (0x254, 0x2B8, 0x2C8, 0x3AC):
            e, r, _, address = self.setup_modal()
            r.write(address + offset, struct.pack('<I', 1))
            with self.assertRaises(SnapshotChanged):
                e.confirmation()
        e, r, manager, _ = self.setup_modal()
        r.put(manager + 0x280, 0x99999)
        with self.assertRaises(SnapshotChanged):
            e.confirmation()

    def test_confirm_writes_only_return_then_end_once(self):
        e, r, _, address = self.setup_modal()
        expected = e.confirmation()
        e.pending = ('open', expected)
        writes = []
        guard = Mock()
        before_commit = Mock(side_effect=lambda: self.assertEqual(writes, []))

        def write(reader, handle, where, number):
            writes.append((where, number))
            reader.write(where, struct.pack('<i', number))

        with patch('maomao.familiar.background.DialogClient._write_handle', return_value=nullcontext(1)), patch(
                'maomao.familiar.background.DialogClient._write_int', side_effect=write):
            e.submit('open_confirm', expected['result'], guard, before_commit=before_commit)
            with self.assertRaises(Changed):
                e.submit('open_confirm', expected['result'], Mock(), before_commit=before_commit)
        self.assertEqual(guard.call_count, 2)
        before_commit.assert_called_once_with()
        self.assertEqual(writes, [(address + 0x250, 6), (address + 0x254, 1)])

    def test_read_retry_cannot_publish_completion_after_modal_changes(self):
        e,r,manager,address=self.setup_modal()
        expected=e.confirmation()
        e.pending=('open',expected)
        writes=[]
        def observe(read):
            result=read()
            if r.read(address+0x250,4)==struct.pack('<i',6):
                r.put(manager+0x280,0)
            return result
        e.observe=observe
        def write(reader,handle,where,number):
            writes.append((where,number))
            reader.write(where,struct.pack('<i',number))
        with patch('maomao.familiar.background.DialogClient._write_handle',return_value=nullcontext(1)), patch(
                'maomao.familiar.background.DialogClient._write_int',side_effect=write):
            with self.assertRaises(Changed):
                e.submit('open_confirm',expected['result'],Mock())
        self.assertEqual(writes,[(address+0x250,6)])


class CubeLoopTests(unittest.TestCase):
    def test_transient_observation_is_retried_without_repeating_action(self):
        e = executor()
        read = Mock(side_effect=[SnapshotChanged('萌兽方块物品编号正在更新'), {'remaining':100}])
        self.assertEqual(e.observe(read), {'remaining':100})
        self.assertEqual(read.call_count, 2)
        e.wait.assert_called_once_with(.02)

    def test_persistent_or_identity_errors_are_not_blindly_retried(self):
        e = executor()
        read = Mock(side_effect=SnapshotChanged('坏的校验'))
        with patch('maomao.familiar.cube.time.monotonic', side_effect=[0,.5,1.1]):
            with self.assertRaisesRegex(SnapshotChanged,'持续未稳定.*坏的校验'):
                e.observe(read)
        self.assertEqual(read.call_count,2)
        read = Mock(side_effect=Changed('目标已改变'))
        with self.assertRaises(Changed):
            e.observe(read)
        read.assert_called_once()

    def test_limit_and_target_stop_before_next_reset(self):
        for limit, hit_at, expected in ((1000, 3, 3), (2, 3, 2), (1000, None, 1000)):
            e = executor()

            def reroll(original, guard, *, before_confirm=None):
                guard()
                current = deepcopy(original)
                current['remaining'] -= 1
                count = SAMPLE['result']['remaining'] - current['remaining']
                if count == hit_at:
                    current['options'] = [dict(stat_type=59)] * 3
                e.reader.poll.return_value = current
                return current

            e.reroll = Mock(side_effect=reroll)
            result = e.run(SAMPLE['result']['remaining'] - limit, three_final, Mock())
            self.assertEqual(result['result']['remaining'], SAMPLE['result']['remaining'] - expected)
            self.assertEqual(e.reroll.call_count, expected)

    def test_existing_three_final_does_not_consume(self):
        e = executor()
        e.reader.poll.return_value['options'] = [dict(stat_type=59)] * 3
        e.reroll = Mock()
        self.assertTrue(e.run(0, three_final, Mock())['matched'])
        e.reroll.assert_not_called()

    def test_duplicate_options_with_one_cube_consumed_are_success(self):
        e = executor()
        original = deepcopy(SAMPLE['result'])
        e.reader.poll.return_value['remaining'] -= 1
        e.submit = Mock()
        self.assertEqual(e.reroll(original, Mock())['options'], original['options'])
        self.assertEqual(e.reader.poll.call_count, 7)
        self.assertEqual(e.submit.call_count, 2)

    def test_delayed_options_are_confirmed_instead_of_previous_round_lines(self):
        e = executor()
        original = deepcopy(SAMPLE['result'])
        debit = dict(original, remaining=original['remaining'] - 1)
        refreshed = dict(debit, options=[dict(id=40016, stat_type=59)] * 3)
        e.reader.poll.side_effect = [debit] * 5 + [refreshed] * 2
        e.submit = Mock()
        self.assertEqual(e.reroll(original, Mock()), refreshed)
        self.assertEqual(e.reader.poll.call_count, 7)
        self.assertEqual(e.submit.call_count, 2)

    def test_confirmed_result_does_not_wait_for_keyboard_focus(self):
        e = executor()
        original = deepcopy(SAMPLE['result'])
        e.reader.poll.return_value['remaining'] -= 1
        e.input_ready.return_value = False
        e.submit = Mock()
        self.assertEqual(e.reroll(original, Mock())['remaining'], original['remaining'] - 1)
        e.input_ready.assert_not_called()
        self.assertEqual(e.submit.call_count, 2)

    def test_unconfirmed_quantity_timeout_explains_last_observation(self):
        e = executor()
        e.submit = Mock()
        with patch('maomao.familiar.cube.time.monotonic', side_effect=[0, 1, 11]):
            with self.assertRaisesRegex(TimeoutError, '扣量=0.*尚未确认实际扣除'):
                e.reroll(deepcopy(SAMPLE['result']), Mock())
        self.assertEqual(e.submit.call_count, 2)

    def test_wrong_quantity_or_changed_target_stops_without_resend(self):
        for key, change in (('remaining', -2), ('serial', 1)):
            e = executor()
            original = deepcopy(SAMPLE['result'])
            e.reader.poll.return_value[key] += change
            e.submit = Mock()
            with self.assertRaises(Changed):
                e.reroll(original, Mock())
            self.assertEqual(e.submit.call_count, 2)

    def test_timeout_and_cancel_never_repeat(self):
        e = executor()
        e.submit = Mock()
        with patch('maomao.familiar.cube.time.monotonic', side_effect=[0, 11]):
            with self.assertRaises(TimeoutError):
                e.reroll(deepcopy(SAMPLE['result']), Mock())
        self.assertEqual(e.submit.call_count, 2)
        e.reroll = Mock(side_effect=Cancelled())
        with self.assertRaises(Cancelled):
            e.run(0, three_final, Mock())
        self.assertEqual(e.reroll.call_count, 1)
