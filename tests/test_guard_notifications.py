import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from maomao.guard.native import LocationReader, LOCAL_USER, USER_VTABLE, CHARACTER_NAME
from maomao.chat.native import SnapshotChanged
from maomao.guard.service import GuardService
from maomao.guard.widget import register_widgets
from maomao.notifications import NotificationService
from maomao.widgets import WidgetRegistry


class GuardNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.notify = Mock()
        self.service = GuardService(self.data, notify=self.notify)

    def test_disconnect_failure_success_notified_once_per_event(self):
        report = self.service._report
        report('online', '在线', character_name='林雨霞')
        self.notify.assert_not_called()
        report('unknown', '画面变化')
        report('disconnected', '掉线')
        report('disconnected', '提示仍在')
        self.assertEqual(self.notify.call_count, 1)
        self.assertIn('掉线', self.notify.call_args.args[0])
        self.assertIn('林雨霞', self.notify.call_args.args[0])
        report('logging_in', '登录中')
        report('retry', '登录超时')
        report('retry', '登录超时')
        self.assertEqual(self.notify.call_count, 2)
        self.assertIn('登录失败', self.notify.call_args.args[0])
        report('logging_in', '登录中')
        report('online', '登录成功', character_name='林雨霞')
        report('online', '在线', character_name='林雨霞')
        self.assertEqual(self.notify.call_count, 3)
        self.assertIn('登录成功', self.notify.call_args.args[0])

    def test_process_exit_direct_login_and_new_outage(self):
        for phase in ('starting', 'logging_in'):
            self.service._report('checking', '检查中')
            self.service._report('online', '在线', character_name='林雨霞')
            self.notify.reset_mock()
            self.service._report(phase, '需要重新登录')
            self.assertIn('掉线', self.notify.call_args.args[0])
            self.service._report('error', '无法登录')
            self.assertEqual(self.notify.call_count, 2)
            self.assertIn('登录失败', self.notify.call_args.args[0])

    def test_initial_login_success_and_each_failed_attempt(self):
        self.service._report('logging_in', '正在登录')
        self.service._report('retry', '失败1')
        self.service._report('logging_in', '正在登录')
        self.service._report('retry', '失败2')
        self.service._report('logging_in', '正在登录')
        self.service._report('error', '失败3')
        self.assertEqual(self.notify.call_count, 3)
        self.service._report('error', '失败3')
        self.assertEqual(self.notify.call_count, 3)

    def test_manual_stop_login_test_and_unknown_do_not_notify(self):
        self.service._report('online', '在线')
        self.service._report('unknown', '暂未确认')
        self.service._report('stopped', '手动停止')
        self.notify.assert_not_called()
        self.service._login_test = True
        self.service._report('logging_in', '登录测试')
        self.service._report('error', '测试失败')
        self.notify.assert_not_called()
        self.service._login_test = False
        self.service._stop.set()
        self.service._report('disconnected', '退出中')
        self.notify.assert_not_called()

    def test_worker_updates_current_name_and_keeps_coordinates_when_name_fails(self):
        location = dict(map_id=410004100, region='瓦洛拉', map_name='瓦洛拉', x=-545, y=410)
        snapshots = []
        with patch('maomao.guard.service.GuardDesktop') as desktop, patch('maomao.guard.service.Guard') as guard:
            desktop.return_value.memory_location.return_value = location
            desktop.return_value.memory_character_name.side_effect = ['林雨霞', RuntimeError('unknown name')]
            def run():
                report = guard.call_args.args[3]
                report('online', '在线')
                snapshots.append(self.service.status())
                report('online', '在线')
                snapshots.append(self.service.status())
            guard.return_value.run.side_effect = run
            self.service._run({'rules': {}}, {})
        self.assertEqual(snapshots[0]['character_name'], '林雨霞')
        self.assertEqual(snapshots[1]['character_name'], '')
        self.assertEqual(snapshots[1]['location'], location)
        self.assertEqual(snapshots[1]['phase'], 'online')

    def test_notification_failure_does_not_stop_guard(self):
        self.notify.side_effect = RuntimeError('network unavailable')
        self.service._report('disconnected', '正在恢复')
        self.assertEqual(self.service.status()['phase'], 'disconnected')

    def test_widget_name_is_current_and_is_cleared_offline(self):
        registry = WidgetRegistry(self.data)
        register_widgets(registry, self.service, Mock(_settings_open=False))
        self.service._report('online', '在线', character_name='林雨霞')
        metrics = registry.snapshots()['widgets']['guard.overview']['metrics']
        self.assertIn(dict(label='当前角色', value='林雨霞'), metrics)
        self.service._report('unknown', '待确认')
        self.assertEqual(self.service.status()['character_name'], '')
        metrics = registry.snapshots()['widgets']['guard.overview']['metrics']
        self.assertIn(dict(label='当前角色', value='未确认'), metrics)

    def test_guard_uses_shared_group_mention_and_never_sends_when_disabled(self):
        notifications = NotificationService(self.data)
        with patch('maomao.notifications.notify_result') as send:
            notifications.guard('掉线')
            send.assert_not_called()
            loaded = notifications.load()
            loaded['document'].update(enabled=True,target_type='group',target_id='123456',mention_id='987654')
            notifications.save(loaded['document'], loaded['revision'], 'test-token')
            notifications.guard('游戏登录成功')
            self.assertEqual(send.call_args.args[0]['mention_id'], '987654')
            self.assertIn('游戏守护', send.call_args.args[1])
            self.assertIn('登录成功', send.call_args.args[1])
            self.assertNotIn('已完成', send.call_args.args[1])


