"""Measure jumps and run the calibrated chicken routes in the Dimensional Tower."""
import argparse
import json
import math
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from maomao.actions.native import Executor
from maomao.chat.native import SnapshotChanged
from maomao.guard.native import LocationReader
from maomao.windows.desktop import Desktop
from maomao.windows.keyboard import virtual_key
from tools.tower_checkpoint import listen, recorded_position, restore


MAP_ID = 993267000
TARGET_LEFT, TARGET_RIGHT, TARGET_Y = 977, 1005, 18781
ROOF_LEFT, ROOF_RIGHT = 1046, 1214
ROOF = (1043, 1219, 18790, 4)
LEFT_STEPS = (
    ('左侧第1只鸡', (1047, 1050), (977, 1005, 18781, 0)),
    ('左侧第2只鸡', (980, 984), (908, 936, 18748, 0)),
    ('左侧第3只鸡', (910, 915), (849, 877, 18714, 0)),
    ('左侧草台', (853, 869), (630, 848, 18695, 0)),
)
CRATE = (778, 813, 18599, 0)
LOW_GRASS = (951, 1299, 18995, 0)
RIGHT_GRASS = (1401, 1749, 18875, 0)
RECOVERY_STEPS = (
    ('右侧草台左边的鸡', (1443, 1448), (1374, 1402, 18855, 0), 'left'),
    ('下方的鸡', (1389, 1394), (1303, 1331, 18915, 0), 'left'),
    ('下层棚边', (1312, 1324), (1203, 1266, 18934, 0), 'left'),
    ('回到下层草台', (1210, 1216), LOW_GRASS, 'left'),
    ('下层木沿', (987, 992), (983, 1046, 18959, 0), 'vertical'),
    ('木棚横档', (987, 990), (1017, 1046, 18918, 0), 'right'),
    ('木棚上沿', (1029, 1040), (1060, 1191, 18858, 6), 'right'),
    ('回到屋顶', (1065, 1180), ROOF, 'vertical'),
    *((*step, 'left') for step in LEFT_STEPS),
    ('左侧木箱下沿', (795, 805), (789, 813, 18636, 3), 'vertical'),
    ('左侧木箱上沿', (795, 805), CRATE, 'vertical'),
)
RIGHT_STEPS = (
    ('左侧高台旁的鸡', (801, 806), (852, 880, 18601, 0), 'right'),
    ('左上方的鸡', (870, 872), (911, 939, 18532, 0), 'right'),
    ('左上方右侧的鸡', (918, 925), (975, 1003, 18593, 0), 'right'),
    ('中间偏左的鸡', (980, 987), (1044, 1072, 18649, 0), 'right'),
    ('中间左上鸡', (1062, 1064), (1128, 1156, 18626, 0), 'right'),
    ('中间右下鸡', (1148, 1151), (1212, 1240, 18684, 0), 'right'),
    ('左火盆', (1232, 1235), (1285, 1404, 18655, 19), 'right'),
    ('两火盆之间的鸡', (1393, 1396), (1457, 1485, 18667, 0), 'right'),
    ('右火盆', (1474, 1479), (1513, 1632, 18626, 0), 'right'),
)
PURPLE_STEPS = (
    ('火盆左上方的鸡', (1525, 1528), (1463, 1491, 18578, 0), 'left'),
    ('靠近棚台的鸡', (1472, 1476), (1405, 1433, 18533, 0), 'left'),
    ('棚台', (1416, 1423), (1341, 1711, 18482, 0), 'vertical'),
    ('紫门平台', (1350, 1356), (641, 1369, 18413, 9), 'vertical'),
)
PURPLE_DOOR_X = (872, 878)
CRYSTAL_FENCE = (1185, 1343, 16127, 16)
WHITE_STEPS = (
    ('水晶下沿', (1223, 1233), (1240, 1314, 16070, 14), 'right'),
    ('水晶中沿', (1287, 1290), (1248, 1345, 16023, 5), 'vertical'),
    ('水晶上沿', (1287, 1291), (1305, 1370, 15967, 5), 'right'),
    ('水晶左上角', (1319, 1324), (1301, 1333, 15940, 7), 'vertical'),
    ('最下方飞行台右端', (1315, 1319), (1264, 1283, 15902, 1), 'left'),
    ('中间飞行台右端', (1267, 1271), (1218, 1237, 15839, 1), 'left'),
    ('上方飞行台右端', (1222, 1226), (1175, 1194, 15773, 1), 'left'),
    ('上方飞行台或台阶下沿', (1178, 1183), (1055, 1157, 15735, 26), 'left'),
    ('顶部白台阶', (1110, 1117), (1073, 1151, 15682, 4), 'vertical'),
)
WHITE_STAIRS_X = (1106, 1113)
SPHERE_BASE = (288, 398, 15595, 5)
RED_STEPS = (
    ('球体左侧外沿', (298, 306), (226, 379, 15491, 54), 'vertical'),
    ('球体左侧上沿', (250, 252), (250, 306, 15421, 9), 'vertical'),
    ('右侧飞行台尾端', (250, 254), (184, 203, 15474, 1), 'left'),
    ('右侧飞行台顶部', (188, 193), (97, 169, 15462, 11), 'left'),
    ('左侧飞行台尾端', (117, 121), (45, 64, 15433, 1), 'left'),
    ('红框岛下沿', (51, 59), (-235, 202, 15387, 0), 'vertical'),
    ('红框白台阶', (-60, -55), (-121, 0, 15351, 8), 'vertical'),
)
FLOWER_BASE = (624, 727, 279, 34)
FLOWER_RECOVERY = (749, 880, 307, 5)
FLOWER_LOW_PETAL = (635, 676, 334, 1)
MACHINE = (124, 172, -156, 5)
MACHINE_STEPS = (
    ('回到大花斜瓣', (764, 772), FLOWER_BASE, 'left'),
    ('大花下层横瓣', (708, 718), (587, 776, 177, 26), 'vertical'),
    ('大花短梯', (703, 707), (525, 812, 84, 40), 'ladder'),
    ('大花左后花瓣', (592, 598), (444, 602, -29, 14), 'vertical'),
    ('小花苞下沿', (450, 457), (368, 410, 8, 12), 'left'),
    ('小花苞中下层', (382, 386), (289, 364, 7, 14), 'left'),
    ('小花苞中层', (321, 327), (256, 344, -54, 31), 'vertical'),
    ('小花苞中上层', (321, 327), (280, 351, -96, 16), 'vertical'),
    ('小花苞顶沿', (321, 327), (251, 443, -130, 25), 'vertical'),
    ('小花苞左肩', (263, 267), (229, 264, -83, 16), 'drop-left'),
    ('紫色机器', (238, 243), MACHINE, 'left'),
)


