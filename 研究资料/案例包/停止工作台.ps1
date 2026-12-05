$ErrorActionPreference = 'Stop'
$pidFile = Join-Path $PSScriptRoot 'state/server.pid'
if (Test-Path -LiteralPath $pidFile) {
    $serverProcessId = [int](Get-Content -LiteralPath $pidFile)
    $serverProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$serverProcessId"
    $expectedScript = Join-Path $PSScriptRoot 'server.py'
    if ($serverProcess -and $serverProcess.CommandLine.Contains($expectedScript)) {
        Stop-Process -Id $serverProcessId
        Write-Output '工作台已停止。'
    } else { Write-Output '原工作台进程已退出；未停止其他进程。' }
}
