"use strict";

const width = Number(new URLSearchParams(location.search).get("width"));
document.documentElement.style.width = width + "px";
const detailState = {
    metrics:[{value:"林雨霞"}, {value:298}, {value:"X -545，Y 410"}, {value:"瓦洛拉（410004100）"}],
    actions:[{id:"refresh",enabled:true},{id:"sync_boss",enabled:true}],
    overview:{
        day:"2026-11-26",
        handbook:{message:"已同步 11:55:26",text:[
            "今日日常進度：1 / 12", "每日跑環 已完成", "在線520分獎勵 未完成 (0/1)",
            "怪物公園神秘河 未完成 (0/2)", "宗門任務 未完成 (0/1)", "怪物公園格蘭蒂斯 未完成 (0/1)",
            "極限公園 未完成 (0/1)", "殲滅魔教 未完成 (0/1)", "天空渡輪 未完成 (0/1)",
            "毀滅巨龍(1階) 未完成 (0/1)", "毀滅巨龍(2階) 未完成 (0/1)",
            "毀滅巨龍(3階) 未完成 (0/1)", "拯救神木村 未完成 (0/1)",
            "完成所有日常可獲得豐厚獎勵！"
        ].join("\n")},
        trade:{tokens:308901,trips:4,gifts:{"埃蘇防具隨機箱子":1,"埃蘇武器隨機箱子":2},unknown_gifts:0},
        bosses:[{name:"路西德★極限",kills:1,items:{"飛升仙丹":21,"雲游修為":21,"高級魚餌":22,
            "暴君~維爾的低保的證明":1,"埃蘇武器隨機箱子":2,"毀滅的憑證":1,"創世武器":1,"神祕面具":1,"電漿之心":1,
            ...Object.fromEntries(Array.from({length:48}, (_, i) => [`測試獎勵 ${i + 1}`, i + 2]))},
            key_items:{"毀滅的憑證":1,"埃蘇武器隨機箱子":2,"創世武器":1,"神祕面具":1,"電漿之心":1}},
            {name:"虛空之眼★普通",kills:1,items:{"毀滅的憑證":2,"埃蘇武器隨機箱子":3},key_items:{"埃蘇武器隨機箱子":3}},
            ...["卡琳★究極", "威爾★普通", "黑魔法師★極限", "黛米安★極限", "女王★簡單", "欧拉拉★極限", "卡琳★極限"]
                .map(name => ({name,kills:1,items:{}})),
            ...Array.from({length:34}, (_, i) => ({name:`測試 Boss ${i + 1}`,kills:1,items:{"飛升仙丹":1}})),
            {name:"歐啦啦★究極",kills:2,items:{"小型次元的陽光產生器":10,"夢魘碎片":3,"全服遠征傷害證明":1},
                key_items:{"夢魘碎片":3,"全服遠征傷害證明":1}},
            ...["史嘉雷元帥", "傑德元帥", "阿朱爾元帥"].map(stage => ({name:`元帥巨龍(${stage})`,kills:1,items:{}})),
            {name:"小丑★簡單",kills:1,items:{"鷹眼敦威治長袍":1},key_items:{"鷹眼敦威治長袍":1}}]
    }
};
let refreshArgs, syncArgs;
window.pywebview = {api:{
    character_overview:async () => ({ok:true,data:structuredClone(detailState)}),
    widget_action:async (...args) => {
        if (args[1] === "sync_boss") {
            syncArgs = args;
            detailState.overview.bosses.find(boss => boss.name === "虛空之眼★普通").kills = 2;
            return {ok:true};
        }
        refreshArgs = args;
        detailState.overview.handbook.message = "已同步 12:00:00";
        return {ok:true};
    }
}};

