"""Build independent Windows server, local patch and full 3.0.43 client ZIPs.

Uses the accepted live deployment rather than undeployed repository experiments.
Never changes the running game or the live deployment.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import importlib.metadata
import json
import re
import subprocess
from pathlib import Path
import sys
import zipfile

TEMPLATES = Path(__file__).resolve().parent
SERVER = ('local_stack.py', 'sdk_auth.py', 'login_server.py', 'gt_protocol.py',
          'tcp_probe.py', 'mercury_server.py', 'mercury_protocol.py', 'mercury_cipher.py',
          'oauth.pem', 'oauth.key', 'protocol/local_serverlist.ini')
CLIENT = ('offline_bootstrap.py', 'offline_lobby.py', 'offline_character_ui.py',
          'offline_wardrobe.py', 'offline_chips.py', 'offline_interactions.py',
          'offline_world.py', 'offline_ai.py', 'offline_targets.py', 'offline_combat.py',
          'offline_flight.py', 'offline_round.py', 'offline_supply.py', 'offline_medicine.py',
          'offline_client_patch.py', 'inspect_client_scripts.py', 'pgx_resources.py',
          'probe_offline_climb.py', 'verify_offline_battle.py', 'verify_offline_round.py')
DEPENDENCIES = {
    'server': ('cryptography', 'cffi', 'pycparser'),
    'client': ('lz4', 'xdis', 'six', 'click'),
}


def build_launcher():
    compiler = Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')
    if not compiler.is_file():
        compiler = Path('C:/Windows/Microsoft.NET/Framework/v4.0.30319/csc.exe')
    if not compiler.is_file():
        raise FileNotFoundError('Windows .NET Framework C# compiler is required to build the GUI launcher.')
    output = TEMPLATES.parent / 'logs/packaging/build/启动器.exe'
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(compiler), '/nologo', '/target:winexe', '/platform:anycpu', '/optimize+',
                    '/codepage:65001', '/reference:System.Windows.Forms.dll,System.Drawing.dll',
                    '/out:' + str(output), '/win32manifest:' + str(TEMPLATES / 'Launcher.manifest'),
                    str(TEMPLATES / 'Launcher.cs')], check=True)
    return output

SERVER_README = '''# 独立服务端包（Windows x64）

解压到任意独立目录，双击 `start_server.cmd`。内含 Python 3.12 和所需依赖，无需 pip 安装。
先运行服务端，再运行客户端的 `start_local_offline.cmd`。关闭此命令窗口或按 Ctrl+C 停服。

只检查文件和依赖，不占用端口：`python\\python.exe -B start_server.py --check`。
健康检查：http://127.0.0.1:18443/status ，服务器列表：http://127.0.0.1:18443/server_list.txt 。
端口：TCP 443、18443、8766、25000、25100；UDP 25000、25100。端口已占用时会报错，不会终止其他程序。

本包仅包含 SDK 授权、登录及 Mercury 协议服务，游戏界面、人机、物资和对局仍由客户端本地脚本运行。
当前版本仍为同机离线实现，绑定 127.0.0.1，不能直接当作公网或跨机器联机服务端。
原生登录实验通道需本机进程会话；可用 `start_server.cmd --game-root "D:\\Games\\hyp"`
指定游戏路径。常规离线启动无需此通道。会话及日志不随包分发，运行日志在本包 logs 目录。
oauth.pem/oauth.key 是离线 SDK 使用的测试证书及对应密钥。
Python 和第三方依赖的许可证随 python 目录保留。
'''
CLIENT_README = '''# 本地客户端{kind}（3.0.43 / Windows x64）

{instruction}

安装完成后，先启动独立服务端包的 `start_server.cmd`，再启动游戏目录的 `start_local_offline.cmd`。
客户端启动器会检查服务端，不会自动启动、安装或打包协议服务。服务端应与游戏在同一台 Windows 电脑。
程序均内含 Python 3.12 及依赖，无需另装 Python 或 pip。游戏运行仍需要兼容 DirectX 的显卡与原版游戏运行库。
如系统要求管理员权限，以管理员身份运行命令文件。请将服务端和客户端解压到不同目录。

安装器先校验原版 3.0.43 可执行文件与安装负载 SHA-256，保存覆盖文件副本，再安装当前本机玩法脚本。
脚本绝对路径会按实际安装位置重写。保留目标目录的换装存档，不导入打包机器的存档、日志或会话。
配置中的离线服务器列表指向 http://127.0.0.1:18443/server_list.txt ，启动器版本设为 3.0.999 以跳过在线更新。
本发行版移动安装目录后需重新运行 setup.cmd，以更新本地脚本路径。
从以前的绝对路径补丁迁移时，先在旧位置 --restore 恢复原资源，再移动并安装。
完整发行包中的 res/entities.pg 是未绑定安装路径的原始资源。

备份：`_local_server/backups/package-时间/`；原资源：`_local_server/backups/entities.before-offline-start.pg`。
恢复原始启动资源（先关闭游戏）：`_local_server\\python\\python.exe -B _local_server\\offline_client_patch.py --restore`。
其他覆盖文件可按 package 备份中的相对目录恢复；changes.json 记录新增及覆盖项。
仅检查、不写入：`python\\python.exe -B install_client.py --game-root "D:\\Games\\hyp" --check`。

本包采用正在使用的本地部署版本，包含当前大厅/换装、出生岛、人机、跑毒、物资、空投、载具等脚本。
它不是完整官方联网后端，也没有把仓库中尚未部署的芯片实验代码混入发行版。
manifest.json 记录本包全部文件大小与 SHA-256；完整客户端包含原游戏资源与 license.txt。
Python 和第三方依赖许可证保留在 python 目录。
'''


def portable_python(dependencies):
    root = Path(sys.executable).resolve().parent
    files = {}
    for p in root.iterdir():
        if p.is_file() and (p.suffix in ('.exe', '.dll') or p.name == 'LICENSE.txt'):
            files['python/' + p.name] = p
    for directory in ('DLLs', 'Lib'):
        for p in (root / directory).rglob('*'):
            if (not p.is_file() or any(n in p.parts for n in
                    ('__pycache__', 'site-packages', 'test', 'tests', 'idlelib'))
                    or p.suffix in ('.pyc', '.pyo')):
                continue
            files['python/' + p.relative_to(root).as_posix()] = p
    versions = {}
    for name in dependencies:
        distribution = importlib.metadata.distribution(name)
        versions[name] = distribution.version
        for relative in distribution.files or ():
            if '__pycache__' in relative.parts or relative.suffix in ('.pyc', '.pyo'):
                continue
            p = Path(distribution.locate_file(relative)).resolve()
            # Console scripts/headers are unnecessary; only installed packages and licenses.
            try:
                rp = p.relative_to(root / 'Lib/site-packages')
            except ValueError:
                continue
            if p.is_file():
                files['python/Lib/site-packages/' + rp.as_posix()] = p
    return files, versions


def command(script):
    return ('@echo off\r\ncd /d "%~dp0"\r\n"%~dp0python\\python.exe" -B '
            + script + ' %*\r\nif errorlevel 1 pause\r\n').encode('ascii')


def entries(game, live, kind):
    runtime, versions = portable_python(DEPENDENCIES['server' if kind == 'server' else 'client'])
    files = dict(runtime)
    if kind == 'server':
        files['启动器.exe'] = build_launcher()
        for name in SERVER:
            p = live / name
            if name == 'mercury_server.py':
                text = p.read_text(encoding='utf-8')
                old = '(HERE.parent / "game/hyp_beta.exe").resolve()'
                if text.count(old) != 1:
                    raise ValueError('Server game identity check changed; review the packaging adapter.')
                text = text.replace('import json\n', 'import json\nimport os\n', 1)
                text = text.replace(old, '(Path(os.environ.get("HYP_GAME_ROOT", str(HERE.parent))) / "game/hyp_beta.exe").resolve()')
                files[name] = text.encode('utf-8')
            else:
                files[name] = p
        files['start_server.py'] = TEMPLATES / 'start_server.py'
        files['launch_game.py'] = TEMPLATES / 'launch_game.py'
        files['start_all.ps1'] = TEMPLATES / 'start_all.ps1'
        files['client_start.ps1'] = TEMPLATES / 'start_client.ps1'
        video = (game / 'game/video.xml').read_text(encoding='utf-8')
        for key,value in [('width','1280'),('height','720'),('winMax','0')]:
            video = re.sub(r'<' + key + r'>.*?</' + key + r'>', '<'+key+'>'+value+'</'+key+'>',video)
        files['client_video.xml'] = video.encode('utf-8')
        files['start_server.cmd'] = b'@echo off\r\nchcp 65001 >nul\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_all.ps1" %*\r\nif errorlevel 1 pause\r\n'
        files['start_server_only.cmd'] = command('"%~dp0start_server.py"')
        files['README.md'] = ('''# EXE 图形启动器\n\n把 hyp-server 和 hyp-local-full 两个文件夹放在同一目录下。\n双击 hyp-server/启动器.exe，阅读使用声明后点击“阅读声明并启动游戏”。\n也可先点击“检查文件”，确认目录；启动失败会在界面显示错误，可点击“打开日志文件夹”。\n需要时用“选择文件夹”手动指定游戏根目录。首次自动安装本地补丁，以后复用已启动的服务。\n此 EXE 为图形入口，须与 python、脚本等服务端文件一起保留，不能只复制 EXE。\n原 start_server.cmd 保留为备用入口；start_server_only.cmd 是仅启动协议服务的高级入口。\n游戏关闭后服务仍在后台运行。\n\n以下为高级协议服务说明，正常玩游戏不需要这些操作。\n\n''' + SERVER_README.replace('start_server.cmd', 'start_server_only.cmd')).encode('utf-8-sig')
    else:
        for name in CLIENT:
            files['payload/_local_server/' + name] = live / name
        for name in ('offline-coastal-hangar-rgba.dds', 'offline-lobby-background.dds'):
            files['payload/res/' + name] = game / 'res' / name
        files['install_client.py'] = TEMPLATES / 'install_client.py'
        files['start_client.ps1'] = TEMPLATES / 'start_client.ps1'
        files['setup.cmd'] = command('"%~dp0install_client.py"')
        if kind == 'full':
            for name in ('hyp_start.exe', 'bootloader.exe', 'PGLoader.exe', 'animate_ys.dll',
                         'P2PUpdater.exe', 'manualupdate.exe', 'repairer.exe',
                         'dist_channel.xml', 'miniclient.xml', 'license.txt', 'planb.txt', 'update.ini'):
                files[name] = game / name
            files['serverlist.ini'] = live / 'protocol/local_serverlist.ini'
            for directory in ('game', 'res'):
                for p in sorted((game / directory).rglob('*')):
                    relative = p.relative_to(game)
                    if not p.is_file():
                        continue
                    if any(part.lower() in ('cache', 'crashdump', 'crashdump1', '__pycache__', 'logs')
                           for part in relative.parts):
                        continue
                    if p.suffix.lower() in ('.log', '.dmp', '.tmp') or p.name in ('conf.xml', 'crashed.ident'):
                        continue
                    if directory == 'res' and p.name.startswith('offline-'):
                        continue  # Installer deploys the two active background textures.
                    files[relative.as_posix()] = p
            original = live / 'backups/entities.before-offline-start.pg'
            if not original.is_file():
                raise FileNotFoundError('Full package requires the original unpatched entities backup.')
            files['res/entities.pg'] = original
            # Default display settings, not the user's personal screen configuration.
            video = (game / 'game/video.xml').read_text(encoding='utf-8')
            for key,value in [('width','1280'),('height','720'),('winMax','0')]:
                video = re.sub(r'<' + key + r'>.*?</' + key + r'>', '<'+key+'>'+value+'</'+key+'>',video)
            files['game/video.xml'] = video.encode('utf-8')
            files['game/conf.xml'] = b'<root><screen><dxRepair>1</dxRepair></screen></root>\r\n'
            instruction = '本包包含完整游戏资源。解压到新目录后先双击 `setup.cmd`（关闭其他正在运行的游戏客户端）。安装完成后即可启动。'
        else:
            instruction = ('本包不含游戏主体。解压到临时目录，关闭游戏后在此目录执行：\n\n'
                           '`setup.cmd --game-root "D:\\Games\\hyp"`\n\n'
                           '将路径改为已有的完整 3.0.43 游戏根目录。不要把本包的 payload 手动覆盖到游戏中。')
        files['README.md'] = CLIENT_README.format(kind='完整包' if kind == 'full' else '补丁包',
                                                 instruction=instruction).encode('utf-8-sig')
    return files, versions


def write_archive(destination, prefix, files, versions):
    manifest = {'format': 1, 'package': prefix, 'build_time_utc': datetime.now(timezone.utc).isoformat(),
                'source': 'live deployment snapshot', 'platform': 'Windows x64',
                'python': sys.version.split()[0], 'dependencies': versions, 'files': []}
    temporary = destination.with_suffix('.zip.tmp')
    with zipfile.ZipFile(temporary, 'w', allowZip64=True, compresslevel=1) as archive:
        for name, source in sorted(files.items()):
            if isinstance(source, Path) and not source.is_file():
                raise FileNotFoundError(source)
            info = zipfile.ZipInfo(prefix + '/' + name)
            # PGX resources are already compressed. Store them to avoid hours of redundant compression.
            info.compress_type = zipfile.ZIP_STORED if name.endswith('.pg') else zipfile.ZIP_DEFLATED
            digest, size = sha256(), 0
            with archive.open(info, 'w', force_zip64=True) as out:
                if isinstance(source, bytes):
                    out.write(source)
                    digest.update(source)
                    size = len(source)
                else:
                    with source.open('rb') as stream:
                        while chunk := stream.read(4 * 1024 * 1024):
                            out.write(chunk)
                            digest.update(chunk)
                            size += len(chunk)
            manifest['files'].append({'path': name, 'size': size, 'sha256': digest.hexdigest()})
        archive.writestr(prefix + '/manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8'),
                         compress_type=zipfile.ZIP_DEFLATED)
    temporary.replace(destination)
    print(json.dumps({'archive': str(destination), 'bytes': destination.stat().st_size,
                      'files': len(files)}, ensure_ascii=False), flush=True)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game-root', type=Path, default=TEMPLATES.parent.parent)
    parser.add_argument('--output', type=Path, default=TEMPLATES.parent / 'dist')
    parser.add_argument('--kinds', nargs='+', choices=('server', 'patch', 'full'), default=['server', 'patch', 'full'])
    args = parser.parse_args()
    if sys.platform != 'win32' or sys.version_info[:2] != (3, 12):
        raise RuntimeError('Build using Windows x64 Python 3.12 with the installed dependencies.')
    args.output.mkdir(parents=True, exist_ok=True)
    date = datetime.now().strftime('%Y%m%d')
    for kind in args.kinds:
        prefix = {'server': 'hyp-server', 'patch': 'hyp-local-patch', 'full': 'hyp-local-full'}[kind]
        files, versions = entries(args.game_root.resolve(), args.game_root.resolve() / '_local_server', kind)
        write_archive(args.output / (prefix + '-' + date + '.zip'), prefix, files, versions)
    hashes = []
    for path in sorted(args.output.glob('hyp-*.zip')):
        digest = sha256()
        with path.open('rb') as stream:
            while chunk := stream.read(4 * 1024 * 1024):
                digest.update(chunk)
        hashes.append(digest.hexdigest() + '  ' + path.name)
    (args.output / 'SHA256SUMS.txt').write_text('\n'.join(hashes) + '\n', encoding='ascii')


if __name__ == '__main__':
    main()
