import json
from pathlib import Path
import tempfile
import threading
import unittest

from tools.memory_calibration import CaptureCancelled, capture, changed_spans


class Reader:
    process_identity = (123, 456.0)
    base = 0x140000000

    def __init__(self, raw):
        self.raw = raw

    def checkpoint(self):
        pass

    def read(self, address, size):
        return self.raw[address-0x10000:address-0x10000+size]


class MemoryCalibrationTests(unittest.TestCase):
    def test_changed_pages_merge_and_preserve_partial_tail(self):
        original = bytes(4096*4+3)
        raw = bytearray(original)
        raw[4096] = raw[8192] = raw[-1] = 1
        self.assertEqual(changed_spans(bytes(raw), original), [(4096, 8192), (16384, 3)])
        self.assertEqual(changed_spans(original, original), [])
        self.assertEqual(changed_spans(b'abc', None), [(0, 3)])

    def test_snapshot_delta_reconstructs_and_rejects_other_process(self):
        with tempfile.TemporaryDirectory() as temp:
            base, delta = Path(temp)/'base', Path(temp)/'delta'
            reader = Reader(bytes(4096*3))
            regions = [(0x10000, 0x10000+len(reader.raw))]
            progress = lambda *args: None
            capture(reader, base, 'idle', threading.Event(), progress, regions=regions)
            reader.raw = reader.raw[:4096]+b'X'+reader.raw[4097:]
            result = capture(reader, delta, 'right', threading.Event(), progress, baseline=base, regions=regions)
            self.assertTrue(result['complete'])
            self.assertEqual(result['saved_bytes'], 4096)
            restored = bytearray((base/'memory.bin').read_bytes())
            data = (delta/'memory.bin').read_bytes()
            for row in map(json.loads, (delta/'index.jsonl').read_text().splitlines()):
                start = row['address']-0x10000
                restored[start:start+row['size']] = data[row['offset']:row['offset']+row['size']]
            self.assertEqual(bytes(restored), reader.raw)
            reader.process_identity = (124, 457.0)
            with self.assertRaises(ValueError):
                capture(reader, Path(temp)/'wrong', 'wrong', threading.Event(), progress, baseline=base, regions=regions)
            self.assertFalse((Path(temp)/'wrong').exists())

    def test_cancelled_snapshot_is_not_complete(self):
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp)/'cancelled'
            stop = threading.Event()
            stop.set()
            with self.assertRaises(CaptureCancelled):
                capture(Reader(bytes(4096)), destination, 'idle', stop, lambda *args: None,
                        regions=[(0x10000, 0x11000)])
            meta = json.loads((destination/'metadata.json').read_text(encoding='utf-8'))
            self.assertFalse(meta['complete'])
            self.assertIn('error', meta)


if __name__ == '__main__':
    unittest.main()
