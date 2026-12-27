"use strict";
let notificationRevision = "";
function notificationDocument() {
    return {enabled: $("notification-enabled").checked, url: $("notification-url").value.trim(),
        target_type: $("notification-type").value, target_id: $("notification-target").value.trim(),
        mention_id: $("notification-mention").value.trim()};
}
function notificationEnable() {
    $("open-notifications").disabled = busy;
    $("save-notifications").disabled = busy;
    $("test-notifications").disabled = busy;
    const group = $("notification-type").value === "group";
    $("notification-mention-label").hidden = !group;
    $("notification-mention").disabled = busy || !group;
}
function fillNotification(data) {
    notificationRevision = data.revision;
    $("notification-enabled").checked = data.document.enabled;
    $("notification-url").value = data.document.url;
    $("notification-type").value = data.document.target_type;
    $("notification-target").value = data.document.target_id;
    $("notification-mention").value = data.document.mention_id ?? "";
    notificationEnable();
    $("notification-token").value = "";
    $("notification-token-state").textContent = data.token_saved ? "令牌已加密保存；留空保留，换电脑后请重新输入。" : "尚未保存令牌。";
}
window.addEventListener("pywebviewready", () => {
    $("notification-type").onchange = notificationEnable;
    $("open-notifications").onclick = action(async () => {
        fillNotification(await api("notification_load"));
        $("notification-notice").textContent = "";
        $("notification-dialog").showModal();
        $("notification-status").textContent = await api("notification_status");
    }, notificationEnable);
    $("close-notifications").onclick = () => $("notification-dialog").close();
    $("save-notifications").onclick = action(async () => {
        fillNotification(await api("notification_save", notificationDocument(), notificationRevision, $("notification-token").value));
        $("notification-notice").textContent = "通知设置已保存。";
    }, notificationEnable, () => $("notification-notice"));
    $("test-notifications").onclick = action(async () => {
        await api("notification_test", notificationDocument(), $("notification-token").value);
        $("notification-status").textContent = await api("notification_status");
    }, notificationEnable, () => $("notification-notice"));
    setInterval(async () => {
        if (!$("notification-dialog").open || busy) return;
        try { $("notification-status").textContent = await api("notification_status"); }
        catch (error) { $("notification-notice").textContent = error.message; }
    }, 1000);
});
