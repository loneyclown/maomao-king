import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from maomao.widgets import COMPACT_SIZES, WidgetRegistry
from maomao.trade.statistics import TradeStatistics
from maomao.trade.service import TradeService
from maomao.ui.bridge import Bridge
from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.guard.service import GuardService
from maomao.memory.service import MemoryService
from maomao.windows.control import InputGate
from maomao.automation.widget import register_farming, register_widgets as register_automation
from maomao.party.widget import register_widgets as register_party


class WidgetTests(unittest.TestCase):
    def test_farming_countdowns_use_the_cached_deadlines(self):
        service = Mock()
        timers = dict(attack_at=400, buff_until=760, buff_status='生效中')
        service.farming_status.return_value = dict(active=True, timers=timers, message='运行中', logs=[])
        register_farming(self.registry, service, lambda: 'game.exe')
        with patch('maomao.automation.widget.time.monotonic', side_effect=[100, 101, 102, 400]):
            first = self.registry.snapshots()['widgets']['farming.overview']
            second = self.registry.snapshots()['widgets']['farming.overview']
            timers.update(buff_until=None, buff_status='读取失败')
            unknown = self.registry.snapshots()['widgets']['farming.overview']
            pending = self.registry.snapshots()['widgets']['farming.overview']
        self.assertEqual([row['value'] for row in first['metrics']], ['05:00', '11:00'])
        self.assertEqual([row['value'] for row in second['metrics']], ['04:59', '10:59'])
        self.assertEqual([row['value'] for row in unknown['metrics']], ['04:58', '读取失败'])
        self.assertEqual(pending['metrics'][0]['value'], '待发送')

    def test_multiple_repeat_choices_are_validated_against_whitelist(self):
        state=dict(choices=[dict(id='one',label='One'),dict(id='two',label='Two')],
                   repeat_choice='one',repeat_choices=['one','two'])
        WidgetRegistry.validate_snapshot(state)
        for invalid in ('two',['forged'],[123],None):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                WidgetRegistry.validate_snapshot(dict(state,repeat_choices=invalid))

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.registry = WidgetRegistry(self.data)

    def test_party_widget_routes_escape_start_and_stop_on_shared_worker(self):
        service, bridge = Mock(), Mock()
        service.status.return_value = dict(active=False, script=None, message='', logs=[])
        register_party(self.registry, service, bridge)
        self.assertIsNone(self.registry.snapshots()['widgets']['automation.party']['error'])
        self.registry.invoke('automation.party', 'start', 'party/escape/map1')
        bridge.run_escape.assert_called_once_with('party/escape/map1')
        service.status.return_value.update(active=True,script=dict(id='party/escape/map1'))
        with self.assertRaises(ValueError):
            self.registry.invoke('automation.party', 'start', 'party/escape/map1')
        self.registry.invoke('automation.party', 'stop')
        service.stop.assert_called_once_with()
        service.status.return_value['script'] = dict(id='familiar/cards')
        with self.assertRaises(ValueError):
            self.registry.invoke('automation.party', 'stop')

    def test_escape_start_uses_guard_game_exe(self):
        bridge = Bridge.__new__(Bridge)
        bridge._guard, bridge._automation = Mock(), Mock()
        bridge._guard.get_config.return_value = dict(config=dict(game_exe='selected-game.exe'))
        self.assertTrue(bridge.start_script('party/escape/map1')['ok'])
        bridge._automation.start_escape.assert_called_once_with('selected-game.exe','party/escape/map1')

    def test_party_complete_circuit_routes_count_and_shows_completed_cycles(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,script=None,message='',logs=[],rounds=0)
        register_party(self.registry,service,bridge)
        state=self.registry.snapshots()['widgets']['automation.party']
        self.assertIsNone(state['error'])
        self.assertEqual(state['choices'][0]['id'],'party/escape/circuit')
        self.registry.invoke('automation.party','start',dict(id='party/escape/circuit',maximum=3))
        bridge.run_escape.assert_called_once_with('party/escape/circuit',maximum=3)
        service.status.return_value.update(active=True,script=dict(id='party/escape/circuit',maximum=3),rounds=1)
        state=self.registry.snapshots()['widgets']['automation.party']
        self.assertEqual(state['current_choice'],'party/escape/circuit')
        self.assertEqual([m['value'] for m in state['metrics']],[1,3])
        self.registry.invoke('automation.party','stop')
        service.stop.assert_called_once_with()
        host=Bridge.__new__(Bridge)
        host._guard,host._automation=Mock(),Mock()
        host._guard.get_config.return_value=dict(config=dict(game_exe='game.exe'))
        host.run_escape('party/escape/circuit',maximum=3)
        host._automation.start_escape.assert_called_once_with('game.exe','party/escape/circuit',maximum=3)

    def test_party_circuit_rejects_forged_counts_and_single_map_repeat_payload(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,script=None,message='',logs=[])
        register_party(self.registry,service,bridge)
        invalid=[dict(id='party/escape/circuit',maximum=n) for n in (0,-1,1000001,True,2.5,'3',None)]
        invalid += [dict(id='party/escape/map1',maximum=3),dict(id='party/escape/circuit'),
                    dict(id='party/escape/circuit',maximum=2,forged=True)]
        for value in invalid:
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.registry.invoke('automation.party','start',value)
        bridge.run_escape.assert_not_called()

    def test_home_lists_only_complete_party_routes(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,script=None,message='',logs=[],rounds=0)
        service.load.return_value=dict(document=dict(scripts=[]))
        service.trade.catalog.return_value=[]
        register_party(self.registry,service,bridge)
        register_automation(self.registry,service,bridge)
        party=self.registry.snapshots()['widgets']['automation.party']
        runner=self.registry.snapshots()['widgets']['automation.runner']
        self.assertIsNone(party['error'])
        self.assertIsNone(runner['error'])
        self.assertEqual([row['id'] for row in runner['choices'] if row['group']=='组队'],
                         ['party/escape/circuit','party/moo/circuit','party/moo/direct-circuit',
                          'party/pirate/circuit','party/dragon-rider/circuit'])
        self.assertIn('party/dragon-rider/circuit',party['repeat_choices'])
        self.assertIn('party/moo/map1',[row['id'] for row in party['choices']])
        with self.assertRaises(ValueError):
            self.registry.invoke('automation.runner','resume_dragon')
        service.status.return_value['dragon_resume']=dict(rounds=0,maximum=60)
        self.registry.invoke('automation.runner','resume_dragon')
        bridge.party_resume_dragon.assert_called_once_with()
        self.registry.invoke('automation.party','start','party/moo/map1')
        bridge.run_escape.assert_called_once_with('party/moo/map1')
        bridge.run_escape.reset_mock()
        with self.assertRaises(ValueError):
            self.registry.invoke('automation.runner','start','party/moo/map1')
        bridge.run_escape.assert_not_called()
        service.status.return_value.update(active=True,script=dict(id='party/moo/map1',maximum=None))
        self.assertEqual(self.registry.snapshots()['widgets']['automation.party']['current_choice'],'party/moo/map1')
        self.registry.invoke('automation.party','stop')
        service.stop.assert_called_once_with()
        host=Bridge.__new__(Bridge)
        host._guard,host._automation=Mock(),Mock()
        host._guard.get_config.return_value=dict(config=dict(game_exe='selected-game.exe'))
        self.assertTrue(host.start_script('party/moo/map1')['ok'])
        host._automation.start_escape.assert_called_once_with('selected-game.exe','party/moo/map1')

    def test_moo_map2_choice_starts_from_party_page(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,script=None,message='',logs=[],rounds=0)
        service.load.return_value=dict(document=dict(scripts=[]))
        service.trade.catalog.return_value=[]
        register_party(self.registry,service,bridge)
        register_automation(self.registry,service,bridge)
        state=self.registry.snapshots()['widgets']['automation.party']
        self.assertTrue(any(row['id']=='party/moo/map2' for row in state['choices']))
        self.registry.invoke('automation.party','start','party/moo/map2')
        bridge.run_escape.assert_called_once_with('party/moo/map2')
        host=Bridge.__new__(Bridge)
        host._guard,host._automation=Mock(),Mock()
        host._guard.get_config.return_value=dict(config=dict(game_exe='game.exe'))
        self.assertTrue(host.start_script('party/moo/map2')['ok'])
        host._automation.start_escape.assert_called_once_with('game.exe','party/moo/map2')

    def test_party_map2_choice_starts_selected_map_and_keeps_stop_available(self):
        service, bridge = Mock(), Mock()
        service.status.return_value = dict(active=False, script=None, message='', logs=[])
        register_party(self.registry, service, bridge)
        self.registry.invoke('automation.party', 'start', 'party/escape/map2')
        bridge.run_escape.assert_called_once_with('party/escape/map2')
        service.status.return_value.update(active=True,script=dict(id='party/escape/map2'))
        state=self.registry.snapshots()['widgets']['automation.party']
        self.assertIsNone(state['error'])
        self.assertEqual(state['current_choice'],'party/escape/map2')
        self.registry.invoke('automation.party','stop')
        service.stop.assert_called_once_with()
        host=Bridge.__new__(Bridge)
        host._guard,host._automation=Mock(),Mock()
        host._guard.get_config.return_value=dict(config=dict(game_exe='selected-game.exe'))
        self.assertTrue(host.start_script('party/escape/map2')['ok'])
        host._automation.start_escape.assert_called_once_with('selected-game.exe','party/escape/map2')

    def test_party_map3_choice_routes_to_correct_script(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,script=None,message='',logs=[])
        register_party(self.registry,service,bridge)
        self.registry.invoke('automation.party','start','party/escape/map3')
        bridge.run_escape.assert_called_once_with('party/escape/map3')
        service.status.return_value.update(active=True,script=dict(id='party/escape/map3'))
        self.assertEqual(self.registry.snapshots()['widgets']['automation.party']['current_choice'],
                         'party/escape/map3')
        self.registry.invoke('automation.party','stop')
        service.stop.assert_called_once_with()
        host=Bridge.__new__(Bridge)
        host._guard,host._automation=Mock(),Mock()
        host._guard.get_config.return_value=dict(config=dict(game_exe='selected-game.exe'))
        self.assertTrue(host.start_script('party/escape/map3')['ok'])
        host._automation.start_escape.assert_called_once_with('selected-game.exe','party/escape/map3')

    def test_party_map4_choice_routes_to_teleport_script(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,script=None,message='',logs=[])
        register_party(self.registry,service,bridge)
        self.registry.invoke('automation.party','start','party/escape/map4')
        bridge.run_escape.assert_called_once_with('party/escape/map4')
        service.status.return_value.update(active=True,script=dict(id='party/escape/map4'))
        self.assertEqual(self.registry.snapshots()['widgets']['automation.party']['current_choice'],
                         'party/escape/map4')
        self.registry.invoke('automation.party','stop')
        service.stop.assert_called_once_with()
        host=Bridge.__new__(Bridge)
        host._guard,host._automation=Mock(),Mock()
        host._guard.get_config.return_value=dict(config=dict(game_exe='selected-game.exe'))
        self.assertTrue(host.start_script('party/escape/map4')['ok'])
        host._automation.start_escape.assert_called_once_with('selected-game.exe','party/escape/map4')

    def test_party_map5_choice_routes_to_clear_then_f_script(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,script=None,message='',logs=[])
        register_party(self.registry,service,bridge)
        state=self.registry.snapshots()['widgets']['automation.party']
        self.assertIn(dict(id='party/escape/map5',label='逃脱 · 地图5'),state['choices'])
        self.registry.invoke('automation.party','start','party/escape/map5')
        bridge.run_escape.assert_called_once_with('party/escape/map5')
        service.status.return_value.update(active=True,script=dict(id='party/escape/map5'))
        self.assertEqual(self.registry.snapshots()['widgets']['automation.party']['current_choice'],
                         'party/escape/map5')
        self.registry.invoke('automation.party','stop')
        service.stop.assert_called_once_with()
        host=Bridge.__new__(Bridge)
        host._guard,host._automation=Mock(),Mock()
        host._guard.get_config.return_value=dict(config=dict(game_exe='selected-game.exe'))
        self.assertTrue(host.start_script('party/escape/map5')['ok'])
        host._automation.start_escape.assert_called_once_with('selected-game.exe','party/escape/map5')

    def test_familiar_script_choice_starts_monitor_and_opens_own_settings(self):
        service=Mock()
        service.status.return_value=dict(active=False,script=None,rounds=0,message='',logs=[])
        service.load.return_value=dict(document=dict(scripts=[]))
        service.trade.catalog.return_value=[]
        bridge=Mock()
        register_automation(self.registry,service,bridge)
        self.registry.invoke('automation.runner','start','familiar/cards')
        bridge.run_familiar.assert_called_once_with()
        service.start_script.assert_not_called()
        self.registry.invoke('automation.runner','manage','familiar/cards')
        bridge.open_familiar.assert_called_once_with()

    def test_familiar_rounds_are_rendered_as_cards_in_task_metrics(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,rounds=100,message='',logs=[],
            script=dict(id='familiar/cards',name='怪怪开卡',type='怪怪',maximum=1000))
        service.load.return_value=dict(document=dict(scripts=[]))
        service.trade.catalog.return_value=[]
        register_automation(self.registry,service,bridge)
        state=self.registry.snapshots()['widgets']['automation.runner']
        self.assertIsNone(state['error'])
        self.assertEqual([(m['value'],m['unit']) for m in state['metrics'][1:]],[(1000,'张'),(1000,'张')])

    def test_home_resume_cube_uses_saved_batch(self):
        service, bridge = Mock(), Mock()
        service.status.return_value = dict(active=False, rounds=0, message='', logs=[], script=None)
        service.load.return_value = dict(document=dict(scripts=[]))
        service.trade.catalog.return_value = []
        register_automation(self.registry, service, bridge)
        with self.assertRaises(ValueError):
            self.registry.invoke('automation.runner', 'resume_cube')
        service.status.return_value['cube_resume'] = dict(available=4963)
        state = self.registry.snapshots()['widgets']['automation.runner']
        control = next(action for action in state['actions'] if action['id'] == 'resume_cube')
        self.assertIn('还可用 4963 个', control['label'])
        self.registry.invoke('automation.runner', 'resume_cube')
        service.resume_cube.assert_called_once_with()

    def test_listener_runs_do_not_appear_as_current_tasks_or_use_runner_controls(self):
        gate = InputGate()
        actions = ActionService(self.data, gate)
        service = AutomationService(self.data, actions, AttributeService(self.data), gate)
        self.addCleanup(service.close)
        register_automation(self.registry, service, Mock())
        for phase, status in (('garden',service.garden_status), ('mystery_shop',service.mystery_shop_status)):
            with self.subTest(phase=phase):
                service._listener_kind = phase
                service.report(phase, '正在巡检')
                state = self.registry.snapshots()['widgets']['automation.runner']
                self.assertFalse(state['active'])
                self.assertIsNone(state['current_choice'])
                self.assertEqual(state['metrics'][0]['value'], '无')
                self.assertEqual(state['message'], '暂无运行中的脚本')
                self.assertFalse(any(a['enabled'] for a in state['actions'] if a['id'] in ('start','stop')))
                self.assertFalse(any('正在巡检' in message for message in state['logs']))
                self.assertTrue(any('正在巡检' in message for message in status()['logs']))
                service.stop_runner()
                self.assertTrue(service.status()['active'])
                service.report('complete', '巡检结束')
                state = self.registry.snapshots()['widgets']['automation.runner']
                self.assertEqual(state['metrics'][0]['value'], '无')
                self.assertTrue(next(action['enabled'] for action in state['actions'] if action['id']=='start'))

    def test_unified_task_groups_dispatch_and_party_count_use_existing_services(self):
        service,bridge=Mock(),Mock()
        service.status.return_value=dict(active=False,script=None,rounds=0,message='',logs=[])
        service.load.return_value=dict(document=dict(scripts=[dict(id='wash',name='洗属性方案',match_id='saved')]))
        service.attributes.load.return_value=dict(document=dict(presets=[
            dict(id='saved',name='脚本规则',region=[0,0,1,1]),
            dict(id='other',name='临时规则',region=[0,0,1,1]),
            dict(id='missing-region',name='无识别区域'),
        ]))
        service.trade=TradeService(self.data)
        profile=service.trade.presets()[0]
        profile.update(id='route',name='路线')
        service.trade.save(dict(version=1,game_exe='',profiles=[profile]),'')
        register_automation(self.registry,service,bridge)
        state=self.registry.snapshots()['widgets']['automation.runner']
        self.assertIsNone(state['error'])
        self.assertEqual({row['group'] for row in state['choices']},{'洗属性','跑商','组队','怪怪','强化'})
        self.assertEqual(self.registry.catalog()[0]['default_size'],'4x2')
        trade_choices = [row for row in state['choices'] if row['group']=='跑商']
        self.assertEqual([(row['id'],row['label']) for row in trade_choices],
                         [('trade/seal-leather-builtin','海豹皮革（内置）'),('trade/route','路线')])
        for ident in ('wash','trade/seal-leather-builtin','trade/route'):
            self.registry.invoke('automation.runner','start',ident)
        self.assertEqual([call.args[0] for call in service.start_script.call_args_list],
                         ['wash','trade/seal-leather-builtin','trade/route'])
        self.registry.invoke('automation.runner','start',dict(id='trade/seal-leather-builtin',maximum=3))
        service.start_script.assert_called_with('trade/seal-leather-builtin',maximum=3)
        wash = next(row for row in state['choices'] if row['id'] == 'wash')
        self.assertEqual(wash['match_label'], '脚本规则')
        self.assertNotIn('match_label', trade_choices[0])
        with self.assertRaises(ValueError):
            self.registry.invoke('automation.runner','start',dict(id='wash',match_id='other'))
        with patch.object(service.status, 'return_value',
                          dict(active=False, rounds=14, message='', logs=[], script=dict(
                               id='trade/seal-leather-builtin',name='海豹皮革（内置）',type='跑商',
                               maximum=None,book_cash=106007))):
            metrics=self.registry.snapshots()['widgets']['automation.runner']['metrics']
            self.assertIn(dict(label='账面余额',value='106,007',unit='金币'),metrics)
        self.registry.invoke('automation.runner','start',dict(id='party/escape/circuit',maximum=4))
        bridge.run_escape.assert_called_once_with('party/escape/circuit',maximum=4)
        self.registry.invoke('automation.runner','manage','party/escape/circuit')
        bridge.open_party.assert_called_once_with()
        self.registry.invoke('automation.runner','start','familiar/cards')
        bridge.run_familiar.assert_called_once_with()
        self.registry.invoke('automation.runner','start','chaos/three')
        bridge.run_chaos.assert_called_once_with(False)
        bridge.run_chaos.reset_mock()
        self.registry.invoke('automation.runner','start','chaos/memory')
        bridge.run_chaos.assert_called_once_with()
        self.registry.invoke('automation.runner','manage','chaos/three')
        bridge.open_chaos.assert_called_once_with()
        for invalid in [dict(id='wash',maximum=4),dict(id='party/escape/circuit',maximum=0),
                        dict(id='party/escape/circuit',maximum=True),'forged']:
            with self.assertRaises(ValueError):
                self.registry.invoke('automation.runner','start',invalid)
        service.status.return_value.update(active=True,rounds=2,
            script=dict(id='party/escape/circuit',name='完整循环',type='组队',maximum=4))
        state=self.registry.snapshots()['widgets']['automation.runner']
        self.assertEqual(state['current_choice'],'party/escape/circuit')
        self.assertEqual([(m['value'],m.get('unit')) for m in state['metrics'][1:]],[(2,'次'),(4,'次')])
        with self.assertRaises(ValueError):self.registry.invoke('automation.runner','start','wash')
        self.registry.invoke('automation.runner','stop')
        service.stop_runner.assert_called_once_with()

    def test_unified_layout_migration_preserves_reader_and_removes_duplicate_task(self):
        self.registry.register('automation.runner','当前任务',lambda:{},sizes=('4x2','4x4'))
        self.registry.register('automation.party','旧组队入口',lambda:{},listed=False)
        source=dict(version=1,widgets=[dict(type='memory.overview',size='1x1'),
            dict(type='automation.party',size='1x1'),dict(type='automation.runner',size='1x1'),
            dict(type='familiar.results',size='1x2')])
        migrated=self.registry.validate(source)
        self.assertEqual([row['type'] for row in migrated['widgets']],['memory.overview','automation.runner','familiar.results'])
        self.assertEqual([row['size'] for row in migrated['widgets']],['2x1','4x2','2x2'])
        self.assertEqual(len(source['widgets']),4)
        only_party=self.registry.validate(dict(version=1,widgets=[dict(type='automation.party',size='1x2')]))
        self.assertEqual(only_party['widgets'],[dict(type='automation.runner',size='4x4')])
        self.assertEqual([row['type'] for row in self.registry.catalog()],['automation.runner'])
        self.assertEqual([row['type'] for row in self.registry.defaults()['widgets']],['automation.runner'])
        self.assertNotIn('automation.party',self.registry.snapshots()['widgets'])
        with self.assertRaises(ValueError):
            self.registry.validate(dict(version=1,widgets=[dict(type='automation.party',size='1x1')]*2))

    def test_new_submodule_needs_no_host_changes_and_failure_is_isolated(self):
        handler = Mock(return_value="done")
        self.registry.register("example.child", "子模块", lambda: dict(
            metrics=[dict(label="数量", value=42)], actions=[dict(id="reset", label="重置")]), {"reset": handler})
        self.registry.register("broken", "失败模块", Mock(side_effect=RuntimeError("unavailable")))
        self.registry.register("malformed", "错误数据", lambda: dict(metrics=[dict(label="无值")]))
        self.assertEqual(self.registry.catalog()[0]["type"], "example.child")
        states = self.registry.snapshots()["widgets"]
        self.assertEqual(states["example.child"]["metrics"][0]["value"], 42)
        self.assertIn("unavailable", states["broken"]["error"])
        self.assertIsNotNone(states["malformed"]["error"])
        self.assertEqual(self.registry.invoke("example.child", "reset"), "done")
        handler.assert_called_once_with(None)
        with self.assertRaises(ValueError):
            self.registry.register("example.child", "重复", lambda: {})

    def test_actions_are_whitelisted_and_rechecked(self):
        handler = Mock()
        self.registry.register("runner", "运行", lambda: dict(choices=[dict(id="valid", label="脚本")],
            actions=[dict(id="start", label="启动", input="choice"), dict(id="stop", label="停止", enabled=False)]),
            dict(start=handler, stop=handler, private=handler))
        for name, value in [("start", "forged"), ("stop", None), ("private", None), ("__dict__", None)]:
            with self.assertRaises(ValueError): self.registry.invoke("runner", name, value)
        handler.assert_not_called()
        self.registry.invoke("runner", "start", "valid")
        handler.assert_called_once_with("valid")

    def test_layout_revision_validation_and_unknown_provider_preservation(self):
        self.registry.register("test", "测试", lambda: {})
        saved = self.registry.store.read()
        saved["document"]["widgets"] = [dict(type="removed.module", size="4x2")]
        result = self.registry.store.save(saved["document"], saved["revision"])
        self.assertEqual(result["document"]["widgets"][0]["size"], "4x2")
        self.assertEqual(WidgetRegistry(self.data).store.read()["document"], result["document"])
        with self.assertRaises(ValueError): self.registry.store.save(saved["document"], saved["revision"])
        for widgets in [[dict(type="x", size="arbitrary")], [dict(type="x", size="normal")] * 2, "bad"]:
            with self.assertRaises(ValueError): self.registry.validate(dict(version=1, widgets=widgets))
        self.registry.validate(dict(version=1, widgets=[]))

    def test_provider_declares_supported_grid_sizes_and_default(self):
        self.registry.register("tall", "竖组件", lambda: {}, sizes=("1x2", "2x2"), default_size="2x2")
        self.assertEqual(self.registry.defaults()["widgets"], [dict(type="tall", size="2x2")])
        self.assertEqual(self.registry.catalog()[0]["sizes"], ["1x2", "2x2"])
        self.assertEqual(self.registry.catalog()[0]["default_size"], "2x2")
        with self.assertRaises(ValueError):
            self.registry.validate(dict(version=2, widgets=[dict(type="tall", size="1x1")]))
        self.registry.validate(dict(version=2, widgets=[dict(type="tall", size="1x2")]))
        for sizes, default in [((), None), (("5x1",), None), (("1x1",), "2x2"), (("1x1", "1x1"), None)]:
            with self.assertRaises(ValueError):
                self.registry.register("invalid", "错误", lambda: {}, sizes=sizes, default_size=default)

    def test_legacy_grid_migrates_without_changing_order_or_source_document(self):
        self.registry.register("test", "测试", lambda: {}, sizes=("2x2", "4x2"))
        source = dict(version=1, widgets=[dict(type="test", size="normal"), dict(type="absent", size="wide")])
        migrated = self.registry.validate(source)
        self.assertEqual([w["size"] for w in migrated["widgets"]], ["2x2", "4x2"])
        self.assertEqual(source["widgets"][0]["size"], "normal")
        self.registry.register("tall", "竖组件", lambda: {}, sizes=("1x2",))
        migrated = self.registry.validate(dict(version=1, widgets=[dict(type="tall", size="wide")]))
        self.assertEqual(migrated["widgets"][0]["size"], "1x2")

    def test_legacy_sizes_migrate_once_and_compact_cards_can_be_enlarged(self):
        compact_ids = ("garden.overview", "mystery-shop.overview", "bounty.overview")
        for widget_id in compact_ids:
            self.registry.register(widget_id, widget_id, lambda: {}, sizes=COMPACT_SIZES)
        previous = dict(version=1, widgets=[
            dict(type="removed.small", size="1x1"), dict(type="removed.tall", size="1x2"),
            dict(type="removed.wide", size="2x1"), dict(type="removed.large", size="2x2"),
            dict(type=compact_ids[0], size="1x1"), dict(type=compact_ids[1], size="2x1"),
            dict(type=compact_ids[2], size="normal"),
        ])
        path = self.registry.store.path
        path.write_text(json.dumps(previous), encoding="utf-8")
        saved = self.registry.store.read()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), previous)
        self.assertEqual(saved["document"]["version"], 2)
        self.assertEqual([row["type"] for row in saved["document"]["widgets"]],
                         [row["type"] for row in previous["widgets"]])
        self.assertEqual([row["size"] for row in saved["document"]["widgets"]],
                         ["2x2", "2x4", "4x2", "4x4", "1x1", "4x1", "1x1"])
        saved["document"]["widgets"][-1]["size"] = "2x2"
        self.registry.store.save(saved["document"], saved["revision"])
        self.assertEqual(self.registry.store.read()["document"], saved["document"])

    def test_saved_system_cards_switch_to_one_row_once(self):
        previous = dict(version=2, widgets=[
            dict(type="guard.overview", size="2x2"), dict(type="memory.overview", size="4x2"),
        ])
        migrated = self.registry.validate(previous)
        self.assertEqual([row["size"] for row in migrated["widgets"]], ["2x1", "4x2"])
        migrated["widgets"][0]["size"] = "2x2"
        self.assertEqual(self.registry.store.save(migrated, "")["document"]["widgets"], previous["widgets"])

    def test_provider_declares_visibility_without_mutable_catalog_aliases(self):
        rule = dict(source="runner", choice_prefix="trade/")
        self.registry.register("trade", "跑商", lambda: {}, visible_when=rule)
        rule["choice_prefix"] = "changed/"
        catalog = self.registry.catalog()
        self.assertEqual(catalog[0]["visible_when"]["choice_prefix"], "trade/")
        catalog[0]["visible_when"]["source"] = "changed"
        self.assertEqual(self.registry.catalog()[0]["visible_when"]["source"], "runner")
        for invalid in ["runner", {}, dict(source="invalid", choice_prefix="trade/"),
                        dict(source="runner", choice_prefix=""), dict(source="runner", choice_prefix=42)]:
            with self.assertRaises(ValueError):
                self.registry.register("invalid", "无效", lambda: {}, visible_when=invalid)

    def test_automation_context_identifies_the_running_script_only_while_active(self):
        service = Mock()
        service.load.return_value = dict(document=dict(scripts=[]))
        service.trade.catalog.return_value = []
        state = dict(message="运行中", active=True, logs=[], rounds=3,
                     script=dict(id="trade/a", name="跑商", type="跑商", maximum=None))
        service.status.return_value = state
        register_automation(self.registry, service, Mock())
        self.assertEqual(self.registry.snapshots()["widgets"]["automation.runner"]["current_choice"], "trade/a")
        state["active"] = False
        self.assertIsNone(self.registry.snapshots()["widgets"]["automation.runner"]["current_choice"])
        state.update(active=True, script=dict(id="wash", name="洗属性", maximum=10))
        self.assertEqual(self.registry.snapshots()["widgets"]["automation.runner"]["current_choice"], "wash")

    def test_bridge_all_providers_and_stop_all_remain_available_without_widgets(self):
        gate = InputGate()
        actions = ActionService(self.data, gate)
        automation = AutomationService(self.data, actions, AttributeService(self.data), gate)
        self.addCleanup(automation.close)
        guard, memory = GuardService(self.data), MemoryService(self.data)
        bridge = Bridge(guard, automation.attributes, actions, automation, memory)
        catalog=bridge.widget_catalog()['data']
        self.assertEqual(len(catalog['catalog']), 10)
        self.assertEqual(catalog['layout']['document']['widgets'][0], dict(type='character.overview', size='4x2'))
        self.assertIn(dict(type='guard.overview',size='2x1'),catalog['layout']['document']['widgets'])
        self.assertIn(dict(type='memory.overview',size='2x1'),catalog['layout']['document']['widgets'])
        self.assertIn(dict(type='garden.overview',size='1x1'),catalog['layout']['document']['widgets'])
        self.assertIn(dict(type='mystery-shop.overview',size='1x1'),catalog['layout']['document']['widgets'])
        self.assertIn(dict(type='bounty.overview',size='1x1'),catalog['layout']['document']['widgets'])
        farming_card = dict(type='farming.overview', size='1x1')
        saved_layout = catalog['layout']['document']
        self.assertIn(farming_card, saved_layout['widgets'])
        old_cards = [dict(card, size='2x1') if card == farming_card else card for card in saved_layout['widgets']]
        self.assertEqual(bridge._widgets.validate(dict(saved_layout, widgets=old_cards)), saved_layout)
        self.assertNotIn('automation.party',[row['type'] for row in bridge.widget_catalog()['data']['catalog']])
        self.assertIn('automation.party', bridge._widgets.providers)
        self.assertIn('familiar.results', bridge._widgets.providers)
        with patch.object(memory, "status", return_value=dict(running=False, releasing=False,
                          cleaning_residual=False, available=1, total=2, processes=[], logs=[])):
            states = bridge.widget_status()["data"]["widgets"]
        self.assertTrue(all(state["error"] is None for state in states.values()), states)
        layout = catalog['layout']
        bridge._widgets.store.save(dict(layout['document'], widgets=[]), layout['revision'])
        with patch.object(guard, "stop") as guard_stop, patch.object(memory, "stop") as memory_stop, \
                patch.object(automation, "stop") as task_stop, patch.object(actions.recorder, "finish") as finish, \
                patch.object(bridge._chat, "stop") as chat_stop, patch.object(bridge._familiar, "stop") as familiar_stop:
            self.assertTrue(bridge.stop_all()["ok"])
            for handler in (guard_stop, memory_stop, task_stop, finish, chat_stop, familiar_stop): handler.assert_called_once()
            self.assertTrue(task_stop.call_args.kwargs['include_farming'])
        bridge._settings_open = True
        self.assertFalse(bridge.widget_action("guard.overview", "start")["ok"])

    def test_new_home_cards_are_added_to_existing_layout_once(self):
        self.registry.register('garden.overview','种菜',lambda:{})
        self.registry.register('mystery-shop.overview','神秘商店',lambda:{})
        self.registry.register('bounty.overview','赏金 BOSS',lambda:{})
        self.registry.register('character.overview', '角色概览', lambda: {}, sizes=('2x2',))
        previous=dict(version=1,widgets=[dict(type='memory.overview',size='1x1')])
        migrated=self.registry.validate(previous)
        self.assertEqual([row['type'] for row in migrated['widgets']],
                         ['character.overview','memory.overview','garden.overview','mystery-shop.overview','bounty.overview'])
        migrated['widgets']=migrated['widgets'][1:2]
        self.assertEqual(self.registry.validate(migrated)['widgets'],[dict(type='memory.overview', size='2x1')])

    def test_character_card_migrates_compact_once_and_still_supports_large(self):
        self.registry.register('character.overview', '角色概览', lambda: {}, sizes=('4x2', '4x4'))
        previous = dict(version=1, character_widget_added=True,
                        widgets=[dict(type='character.overview', size='2x2')])
        migrated = self.registry.validate(previous)
        self.assertEqual(migrated['widgets'][0]['size'], '4x2')
        migrated['widgets'][0]['size'] = '4x4'
        self.assertEqual(self.registry.validate(migrated)['widgets'][0]['size'], '4x4')


class TradeStatisticsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.stats = TradeStatistics(self.data)
        self.token = self.stats.begin("route", "测试方案")

    def record(self, sequence, side, quantity, price, owned):
        self.stats.record(self.token, sequence, dict(side=side, quantity=quantity, price=price, owned_before=owned))

    def test_last_run_keeps_uncapped_cash_and_itemized_deals_after_reopen(self):
        cash = 50
        for n,(item,side,quantity,price,owned) in enumerate((
                ("棉花團","buy",2,20,0),("棉花團","sell",2,86,2),
                ("海豹皮革","buy",2,65,0),("海豹皮革","sell",2,60000,2)),1):
            cash += quantity * price * (1 if side=="sell" else -1)
            event = dict(item=item,side=side,quantity=quantity,price=price,owned_before=owned,
                         opening_cash=50,cash=cash)
            self.stats.record(self.token,n,event)
            self.stats.record(self.token,n,event)
        row = TradeStatistics(self.data).status()["route"]
        run = row["last_run"]
        self.assertEqual((run["opening_cash"],run["cash"],run["realized_profit"]),(50,120052,120002))
        self.assertEqual([t["cash"] for t in run["trades"]],[10,182,52,120052])
        self.assertEqual(row["profit"],run["realized_profit"])

    def test_profit_exceeds_display_cap_persists_and_duplicate_does_not_count(self):
        self.record(1, "buy", 155, 100, 0)
        self.record(2, "sell", 155, 1000, 155)
        self.record(2, "sell", 155, 1000, 155)
        row = TradeStatistics(self.data).status()["route"]
        self.assertEqual((row["trips"], row["profit"], row["income"], row["expense"]), (1, 139500, 155000, 15500))

    def test_trade_widget_only_shows_completion_and_total_profit(self):
        from maomao.trade.widget import register_widgets
        self.record(1, "buy", 10, 20, 0)
        self.record(2, "sell", 10, 30, 10)
        registry=WidgetRegistry(self.data)
        register_widgets(registry,Mock(statistics=self.stats))
        snapshot=registry.snapshots()["widgets"]["trade.statistics"]
        self.assertEqual([(m["label"],m["value"]) for m in snapshot["metrics"]],
                         [("本轮次数",1),("本轮总利润",100)])
        self.assertFalse(snapshot["message"])
        self.assertNotIn("成本未知",str(snapshot["logs"]))
        self.assertEqual(self.stats.status()["route"]["income"],300)

    def test_reset_widget_clears_all_profiles_and_persists_new_round(self):
        from maomao.trade.widget import register_widgets
        self.record(1,"buy",10,20,0);self.record(2,"sell",10,30,10)
        other=self.stats.begin("other","另一个方案")
        self.stats.record(other,1,dict(side="sell",quantity=3,price=40,owned_before=3))
        registry=WidgetRegistry(self.data);register_widgets(registry,Mock(statistics=self.stats))
        self.stats.end(self.token);self.stats.end(other)
        registry.invoke("trade.statistics","reset")
        state=registry.snapshots()["widgets"]["trade.statistics"]
        self.assertEqual([m["value"] for m in state["metrics"]],[0,0])
        for row in TradeStatistics(self.data).status().values():
            self.assertEqual([row[k] for k in ("trips","income","expense","profit","unknown_sold")],[0]*5)
        self.assertEqual(self.stats.status()["route"]["trips"],0)
        self.token=self.stats.begin("route","测试方案")
        self.record(3,"buy",10,20,0);self.record(4,"sell",10,35,10)
        self.assertEqual(self.stats.status()["route"]["profit"],150)
        self.assertEqual(self.stats.status()["route"]["trips"],1)

    def test_reset_disabled_while_running_and_backend_rejects_stale_click(self):
        from maomao.trade.widget import register_widgets
        self.record(1,"buy",10,20,0)
        before=self.stats.status()
        registry=WidgetRegistry(self.data);register_widgets(registry,Mock(statistics=self.stats))
        state=registry.snapshots()["widgets"]["trade.statistics"]
        self.assertFalse(state["actions"][0]["enabled"])
        with self.assertRaisesRegex(ValueError,"不允许"):registry.invoke("trade.statistics","reset")
        with self.assertRaisesRegex(ValueError,"运行中不能重置"):self.stats.reset()
        self.assertEqual(self.stats.status(),before)
        self.record(2,"sell",10,35,10)
        self.assertEqual(self.stats.status()["route"]["profit"],150)
        self.stats.end(self.token)
        self.assertTrue(registry.snapshots()["widgets"]["trade.statistics"]["actions"][0]["enabled"])
        registry.invoke("trade.statistics","reset")
        self.assertEqual(self.stats.status()["route"]["profit"],0)

    def test_reset_save_failure_preserves_statistics_and_costs(self):
        self.record(1,"buy",10,20,0)
        self.stats.end(self.token)
        before=self.stats.status()
        with patch.object(self.stats.store,"save",side_effect=OSError("disk full")):
            with self.assertRaises(OSError):self.stats.reset()
        self.assertEqual(self.stats.status(),before)

    def test_partial_sales_keep_cost_and_inventory_mismatch_becomes_unknown(self):
        self.record(1, "buy", 10, 20, 0)
        self.record(2, "sell", 4, 30, 10)
        self.record(3, "sell", 6, 40, 6)
        self.assertEqual(self.stats.status()["route"]["profit"], 160)
        self.record(4, "sell", 5, 50, 5)
        row = self.stats.status()["route"]
        self.assertEqual(row["unknown_sold"], 5)
        self.assertEqual(row["profit"], 160)

    def test_new_execution_and_preexisting_cargo_never_invent_cost(self):
        self.record(1, "buy", 10, 20, 0)
        self.stats.end(self.token)
        self.token = self.stats.begin("route", "测试方案")
        self.record(1, "sell", 10, 30, 10)
        row = self.stats.status()["route"]
        self.assertEqual((row["profit"], row["unknown_sold"], row["income"]), (0, 10, 300))

    def test_invalid_transactions_and_save_failure_do_not_mutate_cost(self):
        with self.assertRaises(ValueError): self.record(1, "sell", 5, 20, 0)
        with self.assertRaises(ValueError): self.record(1, "buy", True, 20, 0)
        with patch.object(self.stats.store, "save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError): self.record(1, "buy", 10, 20, 0)
        self.assertEqual(self.stats.sessions[self.token]["lots"], [])
        self.assertEqual(self.stats.status(), {})

    def test_service_records_only_structured_confirmed_events_and_releases(self):
        service = TradeService(self.data)
        profile = service.presets()[0]
        def run(task):
            task.report(task="普通日志")
            task.report(task="买入确认", transaction=dict(side="buy", quantity=10, price=20, owned_before=0))
            task.report(task="卖出确认", transaction=dict(side="sell", quantity=10, price=30, owned_before=10))
            return "完成"
        adapter = Mock()
        with patch("maomao.trade.service.TradeDesktop", return_value=adapter), \
                patch("maomao.trade.service.DesertTrade.run", run):
            result = service.run(profile, Mock(), Mock(), Mock(), Mock())
        self.assertEqual(result, "完成")
        self.assertEqual(service.statistics.status()[profile["id"]]["profit"], 100)
        adapter.release_all.assert_called_once()
        self.assertEqual(service.statistics.sessions, {})

    def test_service_stops_on_statistics_save_failure_without_replaying_transaction(self):
        service = TradeService(self.data)
        adapter = Mock()
        def run(task):
            task.report(task="已确认买入", transaction=dict(side="buy", quantity=10, price=20, owned_before=0))
        with patch("maomao.trade.service.TradeDesktop", return_value=adapter), \
                patch("maomao.trade.service.DesertTrade.run", run), \
                patch.object(service.statistics.store, "save", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(RuntimeError, "本笔可能未入账"):
                service.run(service.presets()[0], Mock(), Mock(), Mock(), Mock())
        adapter.release_all.assert_called_once()
        self.assertEqual(service.statistics.status(), {})
        self.assertEqual(service.statistics.sessions, {})
