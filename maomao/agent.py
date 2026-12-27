"""Local agent commands for observations and game routes."""
import argparse
from contextlib import closing, redirect_stdout
import ctypes
import json
import multiprocessing
import os
from pathlib import Path
import sys
from threading import Event
import time

from . import daily
from .actions.native import Executor
from .chat.native import SnapshotChanged
from .guard.native import LocationReader
from .guard.service import GuardService
from .menu_pointer import MenuReader
from .party import config as party_config, escape_circuit, escape_map2
from .party.escape_map3 import FLIGHT_MAPS
from .vision import LocalOCR, normalize_text
from .windows.capture import pixels
from .windows.control import DESKTOP_MUTEX
from .windows.desktop import Cancelled, Changed, Desktop, Frame
from .windows.keyboard import virtual_key


def wait_marker(desktop, reader, ocr, *, map_id, region, target, seconds):
    """Require two consecutive matching frames from the same map and window."""
    if not desktop.bind():
        raise Changed("找不到已配置的游戏窗口")
    identity = desktop.identity
    if reader.process_identity != identity[1:]:
        raise Changed("游戏窗口与内存进程不一致")

    deadline = time.monotonic() + seconds
    previous = None
    saw_other_map = False
    while time.monotonic() < deadline:
        desktop.checkpoint()
        if not desktop.valid() or desktop.identity != identity:
            raise Changed("游戏窗口已更换")
        match = None
        try:
            if reader.position()["map_id"] != map_id:
                saw_other_map = True
            else:
                frame = desktop.frame()
                if frame.identity != identity:
                    raise Changed("截图来自不同窗口")
                left, top, right, bottom = pixels(region, frame.image.size)
                rows = ocr.recognize(frame.image.crop((left, top, right, bottom)),
                                     offset=(left, top), scale=1, confidence=.8)
                position = reader.position()
                if not desktop.valid() or desktop.identity != identity:
                    raise Changed("识别期间游戏窗口已更换")
                if position["map_id"] != map_id:
                    saw_other_map = True
                elif desktop.bounds() == frame.bounds and desktop.foreground() == frame.foreground:
                    hits = [row for row in rows if normalize_text(row.text) == target]
                    if len(hits) == 1:
                        match = (frame.bounds, frame.foreground)
                        if match == previous and time.monotonic() < deadline:
                            return dict(status="matched", position=position, marker=dict(
                                text=hits[0].text, confidence=hits[0].confidence, box=hits[0].box))
        except SnapshotChanged:
            pass
        previous = match
        desktop.pause(max(0, min(.25, deadline - time.monotonic())))
    return dict(status="unconfirmed", map_id=map_id, saw_other_map=saw_other_map)


def move_x(reader, executor, *, map_id, x, y, seconds):
    """Walk horizontally and confirm the position again after releasing input."""
    if reader.process_identity != executor.expected[1:]:
        raise Changed("游戏窗口与内存进程不一致")
    deadline = executor.clock() + seconds
    held = None
    settled = False
    try:
        while executor.clock() < deadline:
            executor.check()
            position = reader.position()
            executor.check()
            if position["map_id"] != map_id or abs(position["y"] - y) > 8:
                raise Changed("地图或平台高度不符，已停止移动")
            if executor.clock() >= deadline:
                break
            delta = x - position["x"]
            direction = None if abs(delta) <= 20 else virtual_key("right" if delta > 0 else "left")
            if held is not None and held != direction:
                executor.release_all()
                held = None
            if direction is None:
                if settled:
                    return dict(status="ok", position=position)
            elif held is None:
                executor.check()
                executor.key(direction, True)
                held = direction
            settled = direction is None
            executor.wait(min(.10 if settled else .03, max(0, deadline - executor.clock())))
    finally:
        executor.release_all()
    return dict(status="unconfirmed", map_id=map_id)


def ring_status(menu):
    state = {"menu": menu}
    if menu["dialog_type"] == 1:
        remaining, resets = daily.accept_counts(state)
        return dict(status="ok", phase="accept", remaining=remaining, resets=resets)
    if menu["dialog_type"] == 0 and menu["text"] in (daily.SUCCESS, daily.BONUS_SUCCESS):
        return dict(status="ok", phase="reward")
    ring, item, required, owned, remaining, resets = daily.read_task(state)
    return dict(status="ok", phase="collect", ring=ring, item=item, required=required,
                owned=owned, missing=max(0, required - owned), remaining=remaining, resets=resets)


