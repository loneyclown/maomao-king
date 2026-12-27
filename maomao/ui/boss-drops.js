"use strict";

let dropsBusy = false;
let dropRecords = [];
const dropDate = new Intl.DateTimeFormat("sv-SE", {timeZone:"Asia/Shanghai", year:"numeric", month:"2-digit", day:"2-digit"});
function dropTime(value) {
    return value.replace("T", " ").slice(0, 19);
}
function renderDayLuck(records) {
    const day = $("drops-luck-date").value;
    const result = $("drops-day-luck");
    const items = $("drops-luck-items");
    items.replaceChildren();
    if (!day) {
        result.textContent = "请选择一天";
        return;
    }
    const players = new Map();
    for (const row of records) {
        if (row.date !== day) continue;
        const grade = dropGrades.indexOf(dropGrade(row.item_name));
        if (grade < 0) continue;
        if (!players.has(row.player)) players.set(row.player, {counts:[0, 0, 0, 0], drops:[[], []]});
        const player = players.get(row.player);
        player.counts[grade] += 1;
        if (grade < player.drops.length) player.drops[grade].push(row);
    }
    function compareCounts(a, b) {
        for (const [index, count] of a.entries()) {
            if (count !== b[index]) return count - b[index];
        }
        return 0;
    }
    let winners = [], best = [0, 0, 0, 0];
    for (const [player, {counts}] of players) {
        const order = compareCounts(counts, best);
        if (order > 0) {
            winners = [player];
            best = counts;
        } else if (order === 0) {
            winners.push(player);
        }
    }
    const summary = best.flatMap((count, index) => count ? [`${dropGrades[index]} 级 ${count} 次`] : []).join(" · ");
    winners.sort((a,b) => a.localeCompare(b, "zh-CN"));
    const label = winners.length ? `${winners.length > 1 ? "并列 · " : ""}${winners.join("、")}（${summary}）` :
        "当天暂无已分类掉落";
    if (result.textContent !== label) result.textContent = label;
    if (!winners.length) return;
    if (!best[0] && !best[1]) {
        items.textContent = "当天欧皇暂无 SS 或 S 级掉落";
        return;
    }
    for (const player of winners) {
        const entry = document.createElement("div");
        if (winners.length > 1) {
            const name = document.createElement("strong");
            name.textContent = player;
            entry.append(name);
        }
        for (const [index, rows] of players.get(player).drops.entries()) {
            const line = document.createElement("p");
            const grade = document.createElement("span");
            grade.className = "drop-grade";
            grade.dataset.grade = dropGrades[index];
            grade.textContent = `${dropGrades[index]} 级`;
            const names = dropGroups(rows, "item").map(item => `${item.label} ×${item.count}`).join("、");
            line.append(grade, names || "无掉落");
            entry.append(line);
        }
        items.append(entry);
    }
}
function dropGroups(records, dimension) {
    const groups = new Map();
    for (const row of records) {
        const grade = dropGrade(row.item_name);
        const key = dimension === "player" ? row.player : dimension === "date" ? row.date :
            dimension === "month" ? row.date.slice(0,7) : dimension === "grade" ? grade : String(row.item_id);
        const label = dimension === "item" ? `${row.item_name || "未解析"}（${row.item_id}）` :
            dimension === "grade" ? (grade ? grade+"级" : "未分类") : key;
        if (!groups.has(key)) groups.set(key, {key, label, count:0});
        const group = groups.get(key);
        group.count += 1;
        if (dimension === "item" && row.item_name) group.label = label;
    }
    return [...groups.values()].sort((a,b) => b.count-a.count || a.label.localeCompare(b.label,"zh-CN"));
}
function renderDropStats(records) {
    const grades = {SS:0, S:0, A:0, B:0, "":0};
    for (const row of records) {
        grades[dropGrade(row.item_name)] += 1;
    }
    $("drops-stats").replaceChildren(...[...dropGrades, ""].map(grade => {
        const span = document.createElement("span");
        span.className = "drop-grade";
        span.dataset.grade = grade;
        span.textContent = `${grade ? grade+"级" : "未分类"}：${grades[grade]}`;
        return span;
    }));
    const dimension = $("drops-dimension").value;
    const groups = dropGroups(records,dimension);
    $("drops-items-summary").textContent = `掉落统计（${groups.length} 组，共 ${records.length} 次）`;
    const colors = {SS:"#26834c",S:"#d7a50e",A:"#9140bc",B:"#2970c4","":"#83929e"};
    let angle = 0;
    const stops = [];
    $("drops-chart-legend").replaceChildren(...groups.map((group,index) => {
        const color = dimension === "grade" ? colors[group.key] : `hsl(${(index*137.508+205)%360} 58% 44%)`;
        const next = angle + group.count / records.length * 360;
        stops.push(`${color} ${angle}deg ${next}deg`);
        angle = next;
        const li = document.createElement("li");
        const dot = document.createElement("span");
        dot.className = "drops-chart-dot";
        dot.style.background = color;
        dot.setAttribute("aria-hidden","true");
        const label = document.createElement("span");
        label.textContent = group.label;
        const count = document.createElement("strong");
        count.textContent = `${group.count} 次 · ${(group.count/records.length*100).toFixed(1)}%`;
        li.append(dot,label,count);
        return li;
    }));
    $("drops-pie").style.background = stops.length ? `conic-gradient(${stops.join(",")})` : "#e8eef4";
    $("drops-pie").setAttribute("aria-label", groups.length ? groups.map(g => `${g.label} ${g.count}次`).join("；") : "暂无符合筛选的记录");
    $("drops-chart").hidden = records.length === 0;
    $("drops-stats-empty").hidden = records.length > 0;
}
function renderDrops(records) {
    dropRecords = records;
    renderDayLuck(records);
    const selected = $("drops-player").value;
    const players = [...new Set(records.map(row => row.player))].sort((a,b) => a.localeCompare(b, "zh-CN"));
    $("drops-player").replaceChildren(...["", ...players].map(player => {
        const option = document.createElement("option");
        option.value = player;
        option.textContent = player || "全部角色";
        return option;
    }));
    $("drops-player").value = players.includes(selected) ? selected : "";
    const selectedType = $("drops-type").value;
    const itemOptions = new Map();
    for (const row of records) {
        if (!itemOptions.has(row.item_id) || row.item_name) itemOptions.set(row.item_id,row.item_name || "未解析");
    }
    const itemGroup = $("drops-type-items");
    itemGroup.replaceChildren(...[...itemOptions].sort((a,b)=>a[1].localeCompare(b[1],"zh-CN")).map(([id,name]) => {
        const option = document.createElement("option");
        option.value = "item:"+id;
        option.textContent = `${name}（${id}）`;
        return option;
    }));
    $("drops-type").value = selectedType.startsWith("item:") && !itemOptions.has(Number(selectedType.slice(5))) ? "" : selectedType;
    const type = $("drops-type").value;
    const from = $("drops-from").value, to = $("drops-to").value;
    const invalid = from && to && from > to;
    $("drops-filter-notice").textContent = invalid ? "开始日期不能晚于结束日期" : "";
    const filtered = records.filter(row => !invalid &&
        (!$("drops-player").value || row.player === $("drops-player").value) &&
        (!from || row.date >= from) && (!to || row.date <= to) &&
        (!type || (type.startsWith("grade:") ? dropGrade(row.item_name) === type.slice(6) : String(row.item_id) === type.slice(5))));
    $("drops-total").textContent = `台账共 ${records.length} 条，当前显示 ${filtered.length} 条`;
    renderDropStats(filtered);
    $("drops-records").replaceChildren(...filtered.sort((a,b) => b.date.localeCompare(a.date)).map(row => {
        const tr = document.createElement("tr");
        const grade = dropGrade(row.item_name);
        for (const [index, value] of [row.date, row.player, row.boss, row.item_name || "未解析",
                                      grade ? `${grade}级` : "未分类", row.item_id, dropTime(row.captured_at)].entries()) {
            const td = document.createElement("td");
            if (index === 4 && grade) td.append(dropGradeBadge(grade));
            else td.textContent = value;
            tr.append(td);
        }
        return tr;
    }));
}
function pickDropPlayers(players) {
    const dialog = $("drops-roster");
    const list = $("drops-roster-list");
    const confirm = $("drops-roster-confirm");
    const boxes = players.map(player => {
        const label = document.createElement("label");
        const box = document.createElement("input");
        box.type = "checkbox";
        box.value = player;
        label.append(box, player);
        return box;
    });
    list.replaceChildren(...boxes.map(box => box.parentElement));
    confirm.disabled = true;
    list.onchange = () => {confirm.disabled = !boxes.some(box => box.checked);};
    return new Promise(resolve => {
        function finish(event, selected) {
            event.preventDefault();
            dialog.close();
            resolve(selected);
        }
        dialog.querySelector("form").onsubmit = event => finish(event, event.submitter?.value === "confirm" ?
            boxes.filter(box => box.checked).map(box => box.value) : []);
        dialog.oncancel = event => finish(event, []);
        dialog.showModal();
    });
}