class CharacterNameTests(unittest.TestCase):
    def setUp(self):
        self.sample = json.loads((Path(__file__).parent/'fixtures/character-name-memory.json').read_text(encoding='utf-8'))
        self.reader = LocationReader.__new__(LocationReader)
        self.reader.base = 0x140000000
        self.reader.checkpoint = Mock()
        self.user = 0x20000
        self.memory = {self.reader.base+LOCAL_USER: struct.pack('<Q', self.user),
                       self.user: struct.pack('<Q', self.reader.base+USER_VTABLE),
                       self.user+CHARACTER_NAME: bytes.fromhex(self.sample['raw_hex'])}
        self.reader.read = lambda address, size: self.memory[address][:size]

    def test_real_read_only_name_sample(self):
        self.assertEqual(self.reader.character_name(), self.sample['name'])
        self.assertEqual(self.sample['name'], '林雨霞')

    def test_unavailable_unterminated_and_invalid_encoding_rejected(self):
        for raw in (b'\0'*13, b'a'*13, b'\xff\0'+b'\0'*11, b'a\nb\0'+b'\0'*9):
            with self.subTest(raw=raw), self.assertRaises(SnapshotChanged):
                self.memory[self.user+CHARACTER_NAME] = raw
                self.reader.character_name()
        self.memory[self.user] = b'\0'*8
        with self.assertRaises(SnapshotChanged):
            self.reader.character_name()

    def test_role_switch_and_torn_name_are_rejected(self):
        original = self.reader.read
        def replaced(address, size):
            value = original(address, size)
            if address == self.user+CHARACTER_NAME:
                self.memory[self.reader.base+LOCAL_USER] = struct.pack('<Q', self.user+100)
            return value
        self.reader.read = replaced
        with self.assertRaises(SnapshotChanged):
            self.reader.character_name()
        self.memory[self.reader.base+LOCAL_USER] = struct.pack('<Q', self.user)
        calls = 0
        def changed_name(address, size):
            nonlocal calls
            if address == self.user+CHARACTER_NAME:
                calls += 1
                if calls == 2:
                    return b'OtherName\0\0\0\0'
            return original(address, size)
        self.reader.read = changed_name
        with self.assertRaises(SnapshotChanged):
            self.reader.character_name()


if __name__ == '__main__':
    unittest.main()
