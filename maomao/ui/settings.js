"use strict";

const configFields = ["game_exe", "launcher_exe", "launcher_button", "launcher_args", "input_mode", "online_mode"];
const markers = {online:"在线标识（图像／OCR 模式使用）", disconnected:"掉线标识", login:"登录界面标识", quick:"快速登录按钮（可选）"};
const points = {username:"账号输入框", password:"密码输入框", submit:"提交登录按钮"};
const targets = {...markers, ...points};
let config, screenshot, selection, recropped = false;
let loginTesting = false;
const picker=new ScreenshotPicker();

function enable() {
    $("settings").disabled = busy || loginTesting;
    $("settings-close").disabled = busy || loginTesting;
    $("login-test-stop").hidden = !loginTesting;
}

function activeNotice() {
    return picker.dialog.open ? picker.el("notice") : $("notice");
}

function credentialsSaved(hasCredentials) {
    $("credential-status").textContent = hasCredentials
        ? "账号和密码已加密保存。留空则沿用。"
        : "请填写账号和密码。";
}

async function showCredentials() {
    const credentials = await api("get_credentials");
    $("username").value = credentials.MAPLE_USERNAME || "";
    $("password").value = credentials.MAPLE_PASSWORD || "";
}

async function save() {
    if ($("target").value in markers && $("kind").value === "text")
        config.rules[$("target").value] = draftRule();
    for (const field of configFields) {
        config[field] = field === "launcher_args"
            ? JSON.parse($(field).value || "[]")
            : $(field).value.trim();
    }
    credentialsSaved(await api("save", config, $("username").value, $("password").value));
    await showCredentials();
    $("notice").textContent = "已保存设置";
}

function changeTarget() {
    $("ocr-preview").replaceChildren();
    const target = $("target").value;
    recropped = false;
    const rule = config.rules[target];
    const marker = target in markers;
    selection = marker ? rule?.box : config.points[target];
    $("kind-label").hidden = $("threshold-label").hidden = $("test").hidden = !marker;
    $("remove").hidden = target !== "quick" || !rule;
    $("kind").value = rule?.kind || "image";
    $("marker-text").value = rule?.text || "";
    $("match").value = rule?.match ?? "exact";
    $("threshold").value = rule?.threshold ?? 0.95;
    $("kind").onchange();
    showCalibrationScope();
}

function showCalibrationScope() {
    $("cal-status").textContent = selection ? "已配置区域" :
        $("target").value in markers && $("target").value !== "quick" && $("kind").value === "text"
            ? "填写文字即可保存，默认识别整个游戏窗口；框选区域可选。" : "请截图并框选";
}

function syncTextRule() {
    const target = $("target").value;
    if (target in markers && $("kind").value === "text") {
        config.rules[target] = {kind:"text", text:$("marker-text").value.trim(),
            match:$("match").value, threshold:Number($("threshold").value),
            box:selection || (target !== "quick" ? [0, 0, 1, 1] : undefined)};
    }
}

function crop(box = selection, image = screenshot) {
    if (!image || !box || box[2] === box[0] || box[3] === box[1])
        throw new Error("请先截取对应画面，并拖出一个区域");
    const [left, top, right, bottom] = box;
    const x = Math.floor(left * image.naturalWidth);
    const y = Math.floor(top * image.naturalHeight);
    const output = document.createElement("canvas");
    output.width = Math.ceil(right * image.naturalWidth) - x;
    output.height = Math.ceil(bottom * image.naturalHeight) - y;
    output.getContext("2d").drawImage(image, x, y, output.width, output.height,
        0, 0, output.width, output.height);
    return output.toDataURL("image/png").split(",")[1];
}

function draftRule() {
    const target = $("target").value;
    const kind = $("kind").value;
    const threshold = Number($("threshold").value);
    if (!(threshold >= .5 && threshold <= 1)) throw new Error("阈值须在 0.5 到 1 之间");
    if (kind === "text") {
        const text = $("marker-text").value.trim();
        if (!text) throw new Error("请输入要匹配的文字");
        if (target === "quick" && !selection) throw new Error("快速登录按钮还用于点击，请框选按钮区域");
        return {kind, text, match: $("match").value, threshold, box: selection || [0, 0, 1, 1]};
    }
    const previous = config.rules[target];
    const unchanged = !recropped && previous?.kind === "image" && JSON.stringify(selection) === JSON.stringify(previous.box);
    return {kind, threshold, box: selection, sample: unchanged ? previous.sample : crop()};
}

