"""Capture raw foreground keyboard and mouse events through the installed Win32 hooks."""
from copy import deepcopy
import ctypes
import threading
import time

from ..windows.control import TaskStop
from ..windows.desktop import Cancelled, Desktop
from .native import geometry


class RecordingBuffer:
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.started=clock()
        self.events=[]
        self.held={}
        self.last_move=-1
        self.last_position=(0,0)
        self.finishing=False

    def append(self,event):
        now=max(0,round((self.clock()-self.started)*1000))
        if not self.finishing and (len(self.events)>=99000 or now>1800000):
            raise ValueError("已达到 30 分钟或 100000 事件的录制上限")
        # shortcut: sample pointer motion at up to 125 Hz; increase for precision drawing.
        if event["kind"]=="move" and now-self.last_move<8:
            return
        if event["kind"]=="move":
            self.last_move=now
        if event["kind"] in ("move","button","wheel"):
            self.last_position=(event["x"],event["y"])
        if event["kind"]=="key":
            ident=("key",event["vk"],event.get("scan",0),event.get("extended",False))
        elif event["kind"]=="button":
            ident=("button",event["button"])
        else:
            ident=None
        if ident:
            if event["down"]:
                self.held[ident]=dict(event)
            elif ident in self.held:
                self.held.pop(ident)
            else:
                return
        self.events.append(dict(event,at_ms=min(1800000,now)))

    def finish(self):
        self.finishing=True
        for event in reversed(list(self.held.values())):
            event=dict(event,down=False)
            if event["kind"]=="button":
                event["x"],event["y"]=self.last_position
            self.append(event)
        return self.events


def record(desktop,stop,buffer):
    from pywinauto.win32_hooks import Hook
    from pywinauto.win32structures import KBDLLHOOKSTRUCT, MSLLHOOKSTRUCT
    user=ctypes.windll.user32
    user.GetForegroundWindow.restype=ctypes.wintypes.HWND
    user.CallNextHookEx.restype=ctypes.c_ssize_t
    error=[]
    bounds=desktop.bounds()
    identity=desktop.identity
    size=geometry(desktop)
    buttons={0x201:("left",True),0x202:("left",False),
             0x204:("right",True),0x205:("right",False),
             0x207:("middle",True),0x208:("middle",False),
             0x20b:("x",True),0x20c:("x",False)}

    class StreamHook(Hook):
        def feed(self,event):
            if user.GetForegroundWindow()!=identity[0]:
                raise ValueError("录制窗口失去焦点，已保留此前的录制")
            buffer.append(event)

        def _keyboard_ll_hdl(self,code,message,data):
            result=user.CallNextHookEx(self.keyboard_id,code,message,data)
            if code<0:
                return result
            item=KBDLLHOOKSTRUCT.from_address(data)
            if item.flags & 0x10:
                return result
            if item.vkCode==119:
                stop.event.set()
                return 1
            if item.vkCode==121 and user.GetAsyncKeyState(17)&0x8000 and user.GetAsyncKeyState(18)&0x8000:
                return result
            if message in (0x100,0x101,0x104,0x105):
                try:
                    self.feed(dict(kind="key",vk=int(item.vkCode),scan=int(item.scanCode),
                                   extended=bool(item.flags & 1),down=message in (0x100,0x104)))
                except Exception as exc:
                    error.append(str(exc))
                    stop.event.set()
            return result

        def _mouse_ll_hdl(self,code,message,data):
            result=user.CallNextHookEx(self.mouse_id,code,message,data)
            if code<0:
                return result
            item=MSLLHOOKSTRUCT.from_address(data)
            if item.flags & 1:
                return result
            x,y=item.pt.x-bounds[0],item.pt.y-bounds[1]
            inside=0<=x<size["width"] and 0<=y<size["height"]
            if not inside:
                if message!=0x200 or any(k[0]=="button" for k in buffer.held):
                    error.append("鼠标动作移出客户区，已结束录制")
                    stop.event.set()
                return result
            event=dict(x=x,y=y)
            if message==0x200:
                event["kind"]="move"
            elif message in buttons:
                button,down=buttons[message]
                if button=="x":
                    button="x1" if (item.mouseData>>16)==1 else "x2"
                event.update(kind="button",button=button,down=down)
            elif message in (0x20a,0x20e):
                delta=ctypes.c_short(item.mouseData>>16).value
                event.update(kind="wheel",delta=delta,horizontal=message==0x20e)
            else:
                return result
            try:
                self.feed(event)
            except Exception as exc:
                error.append(str(exc))
                stop.event.set()
            return result

        def listen(self):
            if not self.keyboard_id or not self.mouse_id:
                raise RuntimeError("无法安装 Windows 录制钩子")
            try:
                while not stop.is_set():
                    if (not desktop.valid() or desktop.identity!=identity or desktop.bounds()!=bounds
                            or not desktop.foreground() or geometry(desktop)!=size):
                        raise ValueError("录制期间窗口、尺寸或焦点改变，已结束录制")
                    self._process_win_msgs()
                    time.sleep(.01)
            finally:
                self.stop()

    hook=StreamHook()
    try:
        hook.hook(keyboard=True,mouse=True)
    finally:
        hook.stop()
    if error:
        raise ValueError(error[0])


