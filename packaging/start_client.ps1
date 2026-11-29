param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $PSScriptRoot 'python\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run setup.cmd from the client package first.' }
try {
    $status = Invoke-RestMethod 'http://127.0.0.1:18443/status' -TimeoutSec 3
    if ($status.service -ne 'pgx-local-stack') { throw 'Unexpected service on port 18443.' }
} catch { throw 'Start the separate server package (start_server.cmd) on this computer first.' }
if ($CheckOnly) { Write-Output 'Client files and separate server are ready.'; exit 0 }
$clientPath = Join-Path $root 'game\hyp_beta.exe'
$client = Get-Process hyp_beta -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq $clientPath } | Select-Object -First 1
if ($client) { Write-Output "Game is already running: $($client.Id)"; exit 0 }
& $python -B (Join-Path $PSScriptRoot 'offline_client_patch.py') --apply
if ($LASTEXITCODE -ne 0) { throw 'Offline resource verification failed.' }
$launcherPath = Join-Path $root 'bootloader.exe'
$launcher = Get-Process bootloader -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq $launcherPath -and $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if (-not $launcher) {
    Start-Process (Join-Path $root 'hyp_start.exe') -WorkingDirectory $root -WindowStyle Hidden
    $deadline = (Get-Date).AddSeconds(60)
    do {
        Start-Sleep -Milliseconds 500
        $launcher = Get-Process bootloader -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq $launcherPath -and $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    } until ($launcher -or (Get-Date) -ge $deadline)
}
if (-not $launcher) { throw 'The original launcher did not become ready within 60 seconds.' }
$game = Start-Process $clientPath -WorkingDirectory (Join-Path $root 'game') -PassThru `
    -ArgumentList @('-p', '1', '-redirect', "$($launcher.MainWindowHandle.ToInt64())") -WindowStyle Normal
Start-Sleep -Seconds 2
if ($game.HasExited) { throw "Game exited during startup (exit code $($game.ExitCode))." }
Write-Output "Started local client: $($game.Id)"
