"use strict";

const characterBossGroups = [
    ["簡單組", ["女王★簡單", "小丑★簡單", "半半★簡單", "貝倫★簡單"]],
    ["暴君～維爾的低保的證明", ["暴君★普通", "斯烏★普通", "戴米安★普通", "路西德★普通",
        "虛空之眼★普通", "敦凱爾★普通", "覺醒希拉★普通", "威爾★普通"]],
    ["普通老黑～極限大眼的低保的證明", ["黑魔法師★普通", "綠水靈王★普通", "塞倫★普通", "卡洛斯★普通",
        "斯烏★極限", "戴米安★極限", "路西德★極限", "虛空之眼★極限"]],
    ["極限隊長～瑪麗的低保的證明", ["敦凱爾★極限", "真-希拉★極限", "威爾★極限", "黑魔法師★極限",
        "天使綠水靈★極限", "賽倫★極限", "卡洛斯★極限", "瑪麗蒂亞★極限"]],
    ["極限瑪麗～究極人馬的低保的證明", ["卡琳★極限", "敵對者★極限", "林波★極限", "巴德利斯★極限",
        "馬裡蒂亞★究極", "卡琳★究極", "敵對者★究極", "林波★究極", "巴德利斯★究極"]],
    ["歐啦啦組", ["歐啦啦★極限", "歐啦啦★究極"]],
    ["元素巨龙组", ["元帥巨龍(傑德元帥)", "元帥巨龍(阿朱爾元帥)", "元帥巨龍(史嘉雷元帥)"]],
];

