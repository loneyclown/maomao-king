import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import psutil

from maomao.windows.process import external_process_environment, path_key, running_processes, terminate_processes


class ExternalProcessTests(unittest.TestCase):
    def test_dead_zero_thread_processes_do_not_count_as_additional_clients(self):
        path = str(Path.cwd()/'game.exe')
        dead = [Mock(info={'exe':path}) for _ in range(3)]
        for process in dead:
            process.num_threads.return_value = 0
        live = Mock(info={'exe':path})
        live.num_threads.return_value = 83
        vanished = Mock(info={'exe':path})
        vanished.num_threads.side_effect = psutil.NoSuchProcess(123)
        with patch('maomao.windows.process.psutil.process_iter', return_value=[*dead,live,vanished]):
            self.assertEqual(running_processes(path), [live])

    def test_two_real_clients_are_preserved_and_other_paths_are_excluded(self):
        path = str(Path.cwd()/'game.exe')
        first, second = Mock(info={'exe':path}), Mock(info={'exe':path})
        other = Mock(info={'exe':str(Path.cwd()/'other.exe')})
        first.num_threads.return_value = second.num_threads.return_value = 1
        with patch('maomao.windows.process.psutil.process_iter',return_value=[first,other,second]):
            self.assertEqual(running_processes(path),[first,second])
        other.num_threads.assert_not_called()

    def test_manual_end_targets_every_matching_path_in_the_current_session(self):
        path = Path.cwd() / 'game.exe'
        processes = {}
        for pid in (10001, 10002, 10003, 10004):
            process = Mock()
            process.name.return_value = 'Game.exe'
            process.exe.return_value = str(path)
            process.create_time.return_value = pid / 2
            processes[pid] = process
        processes[10003].exe.return_value = str(path.parent / 'other' / path.name)
        with patch('psutil.pids', return_value=list(processes)), \
                patch('psutil.Process', side_effect=processes.__getitem__), \
                patch('win32ts.ProcessIdToSessionId', side_effect=lambda pid: 2 if pid == 10004 else 1), \
                patch('maomao.windows.process.terminate_process', return_value=True) as terminate:
            self.assertEqual(terminate_processes(path), 2)
        self.assertEqual([call.args for call in terminate.call_args_list], [
            ((10001, 5000.5), path_key(path), 1), ((10002, 5001), path_key(path), 1)])

    def test_source_launch_does_not_change_dll_directory(self):
        with patch.object(sys, 'frozen', False, create=True), patch('win32api.SetDllDirectory') as set_directory:
            with external_process_environment() as environment:
                self.assertIsNone(environment)
            set_directory.assert_not_called()

    def test_frozen_child_excludes_bundle_paths_and_parent_is_restored_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundled = root / '_internal'
            system = root / 'system'
            paths = os.pathsep.join([str(bundled), str(bundled / 'cv2'), str(system)])
            with patch.object(sys, 'frozen', True, create=True), patch.object(sys, '_MEIPASS', str(bundled), create=True), \
                    patch.dict(os.environ, PATH=paths), patch('win32api.GetDllDirectory', return_value=str(bundled)), \
                    patch('win32api.SetDllDirectory') as set_directory:
                with self.assertRaisesRegex(OSError, 'spawn failed'):
                    with external_process_environment() as environment:
                        set_directory.assert_called_once_with(None)
                        self.assertEqual(environment['PATH'], str(system))
                        self.assertEqual(os.environ['PATH'], paths)
                        raise OSError('spawn failed')
                self.assertEqual([call.args for call in set_directory.call_args_list], [(None,), (str(bundled),)])

    def test_failure_to_reset_dll_search_prevents_external_launch(self):
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, '_MEIPASS', 'C:/bundle', create=True), \
                patch('win32api.GetDllDirectory', return_value='C:/bundle'), \
                patch('win32api.SetDllDirectory', side_effect=OSError('denied')):
            with self.assertRaises(OSError):
                with external_process_environment():
                    self.fail('Must not launch with the inherited bundle directory')


if __name__ == '__main__':
    unittest.main()
