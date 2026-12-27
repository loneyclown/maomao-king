"""Escape map 5: clear with F1, wait one clear second, repeat F until transition."""
from ..windows.desktop import Changed
from .escape import RETURN_MAP
from .escape_map2 import EscapeMap2, run as run_ground_route

SCRIPT_ID = 'party/escape/map5'
MAP_ID = 921160700


class EscapeMap5(EscapeMap2):
    map_id = MAP_ID
    stage_number = 5

    def clear(self):
        self.release()
        self.report('逃脱 · 地图5：间歇按F1，等待怪物数量为0')
        deadline, next_attack = self.clock()+30, self.clock()
        zero_samples, zero_since, last_count = 0, None, None
        while self.clock() < deadline:
            _, count = self.sample()
            if count != last_count:
                self.report(f'逃脱 · 地图5：实时剩余怪物 {count}')
                last_count = count
            if count:
                zero_samples, zero_since = 0, None
                if self.clock() >= next_attack:
                    self.press('f1')
                    next_attack = self.clock()+.5
            else:
                zero_samples += 1
                if zero_samples >= 3 and zero_since is None:
                    zero_since = self.clock()
                    self.report('逃脱 · 地图5：怪物数量已确认为0，再等待1秒')
                if zero_since is not None and self.clock()-zero_since >= 1:
                    return
            self.executor.wait(.1)
        raise TimeoutError('30秒内未确认地图5怪物清空并稳定1秒，已停止攻击')

    def run(self):
        try:
            self.report('逃脱 · 地图5：等待进入教官的房间')
            deadline = self.clock()+60
            while True:
                location, _ = self.sample(other_map=True)
                if location['map_id'] == self.map_id:
                    break
                if self.clock() >= deadline:
                    raise TimeoutError('60秒内未进入逃脱地图5，未发送按键')
                self.executor.wait(.1)
            self.clear()
            self.report('逃脱 · 地图5：间歇按F直到过图')
            deadline, next_f, destination = self.clock()+30, self.clock(), None
            while self.clock() < deadline:
                location, count = self.sample(other_map=True)
                map_id = location['map_id']
                if map_id == RETURN_MAP:
                    raise Changed('返回逃脱大厅，未确认通过地图5')
                if map_id != self.map_id:
                    self.release()
                    if destination == map_id:
                        return f'逃脱地图5已过图，当前地图 {map_id}；脚本停止'
                    destination = map_id
                else:
                    destination = None
                    if count:
                        self.clear()
                        self.report('逃脱 · 地图5：怪物再次清空并等待1秒，继续按F过图')
                        continue
                    if self.clock() >= next_f:
                        self.press('f')
                        next_f = self.clock()+.5
                self.executor.wait(.1)
            raise TimeoutError('间歇按F30秒仍未确认过图，已松键停止')
        finally:
            self.release()


def run(game_exe, executor, stop, report):
    return run_ground_route(game_exe, executor, stop, report, loop_type=EscapeMap5)
