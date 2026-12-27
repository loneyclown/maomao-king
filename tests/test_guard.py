import base64
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from maomao.guard.config import REQUIRED_RULES, validate
from maomao.guard.desktop import GuardDesktop, ServerUnavailable, clipboard_text
from maomao.guard.markers import Markers
from maomao.guard.runtime import DISCONNECT_CLICK, Guard
from maomao.guard.service import GuardService
from maomao.windows.capture import pixels
from maomao.windows.desktop import Cancelled, Changed, Frame, path_key


BOX = [.1, .2, .5, .6]
IDENTITY = (10, 20, 123.5)


class FakeDesktop:
    def __init__(self, *states):
        self.states = iter(states)
        self.stop = threading.Event()
        self.actions = []
        self.ready = True
        self.now = 0

    def bind(self):
        return self.ready

    def check_server_unavailable(self, recovery=None):
        pass

    def launch(self):
        self.actions.append("launch")
        self.ready = True

    def frame(self):
        state = next(self.states)
        if isinstance(state, tuple):
            state, identity = state
        else:
            identity = IDENTITY
        return Frame(state, identity, (0, 0, 640, 480), True)

    def activate(self):
        self.actions.append("activate")

    def click(self, frame, box):
        self.actions.append(("click", box))

    def fill(self, frame, box, name, mode):
        self.actions.append(("fill", name, mode))

    def checkpoint(self):
        pass

    def close(self):
        pass

    def pause(self, seconds):
        self.now += seconds


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.report = Mock()
        self.event = Mock()
        self.config = {"points": dict(username=BOX, password=BOX, submit=[.5,.5,.6,.6]),
                       "rules": {"quick": {"box": [.4,.4,.5,.5]}}, "input_mode": "clipboard", "online_mode": "visual"}
        self.markers = Mock()
        self.markers.hit.side_effect = lambda name, image: name in image.split("+")

    def guard(self, desktop):
        return Guard(desktop, self.config, self.markers, self.report, self.event, lambda: desktop.now)

    def test_already_online_does_not_emit_login_event(self):
        desktop = FakeDesktop("online")
        self.guard(desktop).tick()
        self.event.assert_not_called()
        self.assertEqual(desktop.actions, [])
        self.assertEqual(self.report.call_args.args[0], "online")

    def test_login_test_runs_once_through_quick_login_to_online(self):
        desktop = FakeDesktop("login", "login", "login", "login", "quick+login", "online", "online")
        self.guard(desktop).test_login()
        self.event.assert_called_once()
        self.assertIn(("click", self.config["rules"]["quick"]["box"]), desktop.actions)
        self.assertEqual(self.report.call_args.args, ("online", "已确认登录成功"))
        self.assertIsNone(next(desktop.states, None))

    def test_login_test_requires_open_login_screen(self):
        for state in ("online", "unknown", "disconnected"):
            desktop = FakeDesktop(state)
            with self.assertRaises(RuntimeError):
                self.guard(desktop).test_login()
            self.assertEqual(desktop.actions, [])
        desktop = FakeDesktop()
        desktop.ready = False
        with self.assertRaises(RuntimeError):
            self.guard(desktop).test_login()
        self.assertEqual(desktop.actions, [])

    def test_remembered_account_uses_keyboard_password_in_clipboard_mode(self):
        desktop = FakeDesktop("login", "login", "login", "login", "online", "online")
        original_fill = desktop.fill
        def fill(frame, box, name, mode):
            original_fill(frame, box, name, mode)
            return name == "username"
        desktop.fill = fill
        self.guard(desktop).test_login()
        self.assertIn(("fill", "password", "keyboard"), desktop.actions)
        self.assertNotIn(("fill", "password", "clipboard"), desktop.actions)

    def test_missing_game_uses_launcher(self):
        desktop = FakeDesktop("online")
        desktop.ready = False
        desktop.close = Mock()
        self.guard(desktop).tick()
        desktop.close.assert_called_once()
        self.assertEqual(desktop.actions, ["launch"])

    def test_server_unavailable_cools_down_then_retries_for_game_and_launcher(self):
        for during_launch in (False, True):
            with self.subTest(during_launch=during_launch):
                desktop = FakeDesktop("online")
                desktop.ready = not during_launch
                failure = ServerUnavailable("无法登入伺服器，已点击 NO")
                if during_launch:
                    desktop.launch = Mock(side_effect=failure)
                else:
                    desktop.check_server_unavailable = Mock(side_effect=[failure, None, None])
                desktop.stop = Mock()
                def cooled_down(seconds):
                    self.assertEqual(seconds, 600)
                    desktop.now += seconds
                    desktop.ready = True
                    return False
                desktop.stop.wait.side_effect = cooled_down
                desktop.pause = Mock(side_effect=Cancelled)
                guard = self.guard(desktop)
                guard.failures = 2
                guard.run()
                desktop.stop.wait.assert_called_once_with(600)
                self.assertEqual(guard.wait_since, 600)
                self.assertEqual(guard.failures, 0)
                self.assertEqual(self.report.call_args.args, ("online", "游戏在线"))
                self.event.assert_not_called()

    def test_stop_during_server_cooldown_does_not_retry(self):
        desktop = FakeDesktop()
        desktop.check_server_unavailable = Mock(side_effect=ServerUnavailable("已点击 NO"))
        desktop.stop = Mock()
        desktop.stop.wait.return_value = True
        self.guard(desktop).run()
        desktop.stop.wait.assert_called_once_with(600)
        desktop.check_server_unavailable.assert_called_once()
        self.assertEqual(desktop.actions, [])

    def test_native_server_prompt_checked_before_memory_and_login_detection(self):
        desktop = FakeDesktop()
        desktop.check_server_unavailable = Mock(side_effect=ServerUnavailable("已点击 NO"))
        desktop.memory_online = Mock()
        for mode in ("memory", "visual"):
            self.config["online_mode"] = mode
            with self.assertRaises(ServerUnavailable):
                self.guard(desktop).read()
        desktop.memory_online.assert_not_called()
        self.markers.hit.assert_not_called()

    def test_ambiguous_markers_never_send_input(self):
        desktop = FakeDesktop("online+disconnected")
        self.guard(desktop).tick()
        self.assertEqual(desktop.actions, [])
        self.assertEqual(self.report.call_args.args[0], "unknown")

    def test_disconnect_login_quick_button_and_versioned_event(self):
        desktop = FakeDesktop("disconnected+login", "disconnected+login", "disconnected", "unknown",
                              "login", "login", "login", "login", "quick+login", "quick+login", "online", "online")
        self.guard(desktop).tick()
        self.assertEqual(desktop.actions, [
            "activate", ("click", DISCONNECT_CLICK), ("click", DISCONNECT_CLICK), "activate",
            ("fill", "username", "clipboard"), ("fill", "password", "clipboard"),
            ("click", self.config["points"]["submit"]), ("click", self.config["rules"]["quick"]["box"]),
        ])
        self.event.assert_called_once_with({
            "type": "guard.login_succeeded", "version": 1,
            "window": {"hwnd": 10, "pid": 20, "process_started_at": 123.5},
        })

    def test_disconnect_retries_every_half_second_until_timeout_without_submitting(self):
        desktop = FakeDesktop(*(["disconnected"] * 32))
        with self.assertRaises(TimeoutError):
            self.guard(desktop).tick()
        self.assertEqual(desktop.actions, ["activate"] + [("click", DISCONNECT_CLICK)] * 31)
        self.assertEqual(desktop.now, 15)
        self.event.assert_not_called()

    def test_disconnect_stops_clicking_when_prompt_is_not_recognized(self):
        desktop = FakeDesktop("disconnected", "disconnected", "unknown", "online")
        self.guard(desktop).tick()
        self.assertEqual(desktop.actions, ["activate", ("click", DISCONNECT_CLICK)])
        self.event.assert_not_called()

    def test_disconnect_does_not_continue_on_replacement_window(self):
        desktop = FakeDesktop("disconnected", "disconnected", ("disconnected", (11, 21, 124)))
        with self.assertRaises(Changed):
            self.guard(desktop).tick()
        self.assertEqual(desktop.actions, ["activate", ("click", DISCONNECT_CLICK)])
        self.event.assert_not_called()

    def test_first_field_changes_screen_before_password(self):
        desktop = FakeDesktop("login", "login", "disconnected")
        with self.assertRaises(Changed):
            self.guard(desktop).tick()
        self.assertEqual(desktop.actions, ["activate", ("fill", "username", "clipboard")])
        self.event.assert_not_called()

    def test_new_window_cannot_confirm_login(self):
        desktop = FakeDesktop("login", "login", "login", "login", ("online", (11, 21, 124)))
        self.config["input_mode"] = "keyboard"
        with self.assertRaises(Changed):
            self.guard(desktop).tick()
        self.assertIn(("fill", "password", "keyboard"), desktop.actions)
        self.event.assert_not_called()

    def test_online_must_be_confirmed_again_before_event(self):
        desktop = FakeDesktop("login", "login", "login", "login", "online", "", "online", "online")
        self.guard(desktop).tick()
        self.event.assert_called_once()
        self.assertIsNone(next(desktop.states, None))

    def test_memory_is_default_and_online_needs_no_screenshot_or_ocr(self):
        self.config.pop("online_mode")
        desktop = FakeDesktop()
        desktop.memory_online = Mock(return_value=(True, Frame(None, IDENTITY, (0,0,640,480), False)))
        desktop.frame = Mock(side_effect=AssertionError("Screenshot must not be requested"))
        self.guard(desktop).tick()
        self.assertEqual(self.report.call_args.args[0], "online")
        self.markers.hit.assert_not_called()
        self.assertEqual(desktop.actions, [])

    def test_empty_or_unknown_memory_never_implies_login_or_visual_online(self):
        self.config["online_mode"] = "memory"
        for online in (False, None):
            desktop = FakeDesktop("online")
            desktop.memory_online = Mock(return_value=(online, Frame(None, IDENTITY, (0,0,640,480), True)))
            self.guard(desktop).tick()
            self.assertEqual(self.report.call_args.args[0], "unknown")
            self.assertEqual(desktop.actions, [])
        self.assertNotIn("online", [call.args[0] for call in self.markers.hit.call_args_list])

    def test_memory_mode_still_checks_login_and_confirms_same_window_twice(self):
        self.config["online_mode"] = "memory"
        desktop = FakeDesktop("login", "login", "login", "login")
        frame = Frame(None, IDENTITY, (0,0,640,480), True)
        desktop.memory_online = Mock(side_effect=[(False, frame)] * 4 + [(True, frame)] * 2)
        self.guard(desktop).tick()
        self.event.assert_called_once()
        self.assertEqual(self.report.call_args.args[0], "online")
        self.assertEqual(desktop.memory_online.call_count, 6)

    def test_memory_read_failure_does_not_trigger_input(self):
        self.config["online_mode"] = "memory"
        desktop = FakeDesktop("login")
        desktop.memory_online = Mock(side_effect=OSError("access denied"))
        with self.assertRaises(OSError):
            self.guard(desktop).tick()
        self.assertEqual(desktop.actions, [])
        self.markers.hit.assert_not_called()

    def test_memory_result_cannot_authorize_input_in_replacement_window(self):
        self.config["online_mode"] = "memory"
        desktop = FakeDesktop(("login", (11,21,124)))
        desktop.memory_online = Mock(return_value=(False, Frame(None, IDENTITY, (0,0,640,480), True)))
        with self.assertRaises(Changed):
            self.guard(desktop).tick()
        self.assertEqual(desktop.actions, [])


