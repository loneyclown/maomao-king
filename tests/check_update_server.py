"""Download and verify a real installer via loopback or --base-url; never execute it."""
import argparse
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maomao.updater import UpdateService, file_matches, open_url, settings
from tools.update_server import UpdateHandler


def check_server(address):
    address = settings({'base_url': address})['base_url']
    for path, codes in (("/", (404,)), ("/.update-private/release.pem", (404,)),
                        ("/../README.md", (400, 404)), ("/latest.tmp", (404,))):
        try:
            with open_url(address + path):
                raise AssertionError("Public server exposed " + path)
        except HTTPError as error:
            assert error.code in codes, (path, error.code)
    with tempfile.TemporaryDirectory(prefix="maomao-update-") as data:
        service = UpdateService(Path(data))
        try:
            service.save(address)
            with patch("maomao.updater.VERSION", "0.0.0"):
                service.check()
                service.worker.join(20)
                assert service.phase == "available", service.status()
                service.download()
                for _ in range(40):
                    service.worker.join(15)
                    if not service.worker.is_alive():
                        break
                    print(f"Download: {service.received}/{service.manifest['size']} bytes", flush=True)
            assert service.phase == "ready", service.status()
            assert file_matches(service.ready, service.manifest)
            print("Signed real-installer download passed:", service.manifest["version"], service.manifest["size"], "bytes")
        finally:
            service.close()
            if service.worker:
                service.worker.join(17)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url')
    args = parser.parse_args()
    if args.base_url:
        check_server(args.base_url)
        return
    directory = ROOT / "update-server"
    assert (directory / "latest.json").is_file(), "Publish a release first"
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(UpdateHandler, directory=str(directory))) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            check_server(f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
            worker.join(5)


if __name__ == "__main__":
    main()
