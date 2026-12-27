"""Return to a confirmed Tower coordinate using the game's jump menu."""
from pathlib import Path
import re
import threading
import time

import cv2
import numpy as np

from maomao.chat.native import ChatReader, SnapshotChanged
from maomao.garden import GardenReader, choose, observe, open_system
from maomao.menu_pointer import MODAL_STACK
from maomao.windows.desktop import Cancelled


COORDINATE = re.compile(r'[（(]\s*(-?\d+)\s*[,，]\s*(-?\d+)\s*[）)]')


def recorded_position(row):
    if row['channel'] == 5 and row['text'].startswith('【跳跳樂】座標位置'):
        match = COORDINATE.search(row['text'])
        if match:
            return tuple(map(int, match.groups()))
    return None


def listen(game_exe, stop, recorded):
    reader = ChatReader(game_exe, stop)
    try:
        while not stop.is_set():
            try:
                for row in reader.poll():
                    position = recorded_position(row)
                    if position is not None:
                        recorded[position] = row['sequence']
            except SnapshotChanged:
                pass
            stop.wait(.45)
    except Cancelled:
        pass
    finally:
        reader.close()


def restore(game_exe, executor, position, map_id):
    desktop = executor.desktop
    reader = GardenReader(game_exe, executor.stop)
    try:
        # shortcut: this button crop is calibrated in the 1920×1080 client.
        def click_template(name, region, offset):
            frame = desktop.frame()
            pixels = np.asarray(frame.image)
            path = Path(__file__).resolve().parents[1] / 'cache' / name
            template = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            height, width = pixels.shape[:2]
            if (width, height) != (1920, 1080) or template is None:
                raise RuntimeError('离开按钮的画面尺寸或模板未确认')
            left, top, right, bottom = region
            crop = cv2.cvtColor(pixels[top:bottom, left:right], cv2.COLOR_RGB2GRAY)
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED))
            if score < .94:
                return False
            x, y = left+x+offset[0], top+y+offset[1]
            desktop.click(frame, [x/width, y/height, (x+2)/width, (y+2)/height])
            return True

        current_map = reader.position()['map_id']
        if current_map == map_id:
            confirm = ('tower-leave-confirm.png', (780, 450, 1140, 630), (58, 89))
            if not click_template(*confirm):
                if not click_template('tower-leave-button.png', (1740, 990, 1920, 1080), (38, 13)):
                    raise RuntimeError('未确认离开按钮')
                executor.wait(.25)
                if not click_template(*confirm):
                    raise RuntimeError('未确认离开弹窗')
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                executor.wait(.10)
                try:
                    current_map = reader.position()['map_id']
                except SnapshotChanged:
                    continue
                if current_map != map_id:
                    break
            else:
                raise TimeoutError('未确认离开次元之塔')

        if current_map != 410004100:
            raise RuntimeError(f'离开后地图未确认，读到 {current_map}')
        executor.check()
        state = observe(reader) if reader.qword(reader.base + MODAL_STACK) else None
        if state is None or '是否傳送至座標' not in state['menu']['text']:
            on_coordinates = (state is not None and any('從起點重新開始' in label
                              for _, label in state['menu']['options']))
            if not on_coordinates:
                state = open_system(reader, state, retry_map=current_map)
                for number in (7, 37, 0):
                    if state is None:
                        raise RuntimeError(f'找不到菜单编号 {number}')
                    executor.check()
                    state = choose(reader, state, number)
            if state is None:
                raise RuntimeError('未读到坐标菜单')
            choices = []
            for number, label in state['menu']['options']:
                match = COORDINATE.search(label)
                if match and tuple(map(int, match.groups())) == position:
                    choices.append(number)
            if not choices:
                raise RuntimeError(f'坐标 {position} 已不在游戏回档列表：{state["menu"]["options"][:12]!r}')
            executor.check()
            state = choose(reader, state, choices[0])
        if state is None or state['menu']['dialog_type'] != 1:
            raise RuntimeError('未确认坐标传送提示')
        prompt = state['menu']['text']
        match = COORDINATE.search(prompt)
        if '是否傳送至座標' not in prompt or not match or tuple(map(int, match.groups())) != position:
            raise RuntimeError(f'回档确认坐标不符：{prompt}')
        executor.check()
        choose(reader, state, 6)
        deadline = time.monotonic() + 8
        stable = 0
        while time.monotonic() < deadline:
            executor.wait(.10)
            try:
                current = reader.position()
            except SnapshotChanged:
                stable = 0
                continue
            if (current['map_id'] == map_id and abs(current['x']-position[0]) <= 3
                    and abs(current['y']-position[1]) <= 4):
                stable += 1
                if stable == 2:
                    return
            else:
                stable = 0
        raise TimeoutError(f'未确认已回到坐标 {position}')
    finally:
        reader.close()