class CalibrationTests(unittest.TestCase):
    def test_text_rule_without_region_uses_entire_game_window(self):
        ocr = Mock()
        ocr.recognize.return_value = [SimpleNamespace(text="连接已中断", confidence=.99)]
        matcher = Markers({"disconnected": {"kind":"text", "text":"连接已中断", "threshold":.95}}, ocr)
        self.assertTrue(matcher.hit("disconnected", Image.new("RGB", (640, 480))))
        self.assertEqual(ocr.recognize.call_args.args[0].size, (640, 480))

    def test_relative_region_maps_to_resized_client(self):
        self.assertEqual(pixels(BOX, (1920, 1080)), (192, 216, 960, 648))
        self.assertEqual(pixels(BOX, (1280, 720)), (128, 144, 640, 432))
        for invalid in ([0, 0, 0, .5], [0, 0, 1.1, .5], [0, 0, 1, float("nan")]):
            with self.assertRaises(ValueError):
                pixels(invalid, (1280, 720))

    def test_text_rule_ignores_whitespace_but_rejects_partial_match(self):
        ocr = Mock()
        ocr.recognize.return_value = [SimpleNamespace(text="　已 上 線 ", confidence=.96)]
        rule = {"kind": "text", "box": BOX, "threshold": .9, "text": "已上線"}
        image = Image.new("RGB", (100, 100))
        matcher = Markers({"online": rule}, ocr)
        self.assertTrue(matcher.hit("online", image))
        self.assertEqual(ocr.recognize.call_args.args[0].size, (40, 40))
        rule["text"] = "上線"
        self.assertFalse(matcher.hit("online", image))

    def test_text_contains_matches_character_name_across_level_changes(self):
        ocr = Mock()
        rule = {"kind": "text", "box": BOX, "threshold": .9, "text": "林雨霞", "match": "contains"}
        matcher = Markers({"online": rule}, ocr)
        image = Image.new("RGB", (100, 100))
        for text in ("Lv.295 林雨霞", "Lv.296林雨霞"):
            ocr.recognize.return_value = [SimpleNamespace(text=text, confidence=.96)]
            self.assertTrue(matcher.hit("online", image))
        ocr.recognize.return_value = [SimpleNamespace(text="Lv.295 林雨霏", confidence=.99)]
        self.assertFalse(matcher.hit("online", image))

    def test_image_rule_scales_and_rejects_different_content(self):
        image = Image.new("RGB", (100, 100), "white")
        ImageDraw.Draw(image).rectangle((16, 25, 30, 40), fill="blue")
        selected = image.crop(pixels(BOX, image.size))
        encoded = BytesIO()
        selected.save(encoded, format="PNG")
        rule = {"kind": "image", "box": BOX, "threshold": .95,
                "sample": base64.b64encode(encoded.getvalue()).decode("ascii")}
        matcher = Markers({"online": rule}, None)
        self.assertTrue(matcher.hit("online", image.resize((200, 200))))
        self.assertFalse(matcher.hit("online", Image.new("RGB", (200, 200), "black")))

    def test_validation_rejects_same_executable_and_missing_region(self):
        with tempfile.TemporaryDirectory() as directory:
            game = Path(directory) / "game.exe"
            launcher = Path(directory) / "launcher.exe"
            game.touch()
            launcher.touch()
            config = {"game_exe": str(game), "launcher_exe": str(game), "launcher_button": "Launch",
                      "launcher_args": [], "input_mode": "keyboard",
                      "rules": {name: {"kind":"text", "box": BOX, "threshold":.8, "text":name}
                                for name in REQUIRED_RULES},
                      "points": {name: BOX for name in ("username", "password")}}
            with self.assertRaises(ValueError):
                validate(config)
            config["launcher_exe"] = str(launcher)
            with self.assertRaises(ValueError):
                validate(config)
            config["points"]["submit"] = BOX
            self.assertIs(validate(config), config)
            config["rules"]["disconnected"].pop("box")
            self.assertIs(validate(config), config)
            self.assertEqual(config["rules"]["disconnected"]["box"], [0, 0, 1, 1])
            config["rules"].pop("online")
            self.assertIs(validate(config), config)
            config["online_mode"] = "visual"
            with self.assertRaisesRegex(ValueError, "online"):
                validate(config)
            config["online_mode"] = "invalid"
            with self.assertRaisesRegex(ValueError, "在线判断"):
                validate(config)


