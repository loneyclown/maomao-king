from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.chat.native import SnapshotChanged
from maomao.chaos.memory import MemoryChaosUpgrade
from maomao.chaos.service import ChaosService, DEFAULT
from maomao.dialog import DialogClient
from maomao.menu_memory_test import MenuMemoryTestReader
from maomao.ui.bridge import Bridge
from maomao.ui.chaos_bridge import ChaosBridge
from maomao.windows.control import InputGate
from maomao.windows.desktop import Cancelled, Changed


def home(count=0, strength=0, stocks=None):
    menu = json.loads((Path(__file__).parent/'fixtures/chaos-home-menu.json').read_text(encoding='utf-8'))
    menu['dialog_type'] = 6
    menu['text'] = menu['text'].replace('力量：0',f'力量：{strength}').replace('已升級次數：0',f'已升級次數：{count}')
    if stocks is not None:
        menu['text'] = menu['text'].replace('7071',str(stocks))
    return menu


def prompt(text, kind=0):
    return dict(identity=(1,2,0,()),text=text,options=(),index=None,dialog_type=kind)


ASK = prompt('系統將會自動使用《祝福卷軸》，是否對神祕紋身使用強混大師？',1)
RESET = prompt('是否對神祕紋身進行還原？！',1)
DONE = prompt('已還原！')
SUCCESS = prompt('恭喜你，強混成功，屬性上漲！')
FAILURE = prompt('失敗了，但是有祝福卷軸，裝備沒有損失升級次數')


