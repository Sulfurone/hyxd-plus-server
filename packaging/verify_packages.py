"""Verify ZIP manifests and exercise a client install in a disposable directory.

Never launches the game and never writes to the live game directory.
"""
import argparse
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch
import zipfile


def verify_archive(path):
    with zipfile.ZipFile(path) as archive:
        manifest_name = next(n for n in archive.namelist() if n.endswith('/manifest.json'))
        prefix = manifest_name.rsplit('/', 1)[0] + '/'
        manifest = json.loads(archive.read(manifest_name))
        expected = {prefix + item['path'] for item in manifest['files']} | {manifest_name}
        assert expected == set(archive.namelist()), 'ZIP/manifest file list mismatch'
        for item in manifest['files']:
            digest, size = sha256(), 0
            with archive.open(prefix + item['path']) as stream:
                while chunk := stream.read(4 * 1024 * 1024):
                    digest.update(chunk)
                    size += len(chunk)
            assert digest.hexdigest() == item['sha256'] and size == item['size'], item['path']
        paths = [item['path'].lower() for item in manifest['files']]
        assert not any('client_session' in n or n.endswith(('.log', '.dmp', 'local-outfit.json')) for n in paths)
        if 'server' in manifest['package']:
            assert not any(n.startswith('offline_') or '/offline_' in n for n in paths)
        else:
            assert not any(n.endswith(('local_stack.py', 'mercury_server.py', 'sdk_auth.py')) for n in paths)
        print(path.name + ': manifest, SHA-256, CRC and package boundary OK', flush=True)


def exercise_install(release, game, work):
    with zipfile.ZipFile(next(release.glob('hyp-local-patch-*.zip'))) as z:
        z.extractall(work)
    package = work / 'hyp-local-patch'
    # Spaces, non-ASCII and quotes exercise the Python 2 literal generation.
    target = work / "test game 'Chinese-\u6d4b\u8bd5'"
    for name in ('game/hyp_beta.exe', 'hyp_start.exe', 'bootloader.exe'):
        p = target / name
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(game / name, p)
    (target / 'res').mkdir(exist_ok=True)
    original = game / '_local_server/backups/entities.before-offline-start.pg'
    shutil.copy2(original, target / 'res/entities.pg')
    spec = importlib.util.spec_from_file_location('packaged_installer', package / 'install_client.py')
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    real_run = subprocess.run

    def run(command, **kwargs):
        if command[0] == 'powershell.exe':
            # The real game is allowed to keep running. This target is disposable.
            return subprocess.CompletedProcess(command, 0)
        return real_run(command, **kwargs)

    argv = ['install_client.py', '--game-root', str(target)]
    with patch.object(sys, 'argv', argv + ['--check']):
        installer.main()
    with patch.object(sys, 'argv', argv), patch.object(subprocess, 'run', run):
        installer.main()
    assert (target / 'res/entities.pg').read_bytes() != original.read_bytes()
    assert not (target / '_local_server/local_stack.py').exists()
    assert 'Start-Process $python' not in (target / '_local_server/start_client.ps1').read_text()
    for p in (target / '_local_server').glob('offline_*.py'):
        assert 'I:/hyxd/hyp/_local_server/' not in p.read_text(encoding='utf-8-sig'), p.name
    # The original patch's own compression/marshal checks and idempotence run for real.
    patch_command = [str(target / '_local_server/python/python.exe'), '-B',
                     str(target / '_local_server/offline_client_patch.py')]
    real_run(patch_command + ['--apply'], check=True)
    before = {str(p.relative_to(target)): sha256(p.read_bytes()).hexdigest()
              for p in target.rglob('*') if p.is_file() and 'backups' not in p.parts}
    # Induce a patch failure after copying: every installed/overwritten file must roll back.
    def fail_patch(command, **kwargs):
        if command[0] == 'powershell.exe':
            return subprocess.CompletedProcess(command, 0)
        if command[0] == sys.executable:
            return real_run(command, **kwargs)  # Existing-patch preflight succeeds first.
        raise subprocess.CalledProcessError(99, command)
    try:
        with patch.object(sys, 'argv', argv), patch.object(subprocess, 'run', fail_patch):
            installer.main()
    except subprocess.CalledProcessError:
        pass
    else:
        raise AssertionError('Fault injection did not fail')
    after = {str(p.relative_to(target)): sha256(p.read_bytes()).hexdigest()
             for p in target.rglob('*') if p.is_file() and 'backups' not in p.parts}
    assert before == after, 'Client install failure did not restore files exactly'
    real_run(patch_command + ['--restore'], check=True)
    assert (target / 'res/entities.pg').read_bytes() == original.read_bytes()
    print('Disposable client install: unicode path, patch apply/reapply/restore and failure rollback OK', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', type=Path, default=Path(__file__).resolve().parent.parent / 'dist')
    parser.add_argument('--game-root', type=Path, default=Path(__file__).resolve().parent.parent.parent)
    parser.add_argument('--install-test', action='store_true')
    args = parser.parse_args()
    for path in sorted(args.release.glob('hyp-*.zip')):
        verify_archive(path)
    if args.install_test:
        from datetime import datetime
        work = args.release / ('install-validation-' + datetime.now().strftime('%H%M%S'))
        work.mkdir()
        exercise_install(args.release, args.game_root, work)


if __name__ == '__main__':
    main()
