"""Build the standalone GUI EXE with embedded server, Python and local patch.

The distribution contains one EXE; runtime resources are verified and prepared
automatically in the current user's LocalAppData, outside the game directory.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import subprocess

from build_packages import TEMPLATES, entries, write_archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game-root', type=Path, default=TEMPLATES.parent.parent)
    parser.add_argument('--output', type=Path, default=TEMPLATES.parent / 'dist/荒野Plus启动器.exe')
    args = parser.parse_args()
    root = args.game_root.resolve()
    files, versions = entries(root, root / '_local_server', 'server')
    client, client_versions = entries(root, root / '_local_server', 'patch')
    for name, source in client.items():
        if name.startswith(('python/', 'payload/')) or name in ('install_client.py', 'start_client.ps1'):
            files[name] = source
    versions.update(client_versions)
    build = TEMPLATES.parent / 'logs/packaging/single-build'
    build.mkdir(parents=True, exist_ok=True)
    payload = build / 'payload.zip'
    manifest = write_archive(payload, 'runtime', files, versions)
    trusted_list = build / 'payload-files.tsv'
    trusted_list.write_text(''.join('%s\t%s\t%s\n' % (f['path'], f['size'], f['sha256'])
                                    for f in manifest['files']), encoding='utf-8')
    compiler = Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')
    if not compiler.exists():
        compiler = Path('C:/Windows/Microsoft.NET/Framework/v4.0.30319/csc.exe')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(compiler), '/nologo', '/target:winexe', '/platform:anycpu', '/optimize+',
                    '/codepage:65001', '/reference:System.Windows.Forms.dll,System.Drawing.dll,System.IO.Compression.dll',
                    '/out:' + str(args.output), '/win32manifest:' + str(TEMPLATES / 'Launcher.manifest'),
                    '/resource:' + str(payload) + ',HypPlus.Payload',
                    '/resource:' + str(trusted_list) + ',HypPlus.FileList',
                    str(TEMPLATES / 'SingleFile.cs')], check=True)
    digest = sha256(args.output.read_bytes()).hexdigest()
    args.output.with_suffix('.sha256.txt').write_text(digest + '  ' + args.output.name + '\n', encoding='utf-8')
    print('Single EXE ready:', args.output, 'bytes:', args.output.stat().st_size, 'SHA-256:', digest, flush=True)


if __name__ == '__main__':
    main()
