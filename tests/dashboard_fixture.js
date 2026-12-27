"use strict";

const fixtureWidth = Number(new URLSearchParams(location.search).get("width"));
if (fixtureWidth) document.documentElement.style.width = fixtureWidth + "px";

// Browser-only fixture: no game process or native input is used.
const fixtureCatalog = [
    {type:"guard.overview", title:"游戏守护"}, {type:"memory.overview", title:"内存助手"},
    {type:"automation.runner", title:"当前任务"}, {type:"trade.statistics", title:"跑商本轮统计"},
    {type:"character.overview", title:"角色概览"},
    {type:"farming.overview", title:"自动刷怪"}
].map(item => ({...item,sizes:["2x2","2x4","4x2","4x4"],default_size:"2x2"}));
for (const type of ["guard.overview", "memory.overview"]) {
    Object.assign(fixtureCatalog.find(item => item.type === type), {default_size:"2x1",sizes:["2x1","2x2","4x2"]});
}
fixtureCatalog.find(item=>item.type==='automation.runner').default_size='4x2';
fixtureCatalog.find(item=>item.type==='automation.runner').sizes=['4x2','4x4'];
Object.assign(fixtureCatalog.find(item=>item.type==='character.overview'), {default_size:"4x2", sizes:["4x2","4x4"]});
Object.assign(fixtureCatalog.find(item=>item.type==='farming.overview'), {default_size:"1x1", sizes:["1x1"]});
let fixtureSaved = {version:2, widgets:fixtureCatalog.map(item => ({type:item.type,size:item.default_size}))};
const fixtureCalls = [];
const fixtureChat = {active:false,message:"聊天读取未启动",logs:[],count:0};
const fixtureChatStyles = [{foreground:"#ffff00ff",background:"#00000000"}, {foreground:"#bbbbbbff",background:"#00000000"},
    {foreground:"red; background:url(bad)",background:"url(bad)"}];
const fixtureStates = {
    "farming.overview":{message:"每 5 分钟后台按一次 F1",actions:[{id:"start",label:"启动"}]},
    "guard.overview":{message:"游戏在线",active:true,metrics:[{label:"守护状态",value:"在线"}],actions:[{id:"stop",label:"停止守护"}],logs:["检查客户端","已确认游戏在线"]},
    "automation.runner":{message:"正在出售海豹皮革",active:true,metrics:[{label:"当前脚本",value:"海豹皮革跑商"},{label:"已完成",value:25,unit:"趟"}],choices:[{id:"trade/a",label:"跑商 · 海豹皮革"},{id:"trade/b",label:"跑商 · 沙漠石榴"}],actions:[{id:"start",label:"启动（3 秒后）",enabled:false},{id:"stop",label:"停止脚本"}],logs:["跑商完成 25 趟（已确认卖出）"]},
    "trade.statistics":{message:"",actions:[{id:"reset",label:"重置统计"}],metrics:[{label:"本轮次数",value:25,unit:"趟"},{label:"本轮总利润",value:138500,unit:"金币"}],logs:["海豹皮革跑商：本轮次数 25 趟，本轮总利润 138500 金币"]},
    "memory.overview":{message:"自动释放已关闭",metrics:[{label:"系统可用",value:12.5,unit:"GB"},{label:"游戏工作集",value:3580,unit:"MB"}],actions:[{id:"start",label:"开启自动"},{id:"release",label:"立即释放"}],logs:[]}
};
fixtureStates["guard.overview"].metrics.push({label:"当前角色",value:"林雨霞"});
fixtureStates["character.overview"]={
    metrics:[{label:"名称",value:"林雨霞"},{label:"等级",value:298},{label:"当前坐标",value:"X -552，Y 738"},
        {label:"当前地图",value:"世界綜合Boss模式－次元的戰場（993267201）"}],
    actions:[{id:"refresh",label:"同步"}],
    overview:{day:"2026-11-26",handbook:{message:"已同步 11:24:52",text:[
        "今日日常進度：1 / 12", "每日跑環 已完成", "在線520分獎勵 未完成 (0/1)", "怪物公園神秘河 未完成 (0/2)",
        "宗門任務 未完成 (0/1)", "怪物公園格蘭蒂斯 未完成 (0/1)", "極限公園 未完成 (0/1)",
        "殲滅魔教 未完成 (0/1)", "天空渡輪 未完成 (0/1)", "毀滅巨龍(1階) 未完成 (0/1)",
        "毀滅巨龍(2階) 未完成 (0/1)", "毀滅巨龍(3階) 未完成 (0/1)", "拯救神木村 未完成 (0/1)"
    ].join("\n")},
        trade:{trips:4,tokens:308901,gifts:{"埃蘇武器隨機箱子":2,"埃蘇防具隨機箱子":1},unknown_gifts:1},
        bosses:[{name:"路西德★極限",kills:36,items:{"飛升仙丹":21,"雲游修為":21}}],key_drops:4}
};
fixtureStates["guard.overview"].actions.unshift({id:"start",label:"启动守护",enabled:false});
fixtureStates["guard.overview"].actions.push({id:"settings",label:"守护设置",enabled:false});
fixtureStates["automation.runner"].actions.push({id:"manage",label:"管理所选脚本",input:"choice"});
const resumeDragon={id:"resume_dragon",label:"继续御龙魔",enabled:false,hide_when_disabled:true};
fixtureStates["automation.runner"].actions.push(resumeDragon);
fixtureStates["memory.overview"].actions.splice(1,0,{id:"stop",label:"关闭自动",enabled:false});
for (const type of ["guard.overview", "memory.overview"]) {
    for (const control of fixtureStates[type].actions) {
        if (["start", "stop"].includes(control.id)) control.hide_when_disabled = true;
    }
}
fixtureCatalog.find(item => item.type === "trade.statistics").visible_when={source:"automation.runner",choice_prefix:"trade/"};
fixtureStates["automation.runner"].current_choice="trade/b";
fixtureStates["automation.runner"].choices.push({id:"wash/a",label:"洗属性 · 终怪怪",match_label:"原匹配规则"});
fixtureStates["automation.runner"].choices.push({id:"trade/seal-leather-builtin",label:"海豹皮革（内置）"});
fixtureStates['automation.runner'].choices.push({id:'party/escape/circuit',label:'逃脱 · 完整循环'},
    {id:'party/pirate/circuit',label:'海盗船 · 完整循环'},
    {id:'party/dragon-rider/circuit',label:'御龙魔 · 完整循环'}, {id:'familiar/cards',label:'开卡遇特殊即停'});
