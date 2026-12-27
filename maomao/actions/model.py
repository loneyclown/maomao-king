"""Validate fixed steps and timed input events."""

BUTTONS = ("left", "right", "middle", "x1", "x2")
KEY_LABELS = {8:"Backspace",9:"Tab",13:"Enter",16:"Ctrl",17:"Ctrl",18:"Alt",19:"Pause",20:"CapsLock",
              27:"Esc",32:"Space",33:"PageUp",34:"PageDown",35:"End",36:"Home",
              37:"Left",38:"Up",39:"Right",40:"Down",45:"Insert",46:"Delete",
              91:"Win",92:"Right Win",93:"Menu",160:"Left Shift",161:"Right Shift",
              162:"Left Ctrl",163:"Right Ctrl",164:"Left Alt",165:"Right Alt"}
KEY_LABELS[16] = "Shift"
KEY_LABELS.update({n:chr(n) for n in (*range(48,58),*range(65,91))})
KEY_LABELS.update({111+n:f"F{n}" for n in range(1,25)})
KEY_LABELS.update({96+n:f"Num {n}" for n in range(10)})


def integer(value, low, high, message):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(message)


def baseline(value):
    if (not isinstance(value, dict) or any(type(value.get(k)) is not int or value[k] < 1
                                         for k in ("width","height","dpi"))):
        raise ValueError("鼠标动作需要有效的客户区宽高和 DPI，请重新选点或录制")


def position(step, size):
    for key, limit in (("x",size["width"]),("y",size["height"])):
        integer(step.get(key),0,limit-1,"坐标超出动作基准，请重新选点")


def key(value):
    integer(value,8,254,"不支持这个按键")
    if value == 119:
        raise ValueError("F8 保留为结束录制键")


def validate_chord(keys):
    if 121 in keys and any(k in keys for k in (17,162,163)) and any(k in keys for k in (18,164,165)):
        raise ValueError("Ctrl+Alt+F10 保留为全局急停键")


def validate_action(action):
    if not isinstance(action,dict) or not isinstance(action.get("id"),str) or not action["id"]:
        raise ValueError("动作缺少 ID")
    if not isinstance(action.get("name"),str) or not action["name"].strip():
        raise ValueError("请填写动作名称")
    kind=action.get("kind")
    if kind not in ("fixed","recorded"):
        raise ValueError("请选择固定动作或录制动作")
    steps=action.get("steps")
    if not isinstance(steps,list) or not 1 <= len(steps) <= 100000:
        raise ValueError("动作需要 1 到 100000 个事件")
    size=action.get("baseline")
    mouse=any(s.get("kind") in ("move","click","double","right","button","wheel") for s in steps if isinstance(s,dict))
    if mouse:
        baseline(size)
    held=set()
    previous=0
    for step in steps:
        if not isinstance(step,dict):
            raise ValueError("动作事件无效")
        event=step.get("kind")
        if kind=="fixed":
            integer(step.get("delay_ms",0),0,600000,"等待时间须为 0 到 600000 毫秒")
            if event=="keys":
                values=step.get("keys")
                if not isinstance(values,list) or not values or len(set(values))!=len(values):
                    raise ValueError("请点击录入按键")
                for value in values:
                    key(value)
                validate_chord(values)
                integer(step.get("hold_ms",50),0,600000,"按住时间无效")
            elif event in ("click","double","right","move"):
                position(step,size)
                integer(step.get("hold_ms",35),0,600000,"按住时间无效")
                integer(step.get("gap_ms",80),0,1000,"双击间隔须为 0 到 1000 毫秒")
            elif event=="text":
                value=step.get("text")
                if not isinstance(value,str) or not value or len(value)>10000 or "\0" in value:
                    raise ValueError("输入内容须为 1 到 10000 字")
            elif event=="wait":
                pass
            else:
                raise ValueError("不支持的固定动作")
        else:
            at=step.get("at_ms")
            integer(at,previous,1800000,"录制事件时间顺序无效或超过 30 分钟")
            previous=at
            if event=="key":
                key(step.get("vk"))
                integer(step.get("scan",0),0,65535,"扫描码无效")
                if type(step.get("extended",False)) is not bool:
                    raise ValueError("扫描码标志无效")
                ident=("key",step["vk"],step.get("scan",0),step.get("extended",False))
            elif event in ("move","button","wheel"):
                position(step,size)
                if event=="button":
                    if step.get("button") not in BUTTONS:
                        raise ValueError("鼠标按钮无效")
                    ident=("button",step["button"])
                elif event=="wheel":
                    integer(step.get("delta"),-32768,32767,"滚轮数据无效")
                    if type(step.get("horizontal",False)) is not bool:
                        raise ValueError("滚轮方向无效")
            else:
                raise ValueError("不支持的录制事件")
            if event in ("key","button"):
                if type(step.get("down")) is not bool:
                    raise ValueError("按下／抬起事件无效")
                if step["down"]:
                    held.add(ident)
                    validate_chord({item[1] for item in held if item[0]=="key"})
                else:
                    if ident not in held:
                        raise ValueError("录制包含没有按下的抬起事件")
                    held.remove(ident)
    if held:
        raise ValueError("录制末尾存在未松开的键或鼠标")
    return action


def validate(document):
    if not isinstance(document,dict) or document.get("version")!=1 or not isinstance(document.get("game_exe"),str):
        raise ValueError("动作配置格式无效")
    actions=document.get("actions")
    if not isinstance(actions,list) or len(actions)>500:
        raise ValueError("动作方案最多 500 个")
    ids=set()
    for action in actions:
        validate_action(action)
        if action["id"] in ids:
            raise ValueError("动作 ID 重复")
        ids.add(action["id"])
    return document