def summarize(samples, landed):
    start_t, start_x, start_y = samples[0]
    apex = min(range(len(samples)), key=lambda i: samples[i][2])
    end_t, end_x, end_y = samples[-1]
    crossing = None
    crossing_ms = None
    start_range = None
    if samples[apex][2] < TARGET_Y:
        for (t1, x1, y1), (t2, x2, y2) in zip(samples[apex:], samples[apex + 1:]):
            if y1 < TARGET_Y <= y2:
                fraction = (TARGET_Y - y1) / (y2 - y1)
                crossing = round(x1 + (x2 - x1) * fraction, 2)
                crossing_ms = round(1000 * (t1 + (t2 - t1) * fraction - start_t))
                estimated_left = max(ROOF_LEFT, math.ceil(start_x + TARGET_LEFT - crossing))
                estimated_right = min(ROOF_RIGHT, math.floor(start_x + TARGET_RIGHT - crossing))
                # shortcut: translation assumes the same air motion from another roof X, verify with a second jump.
                if estimated_left <= estimated_right:
                    start_range = [estimated_left, estimated_right]
                break
    return dict(start=[start_x, start_y], jump_height=start_y - samples[apex][2],
                apex_x=samples[apex][1], leftmost_x=min(row[1] for row in samples),
                horizontal_displacement=end_x - start_x,
                elapsed_ms=round(1000 * (end_t - start_t)),
                x_at_target_height=crossing,
                ms_at_target_height=crossing_ms,
                crosses_target=crossing is not None and TARGET_LEFT <= crossing <= TARGET_RIGHT,
                estimated_roof_start_x=start_range,
                landing=[end_x, end_y] if landed else None,
                landed_on_target=landed and end_y == TARGET_Y and TARGET_LEFT <= end_x <= TARGET_RIGHT)


