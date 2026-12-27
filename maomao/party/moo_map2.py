"""Moo floor 2: climb, then click and collect the drops of three statues."""
from ..windows.desktop import Changed
from .escape import EscapeMap1, run as run_ground_route
from ..windows.keyboard import virtual_key
from ..chat.native import SnapshotChanged
from .movement import press, enter_portal

SCRIPT_ID = 'party/moo/map2'
MAP_ID = 867156000
ROPE_X, ROPE_TOP, ROPE_BOTTOM = 603, -143, -3
JUMP_X = 509
GROUND_Y, PLATFORM_Y = 72, -145
PLATFORM_LEFT, PLATFORM_RIGHT = 556, 1309
STATUE_X, ICON_Y = 680, -263
STATUES = (680, 888, 1103)
STATUE_APPROACH = 35
STATUE_STAND = 60
PICKUP_RADIUS = 20
PORTAL_X, PORTAL_Y = 2082, 70


class MooMap2(EscapeMap1):
    map_id = MAP_ID
    map_name = '姆嗚的遗迹第2层'
    stage_number = 2

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.label = '姆嗚 · 地图2'
        self.statue_x = STATUE_X

    def sample(self, *, other_map=False):
        location, flight = super().sample(other_map=other_map)
        if flight is not None and not self.inactive(flight):
            self.release()
            raise Changed('姆嗚地图2需要步行抓绳，请先关闭飞行背包')
        return location, flight

    def on_platform(self, location):
        return (PLATFORM_LEFT <= location['x'] <= PLATFORM_RIGHT
                and abs(location['y']-PLATFORM_Y) <= 1)

    def walk_to(self, target_x, target_y, tolerance=4, *, running_jump=False):
        deadline, stable = self.clock()+20, 0
        while self.clock() < deadline:
            location, _ = self.sample()
            if abs(location['y']-target_y) > 6:
                raise Changed('步行时离开预期地面或平台，已停止')
            error = target_x-location['x']
            if abs(error) <= tolerance:
                if running_jump:
                    self.hold('right')
                    return
                self.release()
                stable += 1
                if stable >= 3:
                    return
            else:
                stable = 0
                self.hold('right' if error > 0 else 'left')
            self.executor.wait(.01 if abs(error) < 20 else .03)
        raise TimeoutError('20秒内未走到目标X，已松键停止')

    def jump_to_rope(self):
        self.hold('right')
        try:
            self.executor.check()
            self.executor.key(virtual_key('c'), True)
            self.executor.check()
            self.executor.key(virtual_key('up'), True)
            self.held = 'up'
            self.executor.wait(.08)
        finally:
            self.executor.key(virtual_key('c'), False)
            self.executor.key(virtual_key('right'), False)

    def climb_rope(self):
        self.report(f'{self.label}：X≈509向右跳跃，立即按上后松C和右抓绳')
        deadline, next_jump, attempts = self.clock()+12, self.clock(), 0
        stable, previous_y, rising, reported = 0, None, 0, False
        while self.clock() < deadline:
            location, _ = self.sample()
            y = location['y']
            if self.on_platform(location):
                self.release()
                settled = previous_y is not None and abs(y-previous_y) <= 1
                stable = stable+1 if settled else 0
                if stable >= 4:
                    self.report(f'{self.label}：已确认站稳Y=-145平台')
                    return
                previous_y = y
                self.executor.wait(.1)
                continue
            stable = 0
            grounded = abs(y-GROUND_Y) <= 6
            if grounded and self.clock() >= next_jump:
                if attempts >= 3:
                    raise TimeoutError('跳跃抓绳尝试3次仍未成功，已停止')
                if abs(location['x']-JUMP_X) > 4:
                    self.release()
                    self.walk_to(JUMP_X, GROUND_Y, running_jump=True)
                attempts += 1
                self.report(f'{self.label}：跳跃抓绳，第{attempts}/3次')
                self.jump_to_rope()
                next_jump = self.clock()+2
            else:
                self.hold('up')
            # Coordinate evidence only; reaching and settling on the platform is the final gate.
            inside = abs(location['x']-ROPE_X) <= 1 and ROPE_TOP <= y <= ROPE_BOTTOM
            rising = rising+1 if inside and previous_y is not None and y < previous_y-1 else 0
            if rising >= 3 and not reported:
                self.report(f'{self.label}：检测到绳段内持续上升，继续按上爬向平台')
                reported = True
            previous_y = y
            self.executor.wait(.05)
        raise TimeoutError('12秒内未确认爬上并站稳平台，未点击雕像')

    def icon_point(self):
        self.executor.check()
        deadline = self.clock()+5
        while self.clock() < deadline:
            before, _ = self.sample()
            try:
                bounds = self.executor.client_bounds()
                left, top, right, bottom = bounds
                width, height = right-left, bottom-top
                viewport = self.reader.viewport(width, height)
                after, _ = self.sample()
                if (before['x'], before['y']) != (after['x'], after['y']):
                    raise SnapshotChanged('计算点击位置时角色仍在移动')
                if self.reader.viewport(width, height) != viewport:
                    raise SnapshotChanged('计算点击位置时镜头仍在移动')
                if self.executor.client_bounds() != bounds:
                    raise SnapshotChanged('计算点击位置时客户区大小仍在变化')
                # Translate via the character's world/screen positions; no image anchors.
                character_x, character_y = after['x']-viewport[0], after['y']-viewport[1]
                x = character_x + self.statue_x-after['x']
                y = character_y + ICON_Y-after['y']
                if not (2 <= x < width-2 and 2 <= y < height-2):
                    raise Changed('计算出的水滴点击点不在游戏客户区，未点击')
                self.executor.check()
                return x, y
            except SnapshotChanged as error:
                last_error = str(error)
                self.release()
                self.executor.wait(.05)
        raise TimeoutError(f'5秒内未确认镜头坐标：{last_error}；未点击')

    def statue_drops(self):
        started = self.clock()
        self.drop_read_retried = False
        deadline = self.clock()+2
        while self.clock() < deadline:
            location, _ = self.sample()
            if not self.on_platform(location) or abs(location['x']-self.statue_x) > 100:
                raise Changed('角色离开当前雕像平台，已停止')
            try:
                drops = self.reader.drops()
                location, _ = self.sample()
                if not self.on_platform(location) or abs(location['x']-self.statue_x) > 100:
                    raise Changed('读取掉落物期间离开雕像平台，已停止')
                self.drop_read_retried |= self.clock()-started > .15
                return [drop for drop in drops if abs(drop['x']-self.statue_x) <= 100
                        and abs(drop['y']-PLATFORM_Y) <= 20]
            except SnapshotChanged as error:
                last_error = str(error)
                self.drop_read_retried = True
                self.release()
                self.executor.wait(.05)
        raise TimeoutError(f'掉落物状态连续2秒无法确认：{last_error}；已松键停止')

    def click_statue(self):
        self.release()
        deadline, index = self.clock()+60, 0
        while self.clock() < deadline:
            if self.statue_drops():
                self.report(f'{self.label}：雕像X={self.statue_x}已出现掉落物，停止点击')
                return
            location, _ = self.sample()
            if not self.on_platform(location) or abs(location['x']-self.statue_x) > STATUE_STAND:
                raise Changed(f'点击前不在雕像平台附近：X={location["x"]}，Y={location["y"]}，已停止')
            x, y = self.icon_point()
            # Recheck after capture/matching; no clicks can follow a map or position change.
            location, _ = self.sample()
            if not self.on_platform(location) or abs(location['x']-self.statue_x) > STATUE_STAND:
                raise Changed(f'点击定位期间离开雕像附近：X={location["x"]}，Y={location["y"]}，已停止')
            self.executor.fixed(dict(kind='click', x=x, y=y, hold_ms=35))
            index += 1
            if index == 1 or index % 10 == 0:
                self.report(f'{self.label}：雕像X={self.statue_x}已点击{index}次，等待掉落')
            self.executor.wait(.2)
        raise TimeoutError('持续点击60秒仍未确认出现掉落物，已停止')

    def collect_drops(self):
        deadline, empty_since = self.clock()+45, None
        direction, next_z = 'left', self.clock()
        try:
            while self.clock() < deadline:
                drops = self.statue_drops()
                if self.drop_read_retried:
                    empty_since = None
                if not drops:
                    self.release()
                    empty_since = self.clock() if empty_since is None else empty_since
                    if self.clock()-empty_since >= 1:
                        self.report(f'{self.label}：雕像X={self.statue_x}附近掉落物已全部消失')
                        return
                    self.executor.wait(.1)
                    continue
                empty_since = None
                location, _ = self.sample()
                if location['x'] <= self.statue_x-PICKUP_RADIUS:
                    direction = 'right'
                elif location['x'] >= self.statue_x+PICKUP_RADIUS:
                    direction = 'left'
                self.hold(direction)
                if self.clock() >= next_z:
                    press(self, 'z')
                    next_z = self.clock()+.15
                self.executor.wait(.03)
            raise TimeoutError('左右走动并按Z45秒后仍有掉落物，已停止')
        finally:
            self.release()

    def leave_platform(self):
        self.report(f'{self.label}：向右前往出口X={PORTAL_X}，确认站稳下层地面')
        deadline, stable = self.clock()+15, 0
        while self.clock() < deadline:
            location, _ = self.sample()
            on_ground = location['x'] > PLATFORM_RIGHT and abs(location['y']-GROUND_Y) <= 6
            stable = stable+1 if on_ground else 0
            if stable >= 3:
                break
            if on_ground and location['x'] >= PORTAL_X-35:
                self.release()
            else:
                self.hold('right')
            self.executor.wait(.05)
        else:
            raise TimeoutError('15秒内未确认走下雕像平台，已停止')
        return enter_portal(self, PORTAL_X, GROUND_Y, lambda flight: self.inactive(flight))

    def wait_entry_stable(self):
        self.release()
        self.report(f'{self.label}：进图后等待至少1.5秒，并确认坐标稳定')
        ready_at, deadline = self.clock()+1.5, self.clock()+10
        previous, stable = None, 0
        while self.clock() < deadline:
            location, _ = self.sample()
            on_rope = abs(location['x']-ROPE_X) <= 1 and ROPE_TOP <= location['y'] <= ROPE_BOTTOM
            supported = abs(location['y']-GROUND_Y) <= 6 or self.on_platform(location) or on_rope
            position = location['x'], location['y']
            settled = previous is not None and all(abs(a-b) <= 1 for a,b in zip(position,previous))
            stable = stable+1 if self.clock() >= ready_at and supported and settled else 0
            if stable >= 4:
                return location
            previous = position
            self.executor.wait(.1)
        raise TimeoutError('进图10秒内未确认角色稳定在地面、绳索或平台，未发送移动按键')

    def run(self):
        try:
            self.report(f'{self.label}：等待进图')
            deadline = self.clock()+60
            while True:
                location, _ = self.sample(other_map=True)
                if location['map_id'] == self.map_id:
                    break
                if self.clock() >= deadline:
                    raise TimeoutError('60秒内未进入姆嗚地图2，未发送按键')
                self.executor.wait(.1)
            location = self.wait_entry_stable()
            if not self.on_platform(location):
                on_rope = abs(location['x']-ROPE_X) <= 1 and ROPE_TOP <= location['y'] <= ROPE_BOTTOM
                if not on_rope:
                    self.report(f'{self.label}：向右走到起跳位置X≈509')
                    self.walk_to(JUMP_X, GROUND_Y, running_jump=True)
                self.climb_rope()
            location, _ = self.sample()
            start = next((i for i, x in enumerate(STATUES)
                          if abs(location['x']-x) <= STATUE_STAND), 0)
            if start:
                self.report(f'{self.label}：按当前平台位置从第{start+1}座雕像继续')
            for index, target in enumerate(STATUES[start:], start+1):
                self.statue_x = target
                self.report(f'{self.label}：走到第{index}/3座雕像X={target}')
                self.walk_to(target, PLATFORM_Y, tolerance=STATUE_APPROACH)
                # A jumping apex is not a stable platform.
                for _ in range(4):
                    location, _ = self.sample()
                    if not self.on_platform(location):
                        raise Changed('尚未稳定落在雕像平台，未点击')
                    self.executor.wait(.1)
                self.click_statue()
                self.collect_drops()
            scope = '三座' if start == 0 else f'第{start+1}～3座'
            self.report(f'姆嗚地图2：{scope}雕像的掉落物均已消失')
            return self.leave_platform()
        finally:
            self.release()


def run(game_exe, executor, stop, report):
    return run_ground_route(game_exe, executor, stop, report, loop_type=MooMap2)
