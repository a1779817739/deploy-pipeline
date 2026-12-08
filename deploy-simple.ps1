<#
.SYNOPSIS
    极简部署：上传包 → 备份包 → 执行脚本。仅此三步。

.DESCRIPTION
    服务器上**不做**任何其他动作：
      不建用户、不写 sudoers、不装 systemd、不写任何环境变量文件。

    远端只执行等价的三条操作：
      1. scp 上传 tar.gz 到 /tmp
      2. mv 旧目录为 .bak.<时间戳>
      3. tar 解压 + 在目录里执行你给的脚本

.PARAMETER Server
    服务器 IP 或域名

.PARAMETER Artifact
    本地要上传的产物：文件或目录（相对当前目录或绝对路径）

.PARAMETER AppDir
    服务器上的目标目录，例如 /opt/myapp

.PARAMETER StartCmd
    解压后在目标目录里执行的脚本，例如：
        start.sh start
        sh bin/startup.sh
        bin/agent
    留空则只解压不执行。

.EXAMPLE
    .\deploy-simple.ps1 -Server 10.0.2.11 -Artifact target\app.jar `
        -AppDir /opt/myapp -StartCmd 'start.sh start'

.EXAMPLE
    # 先构建，再上传部署
    .\deploy-simple.ps1 -Server 10.0.2.11 -Artifact dist `
        -AppDir /opt/web -StartCmd 'sh bin/startup.sh' `
        -BuildCmd 'npm run build'
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Server,

    [Parameter(Mandatory = $true, Position = 1)]
    [string]$Artifact,

    [Parameter(Mandatory = $true, Position = 2)]
    [string]$AppDir,

    [string]$StartCmd = '',
    [string]$BuildCmd = '',
    [string]$User = 'root',
    [int]$Port = 22,
    [string]$KeyPath = '',
    [int]$KeepBackups = 5
)

$ErrorActionPreference = 'Stop'

# 控制台代码页可能是 936(GBK)，中文输出会乱码。切到 UTF-8。
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch { }

function Say  ($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Ok   ($m) { Write-Host "  $m" -ForegroundColor Green }
function Warn ($m) { Write-Host "  ! $m" -ForegroundColor Yellow }

# 原生命令：不让 stderr 触发 Stop，也保留密码交互能力
function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments, [switch]$Quiet)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($Quiet) { & $Exe @Arguments 1>$null 2>$null }
        else        { & $Exe @Arguments }
        return $LASTEXITCODE
    } finally { $ErrorActionPreference = $old }
}

function Quote-Bash([string]$v) {
    if ($null -eq $v) { return '' }
    return $v.Replace("'", "'\''")
}

# ---------- 0. 前置 ----------
if (-not $AppDir.StartsWith('/')) {
    throw "AppDir 必须是服务器上的绝对路径，例如 /opt/myapp（当前：$AppDir）"
}

$sshOpts = @(
    '-o', 'StrictHostKeyChecking=accept-new',
    '-o', 'ConnectTimeout=15',
    '-o', 'ServerAliveInterval=15'
)
$authOpts = @()
if ($KeyPath) {
    if (-not (Test-Path $KeyPath)) { throw "私钥不存在：$KeyPath" }
    $authOpts = @('-i', $KeyPath, '-o', 'IdentitiesOnly=yes')
}
$target = "$User@$Server"

# ---------- 1. 构建（可选） ----------
if ($BuildCmd) {
    Say "构建：$BuildCmd"
    $rc = Invoke-Native 'cmd' @('/c', $BuildCmd)
    if ($rc -ne 0) { throw "构建失败（退出码 $rc），未上传" }
    Ok '构建完成'
}

if (-not (Test-Path $Artifact)) { throw "产物不存在：$Artifact" }
$Artifact = (Resolve-Path $Artifact).Path

# ---------- 2. 打包 ----------
Say '打包'
$tmpPkg = Join-Path $env:TEMP ("pkg-" + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.tar.gz')
$isDir = Test-Path $Artifact -PathType Container
if ($isDir) {
    # 目录：把「内容」放在包根，解压后目标目录里就是文件本身
    & tar -czf $tmpPkg -C $Artifact .
} else {
    & tar -czf $tmpPkg -C (Split-Path $Artifact -Parent) (Split-Path $Artifact -Leaf)
}
if ($LASTEXITCODE -ne 0) { throw 'tar 打包失败' }
Ok ("{0:N1} KB  {1}" -f ((Get-Item $tmpPkg).Length / 1KB), $(if ($isDir) { '目录内容' } else { '单文件' }))

$remotePkg = "/tmp/dp-" + [guid]::NewGuid().ToString('N').Substring(0, 8) + ".tar.gz"

# ---------- 3. 上传 ----------
Say "上传到 $target`:$remotePkg"
if (-not $BuildCmd) { Warn '如果提示，请输入密码' }
$scpArgs = @('-P', "$Port") + $sshOpts + $authOpts + @($tmpPkg, "${target}:${remotePkg}")
$rc = Invoke-Native 'scp' $scpArgs
Remove-Item $tmpPkg -Force -ErrorAction SilentlyContinue
if ($rc -ne 0) { throw "上传失败（scp 退出码 $rc）" }
Ok '上传完成'

