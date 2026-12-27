"""Observe the game and recover the session when necessary."""
from contextlib import nullcontext
import time

from ..windows.desktop import ActivationFailed, Cancelled, Changed
from .config import FIELDS, REQUIRED_RULES
from .desktop import ServerUnavailable


# The centered disconnect prompt closes when clicked outside, in the left part of the client.
DISCONNECT_CLICK = [.14, .24, .16, .26]


class Guard:
    def __init__(self, desktop, config, markers, report, on_login=lambda event: None, clock=time.monotonic, recovery=nullcontext):
        self.desktop, self.config, self.markers = desktop, config, markers
        self.report, self.on_login, self.clock = report, on_login, clock
        self.recovery = recovery
        self.wait_since = self.clock()
        self.failures = 0

    def read(self):
        self.desktop.check_server_unavailable(self.recovery)
        names = REQUIRED_RULES
        original = None
        if self.config.get("online_mode", "memory") == "memory":
            online, original = self.desktop.memory_online()
            if online is True:
                return "online", original
            names = ("disconnected", "login")
        frame = self.desktop.frame()
        if original is not None and frame.identity != original.identity:
            raise Changed("识别期间游戏窗口已更换")
        hits = [name for name in names if self.markers.hit(name, frame.image)]
        if "disconnected" in hits and "online" not in hits:
            return "disconnected", frame
        return (hits[0] if len(hits) == 1 else "unknown"), frame

    def active_frame(self, expected, original):
        self.desktop.activate()
        state, frame = self.read()
        if state != expected or frame.identity != original.identity:
            raise Changed("激活后界面已变化，等待重新识别")
        return frame

    def confirmed(self, frame):
        self.desktop.pause(.3)
        state, current = self.read()
        return state == "online" and current.identity == frame.identity

    def login(self, original):
        desktop = self.desktop
        self.report("logging_in", "正在登录")
        frame = self.active_frame("login", original)
        bounds = frame.bounds
        mode = self.config["input_mode"]
        for name in FIELDS:
            matched = desktop.fill(frame, self.config["points"][name], name, mode)
            if name == "username" and matched:
                mode = "keyboard"
            state, frame = self.read()
            if state != "login" or frame.identity != original.identity or frame.bounds != bounds:
                raise Changed("登录画面已变化，已取消本次输入")
        desktop.click(frame, self.config["points"]["submit"])
        deadline = self.clock() + 120
        quick_sent = False
        while self.clock() < deadline:
            desktop.pause(.5)
            state, frame = self.read()
            if frame.identity != original.identity:
                raise Changed("登录期间游戏窗口已更换")
            if state == "online" and self.confirmed(frame):
                desktop.checkpoint()
                self.on_login({"type": "guard.login_succeeded", "version": 1,
                               "window": {"hwnd": frame.identity[0], "pid": frame.identity[1],
                                          "process_started_at": frame.identity[2]}})
                self.report("online", "已确认登录成功")
                return
            if state == "disconnected":
                raise RuntimeError("登录期间再次掉线")
            if (not quick_sent and state in ("unknown", "login") and self.config["rules"].get("quick")
                    and self.markers.hit("quick", frame.image)):
                desktop.click(frame, self.config["rules"]["quick"]["box"])
                quick_sent = True
        raise TimeoutError("登录后未确认在线，请检查游戏界面")

    def test_login(self):
        with self.recovery():
            self.desktop.checkpoint()
            if not self.desktop.bind():
                raise RuntimeError("请先打开游戏并停留在账号密码登录界面")
            state, frame = self.read()
            if state != "login":
                raise RuntimeError("未确认账号密码登录界面，请返回登录界面后重试")
            self.login(frame)

    def recover_disconnection(self, original):
        desktop = self.desktop
        active = self.active_frame("disconnected", original)
        desktop.click(active, DISCONNECT_CLICK)
        self.report("disconnected", "已点击掉线提示外，提示仍在时每半秒重试")
        deadline = self.clock() + 15
        while self.clock() < deadline:
            desktop.pause(.5)
            state, frame = self.read()
            if frame.identity != active.identity:
                raise Changed("等待掉线提示消失时游戏窗口已更换")
            if state == "disconnected":
                desktop.click(frame, DISCONNECT_CLICK)
            if state == "login":
                self.login(frame)
                return
            if state == "online":
                self.report("online", "游戏在线")
                return
        raise TimeoutError("点击后 15 秒未确认掉线画面恢复")

    def tick(self):
        desktop = self.desktop
        desktop.checkpoint()
        desktop.check_server_unavailable(self.recovery)
        if not desktop.bind():
            desktop.close()
            self.report("starting", "正在启动游戏并等待窗口")
            with self.recovery():
                desktop.launch()
            self.wait_since = self.clock()
        state, frame = self.read()
        if state == "online":
            self.report("online", "游戏在线")
        elif state == "login":
            with self.recovery():
                self.login(frame)
        elif state == "disconnected":
            self.report("disconnected", "已识别掉线提示，正在恢复")
            with self.recovery():
                self.recover_disconnection(frame)
        else:
            self.report("unknown", "画面未确认，等待下一次检查")
            if self.clock() - self.wait_since >= 180:
                raise TimeoutError("长时间未确认游戏状态，请检查识别标识")
            return
        self.failures = 0
        self.wait_since = self.clock()

    def run(self):
        while True:
            try:
                self.tick()
                self.desktop.pause(2)
            except Cancelled:
                return
            except ServerUnavailable as error:
                self.failures = 0
                self.report("retry", f"{error}，冷静期 10 分钟后重新尝试")
                if self.desktop.stop.wait(600):
                    return
                self.wait_since = self.clock()
            except Changed as error:
                self.report("unknown", str(error))
                if self.desktop.stop.wait(2):
                    return
            except ActivationFailed:
                raise
            except (RuntimeError, OSError, ValueError) as error:
                self.failures += 1
                if self.failures >= 3:
                    raise RuntimeError(f"连续三次恢复失败：{error}") from error
                self.wait_since = self.clock()
                self.report("retry", f"{error}，30 秒后重试")
                if self.desktop.stop.wait(30):
                    return
