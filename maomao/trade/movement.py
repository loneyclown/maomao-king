"""识别循环中的持续方向键，独立检查失焦与停止，保证退出时松键。"""
import threading
import time



class HeldMovement:
    def __init__(self, desktop):
        self.d = desktop
        self.keys, self.context, self.error = [], None, None
        self.until = None
        self.interrupted = False
        self.lock = threading.RLock()
        self.done = threading.Event()

    def __enter__(self):
        self.watcher = threading.Thread(target=self._watch, daemon=True)
        self.watcher.start()
        return self

    def stop(self):
        with self.lock:
            keys, self.keys = self.keys, []
            self.until = None
            error = None
            for key in reversed(keys):
                try:
                    self.d.keyboard.send(key, released=True)
                except Exception as exc:
                    error = error or exc
            if error:
                raise error

    def set(self, keys, context, *, until=None):
        if len(set(keys)) != len(keys) or any(k not in ("up", "down", "left", "right") for k in keys):
            raise ValueError("持续移动只允许不重复的方向键")
        with self.lock:
            if self.error:
                raise self.error
            if until is not None and time.monotonic() >= until:
                self.stop()
                return False
            self.d.gui.failSafeCheck()
            if self.interrupted:
                self.interrupted = False
                self.stop()
                if not self.d.foreground():
                    self.d.ensure_active()
                return False
            if not self.d.input_ready(context):
                self.stop()
                if not self.d.foreground():
                    self.d.ensure_active()
                return False
            if keys != self.keys or context != self.context:
                self.stop()
                self.context = context
                try:
                    for key in keys:
                        if not self.d.input_ready(context):
                            self.stop()
                            return False
                        self.keys.append(key)
                        self.d.keyboard.send(key)
                except BaseException:
                    self.stop()
                    raise
            self.until = until
            return True

    def _watch(self):
        while not self.done.wait(.02):
            with self.lock:
                try:
                    if self.keys:
                        if self.until is not None and time.monotonic() >= self.until:
                            self.stop()
                            continue
                        self.d.gui.failSafeCheck()
                        if not self.d.input_ready(self.context):
                            self.interrupted = True
                            self.stop()
                except Exception as exc:
                    self.error = exc
                    try:
                        self.stop()
                    except Exception:
                        pass
                    return

    def __exit__(self, exc_type, exc, traceback):
        self.done.set()
        try:
            self.stop()
        finally:
            self.watcher.join()
        if self.error and exc_type is None:
            raise self.error
