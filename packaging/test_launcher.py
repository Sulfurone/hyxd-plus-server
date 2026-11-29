import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher', Path(__file__).with_name('launch_game.py'))
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.server = self.root / 'server'
        self.server.mkdir()

    def game(self, name='local'):
        p = self.root / name
        for f in ('game/hyp_beta.exe', 'res/entities.pg', 'hyp_start.exe', 'bootloader.exe'):
            target = p / f
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()
        return p

    def test_sibling_chinese_and_spaces(self):
        g = self.game('游戏 test')
        self.assertEqual(launcher.find_game(self.server), g)

    def test_zip_extra_folder(self):
        g = self.game('hyp-local-full-20261128/hyp-local-full')
        self.assertEqual(launcher.find_game(self.server), g)

    def test_single_exe_searches_beside_original_exe_not_cache(self):
        g = self.game('游戏文件夹')
        cached = self.root / 'cache' / 'runtime'
        cached.mkdir(parents=True)
        with patch.dict('os.environ', {'HYP_GAME_SEARCH_ROOT': str(self.root)}):
            self.assertEqual(launcher.find_game(cached), g)

    def test_ambiguous_does_not_pick_arbitrary_game(self):
        self.game('a'); self.game('b')
        with self.assertRaises(RuntimeError): launcher.find_game(self.server)

    def test_existing_server_is_not_started_again(self):
        with patch.object(launcher, 'health', return_value=True), patch.object(subprocess, 'Popen') as popen:
            launcher.ensure_server(self.server, self.root)
            popen.assert_not_called()

    def test_fresh_client_installs_before_service_and_game(self):
        g = self.game()
        (g/'install_client.py').touch()
        (g/'python').mkdir(); (g/'python/python.exe').touch()
        (self.server/'client_start.ps1').write_text('client')
        (self.server/'client_video.xml').write_text('<root><Shader>0</Shader></root>')
        calls=[]
        def run(command, **kwargs):
            calls.append(command)
            (g/'_local_server').mkdir(exist_ok=True)
            if kwargs.get('stdout'):
                kwargs['stdout'].write(b'Game is already running: 1')
            return subprocess.CompletedProcess(command,0,stdout=b'Game is already running: 1')
        with patch.object(subprocess,'run',side_effect=run), patch.object(launcher,'ensure_server'):
            launcher.launch(self.server,g)
        self.assertEqual(calls[0][2],str(g/'install_client.py'))
        self.assertEqual(calls[1][0],'powershell.exe')
        self.assertTrue((g/'_local_server/start_client.ps1').exists())

    def test_incomplete_game_reports_instead_of_starting(self):
        with self.assertRaises(RuntimeError): launcher.find_game(self.server,self.root/'missing')

    def test_search_root_survives_the_elevation_hop(self):
        script = Path(__file__).with_name('start_all.ps1').read_text(encoding='utf-8')
        self.assertIn('[string]$SearchRoot', script)
        self.assertIn('$env:HYP_GAME_SEARCH_ROOT = $SearchRoot', script)
        # The elevated child gets the value from arguments, not from an inherited environment.
        elevated = script.split('if (-not $CheckOnly', 1)[1].split('exit $child.ExitCode', 1)[0]
        self.assertIn("@('-SearchRoot', \"`\"$SearchRoot`\"\")", elevated)
        self.assertIn('Start-Process', elevated)

    def test_single_exe_contains_installer_for_an_existing_unpatched_game(self):
        g = self.game()
        (self.server/'install_client.py').touch()
        (self.server/'python').mkdir(); (self.server/'python/python.exe').touch()
        (self.server/'client_start.ps1').write_text('client')
        (self.server/'client_video.xml').write_text('<root><Shader>0</Shader></root>')
        calls=[]
        def run(command, **kwargs):
            calls.append(command)
            (g/'_local_server').mkdir(exist_ok=True)
            if kwargs.get('stdout'): kwargs['stdout'].write(b'Game is already running: 1')
            return subprocess.CompletedProcess(command,0)
        with patch.object(subprocess,'run',side_effect=run), patch.object(launcher,'ensure_server'):
            launcher.launch(self.server,g)
        self.assertEqual(calls[0][0],str(self.server/'python/python.exe'))
        self.assertEqual(calls[0][2],str(self.server/'install_client.py'))


if __name__ == '__main__': unittest.main()
