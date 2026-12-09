<#
  start-panel.ps1 —— 独立后台启动部署面板（panel.py）

  特点：
    · 通过 WMI Win32_Process.Create 拉起，父进程是 WmiPrvSE.exe，
      不挂在启动它的终端/代理进程的作业对象里 —— 关掉终端、结束会话都不会带走面板。
    · 配置从 projects.json 的 server.bind / server.port 读取（默认 127.0.0.1:8770）。
    · 已在运行时直接打开浏览器，不会起第二个实例（否则 panel.py 会因端口占用退出）。
    · 输出追加到 panel\data\panel.log，超过 10MB 自动轮转一次。

  用法：
    powershell -NoProfile -ExecutionPolicy Bypass -File start-panel.ps1
    powershell ... -File start-panel.ps1 -NoBrowser     # 只启动，不开浏览器
#>
param(
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$panelDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $panelDir

# ---------- 读配置 ----------
$bind = '127.0.0.1'
$port = 8770
$cfgPath = Join-Path $panelDir 'projects.json'
if (Test-Path $cfgPath) {
    try {
        $cfg = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.server.bind) { $bind = [string]$cfg.server.bind }
        if ($cfg.server.port) { $port = [int]$cfg.server.port }
    } catch {
        Write-Host "! projects.json 解析失败，使用默认 $($bind):$port" -ForegroundColor Yellow
    }
}
$host4url = if ($bind -eq '0.0.0.0' -or $bind -eq '') { '127.0.0.1' } else { $bind }
$url = "http://${host4url}:$port"

function Test-Port {
    param([string]$H, [int]$P)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($H, $P, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(500, $false)) { return $false }
        $client.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Open-Panel {
    param([string]$U)
    if ($NoBrowser) { return }
    try { Start-Process $U | Out-Null } catch { }
}

# ---------- 已在运行？ ----------
if (Test-Port -H $host4url -P $port) {
    $owner = (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
              Select-Object -First 1 -ExpandProperty OwningProcess)
    Write-Host "[i] 面板已经在运行（PID $owner），地址 $url" -ForegroundColor Green
    Write-Host "    没有重复启动。要停掉它请用「停止部署面板」快捷方式。"
    Open-Panel $url
    Start-Sleep -Seconds 2
    exit 0
}

# ---------- 准备日志 ----------
$dataDir = Join-Path $panelDir 'data'
if (-not (Test-Path $dataDir)) { New-Item -ItemType Directory -Path $dataDir | Out-Null }
$logPath = Join-Path $dataDir 'panel.log'
if ((Test-Path $logPath) -and ((Get-Item $logPath).Length -gt 10MB)) {
    Move-Item -Path $logPath -Destination "$logPath.1" -Force
}

# ---------- 拉起 ----------
$runner = Join-Path $panelDir 'panel-run.bat'
if (-not (Test-Path $runner)) {
    Write-Host "x 找不到 $runner" -ForegroundColor Red
    exit 1
}

Write-Host "启动部署面板 ..." -ForegroundColor Cyan
Write-Host "  目录: $panelDir"
Write-Host "  日志: $logPath"

# cmd /c ""路径"" —— 路径含空格也能正确执行
$cmdLine = 'cmd.exe /c ""' + $runner + '""'
try {
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create `
            -Arguments @{ CommandLine = $cmdLine } -ErrorAction Stop
} catch {
    Write-Host "x 通过 WMI 启动失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
if ($r.ReturnValue -ne 0) {
    Write-Host "x 启动失败，Win32_Process.Create 返回 $($r.ReturnValue)" -ForegroundColor Red
    exit 1
}
$launcherPid = $r.ProcessId

# ---------- 等端口起来 ----------
$ready = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 250
    if (Test-Port -H $host4url -P $port) { $ready = $true; break }
}

if (-not $ready) {
    Write-Host "x 等了 10 秒端口 $port 还没起来。" -ForegroundColor Red
    Write-Host "  看一下日志尾部：" -ForegroundColor Yellow
    if (Test-Path $logPath) { Get-Content $logPath -Tail 20 -Encoding UTF8 | ForEach-Object { "    $_" } }
    exit 1
}

# ---------- 报告 ----------
$pyPid = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
         Select-Object -First 1 -ExpandProperty OwningProcess
$proc = Get-Process -Id $pyPid -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "[ok] 面板已启动并在后台常驻" -ForegroundColor Green
Write-Host "     地址: $url"
Write-Host "     进程: PID $pyPid ($($proc.ProcessName))，启动器 PID $launcherPid"
Write-Host "     日志: $logPath"
Write-Host "     $url" | Out-Null
Open-Panel $url
Start-Sleep -Seconds 3
exit 0
