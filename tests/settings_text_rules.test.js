"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const elements = new Map();
const $ = id => {
    if (!elements.has(id)) elements.set(id, {value:"", add(){}, replaceChildren(){}, setAttribute(){}});
    return elements.get(id);
};
$("target").value = "disconnected";
const saved = [];
const context = {assert, $, console, Option:function(){},
    ScreenshotPicker:class {constructor(){this.dialog={open:false};}},
    document:{querySelectorAll:()=>[]}, window:{addEventListener(){}},
    action:handler=>handler, busy:false,
    api:async (method, ...args) => {
        if (method === "get_config") return {config:{rules:{}, points:{}, launcher_args:[],
            game_exe:"game.exe", launcher_exe:"launcher.exe", launcher_button:"启动游戏",
            input_mode:"keyboard", online_mode:"memory"},has_credentials:false};
        if (method === "get_credentials") return {};
        if (method === "save") {saved.push(JSON.parse(JSON.stringify(args[0])));return false;}
        throw Error("Unexpected API: " + method);
    }, saved};
vm.runInNewContext(fs.readFileSync("maomao/ui/settings.js", "utf8") + `
(async () => {
    await initSettings();
    $("kind").value = "text";
    $("kind").onchange();
    $("marker-text").value = "连接已中断";
    $("marker-text").oninput();
    $("target").value = "login";
    $("target").onchange();
    $("kind").value = "text";
    $("kind").onchange();
    $("marker-text").value = "登入";
    $("marker-text").oninput();
    await save();
    assert.deepEqual(Array.from(saved[0].rules.disconnected.box), [0,0,1,1]);
    assert.equal(saved[0].rules.disconnected.text, "连接已中断");
    assert.equal(saved[0].rules.login.text, "登入");
    selection = [.1,.2,.3,.4];
    $("marker-text").value = "登录";
    await save();
    assert.deepEqual(Array.from(saved[1].rules.login.box), [.1,.2,.3,.4]);
    $("marker-text").value = "";
    await assert.rejects(save(), /请输入要匹配的文字/);
    console.log("settings text rules: passed");
})().catch(error => {console.error(error); process.exitCode = 1;});
`, {...context, process});
