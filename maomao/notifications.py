"""SnowLuma OneBot 正向 WS：每次结果只发送一次，不重试。"""
import base64
import json
import logging
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4


DEFAULTS = dict(enabled=False, url="ws://127.0.0.1:3001/", target_type="private", target_id="", mention_id="", token_dpapi="")
TIMEOUT = 10


def protect_token(token):
    import win32crypt
    if not token:
        return ""
    try:
        return base64.b64encode(win32crypt.CryptProtectData(
            token.encode("utf-8"), "SnowLuma token", None, None, None, 1)).decode("ascii")
    except Exception:
        raise OSError("Windows 无法加密 SnowLuma 令牌，设置未保存") from None


def reveal_token(value):
    import win32crypt
    if not value:
        return ""
    try:
        return win32crypt.CryptUnprotectData(base64.b64decode(value), None, None, None, 1)[1].decode("utf-8")
    except Exception:
        raise ValueError("无法解密 SnowLuma 令牌，请重新填写并保存") from None


def validate_notification(options):
    if not isinstance(options, dict) or type(options.get("enabled")) is not bool:
        raise ValueError("QQ 通知配置无效")
    mention = options.get("mention_id", "")
    if options.get("target_type") == "group" and mention:
        if not isinstance(mention, str) or not mention.isascii() or not mention.isdecimal() or not 0 < int(mention) < 2**63:
            raise ValueError("@成员 QQ 号须为有效正整数，留空则不艾特")
    if not options["enabled"]:
        return
    try:
        url = urlsplit(options["url"])
        valid_url = (url.scheme in ("ws", "wss") and url.hostname and url.port != 0
                     and not (url.username or url.password or url.query or url.fragment)
                     and not any(c.isspace() for c in options["url"]))
    except (KeyError, TypeError, ValueError):
        valid_url = False
    if not valid_url:
        raise ValueError("填写无凭据、查询参数和片段的 ws:// 或 wss:// 正向 WS 地址")
    if options.get("target_type") not in ("private", "group"):
        raise ValueError("通知对象须为私聊或群聊")
    target = options.get("target_id", "")
    if not isinstance(target, str) or not target.isascii() or not target.isdecimal() or not 0 < int(target) < 2**63:
        raise ValueError("QQ 号 / 群号须为有效正整数")
    token = reveal_token(options.get("token_dpapi", ""))
    if not token or any(c in token for c in "\r\n"):
        raise ValueError("请填写 OneBot 访问令牌（不是 WebUI 密码）")


def send_notification(options, text):
    validate_notification(options)
    if not options["enabled"]:
        return
    import websocket
    echo = uuid4().hex
    target = options["target_type"]
    message = [{"type": "text", "data": {"text": text}}]
    if target == "group" and options.get("mention_id"):
        message.insert(0, {"type": "at", "data": {"qq": options["mention_id"]}})
        message[1]["data"]["text"] = "\n" + text
    payload = dict(action=f"send_{target}_msg", echo=echo, params={
        "user_id" if target == "private" else "group_id": int(options["target_id"]),
        "message": message,
    })
    deadline = time.monotonic() + TIMEOUT
    connection = websocket.create_connection(options["url"], timeout=TIMEOUT,
        header={"Authorization": "Bearer " + reveal_token(options["token_dpapi"])})
    try:
        connection.settimeout(max(0.01, deadline - time.monotonic()))
        connection.send(json.dumps(payload, ensure_ascii=False))
        while time.monotonic() < deadline:
            connection.settimeout(max(0.01, deadline - time.monotonic()))
            raw = connection.recv()
            if not raw:
                raise RuntimeError("SnowLuma 连接已关闭")
            response = json.loads(raw)
            if not isinstance(response, dict) or response.get("echo") != echo:
                continue
            if response.get("status") != "ok" or response.get("retcode") != 0:
                raise RuntimeError("SnowLuma 拒绝发送，请检查令牌、好友关系或群权限")
            return
        raise TimeoutError("等待 SnowLuma 发送回执超时")
    finally:
        connection.close(timeout=0)


def notify_result(options, text, report=lambda message: None):
    if not options.get("enabled"):
        return
    def send():
        try:
            send_notification(options, text)
            logging.info("QQ 结果通知已发送")
            report("QQ 结果通知已发送")
        except Exception:
            # 不记录底层异常，避免连接库将令牌或服务端消息带入日志。
            logging.warning("QQ 通知失败或回执超时，请检查 QQ、SnowLuma 和通知设置；不会自动重发")
            report("QQ 通知失败或回执超时，请检查连接、令牌和权限；不会自动重发")
    threading.Thread(target=send, name="qq-notify", daemon=True).start()


from .storage import JsonStore


def validate_saved(document):
    if isinstance(document, dict):
        document.setdefault("mention_id", "")
    if (not isinstance(document, dict) or set(document) != set(DEFAULTS)
            or type(document.get("enabled")) is not bool
            or any(not isinstance(document[key], str) for key in DEFAULTS if key != "enabled")):
        raise ValueError("QQ 通知配置格式无效")
    return document


class NotificationService:
    def __init__(self, data):
        self.store = JsonStore(data / "notifications.json", lambda: DEFAULTS, validate_saved)
        self.lock = threading.RLock()
        self.message = "QQ 通知尚未发送"

    def load(self):
        saved = self.store.read()
        document = saved["document"]
        return dict(document={key: value for key, value in document.items() if key != "token_dpapi"},
                    revision=saved["revision"], token_saved=bool(document["token_dpapi"]))

    def options(self, document, token):
        if (not isinstance(document, dict) or set(document) != set(DEFAULTS) - {"token_dpapi"}
                or not isinstance(token, str) or any(c in token for c in "\r\n")):
            raise ValueError("QQ 通知配置无效，令牌不能含换行符")
        options = dict(document, token_dpapi=protect_token(token.strip()) if token.strip()
                       else self.store.read()["document"]["token_dpapi"])
        validate_saved(options)
        return options

    def save(self, document, revision, token):
        with self.store.lock:
            options = self.options(document, token)
            validate_notification(options)
            self.store.save(options, revision)
            return self.load()

    def status(self):
        with self.lock:
            return self.message

    def report(self, message):
        with self.lock:
            self.message = message

    def test(self, document, token):
        options = self.options(document, token)
        options["enabled"] = True
        validate_notification(options)
        self.report("正在发送 QQ 测试通知…")
        notify_result(options, "【冒冒大王】QQ 结果通知测试", self.report)

    def result(self, name, message, rounds):
        progress = f"\n已完成：{rounds} 轮" if rounds is not None else ""
        self.send(f"【冒冒大王】{name}\n{message[:1500]}{progress}")

    def chat(self, message):
        self.send(f"【冒冒大王 · 交易平台消息】\n{message}")

    def guard(self, message):
        self.send(f"【冒冒大王 · 游戏守护】\n{message[:1500]}")

    def send(self, text):
        try:
            options = self.store.read()["document"]
            if options["enabled"]:
                self.report("正在发送 QQ 通知…")
                notify_result(options, text, self.report)
        except Exception:
            self.report("QQ 通知配置读取失败，请检查通知设置")
            logging.warning("QQ 通知配置读取失败，任务结果不受影响")
