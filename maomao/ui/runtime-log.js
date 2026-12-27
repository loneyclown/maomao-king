"use strict";

const runtimeLogEntry = /^(\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] )([^\n]*)$/;

function renderChaosLog(message) {
    const entry = runtimeLogEntry.exec(message);
    if (!entry) return null;
    const [, timestamp, text] = entry;
    const prefix = "强混 · ";
    const interrupted = /^(?:未能(?:唯一)?确认强混|强混).*(?:停止|超时)/.test(text);
    if (!text.startsWith(prefix) && !interrupted) return null;
    const row = document.createElement("li");
    const add = (tag, content, tone) => {
        const node = document.createElement(tag);
        node.textContent = content;
        node.className = tone;
        row.append(node);
    };
    if (interrupted) {
        add("span", timestamp, "runtime-neutral");
        add("mark", text, "runtime-stop");
        return row;
    }
    const step = text.slice(prefix.length);
    add("span", timestamp + prefix, "runtime-neutral");
    const stats = /^(第 \d+ 次成功)，(单次 .+)，(累计 .+)$/.exec(step);
    const progress = /^(第 \d+\/\d+ 轮)( · )(已成功 \d+\/\d+ 次)( · 卷轴 .+)$/.exec(step);
    if (stats) {
        row.classList.add("runtime-result");
        add("mark", stats[1], "runtime-hit");
        row.append("，");
        add("span", stats[2] + "，", "chaos-stats");
        add("span", stats[3], "chaos-stats");
    } else if (progress) {
        add("mark", progress[1], "runtime-info");
        row.append(progress[2]);
        add("mark", progress[3], "runtime-count");
        add("span", progress[4], "runtime-neutral");
    } else if (/^成功 \d+ 次并达标/.test(step)) {
        row.classList.add("runtime-result");
        add("mark", step, "runtime-hit");
    } else if (/^(?:(?:单次属性|累计属性|累计进度)未达标|升级失败|已达最大重刷轮数)/.test(step)) {
        add("mark", step, "runtime-warn");
    } else if (step === "开始还原") {
        add("mark", step, "runtime-info");
    } else if (step.startsWith("等待确认")) {
        row.classList.add("chaos-wait");
        add("span", step, "runtime-neutral");
    } else {
        row.append(step);
    }
    return row;
}

function hasLogSelection(node) {
    const selection = window.getSelection();
    return selection && !selection.isCollapsed &&
        (node.contains(selection.anchorNode) || node.contains(selection.focusNode));
}
function atLogBottom(node) {
    return node.scrollTop + node.clientHeight >= node.scrollHeight - 2;
}
function replaceLogRows(node, rows, changedSource = false) {
    const follow = changedSource || atLogBottom(node);
    let offset = node.scrollTop;
    const first = node.firstElementChild;
    const key = row => row.dataset.event ?? row.textContent;
    if (!follow && first && key(first) !== key(rows[0])) {
        // Bounded logs can discard old rows while the reader is scrolled up.
        const retained = Array.from(node.children).find(row => key(row) === key(rows[0]));
        if (retained) offset -= retained.offsetTop - first.offsetTop;
    }
    node.replaceChildren(...rows);
    node.scrollTop = follow ? node.scrollHeight : offset;
}

function groupPartyRounds(rows, messages) {
    const start = /^(逃脱|姆嗚(?:（直接过门）)?|海盗船|御龙魔) · 完整循环：开始第 (\d+\/\d+) 次$/;
    const finish = /^(.+) · 完整循环：已(?:确认)?(?:领奖并)?返回组队大厅，完成 (\d+\/\d+) 次$/;
    let round = null, last = null;
    for (const [index, message] of messages.entries()) {
        const text = message.replace(/^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] /, "");
        const next = start.exec(text), row = rows[index];
        if (next || text === "等待执行") {
            last?.classList.add("party-round-end");
            round = next;
            last = null;
        }
        if (!round) continue;
        row.classList.add("party-round");
        last = row;
        if (next) row.classList.add("party-round-start");
        const done = finish.exec(text);
        const complete = done?.[1] === round[1] && done[2] === round[2];
        if (complete) row.classList.add("party-round-complete");
        if (/^组队恢复：.*(?:步骤中断|停止)/.test(text)) row.classList.add("party-round-warning");
        if (complete || text.startsWith("自动化已停止")) {
            row.classList.add("party-round-end");
            round = last = null;
        }
    }
    last?.classList.add("party-round-end");
}
