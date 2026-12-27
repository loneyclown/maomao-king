"""Action editor, recording controls and post-login plans."""
from .api import endpoint


class ActionBridge:
    def __init__(self,service,automation):
        self._service,self._automation=service,automation
        self._window=None
        self._closing=False
        self._fullscreen=False
        service.recorder.on_done=self._record_done

    def _record_done(self):
        if not self._closing and self._window is not None:
            self._window.show()

    @endpoint
    def load(self):
        return self._service.load()

    @endpoint
    def save(self,document,revision):
        with self._automation.lock:
            self._automation.require_idle()
            self._automation.validate_sources(actions=document)
            return self._service.save(document,revision)

    @endpoint
    def run(self,ident):
        self._automation.run_action(ident)

    @endpoint
    def stop(self):
        self._automation.stop()
        self._service.recorder.finish()

    @endpoint
    def status(self):
        return self._automation.status()

    @endpoint
    def record(self,game_exe):
        with self._automation.lock:
            self._automation.require_idle()
            self._window.hide()
            try:
                self._service.recorder.begin(game_exe)
            except Exception:
                self._window.show()
                raise

    @endpoint
    def recording(self):
        return self._service.recorder.snapshot()

    @endpoint
    def finish_recording(self):
        self._service.recorder.finish()

    @endpoint
    def plan(self):
        loaded=self._automation.load()
        choices=loaded["document"]["scripts"]+[
            dict(id="trade/"+p["id"],name="跑商 · "+p["name"])for p in self._automation.trade.catalog()]
        return dict(loaded,script_choices=choices)

    @endpoint
    def save_plan(self,document,revision):
        return self._automation.save(document,revision)

    @endpoint
    def pick_exe(self):
        import webview
        paths=self._window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,
                                              file_types=("Windows 程序 (*.exe)",))
        return paths[0] if paths else None

    @endpoint
    def capture(self,game_exe,delayed):
        self._automation.require_idle()
        result=self._automation.attributes.capture(game_exe,delayed)
        # The action baseline must retain the actual client DPI as well as its size.
        from ..windows.desktop import Desktop
        from ..actions.native import geometry
        import threading
        import pythoncom
        pythoncom.CoInitialize()
        try:
            desktop=Desktop(game_exe,threading.Event())
            if not desktop.bind():
                raise ValueError("游戏窗口已退出")
            size=geometry(desktop)
            if [size["width"],size["height"]]!=result["size"]:
                raise ValueError("截图后窗口尺寸已变化，请重新截图")
            return dict(result,baseline=size)
        finally:
            pythoncom.CoUninitialize()

    @endpoint
    def fullscreen(self,enabled):
        if type(enabled) is not bool:
            raise ValueError("全屏状态无效")
        if enabled!=self._fullscreen:
            self._window.toggle_fullscreen()
            self._fullscreen=enabled

    @endpoint
    def close(self):
        if self._fullscreen:
            raise ValueError("请先退出选点")
        self._window.hide()

    def _on_closing(self):
        if self._closing:
            return
        if not self._fullscreen:
            self._window.hide()
        return False
