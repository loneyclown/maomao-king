"""Cover attribution and verification boundaries of the dashboard character card."""
from datetime import datetime
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

from maomao.arcane_park import HANDBOOK_OPTIONS
from maomao.character import CharacterProfile, handbook_text, read_handbook, register_widgets
from maomao.chat.native import SnapshotChanged
from maomao.chat.rewards import RewardLog, boss_totals, parse_entry, trade_totals
from maomao.chat.service import ChatService
from maomao.guard.native import (
    CACHED_CHARACTER_LEVEL, CHARACTER_LEVEL, CHARACTER_STATS, FLIGHT_CONTEXT,
    FLIGHT_CONTEXT_VTABLE, LocationReader,
)
from maomao.ui.bridge import Bridge
from maomao.widgets import CHARACTER_WIDGET, WidgetRegistry


DAY = '2026-11-26'
ROLE = '林雨霞'


def captured(seq, channel, text, *, owner=None, day=DAY, stamp='采集', at='10:47:57'):
    marker = f'[角色={owner}] ' if owner else ''
    return f'[{day} {at}] [{stamp} #{seq}] [{channel}] {marker}{text}\n'


def item(seq, name, count=1, **kwargs):
    return captured(seq, '道具／收益提示', f'已獲得{name} 道具{count} 個。（ 消耗/ 背包 ）', **kwargs)


