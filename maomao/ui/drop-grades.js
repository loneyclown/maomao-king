"use strict";

const dropGrades = ["SS", "S", "A", "B"];

function dropGrade(name = "") {
    name = name.replaceAll("祕", "秘");
    if (/^全服[遠远]征[傷伤]害[證证]明$/.test(name)) return "SS";
    if (/死神|死亡之誓|根源的(?:耳語|耳语)|命運武器隨機箱子|命运武器随机箱子|神秘(?:紋身|纹身|面具|耳環|耳环|腰帶|腰带)|天上的(?:氣息|气息)/.test(name)) return "SS";
    if (/創世|创世|輝耀|辉耀|全面控制核心/.test(name)) return "S";
    if (/電心|电心|電漿之心|电浆之心|神秘(?:武器|防具)(?:隨機|随机)?箱子|漆黑|女武神之心/.test(name)) return "A";
    if (/逆轉的書籍|逆转的书籍|暴君|黎明|埃蘇|埃苏|戰鬥機器人|战斗机器人|滅龍|灭龙|銀河副手隨機箱子|银河副手随机箱子|黃金富豪的手帕|黄金富豪的手帕/.test(name)) return "B";
    return "";
}

function dropGradeBadge(grade) {
    const badge = document.createElement("span");
    badge.className = "drop-grade";
    badge.dataset.grade = grade;
    badge.textContent = grade ? `${grade}级` : "未分类";
    return badge;
}
