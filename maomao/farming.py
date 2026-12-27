"""Periodic attacks in the current field."""
from contextlib import closing, nullcontext
import struct
import time

from .actions.background import BackgroundMovement, MovementBusy, MovementPositionUnknown, MovementSceneChanged
from .chat.native import SnapshotChanged
from .guard.native import CURRENT_STAGE, LOCAL_USER, USER_VTABLE, LocationReader
from .windows.desktop import Cancelled, Changed
from .windows.keyboard import virtual_key


LABEL = '自动刷怪'
ATTACK_INTERVAL = 300
RENEW_INTERVAL = 180
BUFF_SAMPLE_INTERVAL = 60
ATTACK = virtual_key('f1')
RENEW = virtual_key('end')
REINCARNATION_SKILL = 80011261
SUMMON_LIST = 0x19D0
SUMMON_VTABLE = 0x8313F78
GAME_APP = 0x9863A00
GAME_APP_VTABLE = 0x8433B90


class FarmingKeys(BackgroundMovement):
    allow_no_focus = True
    scans = {ATTACK: 0x3B, RENEW: 0xCF}
    direction_keys = ()
    poll_branches = ()


def reincarnation(reader):
    """Read the current character's summon list and the game's 32-bit clock."""
    reader.checkpoint()
    user = reader.qword(reader.base + LOCAL_USER)
    stage = reader.qword(reader.base + CURRENT_STAGE)
    if not user or not stage or reader.qword(user) != reader.base + USER_VTABLE:
        raise SnapshotChanged('未确认轮回所属角色')
    field = reader.qword(stage + 0x1C8)
    header = reader.read(user + SUMMON_LIST, 16)
    node, tail = struct.unpack('<QQ', header)
    visited = {}
    summons = {}
    last = 0
    while node:
        if node in visited or len(visited) >= 128 or node < 0x10000:
            raise SnapshotChanged('召唤物列表尚未稳定')
        link = reader.read(node - 0x20, 0x30)
        following = struct.unpack_from('<Q', link)[0]
        summon = struct.unpack_from('<Q', link, 0x28)[0]
        if not summon:
            raise SnapshotChanged('召唤物指针尚未稳定')
        skill, = struct.unpack('<I', reader.read(summon + 0x40C, 4))
        if skill == REINCARNATION_SKILL:
            if reader.qword(summon) != reader.base + SUMMON_VTABLE:
                raise SnapshotChanged('轮回对象类型已变化')
            timers = reader.read(summon + 0x458, 12)
            summons[summon] = timers
        visited[node] = link
        last, node = node, following + 0x28 if following else 0

    app = reader.qword(reader.base + GAME_APP)
    if not app or reader.qword(app) != reader.base + GAME_APP_VTABLE:
        raise SnapshotChanged('游戏计时器尚未就绪')
    tick, = struct.unpack('<I', reader.read(app + 0x68, 4))
    if (not field or last != tail
            or any(reader.read(node - 0x20, 0x30) != link for node, link in visited.items())
            or any(reader.read(summon + 0x458, 12) != timers
                   or reader.read(summon + 0x40C, 4) != struct.pack('<I', REINCARNATION_SKILL)
                   for summon, timers in summons.items())
            or reader.read(user + SUMMON_LIST, 16) != header
            or reader.qword(reader.base + GAME_APP) != app
            or reader.qword(reader.base + LOCAL_USER) != user
            or reader.qword(reader.base + CURRENT_STAGE) != stage
            or reader.qword(stage + 0x1C8) != field):
        raise SnapshotChanged('轮回读取期间游戏状态已更新')

    active = []
    for timers in summons.values():
        started, expires = struct.unpack('<I4xI', timers)
        duration = (expires - started) & 0xFFFFFFFF
        elapsed = (tick - started) & 0xFFFFFFFF
        if not 0 < duration <= 3_600_000 or elapsed >= 0x80000000:
            raise SnapshotChanged('轮回倒计时超出有效范围')
        if elapsed < duration:
            active.append((expires, duration - elapsed))
    reader.checkpoint()
    return max(active, key=lambda row: row[1], default=None)


def press(reader, key, map_id, character):
    keys = FarmingKeys(reader)
    if keys.map_id != map_id:
        raise MovementSceneChanged('地图已变化，暂缓刷怪按键')
    if reader.character_identity() != character:
        raise Changed('角色已变化，刷怪已停止')
    with keys:
        keys.key(key, True)
        try:
            reader.stop.wait(.08)
        finally:
            keys.key(key, False)


