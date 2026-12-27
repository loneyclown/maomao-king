"""Pirate map 4: stand before each door and require fresh close confirmations."""
from .pirate import PirateMap, run_route
from ..windows.desktop import Changed
SCRIPT_ID = 'party/pirate/map4'
LABEL = '海盗船 · 地图4'
# shortcut: upper-left X22 is the live click-verified standing target, not a decoded reactor coordinate.
DOORS = ((132, 240), (521, 240), (441, 76), (22, 76))

class Route(PirateMap):
    map_id, destination, label = 925100400, 925100500, LABEL

    def execute(self):
        self.io.move(132, teleports=True)
        self.io.tap(0x70)
        self.clear()
        self.collect({4001117: 8})
        all_closed = False
        for number, (x, y) in enumerate(DOORS, 1):
            self.io.move(x)
            if y == 76 and self.same_map()['y'] > 84:
                self.io.up()
            loc = self.same_map()
            if abs(loc['x']-x) > 35 or abs(loc['y']-y) > 8:
                raise Changed('未站到当前门前，未点击')
            self.io.chat()
            self.io.click_world(x, y-40, near=True)
            deadline, closed = self.clock()+4, False
            while self.clock() < deadline:
                self.same_map()
                messages = self.io.chat()
                all_closed |= any('所有入口已被關閉' in row['text'] for row in messages)
                closed |= any('入口已被關閉' in row['text'] for row in messages)
                if closed:
                    self.report(f'{self.label}：第{number}/4个门已确认关闭')
                    break
                self.io.pause(.1)
            if not closed:
                raise TimeoutError('点击后没有新的关门提示，未计数且不继续下一门')
        if not all_closed:
            raise Changed('未读到所有入口已关闭提示，未去出口')
        self.clear(timeout=15)
        self.portal(1327, 240, teleports=True)

def run(game_exe, stop, report):
    return run_route(game_exe, stop, report, Route)
