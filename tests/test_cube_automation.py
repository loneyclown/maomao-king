"""The built-in cube action uses the shared queue and memory matching, never OCR."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService, validate, write_checkpoint
from maomao.familiar import cube_progress
from maomao.familiar.cube import ACTION_ID, CubeExecutor, input_config
from maomao.ui.attribute_bridge import AttributeBridge
from maomao.windows.control import InputGate
from maomao.windows.desktop import Cancelled, Changed


def result(remaining=100, *, matched=False):
    option = dict(id=40016, text='最終傷害 : +20%') if matched else dict(id=40023, text='LUK : +14%')
    return dict(serial=321, card_id=9970770, grade_code=4, level=5, special_flag=0, cube_slot=2,
                cube_item_id=5743003, remaining=remaining, options=[dict(option) for _ in range(3)])


class CubeAutomationTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data=Path(directory.name)
        gate=InputGate()
        attributes=AttributeService(self.data)
        self.engine=AutomationService(self.data,ActionService(self.data,gate),attributes,gate)
        self.addCleanup(self.engine.close)
        doc=attributes.load()
        doc['document']['game_exe']=__file__
        final=next(key for key,t in doc['document']['templates'].items() if any(o['id']==40016 for o in t.get('familiar',{}).get('options',[])))
        self.preset=dict(id='three',name='三终',kind='template',min_confidence=.99,
                         config=dict(groups=[dict(name='最终伤害',required=3,conditions=[dict(template=final,values={'数值':{'op':'any'}})])]))
        doc['document']['presets']=[self.preset]
        attributes.save(doc['document'],doc['revision'])
        self.script=dict(id='cube',name='洗怪怪',action_id=ACTION_ID,match_id='three',maximum=2)
        config=self.engine.load()
        config['document']['scripts']=[self.script]
        self.engine.save(config['document'],config['revision'])

    def test_builtin_is_listed_and_saves_without_timing_or_region(self):
        response=AttributeBridge(self.engine.attributes,self.engine,Mock()).scripts()
        self.assertTrue(response['ok'])
        self.assertIn(ACTION_ID,[a['id'] for a in response['data']['actions']])
        snapshot=self.engine._snapshot('cube')
        self.assertIsNone(snapshot['action'])
        self.assertEqual(snapshot['source'],'memory')
        self.assertNotIn('settle_ms',snapshot['script'])
        invalid=deepcopy(self.engine.load()['document'])
        invalid['scripts'][0]['action_id']=self.engine.actions.load()['document']['actions'][0]['id']
        with self.assertRaises(ValueError):
            validate(invalid)

    def test_start_uses_serial_cube_task_and_disables_recovery(self):
        self.engine._loop=Mock()
        self.engine.start_script('cube')
        _,_,kind,value=self.engine._queue.get_nowait()
        self.assertEqual((kind,value['script']['id']),('cube','cube'))
        self.assertFalse(self.engine._armed)
        self.assertEqual(self.engine.status()['script']['type'],'怪怪方块')
        self.assertIsNone(self.engine._checkpoint)

    def test_existing_premium_result_stops_without_sending_input(self):
        snapshot = self.engine._snapshot('cube')
        key = cube_progress.configuration_key(snapshot)
        preset = snapshot['preset']
        preset['premium_groups'] = deepcopy(preset['config']['groups'])
        self.assertNotEqual(cube_progress.configuration_key(snapshot), key)
        preset['config']['groups'][0]['conditions'][0]['values']['数值'] = {'op': 'ge', 'value': '25'}
        reader = Mock()
        reader.poll.return_value = result(matched=True)
        submit = Mock()
        message = self.simulate(self.engine, snapshot, reader, submit)
        self.assertIn('属性达标', message)
        self.assertEqual(self.engine.status()['rounds'], 0)
        self.assertIn('命中极品属性组「最终伤害」', '\n'.join(self.engine.status()['logs']))
        submit.assert_not_called()

    def test_multi_rule_picks_later_match_and_preserves_single_rule_resume_key(self):
        loaded = self.engine.attributes.load()
        others = [dict(deepcopy(self.preset), id=f"option-{index}", name=f"候选 {index}")
                  for index in range(1, 6)]
        for other in others[:-1]:
            other["config"]["groups"][0]["conditions"][0]["values"]["数值"] = {"op": "ge", "value": "25"}
        loaded["document"]["presets"][0]["config"]["groups"][0]["required"] = 4
        loaded["document"]["presets"].extend(others)
        self.engine.attributes.save(loaded["document"], loaded["revision"])
        legacy_key = cube_progress.configuration_key(self.engine._snapshot("cube"))
        config = self.engine.load()
        script = config["document"]["scripts"][0]
        del script["match_id"]
        script["match_ids"] = ["three"]
        self.engine.save(config["document"], config["revision"])
        self.assertEqual(cube_progress.configuration_key(self.engine._snapshot("cube")), legacy_key)
        config = self.engine.load()
        config["document"]["scripts"][0]["match_ids"].extend(other["id"] for other in others)
        self.engine.save(config["document"], config["revision"])
        snapshot = self.engine._snapshot("cube")
        self.assertNotEqual(cube_progress.configuration_key(snapshot), legacy_key)
        reader = Mock()
        reader.poll.return_value = result(matched=True)
        submit = Mock()
        self.assertIn("属性达标", self.simulate(self.engine, snapshot, reader, submit))
        logs = "\n".join(self.engine.status()["logs"])
        self.assertIn("|规则：三终、候选 1、候选 2、候选 3、候选 4、【命中：候选 5】|来源：内存", logs)
        submit.assert_not_called()

    def test_memory_rules_progress_and_close_without_desktop_or_ocr(self):
        snapshot=self.engine._snapshot('cube')
        reader=Mock()
        reader.poll.return_value=result()
        executor=Mock()
        executor.observe.side_effect=lambda read: read()
        stop=Mock()
        stop.wait.return_value=stop.is_set.return_value=False

        def run(stop_stock, matches, progress, *, current, before_confirm):
            self.assertEqual(stop_stock, 98)
            self.assertEqual(current, result())
            self.assertFalse(matches(current))
            refreshed = result(99, matched=True)
            progress(refreshed)
            self.assertTrue(matches(refreshed))
            return dict(matched=True, result=refreshed)

        executor.run.side_effect=run
        with patch('maomao.automation.service.CubeReader',return_value=reader), patch(
                'maomao.automation.service.CubeExecutor',return_value=executor), patch(
                'maomao.automation.service.Desktop') as desktop, patch.object(self.engine.attributes,'evaluate_frame') as ocr:
            message=self.engine._run_cube(snapshot,stop,0)
        self.assertIn('属性达标',message)
        self.assertEqual(self.engine.status()['rounds'],1)
        self.assertIn('来源：内存','\n'.join(self.engine.status()['logs']))
        reader.close.assert_called_once()
        desktop.assert_not_called()
        ocr.assert_not_called()

    def test_unknown_rule_never_resets_and_cancel_closes_reader(self):
        snapshot=self.engine._snapshot('cube')
        snapshot['preset']['config']['groups'][0]['required']=4
        reader=Mock()
        reader.poll.return_value=result(matched=True)
        executor=Mock()
        executor.observe.side_effect=lambda read: read()
        stop=Mock()
        stop.wait.return_value=stop.is_set.return_value=False
        executor.run.side_effect=lambda stop_stock,matches,progress,**kwargs: matches(kwargs['current'])
        with patch('maomao.automation.service.CubeReader',return_value=reader), patch(
                'maomao.automation.service.CubeExecutor',return_value=executor):
            with self.assertRaisesRegex(ValueError,'无法按所选规则判断'):
                self.engine._run_cube(snapshot,stop,0)
            stop.is_set.return_value=True
            with self.assertRaises(Cancelled):
                self.engine._run_cube(snapshot,stop,0)
        self.assertEqual(reader.close.call_count,2)
        executor.reroll.assert_not_called()

    def simulate(self, engine, snapshot, reader, submit, *, generation=None):
        executor = object.__new__(CubeExecutor)
        executor.reader, executor.wait, executor.submit = reader, Mock(), submit
        reader.base = reader.qword.return_value = 0
        stop = Mock(wraps=Event())
        stop.wait.return_value = False
        with patch('maomao.automation.service.CubeReader', return_value=reader), patch(
                'maomao.automation.service.CubeExecutor', return_value=executor):
            return engine._run_cube(snapshot, stop, engine._generation if generation is None else generation)

    def queue_resume(self, engine):
        engine._loop = Mock()
        response = AttributeBridge(engine.attributes, engine, Mock()).resume_cube()
        self.assertTrue(response['ok'], response)
        generation, _, kind, snapshot = engine._queue.get_nowait()
        self.assertEqual(kind, 'cube')
        return generation, snapshot

    def test_resume_after_restart_keeps_original_stop_stock(self):
        reader = Mock()
        reader.poll.return_value = result()
        actions = []

        def submit(key, original, guard, *, before_commit=None):
            guard()
            actions.append(key)
            if key == 'open' and original['remaining'] == 99 and len(actions) == 3:
                raise Changed('空格未释放')
            if key == 'open_confirm':
                before_commit()
                reader.poll.return_value = result(original['remaining'] - 1)

        with self.assertRaisesRegex(Changed, '空格未释放'):
            self.simulate(self.engine, self.engine._snapshot('cube'), reader, submit)
        self.engine.stop()
        self.assertEqual(self.engine.status()['cube_resume']['available'], 1)
        self.engine.close()

        gate = InputGate()
        engine = AutomationService(self.data, ActionService(self.data, gate), AttributeService(self.data), gate)
        self.addCleanup(engine.close)
        self.assertEqual(engine.status()['cube_resume']['available'], 1)
        config = engine.load()
        config['document']['scripts'][0]['maximum'] = 5
        engine.save(config['document'], config['revision'])

        reader.poll.return_value['options'][0] = dict(id=40021, text='DEX : +14%')
        generation, snapshot = self.queue_resume(engine)
        self.assertEqual(engine.status()['rounds'], 1)
        self.assertEqual(snapshot['script']['maximum'], 2)
        self.assertIn('已到本批停止库存，方块库存 98 个', self.simulate(engine, snapshot, reader, submit, generation=generation))
        self.assertEqual(actions.count('open_confirm'), 2)
        self.assertEqual(reader.poll.return_value['remaining'], 98)
        self.assertFalse(engine.cube_checkpoint_path.exists())
        self.assertIn('已恢复洗怪怪，方块库存 99 个，本批还可用 1 个，停止库存 98 个', '\n'.join(engine.status()['logs']))

    def test_resume_uses_updated_matching_options_without_spending_next_cube(self):
        snapshot = self.engine._snapshot('cube')
        batch = dict(version=1, id='cube', maximum=5000, used=326, pending=False,
                     configuration=cube_progress.configuration_key(snapshot),
                     last=cube_progress.result_key(result(23021)))
        self.engine._cube_checkpoint = cube_progress.validate(batch)
        write_checkpoint(self.engine.cube_checkpoint_path, batch)
        self.assertEqual(self.engine._cube_checkpoint['starting_stock'], 23347)
        self.assertEqual(self.engine.status()['cube_resume']['available'], 4674)
        generation, snapshot = self.queue_resume(self.engine)
        reader = Mock()
        reader.poll.return_value = result(23021, matched=True)
        submit = Mock()
        message = self.simulate(self.engine, snapshot, reader, submit, generation=generation)
        self.assertIn('属性达标，方块库存 23021 个', message)
        submit.assert_not_called()
        self.assertFalse(self.engine.cube_checkpoint_path.exists())

    def test_resume_with_stock_already_below_stop_applies_no_input(self):
        snapshot = self.engine._snapshot('cube')
        batch = dict(version=2, id='cube', maximum=327, starting_stock=23347, pending=False,
                     configuration=cube_progress.configuration_key(snapshot),
                     last=cube_progress.result_key(result(23021)))
        self.engine._cube_checkpoint = cube_progress.validate(batch)
        generation, snapshot = self.queue_resume(self.engine)
        reader = Mock()
        reader.poll.return_value = result(23019)
        submit = Mock()
        message = self.simulate(self.engine, snapshot, reader, submit, generation=generation)
        self.assertIn('已到本批停止库存，方块库存 23019 个', message)
        self.assertIn('本批还可用 0 个', '\n'.join(self.engine.status()['logs']))
        submit.assert_not_called()

    def test_resume_checks_pending_deduction_before_sending_anything(self):
        reader = Mock()
        reader.poll.return_value = result()
        first = self.engine._snapshot('cube')
        first['script']['maximum'] = 1

        def interrupted(key, original, guard, *, before_commit=None):
            guard()
            if key == 'open_confirm':
                before_commit()
                saved = json.loads(self.engine.cube_checkpoint_path.read_text(encoding='utf-8'))
                self.assertTrue(saved['pending'])
                self.assertEqual(saved['starting_stock'], 100)
                self.assertNotIn('used', saved)
                raise Cancelled()

        with self.assertRaises(Cancelled):
            self.simulate(self.engine, first, reader, interrupted)
        self.engine.stop()
        submit = Mock()
        generation, snapshot = self.queue_resume(self.engine)
        with self.assertRaisesRegex(Changed, '上次确认的扣量仍无法核对'):
            self.simulate(self.engine, snapshot, reader, submit, generation=generation)
        self.engine.stop()
        generation, snapshot = self.queue_resume(self.engine)
        reader.poll.return_value = result(99)
        self.assertIn('已到本批停止库存，方块库存 99 个', self.simulate(self.engine, snapshot, reader, submit, generation=generation))
        submit.assert_not_called()

    def test_resume_old_unsubmitted_dialog_preserves_count_after_cancel(self):
        reader = Mock()
        reader.poll.return_value = result()
        first = self.engine._snapshot('cube')

        def interrupted(key, original, guard, *, before_commit=None):
            guard()
            if key == 'open_confirm':
                before_commit()
                raise Cancelled()

        with self.assertRaises(Cancelled):
            self.simulate(self.engine, first, reader, interrupted)
        self.engine.stop()
        generation, snapshot = self.queue_resume(self.engine)
        actions = []

        def submit(key, original, guard, *, before_commit=None):
            guard()
            actions.append(key)
            if key == 'open_confirm':
                before_commit()
                reader.poll.return_value = result(99, matched=True)

        def ready(manager):
            self.assertEqual(manager, 321)
            self.assertEqual(actions, [])
            return focus.pop(0)

        focus = [False, True]
        old_dialog = dict(result=result(), manager=321)
        with patch.object(CubeExecutor, 'confirmation', return_value=old_dialog) as confirmation, patch.object(
                CubeExecutor, 'input_ready', side_effect=ready):
            message = self.simulate(self.engine, snapshot, reader, submit, generation=generation)
        self.assertEqual(confirmation.call_count, 2)
        self.assertEqual(actions, ['open', 'open_confirm'])
        self.assertIn('属性达标，方块库存 99 个', message)
        self.assertIn('发现尚未提交的旧确认框', '\n'.join(self.engine.status()['logs']))

    def test_checkpoint_retries_transient_windows_access_error_and_preserves_previous_file(self):
        path = self.engine.cube_checkpoint_path
        write_checkpoint(path, {'used': 220})
        original_replace = Path.replace
        errors = [5, 32]

        def blocked_replace(temp, target):
            if errors:
                error = PermissionError('checkpoint is locked')
                error.winerror = errors.pop(0)
                raise error
            return original_replace(temp, target)

        with patch.object(Path, 'replace', blocked_replace), patch('maomao.automation.service.time.sleep') as wait:
            write_checkpoint(path, {'used': 221})
        self.assertEqual([call.args for call in wait.call_args_list], [(.05,), (.1,)])
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), {'used': 221})

        errors = [5] * 5
        with patch.object(Path, 'replace', blocked_replace), patch('maomao.automation.service.time.sleep') as wait:
            with self.assertRaises(PermissionError):
                write_checkpoint(path, {'used': 222})
        self.assertEqual(wait.call_count, 4)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), {'used': 221})

    def test_resume_rejects_changed_rule_and_changed_target_without_sending(self):
        reader = Mock()
        reader.poll.return_value = result()
        with self.assertRaises(Cancelled):
            self.simulate(self.engine, self.engine._snapshot('cube'), reader, Mock(side_effect=Cancelled()))
        self.engine.stop()
        attrs = self.engine.attributes.load()
        edited = deepcopy(attrs['document'])
        edited['presets'][0]['config']['groups'][0]['required'] = 2
        updated = self.engine.attributes.save(edited, attrs['revision'])
        with self.assertRaisesRegex(ValueError, '匹配规则已变化'):
            self.engine.resume_cube()
        self.engine.attributes.save(attrs['document'], updated['revision'])

        submit = Mock()
        for current, message in ((dict(result(), serial=322), '原怪怪'),
                                 (result(101, matched=True), '方块库存.*存档 100，当前 101')):
            generation, snapshot = self.queue_resume(self.engine)
            reader.poll.return_value = current
            with self.assertRaisesRegex(Changed, message):
                self.simulate(self.engine, snapshot, reader, submit, generation=generation)
            self.engine.stop()
        submit.assert_not_called()

    def test_builtin_cannot_be_resumed_after_login(self):
        config=self.engine.load()
        config['document']['recovery']['steps']=[dict(kind='script',id='cube')]
        with self.assertRaisesRegex(ValueError,'不能加入重登恢复'):
            self.engine.save(config['document'],config['revision'])

    def test_legacy_coordinates_are_ignored_by_keyboard_config(self):
        script=dict(self.script,cube_point=dict(x=-320,y=99999),cube_baseline=dict(width=0))
        self.assertEqual(input_config(script),dict(baseline=None,points=dict(open=None)))
