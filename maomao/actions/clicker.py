"""Optional F6 autoclicker; send buttons only, never pointer movement."""
import logging
import threading
import time

from .native import NativeInput
from ..windows.control import TaskStop


class Clicker:
    def __init__(self, gate):
        self.gate = gate
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.worker = None
        self.enabled = False
        self.message = "已关闭"

    def configure(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("连点开关必须是布尔值")
        with self.lock:
            self.enabled = enabled
            if not enabled:
                self.stop.set()
            self.message = "F6 启动／停止，左键 100 次/秒" if enabled else "已关闭"

    def status(self):
        with self.lock:
            return dict(enabled=self.enabled, active=self.worker is not None and self.worker.is_alive(),
                        message=self.message)

    def toggle(self):
        with self.lock:
            if not self.enabled:
                return
            if self.worker is not None and self.worker.is_alive():
                self.stop.set()
                return
            self.stop.clear()
            self.worker = threading.Thread(target=self._run, args=(self.gate.epoch,), daemon=True)
            self.worker.start()

    def _run(self, epoch):
        if not self.gate.lock.acquire(blocking=False):
            with self.lock:
                self.message = "其他任务正在使用键鼠，请结束后再按 F6"
            return
        try:
            stop = TaskStop(self.stop, self.gate, epoch)
            native = NativeInput()
            deadline = time.monotonic()
            while not stop.is_set() and not self.gate.recovering.is_set():
                try:
                    native.mouse("left", True)
                finally:
                    native.mouse("left", False)
                deadline = max(deadline + .01, time.monotonic() - .01)
                # Event.wait uses the coarse Windows timer; sleep uses Python's high-resolution timer.
                while not stop.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    time.sleep(min(.005, remaining))
        except Exception as error:
            logging.exception("鼠标连点停止")
            with self.lock:
                self.message = str(error)
        finally:
            self.gate.lock.release()

    def close(self):
        self.configure(False)
        if self.worker is not None:
            self.worker.join()