function mountCharacterOverview(root, date, refresh, detail = false) {
    const make = (tag, text, className) => {
        const node = document.createElement(tag);
        if (text !== undefined) node.textContent = text;
        if (className) node.className = className;
        return node;
    };
    const heading = detail ? "h2" : "h3";
    root.classList.add("character-view");
    root.classList.add(detail ? "character-view-detail" : "character-view-summary");
    root.innerHTML = `
        <section class="character-profile" aria-label="当前角色">
            <div class="character-identity"><strong></strong><span class="character-level"></span></div>
            <dl class="character-location">
                <div><dt>地图</dt><dd data-profile="map"></dd></div>
                <div><dt>坐标</dt><dd data-profile="position"></dd></div>
            </dl>
            <p class="character-status" role="status"></p>
        </section>
        <div class="character-columns">
            <section class="character-section character-handbook">
                <div class="character-section-heading">
                    <${heading}>${detail ? "日常备忘" : "日常"}</${heading}>
                    ${detail ? '<span class="character-progress"></span>' : ''}
                    <button type="button" data-action="refresh">同步</button>
                </div>
                <p class="character-status" data-handbook-status role="status"></p>
                <div data-character-panel="handbook"></div>
            </section>
            <section class="character-section character-trade">
                <div class="character-section-heading"><${heading}>今日跑商</${heading}></div>
                <div data-character-panel="trade"></div>
            </section>
            <section class="character-section character-bosses">
                <div class="character-section-heading">
                    <${heading}>今日 Boss</${heading}><span class="character-boss-total"></span>
                    ${detail ? '<span id="boss-sync-status" class="character-boss-sync-status" role="status"></span><button type="button" data-action="sync_boss" title="从当天聊天日志重新计算 Boss 记录">同步日志</button>' : ''}
                </div>
                <div data-character-panel="bosses"></div>
            </section>
        </div>`;
    const select = selector => root.querySelector(selector);
    const profileStatus = select(".character-profile .character-status");
    if (!detail) select(".character-identity").append(profileStatus);
    let activeBoss = "", bossScope = "", currentBosses = [];
    if (detail) {
        const brief = make("div", undefined, "character-brief");
        brief.tabIndex = 0;
        brief.setAttribute("role", "region");
        brief.setAttribute("aria-label", "日常备忘和今日跑商");
        brief.append(select(".character-handbook"), select(".character-trade"));
        select(".character-columns").prepend(brief);
        select(".character-bosses").insertAdjacentHTML("beforeend", `
            <div class="character-boss-workspace" hidden>
                <div class="character-boss-roster" role="group" aria-label="今日击杀名单"
                    data-character-panel="boss-roster"></div>
                <section class="character-boss-reward" aria-label="关键道具与 Boss 奖励">
                    <h3></h3>
                    <div class="character-key-totals" aria-label="各等级关键道具件数"></div>
                    <div class="character-boss-scroll" tabindex="0" role="region" aria-label="奖励明细"
                        data-character-panel="boss-rewards"></div>
                </section>
            </div>`);
    }
    const refreshButton = select("[data-action=refresh]");
    refreshButton.disabled = true;
    refreshButton.onclick = refresh;
    const signatures = new Map();
    const number = value => value.toLocaleString("zh-CN");
    function text(node, value) {
        if (node.textContent !== value) node.textContent = value;
    }
    function updatePanel(key, value, render) {
        const signature = JSON.stringify(value);
        if (signatures.get(key) === signature) return;
        signatures.set(key, signature);
        render(select(`[data-character-panel="${key}"]`));
    }
    function metric(value, unit, caption) {
        const block = make("div", undefined, "character-metric");
        const total = make("div", undefined, "character-metric-total");
        total.append(make("strong", value), make("span", unit));
        block.append(total);
        if (caption) block.append(note(caption));
        return block;
    }
    function table(headings, rows, label) {
        const result = make("table", undefined, "character-table");
        result.setAttribute("aria-label", label);
        const head = result.createTHead().insertRow();
        for (const label of headings) {
            const cell = make("th", label);
            cell.scope = "col";
            head.append(cell);
        }
        const body = result.createTBody();
        for (const values of rows) {
            const row = body.insertRow();
            for (const value of values) {
                const cell = row.insertCell();
                if (value instanceof Node) cell.append(value);
                else cell.textContent = value;
            }
        }
        return result;
    }
    function itemRows(items) {
        return Object.entries(items).map(([name, quantity]) => [name, number(quantity)]);
    }
    function note(content) {
        return make("p", content, "character-note");
    }
    function showBoss(boss) {
        const name = boss?.name || "";
        const changed = name !== activeBoss;
        activeBoss = name;
        const title = name || "今日关键道具汇总";
        text(select(".character-boss-reward h3"), title);
        for (const button of select(".character-boss-roster").querySelectorAll("button")) {
            const selected = button.dataset.boss === name;
            button.setAttribute("aria-pressed", String(selected));
            button.tabIndex = selected ? 0 : -1;
        }
        let keyItems = boss?.key_items || {};
        if (!boss) {
            const totals = new Map();
            for (const row of currentBosses) {
                for (const [item, quantity] of Object.entries(row.key_items || {})) {
                    totals.set(item, (totals.get(item) || 0) + quantity);
                }
            }
            keyItems = Object.fromEntries(totals);
        }
        updatePanel("boss-rewards", [bossScope, name, boss?.items, keyItems], scroll => {
            const offset = changed ? 0 : scroll.scrollTop;
            const order = [...dropGrades, ""];
            const graded = Object.entries(keyItems).map(([name, quantity]) => [name, quantity, dropGrade(name)]);
            graded.sort((a, b) => order.indexOf(a[2]) - order.indexOf(b[2]));
            const other = Object.entries(boss?.items || {}).flatMap(([name, quantity]) => {
                const remaining = quantity - (Object.hasOwn(keyItems, name) ? keyItems[name] : 0);
                return remaining > 0 ? [[name, number(remaining)]] : [];
            });
            const totals = select(".character-key-totals");
            totals.replaceChildren();
            if (!boss) {
                const counts = new Map();
                for (const [, quantity, grade] of graded) counts.set(grade, (counts.get(grade) || 0) + quantity);
                for (const grade of order) {
                    if (!counts.has(grade)) continue;
                    const badge = dropGradeBadge(grade);
                    badge.append(" " + number(counts.get(grade)) + " 件");
                    totals.append(badge);
                }
            }
            scroll.replaceChildren();
            if (graded.length) {
                const rows = graded.map(([name, quantity, grade]) => [name, dropGradeBadge(grade), number(quantity)]);
                scroll.append(table(["关键道具", "分类", "数量"], rows, title));
            }
            if (other.length) scroll.append(table([graded.length ? "其他奖励" : "奖励道具", "数量"], other, title + " 奖励"));
            if (!graded.length && !other.length) {
                scroll.append(note(boss ? "暂无已确认收益" : "今天暂无关键道具"));
            }
            scroll.scrollTop = offset;
        });
    }
    function updateBossDetails(name, day, trade, bosses) {
        const scope = JSON.stringify([name, day]);
        const changedScope = scope !== bossScope;
        if (changedScope) {
            activeBoss = "";
            bossScope = scope;
        }
        currentBosses = bosses;
        select(".character-boss-workspace").hidden = !bosses.length;
        updatePanel("bosses", [Boolean(trade), Boolean(bosses.length)], node => {
            node.replaceChildren();
            if (!bosses.length) node.append(note(trade ? "今日暂无已确认击杀" : "等待确认当前角色"));
        });
        if (!bosses.length) return;
        const byName = new Map();
        for (const boss of bosses) {
            const key = boss.name.replace(/^黛米安(?=★)/, "戴米安").replace(/^[歐欧][啦拉]{2}(?=★)/, "歐啦啦");
            if (!byName.has(key)) byName.set(key, []);
            byName.get(key).push(boss);
        }
        const groups = characterBossGroups.map(([title, names]) => [title, names.flatMap(name => {
            const members = byName.get(name) || [];
            byName.delete(name);
            return members;
        })]);
        groups.push(["其他 Boss", [...byName.values()].flat().sort((a, b) => a.name.localeCompare(b.name, "zh-Hant"))]);
        updatePanel("boss-roster", [scope, groups.map(([, members]) => members.map(boss => [boss.name, boss.kills]))], roster => {
            const focused = changedScope ? undefined : document.activeElement?.dataset.boss;
            const offset = changedScope ? 0 : roster.scrollTop;
            roster.replaceChildren();
            const buttons = [];
            function appendButton(parent, boss) {
                const button = make("button", undefined, boss ? "character-boss-choice" : "character-boss-choice character-boss-summary");
                button.type = "button";
                button.dataset.boss = boss?.name || "";
                button.append(make("span", boss?.name || "全部关键道具"));
                if (boss) button.append(make("strong", `${boss.kills} 次`));
                button.onclick = () => showBoss(currentBosses.find(row => row.name === button.dataset.boss));
                const index = buttons.length;
                buttons.push(button);
                button.onkeydown = event => {
                    const next = {
                        ArrowUp:buttons[index - 1], ArrowDown:buttons[index + 1],
                        Home:buttons[0], End:buttons.at(-1)
                    }[event.key];
                    if (!next) return;
                    event.preventDefault();
                    next.click();
                    next.focus();
                };
                parent.append(button);
            }
            appendButton(roster, null);
            for (const [title, members] of groups) {
                if (!members.length) continue;
                const group = make("div", undefined, "character-boss-group");
                group.setAttribute("role", "group");
                group.setAttribute("aria-label", title);
                group.append(make("h4", title, "character-boss-group-title"));
                for (const boss of members) appendButton(group, boss);
                roster.append(group);
            }
            buttons.find(button => button.dataset.boss === focused)?.focus({preventScroll:true});
            roster.scrollTop = offset;
        });
        showBoss(bosses.find(boss => boss.name === activeBoss));
    }
    function update(state) {
        const overview = state?.overview;
        const columns = select(".character-columns");
        columns.hidden = !overview;
        const [name, level, position, map] = (state?.metrics ?? []).map(metric => metric.value);
        text(select(".character-identity strong"), name ?? "未确认");
        text(select(".character-level"), typeof level === "number" ? "Lv. " + level : "等级未确认");
        const mapLabel = select('[data-profile="map"]');
        text(mapLabel, String(map ?? "未确认"));
        mapLabel.title = mapLabel.textContent;
        text(select('[data-profile="position"]'), position ?? "未确认");
        text(profileStatus, state?.error ? "角色概览读取失败：" + state.error : state?.message || "");
        profileStatus.title = profileStatus.textContent;
        text(date, overview?.day || "");
        if (date instanceof HTMLTimeElement) date.dateTime = overview?.day || "";
        if (!overview) return;
        const {handbook, trade, bosses, key_drops = 0} = overview;
        const handbookStatus = select("[data-handbook-status]");
        text(handbookStatus, detail ? handbook.message : "");
        const progressPattern = /^(?:今日)?日常[進进]度\s*[:：]\s*(\d+)\s*\/\s*(\d+)$/m;
        updatePanel("handbook", detail ? handbook.text : [handbook.text, handbook.message], node => {
            const total = progressPattern.exec(handbook.text);
            const progress = total ? `${total[1]} / ${total[2]}` : "";
            if (!detail) {
                const status = handbook.message;
                const caption = status.startsWith("同步失败") ? "同步失败" : status.startsWith("正在同步") ? "同步中"
                    : progress ? "" : "待同步";
                const summary = metric(progress || "—", progress ? "已完成" : "", caption);
                summary.title = status;
                node.replaceChildren(summary);
                return;
            }
            text(select(".character-progress"), progress ? progress + " 已完成" : "");
            const tasks = [], notes = [];
            for (const line of handbook.text.split("\n").filter(Boolean)) {
                if (progressPattern.test(line)) continue;
                const task = /^(.+?)\s+(未完成|已完成)(?:\s*\(\s*(\d+\s*\/\s*\d+)\s*\))?$/.exec(line);
                if (task) tasks.push([task[1], task[2], task[3] || "—"]);
                else notes.push(line);
            }
            node.replaceChildren();
            if (tasks.length) node.append(table(["日常", "状态", "进度"], tasks, "全部日常任务"));
            for (const line of notes) node.append(note(line));
        });
        updatePanel("trade", trade, node => {
            if (!detail) {
                const gifts = trade ? Object.values(trade.gifts).reduce((sum, count) => sum + count, trade.unknown_gifts) : 0;
                node.replaceChildren(trade ? metric(number(trade.tokens), "代币", `${number(trade.trips)} 趟 · 礼物 ${number(gifts)} 份`)
                    : metric("—", "代币", ""));
                return;
            }
            node.replaceChildren();
            if (!trade?.trips) {
                node.append(note(trade ? "今日暂无跑商结算记录" : "等待确认当前角色"));
                return;
            }
            const total = make("div", undefined, "character-revenue");
            total.append(make("strong", number(trade.tokens)), make("span", `代币 · ${trade.trips} 趟`));
            node.append(total);
            const rows = itemRows(trade.gifts);
            if (rows.length) node.append(table(["神秘礼物", "数量"], rows, "跑商神秘礼物"));
            if (trade.unknown_gifts) node.append(note(`另有 ${trade.unknown_gifts} 次获奖公告，未匹配到礼物名称`));
            if (!rows.length && !trade.unknown_gifts) node.append(note("暂无神秘礼物记录"));
        });
        const kills = bosses.reduce((sum, boss) => sum + boss.kills, 0);
        if (detail) {
            text(select(".character-boss-total"), kills ? `共 ${number(kills)} 次` : "");
            updateBossDetails(name, overview.day, trade, bosses);
            return;
        }
        updatePanel("bosses", [Boolean(trade), kills, key_drops], node => {
            const summary = trade ? metric(number(kills), "次击杀", `关键掉落 ${number(key_drops)} 件`)
                : metric("—", "次击杀", "");
            summary.title = "统计当前角色实际领取的随机池奖励及同组公告确认的掉落";
            node.replaceChildren(summary);
        });
    }
    return {update, refresh:refreshButton, syncBoss:select("[data-action=sync_boss]")};
}
