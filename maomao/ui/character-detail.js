"use strict";

window.addEventListener("pywebviewready", () => {
    let state;
    let request = 0;
    const enable = () => {
        view.refresh.disabled = busy || !state?.actions?.find(control => control.id === "refresh")?.enabled;
        view.syncBoss.disabled = busy || !state?.actions?.find(control => control.id === "sync_boss")?.enabled;
    };
    async function read() {
        const current = ++request;
        try {
            const next = await api("character_overview");
            if (current === request) state = next;
        } catch (error) {
            if (current === request) state = {error:error.message};
        }
        if (current !== request) return;
        view.update(state);
        enable();
    }
    const refresh = action(async () => {
        await api("widget_action", "character.overview", "refresh", null);
        await read();
    }, enable);
    const view = mountCharacterOverview($("character-view"), $("character-date"), refresh, true);
    view.syncBoss.onclick = action(async () => {
        const status = $("boss-sync-status");
        status.textContent = "正在同步…";
        try {
            await api("widget_action", "character.overview", "sync_boss", null);
            await read();
            status.textContent = state?.error ? "" : "已同步";
        } catch (error) {
            status.textContent = "";
            throw error;
        }
    }, enable);
    enable();
    async function poll() {
        await read();
        setTimeout(poll, 1000);
    }
    poll();
}, {once:true});
