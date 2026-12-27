"""Coordinate guard recovery and a single stream of real input."""
from contextlib import contextmanager
import threading


DESKTOP_MUTEX = "Local\\MaoMaoKing.Guard"


class Interrupted(RuntimeError):
    pass


class InputGate:
    def __init__(self):
        self.lock = threading.RLock()
        self.epoch = 0
        self.recovering = threading.Event()

    @contextmanager
    def recovery(self):
        self.epoch += 1
        self.recovering.set()
        try:
            with self.lock:
                yield
        finally:
            self.recovering.clear()


class TaskStop:
    def __init__(self, event, gate, epoch):
        self.event, self.gate, self.epoch = event, gate, epoch

    def is_set(self):
        if self.event.is_set():
            return True
        if self.gate.epoch != self.epoch:
            raise Interrupted("守护已接管游戏，等待重登")
        return False

    def wait(self, seconds):
        import time
        deadline = time.monotonic() + max(0, seconds)
        while True:
            if self.is_set():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self.event.wait(min(.02, remaining))