async function capture(delayed) {
    const target=$("target").value,marker=target in markers;
    await picker.open({title:"守护校准 · "+targets[target],mode:"region",selection,
        capture:async wait=>({image:await api("capture",$("game_exe").value.trim(),wait)}),
        fullscreen:enabled=>api("selection_fullscreen",enabled),startCapture:delayed,
        test:marker?async value=>{
            const rule=$("kind").value==="text"
                ? {kind:"text",text:$("marker-text").value.trim(),match:$("match").value,threshold:Number($("threshold").value),box:value.region}
                : config.rules[target]?.kind==="image"?{...config.rules[target],box:value.region}
                : {kind:"text",text:"",match:"exact",threshold:Number($("threshold").value),box:value.region};
            return api("test_marker",rule,crop(value.region,value.image));
        }:null,
        apply:value=>{
            selection=value.region;screenshot=value.image;recropped=true;applySelection();
            $("calibration-preview").src=value.frame.image;$("calibration-preview").hidden=false;$("no-image").hidden=true;
        }});
}

function applySelection() {
    const target = $("target").value;
    if (!selection || selection[0] === selection[2] || selection[1] === selection[3])
        throw new Error("请先拖动框选");
    if (target in markers) config.rules[target] = draftRule();
    else config.points[target] = selection;
    recropped = false;
    $("remove").hidden = target !== "quick";
    $("cal-status").textContent = "已应用选区，点击「保存设置」写入配置";
}

function showSettingsTab(active) {
    for (const tab of ["client", "calibration"]) {
        $("settings-" + tab).hidden = tab !== active;
        $("settings-tab-" + tab).setAttribute("aria-pressed", String(tab === active));
    }
    $("settings-body").scrollTop = 0;
}

async function initSettings() {
    const act = handler => action(handler, enable, activeNotice);
    const result = await api("get_config");
    config = result.config;
    config.online_mode ??= "memory";
    for (const field of configFields)
        $(field).value = field === "launcher_args" ? JSON.stringify(config[field]) : config[field];
    credentialsSaved(result.has_credentials);
    try {
        await showCredentials();
    } catch (error) {
        $("notice").textContent = error.message;
    }
    for (const [value, label] of Object.entries(targets)) $("target").add(new Option(label, value));
    $("target").onchange = changeTarget;
    $("kind").onchange = () => {
        $("text-label").hidden = $("match-label").hidden =
            !($("target").value in markers) || $("kind").value !== "text";
        syncTextRule();
        showCalibrationScope();
    };
    for (const field of ["marker-text", "match", "threshold"])
        $(field).oninput = syncTextRule;
    changeTarget();
    for (const button of document.querySelectorAll("[data-pick]")) {
        button.onclick = act(async () => {
            const path = await api("pick_exe");
            if (path) $(button.dataset.pick).value = path;
        });
    }
    $("settings-close").onclick = act(() => api("close_settings"));
    $("password-toggle").onclick = () => {
        const visible = $("password").type === "password";
        $("password").type = visible ? "text" : "password";
        $("password-toggle").setAttribute("aria-pressed", String(visible));
        $("password-toggle").setAttribute("aria-label", visible ? "隐藏密码" : "显示密码");
        $("password-toggle").title = visible ? "隐藏密码" : "显示密码";
    };
    $("settings-tab-client").onclick = () => showSettingsTab("client");
    $("settings-tab-calibration").onclick = () => showSettingsTab("calibration");
    $("capture").onclick = act(() => capture(false));
    $("delayed").onclick = act(() => capture(true));
    $("remove").onclick = () => {
        delete config.rules.quick;
        changeTarget();
    };
    const testSelection=act(async () => {
        let image = screenshot;
        if ($("kind").value === "text") {
            image = new Image();
            image.src = await api("capture", $("game_exe").value.trim(), false);
            await image.decode();
        }
        const rule=$("kind").value==="text"
            ? {kind:"text",text:$("marker-text").value.trim(),match:$("match").value,threshold:Number($("threshold").value),box:selection}
            : config.rules[$("target").value]||draftRule();
        const result=await api("test_marker",rule,crop(selection || [0, 0, 1, 1], image));
        renderOCRPreview($("ocr-preview"),result);
        $("cal-status").textContent=result.hit==null?"识别完成，未设置目标":(result.hit?"命中":"未命中")+" · "+result.score.toFixed(3);
    });
    $("test").onclick=testSelection;

    $("save").onclick = act(save);
    $("login-test-stop").onclick = act(() => api("stop_guard"));
    $("login-test").onclick = act(async () => {
        await save();
        await api("test_login");
        loginTesting = true;
        enable();
        const poll = async () => {
            try {
                const state = await api("status");
                $("notice").textContent = state.message;
                loginTesting = state.running;
                if (loginTesting) setTimeout(poll, 500);
            } catch (error) {
                $("notice").textContent = error.message;
                loginTesting = false;
            }
            enable();
        };
        await poll();
    });
    enable();
}

window.addEventListener("pywebviewready", () => initSettings().catch(error => {
    $("notice").textContent = error.message;
}), {once: true});
