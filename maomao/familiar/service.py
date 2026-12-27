"""Poll familiar results independently of the guard and dashboard."""
from copy import deepcopy
import logging
from pathlib import Path
import threading

from ..chat.native import GameUnavailable, SnapshotChanged
from ..windows.desktop import Cancelled
from .native import FamiliarReader
from ..event_log import event


class FamiliarService:
    def __init__(self, game_exe):
        self.game_exe = game_exe
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._worker = None
        self._closed = False
        self._message, self._result = '怪怪读取未启动', None
        self._logs = [event(self._message)]

    def status(self):
        with self.lock:
            return dict(active=bool(self._worker and self._worker.is_alive()),
                        message=self._message, result=deepcopy(self._result), logs=self._logs[:])

    def _publish(self, message, result=None):
        with self.lock:
            if message != self._message:
                self._logs = [*self._logs[-99:],event(message)]
            self._message, self._result = message, result

    def start(self):
        with self.lock:
            if self._closed:
                raise ValueError('怪怪模块已关闭')
            if self._worker and self._worker.is_alive():
                return
            path = self.game_exe()
            if not isinstance(path, str) or not Path(path).is_file():
                raise ValueError('请先在守护设置中选择游戏 EXE')
            self._stop.clear()
            self._publish('正在读取怪怪卡包窗口…')
            self._worker = threading.Thread(target=self._run, args=(path,), name='familiar-reader')
            self._worker.start()

    def stop(self):
        self._stop.set()
        self._publish('怪怪读取已停止')

    def close(self):
        with self.lock:
            self._closed = True
            self.stop()
            worker = self._worker
        if worker:
            worker.join()

    def _run(self, path):
        reader = None
        try:
            while not self._stop.is_set():
                try:
                    if reader is None:
                        reader = FamiliarReader(path, self._stop)
                    result = reader.poll()
                    with self.lock:
                        if not self._stop.is_set():
                            self._publish('正在实时读取怪怪结果' if result else '请在游戏中打开怪怪卡包界面', result)
                except GameUnavailable as error:
                    if reader:
                        reader.close()
                        reader = None
                    self._publish(str(error))
                except SnapshotChanged as error:
                    self._publish(str(error))
                if self._stop.wait(.5):
                    break
        except Cancelled:
            pass
        except (OSError, RuntimeError, ValueError) as error:
            self._publish('怪怪读取停止：' + str(error))
        except Exception:
            logging.exception('怪怪读取失败')
            self._publish('怪怪读取失败，请检查客户端和本地运行环境')
        finally:
            if reader:
                reader.close()
            if self._stop.is_set():
                self._publish('怪怪读取已停止')
