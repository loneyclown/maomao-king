from datetime import datetime
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from maomao.event_log import configure_logging, event, format_log


class EventLogTests(unittest.TestCase):
    def test_business_services_stamp_at_event_creation_not_on_status_refresh(self):
        from maomao.automation.service import AutomationService
        from maomao.guard.service import GuardService
        from maomao.memory.service import MemoryService
        from maomao.familiar.service import FamiliarService
        from maomao.chat.service import ChatService
        with tempfile.TemporaryDirectory() as directory:
            data=Path(directory)
            automation=AutomationService(data,Mock(),Mock(),Mock())
            try:
                automation.report('queued','等待执行')
                first=automation.status()['logs'][:]
                automation.report('queued','等待执行')
                self.assertEqual(automation.status()['logs'],first)
                guard=GuardService(data)
                guard._report('online','在线')
                memory=MemoryService(data)
                memory._log('采样完成')
                familiar=FamiliarService(lambda:'game.exe')
                familiar._publish('读取中')
                chat=ChatService(lambda:'game.exe')
                chat._append([dict(sequence=1,text='历史消息',channel=6)],history=True)
                lines=[first[-1],guard.status()['events'][-1],memory.logs[-1],
                       familiar.status()['logs'][-1],chat.status()['logs'][-1]]
                for line in lines:
                    self.assertRegex(line,r'^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] ')
            finally:
                automation.close()

    def test_full_timestamp_and_multiline_message_are_preserved(self):
        self.assertEqual(format_log('第一行\n第二行',datetime(2026,11,13,18,2,3)),
                         '[2026-11-13 18:02:03] 第一行\n第二行')

    def test_debug_menu_opens_existing_runtime_log(self):
        from maomao.ui.bridge import Bridge

        with tempfile.TemporaryDirectory() as directory, patch('subprocess.Popen') as launch:
            data = Path(directory)/'日志 目录'
            bridge = Bridge.__new__(Bridge)
            bridge._automation = Mock()
            bridge._automation.store.path = data/'automation.json'
            path = data/'logs'/'app.log'

            missing = bridge.open_app_log()
            self.assertFalse(missing['ok'])
            self.assertIn(str(path), missing['error'])
            launch.assert_not_called()

            path.parent.mkdir(parents=True)
            path.write_text('运行日志', encoding='utf-8')
            self.assertTrue(bridge.open_app_log()['ok'])
            notepad = Path(os.environ['SystemRoot'])/'System32'/'notepad.exe'
            launch.assert_called_once_with([str(notepad), str(path)])

    def test_timestamped_events_are_durable_and_rotated(self):
        root=logging.getLogger()
        previous=root.level
        with tempfile.TemporaryDirectory() as directory:
            handler=configure_logging(Path(directory))
            try:
                line=event('组队：完成第1次')
                self.assertRegex(line,r'^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] ')
                handler.flush()
                text=(Path(directory)/'logs/app.log').read_text(encoding='utf-8')
                self.assertRegex(text,r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} INFO')
                self.assertIn('完成第1次',text)
                handler.maxBytes=150
                for _ in range(20):
                    event('bounded log file record')
                handler.flush()
                self.assertLessEqual(len(list((Path(directory)/'logs').glob('app.log*'))),4)
                self.assertTrue((Path(directory)/'logs/app.log.1').is_file())
            finally:
                root.removeHandler(handler)
                handler.close()
                root.setLevel(previous)
