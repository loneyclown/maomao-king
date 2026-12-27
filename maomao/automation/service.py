"""A serial worker for actions, attribute scripts and versioned post-login plans."""
from collections import deque
from contextlib import closing, contextmanager, suppress
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
from queue import Empty, Queue
import threading
import time

from ..storage import JsonStore
from ..notifications import NotificationService
from ..event_log import event
from .. import arcane_park, bounty, daily, extreme_park, farming, garden, mystery_shop
from ..character import handbook_text, read_handbook
from ..chaos.service import ChaosService, SCRIPT_ID as CHAOS_SCRIPT, MEMORY_SCRIPT_ID as CHAOS_MEMORY_SCRIPT
from ..menu_pointer import MenuReader, select_option, selection_block_reason
from ..menu_memory_test import MenuMemoryTestReader
from ..chat.native import SnapshotChanged
from ..guard.native import LocationReader
from ..trade.service import TradeService
from ..trade.circuit import BUILTIN_ID as SEAL_TRADE
from ..trade.stationary import is_seal_route
from ..familiar.script import FamiliarScript, SCRIPT_ID as FAMILIAR_SCRIPT
from ..familiar.input import ForegroundUnavailable, GameForeground, foreground_pid
from ..familiar.cube import ACTION_ID as CUBE_ACTION, CubeReader, CubeExecutor, input_config as cube_input_config
from ..familiar import cube_progress
from ..attributes.service import matcher as attribute_matcher, any_match
from ..party import config as party_config
from ..party import escape, escape_map2, escape_map3, escape_map4, escape_map5, escape_circuit, moo_map1, moo_map2, moo_map3, moo_circuit, moo_direct_circuit
from ..party import dragon_rider, pirate_circuit, pirate_routes
from ..windows.desktop import Cancelled, Changed, Desktop, Frame, path_key
from ..actions.native import Executor
from ..attributes.template_rules import normalize_text
from ..windows.control import Interrupted, TaskStop


DEFAULT={"version":1,"scripts":[],"recovery":{"enabled":False,"delay_seconds":5,"steps":[]}}
LISTENER_KINDS = ('garden', 'mystery_shop', 'bounty')
OPEN_SYSTEM_REQUEST = object()
BACKGROUND_PARTY_CIRCUITS = {module.SCRIPT_ID:module for module in (moo_direct_circuit, pirate_circuit, dragon_rider)}
PARTY_CIRCUITS = (escape_circuit.SCRIPT_ID, moo_circuit.SCRIPT_ID, *BACKGROUND_PARTY_CIRCUITS)


def validate_batch(document, label):
    if not isinstance(document, dict) or not isinstance(document.get("characters"), dict):
        raise ValueError(f"{label}批次进度格式无效")
    for row in document["characters"].values():
        if (not isinstance(row, dict) or not isinstance(row.get("day"), str)
                or type(row.get("maximum")) is not int or type(row.get("settled")) is not int
                or not 0 <= row["settled"] <= row["maximum"]):
            raise ValueError(f"{label}批次进度无效")
    return document


def number(value,low,high,label):
    if type(value) not in (int,float) or not low<=value<=high:
        raise ValueError(label)