class ServerUnavailableDialogTests(unittest.TestCase):
    def setUp(self):
        self.desktop = desktop = GuardDesktop.__new__(GuardDesktop)
        desktop.config = {"launcher_exe": "launcher.exe", "launcher_button": "开始", "launcher_args": []}
        desktop.expected = path_key("game.exe")
        desktop.checkpoint = Mock()
        desktop.gui = Mock()
        desktop.psutil = SimpleNamespace(NoSuchProcess=ProcessLookupError)
        desktop.win = Mock()
        desktop.win.error = OSError
        desktop.win.GetForegroundWindow.return_value = 88
        desktop.windows = Mock()
        self.process = process = Mock(pid=42)
        process.create_time.return_value = 123
        process.exe.return_value = "game.exe"
        desktop.processes = Mock(side_effect=lambda expected: [process] if expected == path_key(process.exe()) else [])
        self.dialog = dialog = Mock(handle=88)
        self.text = Mock()
        self.text.window_text.return_value = "無法登入伺服器。\r\n詳情查看官方網站。"
        self.no = Mock(handle=99)
        self.no.control_id.return_value = 7
        self.no.window_text.return_value = "&NO"
        dialog.children.side_effect = lambda class_name: [self.text] if class_name == "Static" else [self.no]
        desktop.windows.windows.return_value = [dialog]

    def test_clicks_native_no_only_for_configured_game_or_launcher(self):
        for executable in ("game.exe", "launcher.exe"):
            with self.subTest(executable=executable):
                self.process.exe.return_value = executable
                self.desktop.win.reset_mock()
                recovery = Mock(return_value=nullcontext())
                with self.assertRaises(ServerUnavailable):
                    self.desktop.check_server_unavailable(recovery)
                self.desktop.win.PostMessage.assert_called_once_with(99, 0x00F5, 0, 0)
                recovery.assert_called_once_with()
                self.desktop.windows.windows.assert_called_with(process=42, class_name="#32770")

    def test_other_message_or_wrong_button_is_not_clicked(self):
        self.text.window_text.return_value = "是否离开游戏？"
        self.desktop.check_server_unavailable()
        self.text.window_text.return_value = "無法登入伺服器。詳情查看官方網站。"
        self.no.control_id.return_value = 6
        self.desktop.check_server_unavailable()
        self.no.control_id.return_value = 7
        self.no.window_text.return_value = "YES"
        self.desktop.check_server_unavailable()
        self.desktop.win.PostMessage.assert_not_called()

    def test_unrelated_process_is_not_scanned(self):
        self.process.exe.return_value = "other.exe"
        self.desktop.check_server_unavailable()
        self.desktop.windows.windows.assert_not_called()
        self.desktop.win.PostMessage.assert_not_called()

    def test_replaced_process_is_not_clicked(self):
        self.process.create_time.side_effect = [123, 124]
        with self.assertRaises(Changed):
            self.desktop.check_server_unavailable()
        self.desktop.win.PostMessage.assert_not_called()

    def test_process_exit_during_scan_rechecks_instead_of_stopping_guard(self):
        self.process.create_time.side_effect = ProcessLookupError
        with self.assertRaises(Changed):
            self.desktop.check_server_unavailable()
        self.desktop.win.PostMessage.assert_not_called()

    def test_lost_focus_does_not_click_no(self):
        self.desktop.win.GetForegroundWindow.return_value = 77
        with self.assertRaises(Changed):
            self.desktop.check_server_unavailable()
        self.desktop.win.PostMessage.assert_not_called()

    def test_launch_checks_dialog_before_binding_game_or_clicking_start(self):
        self.process.exe.return_value = "launcher.exe"
        self.desktop.bind = Mock()
        with self.assertRaises(ServerUnavailable):
            self.desktop.launch()
        self.desktop.bind.assert_not_called()
        self.desktop.win.PostMessage.assert_called_once_with(99, 0x00F5, 0, 0)


