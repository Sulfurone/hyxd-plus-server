# 服务端与本地客户端发行包

## 单文件 EXE（推荐）

```powershell
python -B packaging/build_single_exe.py
```

生成 `dist/荒野Plus启动器.exe` 及同名 `.sha256.txt`。这是一个自解压 GUI 启动器，内含服务端、
便携 Python、依赖、客户端安装器和本地补丁。首次运行把运行组件 SHA-256 校验后解压到
`%LOCALAPPDATA%\HypPlus\runtime\<哈希>`，之后复用；EXE 旁边不会散落文件。
游戏（`hyp-local-full` 文件夹）仍与 EXE 并排放置，启动器从 EXE 所在目录查找游戏。

`SingleFile.cs` 是自解压外壳，`Launcher.cs` 是界面。外壳通过 `HYP_GAME_SEARCH_ROOT` 告诉界面
EXE 的真实位置，界面再以 `-SearchRoot` 参数传给 `start_all.ps1`，因此 UAC 提权后仍能找到游戏。
测试：`python -B -m unittest discover -s packaging -p test_launcher.py`。

## 服务端与本地客户端拆包

在 Windows x64 Python 3.12 下执行：

```powershell
python -B packaging/build_packages.py --game-root I:/hyxd/hyp --output dist
```

需要当前构建用 Python 已安装 cryptography、cffi、pycparser、lz4、xdis、six 和 click。
构建器从正在部署的 `_local_server` 读取版本，避免夹带仓库里未部署的实验改动。
客户端完整包中的 `res/entities.pg` 取自原资源备份，安装时才应用路径入口。
构建过程只读取本机游戏及部署脚本，不应用补丁、不修改游戏配置、不启动或停止游戏。

生成文件：

- `hyp-server-日期.zip`：独立 SDK/登录/Mercury 服务、测试证书、便携 Python 及服务端依赖。
- `hyp-local-full-日期.zip`：游戏本体、地图等资源、当前本地玩法脚本、安装器与便携 Python。
- `hyp-local-patch-日期.zip`：相同本地脚本和安装器，不含游戏本体。
- `SHA256SUMS.txt`：发行 ZIP 校验值。每个 ZIP 还包含逐文件 manifest.json。

先解压并运行服务端的 `start_server.cmd`。完整客户端先运行 `setup.cmd`，再运行生成的
`start_local_offline.cmd`；补丁包使用 `setup.cmd --game-root "D:\Games\hyp"` 指向现有游戏。
目前属于同机单人离线实现，拆包不表示具备公网联机能力。

验证所有 ZIP 的 CRC、逐文件 SHA-256、文件列表与服务端/客户端边界：

```powershell
python -B packaging/verify_packages.py --release dist --game-root I:/hyxd/hyp --install-test
```

安装集成测试只在 dist 新建临时目录，覆盖长路径、中文和引号、真实资源补丁应用、重复校验、
注入失败后的逐文件回滚及原资源恢复。不会启动客户端；仅绕过临时目标的“当前是否有游戏运行”检查。
测试目录保留以便复查，可在验收后删除。服务端可解压后执行
`python/python.exe -B start_server.py --check`，不绑定端口。

包中不包含本机日志、进程会话密钥、换装存档、崩溃报告、缓存、私有仓库和调试输出。
客户端脚本/贴图的覆盖副本和资源原件由安装器分别保存，安装失败会回滚本次写入。
