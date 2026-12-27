"""Replay fixed steps or an ordered raw stream with foreground protection."""
import ctypes
from ctypes import wintypes
import time

from ..windows.keyboard import Input, InputData, KeyboardInput, WindowsKeyboard
from ..windows.desktop import Cancelled, Changed
from .model import validate_action

EXTENDED = {33,34,35,36,37,38,39,40,44,45,46,91,92,93,111,144,163,165}
MOUSE_FLAGS = {"left":(2,4,0),"right":(8,16,0),"middle":(32,64,0),
               "x1":(128,256,1),"x2":(128,256,2)}


class MouseInput(ctypes.Structure):
    _fields_=[("dx",wintypes.LONG),("dy",wintypes.LONG),("data",wintypes.DWORD),
              ("flags",wintypes.DWORD),("time",wintypes.DWORD),("extra",ctypes.c_size_t)]


def geometry(desktop):
    left,top,right,bottom=desktop.bounds()
    api=ctypes.WinDLL("user32")
    api.GetDpiForWindow.argtypes=(wintypes.HWND,)
    api.GetDpiForWindow.restype=wintypes.UINT
    dpi=api.GetDpiForWindow(desktop.window.handle)
    if not dpi:
        raise RuntimeError("无法确认游戏窗口 DPI")
    return dict(width=right-left,height=bottom-top,dpi=dpi)


class NativeInput:
    def __init__(self):
        self.keyboard=WindowsKeyboard()
        self.api=self.keyboard.api
        self.user=ctypes.WinDLL("user32",use_last_error=True)
        self.user.SetCursorPos.argtypes=(ctypes.c_int,ctypes.c_int)
        self.user.SetCursorPos.restype=wintypes.BOOL

    def send(self,event):
        if self.api.SendInput(1,ctypes.byref(event),ctypes.sizeof(event))!=1:
            raise RuntimeError("Windows 未接受模拟输入，请检查游戏与助手的权限")

    def key(self,vk,down,scan=0,extended=False):
        if not scan and vk not in (19,44):
            scan=self.api.MapVirtualKeyW(vk,4)
            extended=extended or vk in EXTENDED or bool(scan & 0xff00)
            scan &= 0xff
        flags=(0 if down else 2) | (1 if extended else 0) | (8 if scan else 0)
        self.send(Input(type=1,data=InputData(keyboard=KeyboardInput(vk=0 if scan else vk,scan=scan,flags=flags))))

    def move(self,x,y):
        if not self.user.SetCursorPos(x,y):
            raise OSError("无法移动鼠标")

    def mouse(self,button,down):
        flags_up=MOUSE_FLAGS[button]
        self.mouse_flags(flags_up[0 if down else 1],flags_up[2])

    def mouse_flags(self,flags,data=0):
        mouse=MouseInput(data=data & 0xffffffff,flags=flags)
        event=Input(type=0)
        ctypes.memmove(ctypes.addressof(event.data),ctypes.byref(mouse),ctypes.sizeof(mouse))
        self.send(event)

    def text_unit(self,unit,down):
        self.send(Input(type=1,data=InputData(keyboard=KeyboardInput(scan=unit,flags=4 | (0 if down else 2)))))


class Executor:
    def __init__(self,desktop,stop,native=None,expected=None,clock=time.monotonic):
        self.desktop,self.stop,self.native=desktop,stop,native or NativeInput()
        self.expected,self.clock=expected,clock
        self.held=[]
        self.frame=None
        self.allow_window_resize=False

    def check(self):
        if self.stop.is_set():
            raise Cancelled()
        if self.allow_window_resize:
            self.desktop.check(self.frame,allow_resize=True)
        else:
            self.desktop.check(self.frame)

    def client_bounds(self):
        """Fresh window metadata only; no screenshot during field transitions."""
        self.check()
        return self.desktop.bounds()

    def wait(self,seconds):
        until=self.clock()+max(0,seconds)
        while True:
            self.check()
            remaining=until-self.clock()
            if remaining<=0:
                return
            if self.stop.wait(min(.01,remaining)):
                raise Cancelled()

    def key(self,vk,down,scan=0,extended=False):
        ident=("key",vk,scan,extended)
        self.native.key(vk,down,scan,extended)
        if down and ident not in self.held:
            self.held.append(ident)
        elif not down and ident in self.held:
            self.held.remove(ident)

    def button(self,name,down):
        ident=("button",name)
        self.native.mouse(name,down)
        if down and ident not in self.held:
            self.held.append(ident)
        elif not down and ident in self.held:
            self.held.remove(ident)

    def release_all(self):
        errors=[]
        for item in reversed(self.held):
            try:
                if item[0]=="key":
                    self.native.key(item[1],False,item[2],item[3])
                else:
                    self.native.mouse(item[1],False)
            except (RuntimeError,OSError) as error:
                errors.append(error)
        self.held.clear()
        if errors:
            raise RuntimeError("未能释放全部输入，请检查游戏窗口") from errors[0]

    def move(self,step):
        self.check()
        self.native.move(self.frame.bounds[0]+step["x"],self.frame.bounds[1]+step["y"])

    def play(self,action,progress=lambda *_:None):
        validate_action(action)
        self.frame=self.desktop.frame()
        self.desktop.check(self.frame)
        if self.expected is not None and self.frame.identity!=self.expected:
            raise Changed("游戏窗口已更换，停止旧动作")
        self.expected=self.frame.identity
        if any(s["kind"] in ("move","click","double","right","button","wheel") for s in action["steps"]):
            if action.get("baseline")!=geometry(self.desktop):
                raise ValueError("动作基准与当前客户区尺寸或 DPI 不同，请重新选点或录制")
        try:
            started=self.clock()
            for index,step in enumerate(action["steps"]):
                progress(index+1,len(action["steps"]))
                if action["kind"]=="recorded":
                    self.wait(max(0,started+step["at_ms"]/1000-self.clock()))
                    self.raw(step)
                else:
                    self.wait(step.get("delay_ms",0)/1000)
                    self.fixed(step)
        finally:
            self.release_all()

    def raw(self,step):
        self.check()
        kind=step["kind"]
        if kind=="key":
            self.key(step["vk"],step["down"],step.get("scan",0),step.get("extended",False))
        else:
            self.move(step)
            if kind=="button":
                self.button(step["button"],step["down"])
            elif kind=="wheel":
                self.native.mouse_flags(0x1000 if step.get("horizontal") else 0x800,step["delta"])

    def fixed(self,step):
        kind=step["kind"]
        if kind=="keys":
            for vk in step["keys"]:
                self.check()
                self.key(vk,True)
            try:
                self.wait(step.get("hold_ms",50)/1000)
            finally:
                self.release_all()
        elif kind in ("click","right","double","move"):
            self.move(step)
            if kind=="move":
                return
            for index in range(2 if kind=="double" else 1):
                if index:
                    self.wait(step.get("gap_ms",80)/1000)
                self.check()
                button="right" if kind=="right" else "left"
                self.button(button,True)
                try:
                    self.wait(step.get("hold_ms",35)/1000)
                finally:
                    self.button(button,False)
        elif kind=="text":
            encoded=step["text"].encode("utf-16-le")
            for index in range(0,len(encoded),2):
                self.check()
                unit=int.from_bytes(encoded[index:index+2],"little")
                try:
                    self.native.text_unit(unit,True)
                finally:
                    self.native.text_unit(unit,False)
                self.wait(.01)
