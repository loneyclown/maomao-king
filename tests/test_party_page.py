from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, MagicMock, patch

from maomao.party.widget import register_widgets
from maomao.ui.bridge import Bridge
from maomao.widgets import WidgetRegistry


class PartyPageTests(unittest.TestCase):
    def test_independent_window_is_reused_and_closing_does_not_stop_task(self):
        bridge=Bridge.__new__(Bridge)
        bridge._party_window,bridge._closing=None,False
        bridge._automation=Mock()
        view=Mock(create_window=Mock(return_value=MagicMock()))
        with patch.dict('sys.modules',webview=view):
            self.assertTrue(bridge.open_party()['ok'])
            options=view.create_window.call_args.kwargs
            self.assertIs(options['js_api'],bridge)
            self.assertEqual((options['width'],options['height']),(960,760))
            self.assertTrue(bridge.open_party()['ok'])
            view.create_window.assert_called_once()
            bridge._party_window.show.assert_called_once()
            bridge._party_closing()
            self.assertIsNone(bridge._party_window)
            bridge._automation.stop.assert_not_called()

    def test_page_and_widget_share_whitelisted_start_stop_and_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            bridge=Bridge.__new__(Bridge)
            bridge._automation=Mock()
            bridge._automation.store.path=Path(directory)/'automation.json'
            bridge._automation.status.return_value=dict(active=False,script=None,message='',logs=[],rounds=0)
            bridge.run_escape=Mock()
            bridge._widgets=WidgetRegistry(Path(directory))
            register_widgets(bridge._widgets,bridge._automation,bridge)
            result=bridge.party_status()
            self.assertTrue(result['ok'])
            self.assertTrue(result['data']['log_file'].endswith('app.log'))
            self.assertTrue(bridge.party_start('party/escape/circuit',60)['ok'])
            bridge.run_escape.assert_called_once_with('party/escape/circuit',maximum=60)
            self.assertFalse(bridge.party_start('party/escape/circuit',0)['ok'])
            self.assertFalse(bridge.party_start('forged',1)['ok'])
            bridge.run_escape.reset_mock()
            for number in range(1,7):
                script=f'party/pirate/map{number}'
                self.assertTrue(bridge.party_start(script,1)['ok'])
                self.assertNotIn(script,result['data']['repeat_choices'])
                self.assertIn(script,[v['id'] for v in result['data']['choices']])
            self.assertEqual(bridge.run_escape.call_count,6)
            bridge.run_escape.reset_mock()
            self.assertTrue(bridge.party_start('party/pirate/circuit',2)['ok'])
            bridge.run_escape.assert_called_once_with('party/pirate/circuit',maximum=2)
            self.assertIn('party/pirate/circuit',result['data']['repeat_choices'])
            bridge.run_escape.reset_mock()
            self.assertTrue(bridge.party_start('party/moo/circuit',3)['ok'])
            bridge.run_escape.assert_called_once_with('party/moo/circuit',maximum=3)
            self.assertIn('party/moo/circuit',result['data']['repeat_choices'])
            self.assertFalse(bridge.party_start('party/moo/circuit',0)['ok'])
            bridge.run_escape.reset_mock()
            self.assertTrue(bridge.party_start('party/moo/direct-circuit',4)['ok'])
            bridge.run_escape.assert_called_once_with('party/moo/direct-circuit',maximum=4)
            self.assertIn('party/moo/direct-circuit',result['data']['repeat_choices'])
            bridge._automation.status.return_value.update(active=True,script=dict(id='party/escape/circuit',maximum=60),rounds=2)
            self.assertEqual(bridge.party_status()['data']['metrics'][0]['value'],2)
            self.assertTrue(bridge.party_stop()['ok'])
            bridge._automation.stop.assert_called_once_with()
            bridge._guard=Mock()
            bridge._guard.get_config.return_value=dict(config=dict(game_exe='dragon.exe'))
            bridge._automation.status.return_value.update(active=False,dragon_resume=dict(rounds=1,maximum=3))
            self.assertEqual(bridge.party_status()['data']['dragon_resume'],dict(rounds=1,maximum=3))
            self.assertTrue(bridge.party_resume_dragon()['ok'])
            bridge._automation.resume_dragon_rider.assert_called_once_with('dragon.exe')
