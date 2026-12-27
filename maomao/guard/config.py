"""Guard defaults and calibration validation."""
import base64
import binascii
from io import BytesIO
from pathlib import Path

from PIL import Image

from ..vision import normalize_text
from ..windows.capture import pixels


DEFAULT = {"game_exe": "", "launcher_exe": "", "launcher_button": "启动游戏",
           "launcher_args": [], "input_mode": "keyboard", "online_mode": "memory", "rules": {}, "points": {}}


REQUIRED_RULES = ("online", "disconnected", "login")
FIELDS = ("username", "password")
POINTS = (*FIELDS, "submit")


def sample(value):
    if not isinstance(value, str) or len(value) > 8_000_000:
        raise ValueError("识别样本无效或过大，请缩小框选范围")
    try:
        with Image.open(BytesIO(base64.b64decode(value, validate=True)), formats=["PNG"]) as image:
            if image.width * image.height > 4_000_000:
                raise ValueError("识别样本过大")
            return image.convert("RGB")
    except (OSError, binascii.Error, Image.DecompressionBombError) as error:
        raise ValueError("识别样本须为有效 PNG") from error


def executable(path, label):
    if not isinstance(path, str) or not Path(path).is_absolute() or not Path(path).is_file() or Path(path).suffix.lower() != ".exe":
        raise ValueError(f"请先在守护设置中选择有效的{label} EXE 路径")
    return Path(path)


def validate_launcher(config):
    if not isinstance(config, dict):
        raise ValueError("守护配置无效")
    game = executable(config.get("game_exe"), "游戏")
    launcher = executable(config.get("launcher_exe"), "启动器")
    if game.samefile(launcher):
        raise ValueError("启动器与游戏必须是不同的程序")
    if not isinstance(config.get("launcher_button"), str):
        raise ValueError("启动按钮文字须为文本")
    args = config.get("launcher_args")
    if not isinstance(args, list) or any(not isinstance(arg, str) or "\0" in arg for arg in args):
        raise ValueError("启动参数须为字符串数组")


def validate(config):
    validate_launcher(config)
    if config.get("input_mode") not in ("keyboard", "clipboard"):
        raise ValueError("请选择键盘输入或剪贴板粘贴")
    mode = config.get("online_mode", "memory")
    if mode not in ("memory", "visual"):
        raise ValueError("请选择内存或图像／OCR 在线判断")
    rules, points = config.get("rules"), config.get("points")
    if not isinstance(rules, dict) or not isinstance(points, dict):
        raise ValueError("请先完成识别标识与操作区域校准")
    if set(rules) - {*REQUIRED_RULES, "quick"}:
        raise ValueError("存在无法识别的标识设置")
    required = REQUIRED_RULES if mode == "visual" else ("disconnected", "login")
    for name in required + (("quick",) if rules.get("quick") else ()):
        try:
            rule = rules.get(name)
            if not isinstance(rule, dict):
                raise ValueError("尚未配置")
            if rule.get("kind") == "text" and name != "quick" and rule.get("box") is None:
                rule["box"] = [0, 0, 1, 1]
            pixels(rule.get("box"), (1920, 1080))
            threshold = rule.get("threshold")
            if type(threshold) not in (int, float) or not .5 <= threshold <= 1:
                raise ValueError("识别阈值须在 0.5 到 1 之间")
            if rule.get("kind") == "image":
                sample(rule.get("sample"))
            elif rule.get("kind") == "text" and isinstance(rule.get("text"), str) and normalize_text(rule["text"]):
                if rule.get("match", "exact") not in ("exact", "contains"):
                    raise ValueError("请选择整行或包含文字匹配")
            else:
                raise ValueError("请选择图片样本或填写识别文字")
        except ValueError as error:
            raise ValueError(f"{name} 标识：{error}") from error
    for name in POINTS:
        try:
            pixels(points.get(name), (1920, 1080))
        except ValueError as error:
            raise ValueError(f"{name} 操作区域：{error}") from error
    return config
