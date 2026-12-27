"""Escape map 4: directional teleport, fine alignment, clear, repeated portal attempts."""
from ..windows.desktop import Changed
from .escape_map2 import EscapeMap2, run as run_ground_route
from .movement import clear_and_enter_portal, clear_mobs

SCRIPT_ID = 'party/escape/map4'
MAP_ID = 921160600
PORTAL_X, PORTAL_Y = 3194, -140
PLATFORM_Y = -139


class EscapeMap4(EscapeMap2):
    map_id = MAP_ID
    portal_x = PORTAL_X
    platform_y = PLATFORM_Y
    stage_number = 4

    def clear(self):
        self.report('逃脱 · 地图4：光门X已对齐，F1清理怪物')

        def prepare(location):
            if abs(location['y']-self.platform_y) > 8:
                raise Changed('清怪时离开光门平台，已停止')
            if abs(location['x']-self.portal_x) > 35:
                self.align_x(platform=True, tolerance=25)
                return False
            return True

        clear_mobs(self, prepare=prepare)

    def run(self):
        try:
            self.report('逃脱 · 地图4：等待进入空中监狱')
            deadline = self.clock()+60
            while True:
                location, _ = self.sample(other_map=True)
                if location['map_id'] == self.map_id:
                    break
                if self.clock() >= deadline:
                    raise TimeoutError('60秒内未进入逃脱地图4，未发送按键')
                self.executor.wait(.1)
            self.report('逃脱 · 地图4：按住向右并按空格瞬移，接近光门')
            self.approach()
            self.report('逃脱 · 地图4：左右微调，对齐光门X=3194')
            self.align_x(platform=True, tolerance=25)
            return clear_and_enter_portal(self)
        finally:
            self.release()


def run(game_exe, executor, stop, report):
    return run_ground_route(game_exe, executor, stop, report, loop_type=EscapeMap4)
