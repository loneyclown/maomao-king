"""Initialize signing keys, then publish a signed full-installer release."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from maomao.updater import settings, verify_manifest, version
from maomao.version import VERSION


def initialize(base_url=None):
    config_path = ROOT / "maomao/update_config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if base_url:
        config["base_url"] = settings({"base_url": base_url})["base_url"]
    private_path = ROOT / ".update-private/release.pem"
    if private_path.exists():
        key = serialization.load_pem_private_key(private_path.read_bytes(), password=None)
    else:
        if config["public_key"]:
            raise ValueError("已有公钥但私钥缺失，请从备份恢复私钥，不能重新生成后继续发布")
        key = Ed25519PrivateKey.generate()
        private_path.parent.mkdir(parents=True, exist_ok=True)
        with private_path.open("xb") as stream:
            stream.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    public_key = base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")
    if config["public_key"] and config["public_key"] != public_key:
        raise ValueError("发布私钥与客户端公钥不匹配")
    config["public_key"] = public_key
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print("Signing initialized. Back up .update-private/release.pem privately; never publish it.")


def publish(installer, notes_file, release_version=VERSION):
    version(release_version)
    config = json.loads((ROOT / "maomao/update_config.json").read_text(encoding="utf-8"))
    key = serialization.load_pem_private_key((ROOT / ".update-private/release.pem").read_bytes(), password=None)
    installer = Path(installer)
    import win32api
    info = win32api.GetFileVersionInfo(str(installer.resolve()), "\\")
    actual_version = (info["FileVersionMS"] >> 16, info["FileVersionMS"] & 65535,
                      info["FileVersionLS"] >> 16, info["FileVersionLS"] & 65535)
    if actual_version != (*version(release_version), 0):
        raise ValueError("安装包版本与源码版本不同，请先运行 build.ps1 重新打包")
    with installer.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    filename = f"MaoMaoKing-{release_version}-Setup.exe"
    manifest = dict(version=release_version, filename=filename,
                    size=installer.stat().st_size, sha256=digest,
                    notes=Path(notes_file).read_text(encoding="utf-8-sig"))
    payload = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    envelope = json.dumps(dict(payload=base64.b64encode(payload).decode("ascii"),
                               signature=base64.b64encode(key.sign(payload)).decode("ascii"))).encode("utf-8")
    verify_manifest(envelope, config["public_key"])
    directory = ROOT / "update-server"
    directory.mkdir(exist_ok=True)
    target = directory / filename
    if target.exists():
        with target.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("同版本安装包已存在且内容不同，请先提升版本号并重新打包")
    else:
        temporary = target.with_suffix(".tmp")
        try:
            shutil.copyfile(installer, temporary)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    temporary = directory / "latest.tmp"
    temporary.write_bytes(envelope)
    temporary.replace(directory / "latest.json")
    print(f"Published {release_version} to {directory}; manifest written last.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("--base-url")
    release = sub.add_parser("publish")
    release.add_argument("--installer", default=str(ROOT / "dist/MaoMaoKing-Setup.exe"))
    release.add_argument("--notes-file", required=True)
    args = parser.parse_args()
    if args.command == "init":
        initialize(args.base_url)
    else:
        publish(args.installer, args.notes_file)


if __name__ == "__main__":
    main()