def run(game_exe, stop, report, update_timers, lease, *, lock_map=False):
    with closing(LocationReader(game_exe, stop)) as reader:
        monitor(reader, report, update_timers, lease, lock_map=lock_map)


def monitor(reader, report, update_timers, lease=nullcontext, *, lock_map=False):
    with lease():
        map_id = reader.position()['map_id']
        character = reader.character_identity()
    sample_at = time.monotonic()
    attack_at = attack_attempt = sample_at + ATTACK_INTERVAL
    renew_at = sample_at + RENEW_INTERVAL
    buff_until = None
    status = '待读取'
    previous_expiry = None
    has_baseline = False
    confirm_until = 0
    attack_error = renew_error = None
    report('刷怪已启动，每 5 分钟按 F1，每 3 分钟按 End')
    while not reader.stop.wait(max(0, min(sample_at, attack_attempt, renew_at) - time.monotonic())):
        with lease():
            now = time.monotonic()
            try:
                current_map = reader.position()['map_id']
                current_character = reader.character_identity()
                if current_character[1] != character[1]:
                    raise Changed('角色已变化，刷怪已停止')
                if current_map != map_id:
                    if lock_map:
                        raise Changed(f'已离开指定地图（{map_id} → {current_map}），刷怪已停止')
                    map_id, character = current_map, current_character
                    confirm_until = 0
                    sample_at = now
                elif current_character != character:
                    raise Changed('角色已变化，刷怪已停止')
            except SnapshotChanged:
                if now >= attack_attempt:
                    attack_attempt = now + 1
                if now >= renew_at:
                    renew_at = now + 1
                if now >= sample_at:
                    sample_at = now + BUFF_SAMPLE_INTERVAL
                buff_until, status = None, '读取失败'
                update_timers(attack_at, buff_until, status)
                report('游戏状态暂不可读，等待地图与角色稳定')
                continue
            if now >= attack_attempt:
                try:
                    press(reader, ATTACK, map_id, character)
                except (MovementBusy, MovementPositionUnknown, MovementSceneChanged) as error:
                    if lock_map and isinstance(error, MovementSceneChanged):
                        raise Changed('已离开指定地图，刷怪已停止') from error
                    attack_attempt = now + 1
                    if str(error) != attack_error:
                        attack_error = str(error)
                        report(f'F1 待发送：{attack_error}')
                else:
                    attack_at = attack_attempt = time.monotonic() + ATTACK_INTERVAL
                    attack_error = None
                    report('已发送 F1，下次在 5 分钟后')

            if now < min(sample_at, renew_at):
                update_timers(attack_at, buff_until, status)
                continue
            now = time.monotonic()
            sample_at = now + BUFF_SAMPLE_INTERVAL
            buff_until = None
            expiry = None
            try:
                buff = reincarnation(reader)
            except SnapshotChanged:
                status = '读取失败'
            else:
                status = '生效中' if buff else '未开启'
                if buff:
                    expiry, remaining = buff
                    buff_until = time.monotonic() + remaining / 1000

            if confirm_until:
                if has_baseline and expiry is not None and expiry != previous_expiry and now <= confirm_until:
                    confirm_until = 0
                    report('已从内存确认轮回续上')
                elif now >= confirm_until:
                    confirm_until = 0
                    report('轮回续按未获确认')

            if now >= renew_at:
                try:
                    press(reader, RENEW, map_id, character)
                except (MovementBusy, MovementPositionUnknown, MovementSceneChanged) as error:
                    if lock_map and isinstance(error, MovementSceneChanged):
                        raise Changed('已离开指定地图，刷怪已停止') from error
                    renew_at = time.monotonic() + 1
                    if str(error) != renew_error:
                        renew_error = str(error)
                        report(f'End 待发送：{renew_error}')
                else:
                    sent_at = time.monotonic()
                    renew_at = sent_at + RENEW_INTERVAL
                    renew_error = None
                    has_baseline = status != '读取失败'
                    previous_expiry = expiry
                    confirm_until = sent_at + 10
                    sample_at = sent_at + 1
                    report('已发送 End，等待确认轮回续上')
            if confirm_until:
                sample_at = min(sample_at, confirm_until)
                status = '确认中'
            elif renew_error and buff_until is None:
                status = '待发送'
            update_timers(attack_at, buff_until, status)
    raise Cancelled()
