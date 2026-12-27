"use strict";

const $ = id => document.getElementById(id);
let busy = false;

async function api(method, ...args) {
    const result = await window.pywebview.api[method](...args);
    if (!result.ok) throw new Error(result.error);
    return result.data;
}

function action(handler, enable, activeNotice = () => $("notice")) {
    return async () => {
        if (busy) return;
        busy = true;
        activeNotice().textContent = "";
        enable();
        try {
            await handler();
        } catch (error) {
            activeNotice().textContent = error.message;
        } finally {
            busy = false;
            enable();
        }
    };
}