class RewardTests(unittest.TestCase):
    def test_marshal_dragons_count_three_distinct_stages_and_only_matching_receipts(self):
        def kill(seq, stage, player=ROLE):
            return captured(seq, '公告／任务', f'挑戰-元帥巨龍：由 <{player} > 組成的攻堅隊成功擊殺<元帥巨龍({stage})> 用時<0分0秒>', owner=ROLE)

        stages = ('傑德元帥', '阿朱爾元帥', '史嘉雷元帥')
        rows = [kill(550, stages[0], '其他玩家'), item(551, '不相關道具', owner=ROLE)]
        for index, stage in enumerate(stages):
            seq = 559 + index * 9
            rows.extend([
                kill(seq, stage),
                captured(seq + 1, '公告／任务', f'挑戰-元帥巨龍：玩家【{ROLE}】對BOSS造成的總傷害值為352687270千萬', owner=ROLE),
                item(seq + 2, '吞噬?化核心', 30, owner=ROLE),
                item(seq + 3, '高級卷軸製作', 3, owner=ROLE),
                captured(seq + 4, '物品广播', f'{ROLE} : {{高級卷軸製作}}x3是我從【極限挑戰】- {stage} - 中獲得！', owner=ROLE),
                captured(seq + 5, '挂机提示', '所有技能冷卻已刷新', owner=ROLE),
                item(seq + 6, '不相關道具', owner=ROLE),
            ])
        rows.append(kill(590, stages[2]))
        entries = [parse_entry(row) for row in rows]
        self.assertEqual(boss_totals(entries, ROLE), [
            dict(name=f'元帥巨龍({stage})', kills=1, items={'吞噬?化核心': 30, '高級卷軸製作': 3},
                 key_items={'高級卷軸製作': 3}) for stage in stages
        ])
        self.assertEqual(boss_totals(entries, '其他玩家'), [])

    def test_sync_boss_action_rebuilds_today_from_the_start_without_appending(self):
        def reward(seq, owner, day=DAY):
            return captured(seq, '挂机提示', '【威爾★極限】:恭喜你獲得獨有獎勵!', owner=owner, day=day)

        with tempfile.TemporaryDirectory() as folder, patch('maomao.character.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat(f'{DAY}T21:00:00')
            data = Path(folder)
            path = data / 'chat.log'
            previous = reward(1, ROLE, day='2026-11-25') + reward(2, '其他人') + reward(3, ROLE)
            path.write_bytes(previous.encode('utf-8'))
            registry = WidgetRegistry(data)
            profile = Mock(snapshot=Mock(return_value=(dict(name=ROLE), ('process', 1, ROLE))))
            automation = Mock(status=Mock(return_value=dict(active=True)), handbook_status=Mock(return_value={}))
            register_widgets(registry, profile, Mock(log_file=path), automation)
            snapshot = registry.providers[CHARACTER_WIDGET]['snapshot']

            self.assertEqual(snapshot()['overview']['bosses'][0]['kills'], 1)
            content = previous.replace('角色=其他人', f'角色={ROLE}')
            with path.open('r+b') as stream:
                stream.write(content.encode('utf-8'))
            self.assertEqual(snapshot()['overview']['bosses'][0]['kills'], 1)
            for _ in range(2):
                registry.invoke(CHARACTER_WIDGET, 'sync_boss')
                self.assertEqual(snapshot()['overview']['bosses'][0]['kills'], 2)
            automation.start_handbook.assert_not_called()
            self.assertEqual(path.read_bytes(), content.encode('utf-8'))

    def test_oulala_rewards_count_with_or_without_a_matching_broadcast(self):
        names = ('歐啦啦★極限', '欧拉拉★究極')
        rows = []
        for index, boss in enumerate(names):
            seq = 5 * index + 1
            rows.extend([
                captured(seq, '挂机提示', f'【{boss}】:恭喜你獲得獨有獎勵!', owner=ROLE),
                item(seq + 1, '小型次元的陽光產生器', 4 + index, owner=ROLE),
                captured(seq + 2, '挂机提示', f'【{boss}】:恭喜你獲得額外獎勵!', owner=ROLE),
                item(seq + 3, '夢魘碎片', 2 + index, owner=ROLE),
            ])
        rows.append(captured(10, '物品广播', f'{ROLE} : {{夢魘碎片}}x3是我從[BOSS-歐啦啦★究極]中獲得！', owner=ROLE))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chat.log'
            path.write_text(''.join(rows), encoding='utf-8')
            _, bosses, key_drops = RewardLog(path).read(ROLE, DAY)
        self.assertEqual(bosses, [
            dict(name='歐啦啦★極限', kills=1, items={'小型次元的陽光產生器': 4, '夢魘碎片': 2}, key_items={'夢魘碎片': 2}),
            dict(name='歐啦啦★究極', kills=1, items={'小型次元的陽光產生器': 5, '夢魘碎片': 3}, key_items={'夢魘碎片': 3}),
        ])
        self.assertEqual(key_drops, 5)

    def test_boss_history_does_not_fill_gap_or_duplicate_live_rewards(self):
        boss = '覺醒希拉★普通'
        unique = f'【{boss}】:恭喜你獲得獨有獎勵!'
        extra = f'【{boss}】:恭喜你獲得額外獎勵!'
        broadcast = f'{ROLE} : {{埃蘇武器隨機箱子}}是我從[BOSS-{boss}]中獲得！'
        history = [
            captured(10385, '挂机提示', '開新組隊。', stamp='历史'),
            captured(10386, '挂机提示', f'目前《{ROLE}》造成的傷害為： <0%>', stamp='历史'),
            captured(10387, '挂机提示', unique, owner=ROLE, stamp='历史'),
            item(10388, '挑戰者硬幣', 2, stamp='历史'),
            captured(10389, '挂机提示', extra, stamp='历史'),
            item(10390, '埃蘇武器隨機箱子', stamp='历史'),
            captured(10391, '物品广播', broadcast, stamp='历史'),
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chat.log'
            path.write_text(captured(10385, '挂机提示', '開新組隊。', owner=ROLE) + ''.join(history),
                            encoding='utf-8')
            log = RewardLog(path)
            self.assertEqual(log.read(ROLE, DAY)[1:], ([], 0))
            with path.open('a', encoding='utf-8') as stream:
                stream.write(captured(10392, '系统公告', '恢复采集'))
            self.assertEqual(log.read(ROLE, DAY)[1:], ([], 0))
            with path.open('a', encoding='utf-8') as stream:
                stream.writelines([
                    captured(10393, '挂机提示', unique, owner=ROLE),
                    item(10394, '挑戰者硬幣', 2, owner=ROLE),
                    captured(10395, '挂机提示', extra, owner=ROLE),
                    item(10396, '埃蘇武器隨機箱子', owner=ROLE),
                    captured(10397, '物品广播', broadcast, owner=ROLE),
                    *history,
                ])
            self.assertEqual(log.read(ROLE, DAY)[1:], ([
                dict(name=boss, kills=1, items={'挑戰者硬幣': 2, '埃蘇武器隨機箱子': 1},
                     key_items={'埃蘇武器隨機箱子': 1}),
            ], 1))
            self.assertEqual(log.read('其他玩家', DAY)[1:], ([], 0))

    def test_history_fills_same_role_sequence_gap_with_a_named_boss_reward(self):
        boss = '威爾★極限'
        unique = f'【{boss}】:恭喜你獲得獨有獎勵!'
        extra = f'【{boss}】:恭喜你獲得額外獎勵!'
        damage = f'BOSS-{boss}：玩家【{ROLE}】對BOSS造成的傷害值為1719372653千萬，佔BOSS血量的85%'
        historical = [
            captured(10032, '公告／任务', damage, stamp='历史', at='21:48:58'),
            captured(10033, '挂机提示', '--------------------------------', stamp='历史', at='21:48:58'),
            captured(10034, '挂机提示', unique, stamp='历史', at='21:48:58'),
            item(10035, '高級挑戰者硬幣', 2, stamp='历史', at='21:48:58'),
            captured(10036, '挂机提示', extra, stamp='历史', at='21:48:58'),
            item(10037, '極限隊長~瑪麗的低保的證明', stamp='历史', at='21:48:58'),
        ]
        before = captured(10031, 'BOSS 战报', '--------------------------------', owner=ROLE, at='21:48:47')
        after = captured(10038, '类型 10', f'【VIP】{ROLE} 重置了 1 個BOSS', owner=ROLE, at='21:49:08')
        later = captured(10125, '挂机提示', unique, owner=ROLE, at='21:53:13') + item(
            10126, '高級挑戰者硬幣', 2, owner=ROLE, at='21:53:13')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chat.log'
            for block, count in ((historical, 2), (historical[1:], 1),
                                 ([historical[0].replace(ROLE, '其他玩家'), *historical[1:]], 1)):
                with self.subTest(count=count, first=block[0]):
                    path.write_text(before + ''.join(block), encoding='utf-8')
                    log = RewardLog(path)
                    self.assertEqual(log.read(ROLE, DAY)[1:], ([], 0))
                    with path.open('a', encoding='utf-8') as stream:
                        stream.write(after + later + ''.join(historical))
                    detail = log.read(ROLE, DAY)[1][0]
                    expected_items = {'高級挑戰者硬幣': count * 2}
                    if count == 2:
                        expected_items['極限隊長~瑪麗的低保的證明'] = 1
                    self.assertEqual(detail, dict(name=boss, kills=count, items=expected_items))
                    self.assertEqual(log.read('其他玩家', DAY)[1:], ([], 0))

    def test_history_does_not_assign_personal_rewards_across_different_roles(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chat.log'
            path.write_text(captured(10, '挂机提示', '旧角色', owner=ROLE) +
                            captured(11, '挂机提示', '【覺醒希拉★普通】:恭喜你獲得獨有獎勵!', stamp='历史') +
                            item(12, '挑戰者硬幣', stamp='历史') +
                            captured(13, '挂机提示', '新角色', owner='其他玩家'), encoding='utf-8')
            log = RewardLog(path)
            self.assertEqual(log.read(ROLE, DAY)[1:], ([], 0))
            self.assertEqual(log.read('其他玩家', DAY)[1:], ([], 0))

    def test_history_after_login_sequence_reset_counts_only_once_for_the_named_role(self):
        boss = '歐啦啦★究極'
        unique = f'【{boss}】:恭喜你獲得獨有獎勵!'
        extra = f'【{boss}】:恭喜你獲得額外獎勵!'
        damage = f'BOSS-{boss}：玩家【{ROLE}】對BOSS造成的傷害值為6138134197千萬'
        before = (captured(6524, '挂机提示', '所有技能冷卻已刷新', owner=ROLE, at='15:06:53')
                  + captured(6525, '挂机提示', '所有技能冷卻已刷新', stamp='历史', at='15:07:00'))

        def history(at, login=ROLE):
            return ''.join([
                captured(0, '系统提示', '技能已啟動', stamp='历史', at=at),
                captured(1, '挂机提示', f'上線提醒：<{login}>  您現在的 裝備戰力為：378.856萬', stamp='历史', at=at),
                captured(2, '公告／任务', damage, stamp='历史', at=at),
                captured(3, '挂机提示', unique, stamp='历史', at=at),
                item(4, '小型次元的陽光產生器', 5, stamp='历史', at=at),
                captured(5, '挂机提示', extra, stamp='历史', at=at),
                item(6, '夢魘碎片', 3, stamp='历史', at=at),
            ])

        after = captured(7, '挂机提示', '所有技能冷卻已刷新', owner=ROLE, at='15:15:31')
        replay = (captured(202, '系统公告', '聊天仍在采集', owner=ROLE, at='15:16:00')
                  + history('15:20:00') + captured(7, '系统公告', '继续采集', owner=ROLE, at='15:20:01'))
        live_copy = (captured(2, '公告／任务', damage, owner=ROLE, at='15:22:00')
                     + captured(3, '挂机提示', unique, owner=ROLE, at='15:22:00')
                     + item(4, '小型次元的陽光產生器', 5, owner=ROLE, at='15:22:00')
                     + captured(5, '挂机提示', extra, owner=ROLE, at='15:22:00')
                     + item(6, '夢魘碎片', 3, owner=ROLE, at='15:22:00'))
        expected = ([dict(name=boss, kills=1, items={'小型次元的陽光產生器': 5, '夢魘碎片': 3},
                          key_items={'夢魘碎片': 3})], 3)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chat.log'
            for block, end, result in ((history('15:15:21'), after + replay, expected),
                                       (history('15:15:21'), after + live_copy, expected),
                                       (history('15:15:21', '其他玩家'), after, ([], 0)),
                                       (history('15:15:21'), '', ([], 0))):
                with self.subTest(block=block, end=end):
                    path.write_text(before + block + end, encoding='utf-8')
                    log = RewardLog(path)
                    self.assertEqual(log.read(ROLE, DAY)[1:], result)
                    self.assertEqual(log.read('其他玩家', DAY)[1:], ([], 0))

    def test_highest_dawn_accessory_box_matches_trade_award(self):
        role = '大小姐駕到'
        rows = [
            captured(8427, '类型 1', f'==沙漠貿易==：沙漠旅行家【{role}】本次跑商之旅結束剌 總盈利:102959 貨幣恭喜他吧!!!'),
            captured(8428, '类型 1', '目前最大數量為:474462'),
            item(8429, '最高黎明飾品隨機箱子', owner=role),
            item(8430, '太初之精髓', 30, owner=role),
            captured(8431, '公告／任务', f'沙漠貿易：恭喜玩家【{role}】完成單次沙漠貿易10w目標！並且獲取了神秘禮物！！'),
        ]
        self.assertEqual(trade_totals([parse_entry(row) for row in rows], role),
                         dict(tokens=102959, trips=1, gifts={'最高黎明飾品隨機箱子': 1}, unknown_gifts=0))

    def test_named_announcements_alone_do_not_record_boss_rewards(self):
        announcement = '泡泡 : {鷹眼敦威治長袍}是我從[BOSS-小丑★簡單]中獲得！大家一起恭喜我吧！'
        rows = [
            captured(8459, '物品广播', announcement, owner=ROLE),
            captured(8460, '物品广播', '泡泡 : {另件獎勵}×2 是我從[BOSS-小丑★簡單]中獲得！'),
            captured(8461, '物品广播', '泡泡 : {烤旗魚}x2是我從[高階釣魚]中獲得！'),
            item(8462, '鷹眼敦威治長袍', owner='泡泡'),
            captured(8463, '物品广播', announcement, stamp='历史'),
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chat.log'
            path.write_text(''.join(rows), encoding='utf-8')
            log = RewardLog(path)
            self.assertEqual(log.read('泡泡', DAY)[1:], ([], 0))
            self.assertEqual(log.read(ROLE, DAY)[1:], ([], 0))

    def test_trade_totals_persist_across_ui_clear_and_exclude_history_and_other_days(self):
        end = '==沙漠貿易==：沙漠旅行家【林雨霞】本次跑商之旅結束剌 總盈利:103670 貨幣恭喜他吧!!!'
        award = '沙漠貿易：恭喜玩家【林雨霞】完成單次沙漠貿易10w目標！並且獲取了神秘禮物！！'
        rows = [captured(243, '类型 1', end), captured(244, '类型 1', '目前最大數量為:620337'),
                item(245, '埃蘇武器隨機箱子'), item(246, '太初之精髓', 30),
                captured(247, '公告／任务', award)]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chat.log'
            path.write_text(captured(100, '类型 1', end, day='2026-11-25') +
                            captured(200, '类型 1', end, stamp='历史') +
                            ''.join(rows[:-1]) + rows[-1][:-1], encoding='utf-8')
            log = RewardLog(path)
            self.assertEqual(log.read(ROLE, DAY)[0], dict(tokens=103670, trips=1, gifts={}, unknown_gifts=0))
            with path.open('a', encoding='utf-8') as stream:
                stream.write('\n')
            expected = dict(tokens=103670, trips=1, gifts={'埃蘇武器隨機箱子': 1}, unknown_gifts=0)
            self.assertEqual(log.read(ROLE, DAY)[0], expected)
            self.assertEqual(RewardLog(path).read(ROLE, DAY)[0], expected)
            self.assertEqual(log.read('其他玩家', DAY)[0]['trips'], 0)
            self.assertEqual(log.read(ROLE, '2026-11-27')[0]['trips'], 0)

    def test_personal_boss_rewards_ignore_kill_reports_even_with_matching_name(self):
        boss = '路西德★極限'
        kill = f'BOSS-{boss}：由 <> 組成的攻堅隊成功擊殺<undefined> 用時<-1分-22秒>'
        rows = [
            captured(1, '公告／任务', f'BOSS-威爾★普通：由 <其他玩家> 組成的攻堅隊成功擊殺<威爾★普通>'),
            item(2, '不相關道具', 99, owner=ROLE),
            captured(3, '挂机提示', f'【{boss}】:恭喜你獲得獨有獎勵!', owner=ROLE),
            item(4, '高級挑戰者硬幣', owner=ROLE),
            item(5, '飛升仙丹', 21, owner=ROLE),
            captured(6, '挂机提示', f'【{boss}】:恭喜你獲得額外獎勵!', owner=ROLE),
            item(7, '機器人的燈泡', 4, owner=ROLE),
            item(8, '極限大眼的低保的證明', owner=ROLE),
            captured(9, '公告／任务', kill, owner=ROLE),
            captured(10, 'BOSS 战报', f'[BOSS擊殺]:由 <{ROLE}> 組成的攻堅隊成功擊殺<{boss}>', owner=ROLE),
            item(11, '下一個活動的道具', owner=ROLE),
            captured(12, '公告／任务', f'BOSS-威爾★普通：由 <{ROLE}> 組成的攻堅隊成功擊殺<威爾★普通>', owner=ROLE),
        ]
        entries = [parse_entry(line) for line in rows]
        expected = [dict(name=boss, kills=1, key_items={'機器人的燈泡': 4}, items={
            '高級挑戰者硬幣': 1, '飛升仙丹': 21, '機器人的燈泡': 4, '極限大眼的低保的證明': 1,
        })]
        self.assertEqual(boss_totals(entries, ROLE), expected)
        self.assertEqual(boss_totals(entries, '其他玩家'), [])
        self.assertEqual(boss_totals(entries[:8], ROLE), expected)
        self.assertEqual(trade_totals(entries, ROLE)['trips'], 0)

    def test_swept_bosses_per_reward_group_share_a_timestamp_but_keep_separate_counts(self):
        boss = '戴米安★普通'
        rows = [
            captured(10283, '挂机提示', f'【{boss}】:恭喜你獲得獨有獎勵!', owner=ROLE),
            item(10284, '挑戰者硬幣', owner=ROLE),
            captured(10291, '挂机提示', f'【{boss}】:恭喜你獲得額外獎勵!', owner=ROLE),
            item(10292, '中級卷軸製作', owner=ROLE),
            captured(10294, '挂机提示', '【路西德★普通】:恭喜你獲得獨有獎勵!', owner=ROLE),
            item(10295, '飛升仙丹', 3, owner=ROLE),
            captured(10301, '挂机提示', f'【{boss}】:恭喜你獲得獨有獎勵!', owner=ROLE),
            item(10302, '挑戰者硬幣', owner=ROLE),
            captured(10303, '公告／任务', 'BOSS-黛米安★普通：由 <林雨霞> 組成的攻堅隊成功擊殺<黛米安★普通>'),
            captured(10304, '挂机提示', '【其他Boss★普通】:恭喜你獲得獨有獎勵!'),
            captured(10305, '挂机提示', '【其他Boss★普通】:恭喜你獲得額外獎勵!', owner=ROLE),
        ]
        entries = [parse_entry(line) for line in rows]
        result = {row['name']: row for row in boss_totals(entries, ROLE)}
        self.assertEqual(result, {
            boss: dict(name=boss, kills=2, items={'挑戰者硬幣': 2, '中級卷軸製作': 1}, key_items={'中級卷軸製作': 1}),
            '路西德★普通': dict(name='路西德★普通', kills=1, items={'飛升仙丹': 3}),
        })
        self.assertEqual(boss_totals(entries, '其他玩家'), [])

    def test_boss_key_drops_use_bound_receipts_from_the_same_reward_group(self):
        boss = '路西德★極限'
        rows = [
            captured(100, '挂机提示', f'【{boss}】:恭喜你獲得額外獎勵!', owner=ROLE),
            item(101, '上一組的道具', owner=ROLE),
            captured(102, '挂机提示', f'【{boss}】:恭喜你獲得獨有獎勵!', owner=ROLE),
            item(103, '飛升仙丹', 2, owner=ROLE),
            captured(104, '挂机提示', f'【{boss}】:恭喜你獲得額外獎勵!', owner=ROLE),
            item(105, '聖誕星', 2, owner=ROLE),
            captured(106, '物品广播', f'{ROLE} : {{聖誕星}}x3是我從[BOSS-{boss}]中獲得！', owner=ROLE),
            item(107, '飛升仙丹', 1, owner=ROLE),
            captured(108, '物品广播', f'{ROLE} : {{只在廣播出現}}是我從[BOSS-{boss}]中獲得！', owner=ROLE),
            item(109, '無角色道具'),
            item(110, '其他角色道具', owner='其他玩家'),
        ]
        self.assertEqual(boss_totals([parse_entry(line) for line in rows], ROLE),
                         [dict(name=boss, kills=1, items={'飛升仙丹': 3, '聖誕星': 2}, key_items={'聖誕星': 2})])

    def test_received_random_pool_rewards_count_without_a_broadcast(self):
        rows = [
            captured(319, '挂机提示', '【貝倫★簡單】:恭喜你獲得獨有獎勵!', owner=ROLE),
            item(320, '飛升仙丹', 2, owner=ROLE),
            captured(321, '挂机提示', '【貝倫★簡單】:恭喜你獲得額外獎勵!', owner=ROLE),
            item(322, '飛升仙丹', owner=ROLE),
            captured(323, '挂机提示', '【威爾★極限】:恭喜你獲得獨有獎勵!', owner=ROLE),
            item(324, '高級挑戰者硬幣', 2, owner=ROLE),
            captured(325, '挂机提示', '【威爾★極限】:恭喜你獲得額外獎勵!', owner=ROLE),
            item(326, '女武神之心', owner=ROLE),
            captured(327, '物品广播', f'{ROLE} : {{女武神之心}}是我從[BOSS-威爾★極限]中獲得！', owner=ROLE),
            item(328, '極限隊長~瑪麗的低保的證明', owner=ROLE),
            captured(329, '挂机提示', '【威爾★普通】:恭喜你獲得獨有獎勵!', owner=ROLE),
            captured(330, '挂机提示', '【威爾★普通】:恭喜你獲得額外獎勵!', owner=ROLE),
            item(331, '女武神之心', owner=ROLE),
            item(332, '中級卷軸製作', 4, owner=ROLE),
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chat.log'
            path.write_text(''.join(rows), encoding='utf-8')
            _, bosses, key_drops = RewardLog(path).read(ROLE, DAY)
        self.assertEqual(key_drops, 6)
        self.assertEqual(bosses[0]['items'], {'飛升仙丹': 3})
        self.assertEqual([boss['key_items'] for boss in bosses], [
            {'飛升仙丹': 1}, {'女武神之心': 1}, {'中級卷軸製作': 4},
        ])


class CharacterTests(unittest.TestCase):
    def test_details_window_reuses_provider_and_reopens_same_window(self):
        bridge = Bridge.__new__(Bridge)
        bridge._closing = False
        bridge._character_window = None
        snapshot = Mock(return_value={'overview': {'day': DAY}})
        bridge._widgets = Mock(providers={CHARACTER_WIDGET: {'snapshot': snapshot}})
        window = MagicMock()
        webview = Mock(create_window=Mock(return_value=window))
        with patch.dict('sys.modules', webview=webview):
            self.assertTrue(bridge.open_character_overview()['ok'])
            call = webview.create_window.call_args
            self.assertEqual(Path(call.args[1]).name, 'character-overview.html')
            self.assertEqual((call.kwargs['width'], call.kwargs['height']), (1200, 800))
            self.assertEqual(bridge.character_overview()['data'], snapshot.return_value)
            self.assertIs(bridge._on_character_closing(), False)
            window.hide.assert_called_once()
            self.assertTrue(bridge.open_character_overview()['ok'])
            window.show.assert_called_once()
            webview.create_window.assert_called_once()
            bridge._closing = True
            self.assertFalse(bridge.open_character_overview()['ok'])

    def test_level_matches_two_fields_and_verifies_protected_memory(self):
        reader = LocationReader.__new__(LocationReader)
        reader.base, context, stats = 0x140000000, 0x20000, 0x30000
        reader.checkpoint = Mock()
        reader.character_identity = Mock(return_value=(0x40000, ROLE))
        pointers = {reader.base + FLIGHT_CONTEXT: context, context: reader.base + FLIGHT_CONTEXT_VTABLE,
                    context + CHARACTER_STATS: stats}
        reader.qword = pointers.__getitem__
        # Captured from the online character at level 298 on 2026-11-26.
        values = {stats + CHARACTER_LEVEL: bytes.fromhex('0dc20a1d1956e838a98f253e'),
                  context + CACHED_CHARACTER_LEVEL: struct.pack('<I', 298)}
        reader.read = lambda address, size: values[address][:size]
        self.assertEqual(reader.character_level(), 298)
        values[context + CACHED_CHARACTER_LEVEL] = struct.pack('<I', 299)
        with self.assertRaises(SnapshotChanged):
            reader.character_level()
        # Live sample with the advisory cache empty and a validated level of 299.
        values[context + CACHED_CHARACTER_LEVEL] = bytes(4)
        values[stats + CHARACTER_LEVEL] = bytes.fromhex('423d7a90e3d1834c4d90dac5')
        self.assertEqual(reader.character_level(), 299)
        values[stats + CHARACTER_LEVEL] = bytes(12)
        with self.assertRaisesRegex(SnapshotChanged, '校验失败'):
            reader.character_level()

    def test_profile_discards_a_sample_if_character_switches(self):
        profile = CharacterProfile()
        reader = Mock(process_identity=(1, 1.0))
        reader.character_identity.return_value = (123, ROLE)
        reader.character_level.return_value = 298
        reader.location.side_effect = SnapshotChanged()
        reader.position.return_value = dict(map_id=410004100, x=-10, y=20)
        identity = profile.identity(reader)
        profile.sample(reader, identity)
        self.assertEqual(profile.snapshot()[0]['location'], reader.position.return_value)
        reader.character_identity.return_value = (456, '另一個角色')
        profile.sample(reader, identity)
        self.assertEqual(profile.snapshot(), ({'message': '等待登录角色'}, None))

    def test_monitor_tracks_switch_even_when_chat_capture_is_stopped(self):
        profile = CharacterProfile()
        chat = ChatService(lambda: __file__, profile=CharacterProfile)
        chat.stop()
        names = iter(((123, ROLE), None, (456, '另一個角色')))
        current = next(names)
        snapshots = []
        reader = Mock(process_identity=(1, 1.0))
        reader.location.return_value = dict(map_id=410004100, x=0, y=1)
        reader.character_level.side_effect = [298, 286]

        def identity():
            if current is None:
                raise SnapshotChanged()
            return current

        def next_poll(_):
            nonlocal current
            snapshots.append(profile.snapshot())
            try:
                current = next(names)
            except StopIteration:
                profile._stop.set()

        reader.character_identity.side_effect = identity
        profile.reader_type = Mock(return_value=reader)
        with patch.object(profile._stop, 'wait', side_effect=next_poll):
            profile._run(lambda: __file__)
        self.assertEqual([data.get('name') for data, _ in snapshots], [ROLE, None, '另一個角色'])
        self.assertEqual([data.get('level') for data, _ in snapshots], [298, None, 286])
        self.assertIsNone(snapshots[1][1])
        self.assertFalse(chat.status()['active'])
        reader.close.assert_called_once()

    def test_refresh_uses_system_option_129_and_closes_only_its_own_handbook(self):
        reader = Mock(base=0, process_identity=(1, 1.0))
        reader.character_identity.return_value = (123, ROLE)
        reader.position.return_value = dict(map_id=410004100)
        reader.qword.return_value = 0
        system = {'menu': {'options': ((129, ''),)}}
        text = '★ 每 日 手 冊 ★\n=====\n每日跑環 已完成  極限公園 未完成 (0/\r\n1)'
        page = {'menu': {'options': HANDBOOK_OPTIONS, 'text': text}}
        with patch('maomao.character.GardenReader', return_value=reader), \
                patch('maomao.character.open_system', return_value=system), \
                patch('maomao.character.choose', side_effect=[page, None]) as choose:
            self.assertEqual(handbook_text(read_handbook(__file__, ((1, 1.0), 123, ROLE), threading.Event())),
                             '每日跑環 已完成\n極限公園 未完成 (0/1)')
        self.assertEqual([call.args[2] for call in choose.call_args_list], [129, 10087])
        reader.close.assert_called_once()