class LauncherTests(unittest.TestCase):
    def test_memory_reader_rebinds_on_process_change_and_closes_handles(self):
        desktop = GuardDesktop.__new__(GuardDesktop)
        desktop._chat_reader = None
        desktop.config = {"game_exe":"game.exe"}
        desktop.stop = threading.Event()
        desktop.identity = IDENTITY
        desktop.checkpoint = Mock()
        desktop.bind = Mock(return_value=True)
        desktop.valid = Mock(return_value=True)
        desktop.bounds = Mock(return_value=(0,0,640,480))
        desktop.foreground = Mock(return_value=False)
        first = Mock(process_identity=IDENTITY[1:])
        first.online.return_value = True
        second = Mock(process_identity=(21,124))
        second.online.return_value = False
        with patch("maomao.guard.desktop.LocationReader", side_effect=[first,second]):
            online, frame = desktop.memory_online()
            self.assertIs(online, True)
            self.assertIsNone(frame.image)
            first.location.return_value = dict(map_id=410004100, region="瓦洛拉", map_name="瓦洛拉", x=-552, y=738)
            self.assertEqual(desktop.memory_location()["x"], -552)
            desktop.valid.side_effect = [True, False]
            with self.assertRaisesRegex(Changed, "窗口已更换"):
                desktop.memory_location()
            desktop.valid.side_effect = None
            desktop.identity = (11,21,124)
            self.assertIs(desktop.memory_online()[0], False)
            desktop.close()
        first.close.assert_called_once()
        second.close.assert_called_once()

    def test_exits_only_the_selected_launcher(self):
        desktop = GuardDesktop.__new__(GuardDesktop)
        desktop.psutil = Mock()
        desktop.psutil.NoSuchProcess = ProcessLookupError
        desktop.psutil.TimeoutExpired = TimeoutError
        desktop.windows = Mock()
        desktop.win = Mock()
        desktop.pause = Mock()
        launcher = Mock(pid=42)
        launcher.is_running.return_value = True
        launcher.exe.return_value = str(Path.cwd() / "launcher.exe")
        desktop.windows.windows.return_value = [SimpleNamespace(handle=88)]
        desktop.close_launcher(launcher, path_key(launcher.exe.return_value))
        desktop.windows.windows.assert_called_once_with(process=42)
        desktop.win.PostMessage.assert_called_once_with(88, 0x0010, 0, 0)
        launcher.terminate.assert_called_once()
        launcher.reset_mock()
        desktop.close_launcher(launcher, path_key(str(Path.cwd() / "unrelated.exe")))
        launcher.terminate.assert_not_called()

    def test_cancelled_launch_kills_and_waits_for_the_spawned_launcher(self):
        desktop = GuardDesktop.__new__(GuardDesktop)
        desktop.config = {"launcher_exe": "launcher.exe", "launcher_args": [], "launcher_button": ""}
        desktop.psutil = SimpleNamespace(Process=Mock(), NoSuchProcess=ProcessLookupError, TimeoutExpired=TimeoutError)
        desktop.processes = Mock(return_value=[])
        desktop.checkpoint = Mock(side_effect=[None, Cancelled()])
        with patch("maomao.guard.desktop.subprocess.Popen") as spawn, self.assertRaises(Cancelled):
            desktop.launch()
        spawn.return_value.kill.assert_called_once()
        spawn.return_value.wait.assert_called_once_with(3)


class GameControlTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.service = GuardService(Path(directory.name))
        self.game = Path(directory.name) / "game.exe"
        launcher = self.game.with_name("launcher.exe")
        self.game.touch()
        launcher.touch()
        self.service.save(dict(game_exe=str(self.game), launcher_exe=str(launcher)), "", "")

    def test_manual_start_uses_saved_launcher_without_credentials_or_guard(self):
        with patch("maomao.guard.service.load_credentials") as credentials, \
                patch("maomao.guard.service.Guard") as guard, \
                patch("maomao.guard.service.GuardDesktop") as desktop:
            desktop.return_value.bind.return_value = False
            desktop.return_value.processes.return_value = []
            self.service.start_game()
            self.service.join()
            desktop.return_value.launch.assert_called_once()
            desktop.return_value.close.assert_called_once()
        credentials.assert_not_called()
        guard.assert_not_called()
        self.assertEqual(self.service.game_status()["message"], "游戏启动完成")

    def test_end_waits_for_pending_launch_cleanup_before_terminating_game(self):
        entered = threading.Event()
        with patch("maomao.guard.service.GuardDesktop") as desktop, \
                patch("maomao.guard.service.terminate_processes") as terminate:
            client = desktop.return_value
            client.bind.return_value = False
            client.processes.return_value = []

            def launch():
                entered.set()
                if not desktop.call_args.args[1].wait(2):
                    raise RuntimeError("未收到停止信号")
                raise Cancelled()

            def kill(game):
                client.close.assert_called_once()
                self.assertEqual(game, self.game)
                self.assertFalse(self.service.status()["running"])
                with self.assertRaisesRegex(RuntimeError, "正在结束游戏"):
                    self.service.start_game()
                return 2

            client.launch.side_effect = launch
            terminate.side_effect = kill
            self.service.start_game()
            self.assertTrue(entered.wait(2))
            self.service.end_game()
        self.assertEqual(self.service.game_status()["message"], "已结束 2 个游戏进程")


