"""Own the guard worker, configuration and status independently of WebView."""
from contextlib import nullcontext
from uuid import uuid4
from copy import deepcopy
import json
import logging
import threading

from ..vision import LocalOCR, ocr_details
from ..event_log import event
from ..windows.desktop import Cancelled
from ..windows.process import terminate_processes
from .config import DEFAULT, executable, sample, validate, validate_launcher
from .credentials import load_credentials, save_credentials
from .desktop import GuardDesktop
from .markers import Markers
from .runtime import Guard


class GuardService:
    def __init__(self, data, gate=None, on_login=lambda event: None, notify=lambda message: None):
        self._data = data
        self._gate, self.on_login = gate, on_login
        self.notify = notify
        self._login_test = False
        self._seen_online = self._outage = self._login_pending = self._failure_sent = False
        self._character_name = self._notice_name = ""
        self.lock = threading.RLock()
        self._worker = None
        self._stop = threading.Event()
        self._launch_only = self._ending_game = False
        self._game_message = ""
        self._phase, self._message, self._events = "stopped", "守护未启动", []
        self._last_login = None
        self._location, self._location_error = None, ""
        self._ocr = LocalOCR()

    @property
    def _config_path(self):
        return self._data / "guard.json"

    @property
    def _credentials_path(self):
        return self._data / "credentials.dat"

    def _read(self):
        config = json.loads(self._config_path.read_text(encoding="utf-8")) if self._config_path.exists() else deepcopy(DEFAULT)
        config.setdefault("online_mode", "memory")
        return config

    def _report(self, phase, message, location=None, location_error="", character_name=""):
        notice = None
        with self.lock:
            previous = self._phase
            if phase == "checking":
                self._seen_online = self._outage = self._login_pending = self._failure_sent = False
                self._notice_name = ""
            self._character_name = character_name if phase == "online" and isinstance(character_name, str) else ""
            if self._character_name:
                self._notice_name = self._character_name
            if phase == "online":
                if self._outage or self._login_pending:
                    notice = "游戏登录成功，已恢复在线"
                self._seen_online = True
                self._outage = self._login_pending = self._failure_sent = False
            elif phase in ("disconnected", "starting", "logging_in"):
                if not self._outage and (phase == "disconnected" or self._seen_online):
                    notice = "游戏已掉线，守护正在尝试恢复登录"
                    self._outage = True
                if phase == "logging_in":
                    self._login_pending = True
                if phase in ("starting", "logging_in") and previous != phase:
                    self._failure_sent = False
            elif phase in ("retry", "error"):
                if not self._failure_sent and (self._login_pending or self._outage or previous == "starting"):
                    notice = "游戏登录失败：" + message
                    self._failure_sent = True
            if (phase, message) != (self._phase, self._message):
                self._events = [*self._events[-29:], event(message)]
            self._phase, self._message = phase, message
            self._location = dict(location) if phase == "online" and location is not None else None
            self._location_error = location_error if phase == "online" else ""
            if notice:
                notice += "\n角色：" + (self._notice_name or "未确认")
        if notice and not self._login_test and not self._stop.is_set():
            try:
                self.notify(notice)
            except Exception:
                logging.warning("守护 QQ 通知失败，守护继续运行")

    def _login_succeeded(self, event):
        with self.lock:
            self._last_login = dict(event, event_id=event.get("event_id") or uuid4().hex)
        self.on_login(self._last_login)

    def require_idle(self):
        with self.lock:
            if self._ending_game:
                raise RuntimeError("正在结束游戏，请稍候")
            if self._worker is not None and self._worker.is_alive():
                raise RuntimeError("正在启动游戏，请稍候" if self._launch_only else "请先停止守护")

    def get_config(self):
        with self.lock:
            return {"config": self._read(), "has_credentials": self._credentials_path.exists()}

    def get_credentials(self):
        with self.lock:
            return load_credentials(self._credentials_path)

    def status(self):
        with self.lock:
            return {"phase": self._phase, "message": self._message, "events": self._events[:],
                    "last_login": self._last_login, "character_name": self._character_name,
                    "location": dict(self._location) if self._location is not None else None,
                    "location_error": self._location_error,
                    "running": self._worker is not None and self._worker.is_alive()}

    def save(self, config, username, password):
        with self.lock:
            self.require_idle()
            if not isinstance(config, dict):
                raise ValueError("配置无效")
            data = json.dumps({key: config.get(key, default) for key, default in DEFAULT.items()},
                              ensure_ascii=False, indent=2, allow_nan=False)
            if len(data.encode("utf-8")) > 36_000_000:
                raise ValueError("校准样本过大，请缩小图片区域")
            self._data.mkdir(parents=True, exist_ok=True)
            if username or password:
                save_credentials(self._credentials_path, {"MAPLE_USERNAME": username, "MAPLE_PASSWORD": password})
            temp = self._config_path.with_suffix(".tmp")
            temp.write_text(data + "\n", encoding="utf-8")
            temp.replace(self._config_path)
            return self._credentials_path.exists()

    def test_marker(self, rule, cropped):
        with self.lock:
            self.require_idle()
            image=sample(cropped)
            if rule["kind"]=="text":
                targets=[rule["text"]]if rule.get("text","").strip()else None
                return ocr_details(image,self._ocr.recognize(image,confidence=0),rule["threshold"],targets,rule.get("match","exact"))
            marker = Markers({"preview": dict(rule, box=[0, 0, 1, 1])}, self._ocr)
            score = marker.score("preview", image)
            result=ocr_details(image,[])
            return dict(result,score=score,hit=score>=rule["threshold"],mode="image",reason="")

    def start(self, login_test=False):
        with self.lock:
            self.require_idle()
            config = validate(self._read())
            credentials = load_credentials(self._credentials_path)
            if not credentials:
                raise ValueError("请先保存账号和密码")
            self._login_test = login_test
            self._launch_only = False
            self._stop.clear()
            self._last_login = None
            self._report("checking", "正在检查游戏")
            self._worker = threading.Thread(target=self._run, args=(config, credentials, login_test))
            self._worker.start()

    def game_status(self):
        with self.lock:
            launching = self._launch_only and self._worker is not None and self._worker.is_alive()
            return {"launching": launching, "ending": self._ending_game, "message": self._game_message}

    def _report_game(self, phase, message):
        with self.lock:
            self._game_message = message
            self._report(phase, message)

    def start_game(self):
        with self.lock:
            self.require_idle()
            config = self._read()
            validate_launcher(config)
            self._stop.clear()
            self._login_test = True
            self._launch_only = True
            self._report_game("starting", "正在启动游戏并等待窗口")
            self._worker = threading.Thread(target=self._run, args=(config, {}), kwargs={"launch_only": True})
            self._worker.start()

    def end_game(self):
        with self.lock:
            if self._ending_game:
                raise RuntimeError("正在结束游戏，请稍候")
            game = executable(self._read().get("game_exe"), "游戏")
            self._ending_game = True
            self._game_message = ""
            self._stop.set()
            worker = self._worker
        try:
            if worker is not None:
                worker.join(5)
                if worker.is_alive():
                    raise RuntimeError("守护或启动流程仍在停止，请稍后重试结束游戏")
            count = terminate_processes(game)
            self._report_game("stopped", f"已结束 {count} 个游戏进程" if count else "游戏未运行")
        except Exception as error:
            message = f"结束游戏失败：{error}"
            with self.lock:
                self._game_message = ""
                self._report("error", message)
            raise RuntimeError(message) from error
        finally:
            with self.lock:
                self._ending_game = False

    def _run(self, config, credentials, login_test=False, *, launch_only=False):
        import pythoncom

        self._login_test = login_test or launch_only
        result = self._report_game if launch_only else self._report
        pythoncom.CoInitialize()
        desktop = None
        try:
            desktop = GuardDesktop(config, self._stop, credentials)
            if launch_only:
                desktop.checkpoint()
                if desktop.bind():
                    result("stopped", "游戏已在运行")
                    return
                if desktop.processes(desktop.expected):
                    raise RuntimeError("游戏进程仍在运行，未找到可用窗口。请结束游戏后重试")
                with self._gate.recovery() if self._gate else nullcontext():
                    desktop.launch()
                result("stopped", "游戏启动完成")
                return
            rules = {name: rule for name, rule in config["rules"].items()
                     if name != "online" or config.get("online_mode", "memory") == "visual"}
            def report(phase, message):
                location, error, character_name = None, "", ""
                if phase == "online":
                    try:
                        location = desktop.memory_location()
                    except (OSError, RuntimeError, ValueError) as failure:
                        error = str(failure)
                    try:
                        character_name = desktop.memory_character_name()
                    except (OSError, RuntimeError, ValueError):
                        pass
                self._report(phase, message, location, error, character_name)

            guard = Guard(desktop, config, Markers(rules, self._ocr), report,
                          (lambda event: None) if login_test else self._login_succeeded,
                          recovery=self._gate.recovery if self._gate else nullcontext)
            if login_test:
                guard.test_login()
                self._report("online", "登录测试完成，已确认进入游戏")
            else:
                guard.run()
                self._report("stopped", "守护已停止")
        except Cancelled:
            result("stopped", "已取消启动游戏" if launch_only else "守护已停止")
        except (OSError, RuntimeError, ValueError) as error:
            result("error", str(error))
        except Exception as error:
            logging.error("守护 Windows 操作失败 (%s)", type(error).__name__)
            result("error", "Windows 操作失败，请检查游戏窗口和本地运行环境")
        finally:
            try:
                if desktop is not None:
                    desktop.close()
            finally:
                credentials.clear()
                pythoncom.CoUninitialize()

    def stop(self):
        self._stop.set()

    def join(self):
        if self._worker is not None:
            self._worker.join()
