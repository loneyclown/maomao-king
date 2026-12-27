"""Action definitions and a single explicitly started recorder."""
import json
from pathlib import Path

from ..storage import JsonStore
from .model import KEY_LABELS, validate
from .recording import Recorder


class ActionService:
    def __init__(self,data,gate):
        self.store=JsonStore(data/"actions.json",
                             lambda:json.loads(Path(__file__).with_name("defaults.json").read_text(encoding="utf-8")),
                             validate)
        self.recorder=Recorder(gate)

    def load(self):
        return dict(self.store.read(),key_labels=KEY_LABELS)

    def save(self,document,revision):
        result=self.store.save(document,revision)
        return dict(result,key_labels=KEY_LABELS)