class LoginTestServiceTests(unittest.TestCase):
    def test_one_shot_does_not_start_monitor_or_emit_recovery_event(self):
        with tempfile.TemporaryDirectory() as directory:
            callback = Mock()
            service = GuardService(Path(directory), on_login=callback)
            config = {"rules": {}, "online_mode": "memory"}
            credentials = {"MAPLE_USERNAME": "account", "MAPLE_PASSWORD": "secret"}
            with patch.dict(sys.modules, {"pythoncom": Mock()}), \
                    patch("maomao.guard.service.GuardDesktop") as desktop, \
                    patch("maomao.guard.service.Guard") as guard:
                guard.return_value.test_login.side_effect = lambda: guard.call_args.args[4]({"type": "test"})
                service._run(config, credentials, login_test=True)
                guard.return_value.test_login.assert_called_once()
                guard.return_value.run.assert_not_called()
                desktop.return_value.close.assert_called_once()
            callback.assert_not_called()
            self.assertEqual(credentials, {})
            self.assertEqual(service.status()["message"], "登录测试完成，已确认进入游戏")
            self.assertFalse(service.status()["running"])

    def test_failed_test_reports_error_and_clears_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            service = GuardService(Path(directory))
            credentials = {"MAPLE_PASSWORD": "secret"}
            with patch.dict(sys.modules, {"pythoncom": Mock()}), \
                    patch("maomao.guard.service.GuardDesktop"), \
                    patch("maomao.guard.service.Guard") as guard:
                guard.return_value.test_login.side_effect = TimeoutError("login timed out")
                service._run({"rules": {}}, credentials, login_test=True)
            self.assertEqual(service.status()["phase"], "error")
            self.assertEqual(credentials, {})