def write_checkpoint(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        for delay in (.05, .1, .2, .4, None):
            try:
                temp.replace(path)
                break
            except OSError as error:
                if delay is None or getattr(error, 'winerror', None) not in (5, 32, 33):
                    raise
                time.sleep(delay)
    finally:
        with suppress(OSError):
            temp.unlink(missing_ok=True)


def selected_match_ids(script):
    return script.get("match_ids", [script["match_id"]] if script.get("match_id") else [])


def validate(document):
    if not isinstance(document,dict) or document.get("version")!=1 or not isinstance(document.get("scripts"),list):
        raise ValueError("脚本配置格式无效")
    ids=set()
    if len(document["scripts"])>200:
        raise ValueError("脚本最多 200 个")
    for script in document["scripts"]:
        if not isinstance(script.get("id"),str) or not script["id"] or script["id"] in ids or not script.get("name","").strip():
            raise ValueError("脚本需要唯一 ID 和非空名称")
        ids.add(script["id"])
        script.pop("stable", None)  # Old scripts now stop on the first confirmed match.
        matches = selected_match_ids(script)
        if (not isinstance(script.get("action_id"), str) or not isinstance(matches, list)
                or not 1 <= len(matches) <= 200 or any(not isinstance(key, str) or not key for key in matches)
                or len(set(matches)) != len(matches)):
            raise ValueError("请选择循环动作和匹配规则")
        limits=(("maximum",1,1000000),) if script['action_id']==CUBE_ACTION else (("maximum",1,1000000),("settle_ms",0,600000),("invalid_seconds",1,300))
        if script['action_id']==CUBE_ACTION:
            cube_input_config(script)
        for key,low,high in limits:
            value=script.get(key)
            if type(value) is not int or not low<=value<=high:
                raise ValueError(f"{key} 超出允许范围")
    recovery=document.get("recovery")
    if not isinstance(recovery,dict) or type(recovery.get("enabled")) is not bool:
        raise ValueError("恢复配置无效")
    number(recovery.get("delay_seconds"),0,600,"登入后等待须为 0 到 600 秒")
    steps=recovery.get("steps")
    if not isinstance(steps,list) or len(steps)>100:
        raise ValueError("恢复顺序最多 100 步")
    if recovery["enabled"] and not steps:
        raise ValueError("启用恢复前请添加动作或脚本")
    for step in steps:
        if step.get("kind") not in ("action","script") or not isinstance(step.get("id"),str) or not step["id"]:
            raise ValueError("请选择恢复步骤")
    return document


class AutomationService:
    def __init__(self,data,actions,attributes,gate):
        self.actions,self.attributes,self.gate=actions,attributes,gate
        self.notifications=NotificationService(data)
        self.trade=TradeService(data)
        self.trade_batch_store=JsonStore(data/"trade-batch.json",lambda:dict(characters={}),
                                         lambda document: validate_batch(document, '跑商'))
        self.moo_batch_store=JsonStore(data/"moo-batch.json",lambda:dict(characters={}),
                                       lambda document: validate_batch(document, '姆嗚'))
        self.familiar=FamiliarScript(data)
        self.chaos=ChaosService(data)
        self.heart_demons_store=JsonStore(data/'daily-heart-demons.json',lambda:dict(version=1,selected=[]),daily.validate_heart_demons)
        self.garden_store=JsonStore(data/'garden.json',lambda:dict(version=1,seed_id=None),garden.validate)
        self.shop_store=JsonStore(data/'mystery-shop.json',mystery_shop.defaults,mystery_shop.validate)
        self.store=JsonStore(data/"automation.json",lambda:DEFAULT,validate)
        self.party_entry=party_config.store(data)
        self._dragon_batch=None
        self.checkpoint_path=data/"automation-state.json"
        self.cube_checkpoint_path=data/'cube-progress.json'
        self._cube_checkpoint=None
        self.lock=threading.RLock()
        self._queue=Queue()
        self._shutdown=threading.Event()
        self._cancel=threading.Event()
        self._worker=None
        self._farming_worker=None
        self._farming_lock_map=False
        self._farming_cancel=None
        self._farming_message='每 5 分钟后台按一次 F1'
        self._farming_logs=[]
        self._farming_timers=None
        self._generation=0
        self._phase="idle"
        self._listener_kind=None
        self._message="自动化未运行"
        self._logs=[]
        self._daily_logs=[]
        self._handbook_cache_path=data/'daily-handbook.json'
        self._handbook_day=None
        self._handbooks={}
        self._handbook_request=None
        with suppress(OSError, ValueError):
            cache = json.loads(self._handbook_cache_path.read_text(encoding='utf-8'))
            today = datetime.now().date().isoformat()
            if (isinstance(cache, dict) and cache.get('day') == today
                    and isinstance(cache.get('characters'), dict)):
                self._handbook_day = today
                self._handbooks = {
                    name: result for name, result in cache['characters'].items()
                    if isinstance(result, dict) and isinstance(result.get('text'), str)
                    and isinstance(result.get('message'), str)
                }
        self._garden_config=None
        self._garden_timer=None
        self._garden_next=None
        self._garden_message='自动种菜未启动'
        self._garden_logs=[]
        self._shop_game_exe=None
        self._shop_pending=None
        self._shop_last_refresh=None
        self._shop_message='神秘商店监听未启动'
        self._shop_logs=[]
        self._bounty_game_exe=None
        self._bounty_pending=deque()
        self._bounty_refresh=None
        self._bounty_message='赏金 BOSS 监听未启动'
        self._bounty_logs=[]
        self._last_recognition=None
        self._rounds=0
        self._script=None
        self._menu=None
        self._menu_revision=0
        self._menu_process=None
        self._menu_exe=None
        self._memory_test_snapshot=None
        self._memory_test_character=None
        self._memory_test_window=None
        self._memory_test_mobs=None
        self._memory_test_revision=0
        self._memory_test_request=None
        self._checkpoint=None
        self._seen=[]
        self._armed=self.store.read()["document"]["recovery"]["enabled"]
        if self.checkpoint_path.exists():
            try:
                snapshot=json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
                from ..actions.model import validate_action
                from ..attributes.service import validate as validate_attributes
                validate(dict(version=1,scripts=[snapshot["script"]],recovery=DEFAULT["recovery"]))
                validate_action(snapshot["action"])
                validate_attributes(snapshot["attributes"])
                number(snapshot["rounds"],0,snapshot["script"]["maximum"],"恢复轮数无效")
                if type(snapshot.get("pending_round",False)) is not bool:
                    raise ValueError("待确认轮次格式无效")
                if snapshot.get("pending_round") and snapshot["rounds"]>=snapshot["script"]["maximum"]:
                    raise ValueError("待确认轮次超出上限")
                baseline=snapshot.get("before_signature")
                if baseline is not None and (not isinstance(baseline,list) or not 1<=len(baseline)<=500
                        or any(not isinstance(s,str) or len(s)>4096 for s in baseline)):
                    raise ValueError("旧属性比较内容无效")
                self._checkpoint=snapshot
                self._rounds=snapshot["rounds"]
                self._script={k:snapshot["script"][k] for k in ("id","name","maximum")}
            except (ValueError,KeyError,TypeError,OSError):
                self._logs=[event("已保存进度无法读取，请手动启动脚本")]
        if self.cube_checkpoint_path.exists():
            try:
                self._cube_checkpoint = cube_progress.validate(json.loads(self.cube_checkpoint_path.read_text(encoding='utf-8')))
            except (ValueError, KeyError, TypeError, OSError):
                self._logs.append(event('洗怪怪恢复记录无法读取，请启动新批次'))

    def status(self):
        with self.lock:
            active = self._phase in (*LISTENER_KINDS,"queued","action","washing","trading","familiar","chaos","daily","arcane_park","extreme_park","extreme_park_locate","extreme_park_ticket","heart_demons","escaping","menu","memory_test","handbook","recovering","waiting_login")
            dragon_resume = None
            if not active and self._dragon_batch is not None:
                progress, maximum = self._dragon_batch['progress'], self._dragon_batch['maximum']
                if progress.rounds < maximum and not progress.exhausted:
                    dragon_resume = dict(rounds=progress.rounds, maximum=maximum)
            batch = self._cube_checkpoint if not active else None
            cube_resume = dict(available=max(0, batch['last']['remaining'] - cube_progress.stop_stock(batch))) if batch else None
            return dict(phase=self._phase,message=self._message,logs=self._logs[:],rounds=self._rounds,script=deepcopy(self._script),
                        listener_kind=self._listener_kind,daily_logs=self._daily_logs[:],
                        active=active,dragon_resume=dragon_resume,cube_resume=cube_resume)

    def report(self,phase,message,generation=None):
        with self.lock:
            if generation is not None and generation!=self._generation:
                return
            if (phase,message)!=(self._phase,self._message):
                logs={'garden':self._garden_logs, 'mystery_shop':self._shop_logs,
                      'bounty':self._bounty_logs}.get(self._listener_kind,self._logs)
                entry = event(message)
                logs.append(entry)
                del logs[:-500]
                if logs is self._logs and (self._script or {}).get("type") == "日常":
                    self._daily_logs.append(entry)
                    del self._daily_logs[:-500]
                if phase == 'garden':
                    self._garden_message=message
                elif phase == 'mystery_shop':
                    self._shop_message=message
                elif self._listener_kind == 'bounty' and self._bounty_game_exe is not None and phase != 'queued':
                    self._bounty_message=message
            self._phase,self._message=phase,message

    def require_idle(self):
        if self.status()["active"]:
            raise ValueError("请先停止当前动作、脚本或等待中的恢复任务")
        if self.actions.recorder.snapshot()["state"] in ("recording","countdown"):
            raise ValueError("请先结束录制")

    def load(self):
        return self.store.read()

    def validate_sources(self,document=None,actions=None,attributes=None):
        config=document or self.store.read()["document"]
        action_doc=actions or self.actions.load()["document"]
        attribute_doc=attributes or self.attributes.load()["document"]
        action_ids={a["id"] for a in action_doc["actions"]}
        match_ids={p["id"] for p in attribute_doc["presets"]}
        script_ids={s["id"] for s in config["scripts"]}|{"trade/"+p["id"] for p in self.trade.catalog()}
        for script in config["scripts"]:
            if script["action_id"] not in action_ids | {CUBE_ACTION} or not match_ids.issuperset(selected_match_ids(script)):
                raise ValueError(f"脚本「{script['name']}」引用的动作或匹配规则不存在")
        for step in config["recovery"]["steps"]:
            if step['kind']=='script' and any(s['id']==step['id'] and s['action_id']==CUBE_ACTION for s in config['scripts']):
                raise ValueError('后台洗怪怪方块须手动启动，不能加入重登恢复')
            if step["id"] not in (action_ids if step["kind"]=="action" else script_ids):
                raise ValueError("登入后恢复顺序包含不存在的动作或脚本")

    def save(self,document,revision):
        with self.lock:
            self.require_idle()
            validate(document)
            self.validate_sources(document)
            result=self.store.save(document,revision)
            self._armed=result["document"]["recovery"]["enabled"]
            return result

    def _enqueue(self,kind,value):
        with self.lock:
            if kind != 'garden' and self._garden_config is not None and self._garden_timer is None:
                self._disable_garden('自动种菜任务已被中断')
            self._generation+=1
            self._cancel.set()
            self._cancel=threading.Event()
            generation=self._generation
            self._listener_kind=kind if kind in LISTENER_KINDS else None
            if kind in (*LISTENER_KINDS,"script","cube","action","trade","familiar","escape","chaos","menu","memory_test"):
                self._rounds=0
                self._script=next(({k:s[k] for k in ("id","name","maximum")} for s in self.load()["document"]["scripts"] if s["id"]==value),None) if kind=="script" else None
            if kind=="trade":
                ident, maximum = (value["id"], value["maximum"]) if isinstance(value, dict) else (value, None)
                profile,_=self.trade.profile(ident)
                self._script=dict(id="trade/"+ident,name=profile["name"],type="跑商",maximum=maximum)
            if kind=="familiar":
                self._script=dict(id=FAMILIAR_SCRIPT,name="怪怪开卡",type="怪怪",maximum=self.familiar.prepare()['maximum'])
            if kind=='cube':
                self._script={k:value['script'][k] for k in ('id','name','maximum')}
                self._script['type']='怪怪方块'
                self._rounds=value['rounds']
            if kind=="chaos":
                self._script=dict(id=CHAOS_MEMORY_SCRIPT if value['memory'] else CHAOS_SCRIPT,
                                  name="强混三次 · 内存版" if value['memory'] else "强混三次 · 旧版",
                                  type="强化",maximum=value["max_rounds"])
            if kind=="menu":
                self._script=dict(id=None,name="菜单指针",type="工具",maximum=None)
            if kind=="memory_test":
                self._script=dict(id='tools/memory-test',name="内存测试",type="工具",maximum=None)
            if kind=="handbook":
                self._rounds=0
                self._script=dict(id='tools/handbook',name="同步每日备忘",type="工具",maximum=None)
            if kind=="daily":
                self._rounds=0
                self._script=dict(id=daily.SCRIPT_ID,name="日常 · 跑环",type="日常",maximum=None)
            if kind=="arcane_park":
                self._rounds=0
                self._script=dict(id=arcane_park.SCRIPT_ID,name=arcane_park.LABEL,type="日常",maximum=arcane_park.ROUNDS)
            if kind=="extreme_park":
                self._rounds=0
                self._script=dict(id=extreme_park.SCRIPT_ID,name=extreme_park.LABEL,type="日常",maximum=1)
            if kind=="extreme_park_locate":
                self._rounds=0
                self._script=dict(id=extreme_park.LOCATE_SCRIPT_ID,name=extreme_park.LOCATE_LABEL,type="日常",maximum=None)
            if kind=="extreme_park_ticket":
                self._rounds=0
                self._script=dict(id=extreme_park.TICKET_SCRIPT_ID,name=extreme_park.TICKET_LABEL,type="日常",maximum=1)
            if kind=="heart_demons":
                self._rounds=0
                self._script=dict(id=daily.HEART_DEMONS_SCRIPT_ID,name="日常 · 自动过心魔",type="日常",maximum=None)
            if kind=="escape":
                name={escape.SCRIPT_ID:"逃脱 · 地图1",escape_map2.SCRIPT_ID:"逃脱 · 地图2",
                      escape_map3.SCRIPT_ID:"逃脱 · 地图3",escape_map4.SCRIPT_ID:"逃脱 · 地图4",escape_map5.SCRIPT_ID:"逃脱 · 地图5",
                      escape_circuit.SCRIPT_ID:"逃脱 · 完整循环",moo_map1.SCRIPT_ID:"姆嗚 · 地图1",
                      moo_map2.SCRIPT_ID:"姆嗚 · 地图2（三座雕像）",
                      moo_map3.SCRIPT_ID:"姆嗚 · 地图3",moo_circuit.SCRIPT_ID:"姆嗚 · 完整循环",
                      **{key:module.LABEL for key,module in BACKGROUND_PARTY_CIRCUITS.items()},
                      **pirate_routes.LABELS}[value['script_id']]
                self._script=dict(id=value['script_id'],name=name,type="组队",maximum=value.get('maximum'))
                if value.get('resume'):
                    self._rounds=value['progress'].rounds
            self._last_recognition=None
            self.report("queued","等待执行")
            self._queue.put((generation,self._cancel,kind,value))
            self._ensure_worker()

    def _ensure_worker(self):
        if self._worker is None or not self._worker.is_alive():
            self._worker=threading.Thread(target=self._loop)
            self._worker.start()

    def run_action(self,ident):
        with self.lock:
            self.require_idle()
            self._action(ident)
            self._armed=True
            self._enqueue("action",ident)

    def start_script(self,ident,*,maximum=None):
        with self.lock:
            self.require_idle()
            if maximum is not None:
                if ident != "trade/"+SEAL_TRADE:
                    raise ValueError("只有海豹皮革内置跑商使用此次数设置")
                escape_circuit.validate_maximum(maximum)
            if ident==FAMILIAR_SCRIPT:
                self.familiar.prepare()
                self._armed=False
                self._clear_checkpoint()
                self._enqueue("familiar",ident)
                return
            if ident.startswith("trade/"):
                key=ident.removeprefix("trade/")
                self.trade.profile(key)
                self._armed=True
                self._clear_checkpoint()
                self._enqueue("trade",key if maximum is None else dict(id=key,maximum=maximum))
                return
            snapshot=self._snapshot(ident)
            if snapshot['script']['action_id']==CUBE_ACTION:
                self._armed=False
                self._clear_checkpoint()
                self._enqueue('cube',snapshot)
                return
            self._armed=True
            self._clear_checkpoint()
            self._enqueue("script",ident)

    def resume_cube(self):
        with self.lock:
            self.require_idle()
            batch = self._cube_checkpoint
            if batch is None:
                raise ValueError('没有可恢复的洗怪怪批次')
            snapshot = self._snapshot(batch['id'])
            if snapshot['script']['action_id'] != CUBE_ACTION or cube_progress.configuration_key(snapshot) != batch['configuration']:
                raise ValueError('游戏路径或匹配规则已变化，请恢复原配置后再继续')
            snapshot['script']['maximum'] = batch['maximum']
            snapshot['rounds'] = batch['starting_stock'] - batch['last']['remaining']
            snapshot['cube_resume'] = deepcopy(batch)
            self._armed = False
            self._clear_checkpoint()
            self._enqueue('cube', snapshot)

    def start_chaos(self,game_exe,memory=True):
        with self.lock:
            self.require_idle()
            if type(memory) is not bool:
                raise ValueError("强混实现类型无效")
            config=self.chaos.prepare(game_exe)
            config['memory']=memory
            self._armed=False
            self._clear_checkpoint()
            self._enqueue("chaos",config)

    def start_daily_ring(self, game_exe):
        self._start_foreground_daily('daily',game_exe)

    def handbook_status(self, identity, day):
        with self.lock:
            if identity is None:
                return dict(text='', message='等待确认当前角色')
            result = self._handbooks.get(identity[2], {}) if day == self._handbook_day else {}
            message = result.get('message', '点击「同步」读取今日游戏备忘')
            if self._handbook_request == (identity, day) and (self._script or {}).get('id') == 'tools/handbook':
                if self._phase == 'error':
                    message = '同步失败 · ' + self._message
                elif self._phase in ('queued', 'handbook', 'stopped'):
                    message = self._message
            return dict(text=result.get('text', ''), message=message)

    def start_handbook(self, game_exe, identity):
        with self.lock:
            self.require_idle()
            if not game_exe or not Path(game_exe).is_file():
                raise ValueError('请先在守护设置中选择游戏 EXE')
            self._handbook_request = (identity, datetime.now().date().isoformat())
            self._enqueue('handbook', (game_exe, identity))

    def start_arcane_park(self, game_exe):
        self._start_foreground_daily('arcane_park',game_exe)

    def start_extreme_park(self, game_exe):
        self._start_foreground_daily('extreme_park',game_exe)

    def locate_extreme_park_boss(self, game_exe):
        self._start_foreground_daily('extreme_park_locate',game_exe)

    def start_extreme_park_ticket(self, game_exe):
        self._start_foreground_daily('extreme_park_ticket',game_exe)

    def _start_foreground_daily(self, kind, game_exe):
        with self.lock:
            self.require_idle()
            if not game_exe or not Path(game_exe).is_file():
                raise ValueError('请先在守护设置中选择游戏EXE')
            self._armed=False
            self._clear_checkpoint()
            self._enqueue(kind,game_exe)

    def start_heart_demons(self, game_exe):
        with self.lock:
            self.require_idle()
            if not game_exe or not Path(game_exe).is_file():
                raise ValueError('请先在守护设置中选择游戏EXE')
            selected = self.heart_demons_store.read()['document']['selected']
            if not selected:
                raise ValueError('请先勾选至少一个心魔')
            self._armed=False
            self._clear_checkpoint()
            self._enqueue('heart_demons',dict(game_exe=game_exe,selected=selected))

    def start_farming(self, game_exe, *, lock_map=False):
        with self.lock:
            if type(lock_map) is not bool:
                raise ValueError('指定地图选项无效')
            if self._shutdown.is_set() or self._farming_cancel is not None:
                raise ValueError('自动刷怪已启动或应用正在关闭')
            if not game_exe or not Path(game_exe).is_file():
                raise ValueError('请先在守护设置中选择游戏EXE')
            self._farming_cancel = threading.Event()
            self._farming_lock_map = lock_map
            self._farming_timers = None
            self._farming_log('自动刷怪等待游戏空闲')
            stop = TaskStop(self._farming_cancel, self.gate, self.gate.epoch)
            self._farming_worker = threading.Thread(target=self._run_farming, args=(game_exe, stop, lock_map))
            self._farming_worker.start()

    def stop_farming(self):
        with self.lock:
            if self._farming_cancel is not None:
                self._farming_cancel.set()
                self._farming_timers = None
                self._farming_log('正在停止自动刷怪')

    def farming_status(self):
        with self.lock:
            return dict(active=self._farming_cancel is not None, message=self._farming_message,
                        lock_map=self._farming_lock_map,
                        timers=deepcopy(self._farming_timers), logs=self._farming_logs[:])

    def _farming_log(self, message):
        if message != self._farming_message:
            self._farming_message = message
            self._farming_logs = [*self._farming_logs[-499:], event(message)]

    def _run_farming(self, game_exe, stop, lock_map):
        def report(message):
            with self.lock:
                if not stop.event.is_set():
                    self._farming_log(message)

        def update_timers(attack_at, buff_until, buff_status):
            with self.lock:
                if not stop.event.is_set():
                    self._farming_timers = dict(attack_at=attack_at, buff_until=buff_until, buff_status=buff_status)

        message = '自动刷怪已停止'
        try:
            farming.run(game_exe, stop, report, update_timers, lambda: self._farming_lease(stop), lock_map=lock_map)
        except Cancelled:
            pass
        except Interrupted:
            message = '守护已接管游戏，自动刷怪已停止'
        except Exception as error:
            message = str(error)
        finally:
            with self.lock:
                self._farming_log(message)
                self._farming_timers = self._farming_cancel = None

    @contextmanager
    def _farming_lease(self, stop):
        while True:
            with self._lease(stop):
                if not self.status()['active']:
                    yield
                    return
            if stop.wait(.1):
                raise Cancelled()

    def start_garden(self, game_exe):
        with self.lock:
            self.require_idle()
            if self._shutdown.is_set() or self._garden_config is not None:
                raise ValueError('自动种菜已启动或应用正在关闭')
            if not game_exe or not Path(game_exe).is_file():
                raise ValueError('请先在守护设置选择游戏 EXE')
            seed_id = self.garden_store.read()['document']['seed_id']
            if seed_id is None:
                raise ValueError('请先选择种子并保存设置')
            self._armed = False
            self._clear_checkpoint()
            self._garden_config = dict(game_exe=game_exe, seed_id=seed_id, expected_character=None)
            self._garden_log('自动种菜已启动，开始巡检')
            self._enqueue('garden', self._garden_config)

    def garden_status(self):
        with self.lock:
            settings = self._garden_config or self.garden_store.read()['document']
            return dict(active=self._garden_config is not None, seed_id=settings['seed_id'], next_run=self._garden_next,
                        message=self._garden_message, logs=self._garden_logs[:],
                        can_start=self._garden_config is None and not self.status()['active'])

    def _garden_log(self, message):
        self._garden_message = message
        self._garden_logs = [*self._garden_logs[-499:], event(message)]

    def _disable_garden(self, message):
        if self._garden_timer is not None:
            self._garden_timer.cancel()
        self._garden_timer = self._garden_config = self._garden_next = None
        self._garden_log(message)

    def _schedule_garden(self, delay, message):
        self._garden_next = (datetime.now() + timedelta(seconds=delay)).strftime('%Y-%m-%d %H:%M:%S')
        self._garden_log(f'{message}，下次巡检 {self._garden_next}')
        timer = threading.Timer(delay, lambda: self._garden_due(timer))
        self._garden_timer = timer
        timer.daemon = True
        timer.start()

    def _garden_due(self, timer):
        with self.lock:
            if self._garden_timer is not timer or self._shutdown.is_set():
                return
            try:
                self.require_idle()
                if self.gate.recovering.is_set():
                    raise ValueError('守护正在恢复')
            except ValueError:
                self._schedule_garden(60, '种菜已到期，等待游戏输入空闲')
                return
            self._garden_timer = self._garden_next = None
            self._garden_log('种菜已到期，开始巡检')
            self._enqueue('garden', self._garden_config)

    def stop_garden(self):
        with self.lock:
            if self._garden_config is None:
                return
            if self._garden_timer is None:
                self.stop()
            else:
                self._disable_garden('自动种菜已停止')

    def start_mystery_shop(self, game_exe):
        with self.lock:
            if self._shutdown.is_set() or not game_exe or not Path(game_exe).is_file():
                raise ValueError('请确认应用正在运行且已配置游戏 EXE')
            if self._shop_game_exe is not None:
                return
            self._shop_game_exe=game_exe
            self._shop_pending=dict(process=None)
            self._shop_message='神秘商店已启动，等待首次巡检'
            self._queue_mystery_shop()
            self._ensure_worker()

    def mystery_shop_status(self):
        with self.lock:
            active = self._shop_game_exe is not None
            items = self.shop_store.read()['document']['items'] if active else {}
            watched = sum(rule['enabled'] for rule in items.values())
            next_purchase = mystery_shop.next_refresh(datetime.now(), self._shop_last_refresh) if watched else None
            return dict(active=active, message=self._shop_message, watched_count=watched,
                        logs=self._shop_logs[:],
                        next_purchase=next_purchase.strftime('%Y-%m-%d %H:%M:%S') if next_purchase else None)

    def on_mystery_shop_chat(self, text, process):
        if mystery_shop.REFRESH_NOTICE not in text or process is None:
            return
        with self.lock:
            if not self._shop_game_exe or self._shutdown.is_set():
                return
            self._shop_last_refresh=datetime.now()
            if self._shop_pending is not None:
                return
            if self.status()['active'] and self._listener_kind == 'mystery_shop':
                return
            self._shop_pending=dict(process=process)
            self._shop_message='收到刷新提示，等待巡检'
            self._queue_mystery_shop()
            self._ensure_worker()

    def _queue_mystery_shop(self):
        with self.lock:
            if self._shop_pending is None or self.gate.recovering.is_set() or self._shutdown.is_set():
                return
            try:
                self.require_idle()
            except ValueError:
                return
            request,self._shop_pending=self._shop_pending,None
            try:
                rules=self.shop_store.read()['document']['items']
            except (OSError,ValueError) as error:
                self._shop_message=f'神秘商店配置读取失败：{error}'
                return
            self._shop_message='正在巡检本期商品'
            self._enqueue('mystery_shop',dict(game_exe=self._shop_game_exe, process=request['process'], rules=rules))

    def _disable_mystery_shop(self):
        self._shop_game_exe=self._shop_pending=None
        self._shop_message='神秘商店监听已停止'

    def stop_mystery_shop(self):
        with self.lock:
            self._disable_mystery_shop()
            if self.status()['active'] and self._listener_kind == 'mystery_shop':
                self.stop()

    def start_bounty(self, game_exe):
        with self.lock:
            if self._shutdown.is_set() or not game_exe or not Path(game_exe).is_file():
                raise ValueError('请确认应用正在运行且已配置游戏 EXE')
            if self._bounty_game_exe is not None:
                return
            self._bounty_game_exe = game_exe
            self._bounty_pending.append(None)
            self._bounty_message = '赏金 BOSS 已启动，等待执行首轮'
            self._queue_bounty()
            self._ensure_worker()

    def bounty_status(self):
        with self.lock:
            return dict(active=self._bounty_game_exe is not None, message=self._bounty_message,
                        logs=self._bounty_logs[:],
                        next_refresh=self._bounty_refresh[1] if self._bounty_refresh else None)

    def on_bounty_announcement(self, text, process):
        refresh = bounty.refresh_time(text)
        if refresh is None or process is None:
            return
        with self.lock:
            if self._bounty_game_exe is None or self._shutdown.is_set():
                return
            now = time.monotonic()
            last = self._bounty_refresh
            if last and last[:2] == (process, refresh) and now - last[2] < 600:
                return
            self._bounty_refresh = process, refresh, now
            self._bounty_pending.append(process)
            if not (self._listener_kind == 'bounty' and self.status()['active']):
                self._bounty_message = '收到野外 BOSS 刷新公告，等待执行'
            self._queue_bounty()

    def _queue_bounty(self):
        with self.lock:
            if not self._bounty_pending or self.gate.recovering.is_set() or self._shutdown.is_set():
                return
            try:
                self.require_idle()
            except ValueError:
                return
            process = self._bounty_pending.popleft()
            self._enqueue('bounty', dict(game_exe=self._bounty_game_exe, process=process))

    def _disable_bounty(self):
        if self._bounty_game_exe is None:
            return
        self._bounty_game_exe = self._bounty_refresh = None
        self._bounty_pending.clear()
        self._bounty_message = '赏金 BOSS 监听已停止'

    def stop_bounty(self):
        with self.lock:
            self._disable_bounty()
            if self.status()['active'] and self._listener_kind == 'bounty':
                self.stop()

    def menu_status(self):
        with self.lock:
            state=self.status()
            return dict(active=state['active'],message=state['message'],revision=self._menu_revision,
                        text=self._menu.get('text','') if self._menu else '',
                        options=[dict(id=number,label=label) for number,label in self._menu['options']] if self._menu else [],
                        selection_block_reason=selection_block_reason(self._menu['options']) if self._menu else '',
                        selected_index=self._menu['index'] if self._menu else None)

    def start_menu(self,game_exe,target=None,revision=None):
        with self.lock:
            self.require_idle()
            if not game_exe or not Path(game_exe).is_file():
                raise ValueError('请先在守护设置中选择游戏EXE')
            if target is not None:
                if (type(target) is not int or not self._menu or type(revision) is not int
                        or revision!=self._menu_revision or game_exe!=self._menu_exe
                        or not 0<=target<len(self._menu['options'])):
                    raise ValueError('选项已失效，请重新读取并指定目标')
                if reason := selection_block_reason(self._menu['options']):
                    raise ValueError(reason)
            value=dict(game_exe=game_exe,target=target,menu=deepcopy(self._menu),process=self._menu_process)
            self._menu=None
            self._armed=False
            self._clear_checkpoint()
            self._enqueue('menu',value)

    def memory_test_status(self):
        with self.lock:
            state=self.status()
            active=(self._phase in ('queued','memory_test') and (self._script or {}).get('id')=='tools/memory-test'
                    and not self._cancel.is_set())
            snapshot=self._memory_test_snapshot if active else None
            return dict(active=active,busy=state['active'],message=state['message'],
                        pending=self._memory_test_request is not None,revision=self._memory_test_revision,
                        character=deepcopy(self._memory_test_character) if active else None,
                        window=deepcopy(self._memory_test_window) if active else None,
                        mobs=deepcopy(self._memory_test_mobs) if active else None,
                        text=snapshot['menu']['text'] if snapshot else '',
                        dialog_type=snapshot['menu']['dialog_type'] if snapshot else None,
                        address=hex(snapshot['menu']['identity'][0]) if snapshot else '',
                        buttons=deepcopy(snapshot['buttons']) if snapshot else [],
                        numeric=deepcopy(snapshot.get('numeric')) if snapshot else None,
                        selected_index=snapshot['selected_index'] if snapshot else None,
                        writable=bool(snapshot and snapshot['writable']),
                        confirmable=bool(snapshot and snapshot.get('confirmable')),
                        confirmation_reason=snapshot.get('confirmation_reason','') if snapshot else '')

    def start_memory_test(self,game_exe,*,open_system=False):
        with self.lock:
            self.require_idle()
            if not game_exe or not Path(game_exe).is_file():
                raise ValueError('请先在守护设置中选择游戏EXE')
            self._memory_test_snapshot=None
            self._memory_test_character=None
            self._memory_test_window=None
            self._memory_test_mobs=None
            self._memory_test_request=OPEN_SYSTEM_REQUEST if open_system else None
            self._memory_test_revision+=1
            self._armed=False
            self._clear_checkpoint()
            self._enqueue('memory_test',dict(game_exe=game_exe))

    def open_memory_test_system(self,game_exe):
        with self.lock:
            if not self.memory_test_status()['active']:
                self.start_memory_test(game_exe,open_system=True)
                return
            if self._memory_test_request is not None:
                raise ValueError('上一次测试操作尚未完成')
            self._memory_test_request=OPEN_SYSTEM_REQUEST

    def write_memory_test_selection(self,target,revision,*,confirm=False,quantity=None):
        with self.lock:
            snapshot=self._memory_test_snapshot
            if (self._phase!='memory_test' or self._cancel.is_set() or not snapshot
                    or not snapshot['writable'] or type(target) is not int or not 0<=target<len(snapshot['buttons'])
                    or type(revision) is not int or revision!=self._memory_test_revision
                    or not snapshot['buttons'][target].get('enabled',True)
                    or (confirm and not snapshot.get('confirmable'))
                    or (not confirm and (snapshot['menu']['dialog_type']!=1 or target not in (0,1)))):
                raise ValueError('测试对话已失效或不支持写入，请等待实时刷新')
            numeric = snapshot.get('numeric')
            if numeric is not None and snapshot['buttons'][target]['id'] == 1:
                if type(quantity) is not int or not numeric['minimum'] <= quantity <= numeric['maximum']:
                    raise ValueError('请输入游戏数量范围内的整数')
            elif quantity is not None:
                raise ValueError('当前按钮不接受数量')
            if self._memory_test_request is not None:
                raise ValueError('上一次写入尚未完成')
            self._memory_test_request=(target,revision,deepcopy(snapshot),confirm)
            if quantity is not None:
                self._memory_test_request += (quantity,)

    def stop_memory_test(self):
        with self.lock:
            if self.memory_test_status()['active']:
                self.stop()

    def start_escape(self,game_exe,script_id=escape.SCRIPT_ID,maximum=1):
        with self.lock:
            self.require_idle()
            if script_id not in (escape.SCRIPT_ID,escape_map2.SCRIPT_ID,escape_map3.SCRIPT_ID,escape_map4.SCRIPT_ID,escape_map5.SCRIPT_ID,moo_map1.SCRIPT_ID,moo_map2.SCRIPT_ID,moo_map3.SCRIPT_ID, *PARTY_CIRCUITS, *pirate_routes.ROUTES):
                raise ValueError('请选择有效的组队脚本')
            if not game_exe or not Path(game_exe).is_file():
                raise ValueError('请先在守护设置中选择游戏EXE')
            escape_circuit.validate_maximum(maximum)
            if script_id in PARTY_CIRCUITS:
                party_config.require(self.party_entry.read()["document"],game_exe)
            self._armed=False
            self._clear_checkpoint()
            value=dict(game_exe=game_exe,script_id=script_id)
            if script_id in PARTY_CIRCUITS:
                value['maximum']=maximum
            if script_id == dragon_rider.SCRIPT_ID:
                value['progress']=dragon_rider.CircuitProgress()
                self._dragon_batch=value
            self._enqueue('escape',value)

    def resume_dragon_rider(self, game_exe):
        with self.lock:
            self.require_idle()
            if self.status()['dragon_resume'] is None:
                raise ValueError('没有可以继续的御龙魔批次')
            batch = self._dragon_batch
            if not game_exe or path_key(game_exe) != path_key(batch['game_exe']) or not Path(game_exe).is_file():
                raise ValueError('游戏EXE已变化，请恢复原配置后继续御龙魔')
            party_config.require(self.party_entry.read()['document'],game_exe)
            self._armed=False
            self._clear_checkpoint()
            self._enqueue('escape',dict(batch,resume=True))

    def login_succeeded(self,event):
        config=self.load()["document"]["recovery"]
        if (event.get("type")!="guard.login_succeeded" or event.get("version")!=1 or not config["enabled"]
                or not self._armed):
            return
        token=event.get("event_id")
        with self.lock:
            generation=self._generation
            if not self._armed:
                return
            if token and token in self._seen:
                return
            if token:
                self._seen=[*self._seen[-29:],token]
        try:
            self.validate_sources()
            with self.lock:
                if not self._armed or generation!=self._generation:
                    return
                self._enqueue("recovery",deepcopy(event))
        except (ValueError,RuntimeError,KeyError) as error:
            self.report("error","登入后恢复配置无效："+str(error),generation)

    def stop_runner(self):
        with self.lock:
            if self._listener_kind is None:
                self.stop()

    def stop(self, *, include_garden=False, include_shop=False, include_bounty=False, include_farming=False):
        with self.lock:
            if include_farming:
                self.stop_farming()
            if include_shop:
                self._disable_mystery_shop()
            if include_bounty:
                self._disable_bounty()
            if self._garden_config is not None and (include_garden or self._garden_timer is None):
                self._disable_garden('自动种菜已停止')
            self._generation+=1
            self._cancel.set()
            self._memory_test_snapshot=None
            self._memory_test_character=None
            self._memory_test_window=None
            self._memory_test_mobs=None
            self._memory_test_request=None
            self._memory_test_revision+=1
            self._armed=False
            self.report("stopped","自动化已停止，后续登入恢复已暂停")
            self._clear_checkpoint()

    def shutdown(self):
        with self.lock:
            self._cancel.set()
            self._shutdown.set()
            self.stop_farming()
            self._disable_mystery_shop()
            self._disable_bounty()
            if self._garden_config is not None:
                self._disable_garden('自动种菜已停止')
        self.actions.recorder.finish()

    def close(self):
        self.shutdown()
        if self._worker is not None:
            self._worker.join()
        if self._farming_worker is not None:
            self._farming_worker.join()
        self.actions.recorder.join()

    @contextmanager
    def _lease(self,stop):
        while not self.gate.lock.acquire(timeout=.05):
            if stop.is_set():
                raise Cancelled()
        try:
            if stop.is_set():
                raise Cancelled()
            yield
        finally:
            self.gate.lock.release()

    def _action(self,ident):
        doc=self.actions.load()["document"]
        for action in doc["actions"]:
            if action["id"]==ident:
                return deepcopy(action)
        raise ValueError("找不到动作，请重新选择")

    def _snapshot(self,ident):
        if self._checkpoint and self._checkpoint["script"]["id"]==ident:
            return deepcopy(self._checkpoint)
        config=self.load()["document"]
        script=next((s for s in config["scripts"] if s["id"]==ident),None)
        if script is None:
            raise ValueError("找不到洗属性脚本")
        doc=self.attributes.load()["document"]
        by_id = {preset["id"]: preset for preset in doc["presets"]}
        presets = [by_id.get(key) for key in selected_match_ids(script)]
        if not presets or any(preset is None for preset in presets):
            raise ValueError('找不到匹配规则，请重新选择')
        snapshot = dict(script=deepcopy(script), attributes=doc, preset=deepcopy(presets[0]), rounds=0)
        if len(presets) > 1:
            snapshot["presets"] = deepcopy(presets)
        if script['action_id']==CUBE_ACTION:
            cube_input_config(script)
            return dict(snapshot, action=None, source='memory')
        missing = [preset["name"] for preset in presets if not preset.get("region")]
        if missing:
            raise ValueError("请先为这些匹配规则保存识别区域：" + "、".join(missing))
        return dict(snapshot, action=self._action(script["action_id"]))

    def _save_checkpoint(self,snapshot,generation):
        with self.lock:
            if generation!=self._generation:
                raise Cancelled()
            self._checkpoint=deepcopy(snapshot)
            self._rounds=snapshot["rounds"]
            self._script={k:snapshot["script"][k] for k in ("id","name","maximum")}
            write_checkpoint(self.checkpoint_path, snapshot)

    def _clear_checkpoint(self):
        self._checkpoint=None
        self.checkpoint_path.unlink(missing_ok=True)

    def _loop(self):
        import pythoncom
        pythoncom.CoInitialize()
        try:
            while not self._shutdown.is_set():
                try:
                    generation,cancel,kind,value=self._queue.get(timeout=.1)
                except Empty:
                    self._queue_mystery_shop()
                    self._queue_bounty()
                    continue
                if generation!=self._generation:
                    continue
                stop=TaskStop(cancel,self.gate,self.gate.epoch)
                try:
                    with self._lease(stop):
                        if kind=="handbook":
                            game_exe, identity = value
                            self.report('handbook','正在同步游戏备忘…',generation)
                            started = datetime.now().date()
                            text = handbook_text(read_handbook(game_exe, identity, stop))
                            now = datetime.now()
                            if now.date() != started:
                                raise Changed('同步期间日期已更新，请重新同步')
                            with self.lock:
                                if generation != self._generation or stop.is_set():
                                    raise Cancelled()
                                day = now.date().isoformat()
                                if day != self._handbook_day:
                                    self._handbook_day = day
                                    self._handbooks.clear()
                                self._handbooks[identity[2]] = dict(text=text, message=now.strftime('已同步 %H:%M:%S'))
                                try:
                                    write_checkpoint(self._handbook_cache_path, dict(day=day, characters=self._handbooks))
                                except OSError as error:
                                    raise OSError(f'备忘已读取，缓存保存失败：{error}') from error
                                self.report('complete','已同步游戏备忘',generation)
                            continue
                        if kind=="memory_test":
                            message=self._run_memory_test(value,stop,generation)
                            self.report("complete",message,generation)
                            continue
                        if kind=="menu":
                            message=self._run_menu(value,stop,generation)
                            self.report("complete",message,generation)
                            continue
                        if kind=="trade":
                            if isinstance(value, dict):
                                message=self._run_trade(value["id"],stop,generation,maximum=value["maximum"])
                            else:
                                message=self._run_trade(value,stop,generation)
                            self.report("complete",message,generation)
                            continue
                        if kind=="familiar":
                            message=self._run_familiar(stop,generation)
                            self.report("complete",message,generation)
                            continue
                        if kind=='cube':
                            message=self._run_cube(value,stop,generation)
                            self.report('complete',message,generation)
                            continue
                        if kind=="chaos":
                            message=self._run_chaos(value,stop,generation)
                            self.report("complete",message,generation)
                            continue
                        if kind=='daily':
                            self.report('daily','正在读取跑环任务',generation)
                            rounds, reason = daily.run(value,stop,lambda text:self.report('daily',text,generation))
                            with self.lock:
                                if generation == self._generation and not stop.is_set():
                                    self._rounds = rounds
                                    self.report('complete',f'跑环已停止，本次完成 {rounds} 环。{reason}',generation)
                            continue
                        if kind in ('heart_demons','arcane_park','extreme_park','extreme_park_locate','extreme_park_ticket'):
                            def completed(count):
                                with self.lock:
                                    if generation != self._generation or stop.is_set():
                                        raise Cancelled()
                                    self._rounds = count
                            def progress(text):
                                self.report(kind,text,generation)
                            if kind=='extreme_park_ticket':
                                progress(f'正在准备{extreme_park.TICKET_LABEL}')
                                message = extreme_park.run_ticket(value,stop,progress,completed)
                            elif kind=='extreme_park_locate':
                                progress('正在读取极限公园正场')
                                message = extreme_park.locate_boss(value,stop,progress)
                            elif kind in ('arcane_park','extreme_park'):
                                park = arcane_park if kind=='arcane_park' else extreme_park
                                progress(f'正在准备{park.LABEL}')
                                message = park.run(value,stop,progress,completed)
                            else:
                                progress('正在读取心魔选择界面')
                                message = daily.run_heart_demons(value['game_exe'],value['selected'],stop,progress,completed)
                            with self.lock:
                                if generation == self._generation and not stop.is_set():
                                    self.report('complete',message,generation)
                            continue
                        if kind=='garden':
                            self.report('garden','正在进入种菜主界面',generation)
                            message, delay, character = garden.run(value['game_exe'], value['seed_id'], stop,
                                lambda text:self.report('garden',text,generation), expected_character=value['expected_character'])
                            with self.lock:
                                if generation == self._generation and not stop.is_set():
                                    value['expected_character'] = character
                                    self._schedule_garden(delay, message)
                                    self.report('complete',self._garden_message,generation)
                            continue
                        if kind=='mystery_shop':
                            self.report(kind,'正在打开神秘商店',generation)
                            message=mystery_shop.run(value['game_exe'],value['rules'],value['process'],stop,
                                                     lambda text:self.report(kind,text,generation),store=self.shop_store)
                            self.report('complete',message,generation)
                            continue
                        if kind == 'bounty':
                            self.report(kind, '正在打开赏金 BOSS 名单', generation)
                            message = bounty.run(value['game_exe'], value['process'], stop,
                                                 lambda text: self.report(kind, text, generation))
                            self.report('complete', message, generation)
                            continue
                        if kind=="escape":
                            options={key: value[key] for key in ('maximum','progress','resume') if key in value}
                            message=self._run_escape(value['game_exe'],stop,generation,value['script_id'],**options)
                            self.report("complete",message,generation)
                            continue
                        if kind=="recovery":
                            self._recover(value,stop,generation)
                        else:
                            exe=(self.attributes if kind=="script" else self.actions).load()["document"]["game_exe"]
                            desktop=Desktop(exe,stop)
                            desktop.activate()
                            executor=Executor(desktop,stop)
                            executor.frame=desktop.frame()
                            executor.expected=executor.frame.identity
                            executor.wait(3)
                            if kind=="action":
                                self.report("action","正在执行动作",generation)
                                executor.play(self._action(value),lambda i,n:self.report("action",f"动作步骤 {i}/{n}",generation))
                            else:
                                self._wash(self._snapshot(value),executor,generation)
                        self.report("complete","执行完成",generation)
                except Interrupted as error:
                    self.report("stopped" if kind in (*LISTENER_KINDS,"cube","familiar","escape","chaos","daily","arcane_park","extreme_park","extreme_park_locate","extreme_park_ticket","heart_demons","menu","memory_test","handbook") else "waiting_login",str(error),generation)
                except Cancelled:
                    self.report("stopped","自动化已停止",generation)
                except Changed as error:
                    waiting=kind not in (*LISTENER_KINDS, 'handbook') and self._checkpoint is not None and self.load()["document"]["recovery"]["enabled"]
                    self.report("waiting_login" if waiting else "error",str(error),generation)
                except Exception as error:
                    self.report("error",str(error),generation)
                finally:
                    with self.lock:
                        if kind not in ('menu','memory_test','handbook') and generation == self._generation and not cancel.is_set():
                            state = self.status()
                            if kind == 'garden' and self._garden_config is not None and state['phase'] != 'complete':
                                self._disable_garden(state['message'])
                            if kind == 'mystery_shop' and self._shop_game_exe is not None:
                                self._shop_message=state['message']
                            if kind not in LISTENER_KINDS and state["phase"] in ("complete", "error", "waiting_login", "stopped"):
                                name = (state["script"] or {}).get("name", "恢复流程" if kind == "recovery" else "动作")
                                self.notifications.result(name, ("任务完成：" if state["phase"] == "complete" else "任务中断：") + state["message"],
                                                          None if kind in ('cube', 'extreme_park_locate') else state["rounds"])
        finally:
            pythoncom.CoUninitialize()

    def _run_menu(self,config,stop,generation):
        self.report('menu','正在读取对话框文字及选项' if config['target'] is None else '正在移动菜单指针',generation)
        reader=MenuReader(config['game_exe'],stop)
        executor=None
        try:
            if config['target'] is None:
                result=reader.read_menu()
            else:
                if reader.process_identity!=config['process']:
                    raise Changed('游戏进程已更换，请重新读取菜单')
                desktop=Desktop(config['game_exe'],stop)
                desktop.activate()
                if desktop.identity[1:]!=reader.process_identity:
                    raise Changed('游戏窗口与读取进程不同')
                frame=desktop.frame()
                executor=Executor(desktop,stop,expected=frame.identity)
                executor.frame=frame
                result=select_option(reader,config['menu'],config['target'],executor)
            with self.lock:
                if generation!=self._generation or stop.is_set():
                    raise Cancelled()
                self._menu=result
                self._menu_revision=generation
                self._menu_process=reader.process_identity
                self._menu_exe=config['game_exe']
            if result['index'] is None:
                return '已读取普通文本，当前对话框没有可选项目'
            number,label=result['options'][result['index']]
            label=label or f'图片选项（编号 {number}）'
            return f"已读取 {len(result['options'])} 个选项，当前选中：{label}" if config['target'] is None else f'已选中：{label}（未按回车）'
        finally:
            try:
                if executor is not None:
                    executor.release_all()
            finally:
                reader.close()

    def _run_memory_test(self,config,stop,generation):
        self.report('memory_test','正在读取游戏状态（只读）',generation)
        reader=MenuMemoryTestReader(config['game_exe'],stop)
        def check():
            if generation!=self._generation or stop.is_set():
                raise Cancelled()
        shortcut_error=None
        try:
            while True:
                check()
                try:
                    name=reader.character_name()
                except (SnapshotChanged,ValueError):
                    name=None
                try:
                    location=reader.location()
                except (SnapshotChanged,ValueError):
                    try:
                        location=reader.position()
                    except (SnapshotChanged,ValueError):
                        location=None
                try:
                    window=reader.window_geometry()
                except (Changed, SnapshotChanged, OSError, ValueError) as error:
                    window=dict(error=str(error))
                try:
                    mobs = reader.mobs(expected_map_id=location['map_id']) if location else None
                except (SnapshotChanged, ValueError) as error:
                    mobs = dict(error=str(error))
                with self.lock:
                    check()
                    self._memory_test_mobs=mobs
                    self._memory_test_character=dict(name=name,location=location)
                    self._memory_test_window=window
                    opening=self._memory_test_request is OPEN_SYSTEM_REQUEST
                if opening:
                    try:
                        origin=daily.wait_for_map(reader,lambda _:True,'未确认当前地图')
                        snapshot=garden.open_system(reader,None,retry_map=origin)
                    except (SnapshotChanged,Changed,TimeoutError,ValueError) as error:
                        shortcut_error=f'后台打开系统失败：{error}'
                        self.report('memory_test',shortcut_error,generation)
                    else:
                        shortcut_error=None
                        with self.lock:
                            check()
                            self._memory_test_snapshot=deepcopy(snapshot)
                            self._memory_test_revision+=1
                            self.report('memory_test','已后台打开系統功能菜单（继续实时读取）',generation)
                    finally:
                        with self.lock:
                            if generation==self._generation:
                                self._memory_test_request=None
                    continue
                try:
                    snapshot=reader.read_buttons()
                except (SnapshotChanged,ValueError,UnicodeError) as error:
                    with self.lock:
                        check()
                        if self._memory_test_snapshot is not None:
                            self._memory_test_revision+=1
                        self._memory_test_snapshot=None
                        if self._memory_test_request is not OPEN_SYSTEM_REQUEST:
                            self._memory_test_request=None
                        self.report('memory_test',shortcut_error or f'等待可识别对话：{error}（未写入）',generation)
                else:
                    with self.lock:
                        check()
                        if snapshot!=self._memory_test_snapshot:
                            self._memory_test_snapshot=deepcopy(snapshot)
                            self._memory_test_revision+=1
                            self.report('memory_test',shortcut_error or '正在实时读取对话按钮（只读）',generation)
                        request=self._memory_test_request
                        if request is OPEN_SYSTEM_REQUEST:
                            continue
                        if request and (request[1]!=self._memory_test_revision or request[2]!=snapshot):
                            self._memory_test_request=None
                            request=None
                            self.report('memory_test','对话状态已变化，已取消过期写入请求',generation)
                    if request:
                        check()
                        shortcut_error=None
                        if request[3]:
                            if len(request) == 5:
                                reader.submit_button(request[2],request[0],quantity=request[4])
                            else:
                                reader.submit_button(request[2],request[0])
                            button=request[2]['buttons'][request[0]]
                            label=button['label'] or f"图片选项（编号 {button['id']}）"
                            if len(request) == 5:
                                label += f'，数量 {request[4]}'
                            with self.lock:
                                check()
                                self._memory_test_snapshot=None
                                self._memory_test_revision+=1
                                self._memory_test_request=None
                                self.report('memory_test',f'已提交一次：{label}；继续只读监测后续对话，不自动连点',generation)
                        else:
                            result,written=reader.write_selection(request[2],request[0])
                            with self.lock:
                                check()
                                self._memory_test_snapshot=deepcopy(result)
                                self._memory_test_revision+=1
                                self._memory_test_request=None
                                label=result['buttons'][request[0]]['label']
                                self.report('memory_test',f'已写入选择索引并复读确认：{label}（未提交对话）' if written
                                            else f'当前已选中：{label}，无需写入（未提交对话）',generation)
                if stop.wait(.25):
                    raise Cancelled()
        finally:
            reader.close()
            with self.lock:
                if generation==self._generation:
                    self._memory_test_snapshot=None
                    self._memory_test_character=None
                    self._memory_test_window=None
                    self._memory_test_mobs=None
                    self._memory_test_request=None
                    self._memory_test_revision+=1

    def _wait_for_dragon_focus(self,stop,generation):
        previous = 0
        while True:
            if stop.wait(.25) or generation!=self._generation:
                raise Cancelled()
            try:
                current = foreground_pid(allow_empty=True)
            except ForegroundUnavailable:
                current = 0
            if current and current==previous:
                return
            previous = current

    def _run_escape(self,game_exe,stop,generation,script_id=escape.SCRIPT_ID,*,maximum=1,progress=None,resume=False):
        checkpoint = None
        character = None

        def report(message):
            self.report('escaping',message,generation)

        def restore_moo_count(name):
            nonlocal checkpoint, character
            with self.lock:
                if generation!=self._generation or stop.is_set():
                    raise Cancelled()
                character = name
                day = datetime.now().date().isoformat()
                checkpoint = self.moo_batch_store.read()
                characters = checkpoint['document']['characters']
                previous = characters.get(character)
                if (previous and previous['day'] == day and previous['maximum'] == maximum
                        and previous['settled'] < maximum):
                    self._rounds = previous['settled']
                else:
                    characters[character] = dict(day=day, maximum=maximum, settled=0)
                    checkpoint = self.moo_batch_store.save(checkpoint['document'], checkpoint['revision'])
                    self._rounds = 0
                return self._rounds

        def completed(count):
            nonlocal checkpoint
            with self.lock:
                if generation!=self._generation or stop.is_set():
                    raise Cancelled()
                if checkpoint is not None:
                    checkpoint['document']['characters'][character]['settled'] = count
                    checkpoint = self.moo_batch_store.save(checkpoint['document'], checkpoint['revision'])
                self._rounds=count

        entry = (party_config.require(self.party_entry.read()["document"],game_exe)
                 if script_id in PARTY_CIRCUITS else None)
        if script_id in BACKGROUND_PARTY_CIRCUITS or script_id in pirate_routes.ROUTES:
            if stop.wait(3):
                raise Cancelled()
            if script_id == moo_direct_circuit.SCRIPT_ID:
                return moo_direct_circuit.run(game_exe,stop,report,entry=entry,maximum=maximum,
                                              completed=completed,restore_count=restore_moo_count)
            if script_id == dragon_rider.SCRIPT_ID and progress is not None:
                with self.lock:
                    if generation!=self._generation or stop.is_set():
                        raise Cancelled()
                    self._rounds=progress.rounds
                last_rounds, attempts = progress.rounds, 0
                while True:
                    try:
                        return dragon_rider.run(game_exe,stop,report,entry=entry,maximum=maximum,
                                                completed=completed,progress=progress,resume=resume)
                    except dragon_rider.RETRYABLE_INTERRUPTS as error:
                        if progress.reward == 'submitting':
                            raise
                        if isinstance(error, ForegroundUnavailable) and (isinstance(error, GameForeground) or progress.identity):
                            report('窗口焦点切换，已松键，正在交接御龙魔输入')
                            self._wait_for_dragon_focus(stop,generation)
                            report('窗口焦点已稳定，核对御龙魔进度后继续')
                            resume = True
                            continue
                        if progress.rounds != last_rounds:
                            last_rounds, attempts = progress.rounds, 0
                        if attempts >= 3:
                            raise Changed(f'御龙魔本轮已自动恢复 3 次，请检查后手动继续：{error}') from error
                        attempts += 1
                        report(f'御龙魔暂时中断，5 秒后自动继续（本轮 {attempts}/3）：{error}')
                        if stop.wait(5) or generation!=self._generation:
                            raise Cancelled()
                        resume = True
            if script_id in BACKGROUND_PARTY_CIRCUITS:
                return BACKGROUND_PARTY_CIRCUITS[script_id].run(game_exe,stop,report,entry=entry,
                                                                maximum=maximum,completed=completed)
            return pirate_routes.ROUTES[script_id].run(game_exe,stop,report)
        route={escape.SCRIPT_ID:escape,escape_map2.SCRIPT_ID:escape_map2,
               escape_map3.SCRIPT_ID:escape_map3,escape_map4.SCRIPT_ID:escape_map4,escape_map5.SCRIPT_ID:escape_map5,
               escape_circuit.SCRIPT_ID:escape_circuit,moo_map1.SCRIPT_ID:moo_map1,moo_map2.SCRIPT_ID:moo_map2,moo_map3.SCRIPT_ID:moo_map3,moo_circuit.SCRIPT_ID:moo_circuit}[script_id]
        desktop=Desktop(game_exe,stop)
        desktop.activate()
        frame=desktop.frame()
        executor=Executor(desktop,stop,expected=frame.identity)
        executor.frame=frame
        executor.party_entry=entry
        executor.allow_window_resize=True
        try:
            executor.wait(3)
            if script_id in PARTY_CIRCUITS:
                return route.run(game_exe,executor,stop,report,maximum=maximum,completed=completed)
            return route.run(game_exe,executor,stop,report)
        finally:
            executor.release_all()

    def _run_chaos(self,config,stop,generation):
        def progress(rounds):
            with self.lock:
                if generation!=self._generation:
                    raise Cancelled()
                self._rounds=rounds
        if config['memory']:
            if stop.wait(3):
                raise Cancelled()
            return self.chaos.run_memory(config,stop,
                                         lambda message:self.report("chaos",message,generation),progress)
        desktop=Desktop(config["game_exe"],stop)
        desktop.activate()
        frame=Frame(None,desktop.identity,desktop.bounds(),desktop.foreground())
        executor=Executor(desktop,stop,expected=frame.identity)
        executor.frame=frame
        try:
            executor.wait(3)
            return self.chaos.run(config,desktop,executor,stop,
                                  lambda message:self.report("chaos",message,generation),progress)
        finally:
            executor.release_all()

    def _run_familiar(self,stop,generation):
        config=self.familiar.prepare()
        def report(message):self.report('familiar',message,generation)
        def progress(opened):
            with self.lock:
                if generation!=self._generation:raise Cancelled()
                self._rounds=opened//10
                self.report('familiar',f"本次已开 {opened}/{config['maximum']} 张（{self._rounds} 轮）",generation)
        return self.familiar.run(config,stop,report,progress)

    def _run_cube(self,snapshot,stop,generation):
        script=snapshot['script']
        batch = dict(version=2, id=script['id'], maximum=script['maximum'],
                     configuration=cube_progress.configuration_key(snapshot))
        resume = snapshot.get('cube_resume')
        presets = snapshot.get('presets', [snapshot['preset']])
        compiled = [(preset, attribute_matcher(snapshot['attributes'], preset)) for preset in presets]
        self.report('washing', '恢复洗怪怪：3秒后核对原目标和库存' if resume else '后台洗怪怪方块：3秒后读取当前属性', generation)
        if stop.wait(3):
            raise Cancelled()
        reader=CubeReader(snapshot['attributes']['game_exe'],stop)
        try:
            executor=CubeExecutor(reader,cube_input_config(script))
            current = executor.stable_result() if resume else executor.observe(reader.poll)
            if resume:
                settled = None
                if resume['pending'] and cube_progress.result_key(current) == resume['last']:
                    settled = executor.wait_for_old_confirmation(current, lambda: self.report(
                        'washing', '发现尚未提交的旧确认框。请在游戏里点取消，助手会核对扣量后继续。', generation))
                    if settled is not None:
                        current = settled
                cube_progress.check_resume(resume, current, old_dialog_resolved=settled is not None)
            batch['starting_stock'] = resume['starting_stock'] if resume else current['remaining']
            stop_at = cube_progress.stop_stock(batch)

            def matches(current):
                if stop.is_set() or generation!=self._generation:
                    raise Cancelled()
                rows=[dict(raw_text=o['text'],confidence=1.0) for o in current['options']]
                result = any_match(dict(engine.evaluate(rows), preset=preset) for preset, engine in compiled)
                self._recognition_log(snapshot,dict(result,rows=rows),generation)
                if not result['valid'] or result.get('decidable') is False:
                    raise ValueError('内存词条无法按所选规则判断，已停止：'+result.get('reason',''))
                return result['passed']

            def save(current, *, pending=False):
                with self.lock:
                    if generation != self._generation or stop.is_set():
                        raise Cancelled()
                    checkpoint = dict(batch, last=cube_progress.result_key(current), pending=pending)
                    try:
                        write_checkpoint(self.cube_checkpoint_path, checkpoint)
                    except OSError as error:
                        phase = '本轮确认尚未提交' if pending else '本轮不会重发'
                        raise OSError(f'洗怪怪进度保存失败（{phase}）：{error}') from error
                    self._cube_checkpoint = checkpoint
                    stock = snapshot['cube_stock'] = current['remaining']
                    snapshot['rounds'] = self._rounds = batch['starting_stock'] - stock
                    if self._script and self._script.get('type') == '怪怪方块':
                        self._script.update(cube_stock=stock, cube_available=max(0, stock - stop_at))

            def inventory(current):
                stock = current['remaining']
                return f'方块库存 {stock} 个，本批还可用 {max(0, stock - stop_at)} 个'

            def progress(current):
                save(current)
                self.report('washing', f'后台洗怪怪，{inventory(current)}', generation)

            save(current)
            label = '已恢复洗怪怪' if resume else '后台洗怪怪已启动'
            self.report('washing', f'{label}，{inventory(current)}，停止库存 {stop_at} 个', generation)
            result = executor.run(stop_at, matches, progress, current=current,
                                  before_confirm=lambda original: save(original, pending=True))
            with self.lock:
                if generation != self._generation or stop.is_set():
                    raise Cancelled()
                self.cube_checkpoint_path.unlink(missing_ok=True)
                self._cube_checkpoint = None
            outcome = '属性达标' if result['matched'] else '已到本批停止库存'
            return f"{outcome}，方块库存 {result['result']['remaining']} 个"
        finally:
            reader.close()

    def _run_trade(self,ident,stop,generation,desktop=None,*,maximum=None):
        profile,exe=self.trade.profile(ident)
        desktop=desktop or Desktop(exe,stop)
        if not is_seal_route(profile):
            desktop.activate()
            frame=desktop.frame()
            executor=Executor(desktop,stop,expected=frame.identity)
            executor.frame=frame
            executor.wait(3)
        with self.lock:
            if generation!=self._generation:raise Cancelled()
            self._script=dict(id="trade/"+ident,name=profile["name"],type="跑商",maximum=maximum)
            self._rounds=0
        def report(**values):
            with self.lock:
                if generation == self._generation:
                    if "book_cash" in values:
                        self._script["book_cash"] = values["book_cash"]
                    if "resumed_trips" in values:
                        self._rounds = values["resumed_trips"]
                    self.report("trading",values["task"],generation)
        def completed():
            with self.lock:
                if generation!=self._generation:raise Cancelled()
                self._rounds+=1
                self.report("trading",f"跑商完成 {self._rounds} 趟（已确认卖出）",generation)
        self.report("trading","正在运行跑商："+profile["name"],generation)
        if ident != SEAL_TRADE:
            return self.trade.run(profile,desktop,stop,report,completed)
        total = maximum or 1
        first = 0
        checkpoint = None
        if maximum is not None:
            with closing(LocationReader(exe,stop)) as reader:
                character = reader.character_name()
            day = datetime.now().date().isoformat()
            checkpoint = self.trade_batch_store.read()
            batches = checkpoint["document"]["characters"]
            previous = batches.get(character)
            if (previous and previous["day"] == day and previous["maximum"] == total
                    and previous["settled"] < total):
                first = previous["settled"]
                if first:
                    self.report("trading",f"跑商 · 继续原批次，已结算 {first}/{total} 轮",generation)
            else:
                batches[character] = dict(day=day, maximum=total, settled=0)
                checkpoint = self.trade_batch_store.save(checkpoint["document"],checkpoint["revision"])
        settled = False

        def confirm_settlement():
            nonlocal settled, checkpoint
            if checkpoint is not None:
                checkpoint["document"]["characters"][character]["settled"] = index+1
                checkpoint = self.trade_batch_store.save(checkpoint["document"],checkpoint["revision"])
            settled = True

        for index in range(first,total):
            with self.lock:
                if stop.is_set() or generation != self._generation:
                    raise Cancelled()
                self._script.update(settled_rounds=index, maximum=total, book_cash=None)
                self._rounds = 0
                self.report("trading",f"跑商 · 开始第 {index+1}/{total} 轮",generation)
            settled = False
            result = self.trade.run(profile,desktop,stop,report,completed,settled=confirm_settlement)
            if not settled:
                return f"跑商已完成 {index}/{total} 轮。{result}"
            with self.lock:
                if generation != self._generation:
                    raise Cancelled()
                self._script["settled_rounds"] = index+1
                self.report("trading",f"跑商 · 已完成第 {index+1}/{total} 轮。{result}",generation)
        return f"跑商已完成 {total}/{total} 轮。{result}"

    def _recognition_log(self,snapshot,result,generation):
        unknown=not result["valid"] or result.get("decidable") is False
        passed = not unknown and result["passed"]
        preset=result.get("preset", snapshot["preset"])
        memory=snapshot.get('source')=='memory'
        if memory:
            label=f"当前词条（方块库存 {snapshot['cube_stock']} 个）"
        elif snapshot.get("pending_round"):
            label=f"第 {snapshot['rounds']+1} 轮结果待确认（识别重试，不增加轮数）"
        elif snapshot["rounds"]:
            label=f"第 {snapshot['rounds']} 轮结果"
        else:
            label="初始识别（未执行动作，不计轮数）"
        source='来源：内存' if memory else f"最低OCR分数：{preset.get('min_confidence', .8):.2f}"
        rules = []
        for candidate in snapshot.get("presets", [snapshot["preset"]]):
            name = " ".join(candidate["name"].splitlines())
            if passed and (candidate is preset or ("id" in preset and candidate.get("id") == preset["id"])):
                name = "【命中：" + name.replace("】", "】】") + "】"
            rules.append(name)
        status = "|无法判断" if unknown else ""
        lines = [f"{label}|规则：{'、'.join(rules)}{status}|{source}"]
        premium = result.get("premium_group")
        if premium and not unknown:
            lines.append(f"命中极品属性组「{premium}」")
        rows=result.get("rows",[])
        details=result.get("details",[])
        matches=result.get("matches",[])
        for index,row in enumerate(rows[:50]):
            text=row['raw_text']
            confidence='内存' if memory else f"OCR {row['confidence']:.3f}"
            line=f"{index+1}. {text[:500]}{'…' if len(text)>500 else ''} [{confidence}]"
            if index<len(details) and details[index].get("group"):
                detail=details[index]
                values="，".join(f"{key}={value}" for key,value in detail.get("values",{}).items())
                line+=" | 已匹配"+('（'+values+'）' if values else '')
            elif preset["kind"]=="text" and not premium and index<len(matches) and matches[index]:
                line+=" | 命中文字规则"
            lines.append(line)
        if not rows:
            lines.append("  未识别到文字")
        if len(rows)>50:
            lines.append(f"  其余 {len(rows)-50} 行未展开")
        if result.get("reason"):
            lines.append("原因："+result["reason"])
        continuing = '继续洗属性（高于本批停止库存时）' if memory else '继续洗属性（未达到轮数上限时）'
        lines.append("处理："+("等待重新识别，暂不执行动作" if unknown else ("停止洗属性" if result["passed"] else continuing)))
        message="\n".join(lines)
        if len(message)>16000:
            message=message[:16000]+"\n（日志过长，后续内容已省略）"
        with self.lock:
            if generation!=self._generation:
                return
            if self._last_recognition!=message:
                self._logs=[*self._logs[-499:],event(message)]
                self._last_recognition=message

    def _wash(self,snapshot,executor,generation):
        import time
        script=snapshot["script"]
        unknown_since=None
        candidate=None
        self._save_checkpoint(snapshot,generation)
        if snapshot.get("pending_round"):
            if not snapshot.get("before_signature"):
                raise RuntimeError("旧版待确认进度缺少重洗前属性，请停止任务后重新启动脚本")
            self.report("washing",f"第 {snapshot['rounds']+1} 轮动作已执行，等待并确认结果",generation)
            executor.wait(script["settle_ms"]/1000)
        while True:
            executor.check()
            if "presets" in snapshot:
                result = self.attributes.evaluate_frame_matches(executor.desktop, snapshot["attributes"],
                                                               snapshot["presets"], executor.expected)
            else:
                result = self.attributes.evaluate_frame(executor.desktop, snapshot["attributes"],
                                                        snapshot["preset"], executor.expected)
            unknown=not result["valid"] or result.get("decidable") is False
            region_rows = result.get("region_rows")
            aliases = snapshot["attributes"].get("aliases", {})
            if region_rows is not None:
                signature = [hashlib.sha256(json.dumps([normalize_text(row["raw_text"], aliases)
                                                        for row in rows]).encode("ascii")).hexdigest()
                             for rows in region_rows]
            else:
                signature = [normalize_text(row["raw_text"], aliases) for row in result.get("rows", [])]
            if not signature:
                unknown=True
                result=dict(result,valid=False,decidable=False,reason=result.get("reason") or "未取得属性文字")
            if snapshot.get("pending_round"):
                if unknown:
                    candidate=None
                elif region_rows is not None and len(signature) != len(snapshot["before_signature"]):
                    candidate=None
                    unknown=True
                    result=dict(result,valid=False,decidable=False,reason="识别区域布局已变化，暂不能确认本轮结果")
                elif (signature == snapshot["before_signature"] or
                      (region_rows is not None and result["passed"] and
                       signature[result["region_index"]] == snapshot["before_signature"][result["region_index"]])):
                    candidate=None
                    unknown=True
                    result=dict(result,valid=False,decidable=False,reason="属性文字尚未变化，不能确认重洗生效；继续等待，不增加轮数、不执行下一轮动作")
                elif candidate!=signature:
                    candidate=signature
                    unknown=True
                    result=dict(result,valid=False,decidable=False,reason="检测到新属性，等待再次识别确认；暂不增加轮数")
                else:
                    executor.check()
                    snapshot["rounds"]+=1
                    snapshot["pending_round"]=False
                    snapshot.pop("before_signature",None)
                    candidate=None
                    self._save_checkpoint(snapshot,generation)
            self._recognition_log(snapshot,result,generation)
            if unknown:
                unknown_since=unknown_since or time.monotonic()
                self.report("washing",f"第 {snapshot['rounds']+1} 轮结果待确认，重试识别，不增加轮数" if snapshot.get("pending_round") else "初始属性尚未确认，等待重新识别，不计轮数",generation)
                if time.monotonic()-unknown_since>script["invalid_seconds"]:
                    raise RuntimeError("未能在等待上限内确认新属性，已停止输入；请检查动作是否生效、步骤间隔和识别区域。若新旧属性完全相同，文字识别无法区分")
                executor.wait(.5)
                continue
            unknown_since=None
            if result["passed"]:
                self._clear_checkpoint()
                self.report("complete",f"属性达标，完成 {snapshot['rounds']} 轮",generation)
                return
            if snapshot["rounds"]>=script["maximum"]:
                raise RuntimeError("已达到最大洗属性轮数")
            self.report("washing",f"第 {snapshot['rounds']+1}/{script['maximum']} 轮：开始执行动作",generation)
            executor.play(snapshot["action"])
            executor.check()
            snapshot["before_signature"]=signature
            snapshot["pending_round"]=True
            self._save_checkpoint(snapshot,generation)
            self.report("washing",f"第 {snapshot['rounds']+1} 轮动作执行完毕，等待 {script['settle_ms']} 毫秒后识别结果",generation)
            executor.wait(script["settle_ms"]/1000)

    def _recover(self,event,stop,generation):
        window=event["window"]
        expected=(window["hwnd"],window["pid"],window["process_started_at"])
        recovery=deepcopy(self.load()["document"]["recovery"])
        self.report("recovering",f"登入成功，等待 {recovery['delay_seconds']} 秒后恢复",generation)
        if stop.wait(recovery["delay_seconds"]):
            raise Cancelled()
        source=self.actions if any(s["kind"]=="action" for s in recovery["steps"]) else self.trade if any(s["kind"]=="script" and s["id"].startswith("trade/") for s in recovery["steps"]) else self.attributes
        config=source.load()["document"]
        desktop=Desktop(config["game_exe"],stop)
        executor=None
        for index,step in enumerate(recovery["steps"]):
            trade_id=step["id"].removeprefix("trade/") if step["kind"]=="script" and step["id"].startswith("trade/") else None
            if trade_id and is_seal_route(self.trade.profile(trade_id)[0]):
                if not desktop.bind() or desktop.identity!=expected:
                    raise Changed("登入成功事件已过期，游戏窗口已更换")
            elif executor is None:
                desktop.activate()
                frame=desktop.frame()
                if frame.identity!=expected:
                    raise Changed("登入成功事件已过期，游戏窗口已更换")
                executor=Executor(desktop,stop,expected=expected)
                executor.frame=frame
            self.report("recovering",f"登入后恢复第 {index+1}/{len(recovery['steps'])} 步",generation)
            if step["kind"]=="action":
                executor.play(self._action(step["id"]))
            elif step["id"].startswith("trade/"):
                self._run_trade(step["id"].removeprefix("trade/"),stop,generation,desktop)
            else:
                self._wash(self._snapshot(step["id"]),executor,generation)
