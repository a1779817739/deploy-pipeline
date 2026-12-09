<#
  stop-panel.ps1 —— 停止后台常驻的部署面板（panel.py）

  只结束"正在监听目标端口、并且命令行里确实是 panel.py"的 python 进程，
  端口被别的程序占用时不会误伤。

  参数：
    -Popup   结果用窗口提示（给无控制台入口 stop-panel.vbs 用）
    -All     顺带清掉所有跑 panel.py 的 python（含其它端口）

  用法：
    stop-panel.vbs
    stop-panel.bat
    powershell -File stop-panel.ps1 -Popup -All
#>
param(
    [switch]$All,
    [switch]$Popup
)

$ErrorActionPreference = 'Stop'
$panelDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $panelDir

# ---------- 输出 / 提示窗口 ----------
function Say([string]$Text, [string]$Color = 'Gray') {
    if (-not $Popup) { Write-Host $Text -ForegroundColor $Color }
}

function Show-ResultWindow {
    param(
        [string]$Headline,
        [string[]]$Lines = @(),
        [int]$AutoCloseSeconds = 12,
        [switch]$IsError
    )
    if (-not $Popup) { return }
    try {
        Add-Type -AssemblyName System.Windows.Forms, System.Drawing
        [System.Windows.Forms.Application]::EnableVisualStyles()

        $form = New-Object System.Windows.Forms.Form
        $form.Text = '部署面板'
        $form.ClientSize = New-Object System.Drawing.Size(430, 168)
        $form.StartPosition = 'CenterScreen'
        $form.FormBorderStyle = 'FixedDialog'
        $form.MaximizeBox = $false
        $form.MinimizeBox = $false
        $form.TopMost = $true
        $form.ShowInTaskbar = $true
        $form.Font = [System.Drawing.SystemFonts]::MessageBoxFont

        $title = New-Object System.Windows.Forms.Label
        $title.Text = $Headline
        $title.Font = New-Object System.Drawing.Font($form.Font.FontFamily, 11, [System.Drawing.FontStyle]::Bold)
        if ($IsError) { $title.ForeColor = [System.Drawing.Color]::FromArgb(192, 32, 32) }
        $title.SetBounds(18, 16, 394, 26)
        $form.Controls.Add($title)

        $body = New-Object System.Windows.Forms.Label
        $body.Text = ($Lines -join "`r`n")
        $body.SetBounds(18, 48, 394, 62)
        $form.Controls.Add($body)

        $btnClose = New-Object System.Windows.Forms.Button
        $btnClose.Text = '关闭'
        $btnClose.SetBounds(316, 122, 96, 30)
        $btnClose.Add_Click({ $form.Close() })
        $form.Controls.Add($btnClose)
        $form.AcceptButton = $btnClose
        $form.CancelButton = $btnClose

        if ($AutoCloseSeconds -gt 0) {
            $timer = New-Object System.Windows.Forms.Timer
            $timer.Interval = $AutoCloseSeconds * 1000
            $timer.Add_Tick({ $timer.Stop(); $form.Close() })
            $timer.Start()
        }

        $null = $form.ShowDialog()
        if ($timer) { $timer.Dispose() }
        $form.Dispose()
    } catch {
    }
}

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
$blocked = @()
$seen = @{}

function Stop-PanelProcess {
    param([int]$ProcId, [string]$Reason)
    $ci = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcId" -ErrorAction SilentlyContinue
    if (-not $ci) { return }
    if ($ci.Name -notmatch '^(python|py)') {
        Say "[skip] PID $ProcId 是 $($ci.Name)，不是 python，不动它（$Reason）" 'Yellow'
        $script:blocked += "端口 $port 被 $($ci.Name) 占用"
        return
    }
    if ($ci.CommandLine -notmatch 'panel(-daemon)?\.py') {
        Say "[skip] PID $ProcId 是 python，但命令行里没有 panel.py / panel-daemon.py，不动它：" 'Yellow'
        Say "        $($ci.CommandLine)"
        $script:blocked += "PID $ProcId 不是面板进程"
        return
    }
    Say "  结束 PID $ProcId（$Reason）"
    try {
        Stop-Process -Id $ProcId -Force -ErrorAction Stop
    } catch {
        Say "  x 结束 PID $ProcId 失败：$($_.Exception.Message)" 'Red'
        $script:blocked += "结束 PID $ProcId 失败"
        return
    }
    $script:killed++
}

# ---------- 1. 按端口找 ----------
$conns = @()
try { $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue } catch { }
if ($conns) {
    Say "端口 $port 上有进程在监听，核对身份 ..."
    foreach ($pid2 in ($conns | Select-Object -ExpandProperty OwningProcess -Unique)) {
        if ($seen.ContainsKey($pid2)) { continue }
        $seen[$pid2] = $true
        Stop-PanelProcess -ProcId $pid2 -Reason "监听端口 $port"
    }
} else {
    Say "端口 $port 没有被监听。"
}

# ---------- 2. 兜底：所有跑 panel.py 的 python ----------
if ($All) {
    $others = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
              Where-Object { $_.CommandLine -match 'panel(-daemon)?\.py' }
    foreach ($o in $others) {
        if ($seen.ContainsKey([int]$o.ProcessId)) { continue }
        $seen[[int]$o.ProcessId] = $true
        Stop-PanelProcess -ProcId ([int]$o.ProcessId) -Reason "命令行匹配 panel-daemon.py"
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
    Say ""
    if ($busy) {
        Say "[!] 进程已结束，但端口 $port 还在监听（可能是别的程序接手了）" 'Yellow'
        Get-NetTCPConnection -LocalPort $port -State Listen |
            Select-Object LocalAddress, LocalPort, OwningProcess |
            ForEach-Object { Say "    $($_.LocalAddress):$($_.LocalPort)  PID $($_.OwningProcess)" }
        Show-ResultWindow -Headline '没有完全停干净' -Lines @("面板进程已结束，", "但端口 $port 仍被别的程序占用。") -IsError -AutoCloseSeconds 0
        if (-not $Popup) { Start-Sleep -Seconds 3 }
        exit 1
    }
    Say "[ok] 面板已停止，端口 $port 已释放。" 'Green'
    Show-ResultWindow -Headline '面板已停止' -Lines @("端口 $port 已释放。", "现在可以直接关掉这个窗口。") -AutoCloseSeconds 3
} else {
    if ($blocked.Count -gt 0) {
        Say "[!] 没有结束任何进程：$($blocked -join '；')" 'Yellow'
        Show-ResultWindow -Headline '没有结束任何进程' -Lines $blocked -IsError -AutoCloseSeconds 0
        if (-not $Popup) { Start-Sleep -Seconds 3 }
        exit 1
    }
    Say "[i] 没有找到在运行的面板，什么都没做。" 'Green'
    Show-ResultWindow -Headline '面板没有在运行' -Lines @("端口 $port 上没有 panel.py，什么都没做。") -AutoCloseSeconds 3
}
if (-not $Popup) { Start-Sleep -Seconds 2 }
exit 0
