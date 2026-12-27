"use strict";

let memoryRunning = false, memoryConfig = null;
function enableMemory() {
    $("memory-options").disabled = busy || memoryRunning || !memoryConfig;
    $("memory-save").disabled = busy || memoryRunning || !memoryConfig;
    $("memory-start").disabled = busy || memoryRunning || !memoryConfig;
    $("memory-stop").disabled = !memoryRunning;
    $("memory-release").disabled = busy || !memoryConfig;
}
function memoryDocument() {
    return {use_working_set: $("memory-use-ws").checked, working_set_mb: Number($("memory-ws").value),
        use_available: $("memory-use-avail").checked, available_gb: Number($("memory-avail").value),
        cooldown_minutes: Number($("memory-cooldown").value), clean_residual: $("memory-clean-residual").checked};
}
async function saveMemory() {
    memoryConfig = await api("save_memory", memoryDocument(), memoryConfig.revision);
}
async function refreshMemory() {
    const state = await api("memory_status");
    memoryRunning = state.running;
    const modes = [];
    if (state.releasing) modes.push("自动释放");
    if (state.cleaning_residual) modes.push("残留监测");
    $("memory-status").textContent = modes.length ? modes.join("、") + "中" : "自动已关闭";
    $("memory-summary").textContent = `系统可用 ${(state.available / 1024 ** 3).toFixed(1)} / ${(state.total / 1024 ** 3).toFixed(1)} GB`;
    $("memory-processes").replaceChildren(...state.processes.map(process => {
        const p = document.createElement("p");
        p.textContent = `PID ${process.pid}：` + (process.error ? `读取失败：${process.error}` :
            `工作集 ${(process.working_set / 1024 ** 2).toFixed(1)} MB，私有提交 ${(process.private / 1024 ** 2).toFixed(1)} MB`);
        return p;
    }));
    if (!state.processes.length) $("memory-processes").textContent = "未找到 MapleStory.exe";
    $("memory-events").replaceChildren(...state.logs.slice().reverse().map(message => {
        const li = document.createElement("li"); li.textContent = message; return li;
    }));
    enableMemory();
}
window.addEventListener("pywebviewready", async () => {
    if (widgetWindow) return;
    const act = handler => action(async () => {await handler(); await refreshMemory();}, enableMemory, () => $("memory-notice"));
    $("memory-save").onclick = act(saveMemory);
    $("memory-start").onclick = act(async () => {await saveMemory(); await api("start_memory");});
    $("memory-release").onclick = act(() => api("release_memory"));
    $("memory-stop").onclick = async () => {
        try {await api("stop_memory"); await refreshMemory();}
        catch (error) {$("memory-notice").textContent = error.message;}
    };
    try {
        memoryConfig = await api("memory_config");
        const config = memoryConfig.document;
        $("memory-use-ws").checked = config.use_working_set;
        $("memory-ws").value = config.working_set_mb;
        $("memory-use-avail").checked = config.use_available;
        $("memory-avail").value = config.available_gb;
        $("memory-cooldown").value = config.cooldown_minutes;
        $("memory-clean-residual").checked = config.clean_residual;
    } catch (error) {$("memory-notice").textContent = error.message;}
    async function pollMemory() {
        try {await refreshMemory();}
        catch (error) {$("memory-notice").textContent = error.message;}
        finally {setTimeout(pollMemory, 1500);}
    }
    await pollMemory();
}, {once: true});
