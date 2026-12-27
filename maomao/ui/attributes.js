"use strict";
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const copy = value => JSON.parse(JSON.stringify(value));
const uuid = () => crypto.randomUUID();
const option = (value, label, current) => `<option value="${esc(value)}" ${value === current ? "selected" : ""}>${esc(label)}</option>`;
let scriptsState, scriptDraft, scriptOriginal;
let state, templateId, templateOriginal, ruleDraft, ruleOriginal, scanRows;
let libraryType="";
const picker=new ScreenshotPicker();

function enable() {
    for (const button of document.querySelectorAll("button")) button.disabled = busy;
}
function notice() {
    const dialog = Array.from(document.querySelectorAll("dialog[open]")).at(-1);
    return dialog?.querySelector("[data-notice]") || $("notice");
}
const act = handler => action(handler, enable, notice);
function accept(loaded) {
    state = loaded;
    state.document.types ||= {general:"通用"};
    $("game-exe").value = state.document.game_exe;
    render();
}
function typeOf(item){return item.type_id||"general";}
function typeOptions(current){return Object.entries(state.document.types).map(([id,name])=>option(id,name,current)).join("");}
function familiarReference(item){
    if(!item.familiar)return "";
    const rows=item.familiar.options,first=rows[0];
    return `<details class="familiar-reference"><summary>怪怪等级${esc(item.familiar.grade_code)}参考</summary>
        <p>编号：${rows.map(row=>esc(row.id)).join("、")}</p><p>普通：${esc(first.normal)}</p><p>特殊：${esc(first.special)}</p>
        <p>客户端定义参考；服务器实际投放及概率未验证。</p></details>`;
}
async function commit(document) {
    document.game_exe = $("game-exe").value.trim();
    accept(await api("save", document, state.revision));
}
function render() {
    if(libraryType&&!state.document.types[libraryType])libraryType="";
    $("library-type").innerHTML=option("","全部类型",libraryType)+typeOptions(libraryType);
    const all = Object.entries(state.document.templates),entries=all.filter(([,item])=>!libraryType||typeOf(item)===libraryType);
    $("template-count").textContent = entries.length + " 条词条"+(libraryType?` · 全库 ${all.length} 条`:"");
    $("familiar-catalog-note").hidden=libraryType!=="familiar";
    $("template-list").innerHTML = entries.map(([id, item]) =>
        `<tr><td>${esc(item.name)}</td><td>${esc(state.document.types[typeOf(item)])}</td><td>${item.regex ? "正则" : "模板"}</td><td class="code">${esc(item.text)}${familiarReference(item)}</td>
        <td><div class="row"><button data-edit-template="${esc(id)}">编辑</button><button data-delete-template="${esc(id)}">删除</button></div></td></tr>`
    ).join("") || '<tr><td colspan="5">此类型还没有词条，可以手动新增或框选识别添加。</td></tr>';
    for (const button of document.querySelectorAll("[data-edit-template]"))
        button.onclick = () => editTemplate(button.dataset.editTemplate);
    for (const button of document.querySelectorAll("[data-delete-template]"))
        button.onclick = act(() => deleteTemplate(button.dataset.deleteTemplate));
    $("preset-list").innerHTML = state.document.presets.map(preset =>
        `<article class="scheme"><h2>${esc(preset.name)}</h2><p>${preset.kind === "template" ? preset.config.groups.length + " 个词条条件组" : preset.config.mode === "regex" ? "正则匹配" : "文字匹配"} · 最低 OCR 分数 ${esc(preset.min_confidence ?? .8)}</p>
        <div class="row"><button data-edit-rule="${esc(preset.id)}">编辑与测试</button><button data-delete-rule="${esc(preset.id)}">删除</button></div></article>`
    ).join("") || "<p>还没有匹配规则。</p>";
    for (const button of document.querySelectorAll("[data-edit-rule]"))
        button.onclick = () => editRule(button.dataset.editRule);
    for (const button of document.querySelectorAll("[data-delete-rule]"))
        button.onclick = act(() => deleteRule(button.dataset.deleteRule));
}
function editTemplate(id = null) {
    templateId = id;
    const template = state.document.templates[id] || {name:"", text:"", regex:false, variants:[]};
    $("template-title").textContent = id ? "编辑词条" : "新增词条";
    $("template-name").value = template.name;
    $("template-type").innerHTML=typeOptions(template.type_id||libraryType||"general");
    $("template-kind").value = template.regex ? "regex" : "template";
    $("template-text").value = template.text;
    $("template-variants").value = (template.variants || []).join("\n");
    $("template-reference").innerHTML=familiarReference(template);
    $("template-dialog").querySelector("[data-notice]").textContent = "";
    templateOriginal = JSON.stringify(templateForm());
    $("template-dialog").showModal();
}
function templateForm() {
    return {...copy(state.document.templates[templateId]||{}),type_id:$("template-type").value,
        name:$("template-name").value.trim(), text:$("template-text").value.trim(),
        regex:$("template-kind").value === "regex",
        variants:$("template-variants").value.split("\n").map(s => s.trim()).filter(Boolean)};
}
async function saveType(){
    const name=$("type-name").value.trim();
    if(!name)throw Error("请填写类型名称");
    if(Object.values(state.document.types).includes(name))throw Error("类型名称不能重复");
    const document=copy(state.document),id=uuid();document.types[id]=name;
    await commit(document);libraryType=id;render();$("type-dialog").close();
}
function closeTemplate() {
    if (JSON.stringify(templateForm()) !== templateOriginal && !confirm("放弃当前词条的未保存修改？")) return;
    $("template-dialog").close();
}
async function saveTemplate() {
    const item = templateForm();
    if (!item.name) throw Error("请填写词条名称");
    await api("fields", item.text, item.regex);
    const document = copy(state.document);
    document.templates[templateId || uuid()] = item;
    await commit(document);
    $("template-dialog").close();
}
async function deleteTemplate(id) {
    const used = state.document.presets.filter(preset => [
        ...(preset.kind === "template" ? preset.config.groups : []), ...(preset.premium_groups || [])
    ].some(group => group.conditions.some(condition => condition.template === id)));
    if (used.length) throw Error("该词条仍被规则引用：" + used.map(p => p.name).join("、"));
    if (!confirm("删除词条「" + state.document.templates[id].name + "」？")) return;
    const document = copy(state.document);
    delete document.templates[id];
    await commit(document);
}
function newTextConfig() {
    return {pattern:"", mode:"contains", scope:"lines", required:1, expected:0,
        ignore_case:false, ignore_space:false, line_break:"join"};
}
function editRule(id = null) {
    ruleDraft = copy(state.document.presets.find(p => p.id === id) ||
        {id:uuid(), name:"", kind:"template", min_confidence:.8,
            config:{groups:[{name:"条件组 1", required:1, conditions:[]}]}});
    ruleDraft.premium_groups ??= [];
    ruleOriginal = JSON.stringify(ruleDraft);
    $("rule-name").value = ruleDraft.name;
    $("rule-kind").value = ruleDraft.kind;
    $("rule-confidence").value = ruleDraft.min_confidence ?? .8;
    $("rule-preview").innerHTML = "<p>框选后显示 OCR 原文与匹配结果。</p>";
    $("rule-dialog").querySelector("[data-notice]").textContent = "";
    renderRuleConfig();
    $("rule-dialog").showModal();
}
function syncRule() {
    ruleDraft.name = $("rule-name").value.trim();
    ruleDraft.min_confidence = Number($("rule-confidence").value);
}
function renderRuleConfig() {
    const body = $("rule-body"), scroll = body.scrollTop, config = ruleDraft.config;
    $("rule-region").textContent = ruleDraft.region ? "已保存识别区域，可重新框选。" : "尚未设置识别区域。";
    if (ruleDraft.kind === "text") {
        $("rule-config").innerHTML = `<div class="stack">
            <label>匹配内容<textarea id="text-pattern" rows="3">${esc(config.pattern)}</textarea></label>
            <div class="form-grid">
            <label>方式<select id="text-mode">${option("contains","包含文字",config.mode)}${option("regex","正则",config.mode)}</select></label>
            <label>范围<select id="text-scope">${option("lines","逐行",config.scope)}${option("full","合并全文",config.scope)}</select></label>
            <label>换行处理<select id="text-break">${["join","keep","space"].map((v,i) => option(v,["连接","保留","空格"][i],config.line_break)).join("")}</select></label>
            <label>至少命中行数<input id="text-required" type="number" min="1" value="${esc(config.required ?? 1)}"></label>
            <label>预期行数（0 表示不限）<input id="text-expected" type="number" min="0" value="${esc(config.expected ?? 0)}"></label>
            </div><div class="row"><label class="check"><input id="text-case" type="checkbox" ${config.ignore_case ? "checked" : ""}>忽略大小写</label>
            <label class="check"><input id="text-space" type="checkbox" ${config.ignore_space ? "checked" : ""}>忽略空白</label></div></div>`;
        const bindings = {pattern:"text-pattern", mode:"text-mode", scope:"text-scope", line_break:"text-break",
            required:"text-required", expected:"text-expected", ignore_case:"text-case", ignore_space:"text-space"};
        for (const [key, id] of Object.entries(bindings)) $(id).oninput = () => {
            const input = $(id);
            config[key] = input.type === "checkbox" ? input.checked : input.type === "number" ? Number(input.value) : input.value;
        };
    } else renderGroups($("rule-config"), config.groups, "条件组");
    $("legacy-premium").hidden = !ruleDraft.premium_groups.length;
    if (ruleDraft.premium_groups.length)
        renderGroups($("premium-config"), ruleDraft.premium_groups, "极品组");
    body.scrollTop = scroll;
}
function renderGroups(container, groups, label) {
    const templates = Object.entries(state.document.templates);
    container.innerHTML = groups.map((group, gi) =>
        `<section class="group"><div class="row">
        <label class="group-name">组名<input data-group-name="${gi}" value="${esc(group.name)}"></label>
        <label>至少命中<input data-group-required="${gi}" type="number" min="1" max="100" value="${esc(group.required)}"></label>
        <button data-remove-group="${gi}">移除组</button></div>
        <div class="table-scroll"><table><thead><tr><th>候选词条</th><th>字段</th><th>条件</th><th>数值</th><th>上限</th><th></th></tr></thead>
        ${group.conditions.map((condition, ci) => {
            const fields = Object.entries(condition.values);
            const selector = `<select data-condition="${gi}:${ci}">${Object.entries(state.document.types).map(([type,name])=>
                `<optgroup label="${esc(name)}">${templates.filter(([,t])=>typeOf(t)===type).map(([id,t])=>option(id,t.name,condition.template)).join("")}</optgroup>`).join("")}</select>`;
            const remove = `<button data-remove-condition="${gi}:${ci}">移除</button>`;
            if (!fields.length) return `<tr><td>${selector}</td><td colspan="4">此词条无需数值</td><td>${remove}</td></tr>`;
            return fields.map(([field, value], fi) =>
                `<tr>${fi ? "" : `<td rowspan="${fields.length}">${selector}</td>`}<td>${esc(field)}</td>
                <td><select data-op="${gi}:${ci}:${esc(field)}">${[["any","任意"],["eq","等于"],["ge","至少"],["le","至多"],["range","范围"]].map(([v,l]) => option(v,l,value.op)).join("")}</select></td>
                <td><input data-value="${gi}:${ci}:${esc(field)}" value="${esc(value.value ?? "")}" ${value.op === "any" ? "disabled" : ""}></td>
                <td><input data-max="${gi}:${ci}:${esc(field)}" value="${esc(value.max ?? "")}" ${value.op === "range" ? "" : "disabled"}></td>
                ${fi ? "" : `<td rowspan="${fields.length}">${remove}</td>`}</tr>`
            ).join("");
        }).join("") || '<tr><td colspan="6">添加候选词条后设置条件。</td></tr>'}
        </table></div><button data-add-condition="${gi}">添加候选词条</button></section>`
    ).join("") + `<button data-add-group>添加${label}</button>`;
    for (const input of container.querySelectorAll("[data-group-name]"))
        input.oninput = () => groups[Number(input.dataset.groupName)].name = input.value;
    for (const input of container.querySelectorAll("[data-group-required]"))
        input.oninput = () => groups[Number(input.dataset.groupRequired)].required = Number(input.value);
    for (const button of container.querySelectorAll("[data-remove-group]"))
        button.onclick = () => { groups.splice(Number(button.dataset.removeGroup),1); renderRuleConfig(); };
    container.querySelector("[data-add-group]").onclick = () => {
        groups.push({name:label + " " + (groups.length + 1), required:1, conditions:[]});
        renderRuleConfig();
    };
    for (const button of container.querySelectorAll("[data-add-condition]"))
        button.onclick = () => {
            if (!templates.length) { notice().textContent = "请先添加词条"; return; }
            groups[Number(button.dataset.addCondition)].conditions.push(conditionFor(templates[0][0]));
            renderRuleConfig();
        };
    for (const button of container.querySelectorAll("[data-remove-condition]"))
        button.onclick = () => {
            const [g,c] = button.dataset.removeCondition.split(":").map(Number);
            groups[g].conditions.splice(c,1);
            renderRuleConfig();
        };
    for (const select of container.querySelectorAll("[data-condition]"))
        select.onchange = () => {
            const [g,c] = select.dataset.condition.split(":").map(Number);
            groups[g].conditions[c] = conditionFor(select.value);
            renderRuleConfig();
        };
    for (const key of ["op","value","max"])
        for (const input of container.querySelectorAll(`[data-${key}]`))
            input.oninput = () => {
                const [g,c,...field] = input.dataset[key].split(":");
                const value = groups[Number(g)].conditions[Number(c)].values[field.join(":")];
                value[key] = input.value;
                if (key === "op") {
                    const row = input.closest("tr");
                    row.querySelector("[data-value]").disabled = value.op === "any";
                    row.querySelector("[data-max]").disabled = value.op !== "range";
                }
            };
}
function conditionFor(id) {
    return {template:id, values:Object.fromEntries(state.fields[id].map(field => [field,{op:"any"}]))};
}
async function saveRule() {
    syncRule();
    const document = copy(state.document);
    const index = document.presets.findIndex(p => p.id === ruleDraft.id);
    if (index < 0) document.presets.push(ruleDraft); else document.presets[index] = ruleDraft;
    await commit(document);
    $("rule-dialog").close();
}
async function deleteRule(id) {
    const preset = state.document.presets.find(p => p.id === id);
    if (!confirm("删除规则「" + preset.name + "」？")) return;
    const document = copy(state.document);
    document.presets = document.presets.filter(p => p.id !== id);
    await commit(document);
}
function closeRule() {
    syncRule();
    if (JSON.stringify(ruleDraft) !== ruleOriginal && !confirm("放弃当前规则的未保存修改？")) return;
    $("rule-dialog").close();
}
function openRegion(purpose) {
    picker.open({title:purpose==="test"?"规则识别区域":"词条识别区域",mode:"region",
        selection:purpose==="test"?ruleDraft.region:null,
        capture:delayed=>api("capture",$("game-exe").value.trim(),delayed),fullscreen:enabled=>api("fullscreen",enabled),
        test:({frame,region})=>api("recognize",frame.token,region),
        apply:async(value,tested)=>{
            const result=tested||await api("recognize",value.frame.token,value.region);
            if(purpose==="test")ruleDraft.region=value.region.slice();
            await showRecognized(result,purpose,value.region);
        }});
}
async function showRecognized(result,regionPurpose,region) {
    if (regionPurpose === "add") {
        renderOCRPreview($("scan-ocr-preview"),result);
        scanRows = result.candidates;
        renderCandidates();
        $("scan-dialog").showModal();
    } else {
        $("rule-region").textContent = "已应用本次选区，保存规则后生效。";
        const preview = $("rule-preview");
        renderOCRPreview(preview,{...result,threshold:ruleDraft.min_confidence??.8});
        const outcome=document.createElement("div");outcome.id="match-outcome";outcome.className="result unknown";outcome.textContent="正在判断…";preview.append(outcome);
        syncRule();
        try {
            const match = await api("evaluate",state.document,ruleDraft,result.rows);
            const output = $("match-outcome"), unknown = !match.valid || match.decidable === false;
            output.className = "result " + (unknown ? "unknown" : match.passed ? "" : "bad");
            const premium = match.premium_group ? " · 命中极品属性组「" + match.premium_group + "」" : "";
            output.textContent = (unknown ? "无法判断" : match.passed ? "达标" : "不达标") + premium + (match.reason ? " · " + match.reason : "");
            if (match.groups) preview.insertAdjacentHTML("beforeend","<p>" + match.groups.map(g => esc(g.name) + " " + g.hits + " / " + g.required).join(" · ") + "</p>");
        } catch (error) { $("match-outcome").textContent = error.message; }
    }
}
function renderCandidates() {
    const used = new Set(Object.values(state.document.templates).filter(t=>typeOf(t)===(libraryType||"general")).map(t => t.name));
    for (const row of scanRows) {
        let name = row.name, count = 2;
        while (used.has(name)) name = row.name + " (" + count++ + ")";
        row.name = name; used.add(name);
    }
    $("scan-candidates").innerHTML = scanRows.map((row,i) =>
        `<article><label class="check"><input type="checkbox" data-scan-selected="${i}" ${row.selected ? "checked" : ""}>使用这一行 · OCR ${Number(row.confidence).toFixed(3)}</label><p>${esc(row.raw)}</p>
        <div class="form-grid two"><label>名称<input data-scan-name="${i}" value="${esc(row.name)}"></label><label>格式<select data-scan-kind="${i}">${option("template","模板","template")}${option("regex","正则","template")}</select></label></div>
        <label>内容<textarea data-scan-text="${i}" rows="2">${esc(row.text)}</textarea></label></article>`
    ).join("") || "<p>没有识别到文字，请重新截图并框选。</p>";
    for (const key of ["name","text"])
        for (const input of document.querySelectorAll(`[data-scan-${key}]`))
            input.oninput = () => scanRows[Number(input.dataset["scan" + key[0].toUpperCase() + key.slice(1)])][key] = input.value;
    for (const input of document.querySelectorAll("[data-scan-kind]"))
        input.onchange = () => scanRows[Number(input.dataset.scanKind)].regex = input.value === "regex";
    for (const input of document.querySelectorAll("[data-scan-selected]"))
        input.onchange = () => scanRows[Number(input.dataset.scanSelected)].selected = input.checked;
}
async function addCandidates() {
    const rows = scanRows.filter(row => row.selected);
    if (!rows.length) throw Error("请至少勾选一行");
    const document = copy(state.document);
    for (const row of rows) document.templates[uuid()] = {name:row.name.trim(), text:row.text.trim(), regex:row.regex,type_id:libraryType||"general"};
    await commit(document);
    $("scan-dialog").close();
}
function navigate(page) {
    for (const name of ["library","presets","scripts"]) {
        $(name + "-page").hidden = name !== page;
        $("tab-" + name).setAttribute("aria-pressed",String(name === page));
    }
}
async function init() {
    accept(await api("load"));
    $("library-type").onchange=()=>{libraryType=$("library-type").value;render();};
    $("new-type").onclick=()=>{$("type-name").value="";$("type-dialog").querySelector('[data-notice]').textContent="";$("type-dialog").showModal();};
    $("type-save").onclick=act(saveType);$("type-close").onclick=()=>$("type-dialog").close();
    $("tab-library").onclick = () => navigate("library");
    $("tab-presets").onclick = () => navigate("presets");
    $("tab-scripts").onclick = act(async () => { await loadScripts(); navigate("scripts"); });
    $("new-script").onclick = () => editScript();
    $("script-save").onclick = act(saveScript);
    $("script-manage-actions").onclick = act(() => api("open_actions"));
    $("script-close").onclick = closeScript;
    $("script-dialog").oncancel = e => {e.preventDefault(); if(!busy) closeScript();};
    $("script-stop").onclick = act(() => api("stop_script"));
    $("script-resume-cube").onclick = act(() => api("resume_cube"));
    pollScript();
    $("reload").onclick = act(async () => { if (confirm("重新读取会放弃当前未保存的编辑，继续？")) accept(await api("load")); });
    $("close-module").onclick = act(() => api("close"));
    $("choose-exe").onclick = act(async () => { const path = await api("pick_exe"); if (path) $("game-exe").value = path; });
    $("save-exe").onclick = act(async () => {
        const document = copy(state.document);
        document.game_exe = $("game-exe").value.trim();
        await commit(document);
    });
    $("new-template").onclick = () => editTemplate();
    $("template-close").onclick = closeTemplate;
    $("template-dialog").oncancel = event => { event.preventDefault(); if (!busy) closeTemplate(); };
    $("scan-dialog").oncancel = event => { if (busy) event.preventDefault(); };
    $("template-save").onclick = act(saveTemplate);
    $("new-preset").onclick = () => editRule();
    $("rule-close").onclick = closeRule;
    $("rule-dialog").oncancel = event => { event.preventDefault(); if (!busy) closeRule(); };
    $("rule-kind").onchange = () => {
        ruleDraft.kind = $("rule-kind").value;
        ruleDraft.config = ruleDraft.kind === "text" ? newTextConfig() : {groups:[{name:"条件组 1",required:1,conditions:[]}]};
        renderRuleConfig();
    };
    $("rule-save").onclick = act(saveRule);
    $("test-rule").onclick = () => openRegion("test");
    $("scan-library").onclick = () => openRegion("add");
    $("scan-close").onclick = () => $("scan-dialog").close();
    $("scan-add").onclick = act(addCandidates);
}
window.addEventListener("pywebviewready", () => init().catch(error => { $("notice").textContent = error.message; }), {once:true});

