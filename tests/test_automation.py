from copy import deepcopy
from datetime import datetime
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from maomao.actions.background import MovementModalBusy
from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.familiar.input import ForegroundUnavailable, GameForeground
from maomao.party import dragon_rider
from maomao.windows.control import InputGate, Interrupted
from maomao.automation.service import AutomationService
from maomao.windows.desktop import Cancelled, Changed


def recognized(text,passed=False,score=.99):
    return dict(valid=True,passed=passed,decidable=True,rows=[dict(raw_text=text,confidence=score)])


class AutomationTests(unittest.TestCase):
    def test_farming_yields_to_queued_handbook_without_occupying_other_tasks(self):
        waiting = threading.Event()
        next_tick = threading.Event()
        acquired = threading.Event()

        def farm(_exe, stop, _report, _timers, lease, *, lock_map):
            self.assertTrue(lock_map)
            with lease():
                waiting.set()
            if next_tick.wait(2):
                with lease():
                    acquired.set()
            stop.event.wait(2)

        with (patch('maomao.automation.service.farming.run', side_effect=farm),
              patch.object(self.engine, '_ensure_worker')):
            self.engine.start_farming(__file__, lock_map=True)
            self.assertTrue(waiting.wait(2))
            self.assertTrue(self.engine.farming_status()['active'])
            self.assertTrue(self.engine.farming_status()['lock_map'])
            self.assertFalse(self.engine.status()['active'])
            self.assertTrue(self.engine.garden_status()['can_start'])
            self.engine.start_handbook(__file__, ((1, 1.0), 123, '角色'))
            next_tick.set()
            self.assertFalse(acquired.wait(.15))
            self.engine.stop()
            self.assertTrue(acquired.wait(2))

            self.engine.start_handbook(__file__, ((1, 1.0), 123, '角色'))
            self.engine.stop_farming()
            self.engine._farming_worker.join(2)
            self.assertFalse(self.engine.farming_status()['active'])
            self.assertEqual(self.engine.status()['phase'], 'queued')

    def test_handbook_sync_cache_survives_restart_and_expires_by_role_and_day(self):
        day, tomorrow = '2026-11-27', '2026-11-28'
        first = ((1, 1.0), 123, '林雨霞')
        second = ((1, 1.0), 456, '大小姐駕到')

        def sync(engine, identity, completed):
            def read(*args):
                engine._shutdown.set()
                return f'★ 每日手冊 ★\n今日日常進度：{completed} / 12'

            engine._shutdown.clear()
            with (patch.object(engine, '_ensure_worker'),
                  patch('maomao.automation.service.read_handbook', side_effect=read) as reader):
                engine.start_handbook(__file__, identity)
                engine._loop()
                self.assertEqual(reader.call_args.args[:2], (__file__, identity))
            self.assertEqual(engine.status()['phase'], 'complete')

        with patch('maomao.automation.service.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat(f'{day}T17:33:01')
            sync(self.engine, first, 8)
            sync(self.engine, second, 4)
            clock.now.return_value = datetime.fromisoformat(f'{day}T17:35:00')
            sync(self.engine, first, 10)

            restored = AutomationService(self.data, self.actions, self.attributes, self.gate)
            self.addCleanup(restored.close)
            relogin = ((2, 2.0), 789, first[2])
            self.assertEqual(restored.handbook_status(relogin, day),
                             dict(text='今日日常進度：10 / 12', message='已同步 17:35:00'))
            self.assertEqual(restored.handbook_status(second, day)['text'], '今日日常進度：4 / 12')
            self.assertEqual(restored.handbook_status(None, day)['text'], '')
            self.assertIsNone(restored._worker)

            clock.now.return_value = datetime.fromisoformat(f'{tomorrow}T00:01:00')
            self.assertEqual(restored.handbook_status(relogin, tomorrow),
                             dict(text='', message='点击「同步」读取今日游戏备忘'))
            sync(restored, relogin, 1)
            self.assertEqual(restored.handbook_status(relogin, tomorrow)['text'], '今日日常進度：1 / 12')
            self.assertEqual(restored.handbook_status(second, tomorrow)['text'], '')

    def test_extreme_park_ticket_is_a_separate_queue_task(self):
        self.engine._loop = Mock()
        self.engine.report('stopped', '其他任务历史')
        self.engine.start_extreme_park_ticket(__file__)
        self.assertEqual(self.engine.status()['script']['id'], 'daily/extreme-park-ticket')
        with self.assertRaises(ValueError):
            self.engine.start_extreme_park(__file__)

        def run_ticket(game_exe, stop, report, completed):
            self.engine._shutdown.set()
            self.assertEqual(game_exe, __file__)
            report('正在取票')
            self.assertTrue(self.engine.status()['active'])
            completed(1)
            return '取票成功'

        with (patch('maomao.automation.service.extreme_park.run_ticket', side_effect=run_ticket),
              patch('maomao.automation.service.extreme_park.run') as run_boss):
            AutomationService._loop(self.engine)
        run_boss.assert_not_called()
        state = self.engine.status()
        self.assertEqual(state['phase'], 'complete')
        self.assertEqual(state['rounds'], 1)
        self.assertEqual(state['daily_logs'], state['logs'][1:])
        self.assertTrue(state['daily_logs'][-1].endswith('取票成功'))

    def test_extreme_park_locate_uses_queue_without_counting_a_boss_clear(self):
        engine = self.engine

        def locate(game_exe, stop, report):
            engine._shutdown.set()
            self.assertEqual(game_exe, __file__)
            self.assertTrue(engine.status()['active'])
            report('正在飞往 Boss')
            return '已飞到 Boss 附近'

        with (patch.object(engine, '_ensure_worker'),
              patch('maomao.automation.service.extreme_park.locate_boss', side_effect=locate) as run_locate,
              patch('maomao.automation.service.extreme_park.run') as run_boss):
            engine.locate_extreme_park_boss(__file__)
            self.assertEqual(engine.status()['script']['id'], 'daily/extreme-park-locate')
            with self.assertRaises(ValueError):
                engine.start_extreme_park(__file__)
            engine._loop()

        run_locate.assert_called_once()
        run_boss.assert_not_called()
        state = engine.status()
        self.assertEqual((state['phase'], state['rounds']), ('complete', 0))
        self.assertTrue(state['daily_logs'][-1].endswith('已飞到 Boss 附近'))

    def test_dragon_rider_runs_through_the_background_queue(self):
        self.engine._loop=Mock()
        ident='party/dragon-rider/circuit'
        self.engine.start_escape(__file__,ident,maximum=2)
        self.assertEqual(self.engine.status()['script'],
                         dict(id=ident,name='御龙魔 · 完整循环',type='组队',maximum=2))
        stop=Mock(wait=Mock(return_value=False),is_set=Mock(return_value=False))

        def run(exe, actual_stop, report, *, entry, maximum, completed, progress, resume):
            self.assertIs(actual_stop,stop)
            self.assertEqual((entry['point'],maximum),(dict(x=534,y=743),2))
            self.assertIs(progress, self.engine._dragon_batch['progress'])
            self.assertEqual((progress.rounds, resume), (1, True))
            completed(2)
            progress.rounds = 2
            return 'done'

        progress = self.engine._dragon_batch['progress']
        progress.rounds, progress.step = 1, 4
        self.engine.stop()
        self.assertEqual(self.engine.status()['dragon_resume'], dict(rounds=1, maximum=2))
        with self.assertRaisesRegex(ValueError, '游戏EXE已变化'):
            self.engine.resume_dragon_rider('other.exe')
        self.engine.resume_dragon_rider(__file__)
        self.assertEqual(self.engine.status()['rounds'], 1)
        self.assertIsNone(self.engine.status()['dragon_resume'])
        _, _, kind, value = self.engine._queue.get_nowait()
        self.assertEqual(kind, 'escape')
        _, _, kind, value = self.engine._queue.get_nowait()
        self.assertEqual(kind, 'escape')
        self.assertTrue(value['resume'])
        with patch('maomao.automation.service.Desktop') as desktop, \
                patch('maomao.automation.service.dragon_rider.run',side_effect=run):
            self.assertEqual(self.engine._run_escape(stop=stop,generation=self.engine._generation,**value),'done')
        desktop.assert_not_called()
        self.assertEqual(self.engine.status()['rounds'],2)
        self.engine.report('complete', 'done')
        self.assertIsNone(self.engine.status()['dragon_resume'])

    def test_dragon_waits_five_seconds_and_resumes_same_batch_for_reported_interruptions(self):
        self.engine._loop = Mock()
        self.engine.start_escape(__file__, dragon_rider.SCRIPT_ID, maximum=60)
        batch = self.engine._dragon_batch
        batch['progress'].rounds, batch['progress'].step = 12, 2
        stop = Mock(is_set=Mock(return_value=False))

        def wait(seconds):
            if seconds == 5:
                self.assertTrue(self.engine.status()['active'])
                self.assertEqual(self.engine.status()['rounds'], 12)
                self.assertIn('5 秒后自动继续', self.engine.status()['message'])
            return False

        stop.wait.side_effect = wait
        cases = (dragon_rider.DragonStepTimeout('光门还未确认换图'),
                 MovementModalBusy('游戏对话尚未关闭'), 'done')
        with patch('maomao.automation.service.dragon_rider.run', side_effect=cases) as run:
            self.assertEqual(self.engine._run_escape(stop=stop, generation=self.engine._generation, **batch), 'done')
        self.assertEqual(stop.wait.call_args_list, [call(3), call(5), call(5)])
        self.assertEqual([attempt.kwargs['resume'] for attempt in run.call_args_list], [False, True, True])
        for attempt in run.call_args_list:
            self.assertIs(attempt.kwargs['progress'], batch['progress'])
            self.assertEqual(attempt.kwargs['maximum'], 60)

    def test_dragon_auto_resume_wait_yields_to_stop(self):
        self.engine._loop = Mock()
        self.engine.start_escape(__file__, dragon_rider.SCRIPT_ID)
        stop = Mock(is_set=Mock(return_value=False))

        def wait(seconds):
            if seconds == 5:
                self.engine.stop()
            return False

        stop.wait.side_effect = wait
        with patch('maomao.automation.service.dragon_rider.run', side_effect=MovementModalBusy) as run:
            with self.assertRaises(Cancelled):
                self.engine._run_escape(stop=stop, generation=self.engine._generation, **self.engine._dragon_batch)
        run.assert_called_once()
        self.assertEqual(self.engine.status()['phase'], 'stopped')

    def test_dragon_can_be_viewed_repeatedly_without_spending_retries(self):
        self.engine._loop = Mock()
        self.engine.start_escape(__file__, dragon_rider.SCRIPT_ID, maximum=60)
        batch = self.engine._dragon_batch
        batch['progress'].rounds, batch['progress'].step = 12, 4
        batch['progress'].identity = ((99, 1.0), '角色')
        stop = Mock(is_set=Mock(return_value=False))
        observations = [0, ForegroundUnavailable(), 100, 99, 99] + [100, 100, 99, 99, 100, 100]

        def wait(seconds):
            if seconds == .25:
                state = self.engine.status()
                self.assertTrue(state['active'])
                self.assertEqual(state['rounds'], 12)
                self.assertIn('正在交接御龙魔输入', state['message'])
            return False

        stop.wait.side_effect = wait
        with (patch('maomao.automation.service.foreground_pid', side_effect=observations) as foreground,
              patch('maomao.automation.service.dragon_rider.run',
                    side_effect=[ForegroundUnavailable()]+[GameForeground(99)]*3+['done']) as run):
            result = self.engine._run_escape(stop=stop, generation=self.engine._generation, **batch)
        self.assertEqual(result, 'done')
        self.assertEqual(foreground.call_count, len(observations))
        self.assertEqual([attempt.kwargs['resume'] for attempt in run.call_args_list], [False, True, True, True, True])
        self.assertTrue(all(attempt.kwargs['progress'] is batch['progress'] for attempt in run.call_args_list))
        self.assertEqual(stop.wait.call_args_list, [call(3)]+[call(.25)]*len(observations))
        self.assertFalse(any('5 秒后' in line for line in self.engine.status()['logs']))

    def test_stop_while_viewing_game_cancels_the_pending_resume(self):
        self.engine._loop = Mock()
        self.engine.start_escape(__file__, dragon_rider.SCRIPT_ID)
        stop = Mock(is_set=Mock(return_value=False))

        def wait(seconds):
            if seconds == .25:
                self.engine.stop()
            return False

        stop.wait.side_effect = wait
        with (patch('maomao.automation.service.foreground_pid') as foreground,
              patch('maomao.automation.service.dragon_rider.run', side_effect=GameForeground(99)) as run):
            with self.assertRaises(Cancelled):
                self.engine._run_escape(stop=stop,generation=self.engine._generation,**self.engine._dragon_batch)
        run.assert_called_once()
        foreground.assert_not_called()
        self.assertEqual(self.engine.status()['phase'], 'stopped')

    def test_dragon_limits_retries_and_does_not_repeat_uncertain_input(self):
        for error, attempts, reward in (
            (MovementModalBusy('游戏对话尚未关闭'), 4, 'pending'),
            (TimeoutError('未确认后台消息消费'), 1, 'pending'),
            (Changed('御龙魔续跑需要原游戏进程和角色'), 1, 'pending'),
            (ForegroundUnavailable('暂时无法核对前台进程'), 1, 'submitting'),
        ):
            with self.subTest(error=error):
                self.engine._loop = Mock()
                self.engine.start_escape(__file__, dragon_rider.SCRIPT_ID)
                batch = self.engine._dragon_batch
                batch['progress'].reward = reward
                stop = Mock(is_set=Mock(return_value=False), wait=Mock(return_value=False))
                with patch('maomao.automation.service.dragon_rider.run', side_effect=error) as run:
                    with self.assertRaises(type(error) if attempts == 1 else Changed):
                        self.engine._run_escape(stop=stop, generation=self.engine._generation, **batch)
                self.assertEqual(run.call_count, attempts)
                self.assertEqual(stop.wait.call_args_list, [call(3)]+[call(5)]*(attempts-1))
                self.engine.stop()

    def test_pirate_circuit_uses_queue_count_without_desktop_activation(self):
        self.engine._loop=Mock()
        ident='party/pirate/circuit'
        self.engine.start_escape(__file__,ident,maximum=2)
        self.assertEqual(self.engine.status()['script']['maximum'],2)
        stop=Mock(wait=Mock(return_value=False),is_set=Mock(return_value=False))

        def run(exe, actual_stop, report, *, entry, maximum, completed):
            self.assertIs(actual_stop,stop)
            self.assertEqual((entry['point'],maximum),(dict(x=534,y=743),2))
            completed(1)
            self.engine.stop()
            with self.assertRaises(Cancelled):
                completed(2)
            return 'done'

        with patch('maomao.automation.service.Desktop') as desktop, \
                patch('maomao.automation.service.pirate_circuit.run',side_effect=run):
            self.assertEqual(self.engine._run_escape(__file__,stop,self.engine._generation,ident,maximum=2),'done')
        desktop.assert_not_called()
        self.assertEqual(self.engine.status()['rounds'],1)

    def test_pirate_single_map_uses_serial_queue_and_never_activates_game(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/pirate/map4')
        state=self.engine.status()
        self.assertEqual(state['script'],dict(id='party/pirate/map4',name='海盗船 · 地图4',type='组队',maximum=None))
        self.assertEqual(state['rounds'],0)
        self.assertFalse(self.engine._armed)
        stop=threading.Event()
        with patch('maomao.automation.service.Desktop') as desktop, \
                patch('maomao.automation.service.pirate_routes.pirate_map4.run',return_value='pirate4 done') as run:
            with patch.object(stop,'wait',return_value=False):
                self.assertEqual(self.engine._run_escape(__file__,stop,self.engine._generation,
                                                        'party/pirate/map4'),'pirate4 done')
        desktop.assert_not_called()
        self.assertIs(run.call_args.args[1],stop)
        self.assertEqual(self.engine.status()['rounds'],0)

    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.data=Path(self.directory.name)
        self.gate=InputGate()
        self.actions=ActionService(self.data,self.gate)
        self.attributes=AttributeService(self.data)
        self.engine=AutomationService(self.data,self.actions,self.attributes,self.gate)
        self.addCleanup(self.engine.close)
        party=self.engine.party_entry.read()
        self.engine.party_entry.save(dict(version=1,game_exe=__file__,point=dict(x=534,y=743),
                                          baseline=dict(width=1920,height=1080,dpi=96)),party["revision"])
        doc=self.attributes.load()
        doc["document"]["presets"][0]["region"]=[0,0,.5,.5]
        self.attributes.save(doc["document"],doc["revision"])
        self.script=dict(id="wash",name="洗属性",action_id=self.actions.load()["document"]["actions"][0]["id"],
                         match_id=doc["document"]["presets"][0]["id"],maximum=5,stable=2,settle_ms=0,invalid_seconds=30)
        config=self.engine.load()
        config["document"]["scripts"]=[self.script]
        config["document"]["recovery"]=dict(enabled=True,delay_seconds=0,
                                           steps=[dict(kind="action",id=self.script["action_id"]),dict(kind="script",id="wash")])
        self.engine.save(config["document"],config["revision"])

    def executor(self):
        return Mock(expected=(1,2,3))

    def test_escape_uses_shared_queue_and_does_not_resume_after_login(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__)
        state=self.engine.status()
        self.assertTrue(state['active'])
        self.assertEqual(state['script'],dict(id='party/escape/map1',name='逃脱 · 地图1',type='组队',maximum=None))
        self.assertFalse(self.engine._armed)
        self.assertIsNone(self.engine._checkpoint)
        self.engine.report('escaping','飞行中')
        self.assertTrue(self.engine.status()['active'])
        with self.assertRaisesRegex(ValueError,'请先停止'):
            self.engine.start_escape(__file__)
        self.engine.stop()
        self.assertFalse(self.engine.status()['active'])

    def test_escape_requires_game_exe_and_releases_inputs_on_failure(self):
        with self.assertRaisesRegex(ValueError,'游戏EXE'):
            self.engine.start_escape('')
        executor=self.executor()
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.escape.run',side_effect=Changed('read failed')) as route:
            with self.assertRaisesRegex(Changed,'read failed'):
                self.engine._run_escape(__file__,Mock(),self.engine._generation)
        route.assert_called_once()
        executor.wait.assert_called_once_with(3)
        executor.release_all.assert_called_once()

    def test_escape_map2_is_queued_with_own_identity_and_no_login_resume(self):
        self.engine._loop=Mock()
        with self.assertRaisesRegex(ValueError,'有效的组队脚本'):
            self.engine.start_escape(__file__,'party/escape/map9')
        self.engine.start_escape(__file__,'party/escape/map2')
        state=self.engine.status()
        self.assertEqual(state['script'],dict(id='party/escape/map2',name='逃脱 · 地图2',type='组队',maximum=None))
        self.assertFalse(self.engine._armed)
        self.assertIsNone(self.engine._checkpoint)
        self.assertTrue(state['active'])
        self.engine.stop()

    def test_escape_map2_dispatches_correct_route_and_releases_inputs(self):
        executor=self.executor()
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.escape_map2.run',return_value='map2 done') as map2, \
                patch('maomao.automation.service.escape.run') as map1:
            self.assertEqual(self.engine._run_escape(__file__,Mock(),self.engine._generation,
                                                   'party/escape/map2'),'map2 done')
        map1.assert_not_called()
        map2.assert_called_once()
        self.assertIs(map2.call_args.args[1],executor)
        executor.wait.assert_called_once_with(3)
        executor.release_all.assert_called_once()

    def test_escape_map3_identity_and_dispatch_use_shared_flight_route(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/escape/map3')
        self.assertEqual(self.engine.status()['script'],
                         dict(id='party/escape/map3',name='逃脱 · 地图3',type='组队',maximum=None))
        self.assertFalse(self.engine._armed)
        executor=self.executor()
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.escape_map3.run',return_value='map3 done') as map3, \
                patch('maomao.automation.service.escape.run') as map1:
            self.assertEqual(self.engine._run_escape(__file__,Mock(),self.engine._generation,
                                                   'party/escape/map3'),'map3 done')
        map3.assert_called_once()
        map1.assert_not_called()
        executor.release_all.assert_called_once()
        self.engine.stop()

    def test_escape_map4_queue_and_dispatch_use_teleport_route(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/escape/map4')
        self.assertEqual(self.engine.status()['script'],
                         dict(id='party/escape/map4',name='逃脱 · 地图4',type='组队',maximum=None))
        self.assertFalse(self.engine._armed)
        executor=self.executor()
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.escape_map4.run',return_value='map4 done') as map4, \
                patch('maomao.automation.service.escape_map2.run') as map2:
            self.assertEqual(self.engine._run_escape(__file__,Mock(),self.engine._generation,
                                                   'party/escape/map4'),'map4 done')
        map4.assert_called_once()
        map2.assert_not_called()
        executor.release_all.assert_called_once()
        self.engine.stop()

    def test_escape_map5_queue_and_dispatch_use_clear_then_f_route(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/escape/map5')
        self.assertEqual(self.engine.status()['script'],
                         dict(id='party/escape/map5',name='逃脱 · 地图5',type='组队',maximum=None))
        self.assertFalse(self.engine._armed)
        self.assertIsNone(self.engine._checkpoint)
        executor=self.executor()
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.escape_map5.run',return_value='map5 done') as map5, \
                patch('maomao.automation.service.escape_map4.run') as map4:
            self.assertEqual(self.engine._run_escape(__file__,Mock(),self.engine._generation,
                                                   'party/escape/map5'),'map5 done')
        map5.assert_called_once()
        map4.assert_not_called()
        executor.release_all.assert_called_once()
        self.engine.stop()

    def test_moo_map1_queue_and_dispatch_use_own_route_and_no_resume(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/moo/map1')
        self.assertEqual(self.engine.status()['script'],dict(id='party/moo/map1',name='姆嗚 · 地图1',type='组队',maximum=None))
        self.assertFalse(self.engine._armed)
        self.assertIsNone(self.engine._checkpoint)
        executor=self.executor()
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.moo_map1.run',return_value='moo done') as moo, \
                patch('maomao.automation.service.escape.run') as escape:
            self.assertEqual(self.engine._run_escape(__file__,Mock(),self.engine._generation,'party/moo/map1'),'moo done')
        moo.assert_called_once()
        escape.assert_not_called()
        executor.release_all.assert_called_once()
        self.engine.stop()

    def test_moo_map2_is_queued_and_dispatches_only_first_statue_route(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/moo/map2')
        self.assertEqual(self.engine.status()['script']['name'],'姆嗚 · 地图2（三座雕像）')
        self.assertIsNone(self.engine.status()['script']['maximum'])
        self.assertFalse(self.engine._armed)
        executor=self.executor()
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.moo_map2.run',return_value='clicked ten') as route, \
                patch('maomao.automation.service.moo_map1.run') as previous:
            self.assertEqual(self.engine._run_escape(__file__,Mock(),self.engine._generation,'party/moo/map2'),'clicked ten')
        route.assert_called_once()
        previous.assert_not_called()
        executor.release_all.assert_called_once()
        self.engine.stop()

    def test_complete_escape_queue_keeps_limit_and_no_login_resume(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/escape/circuit',maximum=3)
        self.assertEqual(self.engine.status()['script'],
                         dict(id='party/escape/circuit',name='逃脱 · 完整循环',type='组队',maximum=3))
        _,_,kind,value=self.engine._queue.get_nowait()
        self.assertEqual((kind,value['maximum']),('escape',3))
        self.assertEqual(self.engine.status()['rounds'],0)
        self.assertFalse(self.engine._armed)
        self.assertIsNone(self.engine._checkpoint)
        self.engine.stop()

    def test_complete_escape_invalid_limit_never_queues(self):
        for limit in (0,-1,True,'2',1.5,1000001):
            with self.subTest(limit=limit),self.assertRaises(ValueError):
                self.engine.start_escape(__file__,'party/escape/circuit',maximum=limit)
        self.assertTrue(self.engine._queue.empty())

    def test_moo_circuit_queues_limit_and_dispatches_shared_count_callback(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/moo/circuit',maximum=3)
        self.assertEqual(self.engine.status()['script']['maximum'],3)
        self.assertEqual(self.engine.status()['script']['name'],'姆嗚 · 完整循环')
        executor=self.executor()
        def route(exe,actual,stop,report,*,maximum,completed):
            self.assertEqual(maximum,3)
            completed(1)
            self.assertEqual(self.engine.status()['rounds'],1)
            self.engine.stop()
            with self.assertRaises(Cancelled):completed(2)
            return 'done'
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.moo_circuit.run',side_effect=route):
            self.assertEqual(self.engine._run_escape(__file__,threading.Event(),self.engine._generation,
                                                   'party/moo/circuit',maximum=3),'done')
        self.assertEqual(self.engine.status()['rounds'],1)

    def test_moo_map3_dispatches_only_the_final_map_route(self):
        executor=self.executor()
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.moo_map3.run',return_value='done') as final:
            self.assertEqual(self.engine._run_escape(__file__,Mock(),self.engine._generation,'party/moo/map3'),'done')
        final.assert_called_once()

    def test_moo_direct_circuit_has_own_queue_name_and_repeat_dispatch(self):
        self.engine._loop=Mock()
        self.engine.start_escape(__file__,'party/moo/direct-circuit',maximum=4)
        self.assertEqual(self.engine.status()['script']['name'],'姆嗚 · 完整循环-直接过门')
        self.assertEqual(self.engine.status()['script']['maximum'],4)
        stop = Mock()
        stop.wait.return_value = False
        stop.is_set.return_value = False
        def route(exe, actual_stop, report, *, entry, maximum, completed, restore_count):
            self.assertEqual(maximum, 4)
            self.assertIs(actual_stop, stop)
            self.assertIsNotNone(entry['point'])
            previous = restore_count('姆嗚测试角色')
            completed(previous + 1)
            return 'done'
        with patch('maomao.automation.service.Desktop') as desktop, \
                patch('maomao.automation.service.moo_direct_circuit.run', side_effect=route) as direct, \
                patch('maomao.automation.service.moo_circuit.run') as original:
            self.assertEqual(self.engine._run_escape(__file__, stop, self.engine._generation,
                                                    'party/moo/direct-circuit', maximum=4), 'done')
        direct.assert_called_once()
        original.assert_not_called()
        desktop.assert_not_called()
        self.assertEqual(self.engine.status()['rounds'],1)
        self.assertEqual(self.engine.moo_batch_store.read()['document']['characters']['姆嗚测试角色']['settled'],1)
        self.engine.stop()
        self.engine.start_escape(__file__,'party/moo/direct-circuit',maximum=4)
        with patch('maomao.automation.service.moo_direct_circuit.run', side_effect=route):
            self.engine._run_escape(__file__, stop, self.engine._generation, 'party/moo/direct-circuit', maximum=4)
        self.assertEqual(self.engine.status()['rounds'],2)

    def test_complete_escape_progress_and_cancelled_generation(self):
        executor=self.executor()
        stop=threading.Event()
        def route(exe,actual_executor,actual_stop,report,*,maximum,completed):
            self.assertIs(actual_executor,executor)
            self.assertEqual(maximum,3)
            completed(1)
            self.assertEqual(self.engine.status()['rounds'],1)
            self.engine.stop()
            with self.assertRaises(Cancelled):
                completed(2)
            return 'stopped'
        with patch('maomao.automation.service.Desktop'), \
                patch('maomao.automation.service.Executor',return_value=executor), \
                patch('maomao.automation.service.escape_circuit.run',side_effect=route) as full, \
                patch('maomao.automation.service.escape.run') as single:
            self.engine._run_escape(__file__,stop,self.engine._generation,'party/escape/circuit',maximum=3)
        full.assert_called_once()
        single.assert_not_called()
        self.assertEqual(self.engine.status()['rounds'],1)
        executor.release_all.assert_called_once()

    def test_familiar_start_counts_cards_and_disables_login_resume(self):
        self.engine.familiar.prepare=Mock(return_value=dict(maximum=20))
        self.engine._loop=Mock()
        self.engine.start_script('familiar/cards')
        state=self.engine.status()
        self.assertTrue(state['active'])
        self.assertEqual(state['script'],dict(id='familiar/cards',name='怪怪开卡',type='怪怪',maximum=20))
        self.assertEqual(state['rounds'],0)
        self.assertFalse(self.engine._armed)
        self.assertIsNone(self.engine._checkpoint)
        self.engine.stop()
        self.assertFalse(self.engine.status()['active'])

    def test_familiar_runs_without_desktop_activation_and_reports_card_count(self):
        self.engine.familiar.prepare=Mock(return_value=dict(game_exe='game.exe',maximum=20))
        def run(config, stop, report, progress):
            progress(10)
            raise RuntimeError('read failed')
        self.engine.familiar.run=Mock(side_effect=run)
        with patch('maomao.automation.service.Desktop') as desktop, patch('maomao.automation.service.Executor') as executor:
            with self.assertRaisesRegex(RuntimeError,'read failed'):
                self.engine._run_familiar(Mock(),self.engine._generation)
        self.assertEqual(self.engine.status()['rounds'],1)
        desktop.assert_not_called()
        executor.assert_not_called()

    def test_familiar_one_thousand_cards_are_one_hundred_rounds(self):
        self.engine.familiar.prepare=Mock(return_value=dict(game_exe='game.exe',maximum=1000))
        def run(config, stop, report, progress):
            for opened in range(0,1001,10):
                progress(opened)
            return '已完成本次开卡 1000 张，达到设定数量'
        self.engine.familiar.run=Mock(side_effect=run)
        self.engine._run_familiar(Mock(),self.engine._generation)
        state=self.engine.status()
        self.assertEqual(state['rounds'],100)
        self.assertIn('1000/1000 张（100 轮）',state['message'])

    def test_observation_precedes_actions_and_invalid_result_never_rerolls(self):
        executor=self.executor()
        self.attributes.evaluate_frame=Mock(side_effect=[
            dict(valid=False,passed=False,decidable=False),
            recognized("STR +9%"),
            recognized("DEX +12%"),recognized("DEX +12%"),
            recognized("STR +30%",True),recognized("STR +30%",True),
        ])
        self.engine._wash(self.engine._snapshot("wash"),executor,0)
        self.assertEqual(executor.play.call_count,2)
        self.assertEqual(self.attributes.evaluate_frame.call_count,6)
        self.assertNotIn("stable", self.engine.load()["document"]["scripts"][0])
        self.assertFalse(self.engine.checkpoint_path.exists())

    def test_recognition_logs_include_ocr_matches_values_and_decision(self):
        snapshot=self.engine._snapshot("wash")
        result=dict(valid=True,decidable=True,passed=False,
                    rows=[dict(raw_text="最終傷害：+25%",confidence=.962),dict(raw_text="STR：+20%",confidence=.983)],
                    details=[dict(template="最终伤害",values={"数值":"+25"},group="终伤组",qualified_groups=["终伤组"]),
                             dict(template="力量",values={"数值":"+20"},group="",qualified_groups=["力量组"])],
                    groups=[dict(name="终伤组",hits=1,required=3)])
        self.engine._recognition_log(snapshot,result,0)
        message=self.engine.status()["logs"][-1]
        for part in ("最終傷害：+25%","OCR 0.962","数值=+25","已匹配（数值=+25）","|规则：","继续洗属性"):
            self.assertIn(part,message)
        self.assertIn(f"|最低OCR分数：{snapshot['preset'].get('min_confidence',.8):.2f}",message.splitlines()[0])
        self.assertEqual(len(message.splitlines()),4)
        self.assertNotIn("|不达标|", message)
        self.assertNotIn("【命中：", message)
        self.assertIn("1. 最終傷害：+25% [OCR 0.962] | 已匹配（数值=+25）",message)
        self.assertEqual(message.splitlines()[2], "2. STR：+20% [OCR 0.983]")
        self.assertNotIn("匹配组「终伤组」",message)
        self.assertNotIn("未匹配所选词条",message)
        self.assertNotIn("→",message)
        self.engine._recognition_log(snapshot,result,0)
        self.assertEqual(len(self.engine.status()["logs"]),1)
        snapshot["rounds"]=1
        self.engine._recognition_log(snapshot,result,0)
        self.assertEqual(len(self.engine.status()["logs"]),2)
        result.update(valid=False,reason="第 1 行 OCR 分数过低")
        self.engine._recognition_log(snapshot,result,0)
        self.assertIn("无法判断",self.engine.status()["logs"][-1])
        self.assertIn("第 1 行 OCR 分数过低",self.engine.status()["logs"][-1])
        self.assertIn("暂不执行动作",self.engine.status()["logs"][-1])
        result.update(valid=True,passed=True)
        self.engine._recognition_log(snapshot,result,0)
        self.assertIn(f"|规则：【命中：{snapshot['preset']['name']}】|最低OCR分数：",
                      self.engine.status()["logs"][-1])
        self.assertIn("停止洗属性",self.engine.status()["logs"][-1])
        before=self.engine.status()["logs"]
        self.engine._recognition_log(snapshot,result,-1)
        self.assertEqual(self.engine.status()["logs"],before)

    def test_text_recognition_and_empty_frame_logs(self):
        snapshot=self.engine._snapshot("wash")
        snapshot["preset"]=dict(name="文字规则",kind="text",config=dict(required=2),min_confidence=.8)
        result=dict(valid=True,passed=False,rows=[dict(raw_text="STR +9%",confidence=.99)],matches=[True],hits=1)
        self.engine._recognition_log(snapshot,result,0)
        self.assertIn("命中文字规则",self.engine.status()["logs"][-1])
        self.assertIn("|规则：文字规则|",self.engine.status()["logs"][-1])
        result.update(valid=False,rows=[],reason="未识别到文字")
        self.engine._recognition_log(snapshot,result,0)
        self.assertIn("未识别到文字",self.engine.status()["logs"][-1])

    def test_round_is_counted_only_after_whole_action_wait_and_valid_result(self):
        executor=self.executor()
        events=[]
        failed=recognized("STR +9%")
        passed=recognized("STR +30%",True)
        unknown=dict(valid=False,passed=False,decidable=False)
        results=iter([failed,unknown,unknown,passed,passed])
        def evaluate(*_):
            events.append(("recognize",self.engine.status()["rounds"]))
            return next(results)
        def play(*_):
            events.append(("action_start",self.engine.status()["rounds"]))
            self.assertEqual(self.attributes.evaluate_frame.call_count,1)
            events.append(("last_action_step",self.engine.status()["rounds"]))
        executor.play.side_effect=play
        executor.wait.side_effect=lambda delay:events.append(("wait",self.engine.status()["rounds"]))
        self.attributes.evaluate_frame=Mock(side_effect=evaluate)
        self.engine._wash(self.engine._snapshot("wash"),executor,0)
        self.assertEqual(events[:5],[("recognize",0),("action_start",0),("last_action_step",0),("wait",0),("recognize",0)])
        self.assertEqual(executor.play.call_count,1)
        self.assertEqual(self.engine.status()["rounds"],1)
        log="\n".join(self.engine.status()["logs"])
        self.assertIn("初始识别（未执行动作，不计轮数）",log)
        self.assertIn("第 1 轮结果待确认",log)
        self.assertIn("识别重试，不增加轮数",log)
        self.assertIn("第 1 轮结果|",log)

    def test_old_attributes_and_confidence_jitter_do_not_count_or_send_next_action(self):
        executor=self.executor()
        reads=iter([recognized("STR : +9%"),recognized("STR：+9%",score=.85),recognized("STR : +9%",score=.95),
                    recognized("DEX +12%"),recognized("DEX +12%"),recognized("STR +30%",True),recognized("STR +30%",True)])
        observed=[]
        def evaluate(*_):
            observed.append((self.engine.status()["rounds"],executor.play.call_count))
            return next(reads)
        self.attributes.evaluate_frame=Mock(side_effect=evaluate)
        self.engine._wash(self.engine._snapshot("wash"),executor,0)
        self.assertEqual(observed[:5],[(0,0),(0,1),(0,1),(0,1),(0,1)])
        self.assertEqual(self.engine.status()["rounds"],2)
        self.assertEqual(executor.play.call_count,2)
        self.assertIn("属性文字尚未变化","\n".join(self.engine.status()["logs"]))

    def test_unchanged_result_times_out_without_repeating_action(self):
        executor=self.executor()
        self.attributes.evaluate_frame=Mock(return_value=recognized("STR +9%"))
        snapshot=self.engine._snapshot("wash")
        snapshot["script"]["invalid_seconds"]=1
        with patch("time.monotonic",side_effect=[10,10,12]):
            with self.assertRaisesRegex(RuntimeError,"未能在等待上限内确认新属性"):
                self.engine._wash(snapshot,executor,0)
        self.assertEqual(executor.play.call_count,1)
        self.assertEqual(self.engine.status()["rounds"],0)
        self.assertTrue(self.engine._checkpoint["pending_round"])

    def test_transient_new_text_must_be_confirmed_before_counting(self):
        executor=self.executor()
        self.attributes.evaluate_frame=Mock(side_effect=[recognized("STR +9%"),recognized("STR +99%"),
            recognized("STR +9%"),recognized("STR +30%",True),recognized("STR +30%",True)])
        self.engine._wash(self.engine._snapshot("wash"),executor,0)
        self.assertEqual(executor.play.call_count,1)
        self.assertEqual(self.engine.status()["rounds"],1)

    def test_partial_action_or_interrupted_wait_does_not_complete_round(self):
        for phase in ("action","wait"):
            with self.subTest(phase=phase):
                executor=self.executor()
                self.attributes.evaluate_frame=Mock(return_value=recognized("STR +9%"))
                if phase=="action":
                    executor.play.side_effect=Interrupted("last key not sent")
                else:
                    executor.wait.side_effect=Interrupted("waiting for result")
                self.engine._clear_checkpoint()
                self.engine._rounds=0
                with self.assertRaises(Interrupted):
                    self.engine._wash(self.engine._snapshot("wash"),executor,0)
                self.assertEqual(self.engine.status()["rounds"],0)
                self.assertEqual(bool(self.engine._checkpoint.get("pending_round")),phase=="wait")

    def test_pending_round_survives_restart_and_is_not_replayed(self):
        snapshot=self.engine._snapshot("wash")
        snapshot["pending_round"]=True
        snapshot["before_signature"]=["STR+9%"]
        self.engine._save_checkpoint(snapshot,0)
        second=AutomationService(self.data,self.actions,self.attributes,self.gate)
        self.addCleanup(second.close)
        executor=self.executor()
        self.attributes.evaluate_frame=Mock(return_value=recognized("STR +30%",True))
        self.assertEqual(second.status()["rounds"],0)
        second._wash(second._snapshot("wash"),executor,0)
        executor.play.assert_not_called()
        self.assertEqual(second.status()["rounds"],1)
        self.assertFalse(second.checkpoint_path.exists())

    def test_disconnect_checkpoint_resumes_at_observation_with_completed_count(self):
        executor=self.executor()
        self.attributes.evaluate_frame=Mock(side_effect=[
            recognized("STR +9%"),Interrupted("dropped")])
        with self.assertRaises(Interrupted):
            self.engine._wash(self.engine._snapshot("wash"),executor,0)
        resumed=self.engine._snapshot("wash")
        self.assertEqual(resumed["rounds"],0)
        self.assertTrue(resumed["pending_round"])
        self.assertEqual(executor.play.call_count,1)
        self.attributes.evaluate_frame=Mock(side_effect=[
            recognized("STR +30%",True),recognized("STR +30%",True)])
        self.engine._wash(resumed,executor,0)
        self.assertEqual(executor.play.call_count,1)

    def test_persisted_checkpoint_loads_without_starting_worker(self):
        snapshot=self.engine._snapshot("wash")
        snapshot["rounds"]=2
        self.engine._save_checkpoint(snapshot,0)
        second=AutomationService(self.data,self.actions,self.attributes,self.gate)
        self.addCleanup(second.close)
        self.assertIsNone(second._worker)
        self.assertEqual(second._snapshot("wash")["rounds"],2)

    def test_stop_prevents_stale_worker_from_restoring_checkpoint(self):
        snapshot=self.engine._snapshot("wash")
        self.engine.stop()
        with self.assertRaises(Cancelled):
            self.engine._save_checkpoint(snapshot,0)
        self.assertFalse(self.engine.checkpoint_path.exists())

    def test_duplicate_login_events_and_explicit_stop(self):
        event=dict(type="guard.login_succeeded",version=1,event_id="same",window=dict(hwnd=1,pid=2,process_started_at=3))
        with patch.object(self.engine,"_enqueue") as queue:
            self.engine.login_succeeded(event)
            self.engine.login_succeeded(event)
            queue.assert_called_once()
            self.engine.stop()
            self.engine.login_succeeded(dict(event,event_id="new"))
            queue.assert_called_once()

    def test_stop_during_login_validation_prevents_recovery_even_after_rearming(self):
        event=dict(type="guard.login_succeeded",version=1,event_id="racing",window={})
        entered,resume=threading.Event(),threading.Event()
        def validate():
            entered.set()
            if not resume.wait(2):
                raise RuntimeError("validation timed out")
        with patch.object(self.engine,"validate_sources",side_effect=validate), patch.object(self.engine,"_enqueue") as queue:
            worker=threading.Thread(target=self.engine.login_succeeded,args=(event,))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.engine.stop()
                self.engine._armed=True
            finally:
                resume.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            queue.assert_not_called()

    def test_recovery_preserves_action_then_script_order_and_identity(self):
        events=[]
        desktop=Mock()
        desktop.frame.return_value=SimpleNamespace(identity=(1,2,3))
        executor=Mock()
        executor.play.side_effect=lambda a:events.append(("action",a["id"]))
        stop=Mock()
        stop.wait.return_value=False
        with patch("maomao.automation.service.Desktop",return_value=desktop),patch("maomao.automation.service.Executor",return_value=executor),patch.object(self.engine,"_wash",side_effect=lambda snap,*_:events.append(("script",snap["script"]["id"]))):
            self.engine._recover(dict(window=dict(hwnd=1,pid=2,process_started_at=3)),stop,0)
            self.assertEqual(events,[("action",self.script["action_id"]),("script","wash")])
            events.clear()
            with self.assertRaises(Changed):
                self.engine._recover(dict(window=dict(hwnd=4,pid=5,process_started_at=6)),stop,0)
            self.assertEqual(events,[])

    def test_worker_disconnect_login_recovery_and_script_continue_end_to_end(self):
        played=[]
        dropped=threading.Event()
        identity=[(1,2,3)]
        reads=[0]
        desktop=Mock()
        desktop.frame.side_effect=lambda:SimpleNamespace(identity=identity[0])
        def evaluate(*_):
            reads[0]+=1
            if reads[0]==2:
                self.gate.epoch+=1
                dropped.set()
                raise Interrupted("disconnected")
            return recognized("STR +9%" if reads[0]==1 else ("DEX +12%" if reads[0]<=4 else "STR +30%"),reads[0]>=5)
        self.attributes.evaluate_frame=Mock(side_effect=evaluate)
        class FakeExecutor:
            def __init__(inner,desktop,stop,expected=None):
                inner.desktop,inner.stop,inner.expected=desktop,stop,expected
                inner.frame=None
            def check(inner):
                if inner.stop.is_set():
                    raise Cancelled()
            def wait(inner,seconds):
                inner.check()
            def play(inner,action):
                inner.check()
                played.append(action["id"])
        def wait_phase(phase):
            end=time.monotonic()+3
            while time.monotonic()<end:
                if self.engine.status()["phase"]==phase:
                    return
                time.sleep(.01)
            self.fail(str(self.engine.status()))
        with patch("maomao.automation.service.Desktop",return_value=desktop),patch("maomao.automation.service.Executor",FakeExecutor):
            self.engine.start_script("wash")
            self.assertTrue(dropped.wait(3))
            wait_phase("waiting_login")
            self.assertEqual(self.engine._checkpoint["rounds"],0)
            self.assertTrue(self.engine._checkpoint["pending_round"])
            identity[0]=(11,22,33)
            self.engine.login_succeeded(dict(type="guard.login_succeeded",version=1,event_id="new-login",
                                           window=dict(hwnd=11,pid=22,process_started_at=33)))
            wait_phase("complete")
        self.assertEqual(len(played),3)
        self.assertEqual(self.engine.status()["rounds"],2)
        self.assertFalse(self.engine.checkpoint_path.exists())

    def test_action_or_rule_in_use_cannot_be_deleted(self):
        action_doc=self.actions.load()["document"]
        action_doc["actions"]=[]
        with self.assertRaises(ValueError):
            self.engine.validate_sources(actions=action_doc)
        attribute_doc=self.attributes.load()["document"]
        attribute_doc["presets"]=[]
        with self.assertRaises(ValueError):
            self.engine.validate_sources(attributes=attribute_doc)


if __name__=="__main__":
    unittest.main()
