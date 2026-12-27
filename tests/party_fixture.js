"use strict";
const fixtureWidth = Number(new URLSearchParams(location.search).get("width"));
if (fixtureWidth) document.documentElement.style.width = fixtureWidth + "px";
const calls = [];
const sample = {active:false,message:"等待执行",repeat_choice:"party/escape/circuit",repeat_choices:["party/escape/circuit","party/moo/circuit","party/moo/direct-circuit"],
    choices:[{id:"party/moo/direct-circuit",label:"姆嗚 · 完整循环-直接过门"},{id:"party/moo/circuit",label:"姆嗚 · 完整循环"},{id:"party/moo/map3",label:"姆嗚 · 地图3"},{id:"party/escape/circuit",label:"逃脱 · 完整循环"},...[1,2,3,4,5].map(n=>({id:`party/escape/map${n}`,label:`逃脱 · 地图${n}`})),{id:"party/moo/map1",label:"姆嗚 · 地图1",description:"向上飞至Y≤-1000，向右飞至光门(6387,65)上方，落到平台Y≈72后微调并过门"},{id:"party/moo/map2",label:"姆嗚 · 地图2（三座雕像）",description:"右跳抓绳上平台，依次点击三座雕像至掉落，左右走动按Z拾取至全部消失"}],
    logs:["姆嗚（直接过门） · 完整循环：开始第 1/2 次", "<img src=x> 正在前往光门",
        "姆嗚（直接过门） · 完整循环：已返回组队大厅，完成 1/2 次",
        "姆嗚（直接过门） · 完整循环：开始第 2/2 次",
        "组队恢复：地图 867155900 的步骤中断（游戏内键表与预期不符）",
        "自动化已停止，后续登入恢复已暂停", "等待执行", "逃脱 · 地图1：开始飞行"
    ].map(message => "[2026-11-13 18:01:01] " + message),metrics:[],
    log_file:"C:/用户/冒冒大王/logs/app.log"};
sample.choices.push(...[1,2,3,4,5,6].map(n=>({id:`party/pirate/map${n}`,label:`海盗船 · 地图${n}`,description:"后台单图测试，过图停止"})));
sample.choices.push({id:"party/pirate/circuit",label:"海盗船 · 完整循环"},
    {id:"party/dragon-rider/circuit",label:"御龙魔 · 完整循环"});
