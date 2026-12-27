"""Protected key pulses, monster clearing and portal entry."""
from ..actions.background import KEY_PREFLIGHT_ERRORS
from ..windows.desktop import Changed
from ..windows.keyboard import virtual_key


def press(route, key):
    vk = virtual_key(key)
    route.executor.check()
    try:
        route.executor.key(vk, True)
        route.executor.wait(.08)
    finally:
        route.executor.key(vk, False)


def clear_mobs(route, *, next_attack=None, prepare=None):
    """Clear a ready field using its guarded position and live mob count."""
    label = getattr(route, 'label', None) or f'逃脱 · 地图{route.stage_number}'
    started = route.clock()
    deadline = started + 30
    if next_attack is None:
        next_attack = started
    zeros, last_count = 0, None
    route.release()
    try:
        while route.clock() < deadline:
            location, count = route.sample()
            if location['map_id'] != route.map_id or type(count) is not int or count < 0:
                raise Changed('清怪时地图或实时怪物数量无法确认，已停止')
            if prepare is not None and not prepare(location):
                zeros = 0
                continue
            if count != last_count:
                route.report(f'{label}：实时剩余怪物 {count}')
                last_count = count
            zeros = zeros + 1 if count == 0 else 0
            if zeros >= 3:
                return
            if count and route.clock() >= next_attack:
                route.press('f1')
                next_attack = route.clock() + .5
            route.executor.wait(.1)
        raise TimeoutError('30秒内未确认怪物清空，已停止攻击并松键')
    finally:
        route.release()


def clear_and_enter_portal(route, *, approach=None, destinations=None, sweep=False, recover_platform=None):
    """Clear the current field, optionally approach the exit, then confirm a new map."""
    def ready(count):
        if type(count) is not int or count < 0:
            raise Changed('过门前无法确认实时怪物数量，已停止')
        if count:
            route.clear()
            return False
        return True

    try:
        route.clear()
        if approach is not None:
            approach()
        return enter_portal(route, route.portal_x, route.platform_y, ready, destinations=destinations,
                            sweep=sweep, recover_platform=recover_platform)
    finally:
        route.release()


def enter_portal(route, portal_x, platform_y, ready, *, destinations=None, sweep=False, recover_platform=None):
    from .escape import RETURN_MAP
    label = getattr(route, 'label', None) or f'逃脱 · 地图{route.stage_number}'
    name = label.replace(' · ','')
    action = '左右校准X并连续点按上过门' if sweep else '微调X并反复按上过门'
    route.report(f'{label}：{action}')
    deadline, next_up, destination = route.clock()+30, route.clock(), None
    last_block, recoveries = None, 0
    try:
        while route.clock() < deadline:
            location, state = route.sample(other_map=True)
            map_id = location['map_id']
            if map_id == getattr(route,'return_map',RETURN_MAP):
                raise Changed(f'返回{getattr(route,"return_name","逃脱大厅")}，未确认通过{name}')
            if map_id != route.map_id:
                route.release()
                if destinations is not None and map_id not in destinations:
                    raise Changed(f'{name}：实际目的地 {map_id} 不在预期路线内')
                if destination == map_id:
                    return f'{name}已过门，当前地图 {map_id}；脚本停止'
                destination = map_id
            else:
                destination = None
                if abs(location['y']-platform_y) > 8:
                    if recover_platform is None:
                        raise Changed('过门时离开光门平台或飞行状态变化，已停止')
                    if recoveries >= 2:
                        raise Changed(f'{label}：过门时再次离开光门平台，已达恢复上限')
                    route.release()
                    recoveries += 1
                    route.report(f'{label}：过门时离开平台，重新接近出口（{recoveries}/2）')
                    recover_platform()
                    deadline, next_up = route.clock()+30, route.clock()
                    continue
                if not ready(state):
                    route.release()
                    route.executor.wait(.03)
                    continue
                error = portal_x-location['x']
                try:
                    if abs(error) <= 5:
                        route.release()
                    else:
                        route.hold('right' if error > 0 else 'left')
                    if (sweep or abs(error) <= 35) and route.clock() >= next_up:
                        press(route, 'up')
                        next_up = route.clock() + (.12 if sweep else .35)
                except KEY_PREFLIGHT_ERRORS as error:
                    route.release()
                    if last_block is None:
                        route.report(f'{label}：过门发键前已暂停，重新确认地图和站位（{error}）')
                    last_block = error
                    route.executor.wait(.1)
                    continue
                last_block = None
            route.executor.wait(.03)
        reason = f'；最后的发键阻塞：{last_block}' if last_block is not None else ''
        attempt = action if sweep else '微调并重试按上'
        raise TimeoutError(f'{attempt}30秒仍未确认换图，已松键停止{reason}')
    finally:
        route.release()
