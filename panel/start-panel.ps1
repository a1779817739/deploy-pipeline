<#
  start-panel.ps1 —— 后台启动部署面板（panel.py）

  链路（全程没有任何控制台窗口）：
    start-panel.vbs               双击入口，无窗口（.bat 双击必带黑窗口）
      → powershell -WindowStyle Hidden  跑本脚本
        → WMI Win32_Process.Create 拉起 pythonw.exe panel-daemon.py
            · pythonw 是 GUI 子系统解释器，天生不分配控制台，弹不出窗口
            · 父进程是 WmiPrvSE.exe，不在启动它的终端/代理会话的作业对象里，
              关终端、结束会话都不会带走面板
            · panel-daemon.py 把 stdout/stderr 指到 data/panel.log，日志照旧
  结果用一个 WinForms 小窗口告知（带「打开面板」按钮）。不用 WScript.Shell.Popup：
  被 wscript 以隐藏窗口拉起时它会继承 SW_HIDE，窗口存在但看不见。

  配置从 projects.json 的 server.bind / server.port 读取（默认 127.0.0.1:8770）。
  已在运行时只提示，不会起第二个实例（panel.py 遇到端口占用会直接退出）。

  参数：
    -NoBrowser   不自动打开浏览器（-Popup 模式下本来就不开）
    -Popup       结果只走窗口提示，控制台输出全部抑制（start-panel.vbs 用）

  用法：
    start-panel.vbs                      # 双击：完全无窗口
    start-panel.bat                      # 有控制台，看完整输出
    powershell -File start-panel.ps1 -Popup -NoBrowser
#>
param(
    [switch]$NoBrowser,
    [switch]$Popup
)

$ErrorActionPreference = 'Stop'
$panelDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $panelDir

$dataDir = Join-Path $panelDir 'data'
if (-not (Test-Path $dataDir)) { New-Item -ItemType Directory -Path $dataDir | Out-Null }
$logPath = Join-Path $dataDir 'panel.log'
$uiLog = Join-Path $dataDir 'ui-error.log'

# ---------- 输出 / 提示窗口 ----------
function Say([string]$Text, [string]$Color = 'Gray') {
    if (-not $Popup) { Write-Host $Text -ForegroundColor $Color }
}

function Write-UiError([string]$Where, $ErrorRecord) {
    try {
        $msg = "[{0}] {1}: {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Where, $ErrorRecord
        Add-Content -Path $uiLog -Value $msg -Encoding UTF8
    } catch { }
}

function Show-ResultWindow {
    param(
        [string]$Headline,
        [string[]]$Lines = @(),
        [string]$UrlToOpen = '',
        [int]$AutoCloseSeconds = 12,
        [switch]$IsError
    )
    if (-not $Popup) { return }
    try {
        Add-Type -AssemblyName System.Windows.Forms, System.Drawing
        [System.Windows.Forms.Application]::EnableVisualStyles()

        $form = New-Object System.Windows.Forms.Form
        $form.Text = '部署面板'
        $form.ClientSize = New-Object System.Drawing.Size(460, 176)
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
        $title.SetBounds(18, 16, 424, 26)
        $form.Controls.Add($title)

        $body = New-Object System.Windows.Forms.Label
        $body.Text = ($Lines -join "`r`n")
        $body.SetBounds(18, 50, 424, 60)
        $form.Controls.Add($body)

        if ($UrlToOpen) {
            $btnOpen = New-Object System.Windows.Forms.Button
            $btnOpen.Text = '打开面板'
            $btnOpen.SetBounds(242, 126, 100, 30)
            $btnOpen.Add_Click({ try { Start-Process $UrlToOpen } catch { }; $form.Close() })
            $form.AcceptButton = $btnOpen
            $form.Controls.Add($btnOpen)
        }

        $btnClose = New-Object System.Windows.Forms.Button
        $btnClose.Text = '关闭'
        $btnClose.SetBounds(350, 126, 92, 30)
        $btnClose.Add_Click({ $form.Close() })
        $form.Controls.Add($btnClose)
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
        Write-UiError 'Show-ResultWindow' $_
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
    } catch {
        Say "! projects.json 解析失败，使用默认 $($bind):$port" 'Yellow'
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
    # 无窗口模式不自动开浏览器：提示窗口里有「打开面板」按钮
    if ($NoBrowser -or $Popup) { return }
    try { Start-Process $U | Out-Null } catch { }
}

# ---------- 已在运行？ ----------
if (Test-Port -H $host4url -P $port) {
    $owner = (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
              Select-Object -First 1 -ExpandProperty OwningProcess)
    Say "[i] 面板已经在运行（PID $owner），地址 $url" 'Green'
    Say "    没有重复启动。要停掉它请用 stop-panel.vbs / stop-panel.bat。"
    Open-Panel $url
    Show-ResultWindow -Headline '面板已经在运行' `
        -Lines @("没有重复启动，当前地址： $url", "PID $owner") `
        -UrlToOpen $url -AutoCloseSeconds 15
    if (-not $Popup) { Start-Sleep -Seconds 2 }
    exit 0
}

# ---------- 找解释器 ----------
# pythonw.exe 和 python.exe 同目录；找不到 pythonw 就退而用 python（会带一个控制台）
$pyw = $null
$cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if ($cmd) { $pyw = $cmd.Source }
if (-not $pyw) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        $sibling = Join-Path (Split-Path -Parent $cmd.Source) 'pythonw.exe'
        if (Test-Path $sibling) { $pyw = $sibling }
    }
}
if (-not $pyw) {
    Say "x 找不到 pythonw.exe / python.exe，PATH 上没装 Python？" 'Red'
    Show-ResultWindow -Headline '启动失败' -Lines @("PATH 上找不到 pythonw.exe。", "请确认已安装 Python 并加入 PATH。") -IsError -AutoCloseSeconds 0
    exit 1
}