async function loadScripts() {
    scriptsState = await api("scripts");
    renderScripts();
}
function renderScripts() {
    $("script-list").innerHTML = scriptsState.document.scripts.map(s =>
        "<article class='scheme'><h2>" + esc(s.name) + "</h2><p>上限 " + s.maximum + (s.action_id === "builtin/familiar-cube" ? " 个方块 · 后台内存" : " 轮") + "</p><div class='row'>" +
        "<button data-script-edit='" + esc(s.id) + "'>编辑</button><button data-script-start='" + esc(s.id) + "'>" +
        (s.action_id === "builtin/familiar-cube" ? "启动新批次" : "启动（3 秒后）") + "</button>" +
        "<button data-script-delete='" + esc(s.id) + "'>删除</button></div></article>"
    ).join("") || "<p>新建脚本并选择动作、匹配规则。</p>";
    for (const b of document.querySelectorAll("[data-script-edit]")) b.onclick = () => editScript(b.dataset.scriptEdit);
    for (const b of document.querySelectorAll("[data-script-start]")) b.onclick = act(() => api("start_script",b.dataset.scriptStart));
    for (const b of document.querySelectorAll("[data-script-delete]")) b.onclick = act(async () => {
        if (!confirm("删除脚本？")) return;
        const doc=copy(scriptsState.document);
        doc.scripts=doc.scripts.filter(s => s.id!==b.dataset.scriptDelete);
        scriptsState=await api("save_scripts",doc,scriptsState.revision);
        await loadScripts();
    });
}
function editScript(id=null) {
    scriptDraft=copy(scriptsState.document.scripts.find(s=>s.id===id)||{
        id:uuid(),name:"",action_id:"",match_ids:[],maximum:1000,settle_ms:500,invalid_seconds:30});
    $("script-name").value=scriptDraft.name;
    $("script-action").innerHTML=option("","选择动作…",scriptDraft.action_id)+scriptsState.actions.map(a=>option(a.id,a.name,scriptDraft.action_id)).join("");
    const selected = scriptDraft.match_ids ?? [scriptDraft.match_id];
    $("script-match").innerHTML=state.document.presets.map(p =>
        `<label class="check"><input type="checkbox" value="${esc(p.id)}" ${selected.includes(p.id) ? "checked" : ""}>${esc(p.name)}</label>`
    ).join("") || "<p>请先创建匹配方案。</p>";
    for (const [id,key] of Object.entries({maximum:"maximum",settle:"settle_ms",invalid:"invalid_seconds"})) $("script-"+id).value=scriptDraft[key] ?? (id === "settle" ? 500 : id === "invalid" ? 30 : 1000);
    $("script-action").onchange=renderScriptMode;
    renderScriptMode();
    scriptOriginal=JSON.stringify(scriptForm());
    $("script-dialog").querySelector("[data-notice]").textContent="";
    $("script-dialog").showModal();
}
function scriptForm() {
    const checked = Array.from($("script-match").querySelectorAll("input:checked"), input => input.value);
    const existing = scriptDraft.match_ids ?? [scriptDraft.match_id];
    const match_ids = [...existing.filter(id => checked.includes(id)), ...checked.filter(id => !existing.includes(id))];
    const draft = {...scriptDraft,name:$("script-name").value.trim(),action_id:$("script-action").value,match_ids,
        maximum:Number($("script-maximum").value),
        settle_ms:Number($("script-settle").value),invalid_seconds:Number($("script-invalid").value)};
    if (draft.action_id === "builtin/familiar-cube") {
        delete draft.settle_ms; delete draft.invalid_seconds;
    }
    delete draft.cube_point; delete draft.cube_baseline;
    delete draft.match_id;
    return draft;
}
function renderScriptMode() {
    const memory=$("script-action").value === "builtin/familiar-cube";
    $("script-settle-field").hidden=memory;
    $("script-invalid-field").hidden=memory;
    $("script-cube").hidden=!memory;
    $("script-manage-actions").hidden=memory;
    $("script-maximum-label").textContent=memory ? "最多消耗方块数" : "最多执行轮数";
    $("script-help").textContent=memory ? "后台空格触发重设，确认由内存提交；无需鼠标、坐标、截图选点或OCR。读取三条词条匹配，命中即停，扣量和结果确认后才继续。" : "请先在匹配规则中测试并保存识别区域。";
}
function closeScript() {
    if (JSON.stringify(scriptForm())!==scriptOriginal&&!confirm("放弃脚本的未保存修改？")) return;
    $("script-dialog").close();
}
async function saveScript() {
    const doc=copy(scriptsState.document),draft=scriptForm(),index=doc.scripts.findIndex(s=>s.id===draft.id);
    if (!draft.match_ids.length) throw Error("请至少选择一个匹配方案");
    if (index<0) doc.scripts.push(draft); else doc.scripts[index]=draft;
    scriptsState=await api("save_scripts",doc,scriptsState.revision);
    $("script-dialog").close();
    await loadScripts();
}
async function pollScript() {
    try {
        if ($("script-dialog").open) {
            const latest = await api("scripts");
            if (JSON.stringify(latest.actions) !== JSON.stringify(scriptsState.actions)) {
                const selected = $("script-action").value;
                scriptsState.actions = latest.actions;
                $("script-action").innerHTML = option("","选择动作…",selected) + latest.actions.map(a=>option(a.id,a.name,selected)).join("");
                renderScriptMode();
            }
        }
        const s=await api("script_status");
        $("script-status").textContent=s.message+(s.script?.type === "怪怪方块" ? "" : " · 已完成 "+s.rounds+" 轮");
        const resume=$("script-resume-cube"), batch=s.cube_resume;
        resume.hidden=!batch;
        if (batch) resume.textContent=`恢复洗怪怪（还可用 ${batch.available} 个）`;
    }
    catch(e) { $("notice").textContent=e.message; }
    finally { setTimeout(pollScript,600); }
}