class LoginInputTests(unittest.TestCase):
    def desktop(self, text="account"):
        desktop = GuardDesktop.__new__(GuardDesktop)
        desktop.credentials = {"MAPLE_USERNAME": "account", "MAPLE_PASSWORD": "secret"}
        desktop.memory_username = Mock(return_value=text)
        desktop.click, desktop.check, desktop.pause = Mock(), Mock(), Mock()
        desktop.window, desktop.keyboard, desktop.gui, desktop.win = Mock(), Mock(), Mock(), Mock()
        blank = Image.new("RGB", (100, 100), "white")
        filled = blank.copy()
        ImageDraw.Draw(filled).rectangle((15, 25, 30, 35), fill="black")
        frame = Frame(blank, IDENTITY, (0, 0, 100, 100), True)
        desktop.frame = Mock(side_effect=[frame, Frame(filled, IDENTITY, frame.bounds, True)])
        return desktop, frame

    def test_matching_account_is_not_clicked_cleared_or_pasted(self):
        desktop, frame = self.desktop()
        desktop.fill(frame, BOX, "username", "clipboard")
        desktop.click.assert_not_called()
        desktop.keyboard.send.assert_not_called()
        desktop.gui.hotkey.assert_not_called()

    def test_different_or_empty_account_is_replaced_with_configured_clipboard_text(self):
        for text in ("other", "", "Account", "acc ount"):
            desktop, frame = self.desktop(text)
            with patch("maomao.guard.desktop.clipboard_text") as clipboard:
                clipboard.return_value.__enter__.return_value = lambda: True
                desktop.fill(frame, BOX, "username", "clipboard")
                clipboard.assert_called_once_with(desktop.win, "account")
            desktop.gui.hotkey.assert_called_once_with("ctrl", "v")
            self.assertTrue(desktop.keyboard.send.called)

    def test_password_uses_selected_mode_without_reading_account(self):
        desktop, frame = self.desktop()
        desktop.frame.side_effect = [frame, Frame(Image.new("RGB", (100, 100), "black"), IDENTITY, frame.bounds, True)]
        with patch("maomao.guard.desktop.clipboard_text") as clipboard:
            clipboard.return_value.__enter__.return_value = lambda: True
            desktop.fill(frame, BOX, "password", "clipboard")
            clipboard.assert_called_once_with(desktop.win, "secret")
        desktop.memory_username.assert_not_called()

    def test_keyboard_password_never_accesses_clipboard(self):
        desktop, frame = self.desktop()
        with patch("maomao.guard.desktop.clipboard_text") as clipboard:
            desktop.fill(frame, BOX, "password", "keyboard")
            clipboard.assert_not_called()
        self.assertEqual(''.join(c.args[0] for c in desktop.gui.write.call_args_list), "secret")

    def test_memory_failure_or_focus_loss_aborts_without_input(self):
        desktop, frame = self.desktop()
        desktop.memory_username.side_effect = RuntimeError("memory unavailable")
        with patch("maomao.guard.desktop.clipboard_text") as clipboard:
            with self.assertRaises(RuntimeError):
                desktop.fill(frame, BOX, "username", "clipboard")
            clipboard.assert_not_called()
        desktop.click.assert_not_called()
        desktop, frame = self.desktop()
        desktop.check.side_effect = [None, Changed("focus lost")]
        with self.assertRaises(Changed):
            desktop.fill(frame, BOX, "username", "clipboard")
        desktop.click.assert_not_called()


