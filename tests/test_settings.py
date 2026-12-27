import sys
import json
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from maomao.guard.service import GuardService
from maomao.actions.service import ActionService
from maomao.windows.control import InputGate
from maomao.automation.service import AutomationService
from maomao.attributes.service import AttributeService
from maomao.ui.bridge import Bridge
from maomao.memory.service import MemoryService


class SettingsWindowTests(unittest.TestCase):
    def test_saved_credentials_are_returned_separately_from_config(self):
        with tempfile.TemporaryDirectory() as directory:
            service = GuardService(Path(directory))
            credentials = {"MAPLE_USERNAME": "saved-account", "MAPLE_PASSWORD": "saved-password"}
            with patch("maomao.guard.service.load_credentials", return_value=credentials) as load:
                self.assertEqual(service.get_credentials(), credentials)
                load.assert_called_once_with(service._credentials_path)
            self.assertNotIn("MAPLE_PASSWORD", json.dumps(service.get_config()))

    def test_credential_decryption_failure_remains_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            service = GuardService(Path(directory))
            with patch("maomao.guard.service.load_credentials", side_effect=ValueError("无法解密账号密码缓存")):
                with self.assertRaisesRegex(ValueError, "无法解密"):
                    service.get_credentials()

    def test_memory_online_default_migrates_legacy_and_visual_choice_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            service = GuardService(Path(directory))
            self.assertEqual(service.get_config()["config"]["online_mode"], "memory")
            service._config_path.write_text(json.dumps({"rules":{}}), encoding="utf-8")
            self.assertEqual(service.get_config()["config"]["online_mode"], "memory")
            service.save(dict(service.get_config()["config"], online_mode="visual"), "", "")
            self.assertEqual(GuardService(Path(directory)).get_config()["config"]["online_mode"], "visual")

    def test_reopens_same_window_and_fullscreen_targets_settings(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        data = Path(directory.name)
        gate = InputGate()
        attributes = AttributeService(data)
        actions = ActionService(data,gate)
        automation = AutomationService(data,actions,attributes,gate)
        self.addCleanup(automation.close)
        bridge = Bridge(GuardService(data),attributes,actions,automation,MemoryService(data))
        settings = MagicMock()
        create_window = Mock(return_value=settings)
        with patch.dict(sys.modules, {"webview": SimpleNamespace(create_window=create_window)}):
            self.assertTrue(bridge.open_settings()["ok"])
            self.assertTrue(bridge.status()["data"]["settings_open"])
            self.assertFalse(bridge.start()["ok"])
            self.assertTrue(bridge.selection_fullscreen(True)["ok"])
            self.assertFalse(bridge.close_settings()["ok"])
            self.assertTrue(bridge.selection_fullscreen(False)["ok"])
            self.assertIs(bridge._settings_closing(), False)
            self.assertFalse(bridge.status()["data"]["settings_open"])
            self.assertTrue(bridge.open_settings()["ok"])
            bridge._close_app()
        create_window.assert_called_once()
        self.assertGreater(create_window.call_args.kwargs["width"], 450)
        self.assertEqual(settings.toggle_fullscreen.call_count, 2)
        settings.hide.assert_called_once()
        settings.show.assert_called_once()
        settings.destroy.assert_called_once()

    def test_attribute_editor_opens_and_reuses_action_panel(self):
        with tempfile.TemporaryDirectory() as directory:
            data=Path(directory)
            gate=InputGate()
            attributes=AttributeService(data)
            actions=ActionService(data,gate)
            automation=AutomationService(data,actions,attributes,gate)
            self.addCleanup(automation.close)
            bridge=Bridge(GuardService(data),attributes,actions,automation,MemoryService(data))
            window=MagicMock()
            create=Mock(return_value=window)
            with patch.dict(sys.modules,{"webview":SimpleNamespace(create_window=create)}):
                self.assertTrue(bridge._attributes.open_actions()["ok"])
                self.assertTrue(bridge._attributes.open_actions()["ok"])
            create.assert_called_once()
            self.assertIs(bridge._actions._window,window)
            window.show.assert_called_once()

    def test_dashboard_catalog_sync_and_start_without_editor(self):
        with tempfile.TemporaryDirectory() as directory:
            data=Path(directory);gate=InputGate()
            attributes=AttributeService(data);actions=ActionService(data,gate)
            automation=AutomationService(data,actions,attributes,gate)
            self.addCleanup(automation.close)
            bridge=Bridge(GuardService(data),attributes,actions,automation,MemoryService(data))
            built_in=dict(id="trade/seal-leather-builtin",name="海豹皮革（内置）",type="跑商",maximum=None)
            self.assertEqual(bridge.status()["data"]["scripts"],[built_in])
            config=automation.load()
            script=dict(id="wash",name="三终怪怪",action_id=actions.load()["document"]["actions"][0]["id"],
                        match_id=attributes.load()["document"]["presets"][0]["id"],maximum=1000,settle_ms=500,invalid_seconds=30)
            config["document"]["scripts"]=[script]
            saved=bridge._attributes.save_scripts(config["document"],config["revision"])
            self.assertTrue(saved["ok"])
            self.assertEqual(bridge.status()["data"]["scripts"],[dict(id="wash",name="三终怪怪",maximum=1000),built_in])
            with patch.object(automation,"start_script") as start:
                self.assertTrue(bridge.start_script("wash")["ok"])
                start.assert_called_once_with("wash")
            with patch.object(automation,"start_script") as start:
                self.assertTrue(bridge.start_script(built_in["id"])["ok"])
                start.assert_called_once_with(built_in["id"])
            self.assertIsNone(bridge._attributes._window)
            config=automation.load();config["document"]["scripts"]=[]
            automation.save(config["document"],config["revision"])
            self.assertEqual(bridge.status()["data"]["scripts"],[built_in])


if __name__ == "__main__":
    unittest.main()
