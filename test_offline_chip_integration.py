"""Bootstrap wiring checks for the local chip runtime."""
import builtins
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SERVER_DIR = 'I:/hyxd/hyp/_local_server'


class ChipBootstrapTests(unittest.TestCase):
    def load_bootstrap(self, extra_modules=None):
        """Exec the bootstrap definitions without starting the client loop."""
        path = Path(__file__).with_name('offline_bootstrap.py')
        source = path.read_text(encoding='utf-8')
        marker = '\nrun()\nBigWorld.callback(0.0, monitor_movement)'
        self.assertIn(marker, source)
        source = source.split(marker, 1)[0]

        modules = {
            'BigWorld': SimpleNamespace(callback=Mock(), player=Mock()),
            'Math': SimpleNamespace(),
            'game': SimpleNamespace(),
            'gameglobal': SimpleNamespace(_hypLocalOffline={}, isOffline=False),
        }
        if extra_modules:
            modules.update(extra_modules)
        module_patch = patch.dict(sys.modules, modules)
        module_patch.start()
        self.addCleanup(module_patch.stop)

        path_backup = list(sys.path)
        self.addCleanup(setattr, sys, 'path', path_backup)
        sys.path[:] = [entry for entry in sys.path if entry != SERVER_DIR]

        scope = {'__name__': '_chip_bootstrap_test', '__file__': str(path)}
        exec(compile(source, str(path), 'exec'), scope)
        scope['log'] = Mock()
        return scope, source

    def test_helper_directory_is_first_on_sys_path_and_helpers_import(self):
        helpers = {
            'offline_chip_profiles': SimpleNamespace(),
            'offline_chip_native': SimpleNamespace(STATE_KEY='local_chip_native'),
        }
        scope, _ = self.load_bootstrap(helpers)
        self.assertEqual(sys.path[0], SERVER_DIR)
        self.assertTrue(scope['ensure_chip_helpers']())
        self.assertIn('offline_chip_native', sys.modules)

    def test_native_tables_are_cached_from_real_data_attributes(self):
        reverse = {'10026': {1: 5}}
        flags = {'5': {'type': 'duration'}}
        tables = {
            'data': SimpleNamespace(
                passive_skill_reverse_data=SimpleNamespace(data=reverse),
                skill_flag_data=SimpleNamespace(data=flags)),
            'data.passive_skill_reverse_data': SimpleNamespace(data=reverse),
            'data.skill_flag_data': SimpleNamespace(data=flags),
        }
        scope, _ = self.load_bootstrap(tables)
        self.assertTrue(scope['cache_native_chip_tables']())
        self.assertIs(scope['STATE']['native_passive_skill_reverse_data'], reverse)
        self.assertIs(scope['STATE']['native_skill_flag_data'], flags)

    def test_table_cache_imports_submodules_when_package_attrs_are_absent(self):
        reverse = {'10026': {1: 5}}
        flags = {'5': {'type': 'duration'}}
        imports = []
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            imports.append(name)
            if name == 'data.passive_skill_reverse_data':
                module = SimpleNamespace(data=reverse)
                sys.modules[name] = module
                return module
            if name == 'data.skill_flag_data':
                module = SimpleNamespace(data=flags)
                sys.modules[name] = module
                return module
            return real_import(name, *args, **kwargs)

        scope, _ = self.load_bootstrap({'data': SimpleNamespace()})
        with patch.object(builtins, '__import__', side_effect=fake_import):
            self.assertTrue(scope['cache_native_chip_tables']())
        self.assertEqual(imports, ['data.passive_skill_reverse_data',
                                   'data.skill_flag_data'])
        self.assertIs(scope['STATE']['native_passive_skill_reverse_data'], reverse)
        self.assertIs(scope['STATE']['native_skill_flag_data'], flags)

    def test_bootstrap_does_not_use_reload_for_stale_module_recovery(self):
        _, source = self.load_bootstrap()
        self.assertNotIn('reload(', source)

    def test_effects_and_tables_are_installed_before_world_and_lobby(self):
        _, source = self.load_bootstrap()
        self.assertLess(source.index('        install_chip_effects(player)'),
                        source.index('offline_world.py'))
        self.assertLess(source.index('        install_chip_effects(player)'),
                        source.index('        show_lobby = install_lobby(player)'))


if __name__ == '__main__':
    unittest.main()
