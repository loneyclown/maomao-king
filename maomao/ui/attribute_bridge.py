"""WebView API for the independent attribute editor."""
from .api import endpoint
from ..familiar.cube import ACTION as CUBE_ACTION


class AttributeBridge:
    def __init__(self, service, automation, open_actions):
        self._service = service
        self._open_actions = open_actions
        self._automation = automation
        self._window = None
        self._closing = False
        self._fullscreen = False

    @endpoint
    def load(self):
        return self._service.load()

    @endpoint
    def save(self, document, revision):
        with self._automation.lock:
            self._automation.require_idle()
            self._automation.validate_sources(attributes=document)
            return self._service.save(document, revision)

    def open_actions(self):
        return self._open_actions()

    @endpoint
    def scripts(self):
        return dict(self._automation.load(),actions=[dict(CUBE_ACTION)]+[{k:a[k] for k in ("id","name","kind")} for a in self._automation.actions.load()["document"]["actions"]])

    @endpoint
    def save_scripts(self,document,revision):
        return self._automation.save(document,revision)

    @endpoint
    def start_script(self,ident):
        self._automation.start_script(ident)

    @endpoint
    def resume_cube(self):
        self._automation.resume_cube()

    @endpoint
    def stop_script(self):
        self._automation.stop()

    @endpoint
    def script_status(self):
        return self._automation.status()

    @endpoint
    def fields(self, text, regex_mode):
        return self._service.fields(text, regex_mode)

    @endpoint
    def capture(self, game_exe, delayed):
        return self._service.capture(game_exe, delayed)

    @endpoint
    def recognize(self, token, region):
        return self._service.recognize(token, region)

    @endpoint
    def evaluate(self, document, preset, rows):
        return self._service.evaluate(document, preset, rows)

    @endpoint
    def pick_exe(self):
        import webview
        paths = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                                file_types=("Windows 程序 (*.exe)",))
        return paths[0] if paths else None

    @endpoint
    def fullscreen(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("全屏状态无效")
        if enabled != self._fullscreen:
            self._window.toggle_fullscreen()
            self._fullscreen = enabled

    @endpoint
    def close(self):
        if self._fullscreen:
            raise ValueError("请先退出全屏框选")
        self._window.hide()

    def _on_closing(self):
        if self._closing:
            return
        if not self._fullscreen:
            self._window.hide()
        return False
