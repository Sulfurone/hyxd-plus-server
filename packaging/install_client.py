"""Install packaged live client scripts without installing or starting a server."""
import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
OLD_PREFIX = 'I:/hyxd/hyp/_local_server/'


def rewrite_runtime(text, target):
    """The Python 2 execfile scopes do not consistently provide __file__."""
    prefix = target.resolve().as_posix() + '/'
    pattern = r"(['\"])" + re.escape(OLD_PREFIX) + r"([^'\"]*)\1"
    # Explicit unicode literals keep non-ASCII installation paths valid in Py2.
    return re.sub(pattern, lambda m: 'u' + ascii(prefix + m[2]), text)


def check_payload():
    manifest = json.loads((HERE / 'manifest.json').read_text(encoding='utf-8'))
    # Verify the installation payload and Python runtime before writing anything.
    for item in manifest['files']:
        if not (item['path'].startswith(('payload/', 'python/'))
                or item['path'] == 'start_client.ps1'):
            continue
        p = HERE / item['path']
        if not p.is_file() or sha256(p.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('Package checksum mismatch: ' + item['path'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game-root', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true', help='Check without writing game files')
    args = parser.parse_args()
    root = args.game_root.resolve()
    for name in ('game/hyp_beta.exe', 'res/entities.pg', 'hyp_start.exe', 'bootloader.exe'):
        if not (root / name).is_file():
            raise FileNotFoundError('Not a complete 3.0.43 game directory: ' + str(root / name))
    if sha256((root / 'game/hyp_beta.exe').read_bytes()).hexdigest() != (
            '3a28fae6cb38d51ef1d3a84549ad46b61fa0aa909f8303952f7f528da2077f71'):
        raise ValueError('Unsupported client executable; this package requires 3.0.43.')
    check_payload()
    if args.check:
        print('Client payload checksums and game build verified; no files changed.')
        return
    # Do not overwrite scripts while their client may be hot-loading them.
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command',
                             'if (Get-Process hyp_beta -ErrorAction SilentlyContinue) { exit 1 }'],
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('Close the game before installing the client package.')
    target = root / '_local_server'
    original_backup = target / 'backups/entities.before-offline-start.pg'
    legacy_tool = target / 'offline_client_patch.py'
    archive = root / 'res/entities.pg'
    migrate = (original_backup.is_file() and archive.read_bytes() != original_backup.read_bytes())
    if migrate:
        if not legacy_tool.is_file():
            raise RuntimeError('Restore the old offline resource before installing this package.')
        # Only replace a previous patch if its own verifier recognizes it exactly.
        # Unknown resource edits remain untouched.
        subprocess.run([sys.executable, '-B', str(legacy_tool), '--apply'], check=True)
    backup = target / 'backups' / ('package-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True)
    changed = []

    def put(destination, data):
        destination = destination.resolve()
        relative = destination.relative_to(root)
        saved = backup / relative
        existed = destination.is_file()
        if existed:
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destination, saved)
        changed.append((destination, saved if existed else None))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)

    try:
        for p in sorted((HERE / 'payload').rglob('*')):
            if not p.is_file():
                continue
            relative = p.relative_to(HERE / 'payload')
            data = p.read_bytes()
            if p.suffix == '.py' and relative.parts[0] == '_local_server':
                text = rewrite_runtime(data.decode('utf-8-sig'), target)
                if p.name == 'offline_client_patch.py':
                    text = text.replace("repr(str(ROOT / '_local_server/offline_bootstrap.py').replace('\\\\', '/'))",
                                        'repr("../_local_server/offline_bootstrap.py")')
                data = text.encode('utf-8')
            put(root / relative, data)
        # The local client only contains the patch tool and gameplay scripts.
        # Protocol services remain in the separately extracted server package.
        for p in sorted((HERE / 'python').rglob('*')):
            if p.is_file():
                put(target / 'python' / p.relative_to(HERE / 'python'), p.read_bytes())
        put(target / 'start_client.ps1', (HERE / 'start_client.ps1').read_bytes())
        put(root / 'start_local_offline.cmd',
            b'@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0_local_server\\start_client.ps1" %*\r\nif errorlevel 1 pause\r\n')
        (target / 'logs').mkdir(exist_ok=True)
        ini = root / 'update.ini'
        text = ini.read_bytes().decode('gb18030') if ini.exists() else '[Setting]\r\n'
        for key, value in [('Version', '3.0.999'), ('ServerList', 'http://127.0.0.1:18443/server_list.txt')]:
            pattern = r'(?m)^' + key + r'=[^\r\n]*'
            text = re.sub(pattern, key + '=' + value, text) if re.search(pattern, text) else text + '\r\n' + key + '=' + value + '\r\n'
        put(ini, text.encode('gb18030'))
        # Retain a rollback copy even if the underlying patch tool fails.
        archive = root / 'res/entities.pg'
        saved = backup / 'res/entities.pg'
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(archive, saved)
        changed.append((archive, saved))
        if migrate:
            shutil.copy2(original_backup, archive)
        subprocess.run([str(target / 'python/python.exe'), '-B', str(target / 'offline_client_patch.py'), '--apply'], check=True)
    except BaseException:
        for destination, saved in reversed(changed):
            if saved:
                shutil.copy2(saved, destination)
            elif destination.is_file():
                destination.unlink()
        raise
    (backup / 'changes.json').write_text(json.dumps([
        {'path': str(p.relative_to(root)), 'existed': s is not None} for p, s in changed
    ], indent=2), encoding='utf-8')
    print('Installed client at', root)
    print('Rollback copies:', backup)
    print('Start the separate server, then run start_local_offline.cmd.')


if __name__ == '__main__':
    main()
