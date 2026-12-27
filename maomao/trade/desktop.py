"""Legacy trade operations on the application's shared protected input stream."""
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import threading
import time
from PIL import Image
from ..actions.native import Executor
from ..windows.desktop import Changed
from ..windows.capture import is_dark
from ..windows.keyboard import virtual_key
from .movement import HeldMovement
from .countdown import parse_countdown, read_countdown


class CountdownUnreadable(RuntimeError):
    pass


class TradeComplete(Exception):
    pass


class TradeDesktop:
    def __init__(self,desktop,stop,profile,ocr,report,completed,executor=None,diagnostics=None):
        self.base,self.stop,self.profile,self.ocr=desktop,stop,profile,ocr
        self.report,self.completed_trip=report,completed
        self.executor=executor or Executor(desktop,stop,expected=desktop.identity)
        self.gui,self.keyboard=desktop.gui,self.executor.native.keyboard
        self.movements=[]
        self.last=None
        self.last_seconds=None
        self.transition_deadline=None
        self.transition_resumed=False
        self.diagnostics=diagnostics
    def save_failure(self,image,details):
        self.release_all()
        if self.diagnostics is None:return "未配置诊断保存目录"
        directory=Path(self.diagnostics)
        try:
            directory.mkdir(parents=True,exist_ok=True)
            Image.fromarray(image).save(directory/"last-offer.png")
            record=dict(details,time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),profile=self.profile["name"],
                        image="last-offer.png",size=[image.shape[1],image.shape[0]])
            (directory/"last-offer.json").write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf-8")
        except (OSError,ValueError,TypeError) as error:return "诊断保存失败："+str(error)
        return "诊断已保存至 "+str(directory)
    def checkpoint(self):
        self.base.checkpoint()
    def ensure_active(self):
        self.base.activate()
    def foreground(self):
        return self.base.foreground()
    def bounds(self):
        return self.base.bounds()
    def pause(self,seconds):
        self.executor.wait(seconds)
    def _frame(self):
        frame=self.base.frame(allow_dark=True)if self.transition_deadline is not None else self.base.frame()
        if self.executor.expected is not None and frame.identity!=self.executor.expected:
            raise Changed("跑商游戏窗口已更换")
        self.base.check(frame)
        self.executor.expected=frame.identity
        self.last=self.executor.frame=frame
        return frame.image.resize((1920,1080))
    def read_time(self,image):
        self.last_seconds=None
        region=self.profile["end"]["region"]
        x,y,w,h=region
        try:reading=read_countdown(image.crop((x,y,x+w,y+h)),self.ocr,self.profile["confidence"])
        except ValueError as error:raise CountdownUnreadable("跑商倒计时无法确认，已停止输入："+str(error))from error
        seconds=reading["seconds"]
        self.last_seconds=seconds
        return seconds
    @contextmanager
    def map_transition(self,timeout=45):
        previous=self.transition_deadline
        self.transition_deadline=time.monotonic()+timeout
        try:yield
        finally:self.transition_deadline=previous
    def capture_frame(self):
        below=0
        while True:
            image=self._frame()
            reason=None
            if is_dark(image):
                reason="过图黑屏，已松键，等待画面及倒计时恢复"
            elif self.profile["end"]["mode"]=="countdown":
                try:seconds=self.read_time(image)
                except RuntimeError as error:
                    if self.transition_deadline is None or not isinstance(error,CountdownUnreadable):
                        self.release_all()
                        raise
                    reason="过图期间倒计时暂不可读，已松键等待恢复"
                else:
                    if seconds<=self.profile["end"]["seconds"]:
                        if below==0:self.release_all()
                        below+=1
                        if below>=2:raise TradeComplete("倒计时已达到设定值，跑商结束")
                        self.base.pause(.15)
                        continue
            if reason is not None:
                self.last_seconds=None
                self.release_all();below=0
                if self.transition_deadline is None:raise RuntimeError(reason+"；当前不在过图阶段，已停止")
                if time.monotonic()>=self.transition_deadline:raise TimeoutError("过图等待超时，画面或倒计时未恢复，已停止输入")
                self.transition_resumed=True
                self.report(task="跑商 · "+reason)
                self.base.pause(.15)
                continue
            return dict(image=image,context=(self.last.identity,self.last.bounds),native_size=self.last.image.size)
    def input_ready(self,context):
        if self.last is None or context!=(self.last.identity,self.last.bounds):return False
        try:self.base.check(self.last)
        except Changed:return False
        return True
    def pulse(self,keys,seconds,context):
        if not self.input_ready(context):return False
        try:
            for key in keys:
                self.executor.check();self.executor.key(virtual_key(key),True)
            self.executor.wait(seconds)
        finally:self.executor.release_all()
        return True
    def move_checked(self,x,y,context):
        if not self.input_ready(context):return False
        if not 0<=x<1920 or not 0<=y<1080:raise ValueError("跑商点击位置越界")
        left,top,right,bottom=self.last.bounds
        px,py=round(left+x*(right-left)/1920),round(top+y*(bottom-top)/1080)
        width,height=self.gui.size()
        if not 0<=px<width or not 0<=py<height:raise Changed("跑商点击位置超出屏幕，请把游戏窗口移回屏幕内")
        self.executor.native.move(px,py)
        return True
    def click_checked(self,x,y,context):
        if not self.move_checked(x,y,context):return False
        try:
            # Let the game consume mouse movement before pressing, and the click before moving away.
            self.executor.wait(.12)
            self.executor.check();self.executor.button("left",True);self.executor.wait(.08)
        finally:self.executor.release_all()
        self.executor.wait(.15)
        return True
    @contextmanager
    def hold_scroll(self,x,y,context,timeout=8):
        if not self.move_checked(x,y,context):raise Changed("按住滚动槽前窗口状态已变化")
        self.executor.wait(.12)
        done=threading.Event()
        errors=[]
        lock=threading.RLock()
        deadline=time.monotonic()+timeout
        def release():
            with lock:self.executor.release_all()
        def watch():
            while not done.wait(.02):
                try:
                    if time.monotonic()>=deadline:raise TimeoutError("按住滚动槽超时，已松开鼠标")
                    if not self.input_ready(context):raise Changed("按住滚动槽期间窗口状态已变化")
                except Exception as error:
                    errors.append(error)
                    try:release()
                    except Exception as cleanup:errors.append(cleanup)
                    return
        watcher=threading.Thread(target=watch,daemon=True)
        started=False
        try:
            self.executor.check();self.executor.button("left",True)
            watcher.start();started=True
            yield
            if errors:raise errors[0]
        finally:
            done.set()
            if started:watcher.join()
            release()

    @contextmanager
    def movement(self):
        move=HeldMovement(self)
        self.movements.append(move)
        try:
            with move:yield move
        finally:self.movements.remove(move)
    def release_all(self):
        try:
            for move in self.movements:move.stop()
        finally:self.executor.release_all()
