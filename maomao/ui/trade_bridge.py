"""Native configuration window for trade profiles."""
from .api import endpoint
from ..trade.circuit import BUILTIN_ID


class TradeBridge:
    def __init__(self,service,automation):
        self._service,self._automation=service,automation
        self._window=None;self._closing=False;self._fullscreen=False
    @endpoint
    def load(self):return dict(self._service.load(),presets=self._service.presets())
    @endpoint
    def save(self,document,revision):
        with self._automation.lock:
            self._automation.require_idle()
            ids={"trade/"+BUILTIN_ID}|{"trade/"+p["id"] for p in document["profiles"]}
            for step in self._automation.load()["document"]["recovery"]["steps"]:
                if step["kind"]=="script" and step["id"].startswith("trade/") and step["id"] not in ids:
                    raise ValueError("跑商方案已被登入后恢复使用，请先移除恢复步骤")
            return self._service.save(document,revision)
    @endpoint
    def capture(self,game_exe,delayed):
        with self._automation.lock:
            self._automation.require_idle()
            return self._service.capture(game_exe,delayed)
    @endpoint
    def test_region(self,profile,token,key,region,mode,text):
        with self._automation.lock:
            self._automation.require_idle()
            return self._service.test_region(profile,token,key,region,mode,text)
    @endpoint
    def calibrate(self,profile,token,key,region,mode,text):
        with self._automation.lock:
            self._automation.require_idle()
            return self._service.calibrate(profile,token,key,region,mode,text)
    @endpoint
    def pick_exe(self):
        import webview
        paths=self._window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,file_types=("Windows 程序 (*.exe)",))
        return paths[0]if paths else None
    @endpoint
    def fullscreen(self,enabled):
        if type(enabled)is not bool:raise ValueError("全屏状态无效")
        if enabled!=self._fullscreen:self._window.toggle_fullscreen();self._fullscreen=enabled
    @endpoint
    def close(self):
        if self._fullscreen:raise ValueError("请先退出框选")
        self._window.hide()
    def _on_closing(self):
        if self._closing:return
        if not self._fullscreen:self._window.hide()
        return False
