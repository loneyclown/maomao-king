import threading
import unittest
from pathlib import Path
import tempfile
from unittest.mock import Mock, patch

from maomao.chat.service import ChatService
from maomao.notifications import NotificationService


TEXT = '【交易平臺】：玩家 林雨霞 發布了用 神秘武器隨機箱子 換取 特別復仇石 x100 的收購！'


class ChatNotificationTests(unittest.TestCase):
    def setUp(self):
        self.notify = Mock()
        self.service = ChatService(lambda: __file__, notify=self.notify)
        self.addCleanup(self.service.close)

    def row(self, sequence, text=TEXT, channel=5):
        return dict(sequence=sequence, text=text, channel=channel)

    def test_live_trade_text_and_simplified_marker_are_forwarded(self):
        self.service._append([self.row(13320), self.row(13321, '普通消息'),
                              self.row(13322, TEXT.replace('平臺', '平台'), channel=999)])
        self.assertEqual(self.notify.call_count, 2)
        message = self.notify.call_args_list[0].args[0]
        self.assertIn(TEXT, message)
        self.assertIn('[采集 #13320] [类型 5]', message)
        self.assertTrue(message.startswith('['))

    def test_history_polling_and_clear_do_not_replay(self):
        self.service._append([self.row(1)], history=True)
        self.service._append([self.row(1)])
        self.notify.assert_not_called()
        self.service._append([self.row(2)])
        self.notify.assert_called_once()
        self.service.status()
        self.service.status()
        self.service.clear()
        self.service._append([self.row(1), self.row(2)])
        self.notify.assert_called_once()
        self.service._append([self.row(3)])
        self.assertEqual(self.notify.call_count, 2)

    def test_opening_does_not_start_listener_and_stop_blocks_forwarding(self):
        self.assertIsNone(self.service._worker)
        self.notify.assert_not_called()
        self.service.stop()
        self.service._append([self.row(1)])
        self.notify.assert_not_called()

    def test_callback_failure_does_not_interrupt_capture(self):
        self.notify.side_effect = OSError('network failure')
        self.service._append([self.row(1), self.row(2)])
        self.assertEqual(self.service.status()['count'], 2)
        self.assertEqual(self.notify.call_count, 2)

    def test_first_new_message_after_empty_initialized_poll_is_live(self):
        reader = Mock(managers={1: -1})
        reader.poll.side_effect = [[], [self.row(1)]]
        with patch('maomao.chat.service.ChatReader', return_value=reader), \
                patch.object(self.service._stop, 'wait', side_effect=[False, True]):
            self.service._run(__file__)
        self.notify.assert_called_once()
        self.assertIn('[采集 #1]', self.notify.call_args.args[0])
        reader.close.assert_called_once()

    def test_initial_history_is_ignored_then_new_message_is_sent(self):
        reader = Mock(managers={1: 0})
        reader.poll.side_effect = [[self.row(1)], [self.row(2)]]
        with patch('maomao.chat.service.ChatReader', return_value=reader), \
                patch.object(self.service._stop, 'wait', side_effect=[False, True]):
            self.service._run(__file__)
        self.notify.assert_called_once()
        self.assertIn('[采集 #2]', self.notify.call_args.args[0])

    def test_shared_notification_settings_and_member_mention(self):
        with tempfile.TemporaryDirectory() as directory:
            notifications = NotificationService(Path(directory))
            service = ChatService(lambda: __file__, notify=notifications.chat)
            self.addCleanup(service.close)
            with patch('maomao.notifications.notify_result') as send:
                service._append([self.row(1)])
                send.assert_not_called()
                loaded = notifications.load()
                loaded['document'].update(enabled=True, target_type='group', target_id='123456', mention_id='987654')
                notifications.save(loaded['document'], loaded['revision'], 'test-token')
                service._append([self.row(2)])
                send.assert_called_once()
                self.assertEqual(send.call_args.args[0]['mention_id'], '987654')
                self.assertIn(TEXT, send.call_args.args[1])
                self.assertIn('交易平台消息', send.call_args.args[1])


if __name__ == '__main__':
    unittest.main()