def on_platform(position, platform):
    x, y = position
    left, right, surface, tolerance = platform
    return left <= x <= right and abs(y - surface) <= tolerance


class RouteFall(RuntimeError):
    pass


def walk_to_start(executor, sample, platform, band):
    left, right = band
    x, _ = sample()
    deadline = time.perf_counter() + 3 + min(abs(x - left), abs(x - right)) / 70
    while time.perf_counter() < deadline:
        position = sample()
        if not on_platform(position, platform):
            raise RouteFall(f'调整起跳点时离开平台，当前位置 {position}')
        x = position[0]
        if left <= x <= right:
            executor.wait(.16)
            if sample() == position:
                return position
            continue
        moving_right = x < left
        key = virtual_key('right' if moving_right else 'left')
        distance = min(abs(x - left), abs(x - right))
        until = time.perf_counter() + min(.45, max(.016, distance / 145))
        try:
            executor.check()
            executor.key(key, True)
            while time.perf_counter() < until:
                position = sample()
                if not on_platform(position, platform):
                    raise RouteFall(f'调整起跳点时离开平台，当前位置 {position}')
                if (moving_right and position[0] >= left) or (not moving_right and position[0] <= right):
                    break
                executor.wait(.005)
        finally:
            executor.release_all()
        executor.wait(.09)
    raise TimeoutError(f'未能在平台上走到起跳区间 {band}')


def measure(executor, sample, jump, hold_seconds, trace, *, origin=ROOF,
            target=LEFT_STEPS[0][2], direction='left', runup=0,
            stop_on_fall=False):
    start = sample()
    executor.wait(.16)
    if sample() != start or not on_platform(start, origin):
        raise RuntimeError(f'角色须站稳在出发平台，读到 {start}')

    move = virtual_key(direction) if hold_seconds else None
    began = time.perf_counter()
    trace.append((0, *start))
    rising = False
    jump_held = True
    same_since = 0
    highest_y = start[1]
    try:
        if hold_seconds:
            executor.check()
            executor.key(move, True)
            if runup:
                executor.wait(runup)
                if not on_platform(sample(), origin):
                    raise RuntimeError('起跳前助跑已离开出发平台')
        executor.check()
        executor.key(jump, True)
        while time.perf_counter() - began < 2.5:
            x, y = sample()
            now = time.perf_counter() - began
            if (x, y) != trace[-1][1:]:
                same_since = now
            trace.append((now, x, y))
            highest_y = min(highest_y, y)
            rising |= highest_y < start[1] - 4
            descending = y > highest_y + 1
            if jump_held and now >= .08:
                executor.key(jump, False)
                jump_held = False
            at_target = descending and on_platform((x, y), target)
            if hold_seconds and (now >= hold_seconds or at_target):
                executor.key(move, False)
                hold_seconds = 0
            if stop_on_fall and rising and descending and y > max(start[1], target[2] + target[3]) + 16:
                return False
            if rising and now - same_since >= .12 and (descending or on_platform((x, y), target)):
                return True
            if not rising and now >= .30:
                return False
            executor.wait(.006)
    finally:
        executor.release_all()
    return False


