from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from maomao.chat.native import SnapshotChanged
from maomao.chaos.engine import ChaosUpgrade, meets_minimums
from maomao.chaos.native import parse_home
from maomao.chaos.service import ChaosService, DEFAULT, validate
from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.windows.control import InputGate
from maomao.windows.desktop import Cancelled, Changed


class ChaosTests(unittest.TestCase):
    def menu(self, text='已還原！', dialog_type=0):
        return dict(identity=(1, 2, 0, ()), text=text, options=(), index=None, dialog_type=dialog_type)

    def input_task(self, menu):
        task = self.task()
        del task.enter
        task.executor.frame = Mock(identity=(10, 20, 30))
        task.executor.expected = (10, 20, 30)
        task.reader.process_identity = (20, 30)
        task.reader.read_menu.return_value = menu
        return task

    def test_real_public_home_text_and_sparse_option_ids(self):
        menu = json.loads((Path(__file__).parent / 'fixtures/chaos-home-menu.json').read_text(encoding='utf-8'))
        task = self.task()
        self.assertEqual(task.home(menu), (0, (0,)*6, 0, 1, (7071, 4884, 3447)))
        self.assertEqual(task.equipment, '神祕紋身')
        menu['options'].reverse()
        self.assertEqual(task.home(menu)[2:4], (4, 3))
        menu['text'] = menu['text'].replace('神祕紋身', '其他裝備')
        with self.assertRaises(Changed):
            task.home(menu)

    def test_single_button_enter_and_yes_no_never_uses_keyboard(self):
        menu = self.menu()
        task = self.input_task(menu)
        task.enter(menu)
        self.assertEqual([c.args for c in task.executor.key.call_args_list], [(0x0D, True), (0x0D, False)])
        task = self.input_task(self.menu(dialog_type=1))
        with self.assertRaisesRegex(SnapshotChanged, '不使用回车'):
            task.enter(self.menu(dialog_type=1))
        task.executor.key.assert_not_called()

    def visual_yes_task(self, phase, show_yes=True):
        menu = self.menu(dialog_type=1)
        task = self.input_task(menu)
        del task.click_yes
        canvas = Image.new('RGB', (800, 600), (100, 100, 100))
        assets = Path(__file__).parents[1] / 'maomao/chaos/assets'
        with Image.open(assets / f'{phase}.png') as anchor:
            canvas.paste(anchor, (100, 100))
        dx, dy = {'ask': (112, 91), 'reset_ask': (142, 84)}[phase]
        with Image.open(assets / 'yes.png') as button:
            box = (100 + dx, 100 + dy, button.width, button.height)
            if show_yes:
                canvas.paste(button, box[:2])
        task.d.frame.return_value = Mock(identity=task.executor.expected,
                                         bounds=(0, 0, 800, 600), image=canvas)
        clock = [0.]
        task.clock = lambda: clock[0]
        task.executor.wait.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        return task, menu, box

    def test_yes_click_matches_real_templates_twice_and_never_presses_keys(self):
        for phase in ('ask', 'reset_ask'):
            task, menu, (x, y, w, h) = self.visual_yes_task(phase)
            task.click_yes(menu, phase)
            self.assertEqual(task.d.frame.call_count, 2)
            task.d.click.assert_called_once_with(task.d.frame.return_value,
                                                [x/800, y/600, (x+w)/800, (y+h)/600])
            task.executor.key.assert_not_called()
            with self.assertRaises(SnapshotChanged):
                task.click_yes(menu, phase)
            self.assertEqual(task.d.click.call_count, 1)

    def test_users_highlighted_yes_button_is_detected_in_supplied_screenshot(self):
        task, menu, _ = self.visual_yes_task('ask')
        with Image.open(Path(__file__).parent / 'fixtures/chaos-yes-prompt.png') as image:
            image = image.convert('RGB')
        task.d.frame.return_value.image = image
        task.click_yes(menu, 'ask')
        width, height = image.size
        task.d.click.assert_called_once_with(task.d.frame.return_value,
                                            [417/width, 163/height, 473/width, 180/height])
        task.executor.key.assert_not_called()

    def test_missing_yes_or_changed_dialog_never_falls_back_to_enter(self):
        task, menu, _ = self.visual_yes_task('ask', show_yes=False)
        with self.assertRaisesRegex(TimeoutError, '不改用回车'):
            task.click_yes(menu, 'ask')
        task.d.click.assert_not_called()
        task.executor.key.assert_not_called()
        task, menu, _ = self.visual_yes_task('ask')
        task.reader.read_menu.side_effect = [menu, self.menu('其他提示', 1)]
        with self.assertRaises(SnapshotChanged):
            task.click_yes(menu, 'ask')
        task.d.click.assert_not_called()
        task.executor.key.assert_not_called()

    def test_yes_click_stops_on_focus_loss_or_cancellation(self):
        for failure in (Changed(), Cancelled()):
            task, menu, _ = self.visual_yes_task('ask')
            task.executor.wait.side_effect = failure
            with self.assertRaises(type(failure)):
                task.click_yes(menu, 'ask')
            task.d.click.assert_not_called()
            task.executor.key.assert_not_called()

    def test_changed_dialog_focus_process_or_cancel_does_not_send_enter(self):
        menu = self.menu()
        task = self.input_task(menu)
        task.reader.read_menu.return_value = self.menu('其他提示')
        with self.assertRaises(SnapshotChanged):
            task.enter(menu)
        task.executor.key.assert_not_called()
        task = self.input_task(menu)
        task.executor.wait.side_effect = Cancelled()
        with self.assertRaises(Cancelled):
            task.enter(menu)
        self.assertEqual(task.executor.key.call_args_list[-1].args, (0x0D, False))
        for failure in ('focus', 'process'):
            task = self.input_task(menu)
            if failure == 'focus':
                task.executor.check.side_effect = Changed()
            else:
                task.reader.process_identity = (999, 30)
            with self.assertRaises(Changed):
                task.enter(menu)
            task.executor.key.assert_not_called()

    def test_prompt_classification_uses_text_and_dispatches_yes_to_visual_click(self):
        task = self.task()
        self.assertTrue(task.result(self.menu('恭喜你，強混成功，屬性上漲！\n力量:18')))
        self.assertFalse(task.result(self.menu('失敗了，但是有祝福卷軸，裝備沒有損失升級次數')))
        self.assertIsNone(task.result(self.menu('其他操作成功')))
        self.assertIsNone(task.result(self.menu('恭喜你，強混成功，屬性上漲！', 1)))
        prompts = (
            ('ask', self.menu('系統將會自動使用《祝福卷軸》，是否對神祕紋身使用強混大師？', 1), True),
            ('reset_ask', self.menu('是否進行還原？！', 1), True),
            ('reset_done', self.menu(), False),
        )
        for phase, menu, yes in prompts:
            def observe(_, read):
                self.assertTrue(read(menu))
                self.assertIsNone(read(self.menu('不相關提示', menu['dialog_type'])))
                return True, menu
            task.observe = Mock(side_effect=observe)
            task.confirm('提示', phase)
            if yes:
                task.click_yes.assert_called_with(menu, phase)
            else:
                task.enter.assert_called_with(menu)

    def test_choice_uses_shared_pointer_selection_before_enter(self):
        menu = self.menu()
        task = self.input_task(menu)
        with patch('maomao.chaos.engine.select_option', return_value=menu) as select:
            task.choose(1, menu)
        select.assert_called_once_with(task.reader, menu, 1, task.executor)
        self.assertEqual(task.executor.key.call_args_list[0].args, (0x0D, True))
        self.assertIn((.2,), [c.args for c in task.executor.wait.call_args_list])

    def test_submitted_dialog_cannot_receive_another_enter(self):
        menu = self.menu()
        task = self.input_task(menu)
        task.enter(menu)
        with self.assertRaisesRegex(SnapshotChanged, '不重复回车'):
            task.enter(menu)
        self.assertEqual(task.executor.key.call_count, 2)
        self.assertEqual(task.executor.wait.call_args_list[-1].args, (.25,))

    def test_old_submitted_menu_is_ignored_until_the_dialog_changes(self):
        old, new = self.menu('旧提示'), self.menu()
        task = self.input_task(old)
        task._submitted = old
        task.reader.read_menu.side_effect = [old, old, new, new, new]
        read = Mock(side_effect=lambda m: m['text'])
        self.assertEqual(task.observe('新提示', read), (new['text'], new))
        self.assertTrue(all(c.args[0] != old for c in read.call_args_list))

    def test_skip_text_clicks_only_verified_portrait_and_stops_if_menu_changes(self):
        menu = self.menu()
        task = self.input_task(menu)
        del task.skip_text
        frame = Mock(identity=task.executor.expected, image=Image.new('RGB', (800, 600)))
        task.d.frame.return_value = frame
        with patch('maomao.chaos.engine.find_feature', return_value=(10, 20, 80, 16)):
            self.assertTrue(task.skip_text(menu))
        task.d.click.assert_called_once_with(frame, [10/800, 20/600, 90/800, 36/600])
        task.executor.key.assert_not_called()
        task.d.click.reset_mock()
        with patch('maomao.chaos.engine.find_feature', return_value=None):
            self.assertFalse(task.skip_text(menu))
        task.d.click.assert_not_called()
        task.reader.read_menu.side_effect = [menu, self.menu('其他对话')]
        with patch('maomao.chaos.engine.find_feature', return_value=(10, 20, 80, 16)):
            with self.assertRaises(SnapshotChanged):
                task.skip_text(menu)
        task.d.click.assert_not_called()

    def test_observe_does_not_accept_old_sample_after_unknown(self):
        menu = self.menu()
        task = self.input_task(menu)
        task.reader.read_menu.side_effect = [menu, SnapshotChanged(), menu, menu]
        self.assertEqual(task.observe('结果', lambda m: m['text']), (menu['text'], menu))
        self.assertEqual(task.reader.read_menu.call_count, 4)

    def test_complete_flow_failure_reset_and_three_successes_after_skipping_text(self):
        sample = json.loads((Path(__file__).parent / 'fixtures/chaos-home-menu.json').read_text(encoding='utf-8'))
        def home(count, strength):
            menu = deepcopy(sample)
            menu['dialog_type'] = 6
            menu['index'] = 1
            menu['text'] = menu['text'].replace('力量：0', f'力量：{strength}').replace('已升級次數：0', f'已升級次數：{count}')
            return menu
        ask = self.menu('系統將會自動使用《祝福卷軸》，是否對神祕紋身使用強混大師？', 1)
        success = self.menu('恭喜你，強混成功，屬性上漲！')
        failure = self.menu('失敗了，但是有祝福卷軸，裝備沒有損失升級次數')
        stages = [home(0, 0), ask, failure, home(0, 0), ask, success, home(1, 1),
                  self.menu('是否進行還原？！', 1), self.menu(), home(0, 0),
                  ask, success, home(1, 2), ask, success, home(2, 5), ask, success, home(3, 9)]
        state = dict(stage=0, menu=deepcopy(stages[0]))
        task = self.input_task(state['menu'])
        task.reader.read_menu.side_effect = lambda: deepcopy(state['menu'])
        task.reader.snapshot.side_effect = lambda _: deepcopy(state['menu'])
        chosen = []
        def key(code, down):
            if not down:
                return
            if code in (0x26, 0x28):
                state['menu']['index'] += 1 if code == 0x28 else -1
            elif code == 0x0D:
                if state['menu']['options']:
                    chosen.append(state['menu']['options'][state['menu']['index']][0])
                state['stage'] += 1
                state['menu'] = deepcopy(stages[state['stage']])
        task.executor.key.side_effect = key
        task.click_yes.side_effect = lambda *_: key(0x0D, True)
        self.assertIn('成功 3 次并达标', task.run())
        self.assertEqual(chosen, [1, 1, 2, 1, 1, 1])
        self.assertEqual(state['stage'], len(stages)-1)
        task.d.frame.assert_not_called()
        task.d.click.assert_not_called()
        self.assertEqual(task.skip_text.call_count, len(stages))

    def test_queue_is_shared_cancellable_and_does_not_resume_on_login(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            gate = InputGate()
            service = AutomationService(data, ActionService(data,gate), AttributeService(data), gate)
            service._loop = Mock()
            try:
                service.start_chaos(__file__)
                state = service.status()
                self.assertTrue(state["active"])
                self.assertEqual(state["script"]["id"], "chaos/memory")
                self.assertEqual(state["script"]["maximum"], 100)
                self.assertFalse(service._armed)
                with self.assertRaises(ValueError):
                    service.start_chaos(__file__)
                service.stop()
                self.assertFalse(service.status()["active"])
            finally:
                service.close()

    def test_worker_always_releases_inputs_and_ignores_old_progress(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            gate = InputGate()
            service = AutomationService(data, ActionService(data,gate), AttributeService(data), gate)
            executor = Mock()
            service.chaos.run = Mock(side_effect=RuntimeError("failed"))
            try:
                with (patch("maomao.automation.service.Desktop"), 
                      patch("maomao.automation.service.Executor",return_value=executor)):
                    with self.assertRaisesRegex(RuntimeError,"failed"):
                        service._run_chaos(dict(game_exe=__file__,memory=False),Mock(),0)
                executor.release_all.assert_called_once()
                progress = service.chaos.run.call_args.args[-1]
                service._generation += 1
                with self.assertRaises(Cancelled):
                    progress(3)
                self.assertEqual(service.status()["rounds"],0)
            finally:
                service.close()

    def test_live_home_memory_fixture(self):
        rows = json.loads((Path(__file__).parent / "fixtures/chaos-home-memory.json").read_text(encoding="utf-8"))
        self.assertEqual(parse_home(''.join(row['text'] for row in rows)), dict(count=0, stats=(0,)*6, stocks=(4841,3192,2783), equipment="永恆法師手套"))
        incomplete = deepcopy(rows)
        incomplete[14]["text"] = ""
        with self.assertRaises(SnapshotChanged):
            parse_home(''.join(row['text'] for row in incomplete))
        zero_stock = deepcopy(rows)
        zero_stock[23]["text"] = "0"
        self.assertEqual(parse_home(''.join(row['text'] for row in zero_stock))["stocks"], (0,3192,2783))

    def test_threshold_permutations_require_distinct_stats_and_both_attacks(self):
        target = (30,30,0,0,38,48)
        self.assertTrue(meets_minimums((0,0,31,30,48,38),target,True,True))
        self.assertFalse(meets_minimums((0,0,31,0,48,38),target,True,True))
        self.assertFalse(meets_minimums((0,0,31,30,48,37),target,True,True))

    def test_config_rejects_invalid_thresholds_and_persists_all_options(self):
        with tempfile.TemporaryDirectory() as temp:
            service = ChaosService(Path(temp))
            result = service.store.read()
            doc = result["document"]
            doc.update(max_rounds=2, allow_attack_swap=True, allow_stat_swap=True, allow_cumulative=True)
            doc["minimums"]["total"]["智力"] = 30
            self.assertEqual(service.store.save(doc, result["revision"])["document"], doc)
            invalid = deepcopy(doc)
            invalid["minimums"]["single"]["魔法攻击"] = 19
            with self.assertRaises(ValueError):
                validate(invalid)
            with self.assertRaises(ValueError):
                service.prepare("")

    def task(self):
        config = deepcopy(DEFAULT)
        config["minimums"]["single"]["力量"] = 2
        config["minimums"]["total"]["力量"] = 9
        task = ChaosUpgrade(Mock(), Mock(), config, Mock(), Mock(), Mock())
        task.enter = Mock()
        task.click_yes = Mock()
        task.skip_text = Mock(return_value=True)
        return task

    def test_failures_retry_two_layers_reset_and_limit_preserves_last_result(self):
        task = self.task()
        task.script["max_rounds"] = 2
        def home(count, strength, stock=(10,10,10)):
            return (count,(strength,0,0,0,0,0),"start","reset",stock),"home"
        success = True,"result"
        observations = [home(0,0), (False,"result"), home(0,0), success, home(1,1),
                        home(0,0), success, home(1,2), success, home(2,4), success, home(3,6)]
        with (patch.object(task,"observe",side_effect=observations),
              patch.object(task,"confirm"), patch.object(task,"choose") as click):
            self.assertIn("已达最大重刷轮数 2", task.run())
        self.assertEqual(sum(c.args[0]=="reset" for c in click.call_args_list),1)
        self.assertEqual(task.progress.call_args_list[-1].args,(2,))

    def test_cumulative_progress_uses_success_count_and_checks_final_minimums(self):
        def stats(value, attack=0):
            return (0,value,0,0,attack,0)

        for cumulative, second, final_min, expected in (
            (True,23,30,"成功 3 次并达标"),
            (False,23,30,"保留第 2 次"),
            (True,19,30,"保留第 2 次"),
            (True,23,31,"保留第 3 次"),
        ):
            task=self.task()
            task.script.update(allow_cumulative=cumulative,allow_stat_swap=True,max_rounds=1)
            task.script["minimums"]["single"].update(力量=10)
            task.script["minimums"]["total"].update(力量=final_min)
            def home(count, value):
                return (count,stats(value),"start","reset",(10,10,10)),"home"
            success=True,"result"
            observations=[home(0,0),success,home(1,18),(False,"result"),home(1,18),
                          success,home(2,second),success,home(3,30)]
            with (self.subTest(cumulative=cumulative,second=second,final_min=final_min),
                  patch.object(task,"observe",side_effect=observations),
                  patch.object(task,"confirm"),patch.object(task,"choose")):
                self.assertIn(expected,task.run())

    def test_cumulative_progress_requires_distinct_stats_and_attack_minimums(self):
        for second, expected in (
            ((23,19,0,0,28,0),"保留第 2 次"),
            ((23,20,0,0,27,0),"保留第 2 次"),
            ((23,20,0,0,28,0),"成功 3 次并达标"),
        ):
            task=self.task()
            task.script.update(allow_cumulative=True,allow_stat_swap=True,allow_attack_swap=True,max_rounds=1)
            task.script["minimums"]["single"].update(力量=10,敏捷=10,魔法攻击=14)
            task.script["minimums"]["total"].update(力量=30,敏捷=30,魔法攻击=46)
            def home(count, values):
                return (count,values,"start","reset",(10,10,10)),"home"
            success=True,"result"
            frames=[home(0,(0,)*6),success,home(1,(18,18,0,0,18,0)),
                    success,home(2,second),success,home(3,(30,30,0,0,46,0))]
            with (self.subTest(second=second),patch.object(task,"observe",side_effect=frames),
                  patch.object(task,"confirm"),patch.object(task,"choose")):
                self.assertIn(expected,task.run())

    def test_cumulative_option_defaults_off_and_requires_boolean(self):
        doc=deepcopy(DEFAULT)
        self.assertFalse(doc["allow_cumulative"])
        doc.pop("allow_cumulative")
        self.assertEqual(validate(doc),doc)
        doc["allow_cumulative"]="true"
        with self.assertRaisesRegex(ValueError,"allow_cumulative"):
            validate(doc)

    def test_missing_memory_and_zero_stock_cannot_send_purchase(self):
        task = self.task()
        with patch.object(task,"observe",return_value=((0,(0,)*6,"start","reset",(1,0,1)),"home")):
            with patch.object(task,"choose") as click, self.assertRaisesRegex(RuntimeError,"卷轴不足"):
                task.run()
            click.assert_not_called()
        with self.assertRaises(SnapshotChanged):
            task.home(dict(text='強混大師 您當前第一格裝備', options=()))



if __name__ == "__main__":
    unittest.main()