for(const choice of fixtureStates['automation.runner'].choices) choice.group=choice.id.startsWith('trade/')?'跑商':choice.id.startsWith('party/')?'组队':choice.id.startsWith('familiar/')?'怪怪':'洗属性';
fixtureStates['automation.runner'].repeat_choice='party/escape/circuit';
fixtureStates['automation.runner'].repeat_choices=['party/escape/circuit','party/pirate/circuit','party/dragon-rider/circuit','trade/seal-leather-builtin'];
fixtureStates['automation.runner'].actions[0].input='choice_repeat';
for(const state of Object.values(fixtureStates)) for(const action of state.actions||[]) {
    if(['start','stop'].includes(action.id)) action.hide_when_disabled=true;
}
const fixtureUpdate = {version:"1.0.2",base_url:"http://175.0.72.172:8765",phase:"idle",message:"尚未检查更新",received:0,release:null,installable:true,configured:true};
const fixtureMenu = {active:false,message:'尚未读取菜单',text:'',options:[],selected_index:null,revision:0};
const fixtureMemoryTest = {active:false,busy:false,pending:false,revision:0,text:'',buttons:[],selected_index:null,writable:false,confirmable:false,confirmation_reason:'',address:'',dialog_type:null,character:null,message:'内存测试未启动'};
function fixtureMemoryDialog(kind) {
    fixtureMemoryTest.revision++;
    Object.assign(fixtureMemoryTest,{active:true,busy:true,pending:false,writable:true,confirmable:true,
        address:'0x123456',dialog_type:kind,selected_index:-1,numeric:null,message:'正在实时读取对话按钮（只读）',
        confirmation_reason:'实验提交会执行对应游戏操作，可能消耗物品；每次只提交一次'});
    if (kind===6) {
        fixtureMemoryTest.text='強混大師\n您當前第一格裝備：神祕紋身\n力量：17 敏捷：11 智力：0 運氣：5';
        fixtureMemoryTest.buttons=[{id:1,label:'開始驚訝的樂觀的混沌卷軸60% 5個交換券強混<神祕紋身>'},
            {id:2,label:'我要回真卷軸100%還原<神祕紋身>'},{id:11,label:'次元轉換器任意裝備屬性攻擊轉換'},
            {id:10000,label:'白金鐵鎚裝備錘子'},{id:10086,label:'縫製兔娃娃武器我怕了:返回上頁'}];
    } else if (kind===0) {
        fixtureMemoryTest.text='恭喜你，強混成功，屬性上漲！';
        fixtureMemoryTest.buttons=[{id:8192,label:'上一步',enabled:false},{id:8193,label:'确认／下一步'}];
    } else if (kind===4) {
        fixtureMemoryTest.text='請輸入你要購買的數量：';
        fixtureMemoryTest.numeric={value:0,minimum:0,maximum:999};
        fixtureMemoryTest.buttons=[{id:1,label:'确认'},{id:2,label:'停止对话'}];
    } else {
        fixtureMemoryTest.text='是否對神祕紋身進行還原？！ <img src=x onerror=alert(1)>';
        fixtureMemoryTest.buttons=[{id:6,label:'是'},{id:7,label:'否'}];
    }
    fixtureMemoryTest.buttons=fixtureMemoryTest.buttons.map((row,index)=>({index,highlighted:false,enabled:true,...row}));
}
const fixtureClicker = {enabled:false,active:false,message:'已关闭'};
const fixtureGame = {launching:false,ending:false,message:''};
const fixtureHandlers = {
    start_game:() => {
        fixtureCalls.push(['start_game']);
        Object.assign(fixtureGame,{launching:true,message:'正在启动游戏并等待窗口'});
    },
    end_game:() => {
        fixtureCalls.push(['end_game']);
        Object.assign(fixtureGame,{launching:false,message:'已结束 2 个游戏进程'});
    },
    memory_test_status:() => structuredClone(fixtureMemoryTest),
    memory_test_open_system:() => {
        fixtureCalls.push(['memory_test_open_system']);
        fixtureMemoryDialog(6);
        Object.assign(fixtureMemoryTest,{text:'系統功能',buttons:[{index:0,id:1,label:'',enabled:true}]});
    },
    memory_test_start:() => fixtureMemoryDialog(1),
    memory_test_confirm:(index,revision,quantity) => {
        if (revision!==fixtureMemoryTest.revision || !fixtureMemoryTest.confirmable
                || fixtureMemoryTest.buttons[index]?.enabled===false) throw new Error('对话版本已过期，未提交');
        fixtureCalls.push(quantity===undefined ? ['memory_test_confirm',index,revision] : ['memory_test_confirm',index,revision,quantity]);
        fixtureMemoryTest.revision++;
        Object.assign(fixtureMemoryTest,{buttons:[],text:'',address:'',selected_index:null,writable:false,confirmable:false,numeric:null,
            message:'已提交一次；继续只读监测后续对话，不自动连点'});
    },
    memory_test_write:(index,revision) => {
        fixtureCalls.push(['memory_test_write',index,revision]);
        fixtureMemoryTest.selected_index=index;fixtureMemoryTest.revision++;
        fixtureMemoryTest.message='已写入选择索引并复读确认（未提交对话）';
    },
    memory_test_stop:() => {
        fixtureCalls.push(['memory_test_stop']);
        Object.assign(fixtureMemoryTest,{active:false,busy:false,pending:false,writable:false,confirmable:false,buttons:[],text:'',address:'',selected_index:null,mobs:null,message:'内存测试已停止'});
    },
    clicker_status:() => structuredClone(fixtureClicker),
    clicker_configure:enabled => {fixtureClicker.enabled=enabled;return structuredClone(fixtureClicker);},
    menu_status:() => structuredClone(fixtureMenu),
    menu_read:() => {
        fixtureCalls.push(['menu_read']);
        fixtureMenu.options=[{id:0,label:'照顧花朵'},{id:1,label:'擴建花園'},{id:2,label:'購買種子'},{id:4,label:'去幫別人澆水'},{id:10086,label:'返回上一頁'}];
        fixtureMenu.selected_index=1;fixtureMenu.revision++;fixtureMenu.message='已读取5个选项';
    },
    menu_select:(index,revision) => {
        fixtureCalls.push(['menu_select',index,revision]);
        fixtureMenu.selected_index=index;fixtureMenu.message='已选中目标（未按回车）';fixtureMenu.revision++;
    },
    menu_stop:() => {fixtureCalls.push(['menu_stop']);fixtureMenu.active=false;fixtureMenu.message='自动化已停止';},
    update_status:() => structuredClone(fixtureUpdate),
    update_save:base_url => {fixtureUpdate.base_url=base_url;fixtureCalls.push(['update_save',base_url]);return structuredClone(fixtureUpdate);},
    update_check:() => {fixtureCalls.push(['update_check']);fixtureUpdate.phase='available';fixtureUpdate.release={version:'1.0.3',size:100,notes:'新增更新功能 <img src=x onerror=alert(1)>'};fixtureUpdate.message='发现新版本 1.0.3';},
    update_download:() => {fixtureCalls.push(['update_download']);fixtureUpdate.phase='downloading';fixtureUpdate.received=50;},
    update_install:() => {fixtureCalls.push(['update_install']);},
    update_open_folder:() => {fixtureCalls.push(['update_open_folder']);},
    open_party:() => {fixtureCalls.push(["open_party"]);},
    open_familiar:() => {fixtureCalls.push(["open_familiar"]);},
    open_boss_drops:() => {fixtureCalls.push(["open_boss_drops"]);},
    open_character_overview:() => {fixtureCalls.push(["open_character_overview"]);},
    open_app_log:() => {fixtureCalls.push(['open_app_log']);},
    widget_catalog:() => ({version:1,catalog:fixtureCatalog,layout:{document:structuredClone(fixtureSaved),revision:"initial"}}),
    widget_status:() => {
        for(const control of fixtureStates['automation.runner'].actions) {
            if(control.id==='start') control.enabled=!fixtureStates['automation.runner'].active;
            if(control.id==='stop') control.enabled=fixtureStates['automation.runner'].active;
        }
        const entries=fixtureChat.logs.map((message,index)=>({channel:[21,6,999][index]??6,message,
            character:index === 1 ? "林雨霞" : null,...fixtureChatStyles[index]}));
        const channels=[...new Set(entries.map(row=>row.channel))].sort((a,b)=>a-b).map(id=>({id,label:"类型 "+id}));
        return {version:1,widgets:structuredClone(fixtureStates),chat:{...structuredClone(fixtureChat),entries,channels}};
    },
    start_chat:() => {fixtureChat.active=true;fixtureChat.message="正在持续读取聊天记录";fixtureChat.logs=[
        "[2026-11-27 12:29:57] [历史 #1] [系统公告] 欢迎进入游戏",
        "[2026-11-27 12:30:00] [采集 #2] [道具／收益提示] 玩家：你好 <img src=x>！\n第二行正文",
    ];fixtureChat.count=2;},
    stop_chat:() => {fixtureChat.active=false;fixtureChat.message="聊天读取已停止";},
    clear_chat:() => {fixtureChat.logs=[];fixtureChat.count=0;},
    chat_open_folder:() => {fixtureCalls.push(['chat_open_folder']);},
    save_widget_layout:document => {fixtureSaved=structuredClone(document);return {document:structuredClone(document),revision:"saved"};},
    widget_action:(...args) => {fixtureCalls.push(args);},
    open_widget_window:(...args) => {fixtureCalls.push(["window", ...args]);},
    set_widget_window_on_top:(ident, enabled) => {
        fixtureCalls.push(["pin", ident, enabled]); return enabled;
    },
    widget_window_status:(ident, source) => {
        const {version, widgets, chat} = fixtureHandlers.widget_status();
        const key = ident === "logs" ? source : ident;
        return {version, widgets:key ? {[key]:widgets[key]} : {}, chat};
    },
    stop_all:() => {fixtureCalls.push(["stop_all"]);},
    notification_load:() => ({document:{enabled:false,url:"ws://127.0.0.1:3001/",target_type:"private",target_id:"",mention_id:""},revision:"",token_saved:true}),
    notification_status:() => "QQ 通知尚未发送",
    notification_save:(document,revision,token) => {fixtureCalls.push(["notification_save",document,revision,token]);return {document,revision:"saved",token_saved:true};},
    notification_test:(document,token) => {fixtureCalls.push(["notification_test",document,token]);},
    memory_config:() => ({document:{use_working_set:true,working_set_mb:8000,use_available:true,available_gb:4,
        cooldown_minutes:3,clean_residual:false},revision:""}),
    memory_status:() => ({running:false,releasing:false,cleaning_residual:false,
        available:12.5*1024**3,total:32*1024**3,processes:[],logs:[]})
};
window.pywebview = {api:new Proxy({}, {get:(_,name) => async (...args) => {
    if (!fixtureHandlers[name]) return {ok:false,error:"Unexpected API: "+name};
    return {ok:true,data:await fixtureHandlers[name](...args)};
}})};