window.addEventListener("load", async () => {
    const assert = (condition, message) => {if (!condition) throw Error(message);};
    const wait = () => new Promise(resolve => setTimeout(resolve, 50));
    try {
        window.dispatchEvent(new Event("pywebviewready"));
        await wait();
        const view = document.getElementById("character-view");
        const refresh = view.querySelector("[data-action=refresh]");
        const handbook = view.querySelector(".character-handbook");
        assert(handbook.querySelectorAll("tbody tr").length === 12 && handbook.textContent.includes("每日跑環") &&
            refresh.textContent === "同步" && !refreshArgs,
            "the full daily table is available before pressing sync");
        assert(view.querySelector(".character-trade table").rows.length === 3 &&
            view.textContent.includes("308,901"), "full trade section includes all gifts and totals");
        const roster = view.querySelector(".character-boss-roster");
        const rewards = view.querySelector(".character-boss-scroll");
        const bosses = [...roster.querySelectorAll("button")];
        const [summary] = bosses;
        const bossButton = name => bosses.find(button => button.dataset.boss === name);
        const firstBoss = bossButton("路西德★極限"), secondBoss = bossButton("虛空之眼★普通");
        const firstGroups = [...roster.querySelectorAll(".character-boss-group")];
        assert(firstGroups.map(group => group.querySelector("h4").textContent).join("|") ===
            "簡單組|暴君～維爾的低保的證明|普通老黑～極限大眼的低保的證明|極限隊長～瑪麗的低保的證明|極限瑪麗～究極人馬的低保的證明|歐啦啦組|元素巨龙组|其他 Boss",
            "Boss groups follow the requested order");
        assert(bosses.slice(1, 12).map(button => button.dataset.boss).join("|") ===
            "女王★簡單|小丑★簡單|虛空之眼★普通|威爾★普通|黛米安★極限|路西德★極限|黑魔法師★極限|卡琳★極限|卡琳★究極|欧拉拉★極限|歐啦啦★究極",
            "Boss order within each group is independent of event order and accepts recorded name variants");
        assert(bosses.slice(12, 15).map(button => button.dataset.boss).join("|") ===
            "元帥巨龍(傑德元帥)|元帥巨龍(阿朱爾元帥)|元帥巨龍(史嘉雷元帥)", "the three marshal dragons are grouped in challenge order");
        assert(summary.getAttribute("aria-pressed") === "true" &&
            view.querySelector(".character-boss-reward h3").textContent === "今日关键道具汇总",
            "all key items are visible by default");
        const sharedItem = [...rewards.querySelectorAll("tbody tr")].find(row => row.cells[0].textContent === "埃蘇武器隨機箱子");
        assert(sharedItem?.cells[2].textContent === "5" &&
            view.querySelector('.character-key-totals [data-grade="B"]').textContent.includes("5 件"),
            "matching items and grade totals are added across Bosses");
        assert([...rewards.querySelectorAll("tbody tr")].some(row =>
            row.cells[0].textContent === "夢魘碎片" && row.cells[2].textContent === "3"),
            "the summary includes Oulala's random rewards");
        assert([...rewards.querySelectorAll("tbody tr")].some(row =>
            row.cells[0].textContent === "全服遠征傷害證明" && row.cells[1].querySelector('[data-grade="SS"]') &&
            row.cells[2].textContent === "1"), "the summary displays Oulala's expedition proof as an SS reward");
        firstBoss.click();
        assert(roster.scrollHeight > roster.clientHeight && rewards.scrollHeight > rewards.clientHeight,
            "long roster and long rewards each scroll");
        const [keyTable, otherTable] = rewards.querySelectorAll("table");
        assert(firstBoss.getAttribute("aria-pressed") === "true" && otherTable.tBodies[0].rows.length === 52,
            "first Boss shows all regular reward rows");
        const grades = [...keyTable.querySelectorAll(".drop-grade")].map(badge => badge.dataset.grade);
        assert(grades.join(",") === "SS,S,A,B," && keyTable.textContent.includes("未分类"),
            "confirmed key drops follow the ledger classification and sort order");
        assert(!otherTable.querySelector(".drop-grade") && otherTable.textContent.includes("暴君~維爾的低保的證明") &&
            !otherTable.textContent.includes("埃蘇武器隨機箱子"), "regular loot remains separate and matched item receipts are not repeated");
        const bossTop = view.querySelector(".character-bosses").getBoundingClientRect().top;
        const handbookTop = handbook.getBoundingClientRect().top;
        const page = document.querySelector("main");
        if (view.clientWidth > 790) {
            assert(Math.abs(bossTop - handbookTop) <= 1 && page.scrollHeight - page.clientHeight <= 1,
                `wide window keeps both columns at the top without page scroll (${bossTop}, ${handbookTop}, ${page.scrollHeight}, ${page.clientHeight})`);
        } else assert(bossTop > handbook.getBoundingClientRect().bottom, "narrow window puts Boss below the brief");
        rewards.scrollTop = 240;
        assert(rewards.scrollTop > 0 && roster.scrollTop === 0, "scrolling rewards leaves the roster at the top");
        secondBoss.dispatchEvent(new KeyboardEvent("keydown", {key:"ArrowUp"}));
        const clown = bossButton("小丑★簡單");
        assert(document.activeElement === clown && rewards.scrollTop === 0 && rewards.textContent.includes("鷹眼敦威治長袍"),
            "keyboard navigation crosses group headings and shows that Boss's rewards");
        clown.dispatchEvent(new KeyboardEvent("keydown", {key:"End"}));
        assert(document.activeElement === bosses.at(-1) && bosses.at(-1).getAttribute("aria-pressed") === "true",
            "End reaches the last Boss across all groups");
        bosses.at(-1).dispatchEvent(new KeyboardEvent("keydown", {key:"Home"}));
        assert(document.activeElement === summary && summary.getAttribute("aria-pressed") === "true",
            "Home returns to the key drop summary");
        const oulala = bossButton("歐啦啦★究極");
        oulala.click();
        const oulalaRewards = [...rewards.querySelectorAll("tbody tr")];
        assert(oulala.textContent.includes("2 次") && oulalaRewards.some(row =>
            row.cells[0].textContent === "夢魘碎片" && row.cells[2].textContent === "3") && oulalaRewards.some(row =>
            row.cells[0].textContent === "小型次元的陽光產生器" && row.cells[1].textContent === "10"),
            "Oulala details show both the random and fixed rewards");
        secondBoss.click();
        detailState.overview.bosses[1].items["毀滅的憑證"] = 3;
        detailState.overview.bosses.reverse();
        refresh.click();
        await wait();
        assert(refreshArgs.join("/") === "character.overview/refresh/", "detail refresh uses the shared widget action");
        assert(handbook.textContent.includes("已同步 12:00:00"), "refreshed daily state appears");
        assert(secondBoss.getAttribute("aria-pressed") === "true" &&
            [...rewards.querySelectorAll("tbody tr")].some(row =>
                row.cells[0].textContent === "毀滅的憑證" && row.cells[1].textContent === "3"),
            "selected Boss survives polling and shows its updated reward quantity");
        const syncBoss = view.querySelector("[data-action=sync_boss]");
        assert(syncBoss.textContent === "同步日志" && !syncBoss.disabled, "Boss sync is available in character details");
        syncBoss.click();
        await wait();
        const syncedBoss = roster.querySelector('[data-boss="虛空之眼★普通"]');
        assert(syncArgs.join("/") === "character.overview/sync_boss/" &&
            view.querySelector("#boss-sync-status").textContent === "已同步" &&
            syncedBoss.querySelector("strong").textContent === "2 次" && syncedBoss.getAttribute("aria-pressed") === "true",
            "Boss sync refreshes the roster and preserves the selected Boss");
        summary.click();
        summary.focus({preventScroll:true});
        roster.scrollTop = 0;
        assert(document.body.scrollWidth <= width, "detail fits window width");
        document.body.dataset.testResult = "passed";
    } catch (error) {
        document.body.dataset.testResult = "failed";
        document.body.dataset.testError = error.stack;
    }
});