def run_exclusive(game_exe, args, stop, data):
    import win32api
    import win32event
    from winerror import ERROR_ALREADY_EXISTS

    mutex = win32event.CreateMutex(None, False, DESKTOP_MUTEX)
    try:
        if win32api.GetLastError() == ERROR_ALREADY_EXISTS:
            raise RuntimeError("请退出冒冒大王桌面端并等待其他 agent 游戏操作结束")
        if args.command == "return-to-town":
            with closing(daily.GardenReader(game_exe, stop)) as reader:
                return dict(status="ok", map_id=daily.return_to_town(reader))
        entry = (party_config.require(party_config.store(data).read()["document"], game_exe)
                 if args.command == "escape" else None)
        start_map = {"escape": escape_circuit.LOBBY_MAP, "escape-map2": escape_map2.MAP_ID}.get(
            args.command, getattr(args, "map_id", None))
        desktop = Desktop(game_exe, stop)
        with closing(LocationReader(game_exe, stop)) as reader:
            if not desktop.bind() or reader.process_identity != desktop.identity[1:]:
                raise Changed("找不到与内存进程一致的游戏窗口")
            identity = desktop.identity
            position = reader.position()
            if position["map_id"] != start_map:
                raise Changed(f"起点地图不符：需要 {start_map}，当前 {position['map_id']}")
            if args.command == "move-x" and abs(position["y"] - args.y) > 8:
                raise Changed("起点不在指定平台高度")
            desktop.activate()
            if desktop.identity != identity:
                raise Changed("游戏窗口在开始移动前已更换")
            executor = Executor(desktop, stop, expected=identity)
            executor.frame = Frame(None, identity, desktop.bounds(), desktop.foreground())
            if args.command == "move-x":
                return move_x(reader, executor, map_id=start_map, x=args.x, y=args.y, seconds=args.seconds)
            executor.allow_window_resize = True
            return run_escape(args.command, reader, executor, entry)
    finally:
        mutex.Close()


def run_escape(command, reader, executor, entry):
    def report(message):
        print(message, file=sys.stderr, flush=True)

    circuit = escape_circuit.EscapeCircuit(reader, executor, report, lambda count: None)
    try:
        if command == "escape":
            executor.party_entry = entry
            message = circuit.run(1)
            return dict(status="ok", completed=1, map_id=escape_circuit.LOBBY_MAP, message=message)
        circuit.wait_map(escape_map2.MAP_ID)
        escape_map2.EscapeMap2(reader, executor, report).run()
        destination = circuit.wait_map(FLIGHT_MAPS, previous=escape_map2.MAP_ID)
        return dict(status="ok", map_id=destination)
    finally:
        executor.release_all()


def run(args, stop=None):
    if args.command == "wait-marker":
        # Validate before opening a process or capturing a frame.
        pixels(args.region, (1, 1))
        target = normalize_text(args.text)
        if not target or not 0 <= args.map_id < 999999999 or not 1 <= args.seconds <= 60:
            raise ValueError("请提供有效地图编号、非空文字和 1～60 秒的等待时长")
    if args.command == "move-x" and (not 0 <= args.map_id < 999999999
                                     or max(abs(args.x), abs(args.y)) > 10000000
                                     or not 1 <= args.seconds <= 10):
        raise ValueError("请提供有效地图编号、世界坐标和 1～10 秒的移动时限")

    data = Path(os.environ["LOCALAPPDATA"]) / "冒冒大王"
    game_exe = GuardService(data).get_config()["config"]["game_exe"]
    if not game_exe or not Path(game_exe).is_file():
        raise ValueError("请先在守护设置中选择游戏 EXE")
    if stop is None:
        stop = Event()
    if args.command in ("move-x", "escape", "escape-map2"):
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    if args.command in ("move-x", "escape", "escape-map2", "return-to-town"):
        return run_exclusive(game_exe, args, stop, data)
    if args.command in ("menu", "daily-ring-status"):
        with closing(MenuReader(game_exe, stop)) as reader:
            menu = reader.read_menu()
            if args.command == "daily-ring-status":
                return ring_status(menu)
            return dict(status="ok", text=menu["text"], index=menu["index"],
                        options=[dict(index=i, id=number, label=label)
                                 for i, (number, label) in enumerate(menu["options"])])
    with closing(LocationReader(game_exe, stop)) as reader:
        if args.command == "position":
            return dict(status="ok", position=reader.position())
        if args.command == "mobs":
            return dict(status="ok", **reader.mobs())
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return wait_marker(Desktop(game_exe, stop), reader, LocalOCR(), map_id=args.map_id,
                           region=args.region, target=target, seconds=args.seconds)


def main():
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(description="冒冒大王本地 agent 工具")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("position", help="读取地图编号及坐标")
    commands.add_parser("mobs", help="只读获取当前地图怪物与客户端血条")
    commands.add_parser("menu", help="读取当前 NPC 对话和选项")
    commands.add_parser("daily-ring-status", help="读取已打开的每日跑环进度")
    commands.add_parser("return-to-town", help="后台打开系统菜单并回到主城瓦洛拉")
    commands.add_parser("escape", help="从组队大厅执行一次完整逃脱")
    commands.add_parser("escape-map2", help="在逃脱地图2执行瞬移、F1清怪、钩锁和过门")
    marker = commands.add_parser("wait-marker", help="等待指定地图内出现唯一的 OCR 文字")
    marker.add_argument("--map-id", type=int, required=True)
    marker.add_argument("--region", type=float, nargs=4, required=True, metavar=("L", "T", "R", "B"))
    marker.add_argument("--text", required=True)
    marker.add_argument("--seconds", type=float, default=10)
    move = commands.add_parser("move-x", help="在指定地图和平台高度水平移动")
    move.add_argument("--map-id", type=int, required=True)
    move.add_argument("--x", type=int, required=True)
    move.add_argument("--y", type=int, required=True)
    move.add_argument("--seconds", type=float, default=5)
    args = parser.parse_args()
    try:
        with redirect_stdout(sys.stderr):
            result = run(args)
    except (KeyboardInterrupt, Cancelled):
        result = dict(status="cancelled")
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        result = dict(status="error", message=str(error))
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
    return {"ok": 0, "matched": 0, "unconfirmed": 1, "error": 2, "cancelled": 130}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
