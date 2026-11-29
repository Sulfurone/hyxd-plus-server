"""One-click launcher for sibling server and local game directories."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import uuid
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent


def game_directory(path):
    return all((path / f).is_file() for f in ('game/hyp_beta.exe', 'res/entities.pg', 'hyp_start.exe', 'bootloader.exe'))


def find_game(server, explicit=None):
    if explicit:
        path = Path(explicit).resolve()
        if not game_directory(path):
            raise RuntimeError('指定的游戏文件夹不完整：' + str(path))
        return path
    config = server / 'launcher.json'
    if config.is_file():
        value = json.loads(config.read_text(encoding='utf-8-sig'))['game_root']
        return find_game(server, server / value)
    parent = Path(os.environ.get('HYP_GAME_SEARCH_ROOT', str(server.parent))).resolve()
    candidates = [parent] + list(parent.iterdir())
    # Also handle the extra folder layer created by Windows ZIP extraction.
    for directory in list(candidates[1:]):
        if directory.is_dir() and directory.name not in ('logs', '.git', 'python', '_private_repo'):
            candidates.extend(p for p in directory.iterdir() if p.is_dir())
    matches = list(dict.fromkeys(p.resolve() for p in candidates if p.is_dir() and game_directory(p)))
    if len(matches) != 1:
        raise RuntimeError('请将服务端文件夹与一个完整游戏文件夹放在同一目录下。发现游戏数量：%d' % len(matches))
    return matches[0]


def health():
    try:
        with urlopen('http://127.0.0.1:18443/status', timeout=2) as response:
            return json.load(response).get('service') == 'pgx-local-stack'
    except (OSError, ValueError):
        return False


def ensure_server(here, game):
    if health():
        print('已检测到运行中的服务，沿用现有服务。', flush=True)
        return
    # Detect conflict before launching another partial stack.
    for port in (443, 18443, 8766, 25000, 25100):
        with socket.socket() as s:
            if s.connect_ex(('127.0.0.1', port)) == 0:
                raise RuntimeError('端口 %d 已被占用，但服务不完整。请先关闭旧服务端窗口。' % port)
    logs = here / 'logs'
    logs.mkdir(exist_ok=True)
    with (logs / 'server.stdout.log').open('ab') as out, (logs / 'server.stderr.log').open('ab') as err:
        child = subprocess.Popen([sys.executable, '-B', str(here / 'start_server.py'), '--game-root', str(game)],
                                 cwd=here, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if health():
            print('服务端已就绪。', flush=True)
            return
        if child.poll() is not None:
            break
        time.sleep(.3)
    raise RuntimeError('服务端启动失败，请查看服务端 logs/server.stderr.log。')


def launch(here, game):
    target = game / '_local_server'
    bootstrap_log = target / 'logs/offline-bootstrap.log'
    previous_size = bootstrap_log.stat().st_size if bootstrap_log.is_file() else 0
    conf = game / 'game/conf.xml'
    if not conf.exists():
        conf.write_text('<root><screen><dxRepair>1</dxRepair></screen></root>', encoding='utf-8')
    video = game / 'game/video.xml'
    # Repair the stripped display defaults in the first release; retain custom settings.
    if not video.exists() or '<Shader>' not in video.read_text(encoding='utf-8', errors='replace'):
        shutil.copy2(here / 'client_video.xml', video)
    if not all((target / n).is_file() for n in ('offline_bootstrap.py', 'python/python.exe', 'offline_client_patch.py')):
        installer = game / 'install_client.py'
        python = game / 'python/python.exe'
        if not installer.is_file() and (here / 'install_client.py').is_file():
            installer, python = here / 'install_client.py', here / 'python/python.exe'
        if not installer.is_file() or not python.is_file():
            raise RuntimeError('本地游戏尚未安装补丁。请使用完整客户端包，或先安装客户端补丁包。')
        print('首次运行，正在自动安装本地补丁，请稍候……', flush=True)
        subprocess.run([str(python), '-B', str(installer), '--game-root', str(game)], check=True, cwd=game)
    ensure_server(here, game)
    script = here / 'client_start.ps1'
    shutil.copy2(script, target / 'start_client.ps1')
    print('正在启动游戏……', flush=True)
    start_log = here / 'logs' / ('client-start-' + uuid.uuid4().hex + '.log')
    start_log.parent.mkdir(exist_ok=True)
    # A pipe can stay open in the native game's descendants after PowerShell exits.
    # A separate file avoids waiting for EOF until the player closes the game.
    with start_log.open('wb') as stream:
        subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                        str(target / 'start_client.ps1')], cwd=game, check=True,
                       stdout=stream, stderr=subprocess.STDOUT)
    output = start_log.read_bytes().decode('utf-8', errors='replace')
    print(output, flush=True)
    if 'Game is already running:' in output:
        return
    print('正在加载地图和大厅，请等待，勿重复点击……', flush=True)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if bootstrap_log.is_file():
            with bootstrap_log.open('rb') as stream:
                stream.seek(previous_size)
                fresh = stream.read()
            if b'Local lobby ready' in fresh:
                print('大厅已就绪。', flush=True)
                return
        time.sleep(1)
    raise RuntimeError('90 秒内未检测到大厅就绪。请保留 logs/launch.log 和游戏 _local_server/logs 日志。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game-root', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    game = find_game(HERE, args.game_root)
    print('游戏目录：' + str(game), flush=True)
    if args.check:
        print('目录检查通过。没有启动程序或修改游戏文件。', flush=True)
        return
    launch(HERE, game)
    print('启动流程完成。服务端在后台运行，再次双击会复用服务。', flush=True)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    try:
        if '--check' in sys.argv[1:]:
            main()
            sys.exit(0)
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        mutex = kernel.CreateMutexW(None, False, 'Local\\HypPlusOneClickLaunch')
        if not mutex:
            raise ctypes.WinError(ctypes.get_last_error())
        duplicate = ctypes.get_last_error() == 183
        try:
            if duplicate:
                print('启动正在进行，请等待，不需要重复点击。', flush=True)
            else:
                main()
        finally:
            kernel.CloseHandle(mutex)
    except Exception as error:
        print('启动失败：' + str(error), flush=True)
        import traceback
        traceback.print_exc()
        sys.exit(1)
