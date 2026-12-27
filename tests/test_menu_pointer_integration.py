from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from maomao.actions.service import ActionService
from maomao.attributes.service import AttributeService
from maomao.automation.service import AutomationService
from maomao.ui.bridge import Bridge
from maomao.windows.control import InputGate
from maomao.windows.desktop import Cancelled, Changed


MENU = dict(identity=(123, 456, 789, ((0, '照顧花朵'), (1, '擴建花園'))),
            index=1, options=((0, '照顧花朵'), (1, '擴建花園')))


class MenuIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        data=Path(self.temp.name)
        gate=InputGate()
        self.service=AutomationService(data,ActionService(data,gate),AttributeService(data),gate)
        self.service._loop=Mock()

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def cached(self):
        self.service._menu=MENU
        self.service._menu_revision=3
        self.service._menu_exe=__file__
        self.service._menu_process=(100, 200)

    def test_read_and_select_use_shared_queue_and_stop(self):
        self.service.start_menu(__file__)
        self.assertTrue(self.service.status()['active'])
        self.assertFalse(self.service._armed)
        with self.assertRaises(ValueError):
            self.service.start_menu(__file__)
        generation,cancel,kind,config=self.service._queue.get_nowait()
        self.assertEqual(kind,'menu')
        self.assertIsNone(config['target'])
        self.service.stop()
        self.assertTrue(cancel.is_set())
        self.cached()
        self.service.start_menu(__file__,0,3)
        _,_,kind,config=self.service._queue.get_nowait()
        self.assertEqual((kind,config['target'],config['menu']['options'][0]),('menu',0,(0,'照顧花朵')))
        self.assertIsNone(self.service._menu)

    def test_stale_or_invalid_selection_is_rejected_without_enqueue(self):
        self.cached()
        for target,revision in ((0,2),(-1,3),(2,3),(True,3),(0,True)):
            with self.assertRaises(ValueError):
                self.service.start_menu(__file__,target,revision)
        with self.assertRaises(ValueError):
            self.service.start_menu(str(Path(__file__).parent/'test_menu_pointer.py'),0,3)
        self.assertTrue(self.service._queue.empty())

    def test_read_publishes_cache_but_cancelled_generation_does_not(self):
        reader=Mock(process_identity=(100,200))
        reader.read_menu.return_value=MENU
        with patch('maomao.automation.service.MenuReader',return_value=reader):
            message=self.service._run_menu(dict(game_exe=__file__,target=None),threading.Event(),0)
            self.assertIn('擴建花園',message)
            self.assertEqual(self.service.menu_status()['selected_index'],1)
            self.assertEqual(self.service.menu_status()['options'][0],dict(id=0,label='照顧花朵'))
            self.service.stop()
            self.service._menu=None
            with self.assertRaises(Cancelled):
                self.service._run_menu(dict(game_exe=__file__,target=None),threading.Event(),0)
            self.assertIsNone(self.service._menu)
        self.assertEqual(reader.close.call_count,2)

    def test_selection_checks_process_and_releases_executor(self):
        reader=Mock(process_identity=(100,200))
        desktop=Mock(identity=(300,100,200))
        executor=Mock()
        config=dict(game_exe=__file__,target=0,menu=MENU,process=(100,200))
        with (patch('maomao.automation.service.MenuReader',return_value=reader),
              patch('maomao.automation.service.Desktop',return_value=desktop),
              patch('maomao.automation.service.Executor',return_value=executor),
              patch('maomao.automation.service.select_option',return_value=MENU) as select):
            self.service._run_menu(config,threading.Event(),0)
            select.assert_called_once_with(reader,MENU,0,executor)
            executor.release_all.assert_called_once()
            reader.close.assert_called_once()
            config['process']=(999,200)
            with self.assertRaises(Changed):
                self.service._run_menu(config,threading.Event(),0)
            self.assertEqual(select.call_count,1)

    def test_plain_dialog_is_published_without_inventing_a_selected_item(self):
        reader=Mock(process_identity=(100,200))
        reader.read_menu.return_value=dict(identity=(123,456,0,()),index=None,options=(),text='目前沒有可澆水的作物！')
        with patch('maomao.automation.service.MenuReader',return_value=reader):
            message=self.service._run_menu(dict(game_exe=__file__,target=None),threading.Event(),0)
        self.assertIn('没有可选项目',message)
        state=self.service.menu_status()
        self.assertEqual(state['text'],'目前沒有可澆水的作物！')
        self.assertEqual(state['options'],[])
        self.assertIsNone(state['selected_index'])
        self.service.report('complete',message)
        with self.assertRaises(ValueError):
            self.service.start_menu(__file__,0,state['revision'])

    def test_main_bridge_uses_guard_path_and_existing_stop(self):
        bridge=Bridge.__new__(Bridge)
        bridge._automation=Mock()
        bridge._guard=Mock()
        bridge._guard.get_config.return_value=dict(config=dict(game_exe=__file__))
        self.assertTrue(bridge.menu_read()['ok'])
        bridge._automation.start_menu.assert_called_with(__file__)
        self.assertTrue(bridge.menu_select(0,3)['ok'])
        bridge._automation.start_menu.assert_called_with(__file__,0,3)
        self.assertTrue(bridge.menu_stop()['ok'])
        bridge._automation.stop.assert_called_once()

    def test_menu_success_failure_and_cancellation_never_notify_qq(self):
        for kind, outcome in (('menu','完成'), ('menu',RuntimeError('读取失败')),
                              ('menu',Cancelled()), ('menu',Changed('窗口失焦')),
                              ('chaos','完成'), ('chaos',RuntimeError('任务失败'))):
            with self.subTest(kind=kind,outcome=outcome):
                self.service._shutdown.clear()
                self.service.notifications=Mock()
                def run(*_):
                    self.service._shutdown.set()
                    if isinstance(outcome,Exception):
                        raise outcome
                    return outcome
                self.service._run_menu=Mock(side_effect=run)
                self.service._run_chaos=Mock(side_effect=run)
                self.service._queue.put((self.service._generation,threading.Event(),kind,{}))
                with patch.dict('sys.modules',pythoncom=Mock()):
                    AutomationService._loop(self.service)
                if kind=='menu':
                    self.service.notifications.result.assert_not_called()
                else:
                    self.service.notifications.result.assert_called_once()


if __name__=='__main__':
    unittest.main()
