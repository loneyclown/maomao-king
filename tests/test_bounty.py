import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from maomao import bounty
from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.chat.native import SnapshotChanged
from maomao.chat.service import ChatService
from maomao.windows.control import InputGate
from maomao.windows.desktop import Changed


NOTICE = '== 野外BOSS 全部刷新 ==:  所有BOSS已在1??道刷新！下次刷新時間：17:30'
LOOT = '已獲得有價值的戰利品 道具1 個。（ 其他 ）'
PROCESS = (101, 123.4)


def page(kind, text, options=()):
    return dict(menu=dict(text=text, dialog_type=kind, options=options))


class BountyRouteTests(unittest.TestCase):
    def setUp(self):
        self.reader = Mock()
        self.reader.managers = {1: 100}
        self.route = bounty.BountyRun(self.reader, Mock())
        self.name, self.map_id, self.mob_id = bounty.BOSSES[8]
        self.route.check_scene = Mock()
        self.route.attack = Mock()
        self.clock = 0

        def advance(seconds):
            self.clock += seconds

        self.route.wait = advance
        self.enterContext(patch.object(bounty.time, 'monotonic', lambda: self.clock))

    def test_list_preserves_live_order_and_ignores_reward_links(self):
        options = [(i, boss[0]) for i, boss in enumerate(bounty.BOSSES)]
        self.assertEqual(bounty.roster(page(6, bounty.ROSTER_TITLE, (*reversed(options), (87, '領取飾品')))),
                         list(reversed(range(15))))
        for bad in (options[:-1], [*options, options[0]], [(0, '其他'), *options[1:]]):
            with self.assertRaises(Changed):
                bounty.roster(page(6, bounty.ROSTER_TITLE, bad))

    def test_enter_checks_named_confirmation_and_exact_destination(self):
        roster = Mock()
        prompt = page(1, f'你現在想出發消滅 {self.name}  嗎？')
        with patch.object(bounty, 'choose', side_effect=[prompt, None]) as choose, \
                patch.object(bounty, 'wait_for_map') as travel:
            self.route.enter(roster, 8)
            choose.assert_any_call(self.reader, roster, 8, self.name)
            choose.assert_called_with(self.reader, prompt, 6, '是')
            predicate = travel.call_args.args[1]
            self.assertTrue(predicate(self.map_id))
            self.assertFalse(predicate(self.map_id + 1))

    def test_round_returns_to_town_after_the_last_live_option(self):
        order = list(reversed(range(15)))
        state = Mock()
        self.route.open_roster = Mock(return_value=(state, order))
        self.route.enter = Mock()
        self.route.fight = Mock(side_effect=[True] * 14 + [False])
        with patch.object(bounty, 'return_to_town') as return_to_town:
            self.assertIn('已拾取 14，无 BOSS 1，已回主城', self.route.run())
            self.assertEqual([call.args for call in self.route.enter.call_args_list],
                             [(state, number) for number in order])
            return_to_town.assert_called_once_with(self.reader, origin=bounty.BOSSES[0][1])

    def test_empty_target_does_not_attack_other_monsters(self):
        self.reader.mobs.return_value = dict(monsters=[dict(mob_id=1)])
        self.assertFalse(self.route.fight(8))
        self.route.attack.assert_not_called()

    def test_attack_only_sends_f1_through_background_input_for_the_current_map(self):
        io = Mock()
        with patch.object(bounty, 'PirateIO', return_value=io) as make_io:
            bounty.BountyRun.attack(self.route, self.map_id)
        make_io.assert_called_with(self.reader, self.reader, self.map_id, self.reader.stop,
                                   self.route.report, movement_type=bounty.ParkMovement)
        io.tap.assert_called_once_with(0x70, duration=.08)

    def test_fight_waits_in_place_for_a_fresh_pet_pickup(self):
        present = dict(monsters=[dict(mob_id=self.mob_id, name='黑色翅膀的爪牙')])
        gone = dict(monsters=[])
        self.reader.mobs.side_effect = [SnapshotChanged('场景变化'), present, *([gone] * 6)]
        stale = dict(sequence=100, channel=32, text=LOOT)
        self.reader.poll.side_effect = [[stale], [stale], [dict(stale, channel=7, sequence=101)], [], [], [],
                                        [dict(stale, sequence=102)]]
        self.assertTrue(self.route.fight(8))
        self.route.attack.assert_called_once_with(self.map_id)
        self.route.report.assert_called_once_with(f'{self.name}已消失，原地等待宠物拾取有價值的戰利品')

    def test_disappearance_without_receipt_blocks_next_boss(self):
        def sample(**_):
            return dict(monsters=[] if self.route.attack.called else [dict(mob_id=self.mob_id)])

        self.reader.mobs.side_effect = sample
        self.reader.poll.return_value = []
        with self.assertRaisesRegex(TimeoutError, '未确认拾取'):
            self.route.fight(8)
        self.route.attack.assert_called_once_with(self.map_id)

    def test_fast_pet_pickup_still_waits_for_three_absent_samples(self):
        present = dict(monsters=[dict(mob_id=self.mob_id)])
        self.reader.mobs.side_effect = [present, present, *([dict(monsters=[])] * 3)]
        self.reader.poll.side_effect = [[], [dict(sequence=101, channel=32, text=LOOT)]]
        self.assertTrue(self.route.fight(8))
        self.assertEqual(self.reader.mobs.call_count, 5)
        self.route.attack.assert_called_once_with(self.map_id)


class BountyListenerTests(unittest.TestCase):
    def test_history_and_other_channels_do_not_trigger(self):
        received = Mock()
        chat = ChatService(lambda: '', on_announcement=received)
        chat._append([dict(sequence=1, channel=7, text=NOTICE)], True, process=PROCESS)
        chat._append([dict(sequence=2, channel=6, text=NOTICE)], process=PROCESS)
        chat._append([dict(sequence=3, channel=7, text=NOTICE)], process=PROCESS)
        received.assert_called_once_with(NOTICE, PROCESS)
        self.assertEqual(bounty.refresh_time(NOTICE.replace('17:30', '0:00')), '00:00')
        self.assertIsNone(bounty.refresh_time(NOTICE + '伪装'))

    def test_initial_pass_then_distinct_announcements_share_the_serial_queue(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        gate = InputGate()
        service = AutomationService(data, ActionService(data, gate), AttributeService(data), gate)
        done = Event()
        self.addCleanup(service.close)

        def run(_path, process, _stop, _report):
            if process is not None:
                done.set()
            return '测试轮次完成'

        with patch.object(bounty, 'run', side_effect=run) as execute:
            with service.lock:
                service.report('action', '其他任务运行中')
                service.start_bounty(__file__)
                service.start_bounty(__file__)
                service.on_bounty_announcement(NOTICE, PROCESS)
                service.on_bounty_announcement(NOTICE, PROCESS)
                execute.assert_not_called()
                service.report('complete', '其他任务结束')
            self.assertTrue(done.wait(3))
            self.assertEqual([call.args[1] for call in execute.call_args_list], [None, PROCESS])
            service.stop_bounty()
            service.on_bounty_announcement(NOTICE.replace('17:30', '18:00'), PROCESS)
            self.assertFalse(service.bounty_status()['active'])
            self.assertFalse(service._bounty_pending)
