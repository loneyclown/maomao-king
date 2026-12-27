"use strict";

let catalog = [], layout = null, snapshots = {}, editing = false, dragging = null;
let game = {};
const cards = new Map();
const selections = new Map();
const repetitions = new Map();
const groupSelections = new Map();
const windowOptions = new URLSearchParams(location.hash.slice(1));
const widgetWindow = windowOptions.get("widget");
let logView = "runtime";
let farmingLockMap = false;

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}
function setStatus(node, message) {
    if (node.textContent !== message) {
        node.textContent = message;
        node.scrollTop = 0;
    }
}
function dimensions(node) {
    const {width, height} = node.getBoundingClientRect();
    return [Math.round(width), Math.round(height)];
}
function enableHomeCommands() {
    $("start-game").disabled = busy || Boolean(game.launching || game.ending);
    $("end-game").disabled = busy || Boolean(game.ending);
    const runner = snapshots["automation.runner"];
    const dailyDisabled = busy || !runner || Boolean(runner.error || runner.active);
    const dailyStatus = !runner ? "正在读取任务状态…" : runner.error ? "任务状态读取失败" :
        runner.active ? "已有任务在运行" : "可启动";
    for (const [button, statusId, ...ids] of [
        ["start-daily-ring", "daily-ring-status", "daily/ring"],
        ["start-arcane-park", "arcane-park-status", "daily/arcane-park"],
        ["start-extreme-park-ticket", "extreme-park-ticket-status", "daily/extreme-park-ticket"],
        ["start-extreme-park", "extreme-park-status", "daily/extreme-park", "daily/extreme-park-locate"],
        ["start-heart-demons", "heart-demons-status", "daily/heart-demons"],
    ]) {
        $(button).disabled = dailyDisabled;
        const status = $(statusId);
        const message = runner?.active && ids.includes(runner.current_choice) ? runner.message : dailyStatus;
        if (status.textContent !== message) status.textContent = message;
    }
    $("locate-extreme-park-boss").disabled = dailyDisabled;
    const heartDemons = $("heart-demons-choices");
    $("stop-daily").disabled = busy || !runner?.active || !runner.current_choice?.startsWith("daily/");
    $("start-heart-demons").disabled = dailyDisabled ||
        heartDemons.disabled || !heartDemons.querySelector("input:checked");
}
function enable() {
    document.querySelectorAll("[data-command]").forEach(button => {button.disabled = busy;});
    if (!widgetWindow) enableHomeCommands();
    if (!widgetWindow || widgetWindow === "logs") {
        $("chat-start").disabled = busy || snapshots["chat.messages"]?.active === true;
        $("chat-stop").disabled = busy || snapshots["chat.messages"]?.active !== true;
    }
    for (const [id, card] of cards) {
        for (const button of card.querySelectorAll("[data-action]")) {
            const control = snapshots[id]?.actions?.find(a => a.id === button.dataset.action);
            button.disabled = busy || editing || !control || control.enabled === false;
            button.hidden = !editing && control?.hide_when_disabled === true && control.enabled === false;
        }
        const select = card.querySelector(".widget-choice");
        if (select) select.disabled = busy || editing || snapshots[id]?.active === true;
        const kind = card.querySelector('.widget-kind');
        if (kind) kind.disabled = busy || editing || snapshots[id]?.active === true;
        const repeat = card.querySelector(".widget-repeat");
        if (repeat) repeat.disabled = busy || editing || snapshots[id]?.active === true || !(snapshots[id]?.repeat_choices || [snapshots[id]?.repeat_choice]).includes(select?.value);
        const lockMap = card.querySelector(".farming-lock-map input");
        if (lockMap) lockMap.disabled = busy || editing || snapshots[id]?.active === true;
    }
}
async function loadHome() {
    const data = await api("widget_catalog");
    if (data.version !== 1) throw new Error("不支持的组件协议版本");
    catalog = data.catalog; layout = data.layout;
    if (widgetWindow && widgetWindow !== "logs") {
        const info = catalog.find(item => item.type === widgetWindow);
        if (!info) throw new Error("找不到此小组件");
        const requested = windowOptions.get("size");
        const size = info.sizes.includes(requested) ? requested : info.default_size;
        layout = {document:{widgets:[{type:info.type, size}]}};
        renderLayout();
        return;
    }
    const selected = $("log-source").value || windowOptions.get("source");
    $("log-source").replaceChildren(...catalog.map(item => {
        const option = element("option", item.title); option.value = item.type; return option;
    }));
    if (catalog.some(item => item.type === selected)) $("log-source").value = selected;
    if (widgetWindow !== "logs") renderLayout();
}
function moveWidget(index, target) {
    const items = layout.document.widgets;
    if (target < 0 || target >= items.length || target === index) return;
    items.splice(target, 0, items.splice(index, 1)[0]);
    renderLayout();
}
function applyVisibility() {
    for (const [id, card] of cards) {
        const rule = catalog.find(item => item.type === id)?.visible_when;
        let visible = true;
        if (rule && !editing && !widgetWindow) {
            const source = snapshots[rule.source];
            const selected = cards.get(rule.source)?.querySelector(".widget-choice")?.value ?? selections.get(rule.source);
            const choice = source?.active ? source.current_choice :
                source?.choices?.find(item => item.id === selected)?.id ?? source?.choices?.[0]?.id;
            visible = Boolean(choice?.startsWith(rule.choice_prefix));
        }
        card.hidden = !visible;
    }
    $("empty-home").hidden = [...cards.values()].some(card => !card.hidden);
}
function renderLayout() {
    for (const [id, card] of cards) {
        const select = card.querySelector(".widget-choice");
        if (select) selections.set(id, select.value);
    }
    cards.clear(); $("widget-grid").replaceChildren();
    layout.document.widgets.forEach((widget, index) => {
        const info = catalog.find(item => item.type === widget.type);
        const card = element("section", undefined, "panel widget");
        card.dataset.type = widget.type;
        card.dataset.size = widget.size;
        const [columns, rows] = widget.size.split("x").map(Number);
        card.classList.toggle("widget-compact", !editing && rows === 1);
        card.style.setProperty("--widget-columns", editing ? Math.max(2, columns) : columns);
        card.style.setProperty("--widget-rows", editing ? Math.max(2, rows) : rows);
        const heading = element("div", undefined, "head widget-heading");
        const title = element("h2", info?.title || "暂不可用：" + widget.type);
        title.title = title.textContent;
        heading.append(title);
        if (!widgetWindow && !editing && info) {
            const popout = element("button", "↗", "widget-popout");
            popout.type = "button";
            popout.title = "在独立小窗打开" + info.title;
            popout.setAttribute("aria-label", popout.title);
            popout.dataset.command = "";
            popout.onclick = action(() => api("open_widget_window", widget.type, dimensions(card), widget.size), enable);
            heading.append(popout);
        }
        if (editing && info?.visible_when) heading.append(element("span", "按脚本显示", "muted"));
        heading.draggable = editing;
        heading.ondragstart = event => {
            dragging = index; event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", String(index));
        };
        heading.ondragend = () => {dragging = null;};
        card.ondragover = event => {if (editing && dragging !== null) event.preventDefault();};
        card.ondrop = event => {
            event.preventDefault();
            if (editing && dragging !== null) moveWidget(dragging, index);
            dragging = null;
        };
        const tools = element("div", undefined, "row widget-tools");
        tools.hidden = !editing;
        for (const [label, handler, disabled] of [
            ["前移", () => moveWidget(index, index - 1), index === 0],
            ["后移", () => moveWidget(index, index + 1), index === layout.document.widgets.length - 1],
            ["移除", () => {layout.document.widgets.splice(index, 1); renderLayout();}, false]
        ]) {
            const button = element("button", label);
            button.type = "button"; button.disabled = disabled; button.onclick = handler; tools.append(button);
        }
        if (info) {
            const label = element("label", "占格（列 × 行）");
            const select = element("select");
            select.dataset.command = "";
            for (const size of info.sizes) {
                const option = element("option", size.replace("x", " × "));
                option.value = size; select.append(option);
            }
            select.value = widget.size;
            select.onchange = () => {widget.size = select.value; renderLayout();};
            label.append(select); tools.append(label);
        }
        const body = element("div", undefined, "widget-body");
        body.tabIndex = 0;
        body.setAttribute("role", "region");
        body.setAttribute("aria-label", info?.title || widget.type);
        card.append(heading, tools, body);
        cards.set(widget.type, card); $("widget-grid").append(card);
        updateCard(widget.type, snapshots[widget.type]);
    });
    applyVisibility();
    if (widgetWindow) {enable(); return;}
    $("widget-picker").replaceChildren(...catalog.map(item => {
        const button = element("button", "+ " + item.title);
        button.disabled = layout.document.widgets.some(widget => widget.type === item.type);
        button.onclick = () => {layout.document.widgets.push({type:item.type, size:item.default_size}); renderLayout();};
        return button;
    }));
    enable();
}
function updateCard(id, state) {
    const card = cards.get(id);
    if (!card) return;
    const body = card.querySelector(".widget-body");
    if (id === "character.overview") {
        if (!card.characterView) {
            const date = element("time", "", "character-date");
            const open = element("button", "展开详情", "character-open");
            open.type = "button";
            open.dataset.command = "";
            open.onclick = action(() => api("open_character_overview"), enable);
            const toolbar = element("div", undefined, "character-toolbar");
            toolbar.append(date, open);
            card.querySelector(".widget-heading").append(toolbar);
            const refresh = action(async () => {
                await api("widget_action", id, "refresh", null);
                await refreshHome();
            }, enable);
            card.characterView = mountCharacterOverview(body, date, refresh);
        }
        card.characterView.update(state);
        card.classList.toggle("widget-error", Boolean(state?.error));
        return;
    }
    if (!state) {body.textContent = "等待模块数据；未注册模块的布局会保留。"; return;}
    // Poll data without replacing focused controls.
    const shape = JSON.stringify({choices:state.choices, repeat_choice:state.repeat_choice, repeat_choices:state.repeat_choices, actions:state.actions?.map(a => ({id:a.id, label:a.label, input:a.input})), error:state.error});
    if (body.dataset.shape !== shape) {
        const selected = body.querySelector(".widget-choice")?.value ?? selections.get(id);
        body.dataset.shape = shape;
        body.replaceChildren(element("p", "", "widget-message"), element("dl", undefined, "widget-metrics"));
        if (id === "farming.overview" && !state.error) {
            const label = element("label", undefined, "farming-lock-map");
            label.title = "勾选后，离开启动时的地图就停止刷怪";
            const checkbox = element("input");
            checkbox.type = "checkbox";
            checkbox.onchange = () => {farmingLockMap = checkbox.checked;};
            label.append(checkbox, "指定地图");
            body.append(label);
        }
        if (state.choices) {
            const fields = element('div', undefined, 'widget-selection');
            if (state.choices.some(choice => choice.group)) {
                const kindLabel = element('label', '任务类型');
                const kind = element('select', undefined, 'widget-kind');
                for (const group of new Set(state.choices.map(choice => choice.group || '脚本'))) {
                    const option = element('option',group); option.value = group; kind.append(option);
                }
                kind.onchange = () => {
                    const choices = state.choices.filter(choice => (choice.group || '脚本') === kind.value);
                    const remembered = groupSelections.get(id+'|'+kind.value);
                    syncChoice(id,state,choices.find(choice => choice.id===remembered)?.id || choices[0]?.id);
                    applyVisibility(); enable();
                };
                kindLabel.append(kind); fields.append(kindLabel);
            }
            const label = element("label", "选择脚本");
            const select = element("select", undefined, "widget-choice");
            select.onchange = () => {syncChoice(id,state,select.value); applyVisibility(); enable();};
            label.append(select); fields.append(label); body.append(fields);
            if (state.choices.some(choice => choice.match_label !== undefined)) {
                const match = element("div", undefined, "widget-match");
                match.append(element("span", "匹配规则", "widget-match-title"),
                             element("span", "", "widget-match-value"));
                fields.append(match);
            }
        }
        if (state.repeat_choice) {
            const label = element("label", "完整循环次数", "widget-repeat-label");
            const repeat = element("input", undefined, "widget-repeat");
            repeat.type = "number"; repeat.min = "1"; repeat.max = "1000000"; repeat.step = "1"; repeat.required = true;
            repeat.oninput = () => repetitions.set(repeat.dataset.key, repeat.value);
            label.title = '完整流程确认结束后计 1 次';
            label.append(repeat); body.querySelector('.widget-selection').append(label);
        }
        if (state.choices) syncChoice(id,state,selected);
        const controls = element("div", undefined, "row actions");
        for (const control of state.actions || []) {
            const button = element("button", control.label);
            button.title = control.label;
            button.dataset.action = control.id;
            if (control.id === 'start') button.classList.add('primary');
            if (control.id === 'stop') button.classList.add('danger');
            const run = action(async () => {
                let value = ["choice", "choice_repeat"].includes(control.input) ? body.querySelector(".widget-choice")?.value ?? null : null;
                if (id === "farming.overview" && control.id === "start") value = farmingLockMap;
                if (control.input === "choice_repeat" && (state.repeat_choices || [state.repeat_choice]).includes(value)) {
                    const repeat = body.querySelector(".widget-repeat");
                    if (!repeat.reportValidity()) return;
                    value = {id:value, maximum:Number(repeat.value)};
                }
                await api("widget_action", id, control.id, value);
                await refreshHome();
            }, enable);
            button.onclick = () => {
                if (control.input === "choice_repeat" && (state.repeat_choices || [state.repeat_choice]).includes(body.querySelector(".widget-choice")?.value)
                        && !body.querySelector(".widget-repeat").reportValidity()) return;
                return run();
            };
            controls.append(button);
        }
        if (card.classList.contains("widget-compact")) {
            const heading = card.querySelector(".widget-heading");
            heading.querySelector(".actions")?.remove();
            if (controls.childElementCount) heading.append(controls);
        } else {
            body.append(controls);
        }
        if (widgetWindow === "garden.overview") {
            const configure = element("button", "种菜设置");
            configure.type = "button";
            configure.onclick = () => $("open-garden").click();
            body.append(configure);
        }
    }
    const select = body.querySelector(".widget-choice");
    if (select) syncChoice(id,state,state.active && state.current_choice && state.choices.some(choice => choice.id === state.current_choice)
        ? state.current_choice : select.value);
    const lockMap = body.querySelector(".farming-lock-map input");
    if (lockMap) lockMap.checked = state.active ? state.lock_map === true : farmingLockMap;
    const message = body.querySelector(".widget-message");
    const status = state.error ? "模块读取失败：" + state.error : state.message || "";
    if (message.textContent !== status) message.title = message.textContent = status;
    card.classList.toggle("widget-error", Boolean(state.error));
    const metrics = body.querySelector(".widget-metrics"), signature = JSON.stringify(state.metrics || []);
    if (metrics.dataset.last !== signature) {
        metrics.dataset.last = signature;
        metrics.replaceChildren(...(state.metrics || []).map(metric => {
            const group = element("div");
            const value = typeof metric.value === "number" ? metric.value.toLocaleString("zh-CN") : String(metric.value ?? "—");
            const label = element("dt", metric.label);
            const measurement = element("dd", value + (metric.unit ? " " + metric.unit : ""));
            label.title = label.textContent;
            measurement.title = measurement.textContent;
            group.append(label, measurement);
            return group;
        }));
    }
}
function syncChoice(id, state, requested) {
    const card = cards.get(id), select = card.querySelector('.widget-choice');
    const chosen = state.choices.find(choice => choice.id === requested) || state.choices[0];
    const kind = card.querySelector('.widget-kind');
    if (kind && chosen) kind.value = chosen.group || '脚本';
    const choices = kind ? state.choices.filter(choice => (choice.group || '脚本') === kind.value) : state.choices;
    const signature = JSON.stringify(choices);
    if (select.dataset.choices !== signature) {
        select.dataset.choices = signature;
        select.replaceChildren(...choices.map(choice => {
            const option = element('option',choice.label); option.value = choice.id; return option;
        }));
        if (!choices.length) select.append(element('option','暂无方案，请先创建'));
    }
    if (chosen) {
        select.value = chosen.id;
        selections.set(id,chosen.id);
        if (kind) groupSelections.set(id+'|'+kind.value,chosen.id);
    }
    const match = card.querySelector(".widget-match");
    if (match) {
        match.hidden = chosen?.match_label === undefined;
        const value = match.querySelector(".widget-match-value");
        value.textContent = value.title = chosen?.match_label ?? "";
    }
    const repeatLabel = card.querySelector('.widget-repeat-label');
    if (repeatLabel) {
        const repeat = repeatLabel.querySelector('input');
        const key = id+'|'+(chosen?.group ?? '');
        if (repeat.dataset.key !== key) {
            repeat.dataset.key = key;
            repeat.value = repetitions.get(key) ?? "1";
        }
        repeatLabel.hidden = !(state.repeat_choices || [state.repeat_choice]).includes(select.value);
    }
    const manage = card.querySelector('[data-action=manage]');
    if (manage) manage.title = manage.textContent = chosen?.manage_label || state.actions.find(control=>control.id==='manage')?.label || '打开模块页面';
}
function showLogView(view) {
    logView = view;
    const chat = view === 'chat';
    $('runtime-tab').setAttribute('aria-selected',String(!chat));
    $('chat-tab').setAttribute('aria-selected',String(chat));
    $('runtime-tab').tabIndex = chat ? -1 : 0;
    $('chat-tab').tabIndex = chat ? 0 : -1;
    $('log-source-label').hidden = chat;
    $('log-panel').setAttribute('aria-labelledby',chat?'chat-tab':'runtime-tab');
    renderLogs();
}
function renderDailyLogs() {
    const node = $("daily-events");
    if (!$("daily-dialog").open || hasLogSelection(node)) return;
    const runner = snapshots["automation.runner"];
    const messages = runner?.error ? ["任务状态读取失败：" + runner.error] : runner?.daily_logs || [];
    const signature = JSON.stringify(messages);
    if (node.dataset.last === signature) return;
    node.dataset.last = signature;
    replaceLogRows(node, (messages.length ? messages : ["暂无运行记录"]).map(message => element("li", message)));
}
function renderChatEntry(row) {
    const item = element("li");
    let body = item;
    const entry = /^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] \[(采集|历史) #(\d+)\] \[([^\]]+)\] ([\s\S]*)$/.exec(row.message);
    if (entry) {
        const [, timestamp, kind, number, channel, message] = entry;
        item.dataset.event = `${timestamp} ${kind} #${number}`;
        const meta = element("div", undefined, "chat-meta");
        const time = element("time", timestamp, "chat-time");
        time.dateTime = timestamp.replace(" ", "T");
        meta.append(time, element("span", channel, "chat-channel"));
        if (row.character) {
            const badge = element("span", row.character, "chat-character");
            badge.title = "采集角色";
            meta.append(badge);
        }
        const sequence = element("span", `${kind === "历史" ? "历史 " : ""}#${number}`, "chat-sequence");
        sequence.title = `${kind} #${number}`;
        meta.append(sequence);
        body = element("div", message, "chat-message");
        item.append(meta, body);
    } else {
        item.textContent = row.message;
    }
    if (/^#[0-9a-f]{8}$/i.test(row.foreground)) body.style.color = row.foreground;
    if (/^#[0-9a-f]{8}$/i.test(row.background)) body.style.backgroundColor = row.background;
    return item;
}
const completedTradeTrip = /^跑商完成 \d+ 趟（已确认卖出）$/;

function tradeLogTone(message) {
    const step = /^(?:跑商|海豹皮革) · (.*)$/.exec(message)?.[1];
    const batch = /^跑商已完成 (\d+)\/(\d+) 轮。/.exec(message);
    if ((batch && batch[1] !== batch[2])
            || /^(?:未确认跑商对话|跑商倒计时无法确认|跑商门口站位不符|跑商窗口已变化|未确认存币回执|存币前持有|已确认存币，但未核对回执关闭|达标后未确认货舱已清空)/.test(message)
            || (step && /核对货舱后重新报价$|^(?:未确认|超时|失败)/.test(step))) return "runtime-warn";
    if (batch || completedTradeTrip.test(message) || message.startsWith("金币已达到 99999，跑商结束")
            || (step && /^(?:已完成第 \d+\/\d+ 轮。|净利润达标，已售清|已退出副本)/.test(step))) return "runtime-settled";
    if (step?.startsWith("已确认卖出")) return "runtime-hit";
    if (message.startsWith("正在运行跑商：")
            || (step && /^(?:开始第 \d+\/\d+ 轮|已确认活动倒计时递减|已确认买入|地图 \d+ 飞往光门)/.test(step))) return "runtime-info";
    return step ? "runtime-neutral" : "";
}
function renderRuntimeEntry(message) {
    const chaos = renderChaosLog(message);
    if (chaos) return chaos;
    const item = element("li");
    const entry = runtimeLogEntry.exec(message);
    const tradeTone = entry && tradeLogTone(entry[2]);
    if (tradeTone) {
        item.classList.add("trade-log");
        const settled = tradeTone === "runtime-settled";
        if (settled) item.classList.add("runtime-result", "trade-settlement");
        item.append(element("span", entry[1], "runtime-neutral"),
            element(tradeTone === "runtime-neutral" ? "span" : "mark", entry[2], settled ? "runtime-hit" : tradeTone));
        return item;
    }
    const lines = message.split("\n");
    for (const [index, line] of lines.entries()) {
        if (index) item.append("\n");
        const header = index === 0 && /^(.*?\|规则：)(.*?)(?:\|(达标|不达标|无法判断))?(\|(?:来源：内存|最低OCR分数：[^|]+))$/.exec(line);
        if (header) {
            const [, prefix, rules, status, source] = header;
            item.classList.add("runtime-result");
            item.append(prefix);
            const hit = (!status || status === "达标") && /【命中：((?:[^】]|】】)*)】/.exec(rules);
            if (hit) {
                item.append(rules.slice(0, hit.index), element("mark", hit[1].replaceAll("】】", "】"), "runtime-hit"),
                    rules.slice(hit.index + hit[0].length));
            } else {
                item.append(rules);
            }
            if (status) item.append("|", element("mark", status, status === "达标" ? "runtime-hit" : "runtime-warn"));
            item.append(source);
            continue;
        }
        const trait = /^\d+\. .*\[(?:内存|OCR \d+\.\d+)\] \| (.*)$/.exec(line)?.[1] ?? "";
        const progress = /^(匹配组「.*」：|命中：)(\d+)\s*[\/；]\s*(?:要求：)?(\d+)$/.exec(line);
        if (/^(?:已匹配(?:$|[「（])|命中文字规则$)/.test(trait)
                || (progress && Number(progress[3]) > 0 && Number(progress[2]) >= Number(progress[3]))
                || /^(?:处理：停止洗属性|\[[^\]]+\] 属性达标，方块库存)/.test(line)) {
            item.append(element("mark", line, "runtime-hit"));
        } else if (trait.startsWith("候选匹配，未计入名额")
                || /^(?:处理：等待重新识别|原因：|模块读取失败：|\[[^\]]+\] (?:已到本批停止库存|内存词条无法按所选规则判断))/.test(line)) {
            item.append(element("mark", line, "runtime-warn"));
        } else if (progress) {
            item.append(progress[1], element("mark", line.slice(progress[1].length),
                Number(progress[2]) > 0 ? "runtime-warn" : "runtime-count"));
        } else if (/^处理：继续洗属性/.test(line)) {
            const action = "处理：继续洗属性";
            item.append(element("mark", action, "runtime-info"), line.slice(action.length));
        } else if (/^\[[^\]]+\] (?:恢复洗怪怪：|已恢复洗怪怪，)/.test(line)) {
            item.append(element("mark", line, "runtime-info"));
        } else if (/^\[[^\]]+\] 自动化已停止/.test(line)) {
            item.append(element("mark", line, "runtime-stop"));
        } else if (/^\[[^\]]+\] 后台洗怪怪，方块库存/.test(line)) {
            item.append(element("span", line, "runtime-neutral"));
        } else {
            item.append(line);
        }
    }
    return item;
}
function groupTradeTrips(rows, messages) {
    const texts = messages.map(({message}) => runtimeLogEntry.exec(message)?.[2] ?? "");
    let purchase = null;
    for (const [index, text] of texts.entries()) {
        const order = /^跑商 · 已确认(买入|卖出)(?:\s+(\d+) 个(.+?)|(.+?) (\d+) 件)，单价 /.exec(text);
        if (order) {
            const [, side, count, item, namedItem, namedCount] = order;
            const product = item ?? namedItem, quantity = Number(count ?? namedCount);
            if (side === "买入") {
                purchase = {index, product, quantity};
                continue;
            }
            if (purchase?.product === product && purchase.quantity === quantity) {
                const last = completedTradeTrip.test(texts[index + 1] ?? "") ? index + 1 : index;
                for (const row of rows.slice(purchase.index, last + 1)) row.classList.add("trade-trip");
                rows[purchase.index].classList.add("trade-trip-start");
                rows[last].classList.add("trade-trip-end");
            }
            purchase = null;
        } else if (!/^(?:跑商|海豹皮革) · /.test(text) || /^(?:跑商 · (?:开始第|已完成第)|海豹皮革 · (?:净利润达标|已退出副本))/.test(text)) {
            purchase = null;
        }
    }
}
function renderLogs() {
    renderDailyLogs();
    $("chat-controls").hidden = logView !== 'chat';
    const chat = snapshots["chat.messages"];
    const filter = $("chat-channel"), selected = filter.value;
    const channels = (chat?.channels || []).slice();
    if (selected && !channels.some(channel => String(channel.id) === selected)) {
        channels.push({id:selected, label:"类型 " + selected + "（暂无记录）"});
    }
    const optionsSignature = JSON.stringify(channels);
    if (filter.dataset.options !== optionsSignature) {
        filter.dataset.options = optionsSignature;
        const all = element("option", "全部"); all.value = "";
        filter.replaceChildren(all, ...channels.map(channel => {
            const option = element("option", channel.label); option.value = String(channel.id); return option;
        }));
        filter.value = selected;
    }
    setStatus($("chat-status"), (chat?.message || "聊天读取未启动") + (chat?.count ? " · 已读取 " + chat.count + " 条" : ""));
    const node = $("home-events");
    if (hasLogSelection(node)) return;
    const isChat = logView === 'chat';
    const source = isChat ? 'chat.messages' : $("log-source").value;
    const state = snapshots[source];
    const messages = state?.error ? [{message:"模块读取失败：" + state.error}] :
        isChat ? (state?.entries || []).filter(row => !selected || String(row.channel) === selected) : (state?.logs || []).map(message => ({message}));
    node.classList.toggle("game-chat", isChat);
    const scope = JSON.stringify([source, isChat ? selected : ""]);
    const changedSource = node.dataset.scope !== scope;
    const signature = JSON.stringify(messages);
    if (!changedSource && node.dataset.last === signature) return;
    node.dataset.scope = scope;
    node.dataset.last = signature;
    const visible = messages.length ? messages : [{message:isChat && selected ? "暂无该类型记录" : "暂无运行记录"}];
    const rows = visible.map(row => isChat ? renderChatEntry(row) : renderRuntimeEntry(row.message));
    if (source === "automation.runner") groupTradeTrips(rows, visible);
    if (source === "automation.runner" || source === "automation.party") {
        groupPartyRounds(rows, visible.map(row => row.message));
    }
    replaceLogRows(node, rows, changedSource);
}
async function refreshHome() {
    if (widgetWindow) {
        const data = await api("widget_window_status", widgetWindow,
            widgetWindow === "logs" && logView === "runtime" ? $("log-source").value : null);
        if (data.version !== 1) throw new Error("不支持的组件协议版本");
        snapshots = data.widgets;
        if (widgetWindow === "logs") {
            snapshots["chat.messages"] = data.chat;
            renderLogs();
        } else {
            updateCard(widgetWindow, snapshots[widgetWindow]);
        }
        enable();
        return;
    }
    const clicker = await api("clicker_status");
    $("clicker-enabled").checked = clicker.enabled;
    setStatus($("clicker-state"), clicker.active ? "正在连点：左键 100 次/秒" : clicker.message);
    const data = await api("widget_status");
    if (data.version !== 1) throw new Error("不支持的组件协议版本");
    game = data.game || {};
    const gameStatus = $("game-status");
    const gameMessage = game.ending ? "正在结束游戏…" : game.message || "";
    setStatus(gameStatus, gameMessage);
    gameStatus.hidden = !gameMessage;
    snapshots = data.widgets;
    snapshots["chat.messages"] = data.chat || {active:false, logs:[]};
    for (const id of cards.keys()) updateCard(id, snapshots[id]);
    applyVisibility();
    const active = catalog.filter(item => snapshots[item.type]?.active).map(item => item.title);
    if (snapshots["chat.messages"].active) active.push("游戏聊天");
    if (clicker.active) active.push("鼠标连点");
    const failed = catalog.filter(item => snapshots[item.type]?.error).map(item => item.title);
    setStatus($("running-summary"), (active.length ? "运行中：" + active.join("、") : failed.length ? "运行状态待确认" : "当前无运行任务") +
        (failed.length ? "；读取失败：" + failed.join("、") : ""));
    renderLogs(); enable();
}
function setEditing(value) {
    editing = value; $("layout-editor").hidden = !value;
    $("edit-home").textContent = value ? "收起编辑" : "编辑首页";
    $("edit-home").setAttribute("aria-expanded", String(value)); renderLayout();
}
function expandLogs(expanded) {
    const logs = $("home-events");
    const follow = atLogBottom(logs);
    document.body.classList.toggle("logs-expanded", expanded);
    $("expand-logs").setAttribute("aria-expanded", String(expanded));
    $("expand-logs").textContent = expanded ? "还原日志" : "放大日志";
    if (follow) logs.scrollTop = logs.scrollHeight;
}
async function initDashboard() {
    if (widgetWindow) {
        document.body.classList.add("widget-window", widgetWindow === "logs" ? "logs-window" : "card-window");
        document.body.append($("notice"));
        const pin = $("widget-window-pin");
        pin.onclick = action(async () => {
            const next = pin.getAttribute("aria-pressed") !== "true";
            const onTop = await api("set_widget_window_on_top", widgetWindow, next);
            pin.setAttribute("aria-pressed", String(onTop));
            pin.title = onTop ? "取消置顶" : "置顶";
        }, enable);
        if (widgetWindow === "logs") {
            bindLogs();
            showLogView(windowOptions.get("view") === "chat" ? "chat" : "runtime");
        }
        await loadHome();
        const heading = widgetWindow === "logs" ? $("open-logs-window").parentElement :
            cards.get(widgetWindow).querySelector(".widget-heading");
        heading.append(pin);
        pin.hidden = false;
        await pollHome();
        return;
    }
    const menu = $('header-more');
    function placeMenu() {
        const bounds = document.querySelector('.app-header').getBoundingClientRect();
        menu.style.setProperty('--menu-top',bounds.bottom+'px');
        menu.style.right = Math.max(12,innerWidth-bounds.right+12)+'px';
    }
    menu.addEventListener('beforetoggle', event => {if (event.newState==='open') placeMenu();});
    menu.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (button && !button.disabled) menu.hidePopover();
    });
    window.addEventListener('resize', () => {if (menu.matches(':popover-open')) placeMenu();});
    const act = handler => action(handler, enable);
    $("start-game").onclick = act(async () => {await api("start_game"); await refreshHome();});
    $("end-game").onclick = act(async () => {
        if (!confirm("结束游戏将停止守护并强制关闭游戏进程。确定结束？")) return;
        await api("end_game");
        await refreshHome();
    });
    $("clicker-enabled").onchange = act(async () => {
        await api("clicker_configure", $("clicker-enabled").checked);
        await refreshHome();
    });
    for (const [id, method] of [["open-attributes","open_attributes"], ["open-actions","open_actions"], ["open-trade","open_trade"], ["open-party","open_party"], ["open-chaos","open_chaos"], ["open-mystery-shop","open_mystery_shop"], ["open-familiar","open_familiar"], ["open-boss-drops","open_boss_drops"], ["stop-all","stop_all"]]) {
        $(id).onclick = act(async () => {await api(method); await refreshHome();});
    }
    $("open-memory").onclick = () => $("memory-dialog").showModal();
    $("close-memory").onclick = () => $("memory-dialog").close();
    $("open-app-log").onclick = act(() => api("open_app_log"));
    const daily = $("daily-dialog");
    const heartDemons = $("heart-demons-choices");
    const heartDemonsNotice = $("heart-demons-notice");
    let heartDemonsConfig = null;
    function enableHeartDemons() {
        heartDemons.disabled = busy || !heartDemonsConfig;
        $("save-heart-demons").disabled = heartDemons.disabled;
        enable();
    }
    const loadHeartDemons = action(async () => {
        heartDemonsNotice.textContent = "正在读取选择…";
        heartDemonsConfig = await api("heart_demons_config");
        const {choices, document: settings} = heartDemonsConfig;
        heartDemons.replaceChildren(...choices.map(([number, name]) => {
            const input = element("input");
            input.type = "checkbox";
            input.value = number;
            input.checked = settings.selected.includes(number);
            const label = element("label");
            label.append(input, name);
            return label;
        }));
        heartDemonsNotice.textContent = "";
    }, enableHeartDemons, () => heartDemonsNotice);
    async function saveHeartDemons() {
        const selected = Array.from(heartDemons.querySelectorAll("input:checked"), input => Number(input.value));
        heartDemonsConfig = await api("save_heart_demons", selected, heartDemonsConfig.revision);
    }
    heartDemons.onchange = enable;
    $("save-heart-demons").onclick = action(async () => {
        await saveHeartDemons();
        heartDemonsNotice.textContent = "选择已保存";
    }, enableHeartDemons, () => heartDemonsNotice);
    $("start-heart-demons").onclick = action(async () => {
        await saveHeartDemons();
        await api("start_heart_demons");
        await refreshHome();
    }, enableHeartDemons, () => heartDemonsNotice);
    function fitDaily() {
        const width = Math.min(480, document.body.clientWidth - 32);
        daily.style.width = width + "px";
        daily.style.marginInlineStart = (document.body.clientWidth - width) / 2 + "px";
    }
    $("open-daily").onclick = () => {
        heartDemonsConfig = null;
        heartDemons.replaceChildren();
        fitDaily();
        daily.showModal();
        renderDailyLogs();
        loadHeartDemons();
    };
    $("close-daily").onclick = () => daily.close();
    $("stop-daily").onclick = act(async () => {await api("stop_automation"); await refreshHome();});
    window.addEventListener("resize", () => {if (daily.open) fitDaily();});
    for (const [button, method, notice] of [
        ["start-daily-ring", "start_daily_ring", "daily-notice"],
        ["start-arcane-park", "start_arcane_park", "arcane-park-notice"],
        ["start-extreme-park-ticket", "start_extreme_park_ticket", "extreme-park-ticket-notice"],
        ["start-extreme-park", "start_extreme_park", "extreme-park-notice"],
        ["locate-extreme-park-boss", "locate_extreme_park_boss", "extreme-park-notice"],
    ]) {
        $(button).onclick = action(async () => {
            await api(method);
            await refreshHome();
        }, enable, () => $(notice));
    }
    $("edit-home").onclick = () => {
        if (!layout) return;
        expandLogs(false);
        setEditing(!editing);
    };
    $("expand-logs").onclick = () => expandLogs(!document.body.classList.contains("logs-expanded"));
    $("open-logs-window").onclick = act(() => api("open_widget_window", "logs",
        dimensions(document.querySelector(".home-logs")), null, logView, $("log-source").value));
    $("save-layout").onclick = act(async () => {
        layout = await api("save_widget_layout", layout.document, layout.revision);
        setEditing(false); $("notice").textContent = "首页布局已保存";
    });
    $("reload-layout").onclick = act(loadHome);
    $("reset-layout").onclick = () => {
        layout.document.widgets = catalog.map(item => ({type:item.type, size:item.default_size})); renderLayout();
    };
    bindLogs();
    await loadHome();
    await pollHome();
}
function bindLogs() {
    for (const [id, method] of [["chat-start","start_chat"], ["chat-stop","stop_chat"], ["chat-clear","clear_chat"], ["chat-folder","chat_open_folder"]]) {
        $(id).onclick = action(async () => {await api(method); await refreshHome();}, enable);
    }
    $("log-source").onchange = renderLogs;
    $('runtime-tab').onclick = () => showLogView('runtime');
    $('chat-tab').onclick = () => showLogView('chat');
    for (const id of ['runtime-tab','chat-tab']) $(id).onkeydown = event => {
        if (['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) {
            event.preventDefault();
            const view = event.key === 'Home' ? 'runtime' : event.key === 'End' ? 'chat' : logView === 'chat' ? 'runtime' : 'chat';
            showLogView(view); $(view==='chat'?'chat-tab':'runtime-tab').focus();
        }
    };
    $("chat-channel").onchange = renderLogs;
    document.addEventListener("selectionchange", renderLogs);
}
async function pollHome() {
    try {await refreshHome();}
    catch (error) {setStatus($("notice"), error.message);}
    finally {setTimeout(pollHome, 1000);}
}
window.addEventListener("pywebviewready", () => initDashboard().catch(error => {
    $("notice").textContent = error.message;
}), {once:true});
