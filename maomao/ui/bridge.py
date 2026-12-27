"""WebView commands, settings window and calibration preview."""
import base64
from io import BytesIO
from pathlib import Path
import threading
from urllib.parse import urlencode

from ..windows.desktop import Desktop
from .api import endpoint
from .attribute_bridge import AttributeBridge
from .action_bridge import ActionBridge
from .trade_bridge import TradeBridge
from .familiar_bridge import FamiliarBridge
from .chaos_bridge import ChaosBridge
from ..widgets import CHARACTER_WIDGET, WidgetRegistry
from ..chat.service import ChatService
from ..character import CharacterProfile, register_widgets as register_character
from ..event_log import APP_LOG_PATH
from ..familiar.service import FamiliarService
from ..familiar.widget import register_widgets as register_familiar
from ..boss_drops import BossDropLedger
from ..guard.widget import register_widgets as register_guard
from ..automation.widget import register_widgets as register_automation, register_bounty, register_farming, register_garden, register_mystery_shop
from ..memory.widget import register_widgets as register_memory
from ..trade.widget import register_widgets as register_trade
from ..party.widget import register_widgets as register_party
from ..party.escape import SCRIPT_ID as ESCAPE_SCRIPT
from ..party.escape_map2 import SCRIPT_ID as ESCAPE_MAP2_SCRIPT
from ..party.escape_map3 import SCRIPT_ID as ESCAPE_MAP3_SCRIPT
from ..party.escape_map4 import SCRIPT_ID as ESCAPE_MAP4_SCRIPT
from ..party.escape_map5 import SCRIPT_ID as ESCAPE_MAP5_SCRIPT
from ..party.escape_circuit import SCRIPT_ID as ESCAPE_CIRCUIT_SCRIPT
from ..party.widget import CIRCUIT_IDS
from ..party.moo_map1 import SCRIPT_ID as MOO_SCRIPT
from ..party.moo_map2 import SCRIPT_ID as MOO_MAP2_SCRIPT
from ..updater import UpdateService
from ..actions.clicker import Clicker
from ..daily import HEART_DEMONS
from ..garden import SEEDS
from ..mystery_shop import append_products, capture_names as capture_shop_names
from ..mystery_shop import read_product_list, write_product_list


