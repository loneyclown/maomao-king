"""Serve only signed manifests and versioned installers, never the project directory."""
import argparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from urllib.parse import urlsplit


class UpdateHandler(SimpleHTTPRequestHandler):
    def send_head(self):
        path = urlsplit(self.path).path
        if not re.fullmatch(r"/(latest\.json|MaoMaoKing-\d+\.\d+\.\d+-Setup\.exe)", path):
            self.send_error(404)
            return None
        target = Path(self.directory, path[1:]).resolve()
        if target.parent != Path(self.directory).resolve() or not target.is_file():
            self.send_error(404)
            return None
        return super().send_head()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    directory = Path(__file__).resolve().parents[1] / "update-server"
    if not (directory / "latest.json").is_file():
        parser.error("Publish a release with update_release.py first")
    from functools import partial
    with ThreadingHTTPServer((args.bind, args.port), partial(UpdateHandler, directory=str(directory))) as server:
        print(f"Update server on {args.bind}:{args.port}; Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
