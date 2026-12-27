"""Moo ruins floor 1: confirmed flight up, fly right, land, retry the exit."""
from ..windows.desktop import Changed
from .escape import EscapeMap1, run as run_flight
from .movement import enter_portal

SCRIPT_ID = 'party/moo/map1'
MAP_ID = 867155900
FLIGHT_Y = -1000
PORTAL_X, PORTAL_Y = 6387, 65
LAND_Y = 72
# Captured foothold under NextPortal; horizontal drift can be corrected after landing.
PLATFORM_LEFT, PLATFORM_RIGHT = 6305, 6689


class MooMap1(EscapeMap1):
    map_id = MAP_ID
    map_name = '姆嗚的遗迹第1层'
    return_map = 867155800
    return_name = '姆嗚副本入口'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.label = '姆嗚 · 地图1'

    def fly_until(self, direction, reached):
        horizontal = direction == 'right'
        deadline = self.clock()+(40 if horizontal else 20)
        renewals = 0
        while self.clock() < deadline:
            location, flight = self.sample()
            if not flight['active']:
                if not horizontal or not self.inactive(flight):
                    raise Changed(f'{self.label}：到达目标前飞行BUFF已结束或来源异常，已松键停止')
            if reached(location):
                self.release()
                return
            self.hold(direction)
            if not flight['active']:
                if renewals >= 2:
                    raise TimeoutError('姆嗚横飞已续开2次仍未接近出口，已停止')
                renewals += 1
                self.report(f'{self.label}：BUFF到期，保持右键续开飞行，第{renewals}/2次')
                self.enable_flight(keep_direction=True)
                continue
            self.executor.wait(.03)
        raise TimeoutError(f'{self.label}：未在时限内完成{direction}飞行，已停止')

    def run(self, *, resuming=False):
        try:
            self.report(f'{self.label}：等待进入{self.map_name}')
            deadline = self.clock()+60
            while True:
                location, flight = self.sample(other_map=True)
                if location['map_id'] == self.map_id:
                    break
                if self.clock() >= deadline:
                    raise TimeoutError('60秒内未进入姆嗚地图1，未发送按键')
                self.executor.wait(.1)
            x, y = location['x'], location['y']
            above_exit = PORTAL_X-10 <= x <= PLATFORM_RIGHT and y <= LAND_Y+6
            at_door = abs(x-PORTAL_X) <= 35 and abs(y-LAND_Y) <= 6
            at_exit = resuming and (above_exit or at_door)
            if not at_exit:
                self.report(f'{self.label}：开启飞行背包并确认BUFF')
                if not flight['active']:
                    self.enable_flight()
                if not resuming or location['y'] > FLIGHT_Y:
                    self.report(f'{self.label}：向上飞至Y≤-1000')
                    self.fly_until('up', lambda location: location['y'] <= FLIGHT_Y)
                self.report(f'{self.label}：向右飞至出口X≈{PORTAL_X}')
                self.fly_until('right', lambda location: location['x'] >= PORTAL_X-10)
            self.cancel_flight()
            self.report(f'{self.label}：等待落到出口平台Y≈72')
            deadline, stable, previous_y = self.clock()+10, 0, None
            while self.clock() < deadline:
                location, flight = self.sample()
                if not self.inactive(flight):
                    raise Changed('姆嗚落地时飞行状态异常，已停止')
                landed = (PLATFORM_LEFT <= location['x'] <= PLATFORM_RIGHT and abs(location['y']-LAND_Y) <= 6
                          and previous_y is not None and abs(location['y']-previous_y) <= 1)
                stable = stable+1 if landed else 0
                if stable >= 3:
                    break
                previous_y = location['y']
                self.executor.wait(.05)
            else:
                raise TimeoutError('10秒内未稳定落到姆嗚出口平台，未按上过门')
            def ready(flight):
                if not self.inactive(flight):
                    raise Changed('姆嗚过门时飞行状态异常，已停止')
                return True
            return enter_portal(self, PORTAL_X, LAND_Y, ready)
        finally:
            self.release()


def run(game_exe, executor, stop, report):
    return run_flight(game_exe, executor, stop, report, loop_type=MooMap1)