class MemoryChaosTests(unittest.TestCase):
    def task(self, stages):
        reader = Mock()
        clock, cursor, submitted = [0.], [0], []
        def state():
            menu = deepcopy(stages[cursor[0]])
            if menu['options']:
                buttons = [dict(id=number,label=label,enabled=True) for number,label in menu['options']]
            elif menu['dialog_type'] == 1:
                # Deliberately reversed; the script must find Yes by native ID.
                buttons = [dict(id=7,label='否',enabled=True),dict(id=6,label='是',enabled=True)]
            else:
                buttons = [dict(id=1,label='确认',enabled=True)]
            return dict(menu=menu,buttons=buttons,confirmable=True)
        reader.read_buttons.side_effect = state
        def submit(expected, index):
            self.assertEqual(expected,state())
            self.assertTrue(expected['buttons'][index]['enabled'])
            submitted.append(expected['buttons'][index]['id'])
            cursor[0] += 1
        reader.submit_button.side_effect = submit
        def wait(seconds):
            clock[0] += seconds
            return False
        reader.stop.wait.side_effect = wait
        config = deepcopy(DEFAULT)
        config['minimums']['single']['力量'] = 2
        config['minimums']['total']['力量'] = 9
        with patch('maomao.chaos.engine.Image.open',side_effect=AssertionError('memory script loaded images')):
            task = MemoryChaosUpgrade(Mock(),Mock(),config,reader,Mock(),Mock(),clock=lambda:clock[0])
        return task, reader, submitted

    def test_complete_failure_reset_and_three_successes_use_shared_submissions_only(self):
        stages = [home(),ASK,FAILURE,home(),ASK,SUCCESS,home(1,1),RESET,DONE,home(),
                  ASK,SUCCESS,home(1,2),ASK,SUCCESS,home(2,5),ASK,SUCCESS,home(3,9)]
        task, reader, submitted = self.task(stages)
        self.assertIn('成功 3 次并达标',task.run())
        self.assertEqual(submitted,[1,6,1,1,6,1,2,6,1,1,6,1,1,6,1,1,6,1])
        self.assertFalse(task.d.mock_calls)
        self.assertFalse(task.executor.mock_calls)
        self.assertEqual(task.progress.call_args_list[-1].args,(2,))
        reader.checkpoint.assert_called()

    def test_limit_retains_result_and_does_not_submit_reset(self):
        task, _, submitted = self.task([home(),ASK,SUCCESS,home(1,1)])
        task.script['max_rounds'] = 1
        self.assertIn('保留第 1 次成功的属性',task.run())
        self.assertEqual(submitted,[1,6,1])

    def test_cumulative_rule_is_shared_and_final_minimum_is_still_required(self):
        for final, expected in ((9,'成功 3 次并达标'),(10,'保留第 3 次')):
            task, _, submitted = self.task([home(),ASK,SUCCESS,home(1,3),ASK,SUCCESS,home(2,4),ASK,SUCCESS,home(3,9)])
            task.script.update(allow_cumulative=True,max_rounds=1)
            task.script['minimums']['total']['力量'] = final
            self.assertIn(expected,task.run())
            self.assertEqual(submitted,[1,6,1]*3)

    def test_low_stock_equipment_change_and_result_mismatch_stop_before_next_purchase(self):
        changed = home(1,2)
        changed['text'] = changed['text'].replace('神祕紋身','其他裝備')
        for stages, error in (([home(stocks=0)],RuntimeError),
                              ([home(),ASK,SUCCESS,home(0,2)],RuntimeError),
                              ([home(),ASK,SUCCESS,changed],Changed)):
            task, _, submitted = self.task(stages)
            with self.assertRaises(error):task.run()
            self.assertLessEqual(len(submitted),3)

    def test_unknown_or_disabled_dialog_never_submits_and_timeout_is_bounded(self):
        for failure in (SnapshotChanged('changing'),False):
            task, reader, submitted = self.task([home()])
            state = reader.read_buttons()
            if failure is False:
                state['confirmable'] = False
                reader.read_buttons.side_effect = lambda:state
            else:
                reader.read_buttons.side_effect = failure
            with self.assertRaises(TimeoutError):task.run()
            self.assertEqual(submitted,[])

    def test_cancellation_or_changed_context_cannot_submit(self):
        task, reader, submitted = self.task([home(),ASK])
        _, menu = task.observe('主页',task.home)
        reader.checkpoint.side_effect = Cancelled()
        with self.assertRaises(Cancelled):task.choose(0,menu)
        self.assertEqual(submitted,[])
        reader.checkpoint.side_effect = None
        with self.assertRaises(SnapshotChanged):task.choose(0,home(1,2))
        self.assertEqual(submitted,[])

    def test_unknown_sample_breaks_stability_and_same_dialog_is_submitted_once(self):
        task, reader, submitted = self.task([home(),ASK])
        state = reader.read_buttons()
        reader.read_buttons.side_effect = [state,SnapshotChanged(),state,state]
        _, menu = task.observe('主页',task.home)
        self.assertEqual(reader.read_buttons.call_count,5)
        task.choose(0,menu)
        with self.assertRaises(SnapshotChanged):task.choose(0,menu)
        self.assertEqual(submitted,[1])

    def test_shared_client_is_used_and_closed_on_failure(self):
        self.assertTrue(issubclass(MenuMemoryTestReader,DialogClient))
        with tempfile.TemporaryDirectory() as temp:
            reader = Mock()
            with (patch('maomao.chaos.service.DialogClient',return_value=reader),
                  patch('maomao.chaos.service.MemoryChaosUpgrade') as script):
                script.return_value.run.side_effect = RuntimeError('stop')
                with self.assertRaises(RuntimeError):
                    ChaosService(Path(temp)).run_memory(dict(game_exe='game.exe'),Mock(),Mock(),Mock())
                reader.close.assert_called_once()

    def test_page_and_script_routes_keep_memory_default_and_legacy_explicit(self):
        bridge=Bridge.__new__(Bridge)
        bridge._automation=Mock()
        bridge._guard=Mock()
        bridge._guard.get_config.return_value={'config':{'game_exe':'game.exe'}}
        page=ChaosBridge(bridge,bridge._automation)
        self.assertTrue(page.run()['ok'])
        bridge._automation.start_chaos.assert_called_with('game.exe',True)
        self.assertTrue(page.run_legacy()['ok'])
        bridge._automation.start_chaos.assert_called_with('game.exe',False)
        for script,memory in (('chaos/memory',True),('chaos/three',False)):
            self.assertTrue(bridge.start_script(script)['ok'])
            bridge._automation.start_chaos.assert_called_with('game.exe',memory)

    def test_worker_memory_route_never_constructs_desktop_and_obeys_stop_generation(self):
        with tempfile.TemporaryDirectory() as temp:
            data=Path(temp);gate=InputGate()
            service=AutomationService(data,ActionService(data,gate),AttributeService(data),gate)
            service._loop=Mock()
            stop=Mock();stop.wait.return_value=False
            service.chaos.run_memory=Mock(return_value='done')
            try:
                with (patch('maomao.automation.service.Desktop') as desktop,
                      patch('maomao.automation.service.Executor') as executor):
                    self.assertEqual(service._run_chaos(dict(memory=True,game_exe=__file__),stop,0),'done')
                    desktop.assert_not_called();executor.assert_not_called()
                progress=service.chaos.run_memory.call_args.args[-1]
                service._generation+=1
                with self.assertRaises(Cancelled):progress(2)
                stop.wait.return_value=True
                service.chaos.run_memory.reset_mock()
                with self.assertRaises(Cancelled):service._run_chaos(dict(memory=True),stop,1)
                service.chaos.run_memory.assert_not_called()
                service.start_chaos(__file__,False)
                self.assertEqual(service.status()['script']['id'],'chaos/three')
                self.assertFalse(service._armed)
            finally:service.close()
