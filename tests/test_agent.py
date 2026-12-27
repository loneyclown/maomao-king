import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from maomao import daily
from maomao.agent import move_x, ring_status, run_escape, wait_marker
from maomao.chat.native import SnapshotChanged
from maomao.party import escape_circuit, escape_map2
from maomao.party.escape_map3 import FLIGHT_MAPS
from maomao.vision import TextBox
from maomao.windows.desktop import Changed, Frame
from maomao.windows.keyboard import virtual_key
from tests.test_daily import intro, task


class AgentMarkerTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.position = dict(map_id=100, x=12, y=34)
        self.reader = Mock(process_identity=(2, 3))
        self.reader.position.return_value = self.position
        frame = Frame(Image.new("RGB", (100, 100)), (1, 2, 3), (0, 0, 100, 100), True)
        self.desktop = Mock(identity=frame.identity)
        self.desktop.frame.return_value = frame
        self.desktop.bounds.return_value = frame.bounds
        self.desktop.foreground.return_value = frame.foreground
        self.desktop.pause.side_effect = self.advance
        self.ocr = Mock()
        self.hit = TextBox("目 標", .92, (15, 25, 18, 9))
        self.ocr.recognize.return_value = [self.hit]

    def advance(self, seconds):
        self.now += seconds

    def watch(self, seconds=1):
        with patch("maomao.agent.time", SimpleNamespace(monotonic=lambda: self.now)):
            return wait_marker(self.desktop, self.reader, self.ocr, map_id=100,
                               region=[.1, .2, .5, .6], target="目標", seconds=seconds)

    def test_two_unique_frames_confirm(self):
        result = self.watch()
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["position"], self.position)
        self.assertEqual(result["marker"]["box"], self.hit.box)
        self.assertEqual(self.reader.position.call_count, 4)
        self.assertEqual(self.ocr.recognize.call_count, 2)
        args, kwargs = self.ocr.recognize.call_args
        self.assertEqual(args[0].size, (40, 40))
        self.assertEqual(kwargs["offset"], (10, 20))

    def test_other_map_during_ocr_resets_confirmation(self):
        self.reader.position.side_effect = [
            self.position, self.position,
            self.position, dict(map_id=200),
            self.position, self.position,
        ]
        self.assertEqual(self.watch(.75), dict(status="unconfirmed", map_id=100, saw_other_map=True))

    def test_duplicate_and_unknown_reset_confirmation(self):
        self.reader.position.side_effect = [
            self.position, self.position,
            SnapshotChanged(),
            self.position, self.position,
            self.position, self.position,
        ]
        self.ocr.recognize.side_effect = [[self.hit], [self.hit, self.hit], [self.hit]]
        self.assertEqual(self.watch(), dict(status="unconfirmed", map_id=100, saw_other_map=False))

    def test_wrong_process_fails_before_screenshot(self):
        self.reader.process_identity = (3, 4)
        with self.assertRaises(Changed):
            self.watch()
        self.desktop.frame.assert_not_called()


class AgentMovementTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.reader = Mock(process_identity=(2, 3))
        self.executor = Mock(expected=(1, 2, 3), clock=lambda: self.now)
        self.executor.wait.side_effect = self.advance
        self.inputs = []
        self.executor.key.side_effect = lambda key, down: self.inputs.append((key, down))
        self.executor.release_all.side_effect = lambda: self.inputs.append("release")

    def advance(self, seconds):
        self.now += seconds

    def move(self):
        return move_x(self.reader, self.executor, map_id=100, x=300, y=72, seconds=1)

    def test_move_releases_and_checks_again_after_inertia(self):
        self.reader.position.side_effect = [dict(map_id=100, x=x, y=72) for x in (200, 285, 330, 304, 297)]
        self.assertEqual(self.move()["position"]["x"], 297)
        self.assertEqual(self.inputs, [
            (virtual_key("right"), True), "release",
            (virtual_key("left"), True), "release", "release",
        ])

    def test_unsafe_position_stops_and_releases(self):
        start = dict(map_id=100, x=200, y=72)
        for position in (dict(start, map_id=101), dict(start, y=90), SnapshotChanged()):
            with self.subTest(position=position):
                self.inputs.clear()
                self.reader.position.side_effect = [start, position]
                with self.assertRaises((Changed, SnapshotChanged)):
                    self.move()
                self.assertEqual(self.inputs, [(virtual_key("right"), True), "release"])

    def test_focus_loss_during_wait_releases(self):
        self.reader.position.return_value = dict(map_id=100, x=200, y=72)
        self.executor.wait.side_effect = Changed()
        with self.assertRaises(Changed):
            self.move()
        self.assertEqual(self.inputs, [(virtual_key("right"), True), "release"])

    def test_timeout_never_reports_movement_complete(self):
        self.reader.position.return_value = dict(map_id=100, x=200, y=72)
        self.assertEqual(self.move()["status"], "unconfirmed")
        self.assertEqual(self.inputs, [(virtual_key("right"), True), "release"])


class AgentDailyTests(unittest.TestCase):
    def test_escape_map2_requires_confirmed_destination_and_releases_input(self):
        reader, executor = Mock(), Mock()
        with (patch.object(escape_circuit, "EscapeCircuit") as circuit,
              patch.object(escape_map2, "EscapeMap2") as route):
            verifier = circuit.return_value.wait_map
            verifier.side_effect = [escape_map2.MAP_ID, Changed("unexpected map")]
            with self.assertRaises(Changed):
                run_escape("escape-map2", reader, executor, None)
            self.assertEqual(verifier.call_args_list[0].args, (escape_map2.MAP_ID,))
            verifier.assert_called_with(FLIGHT_MAPS, previous=escape_map2.MAP_ID)
            route.return_value.run.assert_called_once_with()
            executor.release_all.assert_called_once_with()

    def test_escape_runs_one_circuit_using_saved_entry(self):
        reader, executor, entry = Mock(), Mock(), {"point": {"x": 10, "y": 20}}
        with patch.object(escape_circuit, "EscapeCircuit") as circuit:
            circuit.return_value.run.return_value = "returned to lobby"
            result = run_escape("escape", reader, executor, entry)
        circuit.return_value.run.assert_called_once_with(1)
        self.assertIs(executor.party_entry, entry)
        self.assertEqual(result, dict(status="ok", completed=1, map_id=escape_circuit.LOBBY_MAP,
                                      message="returned to lobby"))

    def test_ring_status_uses_actual_item_counts_and_rejects_unrelated_dialog(self):
        result = ring_status(task(2, 19, 3, 1)["menu"])
        self.assertEqual(result, dict(status="ok", phase="collect", ring=2, item="黑暗墜飾",
                                      required=50, owned=19, missing=31, remaining=3, resets=1))
        self.assertEqual(ring_status(intro(3, 1)["menu"]),
                         dict(status="ok", phase="accept", remaining=3, resets=1))
        self.assertEqual(ring_status(dict(dialog_type=0, text=daily.SUCCESS)),
                         dict(status="ok", phase="reward"))
        with self.assertRaises(Changed):
            ring_status(dict(dialog_type=0, text="unrelated"))


if __name__ == "__main__":
    unittest.main()
