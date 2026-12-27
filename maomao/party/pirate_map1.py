"""Pirate map 1: one chest key, then the real exit deck."""
from .pirate import PirateMap, run_route
SCRIPT_ID = 'party/pirate/map1'
LABEL = '海盗船 · 地图1'
# shortcut: chest projection for the verified 1920×1080 view and adjacent platform stance.
CHEST_SCREEN_BOX = (920, 560, 1020, 650)

class Route(PirateMap):
    map_id, destination, label = 925100000, 925100100, LABEL

    def execute(self):
        self.io.tap(0x70)
        self.clear()
        self.report(f'{self.label}：前往1号箱子')
        self.io.move(-855, teleports=True)
        if self.same_map()['y'] > 56:
            self.io.teleport('up')
        self.report(f'{self.label}：已到1号箱子附近，正在核对站位和镜头')
        self.io.click_world(-855, 10, near=True, settle=0, screen_box=CHEST_SCREEN_BOX)
        self.collect({4001260: 1}, timeout=15)
        self.io.move(1421, teleports=True)
        if self.same_map()['y'] > 88:
            self.io.up()
        if self.same_map()['y'] < 72:
            self.io.move(1490)
            self.io.pause(1)
            self.io.move(1421)
        self.portal(1421, 80)

def run(game_exe, stop, report):
    return run_route(game_exe, stop, report, Route)
