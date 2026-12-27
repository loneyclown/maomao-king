"""Build-time smoke check executed inside the frozen application."""
import json
from pathlib import Path
import traceback


def check_external_process():
    import os
    import subprocess
    import win32api
    from .windows.process import external_process_environment

    script = '''Add-Type 'using System.Runtime.InteropServices; using System.Text;
public class DllSearchProbe {
[DllImport("kernel32.dll", CharSet=CharSet.Unicode)]
public static extern uint GetDllDirectory(uint size, StringBuilder buffer);
}'
$buffer = New-Object System.Text.StringBuilder 32768
[DllSearchProbe]::GetDllDirectory(32768, $buffer) | Out-Null
if ($buffer.Length -ne 0) { throw ('Inherited bundle DLL directory: ' + $buffer) }
'''
    original = win32api.GetDllDirectory()
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    with external_process_environment() as environment:
        result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', script],
                                env=environment, creationflags=subprocess.CREATE_NO_WINDOW,
                                capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode(errors='replace')
    assert win32api.GetDllDirectory() == original, 'Parent DLL search directory not restored'


def check_http():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading
    from .updater import open_url

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'update-http-check')

        def log_message(self, *args):
            pass

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with open_url(f'http://127.0.0.1:{server.server_port}/latest.json') as response:
                assert response.read() == b'update-http-check', 'Packaged HTTP update request failed'
        finally:
            server.shutdown()
            worker.join(timeout=2)


def check_https():
    from datetime import datetime, timedelta, timezone
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from ipaddress import ip_address
    import os
    import ssl
    import tempfile
    import threading
    from urllib.error import URLError
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    from .updater import open_url

    context = ssl.create_default_context()
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'maomao-build-check')])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address('127.0.0.1'))]), critical=False)
        .sign(key, hashes.SHA256()))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'update-https-check')

        def log_message(self, *args):
            pass

    with tempfile.TemporaryDirectory(prefix='maomao-tls-check-') as directory:
        cert_file, key_file = Path(directory) / 'cert.pem', Path(directory) / 'key.pem'
        cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(cert_file, key_file)
        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            server.socket = server_context.wrap_socket(server.socket, server_side=True)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            original_ca = os.environ.get('SSL_CERT_FILE')
            try:
                address = f'https://127.0.0.1:{server.server_port}/latest.json'
                try:
                    with open_url(address):
                        raise AssertionError('Untrusted HTTPS certificate accepted')
                except URLError as error:
                    assert isinstance(error.reason, ssl.SSLCertVerificationError), str(error)
                os.environ['SSL_CERT_FILE'] = str(cert_file)
                with open_url(address) as response:
                    assert response.read() == b'update-https-check', 'Packaged HTTPS request failed'
            finally:
                if original_ca is None:
                    os.environ.pop('SSL_CERT_FILE', None)
                else:
                    os.environ['SSL_CERT_FILE'] = original_ca
                server.shutdown()
                worker.join(timeout=2)


def check(result):
    try:
        from PIL import Image
        from opencc import OpenCC
        import webview.platforms.edgechromium
        from .vision import LocalOCR
        from .app import main
        from .trade.vision import image_asset
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from .updater import version

        root = Path(__file__).parent
        with Image.open(root / 'assets' / 'maomao.ico') as icon:
            assert {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)} <= icon.ico.sizes(), 'Missing application icon sizes'
            assert icon.convert('RGBA').getextrema()[3][0] == 0, 'Application icon lost transparency'
        assert version('1.0.2') > version('1.0.1')
        key = Ed25519PrivateKey.generate()
        key.public_key().verify(key.sign(b'update-check'), b'update-check')
        config = json.loads((root / 'update_config.json').read_text(encoding='utf-8'))
        assert config['base_url'] and config['public_key'], 'Missing update source or signing public key'
        assert (root / 'ui' / 'updates.js').is_file(), 'Missing update UI'
        check_http()
        check_https()
        check_external_process()
        assert (root / 'ui' / 'screenshot-selection.js').is_file(), 'Missing screenshot selector'
        for page in ('dashboard', 'settings', 'actions', 'attributes', 'trade', 'boss-drops', 'familiar', 'character-overview'):
            assert (root / 'ui' / f'{page}.html').is_file(), page
        for module in ('actions', 'attributes'):
            json.loads((root / module / 'defaults.json').read_text(encoding='utf-8'))
        from .attributes.library import familiar_templates
        assert len(familiar_templates()) == 37, 'Missing familiar option catalog'
        presets = json.loads((root / 'trade' / 'presets.json').read_text(encoding='utf-8'))
        assert presets, 'Missing trade presets'
        for preset in presets:
            for value in preset['script']['images'].values():
                image_asset(value)
        assert OpenCC('t2s').convert('龍') == '龙'
        assert LocalOCR().recognize(Image.new('RGB', (320, 96), 'white')) == []
        result.write_text('OK', encoding='utf-8')
    except Exception:
        result.write_text(traceback.format_exc(), encoding='utf-8')
        raise
