"""Signed full-installer updates; user data stays outside the installation."""
import base64
import hashlib
from http.client import HTTPSConnection
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from urllib.parse import urlsplit
from urllib.request import AbstractHTTPHandler, HTTPSHandler, build_opener

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .storage import JsonStore
from .version import VERSION
from .windows.process import external_process_environment


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", value):
        raise ValueError("版本号必须是三段数字，例如 1.0.2")
    return tuple(map(int, value.split(".")))


def http_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) <= 32 for c in value):
        raise ValueError("更新地址格式无效")
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("更新地址须为 HTTP 或 HTTPS 地址，不能包含账号、密码或片段")
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError("更新地址端口无效")
    return value


def settings(document):
    value = http_url(document["base_url"].strip().rstrip("/"))
    if urlsplit(value).query:
        raise ValueError("请填写服务器根地址，不要带查询参数或 latest.json")
    return {"base_url": value}


def verify_manifest(raw, public_key):
    if len(raw) > 256_000:
        raise ValueError("版本说明过大")
    try:
        envelope = json.loads(raw)
        payload = base64.b64decode(envelope["payload"], validate=True)
        signature = base64.b64decode(envelope["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key, validate=True)).verify(signature, payload)
    except (InvalidSignature, ValueError, TypeError, KeyError) as error:
        raise ValueError("发布签名校验失败，已拒绝更新") from error
    manifest = json.loads(payload)
    version(manifest["version"])
    if manifest["filename"] != "MaoMaoKing-" + manifest["version"] + "-Setup.exe":
        raise ValueError("安装包文件名无效")
    if type(manifest["size"]) is not int or not 0 < manifest["size"] <= 512 * 1024 * 1024:
        raise ValueError("安装包大小无效或超过 512 MiB")
    if not isinstance(manifest["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", manifest["sha256"]):
        raise ValueError("安装包校验值无效")
    if not isinstance(manifest["notes"], str) or len(manifest["notes"]) > 16_000:
        raise ValueError("更新说明无效")
    return manifest


class _LazyHTTPSHandler(HTTPSHandler):
    def __init__(self):
        # HTTP 检查不应依赖本机证书环境；HTTPSConnection 连接时仍创建默认验证上下文。
        AbstractHTTPHandler.__init__(self)

    def https_open(self, request):
        return self.do_open(HTTPSConnection, request)


def open_url(url):
    response = build_opener(_LazyHTTPSHandler()).open(http_url(url), timeout=15)
    try:
        http_url(response.url)
        if urlsplit(url).scheme == "https" and urlsplit(response.url).scheme != "https":
            raise ValueError("拒绝从 HTTPS 降级下载")
        return response
    except Exception:
        response.close()
        raise


def file_matches(path, manifest):
    if not path.is_file() or path.stat().st_size != manifest["size"]:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == manifest["sha256"]


class UpdateService:
    def __init__(self, data):
        config = json.loads(Path(__file__).with_name("update_config.json").read_text(encoding="utf-8"))
        self.public_key = config["public_key"]
        self.store = JsonStore(Path(data) / "updates.json", lambda: {"base_url": config["base_url"]}, settings)
        self.directory = Path(data) / "updates"
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.worker = self.timer = None
        self.manifest = self.ready = self.pending = None
        self.phase, self.message, self.received = "idle", "尚未检查更新", 0

    def installable(self):
        return bool(getattr(sys, "frozen", False) and (Path(sys.executable).parent / "unins000.exe").is_file())

    def status(self):
        with self.lock:
            return dict(version=VERSION, base_url=self.store.read()["document"]["base_url"],
                        phase=self.phase, message=self.message, received=self.received,
                        release=dict(self.manifest) if self.manifest else None,
                        installable=self.installable(), configured=bool(self.public_key))

    def save(self, base_url):
        with self.lock:
            self._require_idle()
            self.store.save({"base_url": base_url}, self.store.read()["revision"])
            self.manifest = self.ready = None
            self.phase, self.message = "idle", "地址已保存，请检查更新"
        return self.status()

    def _require_idle(self):
        if self.stop.is_set() or self.pending:
            raise ValueError("应用正在退出")
        if self.worker and self.worker.is_alive():
            raise ValueError("更新操作进行中，请稍候")

    def _run(self, phase, operation):
        with self.lock:
            self._require_idle()
            if not self.public_key:
                raise ValueError("尚未配置发布公钥，请先初始化发布工具并重新打包")
            self.phase, self.message = phase, "正在检查更新…" if phase == "checking" else "正在下载…"
            self.worker = threading.Thread(target=self._work, args=(operation,), daemon=True, name="updater")
            self.worker.start()

    def _work(self, operation):
        stage = "检查更新" if self.phase == "checking" else "下载安装包"
        try:
            operation()
        except Exception as error:
            with self.lock:
                self.ready = None
                self.phase, self.message = "error", f"{stage}失败：{type(error).__name__}: {error}；完整原因见 logs/app.log"
            logging.exception("%s", self.message)

    def check(self):
        self._run("checking", self._check)

    def _check(self):
        url = self.store.read()["document"]["base_url"] + "/latest.json"
        with open_url(url) as response:
            manifest = verify_manifest(response.read(256_001), self.public_key)
        if self.stop.is_set():
            return
        with self.lock:
            self.ready = None
            self.received = 0
            self.manifest = manifest if version(manifest["version"]) > version(VERSION) else None
            self.phase = "available" if self.manifest else "latest"
            self.message = "发现新版本 " + manifest["version"] if self.manifest else "当前已是最新版本"
        logging.info("更新检查：%s", self.message)

    def download(self):
        with self.lock:
            if not self.manifest:
                raise ValueError("请先检查更新")
            self._run("downloading", self._download)

    def _download(self):
        manifest = dict(self.manifest)
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.directory / ("MaoMaoKing-" + manifest["version"] + "-Setup.exe")
        temp = target.with_suffix(".part")
        self.received = 0
        try:
            url = self.store.read()["document"]["base_url"] + "/" + manifest["filename"]
            with open_url(url) as response, temp.open("wb") as stream:
                while not self.stop.is_set():
                    block = response.read(128 * 1024)
                    if not block:
                        break
                    with self.lock:
                        self.received += len(block)
                        if self.received > manifest["size"]:
                            raise ValueError("下载内容超过声明大小")
                    stream.write(block)
            if self.stop.is_set():
                return
            if not file_matches(temp, manifest):
                raise ValueError("安装包大小或 SHA-256 校验失败")
            temp.replace(target)
            with self.lock:
                self.ready = target
                self.phase, self.message = "ready", "下载完成，签名与文件校验通过"
            logging.info("更新安装包已验证：%s", manifest["version"])
        finally:
            temp.unlink(missing_ok=True)

    def prepare_install(self):
        with self.lock:
            self._require_idle()
            if not self.installable():
                raise ValueError("仅安装版支持重启更新；便携版或源码运行请手动安装")
            if not self.ready or not self.manifest or not file_matches(self.ready, self.manifest):
                raise ValueError("安装包未就绪或已变化，请重新下载")
            self.pending = (self.ready, dict(self.manifest))

    def start(self):
        def poll():
            while not self.stop.is_set():
                try:
                    with self.lock:
                        if self.phase not in ("downloading", "ready"):
                            self.check()
                except (ValueError, OSError) as error:
                    with self.lock:
                        self.message = str(error)
                if self.stop.wait(4 * 60 * 60):
                    break
        self.timer = threading.Thread(target=poll, daemon=True, name="update-check")
        self.timer.start()

    def close(self):
        self.stop.set()
        if self.timer:
            self.timer.join(timeout=1)
        if self.worker:
            self.worker.join(timeout=1)


def launch_installer(path, manifest, data):
    """A separate Windows process waits for all application files to be released."""
    if not file_matches(path, manifest):
        raise ValueError("退出前安装包校验失败")
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    app = Path(sys.executable)
    arguments = subprocess.list2cmdline(["/SILENT", "/NORESTART", "/DIR=" + str(app.parent),
                                       "/LOG=" + str(Path(data) / "updates" / "install.log")])
    script = f"""$ErrorActionPreference='Stop'
try {{
    $parentProcess=Get-Process -Id {os.getpid()} -ErrorAction SilentlyContinue
    if ($parentProcess -and !$parentProcess.WaitForExit(120000)) {{ throw 'Application exit timed out' }}
    if ((Get-Item -LiteralPath {quote(path)}).Length -ne {manifest['size']}) {{ throw 'Installer size changed' }}
    if ((Get-FileHash -LiteralPath {quote(path)} -Algorithm SHA256).Hash -ne {quote(manifest['sha256'])}) {{ throw 'Installer hash changed' }}
    $setupProcess=Start-Process -FilePath {quote(path)} -ArgumentList {quote(arguments)} -Wait -PassThru -WindowStyle Hidden
    if ($setupProcess.ExitCode -ne 0) {{ throw ('Installer failed: '+$setupProcess.ExitCode) }}
    Start-Process -FilePath {quote(app)} -WorkingDirectory {quote(data)}
}} catch {{
    $_ | Out-String | Add-Content -LiteralPath {quote(Path(data) / 'updates' / 'update-error.log')} -Encoding UTF8
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show('更新未完成，请查看更新目录的 install.log / update-error.log，并手动重新安装。','冒冒大王') | Out-Null
    exit 1
}}
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with external_process_environment() as environment:
        subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                         creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True, env=environment)