def climb_flower_ladder(executor, sample, jump, trace):
    start = sample()
    began = time.perf_counter()
    up = virtual_key('up')
    try:
        executor.check()
        executor.key(up, True)
        executor.wait(.25)
        if sample()[1] >= start[1] - 4:
            executor.key(jump, True)
            executor.wait(.08)
            executor.key(jump, False)
        while time.perf_counter() - began < 4:
            x, y = sample()
            trace.append((time.perf_counter() - began, x, y))
            if abs(x - 705) > 6 or y > start[1] + 12:
                return False
            if y <= 77:
                break
            executor.wait(.018)
        else:
            return False
    finally:
        executor.release_all()
    executor.wait(.18)
    position = sample()
    executor.wait(.12)
    trace.append((time.perf_counter() - began, *position))
    return sample() == position


def step_off_bud(executor, sample, target, trace):
    began = time.perf_counter()
    left, right = map(virtual_key, ('left', 'right'))
    held = left
    same_since = 0
    try:
        executor.key(held, True)
        while time.perf_counter() - began < 1.6:
            x, y = sample()
            now = time.perf_counter() - began
            if not trace or (x, y) != trace[-1][1:]:
                same_since = now
            trace.append((now, x, y))
            desired = left if x > 246 else right if x < 237 else None
            if on_platform((x, y), target):
                desired = None
                if now - same_since >= .12:
                    return True
            elif y > -56:
                return False
            if desired != held:
                executor.release_all()
                held = desired
                if held is not None:
                    executor.key(held, True)
            executor.wait(.006)
    finally:
        executor.release_all()
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('game_exe', nargs='?', type=Path)
    parser.add_argument('--jump-key', default='c')
    parser.add_argument('--hold-ms', type=int, help='方向键保持的最长时间')
    route_flags = parser.add_mutually_exclusive_group()
    route_flags.add_argument('--left-route', action='store_true', help='走左侧三只鸡并停在草台')
    route_flags.add_argument('--right-brazier', action='store_true', help='从已标定的平台跳到右侧火盆')
    route_flags.add_argument('--purple-door', action='store_true', help='从右火盆继续跳到上方紫门前')
    route_flags.add_argument('--white-stairs', action='store_true', help='从水晶旁跳到顶部白台阶')
    route_flags.add_argument('--red-platform', action='store_true', help='从球体底座跳到左上方红框内')
    route_flags.add_argument('--purple-machine', action='store_true', help='从大花跳到左上方紫色机器')
    parser.add_argument('--self-check', action='store_true')
    args = parser.parse_args()
    if args.self_check:
        assert recorded_position({'channel': 5, 'text': '【跳跳樂】座標位置 → (-20,306)，已用 1 分 2 秒'}) == (-20, 306)
        assert recorded_position({'channel': 1, 'text': '【跳跳樂】座標位置 → (-20,306)'}) is None
        arc = [(0, 1060, 18790), (.2, 1010, 18730), (.4, 990, 18781)]
        result = summarize(arc, True)
        assert result['jump_height'] == 60 and result['horizontal_displacement'] == -70
        assert result['x_at_target_height'] == 990 and result['landed_on_target']
        assert result['ms_at_target_height'] == 400 and result['estimated_roof_start_x'] == [1047, 1075]
        miss = summarize([*arc[:2], (.4, 1020, 18790)], True)
        assert miss['x_at_target_height'] == 1018.5 and not miss['crosses_target']
        assert summarize(arc, False)['landing'] is None
        origin = RIGHT_GRASS
        for _, band, target, _ in (*RECOVERY_STEPS, *RIGHT_STEPS):
            assert origin[0] <= band[0] <= band[1] <= origin[1]
            origin = target
        for _, band, target, _ in PURPLE_STEPS:
            assert origin[0] <= band[0] <= band[1] <= origin[1]
            origin = target
        for origin, steps in ((CRYSTAL_FENCE, WHITE_STEPS), (SPHERE_BASE, RED_STEPS),
                              (FLOWER_RECOVERY, MACHINE_STEPS)):
            for _, band, target, _ in steps:
                assert origin[0] <= band[0] <= band[1] <= origin[1]
                origin = target
        print('落点计算自检通过')
        return
    right_route = args.right_brazier or args.purple_door
    hold_ms = args.hold_ms if args.hold_ms is not None else 850 if right_route else 650
    if not args.game_exe or not 40 <= hold_ms <= 1000:
        parser.error('请提供游戏程序路径，--hold-ms 范围为 40～1000')
    jump = virtual_key(args.jump_key)
    if jump in {virtual_key(key) for key in ('left', 'right', 'up', 'down')}:
        parser.error('跳跃键不能是方向键')

    stop = threading.Event()
    reader = LocationReader(args.game_exe, stop)
    result = {'map_id': MAP_ID, 'target': [TARGET_LEFT, TARGET_RIGHT, TARGET_Y],
              'jump_key': args.jump_key, 'hold_ms': hold_ms, 'runs': {}}
    output = Path(__file__).resolve().parents[1] / 'cache' / f'tower-jump-{time.time_ns()}.json'
    chat_thread = None
    try:
        desktop = Desktop(args.game_exe, stop)
        desktop.activate()
        frame = desktop.frame()
        if frame.identity[1:] != reader.process_identity:
            raise RuntimeError('游戏窗口和坐标读取进程不一致')
        executor = Executor(desktop, stop)
        executor.frame = frame

        def sample():
            deadline = time.perf_counter() + .04
            while True:
                executor.check()
                try:
                    location = reader.position()
                except SnapshotChanged:
                    if time.perf_counter() >= deadline:
                        raise
                    continue
                break
            if location['map_id'] != MAP_ID:
                raise RuntimeError(f"地图不匹配，读到 {location['map_id']}")
            return location['x'], location['y']

        if args.left_route or right_route or args.white_stairs or args.red_platform or args.purple_machine:
            steps = (*RECOVERY_STEPS, *RIGHT_STEPS) if right_route else tuple(
                (*step, 'left') for step in LEFT_STEPS)
            if args.purple_door:
                steps += PURPLE_STEPS
            origin = RIGHT_GRASS if right_route else ROOF
            if args.white_stairs:
                steps, origin = WHITE_STEPS, CRYSTAL_FENCE
            elif args.red_platform:
                steps, origin = RED_STEPS, SPHERE_BASE
            elif args.purple_machine:
                steps, origin = MACHINE_STEPS, FLOWER_RECOVERY
            position = sample()
            if args.purple_machine and on_platform(position, FLOWER_LOW_PETAL):
                origin = FLOWER_LOW_PETAL
                steps = (('回到大花斜瓣', (650, 660), FLOWER_BASE, 'vertical'), *steps[1:])
            platforms = (origin, *(target for _, _, target, _ in steps))
            index = next((i for i, platform in enumerate(platforms) if on_platform(position, platform)), None)
            if index is None:
                raise RuntimeError(f'角色不在这条路线的平台上，读到 {position}')
            recorded = {}
            safe_positions = {position: index}
            retries = {}
            if args.purple_machine:
                chat_thread = threading.Thread(target=listen, args=(args.game_exe, stop, recorded), daemon=True)
                chat_thread.start()
                deadline = time.monotonic() + 15
                while position not in recorded and time.monotonic() < deadline:
                    executor.wait(.10)
                if position not in recorded:
                    raise RuntimeError(f'聊天未确认起始坐标记录 {position}')
                print(f'聊天已确认起始坐标 {position}', flush=True)
            stage = index
            while stage < len(steps):
                label, band, target, direction = steps[stage]
                if (args.white_stairs or args.red_platform or args.purple_machine) and on_platform(position, target):
                    stage += 1
                    continue
                trace = []
                attempt = retries.get(stage, 0)
                run = result['runs'][label if not attempt else f'{label} #{attempt + 1}'] = {
                    'samples_s_x_y': trace, 'target': target}
                runup = .055 if right_route and platforms[stage][2] in (18601, 18649, 18655) else 0
                if right_route and platforms[stage][2] == 18684:
                    runup = .035
                try:
                    start = walk_to_start(executor, sample, platforms[stage], band)
                    print(f'{label}，起跳 {start}', flush=True)
                    if direction == 'ladder':
                        landed = climb_flower_ladder(executor, sample, jump, trace)
                    elif direction == 'drop-left':
                        landed = step_off_bud(executor, sample, target, trace)
                    else:
                        hold = 0 if direction == 'vertical' else hold_ms / 1000
                        landed = measure(executor, sample, jump, hold, trace,
                                         origin=platforms[stage], target=target, direction=direction,
                                         runup=runup, stop_on_fall=args.purple_machine)
                except RouteFall as error:
                    if not args.purple_machine:
                        raise
                    print(error, flush=True)
                    landed = False
                position = trace[-1][1:] if trace else sample()
                run['landing'] = position
                next_platform = ((args.white_stairs and label == '水晶上沿'
                                  or args.red_platform and label == '右侧飞行台尾端'
                                  or args.purple_machine and label in ('小花苞下沿', '小花苞中下层'))
                                 and on_platform(position, platforms[stage + 2]))
                run['confirmed'] = landed and (on_platform(position, target) or next_platform)
                print(f'{label}，落地 {position}，确认={run["confirmed"]}', flush=True)
                if not run['confirmed']:
                    if not args.purple_machine:
                        raise RuntimeError(f'{label}未落到目标平台，停止后续跳跃')
                    checkpoint = max((p for p in safe_positions if p in recorded),
                                     key=lambda p: (safe_positions[p], recorded[p]))
                    print(f'{label}未落稳，离开并恢复聊天坐标 {checkpoint}', flush=True)
                    restore(args.game_exe, executor, checkpoint, MAP_ID)
                    if attempt >= 3:
                        raise RuntimeError(f'{label}连续四次未到目标，已停在回档坐标 {checkpoint}')
                    retries[stage] = attempt + 1
                    stage = safe_positions[checkpoint]
                    position = sample()
                    continue
                stage += 1
                if args.purple_machine:
                    safe_positions[position] = stage
                    deadline = time.monotonic() + 14
                    while position not in recorded and time.monotonic() < deadline:
                        executor.wait(.10)
                    if position in recorded:
                        print(f'聊天已记录落脚点 {position}', flush=True)
            if args.purple_door:
                position = walk_to_start(executor, sample, platforms[-1], PURPLE_DOOR_X)
                result['purple_door_stop'] = position
                print(f'已确认停在紫门前 {position}', flush=True)
            elif args.white_stairs:
                position = walk_to_start(executor, sample, platforms[-1], WHITE_STAIRS_X)
                result['white_stairs_stop'] = position
                print(f'已确认停在顶部白台阶 {position}', flush=True)
            else:
                print(f'已确认到达{steps[-1][0]} {position}', flush=True)
            return

        for label, hold in [('vertical', 0), ('left', hold_ms / 1000)]:
            trace = []
            run = result['runs'][label] = {'samples_s_x_y': trace}
            landed = measure(executor, sample, jump, hold, trace)
            run['summary'] = summarize(trace, landed)
            print(label, json.dumps(run['summary'], ensure_ascii=False), flush=True)
            if not landed:
                raise RuntimeError('未确认起跳并落地，请核对跳跃键或检查轨迹')
    finally:
        if chat_thread is not None:
            stop.set()
            chat_thread.join(timeout=2)
        reader.close()
        output.parent.mkdir(exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(output)


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, TimeoutError) as error:
        sys.exit(str(error))