# ---------- 4. 备份 + 解压 + 执行脚本 ----------
Say '服务器端：备份 → 解压 → 执行脚本'

# 单引号 here-string：PowerShell 不做任何展开，bash 的 $VAR 原样保留。
# 用 __XXX__ 占位符替换，避免与 bash 变量语法冲突。
$remoteTemplate = @'
set -eu
APP_DIR=__APP_DIR__
PKG=__PKG__
START_CMD=__START_CMD__
KEEP=__KEEP__

# 全部转成绝对路径：后面要 cd 进产物目录，相对路径会解析错、导致删错/找不到备份
case "$APP_DIR" in
  /*) ;;
  *) APP_DIR="$(pwd)/$APP_DIR" ;;
esac
case "$PKG" in
  /*) ;;
  *) PKG="$(pwd)/$PKG" ;;
esac

[ -f "$PKG" ] || { echo "包不存在：$PKG" >&2; exit 1; }

TS=$(date +%Y%m%d-%H%M%S)
BAK="$APP_DIR.bak.$TS"

if [ -e "$APP_DIR" ]; then
  mv "$APP_DIR" "$BAK"
  echo "  备份：$BAK"
else
  BAK=''
fi

mkdir -p "$APP_DIR"
if ! tar -xzf "$PKG" -C "$APP_DIR"; then
  echo "  解压失败，还原备份" >&2
  rm -rf "$APP_DIR"
  [ -n "$BAK" ] && mv "$BAK" "$APP_DIR"
  exit 1
fi
rm -f "$PKG"
echo "  解压完成：$APP_DIR"

if [ -n "$START_CMD" ]; then
  echo "  执行：$START_CMD"
  # 子 shell 里 cd 并执行，失败不会污染本脚本的工作目录
  if ! ( cd "$APP_DIR" && sh -c "$START_CMD" ); then
    echo "  脚本执行失败，还原备份" >&2
    rm -rf "$APP_DIR"
    [ -n "$BAK" ] && mv "$BAK" "$APP_DIR" && echo "  已还原：$APP_DIR"
    exit 1
  fi
fi

# 只保留最近 N 个备份
if [ "$KEEP" -ge 0 ]; then
  ls -1dt "$APP_DIR".bak.* 2>/dev/null | tail -n +$((KEEP + 1)) | while read -r d; do
    rm -rf "$d"
  done || true
fi

echo "  完成"
'@

$remote = $remoteTemplate.
    Replace('__APP_DIR__',   "'" + (Quote-Bash $AppDir) + "'").
    Replace('__PKG__',       "'" + (Quote-Bash $remotePkg) + "'").
    Replace('__START_CMD__', "'" + (Quote-Bash $StartCmd) + "'").
    Replace('__KEEP__',      "$KeepBackups")

# 远端脚本走 stdin（ssh ... 'bash -s'），不使用命令行参数。
# 原因：PowerShell 传含换行的参数会被拆成多个 argv，远端只拿到第一行——
# 这是实测确认过的坑，base64 塞进单引号同样会被 PowerShell 二次拆分。
$scriptFile = Join-Path $env:TEMP ("dp-remote-" + [guid]::NewGuid().ToString('N').Substring(0, 8) + ".sh")
[System.IO.File]::WriteAllText($scriptFile, $remote.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding($false)))

$sshArgs = @('-p', "$Port") + $sshOpts + $authOpts + @($target, 'bash -s')
try {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    # 用 cmd 重定向保证字节原样送入 ssh 的 stdin
    $cmdLine = "ssh " + ($sshArgs -join ' ') + ' < "' + $scriptFile + '"'
    & cmd /c $cmdLine
    $rc = $LASTEXITCODE
    $ErrorActionPreference = $old
} finally {
    Remove-Item $scriptFile -Force -ErrorAction SilentlyContinue
}
if ($rc -ne 0) { throw "服务器端执行失败（退出码 $rc）" }

Write-Host ''
Write-Host '========== 部署完成 ==========' -ForegroundColor Green
Write-Host @"

目标    : $target
目录    : $AppDir
脚本    : $(if ($StartCmd) { $StartCmd } else { '（未指定，仅解压）' })
备份    : $AppDir.bak.<时间戳>（保留最近 $KeepBackups 个）

"@ -ForegroundColor Gray
