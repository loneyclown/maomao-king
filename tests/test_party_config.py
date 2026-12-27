from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, MagicMock

from maomao.party.config import store, require, validate
from maomao.ui.bridge import Bridge


class PartyConfigTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store=store(Path(self.directory.name))
        self.config=dict(version=1,game_exe=__file__,baseline=dict(width=1920,height=1080,dpi=96),
                         point=dict(x=534,y=743))

    def test_requires_user_calibration_and_persists_it(self):
        with self.assertRaisesRegex(ValueError,'准心标定'):require(self.store.read()['document'])
        saved=self.store.save(self.config,'')
        self.assertEqual(store(Path(self.directory.name)).read(),saved)
        self.assertEqual(require(saved['document'],__file__)['point'],dict(x=534,y=743))
        with self.assertRaisesRegex(ValueError,'EXE已变化'):require(saved['document'],'different.exe')

    def test_invalid_points_and_baselines_are_rejected(self):
        for point in (dict(x=-1,y=0),dict(x=1920,y=0),dict(x=True,y=0),dict(x=1.2,y=0)):
            with self.assertRaises(ValueError):validate(dict(self.config,point=point))
        with self.assertRaises(ValueError):validate(dict(self.config,baseline=None))

    def test_capture_and_save_never_send_game_input(self):
        host=Bridge.__new__(Bridge)
        host._automation=Mock(party_entry=self.store)
        host._automation.lock=MagicMock()
        host._guard=Mock()
        host._guard.get_config.return_value=dict(config=dict(game_exe=__file__))
        host._actions=Mock()
        host._actions.capture.return_value=dict(ok=True,data=dict(image='image',baseline=self.config['baseline']))
        self.assertTrue(host.party_entry_capture(True)['ok'])
        self.assertTrue(host.party_entry_save(self.config,'')['ok'])
        host._actions.capture.assert_called_once_with(__file__,True)
        host._automation.start_escape.assert_not_called()
        host._automation._run_escape.assert_not_called()
        host._actions.run.assert_not_called()


if __name__=='__main__':unittest.main()