window.addEventListener("pywebviewready", async () => {
    const luckDate = $("drops-luck-date");
    luckDate.value = dropDate.format();
    luckDate.onchange = () => renderDayLuck(dropRecords);
    for (const id of ["drops-player","drops-from","drops-to","drops-type","drops-dimension"]) {
        $(id).onchange = () => renderDrops(dropRecords);
    }
    $("drops-reset-filters").onclick = () => {
        for (const id of ["drops-player","drops-from","drops-to","drops-type"]) $(id).value = "";
        renderDrops(dropRecords);
    };
    const readButtons = [$("drops-read"), $("drops-read-all"), $("drops-read-selected")];
    async function capture(mode) {
        if (dropsBusy) return;
        dropsBusy = true;
        for (const button of readButtons) button.disabled = true;
        const notice = $("drops-notice");
        const batch = mode !== "single";
        notice.textContent = batch ? "正在打开排行榜，逐个读取可能需要几分钟…" :
            "正在读取掉落明细，请保持游戏列表打开…";
        notice.setAttribute("aria-busy", "true");
        let polling = batch;
        const timer = batch ? setInterval(async () => {
            const progress = await api("boss_drops_progress").catch(() => null);
            if (polling && progress) {
                notice.textContent = `已更新 ${progress.done}/${progress.total} 位玩家，正在读取「${progress.player}」…`;
            }
        }, 1000) : null;
        try {
            let result;
            if (mode === "selected") {
                const players = await pickDropPlayers(await api("boss_drops_ranked_roster"));
                if (!players.length) {
                    notice.textContent = "";
                    return;
                }
                notice.textContent = `正在读取所选的 ${players.length} 位角色…`;
                result = await api("boss_drops_capture_selected", players);
            } else {
                result = await api(batch ? "boss_drops_capture_all" : "boss_drops_capture");
            }
            renderDrops(result.records);
            const summary = `读取 ${result.read} 条，新增 ${result.added} 条，跳过已入账 ${result.read-result.added} 条。`;
            notice.textContent = batch ? `已更新 ${result.players} 位玩家。 ${summary}` :
                summary + (result.unnamed ? `其中 ${result.unnamed} 条物品名称暂未解析。` : "");
        } catch (error) {
            polling = false;
            notice.textContent = error.message;
            if (batch) {
                const saved = await api("boss_drops_load").catch(() => null);
                if (saved) renderDrops(saved.records);
            }
        }
        finally {
            polling = false;
            clearInterval(timer);
            dropsBusy = false;
            for (const button of readButtons) button.disabled = false;
            notice.setAttribute("aria-busy", "false");
        }
    }
    readButtons[0].onclick = () => capture("single");
    readButtons[1].onclick = () => capture("all");
    readButtons[2].onclick = () => capture("selected");
    try {renderDrops((await api("boss_drops_load")).records);}
    catch (error) {
        $("drops-notice").textContent = error.message;
        $("drops-day-luck").textContent = "暂时无法分析";
    }
}, {once: true});