class Bridge:
    def __init__(self, guard, attributes, actions, automation, memory):
        self._guard = guard
        self._character = CharacterProfile()
        game_exe = lambda: guard.get_config()["config"]["game_exe"]
        self._chat = ChatService(game_exe,
                                 notify=automation.notifications.chat,
                                 log_file=automation.store.path.parent/'logs'/'chat.log',
                                 on_live=automation.on_mystery_shop_chat, profile=CharacterProfile,
                                 on_announcement=automation.on_bounty_announcement)
        self._familiar = FamiliarService(lambda: guard.get_config()["config"]["game_exe"])
        self._memory = memory
        self._automation = automation
        self._clicker = Clicker(automation.gate)
        self._updater = UpdateService(automation.store.path.parent)
        self._actions = ActionBridge(actions,automation)
        self._trade = TradeBridge(automation.trade,automation)
        self._familiar_settings = FamiliarBridge(self,automation)
        self._chaos_settings = ChaosBridge(self,automation)
        self._attributes = AttributeBridge(attributes,automation,self.open_actions)
        self._selection_fullscreen = False
        self._settings_window = None
        self._character_window = None
        self._drops_window = None
        self._party_window = None
        self._mystery_shop_window = None
        self._widget_windows = {}
        self._widget_windows_lock = threading.Lock()
        self._settings_open = False
        self._closing = False
        self._widgets = WidgetRegistry(automation.store.path.parent)
        self._boss_drops = BossDropLedger(automation.store.path.parent,
                                         lambda: guard.get_config()["config"]["game_exe"])
        register_character(self._widgets,self._character,self._chat,automation)
        register_guard(self._widgets,guard,self)
        register_memory(self._widgets,memory)
        register_garden(self._widgets,automation,self)
        register_mystery_shop(self._widgets,self)
        register_bounty(self._widgets,automation,self._chat,game_exe)
        register_farming(self._widgets,automation,game_exe)
        register_automation(self._widgets,automation,self)
        register_party(self._widgets,automation,self,listed=False)
        register_trade(self._widgets,automation.trade)
        register_familiar(self._widgets,self._familiar,self)

    @endpoint
    def menu_status(self):
        return self._automation.menu_status()

    @endpoint
    def menu_read(self):
        self._automation.start_menu(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def menu_select(self,index,revision):
        self._automation.start_menu(self._guard.get_config()['config']['game_exe'],index,revision)

    @endpoint
    def menu_stop(self):
        self._automation.stop()

    @endpoint
    def memory_test_status(self):
        return self._automation.memory_test_status()

    @endpoint
    def memory_test_start(self):
        self._automation.start_memory_test(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def memory_test_open_system(self):
        self._automation.open_memory_test_system(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def memory_test_write(self,index,revision):
        self._automation.write_memory_test_selection(index,revision)

    @endpoint
    def memory_test_confirm(self,index,revision,quantity=None):
        if quantity is None:
            self._automation.write_memory_test_selection(index,revision,confirm=True)
        else:
            self._automation.write_memory_test_selection(index,revision,confirm=True,quantity=quantity)

    @endpoint
    def memory_test_stop(self):
        self._automation.stop_memory_test()

    @endpoint
    def open_app_log(self):
        import os
        import subprocess
        path = self._automation.store.path.parent/APP_LOG_PATH
        if not path.is_file():
            raise ValueError(f'找不到运行日志：{path}')
        notepad = Path(os.environ['SystemRoot'])/'System32'/'notepad.exe'
        subprocess.Popen([str(notepad), str(path)])

    @endpoint
    def update_status(self):
        return self._updater.status()

    @endpoint
    def update_save(self, base_url):
        return self._updater.save(base_url)

    @endpoint
    def update_check(self):
        self._updater.check()

    @endpoint
    def update_download(self):
        self._updater.download()

    @endpoint
    def update_open_folder(self):
        import os
        self._updater.directory.mkdir(parents=True, exist_ok=True)
        os.startfile(self._updater.directory)

    @endpoint
    def update_install(self):
        import webview
        self._updater.prepare_install()
        try:
            self._stop_all()
            webview.windows[0].destroy()
        except Exception:
            self._updater.pending = None
            raise

    @endpoint
    def notification_load(self):
        return self._automation.notifications.load()

    @endpoint
    def notification_save(self, document, revision, token):
        return self._automation.notifications.save(document, revision, token)

    @endpoint
    def notification_test(self, document, token):
        self._automation.notifications.test(document, token)

    @endpoint
    def notification_status(self):
        return self._automation.notifications.status()

    @endpoint
    def open_familiar(self):
        import webview
        if self._closing:
            raise ValueError('应用正在关闭')
        module=self._familiar_settings
        if module._window is None:
            window=webview.create_window('冒冒大王 · 怪怪',str(Path(__file__).with_name('familiar.html')),
                                         js_api=module,width=900,height=740,min_size=(620,520),text_select=True)
            if window is None:
                raise ValueError('无法打开怪怪脚本设置')
            module._window=window
            window.events.closing+=module._on_closing
        else:
            module._window.show()

    @endpoint
    def open_chaos(self):
        import webview
        if self._closing:
            raise ValueError("应用正在关闭")
        module=self._chaos_settings
        if module._window is None:
            module._window=webview.create_window("冒冒大王 · 强混三次",
                str(Path(__file__).with_name("chaos.html")),js_api=module,
                width=900,height=820,min_size=(650,650),text_select=True)
            if module._window is None:
                raise ValueError("无法打开强混设置")
            module._window.events.closing+=module._on_closing
        else:
            module._window.show()

    def run_chaos(self,memory=True):
        self._automation.start_chaos(self._guard.get_config()["config"]["game_exe"],memory)

    @endpoint
    def start_daily_ring(self):
        self._automation.start_daily_ring(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def start_arcane_park(self):
        self._automation.start_arcane_park(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def start_extreme_park(self):
        self._automation.start_extreme_park(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def locate_extreme_park_boss(self):
        self._automation.locate_extreme_park_boss(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def start_extreme_park_ticket(self):
        self._automation.start_extreme_park_ticket(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def heart_demons_config(self):
        return dict(self._automation.heart_demons_store.read(), choices=HEART_DEMONS)

    @endpoint
    def save_heart_demons(self, selected, revision):
        return self._automation.heart_demons_store.save(dict(version=1, selected=selected), revision)

    @endpoint
    def start_heart_demons(self):
        self._automation.start_heart_demons(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def garden_config(self):
        return dict(self._automation.garden_store.read(), seeds=SEEDS)

    @endpoint
    def save_garden(self, seed_id, revision):
        with self._automation.lock:
            self._automation.require_idle()
            if self._automation.garden_status()['active']:
                raise ValueError('请先停止自动种菜再更改种子')
            return self._automation.garden_store.save(dict(version=1,seed_id=seed_id),revision)

    @endpoint
    def start_garden(self):
        self._automation.start_garden(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def open_mystery_shop(self):
        import webview
        if self._closing:
            raise ValueError('应用正在关闭')
        if self._mystery_shop_window is None:
            window=webview.create_window('冒冒大王 · 神秘商店',str(Path(__file__).with_name('mystery-shop.html')),
                                         js_api=self,width=1000,height=720,min_size=(720,520),text_select=True)
            if window is None:
                raise ValueError('无法打开神秘商店窗口')
            self._mystery_shop_window=window
            window.events.closing+=self._mystery_shop_closing
        else:
            self._mystery_shop_window.show()

    @endpoint
    def close_mystery_shop(self):
        if self._mystery_shop_window is not None:
            self._mystery_shop_window.destroy()

    def _mystery_shop_closing(self):
        self._mystery_shop_window=None

    @endpoint
    def mystery_shop_config(self):
        return self._automation.shop_store.read()

    @endpoint
    def capture_mystery_shop(self, revision):
        game_exe=self._guard.get_config()['config']['game_exe']
        if not game_exe:
            raise ValueError('请先在守护设置选择游戏 EXE')
        names=capture_shop_names(game_exe)
        if not isinstance(revision, str):
            raise ValueError('请先读取神秘商店配置')
        return append_products(self._automation.shop_store,names,revision=revision)

    @endpoint
    def import_mystery_shop_products(self, revision):
        import webview
        if self._mystery_shop_window is None or not isinstance(revision, str):
            raise ValueError('请先打开并读取神秘商店配置')
        paths=self._mystery_shop_window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,
                                                        file_types=('商品名单 (*.json)',))
        if paths:
            return append_products(self._automation.shop_store,read_product_list(Path(paths[0])),revision=revision)

    @endpoint
    def export_mystery_shop_products(self):
        import webview
        if self._mystery_shop_window is None:
            raise ValueError('请先打开神秘商店配置')
        store=self._automation.shop_store
        names=store.read()['document']['items']
        paths=self._mystery_shop_window.create_file_dialog(webview.FileDialog.SAVE,save_filename='神秘商店商品名单.json',
                                                        file_types=('商品名单 (*.json)',))
        if paths:
            path=Path(paths[0])
            if path.resolve() == store.path.resolve():
                raise ValueError('请选择商品名单的导出位置，避免覆盖当前配置')
            write_product_list(path,names)
            return len(names)

    @endpoint
    def save_mystery_shop(self, items, revision):
        with self._automation.lock:
            task=self._automation.status()
            if task['active'] and task['listener_kind'] == 'mystery_shop':
                raise ValueError('神秘商店正在巡检，停止监听后可修改本轮购买规则')
            return self._automation.shop_store.save(dict(version=1,items=items),revision)

    @endpoint
    def start_mystery_shop(self):
        self._automation.shop_store.read()
        self._chat.start()
        self._automation.start_mystery_shop(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def stop_mystery_shop(self):
        self._automation.stop_mystery_shop()

    @endpoint
    def mystery_shop_status(self, revision=None):
        state=self._mystery_shop_status()
        if revision is not None:
            config=self._automation.shop_store.read()
            if config['revision'] != revision:
                state['config']=config
        return state

    def _mystery_shop_status(self):
        state=self._automation.mystery_shop_status()
        if state['active'] and not self._chat.status()['active']:
            state.update(message='聊天读取未运行，暂时收不到刷新提示', watched_count=0, next_purchase=None)
        return state

    def run_familiar(self):
        with self._automation.lock:
            self._automation.require_idle()
            self._automation.familiar.prepare()
            self._familiar.start()
            self._automation.start_script('familiar/cards')

    def run_escape(self,ident=ESCAPE_SCRIPT,maximum=None):
        args=(self._guard.get_config()['config']['game_exe'],ident)
        if maximum is None:
            self._automation.start_escape(*args)
        else:
            self._automation.start_escape(*args,maximum=maximum)

    @endpoint
    def open_party(self):
        import webview
        if self._closing:
            raise ValueError('应用正在关闭')
        if self._party_window is None:
            window=webview.create_window('冒冒大王 · 组队脚本',str(Path(__file__).with_name('party.html')),
                                         js_api=self,width=960,height=760,min_size=(620,520),text_select=True)
            if window is None:
                raise ValueError('无法打开组队脚本页面')
            self._party_window=window
            window.events.closing+=self._party_closing
        else:
            self._party_window.show()

    def _party_closing(self):
        self._party_window=None

    @endpoint
    def party_status(self):
        state=self._widgets.providers['automation.party']['snapshot']()
        return dict(state,log_file=str(self._automation.store.path.parent/APP_LOG_PATH))

    @endpoint
    def party_entry_load(self):
        return self._automation.party_entry.read()

    @endpoint
    def party_entry_capture(self, delayed):
        with self._automation.lock:
            self._automation.require_idle()
            exe = self._guard.get_config()['config']['game_exe']
            result = self._actions.capture(exe, delayed)
            if not result['ok']:
                raise ValueError(result['error'])
            return dict(result['data'],game_exe=exe)

    @endpoint
    def party_entry_save(self, document, revision):
        from ..party.config import require
        with self._automation.lock:
            self._automation.require_idle()
            require(document,self._guard.get_config()['config']['game_exe'])
            return self._automation.party_entry.save(document,revision)

    @endpoint
    def party_start(self, ident, maximum=1):
        value=dict(id=ident,maximum=maximum) if ident in CIRCUIT_IDS else ident
        return self._widgets.invoke('automation.party','start',value)

    @endpoint
    def party_resume_dragon(self):
        self._automation.resume_dragon_rider(self._guard.get_config()['config']['game_exe'])

    @endpoint
    def party_stop(self):
        return self._widgets.invoke('automation.party','stop')

    @endpoint
    def open_character_overview(self):
        import webview
        if self._closing:
            raise ValueError("应用正在关闭")
        if self._character_window is not None:
            self._character_window.show()
            return
        window = webview.create_window("冒冒大王 · 角色详情",
                                       str(Path(__file__).with_name("character-overview.html")),
                                       js_api=self, width=1200, height=800,
                                       min_size=(600, 480), text_select=True)
        if window is None:
            raise ValueError("无法打开角色详情窗口")
        self._character_window = window
        window.events.closing += self._on_character_closing
        if self._closing:
            window.destroy()

    def _on_character_closing(self):
        if not self._closing:
            self._character_window.hide()
            return False

    @endpoint
    def character_overview(self):
        return self._widgets.providers[CHARACTER_WIDGET]['snapshot']()

    @endpoint
    def open_boss_drops(self):
        import webview
        if self._closing:
            raise ValueError("应用正在关闭")
        if self._drops_window is None:
            window = webview.create_window("冒冒大王 · BOSS掉落台账",
                                           str(Path(__file__).with_name("boss-drops.html")),
                                           js_api=self, width=1200, height=800,
                                           min_size=(760, 520), text_select=True)
            if window is None:
                raise ValueError("无法打开台账窗口")
            self._drops_window = window
            window.events.closing += self._on_drops_closing
            if self._closing:
                window.destroy()
        else:
            self._drops_window.show()

    def _on_drops_closing(self):
        if not self._closing:
            self._drops_window.hide()
            return False

    @endpoint
    def boss_drops_load(self):
        return self._boss_drops.load()

    @endpoint
    def boss_drops_capture(self):
        return self._boss_drops.capture()

    @endpoint
    def boss_drops_capture_all(self):
        return self._boss_drops.capture_all(self._automation.gate)

    @endpoint
    def boss_drops_ranked_roster(self):
        return self._boss_drops.ranked_roster(self._automation.gate)

    @endpoint
    def boss_drops_capture_selected(self, players):
        return self._boss_drops.capture_selected(self._automation.gate, players)

    @endpoint
    def boss_drops_progress(self):
        return self._boss_drops.progress

    @endpoint
    def widget_catalog(self):
        return dict(version=1, catalog=self._widgets.catalog(), layout=self._widgets.store.read())

    @endpoint
    def widget_status(self):
        return dict(self._widgets.snapshots(), chat=self._chat.status(), game=self._guard.game_status())

    @endpoint
    def widget_window_status(self, ident, log_source=None):
        if ident == "logs":
            data = self._widgets.snapshots(log_source) if log_source else dict(version=1, widgets={})
            return dict(data, chat=self._chat.status())
        return self._widgets.snapshots(ident)

    @endpoint
    def open_widget_window(self, ident, dimensions=None, grid_size=None, log_view=None, log_source=None):
        import webview

        provider = self._widgets.providers.get(ident)
        options = {"widget": ident}
        if ident == "logs":
            title, width, height = "运行日志与游戏聊天", 550, 460
            options["view"] = "chat" if log_view == "chat" else "runtime"
            if isinstance(log_source, str) and log_source in self._widgets.providers:
                options["source"] = log_source
        elif provider and provider["listed"]:
            title = provider["title"]
            width, height = {"character.overview": (550, 320),
                             "automation.runner": (460, 300)}.get(ident, (320, 225))
            if grid_size in provider["sizes"]:
                options["size"] = grid_size
        else:
            raise ValueError("找不到此小组件")
        if dimensions is not None:
            if (not isinstance(dimensions, list) or len(dimensions) != 2
                    or any(type(value) is not int or not 1 <= value <= 16384 for value in dimensions)):
                raise ValueError("小窗尺寸无效")
            width, height = dimensions

        with self._widget_windows_lock:
            if self._closing:
                return
            if ident in self._widget_windows and self._widget_windows[ident] is None:
                return
            window = self._widget_windows.get(ident)
            reuse = window is not None and not window.events.closed.is_set()
            if not reuse:
                self._widget_windows[ident] = None
        if reuse:
            window.restore()
            window.show()
            return

        url = f"{Path(__file__).with_name('dashboard.html')}#{urlencode(options)}"
        try:
            window = webview.create_window(f"冒冒大王 · {title}", url, js_api=self,
                                           width=width, height=height,
                                           min_size=(100, 90), text_select=True)
            if dimensions is not None:
                from System import Action
                from System.Drawing import Size
                from System.Windows.Forms import FormBorderStyle

                def inherit_client_size():
                    native = window.native
                    scale = native.DeviceDpi / 96
                    # The regular Windows title bar can widen the narrowest cards.
                    if width < 130:
                        native.FormBorderStyle = FormBorderStyle.SizableToolWindow
                    native.ClientSize = Size(round(width * scale), round(height * scale))

                window.native.Invoke(Action(inherit_client_size))
        except Exception:
            with self._widget_windows_lock:
                self._widget_windows.pop(ident, None)
            raise

        def forget_window():
            with self._widget_windows_lock:
                if self._widget_windows.get(ident) is window:
                    del self._widget_windows[ident]

        window.events.closed += forget_window
        with self._widget_windows_lock:
            self._widget_windows[ident] = window
            closing = self._closing
        if closing and not window.events.closed.is_set():
            window.destroy()

    @endpoint
    def set_widget_window_on_top(self, ident, enabled):
        from System import Action

        if type(enabled) is not bool:
            raise ValueError("置顶状态无效")
        with self._widget_windows_lock:
            window = self._widget_windows.get(ident)
        if window is None or window.events.closed.is_set():
            raise ValueError("小窗已关闭")
        # WinForms TopMost must be changed on the window's UI thread.
        window.native.Invoke(Action(lambda: setattr(window, "on_top", enabled)))
        return window.on_top

    @endpoint
    def start_chat(self):
        self._chat.start()

    @endpoint
    def stop_chat(self):
        self._chat.stop()
        self._automation.stop_mystery_shop()
        self._automation.stop_bounty()

    @endpoint
    def clear_chat(self):
        self._chat.clear()

    @endpoint
    def chat_open_folder(self):
        import os
        directory = self._chat.log_file.parent
        directory.mkdir(parents=True, exist_ok=True)
        os.startfile(directory)

    @endpoint
    def save_widget_layout(self,document,revision):
        return self._widgets.store.save(document,revision)

    @endpoint
    def widget_action(self,ident,action,value=None):
        return self._widgets.invoke(ident,action,value)

    @endpoint
    def stop_all(self):
        self._stop_all()

    @endpoint
    def start_game(self):
        with self._guard.lock:
            if self._settings_open:
                raise ValueError("请先保存并关闭守护设置")
            self._guard.start_game()

    @endpoint
    def end_game(self):
        self._guard.end_game()

    @endpoint
    def clicker_configure(self, enabled):
        self._clicker.configure(enabled)
        return self._clicker.status()

    @endpoint
    def clicker_status(self):
        return self._clicker.status()

    def _stop_all(self):
        errors = []
        for stop in (self._clicker.close, self._guard.stop,
                     lambda: self._automation.stop(include_garden=True,include_shop=True,include_bounty=True,include_farming=True),
                     self._automation.actions.recorder.finish, self._memory.stop, self._chat.stop,
                     self._boss_drops.stop.set, self._familiar.stop):
            try:
                stop()
            except Exception as error:
                errors.append(str(error))
        if errors:
            raise RuntimeError("部分任务停止失败：" + "；".join(errors))

    @endpoint
    def get_config(self):
        return self._guard.get_config()

    @endpoint
    def get_credentials(self):
        return self._guard.get_credentials()

    @endpoint
    def status(self):
        scripts=[{k:s[k] for k in ("id","name","maximum")} for s in self._automation.load()["document"]["scripts"]]
        scripts += [dict(id="trade/"+p["id"],name=p["name"],type="跑商",maximum=None) for p in self._automation.trade.catalog()]
        with self._guard.lock:
            return dict(self._guard.status(), settings_open=self._settings_open,
                        automation=self._automation.status(), scripts=scripts)

    @endpoint
    def start_script(self, ident):
        if ident in ('chaos/three','chaos/memory'):
            self.run_chaos(ident=='chaos/memory')
        elif ident=='familiar/cards':
            self.run_familiar()
        elif ident in (ESCAPE_SCRIPT,ESCAPE_MAP2_SCRIPT,ESCAPE_MAP3_SCRIPT,ESCAPE_MAP4_SCRIPT,ESCAPE_MAP5_SCRIPT,ESCAPE_CIRCUIT_SCRIPT,MOO_SCRIPT,MOO_MAP2_SCRIPT):
            self.run_escape(ident)
        else:
            self._automation.start_script(ident)

    @endpoint
    def memory_status(self):
        return self._memory.status()

    @endpoint
    def memory_config(self):
        return self._memory.get_config()

    @endpoint
    def save_memory(self, document, revision):
        return self._memory.save(document, revision)

    @endpoint
    def start_memory(self):
        self._memory.start()

    @endpoint
    def stop_memory(self):
        self._memory.stop()

    @endpoint
    def release_memory(self):
        self._memory.release()

    @endpoint
    def open_trade(self):
        import webview
        if self._trade._window is None:
            window=webview.create_window("冒冒大王 · 跑商",str(Path(__file__).with_name("trade.html")),js_api=self._trade,width=1000,height=760,min_size=(720,520),text_select=True)
            if window is None:raise ValueError("无法打开跑商窗口")
            self._trade._window=window
            window.events.closing+=self._trade._on_closing
            if self._closing:
                self._trade._closing=True;window.destroy()
        else:self._trade._window.show()

    @endpoint
    def open_actions(self):
        import webview
        if self._actions._window is None:
            window=webview.create_window("冒冒大王 · 动作",str(Path(__file__).with_name("actions.html")),
                                        js_api=self._actions,width=960,height=700,min_size=(720,520))
            if window is None:
                raise ValueError("无法打开动作窗口")
            self._actions._window=window
            window.events.closing+=self._actions._on_closing
            if self._closing:
                self._actions._closing=True
                window.destroy()
        else:
            self._actions._window.show()

    @endpoint
    def stop_automation(self):
        self._automation.stop()

    @endpoint
    def open_attributes(self):
        import webview

        if self._attributes._window is None:
            window = webview.create_window("冒冒大王 · 洗属性", str(Path(__file__).with_name("attributes.html")),
                                           js_api=self._attributes, width=1000, height=720, min_size=(720, 520), text_select=True)
            if window is None:
                raise RuntimeError("无法打开洗属性窗口")
            self._attributes._window = window
            window.events.closing += self._attributes._on_closing
            if self._closing:
                self._attributes._closing = True
                window.destroy()
        else:
            self._attributes._window.show()

    @endpoint
    def open_settings(self):
        import webview

        with self._guard.lock:
            self._guard.require_idle()
            if self._settings_open and self._settings_window is None:
                return
            self._settings_open = True
        try:
            if self._settings_window is None:
                window = webview.create_window("冒冒大王 · 守护设置", str(Path(__file__).with_name("settings.html")),
                                               js_api=self, width=760, height=620, min_size=(480, 420), text_select=True)
                if window is None:
                    raise RuntimeError("无法打开守护设置窗口")
                self._settings_window = window
                window.events.closing += self._settings_closing
                if self._closing:
                    window.destroy()
            else:
                self._settings_window.show()
        except Exception:
            with self._guard.lock:
                self._settings_open = False
            raise

    def _settings_closing(self):
        if self._closing:
            return
        if not self._selection_fullscreen:
            self._hide_settings()
        return False

    def _hide_settings(self):
        self._settings_window.hide()
        with self._guard.lock:
            self._settings_open = False

    @endpoint
    def close_settings(self):
        if self._selection_fullscreen:
            raise ValueError("请先退出全屏框选")
        self._hide_settings()

    @endpoint
    def selection_fullscreen(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("全屏状态无效")
        if enabled != self._selection_fullscreen:
            self._settings_window.toggle_fullscreen()
            self._selection_fullscreen = enabled

    @endpoint
    def pick_exe(self):
        import webview

        selected = self._settings_window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                                            file_types=("Windows 程序 (*.exe)",))
        return selected[0] if selected else None

    @endpoint
    def save(self, config, username, password):
        return self._guard.save(config, username, password)

    @endpoint
    def capture(self, game_exe, delayed):
        import pythoncom

        with self._guard.lock:
            self._guard.require_idle()
        if not isinstance(game_exe, str) or not Path(game_exe).is_file():
            raise ValueError("请先选择游戏 EXE，并打开游戏")
        pythoncom.CoInitialize()
        try:
            desktop = Desktop(game_exe, threading.Event())
            if delayed:
                desktop.pause(3)
            frame = desktop.frame()
            output = BytesIO()
            frame.image.save(output, format="PNG")
            return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")
        finally:
            pythoncom.CoUninitialize()

    @endpoint
    def test_marker(self, rule, cropped):
        return self._guard.test_marker(rule, cropped)

    @endpoint
    def start(self):
        with self._guard.lock:
            self._guard.require_idle()
            if self._settings_open:
                raise ValueError("请先保存并关闭守护设置")
            self._guard.start()

    @endpoint
    def test_login(self):
        self._guard.start(login_test=True)

    @endpoint
    def stop_guard(self):
        self._guard.stop()

    def _close_app(self):
        with self._widget_windows_lock:
            self._closing = True
            widget_windows = [window for window in self._widget_windows.values() if window is not None]
        for window in widget_windows:
            if not window.events.closed.is_set():
                window.destroy()
        self._clicker.close()
        self._attributes._closing = True
        self._actions._closing = True
        self._trade._closing = True
        self._automation.shutdown()
        self._guard.stop()
        self._memory.close()
        self._chat.close()
        self._character.close()
        self._familiar.close()
        self._boss_drops.close()
        if self._character_window is not None:
            self._character_window.destroy()
        if self._drops_window is not None:
            self._drops_window.destroy()
        if self._party_window is not None:
            self._party_window.destroy()
        if self._mystery_shop_window is not None:
            self._mystery_shop_window.destroy()
        if self._attributes._window is not None:
            self._attributes._window.destroy()
        if self._actions._window is not None:
            self._actions._window.destroy()
        if self._trade._window is not None:
            self._trade._window.destroy()
        if self._chaos_settings._window is not None:
            self._chaos_settings._window.destroy()
        if self._familiar_settings._window is not None:
            self._familiar_settings._window.destroy()
        if self._settings_window is not None:
            self._settings_window.destroy()
