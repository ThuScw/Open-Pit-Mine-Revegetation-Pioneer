param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$runtimePython = 'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1123-915-0_26.1123.915.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe'
if (-not (Test-Path -LiteralPath $runtimePython)) { $runtimePython = (Get-Command python -ErrorAction Stop).Source }
$appUrl = 'http://127.0.0.1:8765'
$existing = $null
try { $existing = Invoke-RestMethod -Uri ($appUrl + '/api/snapshot') -TimeoutSec 2 } catch { }
if ($existing.app -ne '矿安哨兵运行中心') {
    $stateDir = Join-Path $PSScriptRoot 'state'
    New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
    $serverPath = Join-Path $PSScriptRoot 'server.py'
    $process = Start-Process -FilePath $runtimePython -ArgumentList @('-X','utf8',('"' + $serverPath + '"')) -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $stateDir 'server.log') -RedirectStandardError (Join-Path $stateDir 'server_error.log')
    $process.Id | Set-Content -LiteralPath (Join-Path $stateDir 'server.pid')
    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Milliseconds 300
        try { $reply = Invoke-RestMethod -Uri ($appUrl + '/api/snapshot') -TimeoutSec 2; if ($reply.app -eq '矿安哨兵运行中心') { $ready = $true; break } } catch { }
    }
    if (-not $ready) { throw '服务未就绪，请查看 state/server_error.log；端口可能被占用。' }
}
if (-not $NoBrowser) { Start-Process $appUrl }
Write-Output $appUrl
