"""Independent memory monitor, thresholds, cooldown and manual cleanup."""
from collections import deque
from copy import deepcopy
from pathlib import PureWindowsPath
import threading
import time

from ..storage import JsonStore
from ..event_log import event
from . import native
from .residual import CONFIRM_SECONDS, ResidualMonitor

MB = 1024 ** 2
GB = 1024 ** 3
DEFAULT = {"use_working_set": True, "working_set_mb": 8000,
           "use_available": True, "available_gb": 4, "cooldown_minutes": 3,
           "clean_residual": False}


def validate(config):
    if not isinstance(config, dict):
        raise ValueError("内存配置格式无效")
    config = {"clean_residual": False, **config}
    for key in ("use_working_set", "use_available", "clean_residual"):
        if type(config.get(key)) is not bool:
            raise ValueError("触发条件状态无效")
    for key, low, high in (("working_set_mb", 1, 1048576), ("available_gb", .1, 1024),
                           ("cooldown_minutes", 1, 1440)):
        if type(config.get(key)) not in (int, float) or not low <= config[key] <= high:
            raise ValueError(f"{key} 超出允许范围（{low}–{high}）")
    return {key: config[key] for key in DEFAULT}


class MemoryService:
    def __init__(self, data, game_exe=lambda: ""):
        self.store = JsonStore(data / "memory.json", lambda: DEFAULT, validate)
        self.config = self.store.read()
        self.lock = threading.RLock()
        self.running = False
        self.cleaning_residual = False
        self.game_exe = game_exe
        self._residual = ResidualMonitor()
        self.logs = deque(maxlen=100)
        self.snapshot = None
        self.sampled_at = float("-inf")
        self.last_trim = float("-inf")
        self.failures = 0
        self.message = ""
        self._observation = None
        self._rebound_runs = 0
        self._check_state = None
        self._check_logged_at = float("-inf")
        self._shutdown = threading.Event()
        self._worker = None

    def _log(self, message):
        self.logs.append(event(message))

    def _report_check(self, state, message, force=False):
        now = time.monotonic()
        if force or state != self._check_state or now - self._check_logged_at >= 60:
            self._log(message)
            self._check_state, self._check_logged_at = state, now

    def get_config(self):
        with self.lock:
            return deepcopy(self.config)

    def _observe_rebound(self, snapshot):
        if self._observation is None:
            return
        started, before = self._observation
        elapsed = time.monotonic() - started
        current = {(p["pid"], p.get("started_at")): p for p in snapshot["processes"] if not p["error"]}
        pairs = [(p, current[(p["pid"], p.get("started_at"))]) for p in before
                 if (p["pid"], p.get("started_at")) in current]
        rebounded = [(old, new) for old, new in pairs if new["working_set"] >= old["working_set"] * .8]
        if elapsed <= 90 and rebounded:
            self._observation = None
            self._rebound_runs += 1
            self.message = f"清理后 {elapsed:.0f} 秒快速回涨（{self._rebound_runs}/3）；建议重启客户端"
            for old, new in rebounded:
                self._log(f"PID {new['pid']}：{self.message}；工作集回到 {new['working_set'] / MB:.1f} MB "
                          f"（清理前 {old['working_set'] / MB:.1f} MB）；私有提交 "
                          f"{old['private'] / MB:.1f} → {new['private'] / MB:.1f} MB；"
                          "收缩工作集未带来持续改善，不缩短冷却反复抽取")
            if self._rebound_runs >= 3:
                self._stop_release()
                self.message = "自动释放已停止：连续 3 轮快速回涨，建议重启客户端"
                self._log(self.message)
        elif len(pairs) != len(before):
            self._observation = None
        elif elapsed > 90:
            self._observation = None
            if pairs and len(pairs) == len(before) and not rebounded:
                self._rebound_runs = 0
                self.message = ""

    def save(self, document, revision):
        with self.lock:
            if self.running or self.cleaning_residual:
                raise ValueError("请先关闭内存助手的自动模式再保存设置")
            self.config = self.store.save(document, revision)
            return deepcopy(self.config)

    def status(self):
        with self.lock:
            if time.monotonic() - self.sampled_at >= 5:
                self.snapshot = native.sample()
                self.sampled_at = time.monotonic()
            return {"running": self.running or self.cleaning_residual, "releasing": self.running,
                    "cleaning_residual": self.cleaning_residual, "message": self.message,
                    "logs": list(self.logs), **deepcopy(self.snapshot)}

    def start(self):
        with self.lock:
            config = self.config["document"]
            releasing = config["use_working_set"] or config["use_available"]
            cleaning = config["clean_residual"]
            if not releasing and not cleaning:
                raise ValueError("请启用至少一个释放条件或自动清理残留进程")
            if self._shutdown.is_set():
                raise ValueError("应用正在退出")
            if self.running or self.cleaning_residual:
                return
            if cleaning and PureWindowsPath(self.game_exe()).name.lower() != "maplestory.exe":
                raise ValueError("请先在守护设置中选择 MapleStory.exe")
            self.running = releasing
            self.cleaning_residual = cleaning
            self.failures = 0
            self.message = ""
            self._observation = None
            self._rebound_runs = 0
            self._check_state = None
            if releasing:
                ws = f"工作集 ≥ {config['working_set_mb']:g} MB" if config["use_working_set"] else "工作集条件关闭"
                available = f"系统可用 < {config['available_gb']:g} GB" if config["use_available"] else "系统可用条件关闭"
                self._log(f"自动释放已启动，独立于守护；每 5 秒检查一次；{ws}；{available}；"
                          f"冷却 {config['cooldown_minutes']:g} 分钟")
            if cleaning:
                self._log(f"残留进程监测已启动，每 5 秒检查，连续确认 {CONFIRM_SECONDS} 秒后清理")
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, daemon=True)
                self._worker.start()

    def _stop_release(self):
        if self.running:
            self._log("自动释放已停止")
        self.running = False

    def stop(self):
        with self.lock:
            self._stop_release()
            if self.cleaning_residual:
                self._log("残留进程监测已停止")
                self.cleaning_residual = False
                self._residual.reset()

    def release(self, force=True):
        with self.lock:
            config = self.config["document"]
            snapshot = native.sample()
            self.snapshot = snapshot
            self.sampled_at = time.monotonic()
            if self.running:
                self._observe_rebound(snapshot)
                if not self.running and not force:
                    return
            available_hit = config["use_available"] and snapshot["available"] < config["available_gb"] * GB
            summary = f"系统可用 {snapshot['available'] / GB:.2f} GB"
            remaining = config["cooldown_minutes"] * 60 - (time.monotonic() - self.last_trim)
            if not force and remaining > 0:
                processes = "；".join(f"PID {p['pid']}：" + (f"读取失败：{p['error']}" if p["error"] else
                    f"工作集 {p['working_set'] / MB:.1f} MB") for p in snapshot["processes"]) or "未找到 MapleStory.exe"
                self._report_check(("cooldown", tuple((p["pid"], p["error"]) for p in snapshot["processes"])),
                                   f"检查：{summary}；{processes}；冷却中，剩余 {remaining:.0f} 秒，本轮不释放")
                return
            candidates, decisions, details = [], [], []
            for process in snapshot["processes"]:
                if process["error"]:
                    reason = f"读取失败：{process['error']}"
                elif process["working_set"] < 1500 * MB:
                    reason = "不足 1500 MB，跳过"
                else:
                    hits = []
                    if available_hit:
                        hits.append(f"系统可用低于 {config['available_gb']:g} GB")
                    if config["use_working_set"] and process["working_set"] >= config["working_set_mb"] * MB:
                        hits.append(f"工作集达到 {config['working_set_mb']:g} MB")
                    reason = "手动强制释放" if force else "、".join(hits) or "未达到启用的触发阈值，待命"
                    if force or hits:
                        candidates.append(process)
                decisions.append((process["pid"], reason))
                details.append(f"PID {process['pid']}：工作集 {process['working_set'] / MB:.1f} MB，{reason}")
            self._report_check(("check", tuple(decisions), available_hit),
                               f"{'手动释放' if force else '检查'}：{summary}；" +
                               ("；".join(details) or "未找到 MapleStory.exe，等待游戏启动"), force)
            succeeded = []
            for process in candidates:
                try:
                    native.trim(process["pid"])
                    succeeded.append(process)
                except (OSError, ValueError) as error:
                    self._log(f"PID {process['pid']}：释放失败：{error}；权限不足时请以管理员运行本项目")
            self.snapshot = native.sample()
            self.sampled_at = time.monotonic()
            for process in succeeded:
                after = next((p for p in self.snapshot["processes"] if p["pid"] == process["pid"] and
                              p.get("started_at") == process.get("started_at")), None)
                if after is None or after["error"]:
                    self._log(f"PID {process['pid']}：收缩调用成功，进程已退出或无法读取释放后工作集")
                else:
                    delta = (process["working_set"] - after["working_set"]) / MB
                    self._log(f"PID {process['pid']}：工作集 {process['working_set'] / MB:.1f} → "
                              f"{after['working_set'] / MB:.1f} MB，观测减少 {delta:.1f} MB；"
                              f"私有提交 {process['private'] / MB:.1f} → {after['private'] / MB:.1f} MB")
            if succeeded and self.running:
                self._observation = (time.monotonic(), succeeded)
            if candidates:
                self._log(f"处理完成：成功 {len(succeeded)}/{len(candidates)} 个；系统可用 "
                          f"{snapshot['available'] / GB:.2f} → {self.snapshot['available'] / GB:.2f} GB；"
                          f"进入冷却 {config['cooldown_minutes']:g} 分钟")
                self.last_trim = time.monotonic()
                if not force:
                    self.failures = self.failures + 1 if (config["use_available"] and
                        self.snapshot["available"] < config["available_gb"] * GB) else 0
                    if self.failures:
                        self._log(f"处理后可用内存仍低于 {config['available_gb']:g} GB，连续无效 {self.failures}/3 次")
                    if self.failures >= 3:
                        self._log("连续 3 次处理后可用内存仍不足，建议重启游戏客户端")
                        self._stop_release()
            elif force:
                self._log("没有可释放的游戏进程（仅处理工作集至少 1500 MB 的 MapleStory.exe）")

    def _run(self):
        while not self._shutdown.is_set():
            with self.lock:
                try:
                    if self.cleaning_residual and self._residual.check(self.game_exe(), self._log):
                        self.sampled_at = float("-inf")
                except Exception as error:
                    self._log(f"残留进程监测已停止：{error}")
                    self.cleaning_residual = False
                    self._residual.reset()
                try:
                    if self.running:
                        self.release(False)
                except Exception as error:
                    self._log(f"内存监控失败：{error}")
                    self._stop_release()
            if self._shutdown.wait(5):
                break

    def close(self):
        self._shutdown.set()
        self.stop()
        if self._worker is not None:
            self._worker.join()
