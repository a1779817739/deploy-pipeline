<#
  stop-panel.ps1 —— 停止后台常驻的部署面板（panel.py）

  只杀"正在监听目标端口、并且命令行里确实是 panel.py 的 python 进程"，
  端口被别的程序占用时不会误伤。

  用法：
    powershell -NoProfile -ExecutionPolicy Bypass -File stop-panel.ps1
    powershell ... -File stop-panel.ps1 -All    # 顺带清掉所有跑 panel.py 的 python
#>
param(
    [switch]$All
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
    } catch { }
}

$killed = 0
$seen = @{}

function Stop-PanelProcess {
    param([int]$ProcId, [string]$Reason)
    $ci = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcId" -ErrorAction SilentlyContinue
    if (-not $ci) { return }
    if ($ci.Name -notmatch '^(python|py)') {
        Write-Host "[skip] PID $ProcId 是 $($ci.Name)，不是 python，不动它（$Reason）" -ForegroundColor Yellow
        return
    }
    if ($ci.CommandLine -notmatch 'panel\.py') {
        Write-Host "[skip] PID $ProcId 是 python，但命令行里没有 panel.py，不动它：" -ForegroundColor Yellow
        Write-Host "        $($ci.CommandLine)"
        return
    }
    Write-Host "  结束 PID $ProcId（$Reason）"
    try {
        Stop-Process -Id $ProcId -Force -ErrorAction Stop
    } catch {
        Write-Host "  x 结束 PID $ProcId 失败：$($_.Exception.Message)" -ForegroundColor Red
        return
    }
    $script:killed++
}

# ---------- 1. 按端口找 ----------
$conns = @()
try { $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue } catch { }
if ($conns) {
    Write-Host "端口 $port 上有进程在监听，核对身份 ..."
    foreach ($pid2 in ($conns | Select-Object -ExpandProperty OwningProcess -Unique)) {
        if ($seen.ContainsKey($pid2)) { continue }
        $seen[$pid2] = $true
        Stop-PanelProcess -ProcId $pid2 -Reason "监听端口 $port"
    }
} else {
    Write-Host "端口 $port 没有被监听。"
}

# ---------- 2. 兜底：所有跑 panel.py 的 python ----------
if ($All) {
    $others = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
              Where-Object { $_.CommandLine -match 'panel\.py' }
    foreach ($o in $others) {
        if ($seen.ContainsKey([int]$o.ProcessId)) { continue }
        $seen[[int]$o.ProcessId] = $true
        Stop-PanelProcess -ProcId ([int]$o.ProcessId) -Reason "命令行匹配 panel.py"
    }
}

# ---------- 3. 等一下，确认端口真的空了 ----------
if ($killed -gt 0) {
    $busy = $true
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 150
        $still = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        if (-not $still) { $busy = $false; break }
    }
    Write-Host ""
    if ($busy) {
        Write-Host "[!] 进程已结束，但端口 $port 还在监听（可能是别的程序接手了）" -ForegroundColor Yellow
        Get-NetTCPConnection -LocalPort $port -State Listen | Select-Object LocalAddress, LocalPort, OwningProcess | Format-Table -AutoSize
        Start-Sleep -Seconds 3
        exit 1
    }
    Write-Host "[ok] 面板已停止，端口 $port 已释放。" -ForegroundColor Green
} else {
    Write-Host "[i] 没有找到在运行的面板，什么都没做。" -ForegroundColor Green
}
Start-Sleep -Seconds 2
exit 0