$daemon = Join-Path $panelDir 'panel-daemon.py'
if (-not (Test-Path $daemon)) {
    Say "x 找不到 $daemon" 'Red'
    Show-ResultWindow -Headline '启动失败' -Lines @("找不到", "  $daemon") -IsError -AutoCloseSeconds 0
    exit 1
}

# ---------- 准备日志 ----------
if ((Test-Path $logPath) -and ((Get-Item $logPath).Length -gt 10MB)) {
    Move-Item -Path $logPath -Destination "$logPath.1" -Force
}

# ---------- 拉起 ----------
Say "启动部署面板 ..." 'Cyan'
Say "  目录: $panelDir"
Say "  解释器: $pyw"
Say "  日志: $logPath"

$cmdLine = '"' + $pyw + '" "' + $daemon + '"'
try {
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create `
            -Arguments @{ CommandLine = $cmdLine } -ErrorAction Stop
} catch {
    Say "x 通过 WMI 启动失败：$($_.Exception.Message)" 'Red'
    Show-ResultWindow -Headline '启动失败' -Lines @("$($_.Exception.Message)", "", "日志：$logPath") -IsError -AutoCloseSeconds 0
    exit 1
}
if ($r.ReturnValue -ne 0) {
    Say "x 启动失败，Win32_Process.Create 返回 $($r.ReturnValue)" 'Red'
    Show-ResultWindow -Headline '启动失败' -Lines @("Win32_Process.Create 返回 $($r.ReturnValue)", "", "日志：$logPath") -IsError -AutoCloseSeconds 0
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
    Say "x 等了 10 秒端口 $port 还没起来。" 'Red'
    Say "  看一下日志尾部：" 'Yellow'
    if (Test-Path $logPath) { Get-Content $logPath -Tail 20 | ForEach-Object { Say "    $_" } }
    Show-ResultWindow -Headline '启动失败' -Lines @("等了 10 秒，端口 $port 还没起来。", "看日志：$logPath") -IsError -AutoCloseSeconds 0
    exit 1
}

# ---------- 报告 ----------
$pyPid = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
         Select-Object -First 1 -ExpandProperty OwningProcess
$proc = Get-Process -Id $pyPid -ErrorAction SilentlyContinue
Say ""
Say "[ok] 面板已启动并在后台常驻" 'Green'
Say "     地址: $url"
Say "     进程: PID $pyPid ($($proc.ProcessName))，启动器 PID $launcherPid"
Say "     日志: $logPath"
Open-Panel $url
Show-ResultWindow -Headline '面板已在后台启动' `
    -Lines @("地址： $url", "PID $pyPid · 关掉提示窗口不影响面板运行", "日志： data\panel.log") `
    -UrlToOpen $url -AutoCloseSeconds 20
if (-not $Popup) { Start-Sleep -Seconds 3 }
exit 0
