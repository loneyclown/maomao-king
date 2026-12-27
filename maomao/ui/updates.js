"use strict";
let updateState = null;
let updateBusy = false;

function renderUpdate(state) {
    updateState = state;
    const active = updateBusy || ["checking", "downloading"].includes(state.phase);
    $("update-version").textContent = "当前版本 " + state.version + (state.release ? " → " + state.release.version : "");
    $("update-message").textContent = state.message;
    $("update-notes").textContent = state.release?.notes || "";
    $("update-check").disabled = active;
    $("update-save").disabled = active;
    $("update-url").disabled = active;
    $("update-download").hidden = !state.release || state.phase === "ready";
    $("update-download").disabled = active;
    $("update-install").hidden = state.phase !== "ready" || !state.installable;
    $("update-install").disabled = active;
    $("update-portable").hidden = state.installable;
    $("update-progress").hidden = state.phase !== "downloading";
    $("update-progress").max = state.release?.size || 1;
    $("update-progress").value = state.received;
    if (state.phase === "downloading" && state.release) {
        $("update-message").textContent += " " + Math.floor(state.received / state.release.size * 100) + "%";
    }
    $("open-updates").textContent = state.release ? "发现新版 " + state.release.version : "检查更新";
    $('more-toggle').classList.toggle('has-update',Boolean(state.release));
    $('more-toggle').setAttribute('aria-label',state.release ? '更多模块与工具，发现新版 '+state.release.version : '更多模块与工具');
}

async function refreshUpdate() {
    const state = await api("update_status");
    renderUpdate(state);
    return state;
}

function updateAction(handler) {
    return async () => {
        if (updateBusy) return;
        updateBusy = true;
        $("update-notice").textContent = "";
        if (updateState) renderUpdate(updateState);
        try { await handler(); }
        catch (error) { $("update-notice").textContent = error.message; }
        finally {
            updateBusy = false;
            try { await refreshUpdate(); }
            catch (error) { $("update-notice").textContent = error.message; }
        }
    };
}

window.addEventListener("pywebviewready", () => {
    if (widgetWindow) return;
    $("open-updates").onclick = updateAction(async () => {
        $("update-dialog").showModal();
        const state = await refreshUpdate();
        $("update-url").value = state.base_url;
    });
    $("close-updates").onclick = () => $("update-dialog").close();
    $("update-save").onclick = updateAction(async () => {
        await api("update_save", $("update-url").value);
        $("update-notice").textContent = "地址已保存，请点击检查更新。";
    });
    $("update-check").onclick = updateAction(async () => {
        if ($("update-url").value.trim().replace(/\/+$/, "") !== updateState.base_url) {
            throw new Error("地址已修改，请先保存地址。");
        }
        await api("update_check");
    });
    $("update-download").onclick = updateAction(() => api("update_download"));
    $("update-folder").onclick = updateAction(() => api("update_open_folder"));
    $("update-install").onclick = updateAction(async () => {
        await api("update_install");
    });
    async function pollUpdates() {
        try { if (!updateBusy) await refreshUpdate(); }
        catch (error) { $("update-notice").textContent = error.message; }
        finally { setTimeout(pollUpdates, 2000); }
    }
    pollUpdates();
}, {once:true});
