"""当前 Windows 用户的 DPAPI 凭据缓存，不在游戏配置里存明文。"""
import json
from pathlib import Path


def validate_credentials(values):
    if not isinstance(values, dict) or set(values) != {"MAPLE_USERNAME", "MAPLE_PASSWORD"}:
        raise ValueError("账号密码缓存格式无效")
    if any(not isinstance(v, str) or not v or not v.isascii() or not v.isprintable() for v in values.values()):
        raise ValueError("账号密码须为可打印的英文字符")
    return values


def save_credentials(path, values):
    import win32crypt
    payload = json.dumps(validate_credentials(values)).encode("utf-8")
    try:
        encrypted = win32crypt.CryptProtectData(payload, "Maple assistant credentials", None, None, None, 1)
    except Exception:
        raise OSError("Windows 无法加密账号密码，缓存未保存") from None
    target = Path(path)
    temporary = target.with_suffix(".tmp")
    temporary.write_bytes(encrypted)
    temporary.replace(target)


def load_credentials(path):
    import win32crypt
    target = Path(path)
    if not target.exists():
        return {}
    try:
        _, payload = win32crypt.CryptUnprotectData(target.read_bytes(), None, None, None, 1)
        return validate_credentials(json.loads(payload))
    except Exception:
        raise ValueError("无法解密账号密码缓存，请重新输入后保存，或清除缓存") from None
