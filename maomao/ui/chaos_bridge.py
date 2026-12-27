"""Chaos settings bound to the shared automation worker."""
from .api import endpoint


class ChaosBridge:
    def __init__(self, host, automation):
        self._host, self._automation = host, automation
        self._window = None

    @endpoint
    def load(self):
        return self._automation.chaos.store.read()

    @endpoint
    def save(self, document, revision):
        with self._automation.lock:
            self._automation.require_idle()
            return self._automation.chaos.store.save(document, revision)

    @endpoint
    def run(self):
        self._host.run_chaos()

    @endpoint
    def run_legacy(self):
        self._host.run_chaos(False)

    @endpoint
    def stop(self):
        self._automation.stop()

    @endpoint
    def status(self):
        return self._automation.status()

    def _on_closing(self):
        if not self._host._closing:
            self._window.hide()
            return False