sample.repeat_choices.push("party/pirate/circuit", "party/dragon-rider/circuit");
function snapshot() {return {...sample,actions:[{id:"start",enabled:!sample.active},{id:"stop",enabled:sample.active}]};}
let savedEntry={document:{version:1,game_exe:"game.exe",baseline:null,point:null},revision:""};
window.pywebview={api:{
    party_entry_load:async()=>({ok:true,data:structuredClone(savedEntry)}),
    party_entry_capture:async()=>({ok:true,data:{image:'data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080"><rect width="1920" height="1080" fill="black"/></svg>'),baseline:{width:1920,height:1080,dpi:96},game_exe:"game.exe"}}),
    party_entry_save:async(document,revision)=>{savedEntry={document,revision:"saved"};return {ok:true,data:structuredClone(savedEntry)};},
    party_status:async()=>({ok:true,data:structuredClone(snapshot())}),
    party_start:async(id,maximum)=>{calls.push(["start",id,maximum]);sample.active=true;sample.current_choice=id;
        sample.metrics=[{label:"已完成完整流程",value:1,unit:"次"},{label:"目标次数",value:maximum,unit:"次"}];return {ok:true};},
    party_stop:async()=>{calls.push(["stop"]);sample.active=false;return {ok:true};},
    party_resume_dragon:async()=>{calls.push(["resume"]);sample.active=true;sample.dragon_resume=null;sample.current_choice="party/dragon-rider/circuit";return {ok:true};}
}};
window.addEventListener("load",async()=>{
    const wait=()=>new Promise(resolve=>setTimeout(resolve,50));
    const check=(value,message)=>{if(!value)throw Error(message);};
    try {
        window.dispatchEvent(new Event("pywebviewready"));await wait();await wait();
        check($("script").options.length===19,"all routes available independently of dashboard widget");
        $("script").value="party/pirate/map4";$("script").dispatchEvent(new Event("change"));
        check($("run-hint").textContent.includes("后台")&&$("run-hint").textContent.includes("不要最小化"),"pirate background instructions shown");
        check($("entry-calibration").hidden&&$("maximum").disabled&&$("maximum-field").hidden,"pirate single map needs neither lobby calibration nor repeat count");
        $("script").value="party/pirate/circuit";$("script").dispatchEvent(new Event("change"));
        check(!$("entry-calibration").hidden&&!$("maximum").disabled&&$("run-hint").textContent.includes("前台"),"pirate circuit uses lobby calibration and repeat count");
        $("script").value="party/dragon-rider/circuit";$("script").dispatchEvent(new Event("change"));
        check(!$("entry-calibration").hidden&&!$("maximum").disabled&&$("run-hint").textContent.includes("不要最小化")&&$("run-hint").textContent.includes("当前御龙魔关卡")&&$("run-hint").textContent.includes("自动切换输入方式"),"Dragon Rider documents the in-dungeon start and input mode handoff");
        check($("resume-dragon").hidden,"resume is hidden until a batch is interrupted");
        $("script").value="party/escape/circuit";$("script").dispatchEvent(new Event("change"));
        check(!$("entry-calibration").hidden&&$("run-hint").textContent.includes("切回游戏"),"existing foreground route guidance preserved");
        $("maximum").value="0";$("start").click();await wait();
        check(calls.length===0,"invalid count never submitted");
        $("maximum").value="3";$("maximum").dispatchEvent(new Event("input"));
        await refresh();check($("maximum").value==="3","poll preserves count");
        $("start").click();await wait();
        check(JSON.stringify(calls[0])===JSON.stringify(["start","party/escape/circuit",3]),"correct shared route and maximum");
        check($("script").disabled&&$("maximum").disabled&&$("start").disabled&&!$("stop").disabled,"running controls locked with stop enabled");
        check($("progress").textContent.includes("1次")&&$("progress").textContent.includes("3次"),"confirmed progress renders");
        const before=$("logs").textContent;await refresh();
        check($("logs").textContent===before&&before.includes("2026-11-13 18:01:01"),"event timestamps do not change on refresh");
        check(!$("logs").querySelector("img"),"logs are plain text");
        const logRows = $("logs").children;
        check($("logs").querySelectorAll(".party-round").length === 6 &&
              logRows[0].classList.contains("party-round-start") && logRows[2].classList.contains("party-round-complete") &&
              logRows[3].classList.contains("party-round-start") && logRows[4].classList.contains("party-round-warning") &&
              logRows[5].classList.contains("party-round-end") && !logRows[5].classList.contains("party-round-complete"),
              "complete and interrupted rounds stay distinct from queue and single-map logs");
        check($("file").textContent.includes("app.log"),"durable log path shown");
        $("stop").click();await wait();
        $("script").value="party/escape/map2";$("script").dispatchEvent(new Event("change"));
        check($("maximum").disabled&&!$("start").disabled,"single-map tests remain available");
        $("script").value="party/moo/map1";$("script").dispatchEvent(new Event("change"));
        check($("route").textContent.includes("6387,65")&&$("route").textContent.includes("Y≤-1000"),"Moo shows its actual exit and flight route");
        check($("maximum").disabled&&!$("start").disabled,"Moo single-map test is available");
        $("script").value="party/moo/map2";$("script").dispatchEvent(new Event("change"));
        check($("route").textContent.includes("三座雕像")&&$("route").textContent.includes("拾取"),"Moo map2 statue collection scope is shown");
        $("script").value="party/moo/circuit";$("script").dispatchEvent(new Event("change"));
        check(!$("maximum").disabled,"Moo full circuit also supports repeat count");
        $("maximum").value="2";$("start").click();await wait();
        check(JSON.stringify(calls.at(-1))===JSON.stringify(["start","party/moo/circuit",2]),"Moo repeat count reaches shared executor");
        $("stop").click();await wait();
        $("script").value="party/moo/direct-circuit";$("script").dispatchEvent(new Event("change"));
        check(!$("maximum").disabled,"direct portal variant also accepts repeat count");
        check($("run-hint").textContent.includes("游戏不要最小化") && $("run-hint").textContent.includes("姆嗚当前关卡") &&
              $("run-hint").textContent.includes("相同目标次数"),"direct portal variant shows background and resume instructions");
        $("maximum").value="4";$("start").click();await wait();
        check(JSON.stringify(calls.at(-1))===JSON.stringify(["start","party/moo/direct-circuit",4]),"direct portal route and count dispatched");
        $("stop").click();await wait();
        sample.dragon_resume={rounds:1,maximum:3};
        await refresh();
        check(!$("resume-dragon").hidden&&$("resume-dragon").textContent.includes("1/3"),"resume shows the original batch progress");
        $("resume-dragon").click();await wait();
        check(calls.at(-1)[0]==="resume"&&$("resume-dragon").hidden,"resume uses its own endpoint and is hidden while running");
        $("stop").click();await wait();
        const startCount=calls.filter(row=>row[0]==="start").length;
        $("entry-point").click();await wait();
        await entryPicker.capture(false);entryPicker.selector.select({x:534,y:743});await entryPicker.apply();
        check($("entry-summary").textContent.includes("534, 743"),"user crosshair point is saved and displayed");
        check(calls.filter(row=>row[0]==="start").length===startCount,"calibration never starts game input");
        check(document.body.scrollWidth<=document.body.clientWidth,"no horizontal overflow");
        document.body.dataset.testResult="passed";
    } catch(error) {document.body.dataset.testResult="failed";document.body.dataset.testError=error.stack;}
});
