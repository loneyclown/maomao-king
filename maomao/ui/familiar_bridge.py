"""Familiar loop settings and single-point crosshair calibration."""
from .api import endpoint
from ..familiar.script import validate


class FamiliarBridge:
    def __init__(self, host, automation):
        self._host, self._automation = host, automation
        self._window = None
        self._fullscreen = False

    @endpoint
    def load(self):
        return self._automation.familiar.store.read()

    @endpoint
    def save(self, document, revision):
        with self._automation.lock:
            self._automation.require_idle()
            return self._automation.familiar.store.save(validate(document), revision)

    @endpoint
    def capture(self, delayed):
        with self._automation.lock:
            self._automation.require_idle()
            exe = self._host._guard.get_config()['config']['game_exe']
            result = self._host._actions.capture(exe, delayed)
            if not result['ok']:
                raise ValueError(result['error'])
            return dict(result['data'], game_exe=exe)

    @endpoint
    def run(self):
        self._host.run_familiar()

    @endpoint
    def stop(self):
        self._automation.stop()

    @endpoint
    def status(self):
        return self._automation.status()

    @endpoint
    def reading_status(self):
        return self._host._familiar.status()

    @endpoint
    def start_reading(self):
        self._host._familiar.start()

    @endpoint
    def stop_reading(self):
        self._host._familiar.stop()

    @endpoint
    def close(self):
        if self._fullscreen:
            raise ValueError('请先退出截图校准')
        self._window.hide()

    @endpoint
    def fullscreen(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('全屏状态无效')
        if enabled != self._fullscreen:
            self._window.toggle_fullscreen()
            self._fullscreen = enabled

    def _on_closing(self):
        if not self._host._closing:
            if not self._fullscreen:
                self._window.hide()
            return False
