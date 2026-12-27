"""Atomic JSON documents with revision checks."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import threading


class JsonStore:
    def __init__(self, path, default, validate):
        self.path = Path(path)
        self.default, self.validate = default, validate
        self.lock = threading.RLock()

    def read(self):
        with self.lock:
            raw = self.path.read_bytes() if self.path.exists() else None
            if raw is not None and len(raw) > 30_000_000:
                raise ValueError("配置文件超过 30 MB")
            doc = json.loads(raw.decode("utf-8-sig")) if raw is not None else deepcopy(self.default())
            return {"document": self.validate(doc), "revision": hashlib.sha256(raw).hexdigest() if raw is not None else ""}

    def save(self, document, revision):
        with self.lock:
            if self.read()["revision"] != revision:
                raise ValueError("配置已变化，请重新读取")
            doc = self.validate(deepcopy(document))
            raw = json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            if len(raw) > 30_000_000:
                raise ValueError("配置文件超过 30 MB")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            try:
                temp.write_bytes(raw)
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)
            return self.read()
