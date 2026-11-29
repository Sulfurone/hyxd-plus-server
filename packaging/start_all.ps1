param([switch]$CheckOnly, [string]$GameRoot, [string]$RunTag, [string]$SearchRoot)
$ErrorActionPreference = 'Stop'
# The standalone EXE passes its own folder here; an elevated child must not inherit a stale search root.
if ($SearchRoot) { $env:HYP_GAME_SEARCH_ROOT = $SearchRoot }
$logs = Join-Path $PSScriptRoot 'logs'
New-Item -ItemType Directory -Path $logs -Force | Out-Null
if (-not $RunTag) { $RunTag = [Guid]::NewGuid().ToString('N') }
if ($RunTag -notmatch '^[a-f0-9]{32}$') { throw 'Invalid launch tag' }
$logPath = Join-Path $logs ("launch-$RunTag.log")
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $CheckOnly -and -not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'Starting game. Please allow the Windows permission prompt...'
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-RunTag', $RunTag)
    if ($GameRoot) { $arguments += @('-GameRoot', "`"$GameRoot`"") }
    if ($SearchRoot) { $arguments += @('-SearchRoot', "`"$SearchRoot`"") }
    try {
        $child = Start-Process powershell.exe -Verb RunAs -WindowStyle Hidden -PassThru -ArgumentList $arguments
        $child.WaitForExit()
        if (Test-Path -LiteralPath $logPath) { Get-Content -LiteralPath $logPath -Encoding UTF8 }
        exit $child.ExitCode
    } catch { Write-Host 'Windows permission was denied. Right-click start_server.cmd and run as administrator.'; exit 1 }
}
$arguments = @('-B', (Join-Path $PSScriptRoot 'launch_game.py'))
if ($CheckOnly) { $arguments += '--check' }
if ($GameRoot) { $arguments += @('--game-root', $GameRoot) }
# Keep the complete error in a file even when elevation hides this helper window.
$env:PYTHONIOENCODING = 'utf-8'
$OutputEncoding = New-Object Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$ErrorActionPreference = 'Continue'
& (Join-Path $PSScriptRoot 'python\python.exe') @arguments > $logPath 2>&1
$result = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
# Windows PowerShell redirects native output as UTF-16; normalize the saved log.
$text = Get-Content -LiteralPath $logPath -Raw
[IO.File]::WriteAllText($logPath, $text, (New-Object Text.UTF8Encoding($true)))
try { [IO.File]::WriteAllText((Join-Path $logs 'launch.log'), $text, (New-Object Text.UTF8Encoding($true))) } catch { }
Write-Host $text
exit $result
