"use strict";
let state = null;
let entry = null;
const entryPicker = new ScreenshotPicker();
const defaultRoute = $("route").textContent;
const defaultHint = $("run-hint").textContent;
function repeats() {
    return (state?.repeat_choices || [state?.repeat_choice]).includes($("script").value);
}
function enable() {
    const script = $("script").value;
    const pirate = script.startsWith("party/pirate/");
    const dragon = script === "party/dragon-rider/circuit";
    const mooDirect = script === "party/moo/direct-circuit";
    $("entry-calibration").hidden = pirate && !repeats();
    $("run-hint").textContent = dragon
        ? "可从组队大厅或当前御龙魔关卡开始。先标定拉克里斯，游戏不要最小化。切窗后自动切换输入方式。游戏在前台时，脚本会移动鼠标点击拉克里斯。Ctrl+Alt+F10可停止。"
        : mooDirect
        ? "可从组队大厅或姆嗚当前关卡开始。关内续跑前先关闭游戏对话。让其他软件保持前台，游戏不要最小化。同一角色当天以相同目标次数启动，会续接未完成的批次。Ctrl+Alt+F10可停止。"
        : pirate && repeats()
        ? "从组队大厅开始。先标定拉克里斯，启动后让其他软件保持前台，游戏不要最小化。Ctrl+Alt+F10可停止。"
        : pirate ? "海盗船单图在后台执行：先进入对应地图，启动后保持其他软件在前台，不要最小化游戏。成功换图即停止，不计完整通关次数。Ctrl+Alt+F10可停止。"
        : defaultHint;
    $("route").textContent = state?.choices?.find(row => row.id === $("script").value)?.description || defaultRoute;
    const start = state?.actions?.find(row => row.id === "start");
    const stop = state?.actions?.find(row => row.id === "stop");
    const saved = state?.dragon_resume;
    const resume = $("resume-dragon");
    resume.hidden = !saved;
    resume.disabled = busy || !saved;
    if (saved) resume.textContent = `继续御龙魔（已完成 ${saved.rounds}/${saved.maximum} 次）`;
    $("start").disabled = busy || !start || start.enabled === false;
    $("stop").disabled = busy || !stop?.enabled;
    $("script").disabled = busy || !start || start.enabled === false;
    $("maximum").disabled = $("script").disabled || !repeats();
    $("maximum-field").hidden = !repeats();
    $("entry-point").disabled = busy || state?.active === true;
}
async function refresh() {
    state = await api("party_status");
    const select = $("script"), selected = select.value || localStorage.getItem("party-script");
    if (JSON.stringify(state.choices) !== select.dataset.choices) {
        select.dataset.choices = JSON.stringify(state.choices);
        select.replaceChildren(...state.choices.map(row => {
            const option = document.createElement("option"); option.value = row.id; option.textContent = row.label; return option;
        }));
        if (state.choices.some(row => row.id === selected)) select.value = selected;
    }
    if (state.active && state.current_choice) select.value = state.current_choice;
    $("status").textContent = state.message;
    $("progress").textContent = (state.metrics || []).map(row => `${row.label}：${row.value}${row.unit || ""}`).join("　");
    const logs = $("logs"), messages = state.logs?.length ? state.logs : ["暂无运行记录"];
    const signature = JSON.stringify(messages);
    if (!hasLogSelection(logs) && logs.dataset.last !== signature) {
        const rows = messages.map(message => {
            const row = document.createElement("li");
            row.textContent = message;
            return row;
        });
        groupPartyRounds(rows, messages);
        replaceLogRows(logs, rows);
        logs.dataset.last = signature;
    }
    $("file").textContent = `持久日志（重启后保留）：${state.log_file}`;
    enable();
}
window.addEventListener("pywebviewready", async () => {
    $("entry-point").onclick = action(async () => {
        entry = await api("party_entry_load");
        await entryPicker.open({title:"准心标定 · 大厅拉克里斯",mode:"point",selection:entry.document.point,
            capture:delayed=>api("party_entry_capture",delayed),
            apply:async ({point,frame})=>{
                entry=await api("party_entry_save",{version:1,point,baseline:frame.baseline,game_exe:frame.game_exe},entry.revision);
                showEntry();
            }});
    },enable);
    $("maximum").value = localStorage.getItem("party-maximum") || "1";
    $("maximum").oninput = () => localStorage.setItem("party-maximum", $("maximum").value);
    $("script").onchange = () => {localStorage.setItem("party-script", $("script").value); enable();};
    const start = action(async () => {
        await api("party_start", $("script").value, Number($("maximum").value)); await refresh();
    }, enable);
    $("start").onclick = () => {
        if (repeats() && !$("maximum").reportValidity()) return;
        return start();
    };
    $("stop").onclick = action(async () => {await api("party_stop"); await refresh();}, enable);
    $("resume-dragon").onclick = action(async () => {await api("party_resume_dragon"); await refresh();}, enable);
    try {entry=await api("party_entry_load");showEntry();await refresh();} catch (error) {$("notice").textContent = error.message;}
    setInterval(async () => {if (!busy) {try {await refresh();} catch (error) {$("notice").textContent = error.message;}}}, 1000);
});
function showEntry() {
    const point=entry?.document?.point, size=entry?.document?.baseline;
    $("entry-summary").textContent=point?`已保存准心：(${point.x}, ${point.y}) · ${size.width}×${size.height}`:"尚未标定，请先选择大厅 NPC 点击点";
}
