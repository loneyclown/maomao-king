"""Own chat capture independently of the guard and WebView."""
from collections import deque
from datetime import datetime
from pathlib import Path
import logging
import threading

from ..windows.desktop import Cancelled
from .native import ChatReader, GameUnavailable, SnapshotChanged
from ..event_log import format_log


# 用途来自当前客户端样本；私服可复用类型编号，未确认的编号只显示数字。
CHANNEL_NAMES = {6: "道具／收益提示", 7: "系统公告", 9: "BOSS 战报", 11: "挂机提示",
                 15: "活动广播", 18: "强化广播", 21: "公告／任务", 23: "装备／赞助广播",
                 32: "系统提示", 56: "物品广播"}


class ChatService:
    def __init__(self, game_exe, notify=lambda message: None, log_file=None, *, on_live=lambda text, process: None,
                 profile=None, on_announcement=lambda text, process: None):
        self.game_exe = game_exe
        self.notify = notify
        self.log_file = log_file
        self.on_live = on_live
        self.on_announcement = on_announcement
        self.profile = profile
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._worker = None
        self._closed = False
        self._message = "聊天读取未启动"
        self._entries = deque(maxlen=500)
        self._seen = set()
        self._keys = deque()
        self._count = 0

    def status(self):
        with self.lock:
            channels = sorted({row["channel"] for row in self._entries})
            return dict(active=bool(self._worker and self._worker.is_alive()), message=self._message,
                        logs=[row["message"] for row in self._entries],
                        entries=[dict(row) for row in self._entries],
                        channels=[dict(id=channel, label=f"类型 {channel}" +
                                       (" · " + CHANNEL_NAMES[channel] if channel in CHANNEL_NAMES else ""))
                                  for channel in channels], count=self._count)

    def start(self, *, wait_for_config=False):
        with self.lock:
            if self._closed:
                raise ValueError("聊天模块已关闭")
            if self._worker and self._worker.is_alive():
                return
            path = None if wait_for_config else self._configured_path()
            if not path and not wait_for_config:
                raise ValueError("请先在守护设置中选择游戏 EXE")
            self._entries.clear()
            self._seen.clear()
            self._keys.clear()
            self._count = 0
            self._stop.clear()
            self._message = "正在定位聊天记录…"
            self._worker = threading.Thread(target=self._run, args=(path,), name="chat-reader")
            self._worker.start()

    def _configured_path(self):
        path = self.game_exe()
        return path if isinstance(path, str) and Path(path).is_file() else None

    def stop(self):
        self._stop.set()

    def close(self):
        with self.lock:
            self._closed = True
            self.stop()
            worker = self._worker
        if worker:
            worker.join()

    def clear(self):
        with self.lock:
            self._entries.clear()
            self._count = 0

    def _append(self, rows, history=False, *, process=None, character=None):
        notices = []
        messages = []
        live = []
        with self.lock:
            if any(row.get("reset") for row in rows):
                self._seen.clear()
                self._keys.clear()
            now = datetime.now()
            owner = None if history else character
            for row in rows:
                key = row["sequence"], row["text"]
                if key in self._seen:
                    continue
                self._seen.add(key)
                self._keys.append(key)
                if len(self._keys) > 10000:
                    self._seen.discard(self._keys.popleft())
                stamp = "历史" if history else "采集"
                channel = row["channel"]
                label = CHANNEL_NAMES.get(channel, f"类型 {channel}")
                prefix = f"[{stamp} #{row['sequence']}] [{label}]"
                message = format_log(f"{prefix} {row['text']}", now)
                self._entries.append(dict(channel=channel,
                                          foreground=row.get("foreground"), background=row.get("background"),
                                          character=owner, message=message))
                self._count += 1
                if owner:
                    message = format_log(f"{prefix} [角色={owner}] {row['text']}", now)
                messages.append(message)
                if not history:
                    live.append((channel, row['text']))
                if not history and any(marker in row["text"] for marker in ("【交易平臺】", "【交易平台】")):
                    notices.append(self._entries[-1]["message"])
            if messages and self.log_file is not None:
                try:
                    self.log_file.parent.mkdir(parents=True, exist_ok=True)
                    with self.log_file.open("a", encoding="utf-8") as stream:
                        stream.write("\n".join(messages) + "\n")
                except OSError as error:
                    raise OSError(f"无法写入聊天日志 {self.log_file}：{error}") from error
        for channel, text in live:
            if self._stop.is_set():
                break
            try:
                self.on_live(text, process)
            except Exception:
                logging.exception('实时聊天事件处理失败，聊天采集继续运行')
            if channel == 7:
                try:
                    self.on_announcement(text, process)
                except Exception:
                    logging.exception('系统公告处理失败，聊天采集继续运行')
        for message in notices:
            if self._stop.is_set():
                break
            try:
                self.notify(message)
            except Exception:
                logging.warning("交易平台 QQ 通知失败，聊天采集继续运行")

    def _run(self, path):
        reader = None
        history = True
        bound_name = None
        try:
            while not self._stop.is_set():
                try:
                    if not path:
                        path = self._configured_path()
                        if not path:
                            with self.lock:
                                self._message = "等待在守护设置中选择游戏 EXE"
                            self._stop.wait(1)
                            continue
                    if reader is None:
                        factory = self.profile.reader_type if self.profile else ChatReader
                        reader = factory(path, self._stop)
                        history = True
                        bound_name = None
                    identity = self.profile.identity(reader) if self.profile else None
                    character = identity[2] if identity else None
                    if character and character != bound_name:
                        reader.next_discovery = 0
                        history = True
                    rows = reader.poll()
                    if self.profile:
                        current = self.profile.identity(reader)
                        if not current or current[2] != character:
                            character = None
                        else:
                            bound_name = character
                    awaiting_character = self.profile is not None and character is None
                    self._append(rows, history or awaiting_character or any(row.get("reset") for row in rows),
                                 process=reader.process_identity, character=character)
                    if not awaiting_character and (rows or reader.managers):
                        history = False
                    with self.lock:
                        self._message = "正在持续读取聊天记录" if reader.managers else "等待聊天栏初始化…"
                except GameUnavailable as error:
                    if reader:
                        reader.close()
                        reader = None
                    with self.lock:
                        self._message = str(error)
                        self._seen.clear()
                        self._keys.clear()
                except SnapshotChanged as error:
                    with self.lock:
                        self._message = str(error)
                if self._stop.wait(.5):
                    break
        except Cancelled:
            pass
        except (OSError, RuntimeError, ValueError) as error:
            with self.lock:
                self._message = "聊天读取停止：" + str(error)
        except Exception:
            logging.exception("聊天读取失败")
            with self.lock:
                self._message = "聊天读取失败，请检查客户端和本地运行环境"
        finally:
            if reader:
                reader.close()
            if self._stop.is_set():
                with self.lock:
                    self._message = "聊天读取已停止"