class Recorder:
    def __init__(self,gate):
        self.gate=gate
        self.lock=threading.RLock()
        self.stop=threading.Event()
        self.worker=None
        self.state="idle"
        self.message=""
        self.buffer=None
        self.baseline=None
        self.events=[]
        self.on_done=lambda:None

    def begin(self,game_exe):
        with self.lock:
            if self.worker is not None and self.worker.is_alive():
                raise ValueError("请先结束当前录制")
            if self.gate.recovering.is_set():
                raise ValueError("守护正在恢复登录，请稍后录制")
            self.stop.clear()
            self.events=[]
            self.state="countdown"
            self.message="切到游戏后 3 秒开始，F8 结束"
            epoch=self.gate.epoch
            self.worker=threading.Thread(target=self._run,args=(game_exe,epoch))
            self.worker.start()

    def _run(self,game_exe,epoch):
        import pythoncom
        pythoncom.CoInitialize()
        buffer=None
        try:
            task_stop=TaskStop(self.stop,self.gate,epoch)
            with self.gate.lock:
                desktop=Desktop(game_exe,task_stop)
                desktop.activate()
                if task_stop.wait(3):
                    return
                user=ctypes.windll.user32
                until=time.monotonic()+10
                while any(user.GetAsyncKeyState(key)&0x8000 for key in range(1,255) if key!=119):
                    if task_stop.wait(.02):
                        return
                    if time.monotonic()>until:
                        raise ValueError("请松开全部键鼠后再开始录制")
                self.baseline=geometry(desktop)
                buffer=RecordingBuffer()
                with self.lock:
                    self.buffer=buffer
                    self.state="recording"
                    self.message="正在录制完整键鼠事件，F8 结束"
                record(desktop,task_stop,buffer)
        except Cancelled:
            pass
        except Exception as error:
            with self.lock:
                self.message=str(error)
        finally:
            with self.lock:
                self.events=buffer.finish() if buffer is not None else []
                self.state="done"
                if self.events and self.message=="正在录制完整键鼠事件，F8 结束":
                    self.message="录制结束，保存后可回放"
                if not self.events and not self.message:
                    self.message="没有录制到事件"
            pythoncom.CoUninitialize()
            if not self.gate.recovering.is_set():
                self.on_done()

    def finish(self):
        self.stop.set()

    def snapshot(self):
        with self.lock:
            return {"state":self.state,"message":self.message,
                    "count":len(self.buffer.events) if self.state=="recording" and self.buffer else len(self.events),
                    "events":deepcopy(self.events) if self.state=="done" else [],
                    "baseline":self.baseline}

    def join(self):
        self.stop.set()
        if self.worker is not None:
            self.worker.join()