class ClipboardTests(unittest.TestCase):
    def test_cancelled_paste_restores_previous_text(self):
        win = Mock(error=OSError)
        clip = Mock()
        clip.EnumClipboardFormats.side_effect = [13, 0]
        clip.GetClipboardData.return_value = "previous text"
        clip.GetClipboardSequenceNumber.return_value = 50
        constants = SimpleNamespace(CF_UNICODETEXT=13, CF_TEXT=1, CF_OEMTEXT=7, CF_LOCALE=16)
        with patch.dict(sys.modules, {"win32clipboard": clip, "win32con": constants}):
            with self.assertRaises(Changed):
                with clipboard_text(win, "test input"):
                    raise Changed("test lost focus")
        self.assertEqual([call.args for call in clip.SetClipboardText.call_args_list],
                         [("test input", 13), ("previous text", 13)])
        win.DestroyWindow.assert_called_once()

    def test_other_app_clipboard_change_is_preserved(self):
        win = Mock(error=OSError)
        clip = Mock()
        clip.EnumClipboardFormats.return_value = 0
        clip.IsClipboardFormatAvailable.return_value = False
        clip.GetClipboardSequenceNumber.side_effect = [50, 51]
        constants = SimpleNamespace(CF_UNICODETEXT=13, CF_TEXT=1, CF_OEMTEXT=7, CF_LOCALE=16)
        with patch.dict(sys.modules, {"win32clipboard": clip, "win32con": constants}):
            with clipboard_text(win, "test input"):
                pass
        clip.EmptyClipboard.assert_called_once()
        clip.SetClipboardText.assert_called_once_with("test input", 13)


if __name__ == "__main__":
    unittest.main()
