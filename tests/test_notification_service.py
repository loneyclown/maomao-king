from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from maomao.notifications import NotificationService, reveal_token
from maomao.ui.bridge import Bridge
from tests import test_automation
from maomao.windows.desktop import Cancelled, Changed


class NotificationServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = NotificationService(Path(self.temp.name))

    def configured(self):
        loaded = self.service.load()
        loaded['document'].update(enabled=True, target_id='123456')
        return loaded

    def test_save_encrypts_and_load_never_exposes_token(self):
        loaded = self.configured()
        saved = self.service.save(loaded['document'], loaded['revision'], 'secret-token')
        self.assertTrue(saved['token_saved'])
        self.assertNotIn('token_dpapi', saved['document'])
        self.assertNotIn('secret-token', self.service.store.path.read_text(encoding='utf-8'))
        self.assertEqual(reveal_token(self.service.store.read()['document']['token_dpapi']), 'secret-token')
        saved['document']['target_type'] = 'group'
        self.service.save(saved['document'], saved['revision'], '')
        with self.assertRaisesRegex(ValueError, '配置已变化'):
            self.service.save(loaded['document'], loaded['revision'], 'new-token')

    def test_test_sends_unsaved_options_without_enabling_or_persisting(self):
        loaded = self.configured()
        loaded['document']['enabled'] = False
        with patch('maomao.notifications.notify_result') as notify:
            self.service.test(loaded['document'], 'test-token')
            self.assertTrue(notify.call_args.args[0]['enabled'])
            self.assertIn('冒冒大王', notify.call_args.args[1])
        self.assertFalse(self.service.store.path.exists())

    def test_legacy_configuration_loads_without_mention_and_keeps_revision(self):
        import json
        loaded = self.configured()
        saved = self.service.save(loaded['document'], loaded['revision'], 'test-token')
        document = self.service.store.read()['document']
        document.pop('mention_id')
        self.service.store.path.write_text(json.dumps(document), encoding='utf-8')
        legacy = self.service.load()
        self.assertEqual(legacy['document']['mention_id'], '')
        legacy['document'].update(target_type='group', mention_id='987654')
        saved = self.service.save(legacy['document'], legacy['revision'], '')
        self.assertEqual(saved['document']['mention_id'], '987654')
        with patch('maomao.notifications.notify_result') as notify:
            self.service.test(saved['document'], '')
            self.assertEqual(notify.call_args.args[0]['mention_id'], '987654')
            self.service.result('任务', '完成', 1)
            self.assertEqual(notify.call_args.args[0]['mention_id'], '987654')

    def test_validation_and_result_failures_do_not_affect_task(self):
        loaded = self.configured()
        with self.assertRaises(ValueError):
            self.service.save(loaded['document'], loaded['revision'], '')
        self.assertFalse(self.service.store.path.exists())
        with patch('maomao.notifications.notify_result') as notify:
            self.service.result('task', 'complete', 3)
            notify.assert_not_called()
        self.service.store.path.write_text('{', encoding='utf-8')
        self.service.result('task', 'complete', 3)
        self.assertIn('读取失败', self.service.status())

    def test_bridge_shares_settings_and_reports_send_status(self):
        bridge = Bridge.__new__(Bridge)
        bridge._automation = Mock(notifications=self.service)
        loaded = bridge.notification_load()['data']
        loaded['document'].update(enabled=True, target_id='123456')
        saved = bridge.notification_save(loaded['document'], loaded['revision'], 'test-token')
        self.assertTrue(saved['ok'])
        with patch('maomao.notifications.notify_result') as notify:
            self.assertTrue(bridge.notification_test(saved['data']['document'], '')['ok'])
            notify.call_args.args[2]('发送成功')
        self.assertEqual(bridge.notification_status()['data'], '发送成功')


class QueueNotificationTests(unittest.TestCase):
    setUp = test_automation.AutomationTests.setUp

    def test_familiar_completion_notification_uses_rounds_not_cards(self):
        done = threading.Event()
        self.engine.familiar.prepare=Mock(return_value=dict(game_exe=__file__,maximum=1000))
        def execute(config,stop,report,progress):
            progress(1000)
            return '已完成本次开卡 1000 张，达到设定数量'
        with patch.object(self.engine.familiar,'run',side_effect=execute), patch.object(
                self.engine.notifications,'result',side_effect=lambda *args:done.set()) as notify:
            self.engine.start_script('familiar/cards')
            self.assertTrue(done.wait(2))
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[2],100)
            self.assertIn('1000 张',notify.call_args.args[1])

    def run_queue(self, mode):
        done = threading.Event()
        def execute(*args, **kwargs):
            if mode == 'error':
                raise Changed('游戏退出')
            if mode == 'cancel':
                self.engine.stop()
                raise Cancelled()
            if mode == 'shutdown':
                self.engine.shutdown()
                raise Cancelled()
            # Simulate an engine which already reports completion internally.
            self.engine.report('complete', '内层完成', self.engine._generation)
            return '全部完成'
        def notify(*args):
            done.set()
        with patch.object(self.engine, '_run_escape', side_effect=execute), \
                patch.object(self.engine.notifications, 'result', side_effect=notify) as result:
            self.engine.start_escape(__file__)
            if mode in ('cancel', 'shutdown'):
                deadline = time.monotonic() + 2
                while self.engine.status()['active'] and time.monotonic() < deadline:
                    done.wait(.01)
                self.engine.shutdown()
                self.engine._worker.join(2)
                result.assert_not_called()
            else:
                self.assertTrue(done.wait(2))
                result.assert_called_once()
                self.assertEqual(result.call_args.args[0], '逃脱 · 地图1')
                self.assertIn('游戏退出' if mode == 'error' else '全部完成', result.call_args.args[1])
            self.engine.close()

    def test_queue_notifies_once_after_completion(self):
        self.run_queue('complete')

    def test_queue_notifies_interruption(self):
        self.run_queue('error')

    def test_queue_does_not_notify_manual_stop(self):
        self.run_queue('cancel')

    def test_queue_does_not_notify_app_shutdown(self):
        self.run_queue('shutdown')


if __name__ == '__main__':
    unittest.main()