window.addEventListener("load", async () => {
    const check = (condition, message) => {if (!condition) throw new Error(message);};
    const wait = () => new Promise(resolve => setTimeout(resolve, 50));
    try {
        window.dispatchEvent(new Event("pywebviewready"));
        await wait(); await wait();
        if (widgetWindow) {
            const pin = $("widget-window-pin");
            await pin.onclick();
            check(pin.getAttribute("aria-pressed")==="true" && fixtureCalls.at(-1)[1]===widgetWindow,
                  "pin changes the current window");
            await pin.onclick();
            check(pin.getAttribute("aria-pressed")==="false", "pin can be turned off");
            check(document.querySelector(".app-header").offsetHeight===0, "small window hides the dashboard header");
            if (widgetWindow === "logs") {
                check(cards.size===0 && logView==="chat" && !$("chat-controls").hidden, "logs window opens the selected tab");
                await $("chat-start").onclick();
                check($("home-events").children.length===2 && $("chat-stop").disabled===false, "chat controls work");
                $("runtime-tab").click();
                await refreshHome();
                check($("home-events").textContent.includes("检查客户端"), "runtime logs remain available");
            } else {
                const card = cards.get(widgetWindow);
                check(cards.size===1 && card && !card.hidden, "small window shows one card");
                check(card.querySelector(".widget-popout") === pin, "small window replaces popout with pin");
                if (widgetWindow === "guard.overview") {
                    await card.querySelector("[data-action=stop]").onclick();
                    check(JSON.stringify(fixtureCalls.at(-1))==='["guard.overview","stop",null]', "card uses shared actions");
                }
            }
            document.body.dataset.testResult="passed";
            return;
        }
        const widgetStatus = fixtureHandlers.widget_status;
        fixtureHandlers.widget_status = () => ({...widgetStatus(), game:{...fixtureGame}});
        await $("start-game").onclick();
        check(fixtureCalls.at(-1)[0]==='start_game' && $("start-game").disabled && !$("end-game").disabled,
              'starting the game disables duplicates and leaves end available');
        const confirm = window.confirm;
        try {
            window.confirm = () => false;
            await $("end-game").onclick();
            check(fixtureCalls.at(-1)[0]==='start_game', 'canceling confirmation leaves the launch running');
            window.confirm = () => true;
            await $("end-game").onclick();
            check(fixtureCalls.at(-1)[0]==='end_game' && $("game-status").textContent==='已结束 2 个游戏进程'
                  && !$("start-game").disabled, 'end confirms exit and lets the user start again');
        } finally {
            window.confirm = confirm;
        }
        fixtureCalls.splice(0,2);
        check(!$("clicker-enabled").checked, "autoclicker defaults off");
        $("clicker-enabled").checked=true;
        await $("clicker-enabled").onchange();
        check(fixtureClicker.enabled && $("clicker-enabled").checked, "autoclicker switch enables backend");
        fixtureClicker.active=true;
        await refreshHome();
        check($("clicker-state").textContent.includes("100 次/秒"), "autoclicker active state renders");
        fixtureClicker.active=false;
        $("clicker-enabled").checked=false;
        await $("clicker-enabled").onchange();
        check(!fixtureClicker.enabled, "autoclicker switch disables backend");
        check(cards.size === 6, "six provider cards render");
        const popoutCard = cards.get("guard.overview");
        const guardBounds = popoutCard.getBoundingClientRect();
        await popoutCard.querySelector(".widget-popout").onclick();
        const [command, widget, size, grid] = fixtureCalls.pop();
        check(command==="window" && widget==="guard.overview" && grid==="2x1" &&
              size[0]===Math.round(guardBounds.width) && size[1]===Math.round(guardBounds.height),
              "card opens its own window with the rendered dimensions");
        await $("open-logs-window").onclick();
        const logWindow = fixtureCalls.pop();
        check(logWindow.slice(0, 2).join("|")==="window|logs" && logWindow.slice(4).join("|")==="runtime|guard.overview",
              "logs open with the active tab and source");
        const farmingCard=cards.get("farming.overview");
        check(farmingCard.dataset.size === "1x1" && farmingCard.textContent.includes("每 5 分钟后台按一次 F1") &&
              farmingCard.querySelector('[data-action="start"]').textContent === "启动",
              "farming card renders its interval and start control");
        const idleFarming = fixtureStates["farming.overview"];
        const lockMap = farmingCard.querySelector(".farming-lock-map input");
        check(lockMap?.type === "checkbox" && !lockMap.checked && !lockMap.disabled, "map option is initially unchecked");
        lockMap.checked = true;
        lockMap.onchange();
        await farmingCard.querySelector('[data-action="start"]').onclick();
        check(fixtureCalls.pop().join("|") === "farming.overview|start|true", "startup submits the specified map option");
        fixtureStates["farming.overview"] = {active:true,lock_map:true,metrics:[{label:"F1",value:"04:59"},{label:"轮回",value:"10:59"}],
            actions:[{id:"stop",label:"停止"}]};
        await refreshHome();
        check([...farmingCard.querySelectorAll(".widget-metrics dd")].map(node=>node.textContent).join(",") === "04:59,10:59" &&
              farmingCard.querySelector('[data-action="stop"]'), "farming card shows both countdowns while running");
        check(farmingCard.querySelector(".farming-lock-map input:checked:disabled"), "specified map is locked while running");
        fixtureStates["farming.overview"] = idleFarming;
        await refreshHome();
        const overview=cards.get("character.overview");
        check(overview.textContent.includes("世界綜合Boss模式－次元的戰場（993267201）"), "character instance map name and id render");
        check(overview.textContent.includes("X -552，Y 738")&&overview.textContent.includes("298"), "character coordinates and level render");
        check(!cards.get("guard.overview").textContent.includes("当前坐标")&&!cards.get("guard.overview").textContent.includes("当前地图"), "guard card omits location");
        const [profile, handbook, trade, bosses]=["profile","handbook","trade","bosses"]
            .map(name=>overview.querySelector(".character-"+name).getBoundingClientRect());
        const overviewBody=overview.querySelector(".widget-body");
        check(profile.bottom<handbook.top&&handbook.top===trade.top&&trade.top===bosses.top&&
              Math.round(overview.getBoundingClientRect().height)===220&&overviewBody.scrollHeight<=overviewBody.clientHeight&&
              overviewBody.scrollWidth<=overviewBody.clientWidth&&bosses.right<=overviewBody.getBoundingClientRect().right,
              `profile and three summary tiles fit 4x2 without scrolling (${overviewBody.scrollWidth}/${overviewBody.clientWidth}, ${overviewBody.scrollHeight}/${overviewBody.clientHeight}, ${bosses.right}/${overviewBody.getBoundingClientRect().right}, ${profile.bottom}/${handbook.top}/${trade.top}/${bosses.top})`);
        check(overview.querySelector(".character-handbook strong").textContent==="1 / 12"&&
              overview.querySelector(".character-handbook button").textContent==="同步"&&
              !overview.textContent.includes("每日跑環"), "handbook card displays only the overall counts");
        check(overview.textContent.includes("308,901")&&overview.textContent.includes("礼物 4 份")&&
              overview.textContent.includes("36次击杀")&&overview.textContent.includes("关键掉落 4 件")&&
              !overview.textContent.includes("路西德★極限"), "card displays only trade and Boss totals");
        const originalCharacter = structuredClone(fixtureStates["character.overview"]);
        const switched = fixtureStates["character.overview"];
        switched.message = "等待登录角色";
        switched.metrics.forEach(metric => {metric.value = "未确认";});
        switched.actions[0].enabled = false;
        switched.overview = {...switched.overview, handbook:{message:"等待确认当前角色",text:""}, trade:null, bosses:[], key_drops:0};
        await refreshHome();
        check(overview.textContent.includes("等待登录角色")&&!overview.textContent.includes("308,901")&&
              overviewBody.scrollHeight<=overviewBody.clientHeight&&overviewBody.scrollWidth<=overviewBody.clientWidth,
              "switching or logging out clears the old data and still fits without scrolling");
        switched.message = "聊天读取已停止，请检查客户端的状态和守护设置";
        await refreshHome();
        check(overviewBody.scrollHeight<=overviewBody.clientHeight&&overviewBody.scrollWidth<=overviewBody.clientWidth&&
              overview.querySelector(".character-status").title===switched.message, "long status fits within the profile row");
        switched.message = "";
        switched.metrics = structuredClone(originalCharacter.metrics);
        switched.metrics[0].value = "新角色";
        switched.overview.trade = {trips:0,tokens:0,gifts:{},unknown_gifts:0};
        await refreshHome();
        check(overview.textContent.includes("新角色")&&overview.textContent.includes("0次击杀")&&
              !overview.textContent.includes("308,901"), "new character does not inherit trade or Boss totals");
        fixtureStates["character.overview"] = originalCharacter;
        await refreshHome();
        overview.querySelector(".character-open").click();await wait();
        check(fixtureCalls.pop()[0]==="open_character_overview", "detail opens its own window");
        const refresh=overview.querySelector("[data-action=refresh]");
        refresh.click();await wait();
        check(fixtureCalls.pop()[1]==="refresh"&&overview.querySelector("[data-action=refresh]")===refresh, "refresh uses stable widget action");
        check(cards.get("guard.overview").textContent.includes("当前角色")&&cards.get("guard.overview").textContent.includes("林雨霞"),"guard current character name renders");
        check(document.body.textContent.includes("138,500"), "profit exceeds display cap");
        const firstRect=cards.get("guard.overview").getBoundingClientRect();
        const secondRect=cards.get("memory.overview").getBoundingClientRect();
        check(firstRect.height === 105 && secondRect.height === 105, "guard and memory use one grid row");
        if (fixtureWidth >= 520) check(firstRect.top === secondRect.top && firstRect.right < secondRect.left, "two columns at default width");
        else check(firstRect.bottom < secondRect.top, "single column on narrow windows");
        for (const type of ["guard.overview", "memory.overview"]) {
            const card = cards.get(type), body = card.querySelector(".widget-body");
            const [first, second] = body.querySelectorAll(".widget-metrics>div");
            check(first.offsetTop === second.offsetTop && body.scrollHeight <= body.clientHeight,
                  "both metrics fit side by side for " + type);
            const buttons = [...card.querySelectorAll(".widget-heading [data-action]:not([hidden])")];
            check(buttons.length === 2 && buttons.every(button => button.getBoundingClientRect().right <= card.getBoundingClientRect().right),
                  "both actions fit in the heading for " + type);
        }
        const selected = cards.get("automation.runner").querySelector(".widget-choice");
        selected.value="trade/b";
        await refreshHome();
        check(cards.get("automation.runner").querySelector(".widget-choice") === selected && selected.value === "trade/b", "poll preserves controls");
        fixtureStates["automation.runner"].active=false;
        fixtureStates["automation.runner"].current_choice=null;
        await refreshHome();
        const kind=cards.get('automation.runner').querySelector('.widget-kind');
        kind.value='洗属性';kind.dispatchEvent(new Event('change'));
        check(cards.get("trade.statistics").hidden, "wash selection immediately hides trade widget");
        check(!cards.get("guard.overview").hidden && !cards.get("memory.overview").hidden, "independent widgets remain visible");
        setEditing(true);
        check(!cards.get("trade.statistics").hidden, "editing exposes conditional widgets");
        setEditing(false);
        check(cards.get("trade.statistics").hidden, "leaving editor reapplies context");
        fixtureStates["automation.runner"].active=true;
        fixtureStates["automation.runner"].current_choice="trade/a";
        await refreshHome();
        check(!cards.get("trade.statistics").hidden, "running trade overrides inactive wash selection");
        check(cards.get("automation.runner").querySelector(".widget-choice").value === "trade/a", "running script synchronizes selector");
        fixtureStates["automation.runner"].current_choice="wash/a";
        await refreshHome();
        check(cards.get("trade.statistics").hidden, "running wash hides trade statistics");
        fixtureStates["automation.runner"].current_choice="trade/b";
        await refreshHome();
        const stop = cards.get("guard.overview").querySelector("[data-action=stop]");
        stop.click(); await wait();
        check(fixtureCalls[0][0] === "guard.overview" && fixtureCalls[0][1] === "stop", "generic action dispatch");
        setEditing(true);
        for (const [size, height] of [["2x4",450],["4x4",450],["4x2",220]]) {
            const sizeSelect=cards.get("trade.statistics").querySelector(".widget-tools select");
            sizeSelect.value=size;
            sizeSelect.dispatchEvent(new Event("change"));
            const sized=cards.get("trade.statistics").getBoundingClientRect();
            check(Math.round(sized.height) === height, "declared grid row span " + size);
            if (size.startsWith("4")) check(Math.round(sized.width) === $("widget-grid").clientWidth, "declared grid column span " + size);
        }
        moveWidget(0, 3);
        check(layout.document.widgets[3].type === "guard.overview", "reorder");
        check(cards.get("automation.runner").querySelector(".widget-choice").value === "trade/b", "layout edits preserve selected script");
        const card = cards.get("guard.overview");
        [...card.querySelectorAll("button")].find(b => b.textContent === "移除").click();
        check(!cards.has("guard.overview") && fixtureCalls.length === 1, "remove never stops business");
        check($("running-summary").textContent.includes("游戏守护"), "hidden running task stays visible");
        [...$("widget-picker").querySelectorAll("button")].find(b => b.textContent.includes("游戏守护")).click();
        $("save-layout").click(); await wait();
        check(fixtureSaved.widgets.at(-1).type === "guard.overview" && !editing, "save layout");
        await loadHome();
        check(layout.document.widgets.find(w => w.type === "trade.statistics").size === "4x2", "grid span survives reload");
        const originalMemory=structuredClone(fixtureStates["memory.overview"]);
        fixtureStates["memory.overview"]={error:"sample unavailable",metrics:[],actions:[],logs:[]};
        await refreshHome();
        check(cards.get("memory.overview").textContent.includes("sample unavailable"), "provider error displayed");
        check(cards.get("trade.statistics").textContent.includes("138,500"), "other provider unaffected");
        fixtureStates["memory.overview"]=originalMemory;
        await refreshHome();
        // An additional submodule uses exactly the same host renderer.
        fixtureCatalog.push({type:"example.child",title:"测试子模块",sizes:["1x2","2x2"],default_size:"1x2",visible_when:{source:"automation.runner",choice_prefix:"wash/"}});
        fixtureStates["example.child"]={metrics:[{label:"结果",value:123}],logs:[],actions:[]};
        await loadHome();
        setEditing(true);
        [...$("widget-picker").querySelectorAll("button")].find(b => b.textContent.includes("测试子模块")).click();
        await refreshHome();
        check(cards.get("example.child").textContent.includes("123"), "new submodule renders without host change");
        check(cards.get("example.child").dataset.size === "1x2", "new module default grid size");
        check([...cards.get("example.child").querySelector(".widget-tools select").options].map(option => option.value).join() === "1x2,2x2", "only provider-declared sizes offered");
        setEditing(false);
        check(cards.get("example.child").hidden, "new submodule visibility declaration works without host changes");
        fixtureStates["automation.runner"].current_choice="wash/a";
        await refreshHome();
        check(!cards.get("example.child").hidden && cards.get("trade.statistics").hidden, "exclusive submodules follow same script context");
        fixtureStates["automation.runner"].current_choice="trade/b";
        // Restore the product default for screenshots.
        fixtureCatalog.pop(); delete fixtureStates["example.child"];
        fixtureSaved={version:2,widgets:fixtureCatalog.map(item => ({type:item.type,size:item.default_size}))};
        await loadHome(); setEditing(false); await refreshHome();
        check(logView==='runtime'&&$('chat-controls').hidden,'runtime logs are the default');
        $('chat-tab').click();
        check(!$("chat-controls").hidden && $("chat-stop").disabled, "chat source exposes controls independently of widgets");
        $('chat-folder').click(); await wait();
        check(fixtureCalls.at(-1)[0]==='chat_open_folder','chat folder button opens local log directory');
        $("chat-start").click(); await wait();
        check($("chat-start").disabled && !$("chat-stop").disabled, "chat start state");
        check($("running-summary").textContent.includes("游戏聊天"), "chat participates in running summary");
        const currentChatRow = $("home-events").lastElementChild;
        const pastChatRow = $("home-events").firstElementChild;
        check(currentChatRow.querySelector(".chat-message").textContent === "玩家：你好 <img src=x>！\n第二行正文" &&
              !currentChatRow.querySelector("img"), "chat body preserves plain text and original line breaks");
        check(currentChatRow.querySelector(".chat-time").textContent === "2026-11-27 12:30:00" &&
              currentChatRow.querySelector(".chat-channel").textContent === "道具／收益提示" &&
              currentChatRow.querySelector(".chat-sequence").textContent === "#2" &&
              pastChatRow.querySelector(".chat-sequence").textContent === "历史 #1" &&
              !pastChatRow.querySelector(".chat-character"), "chat details preserve date, category, sequence and history");
        check(currentChatRow.querySelector(".chat-meta").getBoundingClientRect().bottom <
              currentChatRow.querySelector(".chat-message").getBoundingClientRect().top,
              "chat details and body occupy separate lines");
        const captureRole = $("home-events").querySelector(".chat-character");
        check(captureRole?.textContent === "林雨霞" && captureRole.title === "采集角色",
              "chat shows the capture character beside the original message");
        const list = $("home-events");
        const originalHeight = list.clientHeight;
        const expand = $("expand-logs");
        $("chat-channel").value = "6";
        $("chat-channel").dispatchEvent(new Event("change"));
        expand.click();
        await refreshHome();
        check(expand.getAttribute("aria-expanded")==="true"&&list.clientHeight>originalHeight+100&&$("home-main").clientHeight===0,
              "expanded logs use the window height");
        check($("chat-channel").value==="6"&&fixtureChat.active&&list.textContent.includes("玩家：你好"),
              "expanded logs retain chat capture and the filter");
        expand.click();
        check(expand.getAttribute("aria-expanded")==="false"&&$("home-main").clientHeight>0,
              "restoring logs shows the home cards");
        $("chat-channel").value = "";
        $("chat-channel").dispatchEvent(new Event("change"));
        await loadHome(); await refreshHome();
        check(logView === "chat", "chat tab survives layout reload");
        const chatText=$('home-events').textContent;
        $('runtime-tab').click();
        check($('chat-controls').hidden&&!$('log-source-label').hidden&&fixtureChat.active,'runtime tab never stops chat');
        $('chat-tab').click();
        check($('home-events').textContent===chatText,'tab switching preserves event text and timestamps');
        $("chat-clear").click(); await wait();
        check($("home-events").textContent.includes("暂无运行记录") && fixtureChat.active, "clear leaves capture running");
        $("chat-stop").click(); await wait();
        check(!$("chat-start").disabled && $("chat-stop").disabled, "chat stops independently");
        fixtureChat.logs=[
            "[2026-11-27 12:30:00] [采集 #2] [公告／任务] BOSS-斯烏★極限：由 <> 組成的攻堅隊成功擊殺<undefined> 用時<0分35秒>",
            "[2026-11-27 12:30:02] [采集 #3] [道具／收益提示] 已獲得火焰羽毛 道具30 個。",
        ];
        await refreshHome();
        check($("home-events").classList.contains("game-chat"),"chat uses the dedicated list styling");
        const announcement = $("home-events").firstElementChild.querySelector(".chat-message");
        check(getComputedStyle(announcement).color === "rgb(255, 255, 0)" &&
              getComputedStyle(announcement).backgroundColor === "rgba(0, 0, 0, 0)",
              "chat body restores the game font colour and transparent background");
        fixtureChatStyles[0]={foreground:"#770042ff",background:"#ffbfddcc"};await refreshHome();
        const highlightedRow = $("home-events").firstElementChild;
        const highlightedBody = getComputedStyle(highlightedRow.querySelector(".chat-message"));
        check(highlightedBody.color === "rgb(119, 0, 66)" && highlightedBody.backgroundColor === "rgba(255, 191, 221, 0.8)" &&
              getComputedStyle(highlightedRow.querySelector(".chat-meta")).backgroundColor === "rgba(0, 0, 0, 0)",
              "game font and translucent highlight apply to the body and refresh without a text change");
        showLogView('runtime');
        check(!$("home-events").classList.contains("game-chat")&&!$("home-events").querySelector("li[style]"),"runtime logs keep original styling");
        showLogView('chat');
        const channel=$("chat-channel");
        channel.value="21";channel.dispatchEvent(new Event("change"));
        check($("home-events").textContent.includes("BOSS-")&&!$("home-events").textContent.includes("火焰羽毛"),"filter original announcement type");
        channel.value="6";channel.dispatchEvent(new Event("change"));
        check($("home-events").textContent.includes("火焰羽毛")&&!$("home-events").textContent.includes("BOSS-"),"filter original item type");
        fixtureChat.logs.push("[12:30:03 #4] 未知类型原文");await refreshHome();
        check(channel.value==="6","new types preserve filter selection");
        channel.value="999";channel.dispatchEvent(new Event("change"));
        check($("home-events").textContent.includes("未知类型原文"),"unknown types remain available");
        check(!$("home-events").firstElementChild.getAttribute("style"),"reject non-colour CSS from entries");
        fixtureChat.logs.pop();await refreshHome();
        check(channel.value==="999"&&$("home-events").textContent.includes("暂无该类型记录"),"expired type keeps selection without showing other messages");
        channel.value="";channel.dispatchEvent(new Event("change"));
        check($("home-events").children.length===2,"all restores both types");
        const shortChatLog = fixtureChat.logs;
        fixtureChat.logs = Array.from({length:24}, (_, index) =>
            `[2026-11-27 12:30:00] [采集 #${index + 1}] [类型 1] 聊天记录 ${index + 1}`);
        await refreshHome();
        check(list.scrollTop > 0 && atLogBottom(list) && list.lastElementChild.textContent.includes("聊天记录 24"),
              "the newest chat is at the bottom and visible on arrival");
        list.scrollTop = 150;
        const readingPosition = list.scrollTop;
        fixtureChat.logs.push("聊天记录 25");await refreshHome();
        check(list.scrollTop === readingPosition, "appending chat keeps the reading position when scrolled up");
        const discardedHeight = list.children[1].offsetTop - list.firstElementChild.offsetTop;
        fixtureChat.logs.shift();await refreshHome();
        check(Math.abs(list.scrollTop - (readingPosition - discardedHeight)) <= 1,
              `discarding old chat keeps the current rows in view (${list.scrollTop}, ${readingPosition - discardedHeight})`);
        list.scrollTop = list.scrollHeight;
        fixtureChat.logs.push("聊天记录 26");await refreshHome();
        check(atLogBottom(list) && list.lastElementChild.textContent === "聊天记录 26", "the bottom follows incoming chat again");
        expand.click();expand.click();
        check(atLogBottom(list), "resizing the log keeps the newest entry in view when following");
        fixtureChat.logs = shortChatLog;await refreshHome();
        const runtimeSource = $('log-source');
        const previousRuntimeSource = runtimeSource.value;
        const runnerLogs = fixtureStates['automation.runner'].logs;
        const stamp = "[2026-11-27 18:22:27] ";
        const inventory = stamp + "后台洗怪怪，方块库存 20807 个，本批还可用 4155 个";
        const result = [stamp + "当前词条（方块库存 20807 个）|规则：测试|不达标|来源：内存",
            "1. 魔法攻撃力：+14% [内存]",
            "2. DEX：+14% [内存] | 已匹配「条件组 2」（数值=+14）",
            "3. <img src=x> [内存] | 候选匹配，未计入名额",
            "匹配组「条件组 1」：0/2", "匹配组「条件组 2」：1/1",
            "处理：继续洗属性（高于本批停止库存时）"].join("\n");
        const confirmed = stamp + "属性达标，方块库存 20806 个";
        const noMatch = result.replace(result.split("\n")[2], "2. DEX：+14% [内存]")
            .replace(result.split("\n")[3], "3. LUK：+14% [内存]").replace("：1/1", "：0/1");
        const stopped = stamp + "自动化已停止，后续登入恢复已暂停";
        fixtureStates['automation.runner'].logs = [inventory, result, confirmed, noMatch, stopped];
        runtimeSource.value = 'automation.runner';
        showLogView('runtime');await refreshHome();
        const recognition = list.children[1];
        check(list.firstElementChild.querySelector(".runtime-neutral")?.textContent === inventory &&
              list.children[2].querySelector(".runtime-hit")?.textContent === confirmed,
              "runtime log highlights completion and displays the newest entry last");
        check(recognition.textContent === result && !recognition.querySelector("img") &&
              [...recognition.querySelectorAll(".runtime-warn")].some(node => node.textContent.includes("未计入名额")) &&
              [...recognition.querySelectorAll(".runtime-hit")].map(node => node.textContent).join("\n") ===
                [result.split("\n")[2], "匹配组「条件组 2」：1/1"].join("\n"),
              "recognition highlights confirmed matches and pending candidates while preserving literal text");
        check(getComputedStyle(recognition.querySelector(".runtime-hit")).backgroundColor !==
              getComputedStyle(recognition.querySelector(".runtime-warn")).backgroundColor,
              "confirmed matches and candidates have distinct backgrounds");
        const missed = list.children[3];
        check(missed.textContent === noMatch && missed.classList.contains("runtime-result") &&
              missed.querySelector(".runtime-warn")?.textContent === "不达标" &&
              [...missed.querySelectorAll(".runtime-count")].map(node => node.textContent).join(",") === "0/2,0/1" &&
              missed.querySelector(".runtime-info")?.textContent === "处理：继续洗属性" &&
              list.lastElementChild.querySelector(".runtime-stop")?.textContent === stopped,
              "a run without matches still highlights its outcome, zero progress and next action");
        const ruleHeader = stamp + "当前词条（方块库存 20807 个）|规则：2终+攻敏、";
        const suffix = "|来源：内存";
        const plain = renderRuntimeEntry(ruleHeader + "3持续" + suffix);
        const hit = renderRuntimeEntry(ruleHeader + "【命中：3持续】" + suffix);
        check(!plain.querySelector("mark") && plain.classList.contains("runtime-result") &&
              hit.textContent === plain.textContent &&
              hit.querySelectorAll(".runtime-hit").length === 1 &&
              hit.querySelector(".runtime-hit").textContent === "3持续",
              "current log highlights only the winning rule without adding status text");
        const chaosEvents = [
            ["强混 · 第 2/1000 轮 · 已成功 1/3 次 · 卷轴 8069/6288/3437", ".runtime-info", "第 2/1000 轮"],
            ["强混 · 等待确认升级结果", ".runtime-neutral:last-child", "等待确认升级结果"],
            ["强混 · 第 1 次成功，单次 力量 8 敏捷 0，累计 力量 8 敏捷 0", ".runtime-hit", "第 1 次成功"],
            ["强混 · 累计属性未达标", ".runtime-warn", "累计属性未达标"],
            ["强混 · 开始还原", ".runtime-info", "开始还原"],
            ["强混 · 升级失败，祝福卷轴已保护升级次数和属性", ".runtime-warn", "升级失败，祝福卷轴已保护升级次数和属性"],
            ["强混 · 成功 3 次并达标 · 力量 16", ".runtime-hit", "成功 3 次并达标 · 力量 16"],
            ["未能确认强混升级结果，已停止", ".runtime-stop", "未能确认强混升级结果，已停止"],
        ];
        fixtureStates['automation.runner'].logs = chaosEvents.map(([message]) => stamp + message);
        await refreshHome();
        check(chaosEvents.every(([message, selector, highlighted], index) =>
            list.children[index].textContent === stamp + message &&
            list.children[index].querySelector(selector)?.textContent === highlighted),
            "chaos logs distinguish progress, results, waiting, reset and stop without changing original text");
        check(list.children[1].classList.contains("chaos-wait"), "waiting steps use a compact row");
        const [single, total] = list.children[2].querySelectorAll(".chaos-stats");
        check(list.children[2].classList.contains("runtime-result") && single.textContent.startsWith("单次 ") &&
              total.textContent.startsWith("累计 ") && total.offsetTop > single.offsetTop,
              "chaos gains and totals are displayed on separate lines of the result");
        const tradeEvents = [
            ["正在运行跑商：海豹皮革（内置）", "runtime-info"],
            ["跑商 · 开始第 1/3 轮", "runtime-info"],
            ["海豹皮革 · 已确认活动倒计时递减", "runtime-info"],
            ["海豹皮革 · 地图 993000802 飞往光门", "runtime-info"],
            ["海豹皮革 · 993000802：取消飞行，第1/4次", "runtime-neutral"],
            ["跑商 · 已确认买入海豹皮革 1 件，单价 36，账面余额 14", "runtime-info"],
            ["跑商 · 已确认卖出海豹皮革 1 件，单价 126，账面余额 140", "runtime-hit"],
            ["跑商 · 已完成第 1/3 轮。净赚 101750 金币，已存入 101750，储存总额 1057573，回执已关闭", "runtime-hit"],
            ["跑商 · 报价变化（已售罄），核对货舱后重新报价", "runtime-warn"],
            ["跑商已完成 1/3 轮。未确认存币回执的储存总额", "runtime-warn"],
            ["未确认存币回执的储存总额", "runtime-warn"],
        ];
        fixtureStates['automation.runner'].logs = tradeEvents.map(([message]) => stamp + message);
        await refreshHome();
        check(tradeEvents.every(([message, tone], index) =>
            list.children[index].textContent === stamp + message &&
            list.children[index].lastElementChild.classList.contains(tone)),
            "trade milestones, ordinary navigation and warnings are visually distinct and retain original text");
        check(list.querySelectorAll(".trade-settlement").length === 1 &&
              list.querySelector(".trade-settlement").textContent.includes("储存总额 1057573"),
              "the confirmed settlement stands out from normal orders and incomplete rounds");
        const tripEntries = [
            "跑商 · 已确认买入海豹皮革 1 件，单价 36，账面余额 14",
            "跑商 · 已在993000814门口，准备原地出售",
            "跑商 · 报价变化（已售罄），核对货舱后重新报价",
            "跑商 · 已确认卖出海豹皮革 1 件，单价 126，账面余额 140",
            "跑商完成 1 趟（已确认卖出）",
            "跑商 · 已确认买入 3 个棉花團，单价 36",
            "跑商 · 已确认卖出 3 个棉花團，单价 126",
            "跑商完成 2 趟（已确认卖出）",
            "跑商 · 已确认买入海豹皮革 4 件，单价 36",
            "跑商 · 已确认卖出海豹皮革 2 件，单价 126",
            "跑商 · 已确认买入海豹皮革 3 件，单价 36",
            "跑商 · 已确认卖出棉花團 3 件，单价 126",
            "跑商 · 已确认买入海豹皮革 5 件，单价 36",
            "跑商 · 开始第 2/3 轮",
            "跑商 · 已确认卖出海豹皮革 5 件，单价 126",
            "跑商 · 已确认买入海豹皮革 6 件，单价 36",
        ];
        fixtureStates['automation.runner'].logs = tripEntries.map(message => stamp + message);
        await refreshHome();
        check([...list.children].every((row, index) => row.textContent === stamp + tripEntries[index]) &&
              list.querySelectorAll('.trade-trip').length === 8 &&
              list.children[0].classList.contains('trade-trip-start') && list.children[4].classList.contains('trade-trip-end') &&
              list.children[5].classList.contains('trade-trip-start') && list.children[7].classList.contains('trade-trip-end'),
              "matching purchases, sales and completion records are grouped without regrouping unrelated events");
        fixtureStates['automation.runner'].logs.push(stamp + "跑商 · 已确认卖出海豹皮革 6 件，单价 126");
        await refreshHome();
        check(list.children[15].classList.contains('trade-trip-start') && list.lastElementChild.classList.contains('trade-trip-end'),
              "an open purchase joins a trip once its matching sale arrives");
        fixtureStates['automation.runner'].logs = ["御龙魔 · 完整循环：开始第 1/1 次", "御龙魔第 5 图，地图 240100800",
            "御龙魔 · 完整循环：已确认领奖并返回组队大厅，完成 1/1 次", "御龙魔完整流程已完成 1/1 次，当前位于组队大厅"
        ].map(message => stamp + message);
        await refreshHome();
        check(list.querySelectorAll('.party-round').length === 3 && list.children[2].classList.contains('party-round-complete'),
              "home logs group a confirmed party round and leave the batch summary separate");
        fixtureStates['automation.runner'].logs = runnerLogs;
        runtimeSource.value = previousRuntimeSource;
        showLogView('chat');
        $("notice").textContent="";
        check(!cards.has("familiar.results"),"familiar widget is absent before opening module");
        $("open-familiar").click(); await wait();
        check(fixtureCalls.at(-1)[0] === "open_familiar", "familiar module opens independently of widgets");
        $("open-boss-drops").click(); await wait();
        check(fixtureCalls.at(-1)[0] === "open_boss_drops", "ledger opens a separate native window");
        fixtureCatalog.push({type:"familiar.results",title:"怪怪",sizes:["2x2","4x2"],default_size:"2x2"});
        fixtureStates["familiar.results"]={message:"等待新结果",active:true,
            metrics:[{label:"剩余数量",value:912608},{label:"本批结果",value:10,unit:"张"}],
            actions:[{id:"start",label:"开始读取",enabled:false},{id:"stop",label:"停止读取",enabled:true},
                {id:"settings",label:"打开怪怪"}],logs:["等待新结果"]};
        for(const control of fixtureStates['familiar.results'].actions) if(['start','stop'].includes(control.id)) control.hide_when_disabled=true;
        layout.document.widgets.unshift({type:"familiar.results",size:"2x2"});
        renderLayout();await refreshHome();
        const familiar=cards.get("familiar.results"),metrics=familiar.querySelector(".widget-metrics");
        check(metrics.children.length===2&&familiar.textContent.includes("912,608"),"compact familiar quantity and progress render");
        check(familiar.textContent.includes("本批结果")&&!familiar.textContent.includes("启动脚本"),"reader has no duplicate task execution controls");
        check(Math.round(familiar.getBoundingClientRect().height)===220,"familiar keeps the standard height");
        const body=familiar.querySelector(".widget-body");
        check(body.scrollHeight<=body.clientHeight+1,"compact progress and controls fit without scrolling");
        fixtureStates["familiar.results"].metrics[0].value=912598;
        fixtureStates["familiar.results"].metrics[1].value=1;
        await refreshHome();
        check(familiar.textContent.includes("912,598")&&familiar.textContent.includes("1 张"),"independent reader result refreshes live");
        [...familiar.querySelectorAll("button")].find(button=>button.textContent==="打开怪怪").click();await wait();
        check(fixtureCalls.at(-1)[1]==="settings","compact widget opens detailed module");
        const runnerState=fixtureStates["automation.runner"];
        runnerState.active=false;runnerState.current_choice=null;
        await refreshHome();
        const party=cards.get("automation.runner"),repeat=party.querySelector(".widget-repeat"),partyChoice=party.querySelector(".widget-choice");
        const taskKind=party.querySelector(".widget-kind");
        taskKind.value="组队";taskKind.dispatchEvent(new Event("change"));
        check(partyChoice.value==="party/escape/circuit","party kind selects its own route");
        check(repeat.value==="1"&&!repeat.disabled&&!repeat.closest("label").hidden,"full circuit count appears only for circuit");
        const beforeInvalid=fixtureCalls.length;
        repeat.value="0";party.querySelector("[data-action=start]").click();await wait();
        check(fixtureCalls.length===beforeInvalid,"invalid repetition never reaches shared backend");
        repeat.value="3";repeat.dispatchEvent(new Event("input"));
        await refreshHome();
        check(party.querySelector(".widget-repeat")===repeat&&repeat.value==="3","poll preserves repetition input");
        party.querySelector("[data-action=start]").click();await wait();
        check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(["automation.runner","start",{id:"party/escape/circuit",maximum:3}]),"unified task submits repetition count");
        check([...partyChoice.options].every(option=>option.value.endsWith("/circuit")),"home hides single-map tests");
        partyChoice.value="party/pirate/circuit";partyChoice.dispatchEvent(new Event("change"));
        check(!repeat.disabled&&!repeat.closest("label").hidden,"pirate circuit can repeat");
        party.querySelector("[data-action=start]").click();await wait();
        check(fixtureCalls.at(-1)[2].id==="party/pirate/circuit","home starts the pirate circuit");
        partyChoice.value="party/dragon-rider/circuit";partyChoice.dispatchEvent(new Event("change"));
        check(!repeat.disabled&&!repeat.closest("label").hidden,"Dragon Rider circuit can repeat");
        repeat.value="2";party.querySelector("[data-action=start]").click();await wait();
        check(JSON.stringify(fixtureCalls.at(-1)[2])===JSON.stringify({id:"party/dragon-rider/circuit",maximum:2}),"home submits Dragon Rider and its count");
        check(party.querySelector('[data-action=resume_dragon]').hidden,"home hides resume before interruption");
        resumeDragon.enabled=true;await refreshHome();
        const resume=party.querySelector('[data-action=resume_dragon]');
        check(!resume.hidden&&!resume.disabled,"home shows resume after interruption");
        resume.click();await wait();
        check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(["automation.runner","resume_dragon",null]),"home resumes the saved batch without a new repeat count");
        resumeDragon.enabled=false;await refreshHome();
        taskKind.value="怪怪";taskKind.dispatchEvent(new Event("change"));
        check(partyChoice.value==="familiar/cards"&&repeat.closest("label").hidden,"familiar never receives party parameters");
        party.querySelector("[data-action=start]").click();await wait();
        check(fixtureCalls.at(-1)[2]==="familiar/cards","familiar uses same task entry");
        taskKind.value="跑商";taskKind.dispatchEvent(new Event("change"));
        partyChoice.value="trade/seal-leather-builtin";partyChoice.dispatchEvent(new Event("change"));
        check(repeat.value==="1"&&!repeat.closest("label").hidden,"built-in trade shows its own repeat count");
        repeat.value="3";party.querySelector("[data-action=start]").click();await wait();
        check(JSON.stringify(fixtureCalls.at(-1)[2])===JSON.stringify({id:"trade/seal-leather-builtin",maximum:3}),"home submits the trade batch count");
        partyChoice.value="trade/b";partyChoice.dispatchEvent(new Event("change"));
        taskKind.value="洗属性";taskKind.dispatchEvent(new Event("change"));
        const match=party.querySelector('.widget-match');
        check(!match.hidden&&match.querySelector('.widget-match-value').textContent==="原匹配规则"&&!match.querySelector('select,input,button'),
              "wash displays the configured matching rule as read-only text");
        party.querySelector("[data-action=start]").click();await wait();
        check(fixtureCalls.at(-1)[2]==="wash/a","wash passes only the existing script ID");
        taskKind.value="跑商";taskKind.dispatchEvent(new Event("change"));
        check(partyChoice.value==="trade/b"&&match.hidden,"type switching remembers the plan and hides the wash rule");
        runnerState.active=true;runnerState.current_choice="party/escape/circuit";
        runnerState.message="正在执行逃脱完整循环";
        runnerState.metrics=[{label:"当前脚本",value:"逃脱 · 完整循环"},{label:"已完成",value:1,unit:"次"},{label:"目标数量",value:3,unit:"次"}];
        await refreshHome();
        check(repeat.disabled&&partyChoice.disabled&&taskKind.disabled&&partyChoice.value==="party/escape/circuit"&&taskKind.value==="组队","external page task synchronizes and locks all inputs");
        check(!cards.has("automation.party"),"only one task execution card exists");
        check(familiar.textContent.includes("912,598"),"task switching preserves independent reader");
        showLogView("runtime");$("log-source").value="automation.runner";renderLogs();
        layout.document.widgets=[{type:'character.overview',size:'4x2'},{type:'guard.overview',size:'2x1'},{type:'memory.overview',size:'2x1'},
            {type:'automation.runner',size:'4x2'},{type:'familiar.results',size:'2x2'},{type:'trade.statistics',size:'2x2'}];
        renderLayout();await refreshHome();
        const taskBody=cards.get('automation.runner').querySelector('.widget-body');
        const taskStop=cards.get('automation.runner').querySelector('[data-action=stop]');
        check(taskStop.getBoundingClientRect().bottom<=taskBody.getBoundingClientRect().bottom+1,'task stop remains visible when parameters overflow');
        const guardCard=cards.get('guard.overview'),guardBody=guardCard.querySelector('.widget-body');
        check(guardCard.querySelector('[data-action=stop]').getBoundingClientRect().bottom<=guardBody.getBoundingClientRect().bottom+1,'guard stop remains visible with current character');
        $('home-main').scrollTop=0;
        const width=document.body.clientWidth;
        check(!fixtureWidth || width === fixtureWidth, "requested CSS layout width");
        check(document.body.scrollWidth <= width, "no horizontal overflow");
        check($("home-events").getBoundingClientRect().bottom <= innerHeight, "logs remain in viewport");
        $("open-notifications").click(); await wait();
        check($("notification-dialog").open,"QQ configuration entry opens settings dialog");
        check(!$("notification-enabled").checked && $("notification-token").value==="","disabled by default and saved token never echoed");
        check($("notification-mention-label").hidden,"private settings hide member mention");
        $("notification-type").value="group";$("notification-type").dispatchEvent(new Event("change"));
        check(!$("notification-mention-label").hidden&&!$("notification-mention").disabled,"group settings expose member QQ input");
        $("notification-mention").value="987654";
        $("notification-target").value="123456";$("notification-token").value="test-token";
        $("test-notifications").click();await wait();
        check(fixtureCalls.at(-1)[0]==="notification_test","test button uses explicit send endpoint");
        check(fixtureCalls.at(-1)[1].mention_id==="987654","test notification includes member QQ");
        $("save-notifications").click();await wait();
        check(fixtureCalls.at(-1)[0]==="notification_save" && $("notification-token").value==="","save clears token input");
        check(fixtureCalls.at(-1)[1].mention_id==="987654"&&$("notification-mention").value==="987654","member QQ is saved and restored");
        $("notification-type").value="private";$("notification-type").dispatchEvent(new Event("change"));
        check($("notification-mention-label").hidden&&$("notification-mention").disabled,"switching to private disables member QQ");
        check($("notification-dialog").scrollWidth <= $("notification-dialog").clientWidth,"QQ dialog fits narrow viewport");
        $("close-notifications").click();
        $('open-updates').click();await wait();
        check($('update-dialog').open&&$('update-url').value===fixtureUpdate.base_url,'update address loads in dialog');
        check(!$('update-folder').hidden,'installer folder is available before downloading');
        $('update-folder').click();await wait();
        check(fixtureCalls.at(-1)[0]==='update_open_folder','folder button opens the existing updater directory endpoint');
        $('update-url').value='http://127.0.0.1:8888';
        $('update-check').click();await wait();
        check($('update-notice').textContent.includes('先保存'),'unsaved address cannot silently check old server');
        $('update-save').click();await wait();
        check(fixtureUpdate.base_url==='http://127.0.0.1:8888','manual IP change is saved');
        $('update-check').click();await wait();
        check(!$('update-download').hidden&&!$('update-notes').querySelector('img'),'release notes render as text and offer download');
        check(!fixtureCalls.some(call=>call[0]==='update_download'),'checking does not automatically download');
        $('update-download').click();await wait();
        check(!$('update-progress').hidden&&$('update-progress').value===50,'background download progress renders');
        check(!$('update-folder').hidden&&!$('update-folder').disabled,'installer folder stays available during downloading');
        $('update-folder').click();await wait();
        check(fixtureCalls.at(-1)[0]==='update_open_folder','downloading does not block opening installer folder');
        $('close-updates').click();
        check(!fixtureCalls.some(call=>call[0]==='update_install'),'closing dialog never installs');
        fixtureUpdate.phase='ready';fixtureUpdate.installable=false;await refreshUpdate();
        check($('update-install').hidden&&!$('update-folder').hidden,'portable builds offer folder instead of automatic install');
        fixtureUpdate.installable=true;await refreshUpdate();
        $('open-updates').click();await wait();
        check(!$('update-install').hidden,'installed builds offer explicit restart update');
        check($('update-dialog').scrollWidth<=$('update-dialog').clientWidth,'update dialog fits requested width');
        $('update-install').click();await wait();
        check(fixtureCalls.some(call=>call[0]==='update_install'),'only explicit install action requests restart');
        $('close-updates').click();
        check(!$("notification-dialog").open,"QQ dialog closes without stopping tasks");
        const header=document.querySelector('.app-header'),more=$('header-more'),toggle=$('more-toggle');
        check(header.getBoundingClientRect().height<=52,'dashboard navigation stays on one row');
        check(document.querySelectorAll('.app-header nav>button').length===5,'only four common entries and more remain visible');
        check(more.querySelectorAll('button').length===12,'all secondary entries remain available');
        check(!more.matches(':popover-open'),'more menu defaults closed');
        toggle.focus();toggle.click();await wait();
        check(more.matches(':popover-open'),'more opens native popover');
        const menuBounds=more.getBoundingClientRect();
        check(menuBounds.left>=0&&menuBounds.right<=document.body.clientWidth&&menuBounds.top>=header.getBoundingClientRect().bottom,'menu is anchored inside app bounds');
        check(menuBounds.bottom<=innerHeight,'menu fits viewport');
        $('open-memory').click();await wait();
        check($('memory-dialog').open&&!more.matches(':popover-open'),'secondary entry still opens original settings and collapses menu');
        check(!$('memory-clean-residual').checked, 'residual cleanup defaults off');
        let cleaning = false;
        const memoryStatus = fixtureHandlers.memory_status;
        fixtureHandlers.save_memory = (document, revision) => {
            check(revision === "" && document.clean_residual && !document.use_working_set && !document.use_available,
                'save sends the opt-in and both disabled memory conditions');
            return {document, revision:"saved"};
        };
        fixtureHandlers.start_memory = () => {cleaning = true;};
        fixtureHandlers.stop_memory = () => {cleaning = false;};
        fixtureHandlers.memory_status = () => ({...memoryStatus(), running:cleaning, cleaning_residual:cleaning});
        $('memory-use-ws').checked = $('memory-use-avail').checked = false;
        $('memory-clean-residual').click();
        $('memory-start').click();await wait();
        check(cleaning && $('memory-options').disabled && $('memory-status').textContent.includes('残留监测'),
            'cleanup can run independently');
        $('memory-stop').click();await wait();
        check(!cleaning && !$('memory-options').disabled, 'stop disables cleanup');
        $('close-memory').click();
        toggle.click();await wait();$('open-app-log').click();await wait();
        check(fixtureCalls.at(-1)[0]==='open_app_log'&&!more.matches(':popover-open'),'debug menu opens the runtime log and collapses');
        fixtureHandlers.start_daily_ring=()=>fixtureCalls.push(['start_daily_ring']);
        fixtureHandlers.start_arcane_park=()=>fixtureCalls.push(['start_arcane_park']);
        fixtureHandlers.start_extreme_park_ticket=()=>fixtureCalls.push(['start_extreme_park_ticket']);
        fixtureHandlers.start_extreme_park=()=>fixtureCalls.push(['start_extreme_park']);
        fixtureHandlers.locate_extreme_park_boss=()=>fixtureCalls.push(['locate_extreme_park_boss']);
        fixtureHandlers.start_heart_demons=()=>fixtureCalls.push(['start_heart_demons']);
        let savedHeartDemons={document:{version:1,selected:[2]},revision:'initial'};
        fixtureHandlers.heart_demons_config=()=>({...savedHeartDemons,choices:[[0,'合體境'],[1,'仙帝境'],[2,'神尊境'],[3,'永恆境']]});
        fixtureHandlers.save_heart_demons=(selected,revision)=>{
            fixtureCalls.push(['save_heart_demons',selected,revision]);
            savedHeartDemons={document:{version:1,selected},revision:'saved'};
            return savedHeartDemons;
        };
        toggle.click();await wait();$('open-daily').click();await wait();
        check($('daily-dialog').open,'daily module opens its run-ring control');
        const dailyRect=$('daily-dialog').getBoundingClientRect();
        check(dailyRect.width>=Math.min(320,document.body.clientWidth-32)&&dailyRect.left>=0&&
              dailyRect.right<=document.body.clientWidth,'daily panel has room for the task and fits the viewport');
        const locateButton=$('locate-extreme-park-boss'), fightButton=$('start-extreme-park');
        const bossCard=locateButton.closest('.daily-task').getBoundingClientRect();
        check(locateButton.getBoundingClientRect().left>=bossCard.left&&
              fightButton.getBoundingClientRect().right<=bossCard.right,'both Boss actions fit inside the task card');
        const tags=$('heart-demons-choices');
        check(tags.querySelectorAll('input').length===4&&tags.querySelector('input:checked').value==='2','heart demon tags restore the saved selection');
        tags.querySelector('input[value="0"]').click();
        $('save-heart-demons').click();await wait();
        check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(['save_heart_demons',[0,2],'initial']),'heart demon configuration saves multiple game IDs');
        $('close-daily').click();toggle.click();await wait();$('open-daily').click();await wait();
        check([...tags.querySelectorAll('input:checked')].map(input=>input.value).join(',')==='0,2','reopening restores the saved tags');
        check($('start-daily-ring').disabled&&$('daily-ring-status').textContent==='已有任务在运行','another task blocks the daily start');
        check($('start-heart-demons').disabled,'another task blocks heart demons');
        check($('start-arcane-park').disabled,'another task blocks ordinary Arcane River');
        check($('start-extreme-park').disabled,'another task blocks Extreme Park');
        check($('locate-extreme-park-boss').disabled,'another task blocks Boss positioning');
        check($('start-extreme-park-ticket').disabled,'another task blocks tickets');
        runnerState.current_choice='daily/ring';runnerState.message='第 3 环已完成';
        runnerState.logs=['其他任务日志'];
        runnerState.daily_logs=['[2026-11-25 00:39:46] 第 3 环已完成'];
        await refreshHome();
        check($('start-daily-ring').disabled&&$('daily-ring-status').textContent==='第 3 环已完成','active daily task shows live progress');
        check(!$('stop-daily').disabled&&$('daily-events').textContent===runnerState.daily_logs[0],'daily logs preserve the event time and exclude unrelated work');
        runnerState.current_choice='daily/arcane-park';runnerState.message='准备第 2/2 轮';
        runnerState.daily_logs.push('[2026-11-25 00:40:00] 准备第 2/2 轮');
        await refreshHome();
        check($('arcane-park-status').textContent==='准备第 2/2 轮','ordinary Arcane River shows live progress');
        check($('daily-events').lastElementChild.textContent===runnerState.daily_logs.at(-1),'new daily logs appear last');
        runnerState.current_choice='daily/extreme-park-locate';runnerState.message='已找到 Boss，正在飞往目标';
        await refreshHome();
        check($('extreme-park-status').textContent===runnerState.message&&!$('stop-daily').disabled,
              'Boss positioning shows progress on the Boss card and can be stopped');
        fixtureHandlers.stop_automation=()=>{
            fixtureCalls.push(['stop_automation']);
            runnerState.active=false;runnerState.current_choice=null;
        };
        $('stop-daily').click();await wait();
        check(fixtureCalls.at(-1)[0]==='stop_automation'&&$('daily-dialog').open&&$('stop-daily').disabled,
              'stop uses the shared scheduler and keeps the daily dialog open');
        for (const [button,method] of [
            ['start-heart-demons','start_heart_demons'],
            ['start-daily-ring','start_daily_ring'],
            ['start-arcane-park','start_arcane_park'],
            ['start-extreme-park-ticket','start_extreme_park_ticket'],
            ['start-extreme-park','start_extreme_park'],
            ['locate-extreme-park-boss','locate_extreme_park_boss'],
        ]) {
            $(button).click();await wait();
            check(fixtureCalls.at(-1)[0]===method&&$('daily-dialog').open,method+' dispatches without closing the daily dialog');
        }
        $('close-daily').click();
        toggle.focus();toggle.click();await wait();
        more.hidePopover();await wait();
        check(document.activeElement===toggle,'closing popover returns keyboard focus to its trigger');
        check(toggle.classList.contains('has-update'),'hidden update entry retains visible new-version indicator');
        renderUpdate({...fixtureUpdate,release:null});
        check(!toggle.classList.contains('has-update'),'new-version indicator clears with release state');
        await refreshUpdate();
        if (new URLSearchParams(location.search).has('updates')) {
            fixtureUpdate.release.notes='新增软件更新：后台检查、下载、签名校验及重启安装。\n保留本机配置、校准和台账。';
            await refreshUpdate();$('open-updates').click();await wait();
        }
        if (new URLSearchParams(location.search).has('menu-pointer')) {
            $('open-menu-pointer').click();await wait();
            check($('menu-pointer-dialog').open,'menu entry opens inside main dashboard');
            check($('menu-select').disabled,'selection unavailable before reading');
            check($('menu-copy').disabled,'copy unavailable before reading');
            $('menu-read').click();await wait();
            check($('menu-target').options.length===5,'all recognized menu options render');
            check($('menu-current').textContent.includes('擴建花園'),'keyboard pointer is shown separately from target');
            const exportText=$('menu-copy-text');
            check(exportText.readOnly&&exportText.value.split('\n').length===5,'all options have selectable read-only export text');
            check(exportText.value.includes('5. 返回上一頁 [编号 10086]'),'copy text preserves order and sparse option identifiers');
            let copiedText=null;
            Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{copiedText=text;}}});
            $('menu-copy').click();await wait();
            check(copiedText===exportText.value&&$('menu-notice').textContent==='列表已复制','copy writes complete list to clipboard');
            navigator.clipboard.writeText=async()=>{throw new Error('clipboard unavailable');};
            $('menu-copy').click();await wait();
            check($('menu-copy-details').open&&exportText.selectionStart===0&&exportText.selectionEnd===exportText.value.length,'clipboard failure exposes selected text for Ctrl+C');
            $('menu-copy-details').open=false;
            $('menu-target').value='4';
            $('menu-select').click();await wait();
            check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(['menu_select',4,1]),'target submits row index and snapshot revision');
            check($('menu-current').textContent.includes('返回上一頁'),'confirmed selected item renders');
            fixtureMenu.active=true;
            $('close-menu-pointer').click();$('open-menu-pointer').click();await wait();
            check($('menu-read').disabled&&$('menu-select').disabled&&!$('menu-stop').disabled,'shared busy state locks conflicting commands');
            const beforeClose=fixtureCalls.length;
            $('close-menu-pointer').click();
            check(fixtureCalls.length===beforeClose,'closing panel does not stop task');
            $('open-menu-pointer').click();await wait();$('menu-stop').click();await wait();
            check(fixtureCalls.at(-1)[0]==='menu_stop'&&!$('menu-read').disabled,'stop uses shared backend and unlocks read');
            check($('menu-pointer-dialog').scrollWidth<=$('menu-pointer-dialog').clientWidth,'menu panel fits viewport');
            check(document.body.scrollWidth<=document.body.clientWidth,'menu entry does not overflow dashboard');
            fixtureMenu.text='目前沒有可澆水的作物！\n（可能都在冷卻中、已成熟或花盆為空）';
            fixtureMenu.options=[];fixtureMenu.selected_index=null;
            $('close-menu-pointer').click();$('open-menu-pointer').click();await wait();
            check($('menu-dialog-text').readOnly&&$('menu-dialog-text').value===fixtureMenu.text,'plain dialog text renders with line breaks and supports selection');
            check($('menu-select').disabled&&$('menu-current').textContent.includes('没有可选项目'),'plain dialog has no invented selection');
            fixtureMenu.options=[{id:10086,label:'簡單副本'},{id:10086,label:'雲遊:返回主頁'}];
            fixtureMenu.selection_block_reason='含重复编号的菜单仅可读取';
            $('close-menu-pointer').click();$('open-menu-pointer').click();await wait();
            check($('menu-target').options.length===2&&$('menu-select').disabled&&!$('menu-copy').disabled&&
                  $('menu-status').textContent.includes('重复编号'),'repeated IDs remain visible and copyable for read-only inspection');
        }
        const compactCards = [
            ['garden.overview', '种菜', '自动种菜未启动', [
                {label:'种子',value:'永不熄滅的火焰碎片'}, {label:'下次收菜巡检',value:'2026-11-19 18:00:00'}
            ], {id:'start',label:'启动种菜'}],
            ['mystery-shop.overview', '神秘商店', '监听中', [
                {label:'已监听商品',value:1,unit:'个'}, {label:'下次购买（预计）',value:'2026-11-19 20:00:00'}
            ], {id:'stop',label:'停止监听'}],
            ['bounty.overview', '赏金 BOSS', '赏金 BOSS 本轮完成 · 已拾取 0，无 BOSS 15，已回主城', [
                {label:'公告下次刷新',value:'—'}
            ], {id:'stop',label:'停止监听'}],
        ];
        const compactLayout = compactCards.map(([type,title,message,metrics,control]) => {
            fixtureCatalog.push({type,title,sizes:['1x1','2x1','4x1','2x2','4x2'],default_size:'1x1'});
            fixtureStates[type] = {active:control.id==='stop',message,metrics,actions:[control],logs:[]};
            return {type,size:'1x1'};
        });
        fixtureSaved.widgets.splice(3,0,...structuredClone(compactLayout));
        layout.document.widgets.splice(3,0,...compactLayout);
        renderLayout(); await refreshHome();
        const standard = cards.get('guard.overview').getBoundingClientRect();
        const compactRects = compactCards.map(([type,,message,,control]) => {
            const card = cards.get(type), body = card.querySelector('.widget-body');
            const rect = card.getBoundingClientRect(), button = card.querySelector(`[data-action=${control.id}]`);
            check(rect.height===105 && Math.abs(rect.width*2+10-standard.width)<1, `1x1 halves each grid axis for ${type}`);
            check(button.getBoundingClientRect().bottom<=body.getBoundingClientRect().top, `action stays visible for ${type}`);
            check(body.scrollWidth<=body.clientWidth && body.scrollHeight<=body.clientHeight,
                  `metrics fit for ${type} (${body.scrollWidth}/${body.clientWidth}, ${body.scrollHeight}/${body.clientHeight})`);
            check(body.querySelector('.widget-message').title===message, `full status can be read for ${type}`);
            return rect;
        });
        check(compactRects[0].top===compactRects[1].top && compactRects[0].right<compactRects[1].left,
              'two compact widgets fit side by side even in a narrow window');
        check((compactRects[0].top===compactRects[2].top)===(fixtureWidth>=520),
              'compact cards reflow at the responsive breakpoint');
        check(cards.get('bounty.overview').querySelector('.widget-message').getBoundingClientRect().height>14,
              'bounty uses available space to show the longer round summary');
        setEditing(true);
        const bounty = cards.get('bounty.overview');
        const sizeSelect = bounty.querySelector('.widget-tools select');
        check(sizeSelect.value==='1x1' && sizeSelect.getBoundingClientRect().bottom<bounty.getBoundingClientRect().bottom,
              'compact layout controls remain visible while editing');
        setEditing(false);
        cards.get('bounty.overview').querySelector('[data-action=stop]').click(); await wait();
        check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(['bounty.overview','stop',null]),
              'compact button invokes its original action');

        const longText = ('读取超时，请检查客户端状态。\n' + 'FileNameWithoutSpaces'.repeat(18) + '\n').repeat(6);
        const stressedTypes = ['guard.overview', 'memory.overview', 'automation.runner', 'bounty.overview'];
        const previousStates = structuredClone(Object.fromEntries(stressedTypes.map(type => [type, fixtureStates[type]])));
        const previousGameMessage = fixtureGame.message, previousChatMessage = fixtureChat.message;
        fixtureGame.message = fixtureChat.message = $('notice').textContent = longText;
        fixtureChat.logs.push(longText);
        for (const type of ['guard.overview', 'automation.runner', 'bounty.overview']) {
            const state = fixtureStates[type];
            state.message = longText;
            state.metrics[0] = {label:longText, value:longText};
        }
        fixtureStates['guard.overview'].actions.find(control => control.id === 'settings').label = longText;
        fixtureStates['memory.overview'] = {error:longText};
        await refreshHome();
        for (const id of ['notice', 'game-status']) {
            const status = $(id);
            check(status.textContent === longText && status.clientHeight <= 60 && status.scrollHeight > status.clientHeight,
                  `long ${id} remains readable without enlarging the toolbar`);
        }
        const gameStatus = $('game-status');
        gameStatus.scrollTop = 50;
        await refreshHome();
        check(gameStatus.scrollTop === 50, 'polling preserves the reading position for an unchanged status');
        for (const type of stressedTypes) {
            const card = cards.get(type), body = card.querySelector('.widget-body');
            const status = body.querySelector('.widget-message');
            check(status.title === status.textContent && status.textContent.includes(longText) && status.clientHeight <= 50,
                  `long status remains inspectable without taking over ${type}`);
            check(body.scrollWidth <= body.clientWidth, `unbroken text does not cause horizontal scroll in ${type}`);
        }
        for (const type of ['guard.overview', 'bounty.overview']) {
            const card = cards.get(type), body = card.querySelector('.widget-body');
            check(body.scrollHeight <= body.clientHeight && body.querySelector('dd').title === longText,
                  `long metrics stay compact and retain full text in ${type}`);
            check([...card.querySelectorAll('.widget-heading button:not([hidden])')].every(button =>
                button.getBoundingClientRect().right <= card.getBoundingClientRect().right &&
                button.getBoundingClientRect().bottom <= body.getBoundingClientRect().top),
            `long labels do not displace actions in ${type}`);
        }
        const previousLogView = logView;
        const source = $('log-source'), previousSource = source.value;
        source.value = 'memory.overview';
        showLogView('runtime');
        check($('home-events').firstElementChild.textContent === '模块读取失败：' + longText,
              'runtime logs show the complete module error');
        source.value = previousSource;
        showLogView('chat');
        const chatStatus = $('chat-status'), log = $('home-events');
        check(chatStatus.clientHeight <= 40 && chatStatus.scrollHeight > chatStatus.clientHeight &&
              log.clientHeight > 0 && log.scrollWidth <= log.clientWidth && log.lastElementChild.textContent === longText,
              'long chat status leaves room for the full, wrapping log entry');
        showLogView(previousLogView);
        fixtureChat.logs.pop();
        fixtureGame.message = previousGameMessage;
        fixtureChat.message = previousChatMessage;
        $('notice').textContent = '';
        Object.assign(fixtureStates, previousStates);
        await refreshHome();

        if (new URLSearchParams(location.search).has('memory-test')) {
            fixtureHandlers.open_mystery_shop=()=>fixtureCalls.push(['open_mystery_shop']);
            $('open-mystery-shop').click();await wait();
            check(fixtureCalls.at(-1)[0]==='open_mystery_shop','shop opens its own window');
            await loadHome();await refreshHome();
            const shopCard=cards.get('mystery-shop.overview');
            check(shopCard.textContent.includes('已监听商品')&&shopCard.textContent.includes('1 个')&&
                  shopCard.textContent.includes('2026-11-19 20:00:00'),'shop card displays watched count and next expected purchase time');
            shopCard.querySelector('[data-action=stop]').click();await wait();
            check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(['mystery-shop.overview','stop',null]),'shop card can stop its own listener');
            const seeds=Array.from({length:10},(_,index)=>`種子 ${index}`);
            fixtureHandlers.garden_config=()=>({seeds,document:{seed_id:null},revision:''});
            fixtureHandlers.save_garden=(seed,revision)=>{
                fixtureCalls.push(['save_garden',seed,revision]);
                return {document:{seed_id:seed},revision:'saved'};
            };
            fixtureHandlers.start_garden=()=>fixtureCalls.push(['start_garden']);
            $('open-garden').click();await wait();
            check($('garden-seed').options.length===11&&$('garden-start').disabled,'garden requires a choice among ten seeds');
            $('garden-seed').value='2';$('garden-seed').dispatchEvent(new Event('change'));
            $('garden-start').click();await wait();
            check(JSON.stringify(fixtureCalls.slice(-2))===JSON.stringify([['save_garden',2,''],['start_garden']]),'garden saves the selected ID before starting');
            check(!$('garden-dialog').open,'garden configuration closes after starting');
            fixtureStates['garden.overview']={active:true,message:'等待作物成熟',logs:[],
                metrics:[{label:'下次收菜巡检',value:'2026-11-19 18:00:00'}],
                actions:[{id:'stop',label:'停止种菜',enabled:true}]};
            await loadHome();await refreshHome();
            const gardenCard=cards.get('garden.overview');
            check(gardenCard.textContent.includes('2026-11-19 18:00:00'),'garden card displays its next inspection');
            gardenCard.querySelector('[data-action=stop]').click();await wait();
            check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(['garden.overview','stop',null]),'garden card stops only its own schedule');
            $('open-memory-test').click();await wait();
            check($('memory-test-dialog').open,'memory demo opens inside dashboard');
            check(!$('memory-test-buttons').children.length,'no buttons before a verified sample');
            check($('memory-test-character-name').textContent==='未确认','no character shown before a verified sample');
            check($('memory-test-title').textContent==='内存测试'&&$('memory-test-dpi').textContent==='未确认',
                  'integrated diagnostics show no window readings before sampling');
            fixtureMemoryTest.character={name:'林雨霞',location:{region:'瓦洛拉',map_name:'瓦洛拉',map_id:410004100,x:-545,y:410}};
            fixtureMemoryTest.window={width:1920,height:1080,dpi:120};
            fixtureMemoryTest.mobs={map_id:410004100,count:2,
                boss_hp:{mob_id:8880860,name:'幽靈 A',current_hp:'500000000000000001',
                         max_hp:'1000000000000000000',hp_percent:50},
                monsters:[
                {object_id:500042,mob_id:8880860,name:'幽靈 A',x:-29,y:3,hp_percent:0.1,
                 template_max_hp:'10000000000000001'},
                {object_id:500043,mob_id:8880861,name:null,x:0,y:0,hp_percent:null}
            ]};
            $('memory-test-start').click();await wait();
            check($('memory-test-start').disabled&&!$('memory-test-stop').disabled,'live demo occupies the task queue');
            check($('memory-test-character-name').textContent==='林雨霞'&&$('memory-test-map').textContent==='瓦洛拉－瓦洛拉（410004100）'&&
                  $('memory-test-position').textContent==='X -545，Y 410','memory demo shows its own character and position');
            check($('memory-test-client-size').textContent==='1920 × 1080'&&$('memory-test-dpi').textContent==='120（125%）',
                  'diagnostics render actual client size and window DPI');
            const mobList=$('memory-test-mobs');
            check(mobList.rows.length===2&&mobList.rows[0].textContent.includes('幽靈 A')&&
                  mobList.rows[0].textContent.includes('10000000000000001')&&
                  mobList.querySelector('progress').value===0.1&&mobList.rows[1].textContent.includes('未报告'),
                  'mob table renders fractional and unreported HP with exact template values');
            check(!$('memory-test-boss-hp').hidden&&$('memory-test-boss-bar').value===50&&
                  $('memory-test-boss-value').textContent.includes('500,000,000,000,000,001'),
                  'boss HUD renders 64-bit values without JavaScript number rounding');
            check($('memory-test-text').value.includes('<img')&&!$('memory-test-dialog').querySelector('img'),'dialog text is never interpreted as HTML');
            check($('memory-test-buttons').children.length===2,'yes/no IDs render as two controls');
            const [yes, no]=$('memory-test-buttons').children;
            check(yes.offsetTop===no.offsetTop&&getComputedStyle(yes).textDecorationLine==='underline',
                  'short options share a row and look like links');
            $('memory-test-buttons').children[0].click();await wait();
            check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(['memory_test_confirm',0,1]),'submit passes button index and revision');
            check(fixtureMemoryTest.active&&$('memory-test-start').disabled,'monitoring continues after an explicit submission');
            check($('memory-test-message').textContent.includes('继续只读'),'demo remains observation only until next click');
            const count=fixtureCalls.filter(call=>call[0]==='memory_test_confirm').length;
            fixtureMemoryTest.character={name:'林雨霞',location:{map_id:0,x:0,y:0}};
            fixtureMemoryTest.window={error:'游戏窗口已最小化'};
            fixtureMemoryTest.mobs={error:'怪物表正在换图'};
            await new Promise(resolve=>setTimeout(resolve,300));
            check($('memory-test-map').textContent==='0'&&$('memory-test-position').textContent==='X 0，Y 0',
                  'position refreshes without a dialogue and keeps valid zero values');
            check($('memory-test-client-size').textContent==='未确认'&&$('memory-test-dpi').textContent==='未确认'&&
                  !$('memory-test-window-error').hidden,'failed window sampling clears previously verified readings');
            check(mobList.rows.length===0&&$('memory-test-mob-table').hidden&&$('memory-test-boss-hp').hidden&&
                  $('memory-test-mobs-status').textContent==='怪物表正在换图',
                  'failed mob sampling clears previously verified readings');
            check(fixtureCalls.filter(call=>call[0]==='memory_test_confirm').length===count,'no automatic repeat submissions');
            fixtureMemoryDialog(6);await new Promise(resolve=>setTimeout(resolve,300));
            check($('memory-test-buttons').children.length===5&&!$('memory-test-buttons').children[4].disabled,'sparse list options are clickable');
            const options=$('memory-test-buttons');
            check(options.firstElementChild.offsetTop<options.lastElementChild.offsetTop&&options.scrollWidth<=options.clientWidth,
                  'long lists wrap onto additional rows within the modal');
            const revision=fixtureMemoryTest.revision;
            $('memory-test-buttons').children[4].click();await wait();
            check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(['memory_test_confirm',4,revision]),'list submits row index with current revision');
            fixtureMemoryDialog(0);await new Promise(resolve=>setTimeout(resolve,300));
            check($('memory-test-buttons').children[0].disabled&&!$('memory-test-buttons').children[1].disabled,'text confirmation renders and disabled back button stays disabled');
            $('memory-test-buttons').children[1].click();await wait();
            fixtureMemoryDialog(4);await new Promise(resolve=>setTimeout(resolve,300));
            const quantity=$('memory-test-quantity');
            check(!$('memory-test-quantity-row').hidden&&quantity.value==='0'&&quantity.max==='999','numeric prompt shows current number and limits');
            quantity.value='6';
            await new Promise(resolve=>setTimeout(resolve,300));
            check(quantity.value==='6','polling preserves the typed number');
            const amountRevision=fixtureMemoryTest.revision;
            $('memory-test-buttons').children[0].click();await wait();
            check(JSON.stringify(fixtureCalls.at(-1))===JSON.stringify(['memory_test_confirm',0,amountRevision,6]),'numeric confirmation submits the exact entered number');
            fixtureMemoryDialog(1);await new Promise(resolve=>setTimeout(resolve,300));
            check($('memory-test-text').value.includes('還原')&&!$('memory-test-buttons').children[0].disabled,'non-blessing yes/no prompts work');
            const oldButton=$('memory-test-buttons').children[0];
            const beforeStale=fixtureCalls.filter(call=>call[0]==='memory_test_confirm').length;
            fixtureMemoryDialog(1);fixtureMemoryTest.text='另一NPC詢問是否離開？';fixtureMemoryTest.address='0x234567';
            await new Promise(resolve=>setTimeout(resolve,300));
            check(oldButton!==$('memory-test-buttons').children[0],'same-label buttons are replaced when dialog identity or text changes');
            oldButton.click();await wait();
            check(fixtureCalls.filter(call=>call[0]==='memory_test_confirm').length===beforeStale&&$('memory-test-notice').textContent.includes('过期'),'detached old button cannot submit against new dialog revision');
            const first=$('memory-test-buttons').children[0];first.focus();
            await new Promise(resolve=>setTimeout(resolve,300));
            check(first===$('memory-test-buttons').children[0]&&document.activeElement===first,'polling preserves button and keyboard focus');
            fixtureMemoryTest.writable=false;fixtureMemoryTest.confirmable=false;fixtureMemoryTest.buttons=[{index:0,id:42,label:'普通选项',highlighted:null}];
            fixtureMemoryTest.character=null;
            await new Promise(resolve=>setTimeout(resolve,300));
            check($('memory-test-buttons').children[0].disabled,'unsupported dialogs remain read only');
            check($('memory-test-map').textContent==='未确认'&&$('memory-test-position').textContent==='未确认',
                  'unconfirmed location clears old values');
            $('close-memory-test').click();await wait();
            check(!fixtureMemoryTest.active&&fixtureCalls.at(-1)[0]==='memory_test_stop','close cancels monitoring and pending requests');
            $('open-memory-test').click();await wait();$('memory-test-start').click();await wait();
            const write=fixtureHandlers.memory_test_confirm;
            let release;
            fixtureHandlers.memory_test_confirm=() => new Promise(resolve=>{release=resolve;});
            $('memory-test-buttons').children[1].click();await wait();
            $('close-memory-test').click();await wait();
            check(!fixtureMemoryTest.active,'closing during an outstanding write RPC still requests stop');
            release();await wait();fixtureHandlers.memory_test_confirm=write;
            $('open-memory-test').click();await wait();$('memory-test-start').click();await wait();
            fixtureMemoryDialog(6);await new Promise(resolve=>setTimeout(resolve,300));
            fixtureMemoryTest.buttons=[
                {index:0,id:10086,label:'簡單副本',enabled:false},
                {index:1,id:0,label:'環球跑環',enabled:true},
                {index:2,id:10086,label:'雲遊:返回主頁',enabled:false}
            ];
            await new Promise(resolve=>setTimeout(resolve,300));
            const [duplicateFirst, uniqueChoice, duplicateLast]=$('memory-test-buttons').children;
            check(duplicateFirst.disabled&&duplicateLast.disabled&&duplicateLast.textContent.includes('只读')&&
                  !uniqueChoice.disabled&&uniqueChoice.textContent.includes('提交'),'only repeated IDs render as read only');
            check($('memory-test-dialog').scrollWidth<=$('memory-test-dialog').clientWidth,'memory demo fits narrow viewport');
            const memoryRect=$('memory-test-dialog').getBoundingClientRect();
            check(memoryRect.left>=0&&memoryRect.right<=document.body.clientWidth,'entire memory modal stays within app bounds');
            check(document.body.scrollWidth<=document.body.clientWidth,'new nav item never overflows dashboard');
            $('memory-test-open-system').click();await wait();
            check(fixtureCalls.at(-1)[0]==='memory_test_open_system'&&
                  $('memory-test-text').value==='系統功能'&&!$('memory-test-stop').disabled,
                  'background system opens inside the live reader');
        }
        if (new URLSearchParams(location.search).has('daily')) {
            toggle.click();await wait();$('open-daily').click();await wait();
        }
        document.body.dataset.testResult="passed";
        document.title="Dashboard checks passed";
    } catch (error) {
        document.body.dataset.testResult="failed";
        document.body.dataset.testError=error.stack;
        document.title="Dashboard checks failed";
    }
});
