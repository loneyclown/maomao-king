"use strict";

const fixtureWidth = Number(new URLSearchParams(location.search).get("width"));
if (fixtureWidth) document.documentElement.style.width = fixtureWidth + "px";
const fixtureRows = ["埃蘇防具隨機箱子", "神祕面具", "神秘武器隨機箱子", "無盡輝耀隨機箱子", "未收錄物品"].map((name,index) => ({
    date:"2026-11-12",player:index < 3 ? "大小姐駕到" : "林雨霞",boss:"黑魔法師★普通",
    item_name:name,item_id:2435715+index,captured_at:"2026-11-12T23:28:09+08:00"
}));
let failCapture = false;
let selectedPlayers;
window.pywebview = {api:{
    boss_drops_load:async () => ({ok:true,data:{records:fixtureRows}}),
    boss_drops_capture:async () => failCapture ? {ok:false,error:"读取权限不足"} :
        {ok:true,data:{records:fixtureRows,read:5,added:0}},
    boss_drops_progress:async () => ({ok:true,data:{done:1,total:2,player:"林雨霞"}}),
    boss_drops_ranked_roster:async () => ({ok:true,data:["大小姐駕到","跳过角色","林雨霞"]}),
    boss_drops_capture_selected:async players => {
        selectedPlayers = players;
        return {ok:true,data:{records:fixtureRows,players:players.length,read:5,added:0}};
    },
    boss_drops_capture_all:async () => {
        await new Promise(resolve => setTimeout(resolve,1200));
        return {ok:true,data:{records:fixtureRows,players:2,read:5,added:0}};
    }
}};
window.addEventListener("load", async () => {
    const check = (value,message) => {if (!value) throw new Error(message);};
    const wait = () => new Promise(resolve => setTimeout(resolve,50));
    try {
        window.dispatchEvent(new Event("pywebviewready")); await wait();
        check($("drops-records").children.length===5,"existing ledger loads in independent page");
        check($("drops-items-summary").textContent.includes("5 组，共 5 次"),"all-character item totals");
        check($("drops-pie").style.background.includes("conic-gradient") && $("drops-chart-legend").children.length===5,"pie and full legend render");
        check([...$("drops-chart-legend").querySelectorAll("strong")].every(n=>n.textContent==="1 次 · 20.0%"),"legend shows correct proportions");
        for (const grade of ["SS","S","A","B",""]) check($("drops-stats").querySelector(`[data-grade="${grade}"]`).textContent.endsWith("：1"),"grade counts include unclassified");
        const centers=["drops-read","drops-read-all","drops-read-selected","drops-player","drops-total"].map(id => {
            const rect=$(id).getBoundingClientRect();return rect.top+rect.height/2;
        });
        check(Math.max(...centers)-Math.min(...centers)<1,"toolbar button select and count align vertically");
        check($("drops-notice").getBoundingClientRect().height===0,"empty status does not leave a gap");
        check($("drops-records").textContent.includes("2026-11-12 23:28:09") && !$("drops-records").textContent.includes("+08:00"),"timestamp uses requested format");
        check(dropTime("2026-11-13T00:01:02-03:00")==="2026-11-13 00:01:02","timestamp retains saved timezone clock");
        for (const [grade,names] of [
            ["B",["黃金富豪的手帕","黄金富豪的手帕","逆转的书籍","逆轉的書籍","暴君防具隨機箱子","最高黎明飾品隨機箱子","埃苏武器箱子","戰鬥機器人男","战斗机器人女","滅龍騎士盔甲","銀河副手隨機箱子","银河副手随机箱子"]],
            ["A",["电心","電漿之心","神秘武器箱子","神秘防具箱子","神祕武器隨機箱子","神秘防具随机箱子","漆黑飾品隨機箱子","女武神之心"]],
            ["S",["创世武器","創世武器","無盡輝耀隨機箱子","辉耀箱子","全面控制核心"]],
            ["SS",["命運武器隨機箱子","命运武器随机箱子","死亡之誓","根源的耳語","根源的耳语","死神項鍊","神秘纹身","神祕紋身","神秘面具","神祕面具","神秘耳环","神祕耳環","神秘腰带","神祕腰帶","天上的气息","天上的氣息","全服遠征傷害證明","全服远征伤害证明"]],
            ["",["神秘晶石","神秘材料","神秘武器","神秘防具強化石","未收錄物品",undefined]]
        ]) for (const name of names) check(dropGrade(name)===grade,`classification ${name}`);
        for (const grade of ["B","A","S","SS"]) check($("drops-records").querySelector(`[data-grade="${grade}"]`),`colored ${grade} badge`);
        const select=$("drops-player");
        check(select.options.length===3,"unique character dropdown plus all");
        select.value="大小姐駕到"; select.dispatchEvent(new Event("change"));
        check($("drops-records").children.length===3 && $("drops-total").textContent.includes("显示 3 条"),"character filter");
        check($("drops-items-summary").textContent.includes("3 组，共 3 次") && $("drops-stats").querySelector('[data-grade="S"]').textContent.endsWith("：0"),"statistics follow character filter");
        $("drops-read").click();check($("drops-read").disabled,"read disables button");await wait();
        check(select.value==="大小姐駕到" && $("drops-records").children.length===3,"capture preserves filter");
        failCapture=true;$("drops-read").click();await wait();
        check(!$("drops-read").disabled && $("drops-notice").textContent.includes("权限不足") && $("drops-records").children.length===3,"failed capture preserves rows and restores button");
        $("drops-read-all").click();
        check($("drops-read").disabled && $("drops-read-all").disabled,"batch locks both capture buttons");
        await new Promise(resolve => setTimeout(resolve,1100));
        check($("drops-notice").textContent.includes("1/2 位玩家") && $("drops-notice").textContent.includes("林雨霞"),"batch displays player progress");
        await new Promise(resolve => setTimeout(resolve,200));
        check(!$("drops-read").disabled && !$("drops-read-all").disabled && $("drops-notice").textContent.includes("已更新 2 位玩家"),"batch refreshes ledger and restores buttons");
        check(select.value==="大小姐駕到" && $("drops-records").children.length===3,"batch preserves filter");
        $("drops-read-selected").click();await wait();
        const picker = $("drops-roster");
        const confirm = $("drops-roster-confirm");
        check(picker.open && confirm.disabled && selectedPlayers === undefined,"roster opens before capture");
        picker.querySelector('[value="cancel"]').click();await wait();
        check(!picker.open && !$("drops-read-selected").disabled && selectedPlayers === undefined,"cancel never captures");
        $("drops-read-selected").click();await wait();
        const boxes = picker.querySelectorAll('input[type="checkbox"]');
        boxes[0].click();boxes[2].click();
        check(!confirm.disabled,"multi-select enables confirmation");
        confirm.click();await wait();
        check(JSON.stringify(selectedPlayers) === JSON.stringify(["大小姐駕到","林雨霞"]) &&
            !picker.open && !$("drops-read-selected").disabled && select.value==="大小姐駕到","only checked players capture and ledger filter stays selected");
        select.value="";select.dispatchEvent(new Event("change"));
        check($("drops-records").children.length===5,"all restores rows");
        const today = dropDate.format();
        const luckDate = $("drops-luck-date");
        const luck = $("drops-day-luck");
        const prizes = $("drops-luck-items");
        const drop = (player, item_name, date = today) => ({...fixtureRows[0], player, item_name, date});
        const lucky = [drop("甲", "神祕面具"), drop("甲", "創世武器"), drop("旧日角色", "神祕面具", "2000-01-01"),
            drop("乙", "神祕面具"), drop("乙", "戰鬥機器人男"),
            ...Array.from({length: 5}, () => drop("丙", "創世武器"))];
        check(dropDate.format(new Date("2026-11-19T15:59:59Z"))==="2026-11-19" &&
            dropDate.format(new Date("2026-11-19T16:00:00Z"))==="2026-11-20","today follows the UTC+8 day boundary");
        check(luckDate.type==="date" && luckDate.value===today,"single-date picker defaults to today");
        renderDrops(lucky);
        check(luck.textContent==="甲（SS 级 1 次 · S 级 1 次）","higher grades win and old drop dates are excluded");
        check(prizes.querySelector('[data-grade="SS"]').parentElement.textContent.includes("神祕面具") &&
            prizes.querySelector('[data-grade="S"]').parentElement.textContent.includes("創世武器") &&
            !prizes.textContent.includes("戰鬥機器人男"),"winner prize list groups the two grades and excludes other drops");
        select.value="丙";select.dispatchEvent(new Event("change"));
        check(luck.textContent.startsWith("甲（") && $("drops-records").rows.length===5,"daily winner uses the whole ledger");
        const selectLuckDate = value => {luckDate.value=value;luckDate.dispatchEvent(new Event("change"));};
        selectLuckDate("2000-01-01");
        check(luck.textContent==="旧日角色（SS 级 1 次）" && $("drops-records").rows.length===5,"choosing one past day updates only the winner");
        check(!prizes.textContent.includes("創世武器") && prizes.textContent.includes("无掉落"),"prizes use the chosen date");
        renderDrops(lucky);
        check(luckDate.value==="2000-01-01" && luck.textContent.startsWith("旧日角色"),"ledger refresh keeps the chosen day");
        selectLuckDate("");
        check(luck.textContent==="请选择一天" && !prizes.textContent,"an empty date clears the winner and prizes");
        selectLuckDate(today);
        renderDrops([...lucky, drop("甲", "戰鬥機器人男"), drop("乙", "全面控制核心")]);
        check(luck.textContent.startsWith("并列") && luck.textContent.includes("甲") && luck.textContent.includes("乙"),"equal grade counts share first place");
        const tiedPrizes = new Map([...prizes.children].map(entry => [entry.querySelector("strong").textContent, entry.textContent]));
        check(tiedPrizes.get("甲").includes("創世武器") && !tiedPrizes.get("甲").includes("全面控制核心") &&
            tiedPrizes.get("乙").includes("全面控制核心"),"tied winners keep separate item lists");
        renderDrops([...lucky, lucky[0]]);
        check(prizes.querySelector('[data-grade="SS"]').parentElement.textContent.includes("×2"),"repeated items are grouped by drop count");
        renderDrops([drop("单人", "女武神之心")]);
        check(luck.textContent==="单人（A 级 1 次）" && prizes.textContent==="当天欧皇暂无 SS 或 S 级掉落",
            "Valkyrie Heart counts as A and stays out of the SS/S prize list");
        renderDrops([drop("未知", undefined)]);
        check(luck.textContent==="当天暂无已分类掉落" && !prizes.textContent,"unclassified-only days have no winner or prizes");
        const malicious={...fixtureRows[0],player:"<img src=x>",item_name:"<img src=x>"};
        renderDrops([malicious]);check(!$("drops-records").querySelector("img") && !select.querySelector("img"),"untrusted names render as text");
        check(!$("drops-chart-legend").querySelector("img"),"item statistics render untrusted names as text");
        check(select.value==="","missing selected player resets safely");
        renderDrops([]);check($("drops-records").children.length===0 && select.options.length===1,"empty ledger");
        check($("drops-items-summary").textContent.includes("0 组，共 0 次") && !$("drops-stats-empty").hidden,"empty statistics");
        renderDrops([fixtureRows[0],fixtureRows[0],{...fixtureRows[0],item_id:999999,item_name:undefined}]);
        check($("drops-items-summary").textContent.includes("2 组，共 3 次"),"item counts group by id and preserve repeated drops");
        check($("drops-chart-legend").children[0].querySelector("strong").textContent === "2 次 · 66.7%" && $("drops-chart-legend").textContent.includes("未解析（999999）"),"item ranking and unresolved names");
        const unordered=[
            {...fixtureRows[0],date:"2026-10-31",captured_at:"2026-11-13T23:00:00+08:00"},
            {...fixtureRows[3],date:"2026-11-13",captured_at:"2026-11-13T01:00:00+08:00"},
            {...fixtureRows[0],date:"2026-11-01",captured_at:"2026-11-13T22:00:00+08:00"}
        ];
        renderDrops(unordered);
        const dates=() => [...$("drops-records").rows].map(row => row.cells[0].textContent).join();
        check(dates()==="2026-11-13,2026-11-01,2026-10-31","sort by drop date descending independent of capture time");
        select.value="大小姐駕到";select.dispatchEvent(new Event("change"));
        check(dates()==="2026-11-01,2026-10-31","filter preserves drop date order");
        check(unordered[0].date==="2026-10-31","display sorting does not mutate source records");
        select.value="";select.dispatchEvent(new Event("change"));
        const change=(id,value) => {$(id).value=value;$(id).dispatchEvent(new Event("change"));};
        change("drops-dimension","player");
        check($("drops-chart-legend").children.length===2 && $("drops-chart-legend").children[0].textContent.includes("大小姐駕到2 次 · 66.7%"),"group pie by character");
        change("drops-dimension","date");
        check($("drops-chart-legend").children.length===3,"group pie by drop day");
        change("drops-dimension","month");
        check($("drops-chart-legend").children.length===2 && $("drops-chart-legend").textContent.includes("2026-112 次 · 66.7%"),"group pie by drop month");
        change("drops-dimension","grade");
        check($("drops-chart-legend").children.length===2 && $("drops-chart-legend").textContent.includes("B级2 次"),"group pie by grade");
        change("drops-from","2026-11-01");change("drops-to","2026-11-13");
        check(dates()==="2026-11-13,2026-11-01","inclusive date range uses drop date rather than capture time");
        change("drops-player","大小姐駕到");
        check(dates()==="2026-11-01" && $("drops-chart-legend").textContent.includes("100.0%"),"combine character and date filters with single-slice pie");
        change("drops-type","grade:S");
        check($("drops-records").rows.length===0 && $("drops-chart").hidden && !$("drops-stats-empty").hidden,"combined grade filter empty state");
        $("drops-reset-filters").click();
        check($("drops-records").rows.length===3 && !$("drops-from").value && !$("drops-player").value,"reset filters restores all data");
        change("drops-type","item:"+fixtureRows[0].item_id);
        check($("drops-records").rows.length===2,"filter by exact item id");
        change("drops-from","2026-11-13");change("drops-to","2026-11-01");
        check($("drops-filter-notice").textContent.includes("开始日期") && $("drops-records").rows.length===0,"invalid range cannot count unintended records");
        $("drops-reset-filters").click();
        change("drops-dimension","item");
        renderDrops(Array.from({length:100},(_,index) => fixtureRows[index%fixtureRows.length]));
        const scroller=document.querySelector(".drops-table");
        scroller.scrollTop=180;await wait();
        const head=scroller.querySelector("thead").getBoundingClientRect();
        const area=scroller.getBoundingClientRect();
        check(scroller.scrollTop===180,"long ledger actually scrolls");
        check(Math.abs(head.top-area.top-1)<1,"sticky header reaches scroll container top without exposed rows");
        for (const th of scroller.querySelectorAll("th")) {
            const rect=th.getBoundingClientRect();
            if (rect.left>=area.left && rect.right<=area.right-15) {
                check(document.elementFromPoint(rect.left+5,head.top+5)?.closest("thead"),"header paints above scrolling rows and badges");
            }
        }
        check(getComputedStyle(scroller).overscrollBehaviorY==="contain","table contains scroll chaining");
        renderDrops(fixtureRows);
        selectLuckDate("2026-11-12");
        document.querySelector(".drops-item-stats").open=true;
        scroller.scrollTop=0;
        check(document.body.scrollWidth<=document.body.clientWidth,"page has no horizontal overflow");
        $("drops-notice").textContent="读取 5 条，新增 0 条，跳过已入账 5 条。";
        document.body.dataset.testResult="passed";
    } catch (error) {
        document.body.dataset.testResult="failed";
        document.body.dataset.testError=error.stack;
    }
});
