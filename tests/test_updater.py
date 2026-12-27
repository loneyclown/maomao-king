import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from urllib.request import OpenerDirector, Request
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from maomao.updater import UpdateService, _LazyHTTPSHandler, file_matches, http_url, launch_installer, open_url, verify_manifest, version
from maomao.version import VERSION
from maomao.ui.bridge import Bridge
from tools.update_server import UpdateHandler
from tools import update_release


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = Ed25519PrivateKey.generate()
        self.public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.package = b"test installer content"
        major, minor, patch_number = version(VERSION)
        next_version = f"{major}.{minor}.{patch_number + 1}"
        self.manifest = dict(version=next_version, filename=f"MaoMaoKing-{next_version}-Setup.exe",
                             size=len(self.package), sha256=hashlib.sha256(self.package).hexdigest(), notes="测试更新")
        self.service = UpdateService(self.root)
        self.service.public_key = self.public
        self.addCleanup(self.service.close)

    def signed(self, manifest=None, key=None):
        payload = json.dumps(self.manifest if manifest is None else manifest).encode()
        return json.dumps(dict(payload=base64.b64encode(payload).decode(),
                               signature=base64.b64encode((key or self.key).sign(payload)).decode())).encode()

    def test_numeric_versions_and_url_validation(self):
        self.assertGreater(version("1.10.0"), version("1.9.0"))
        for value in ("1.02.0", "1.0", "../1.0.0", "1.0.0;exit", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                version(value)
        for value in ("file:///C:/secret", "javascript:alert(1)", "http://a:70000", "http://u:p@host/", "http://a/\n"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                http_url(value)

    def test_http_does_not_initialize_broken_https_certificate_environment(self):
        response = Mock(url="http://127.0.0.1:8765/latest.json")
        with patch("ssl._create_default_https_context", side_effect=FileNotFoundError(2, "No such file or directory")) as context:
            with patch.object(OpenerDirector, "open", return_value=response):
                self.assertIs(open_url(response.url), response)
            context.assert_not_called()
            request = Request("https://127.0.0.1/latest.json")
            request.timeout = 15
            with self.assertRaises(FileNotFoundError):
                _LazyHTTPSHandler().https_open(request)
            context.assert_called_once()

    def test_failure_logs_full_trace_and_identifies_stage(self):
        def fail():
            raise FileNotFoundError(2, "No such file or directory", "missing-resource")
        self.service.phase = "checking"
        with self.assertLogs(level="ERROR") as logs:
            self.service._work(fail)
        self.assertIn("检查更新失败", self.service.message)
        self.assertIn("missing-resource", self.service.message)
        self.assertIn("Traceback", logs.output[0])
        self.assertIn("FileNotFoundError", logs.output[0])

    def test_signed_manifest_rejects_tampering_wrong_key_and_unsafe_content(self):
        self.assertEqual(verify_manifest(self.signed(), self.public), self.manifest)
        envelope = json.loads(self.signed())
        envelope['payload'] = base64.b64encode(b'{"version":"9.0.0"}').decode()
        for raw in (json.dumps(envelope).encode(), self.signed(key=Ed25519PrivateKey.generate()), b"x" * 256_001):
            with self.assertRaises(ValueError):
                verify_manifest(raw, self.public)
        for changes in ({"size": 0}, {"size": True}, {"sha256": "bad"}, {"filename": "../secret"},
                        {"size": 513 * 1024 * 1024}, {"version": "../../bad"}, {"notes": []}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify_manifest(self.signed(dict(self.manifest, **changes)), self.public)

    def wait_worker(self):
        self.service.worker.join(timeout=5)
        self.assertFalse(self.service.worker.is_alive())

    def test_check_download_and_address_change_preserve_user_files(self):
        config = self.root / "guard.json"
        config.write_text("unchanged")
        with patch("maomao.updater.open_url", return_value=io.BytesIO(self.signed())):
            self.service.check()
            self.wait_worker()
        self.assertEqual(self.service.status()["phase"], "available")
        with patch("maomao.updater.open_url", return_value=io.BytesIO(self.package)):
            self.service.download()
            self.wait_worker()
        self.assertEqual(self.service.status()["phase"], "ready")
        self.assertTrue(file_matches(self.service.ready, self.manifest))
        self.service.save(" http://10.0.0.5:8888/ ")
        self.assertIsNone(self.service.ready)
        self.assertIsNone(self.service.manifest)
        self.assertEqual(UpdateService(self.root).status()["base_url"], "http://10.0.0.5:8888")
        self.assertEqual(config.read_text(), "unchanged")
        self.assertEqual(self.service.public_key, self.public)

    def test_old_release_is_not_offered(self):
        with patch("maomao.updater.open_url", return_value=io.BytesIO(self.signed(dict(self.manifest, version="1.0.1", filename="MaoMaoKing-1.0.1-Setup.exe")))):
            self.service.check()
            self.wait_worker()
        self.assertEqual(self.service.phase, "latest")
        self.assertIsNone(self.service.manifest)

    def test_failed_checks_and_downloads_never_become_installable(self):
        with patch("maomao.updater.open_url", side_effect=OSError("network unavailable")):
            self.service.check()
            self.wait_worker()
        self.assertEqual(self.service.phase, "error")
        for content in (b"short", self.package + b"extra", b"x" * len(self.package)):
            self.service.manifest = self.manifest
            with patch("maomao.updater.open_url", return_value=io.BytesIO(content)):
                self.service.download()
                self.wait_worker()
            self.assertEqual(self.service.phase, "error")
            self.assertIsNone(self.service.ready)
            self.assertEqual(list(self.service.directory.glob("*.part")), [])
            self.assertEqual(list(self.service.directory.glob("*.exe")), [])

    def test_cancellation_removes_partial_download_and_blocks_later_operations(self):
        self.service.manifest = self.manifest
        response = io.BytesIO(self.package)
        def read(_):
            self.service.stop.set()
            return response.getvalue()
        stream = Mock(__enter__=Mock(), __exit__=Mock(return_value=False))
        stream.__enter__.return_value = Mock(read=read)
        with patch("maomao.updater.open_url", return_value=stream):
            self.service._download()
        self.assertIsNone(self.service.ready)
        self.assertFalse(list(self.service.directory.glob("*.part")))
        with self.assertRaises(ValueError):
            self.service.save("http://127.0.0.1:1")

    def test_install_rechecks_disk_and_requires_installed_app(self):
        self.service.manifest = self.manifest
        self.service.ready = self.root / "Setup.exe"
        self.service.ready.write_bytes(self.package)
        with patch.object(self.service, "installable", return_value=False), self.assertRaises(ValueError):
            self.service.prepare_install()
        self.service.ready.write_bytes(b"tampered")
        with patch.object(self.service, "installable", return_value=True), self.assertRaises(ValueError):
            self.service.prepare_install()
        self.assertIsNone(self.service.pending)
        with patch("maomao.updater.subprocess.Popen") as spawn, self.assertRaises(ValueError):
            launch_installer(self.service.ready, self.manifest, self.root)
        spawn.assert_not_called()

    def test_wait_helper_is_encoded_and_revalidates_before_running_installer(self):
        package = self.root / "update's installer.exe"
        package.write_bytes(self.package)
        with patch("maomao.updater.subprocess.Popen") as spawn:
            launch_installer(package, self.manifest, self.root)
        command = spawn.call_args.args[0]
        script = base64.b64decode(command[-1]).decode("utf-16le")
        self.assertIn("update''s installer.exe", script)
        self.assertLess(script.index("WaitForExit"), script.index("Get-FileHash"))
        self.assertLess(script.index("Get-FileHash"), script.index("$setupProcess=Start-Process"))
        self.assertIn("$setupProcess.ExitCode -ne 0", script)

    def test_failed_stop_does_not_schedule_installation(self):
        bridge = Bridge.__new__(Bridge)
        bridge._updater = self.service
        bridge._stop_all = Mock(side_effect=RuntimeError("stop failed"))
        self.service.ready = self.root / "Setup.exe"
        self.service.ready.write_bytes(self.package)
        self.service.manifest = self.manifest
        view = Mock(windows=[Mock()])
        with patch.dict("sys.modules", webview=view), patch.object(self.service, "installable", return_value=True):
            self.assertFalse(bridge.update_install()["ok"])
        self.assertIsNone(self.service.pending)
        view.windows[0].destroy.assert_not_called()

    def test_public_server_exposes_only_release_files(self):
        handler = UpdateHandler.__new__(UpdateHandler)
        handler.directory = str(self.root)
        handler.send_error = Mock()
        (self.root / "latest.json").write_bytes(self.signed())
        (self.root / "release.pem").write_text("private")
        with patch("http.server.SimpleHTTPRequestHandler.send_head", return_value="served"):
            for path in ("/", "/release.pem", "/../release.pem", "/%2e%2e/release.pem", "/latest.tmp"):
                handler.path = path
                self.assertIsNone(handler.send_head())
            handler.path = "/latest.json"
            self.assertEqual(handler.send_head(), "served")

    def test_changed_ip_changes_both_check_and_package_download(self):
        self.service.save("http://192.0.2.10:8765")
        with patch("maomao.updater.open_url", return_value=io.BytesIO(self.signed())) as request:
            self.service.check()
            self.wait_worker()
        request.assert_called_once_with("http://192.0.2.10:8765/latest.json")
        with patch("maomao.updater.open_url", return_value=io.BytesIO(self.package)) as request:
            self.service.download()
            self.wait_worker()
        request.assert_called_once_with("http://192.0.2.10:8765/" + self.manifest["filename"])

    def test_publisher_reuses_key_checks_version_and_does_not_overwrite_same_version(self):
        (self.root / "maomao").mkdir()
        config_path = self.root / "maomao/update_config.json"
        config_path.write_text(json.dumps(dict(base_url="http://127.0.0.1:8765", public_key="")))
        installer, notes = self.root / "Setup.exe", self.root / "notes.txt"
        installer.write_bytes(self.package)
        notes.write_text("release notes")
        with patch.object(update_release, "ROOT", self.root), patch("builtins.print"):
            update_release.initialize()
            original_key = (self.root / ".update-private/release.pem").read_bytes()
            update_release.initialize("http://192.0.2.50:8765")
            self.assertEqual((self.root / ".update-private/release.pem").read_bytes(), original_key)
            with patch("win32api.GetFileVersionInfo", return_value=dict(FileVersionMS=65536, FileVersionLS=65536)):
                with self.assertRaisesRegex(ValueError, "安装包版本"):
                    update_release.publish(installer, notes)
            parts = version(update_release.VERSION)
            info = dict(FileVersionMS=(parts[0] << 16) | parts[1], FileVersionLS=parts[2] << 16)
            with patch("win32api.GetFileVersionInfo", return_value=info):
                update_release.publish(installer, notes)
                published = self.root / "update-server/latest.json"
                original = published.read_bytes()
                manifest = verify_manifest(original, json.loads(config_path.read_text())["public_key"])
                self.assertEqual(manifest["sha256"], hashlib.sha256(self.package).hexdigest())
                installer.write_bytes(b"different content")
                with self.assertRaisesRegex(ValueError, "同版本安装包"):
                    update_release.publish(installer, notes)
                self.assertEqual(published.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
