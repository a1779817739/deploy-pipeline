<#
.SYNOPSIS
    把本仓库生成的部署公钥装到服务器，验证 SSH 免密登录。

.DESCRIPTION
    幂等，可重复执行。做四件事：
      1. 确认工作目录里的部署私钥存在，并复制到 ~/.ssh/deploy_key（收紧 ACL）
      2. 从私钥推导公钥（沙箱里 ssh-keygen 写不了 .pub，所以用 -y 导出）
      3. 通过密码登录一次，把公钥追加到目标用户的 authorized_keys
      4. 用 BatchMode 验证真的能免密登录

    为什么分两次跑：
      - 第一次 -User root      ：初始化服务器前，root 需要先能免密（或密码）登录
      - bootstrap 建出 deployer 后
      - 第二次 -User deployer  ：日常部署用的就是这个用户

.PARAMETER Server
    目标服务器 IP / 域名（必填）

.PARAMETER User
    要把公钥装给哪个用户。root（默认）或 deployer。

.PARAMETER Port
    SSH 端口，默认 22。

.PARAMETER RootUser
    用来登录并写 authorized_keys 的账号，默认 root。必须是能免密 sudo 或本身就是 root。

.EXAMPLE
    .\install-deploy-key.ps1 -Server 10.0.2.11

.EXAMPLE
    # 初始化完服务器、deployer 已存在后
    .\install-deploy-key.ps1 -Server 10.0.2.11 -User deployer
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Server,

    [string]$User = 'root',
    [int]$Port = 22,
    [string]$RootUser = 'root',
    [string]$KeyPath
)

$ErrorActionPreference = 'Stop'

function Say  ($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Ok   ($m) { Write-Host "  $m" -ForegroundColor Green }
function Warn ($m) { Write-Host "  ! $m" -ForegroundColor Yellow }

function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments, [switch]$Quiet, [switch]$Interactive)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($Interactive) {
            & $Exe @Arguments
        } elseif ($Quiet) {
            & $Exe @Arguments 1>$null 2>$null
        } else {
            & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host $_ }
        }
        return $LASTEXITCODE
    } finally { $ErrorActionPreference = $old }
}

if ($User -notmatch '^[a-z_][a-z0-9_-]{0,31}$') {
    throw "用户名不合法：$User"
}

# ---------- 1. 定位私钥 ----------
$RepoRoot = $PSScriptRoot
if (-not $KeyPath) {
    $KeyPath = Join-Path $RepoRoot '.ssh-deploy\deploy_key'
}
if (-not (Test-Path $KeyPath)) {
    throw "找不到部署私钥：$KeyPath`n请先生成：ssh-keygen -t ed25519 -f `"$KeyPath`" -N `"`""
}

$homeSsh = Join-Path $env:USERPROFILE '.ssh'
$homeKey = Join-Path $homeSsh 'deploy_key'

Say "部署私钥：$KeyPath"

# 优先把私钥收进 ~/.ssh：这样 deploy.env 里可以统一写 ~/.ssh/deploy_key，
# 不依赖仓库目录位置。但某些环境（沙箱 / 无权限）写不进去，此时直接就地使用，
# 不要因此中断——关键是把公钥装上服务器并验证免密。
$useKey = (Resolve-Path $KeyPath).Path
if ($useKey -eq $homeKey) {
    Ok '已就位于 ~/.ssh'
} else {
    $copied = $false
    try {
        if (-not (Test-Path $homeSsh)) { New-Item -ItemType Directory -Path $homeSsh -Force | Out-Null }
        Copy-Item $KeyPath $homeKey -Force -ErrorAction Stop
        $copied = $true
        Ok "已复制到 $homeKey"
    } catch {
        Warn "无法写入 ~/.ssh（$($_.Exception.Message.Split([Environment]::NewLine)[0])）"
        Warn "改为直接使用仓库内私钥：$useKey"
        Warn "deploy.env 里请把 SSH_KEY 写成这个绝对路径"
    }
    if ($copied) { $useKey = $homeKey }
}

if ($useKey -eq $homeKey) {
    # Windows 上 OpenSSH 会检查私钥权限；只留当前用户可读
    $acl = icacls $homeKey /inheritance:r /grant:r "$($env:USERNAME):(F)" 2>&1
    if ($LASTEXITCODE -ne 0) {
        Warn "ACL 收紧失败（不影响从当前用户使用）：$acl"
    } else {
        Ok 'ACL 已收紧为仅当前用户'
    }
}

# ---------- 2. 导出公钥 ----------
Say '导出公钥'
$pub = & ssh-keygen -y -f $useKey 2>&1
if ($LASTEXITCODE -ne 0 -or -not $pub) {
    throw "无法从私钥导出公钥：$pub"
}
$pub = ($pub | Out-String).Trim()
Ok $pub

$fp = $null
# 上面 -lf 需要 .pub，改用管道方式
$tmpPub = Join-Path $env:TEMP ("dp-pub-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
[System.IO.File]::WriteAllText($tmpPub, $pub)
$fpLine = & ssh-keygen -lf $tmpPub 2>&1
Remove-Item $tmpPub -Force -ErrorAction SilentlyContinue
Ok "指纹：$fpLine"

# ---------- 3. 装到服务器 ----------
$commonOpts = @(
    '-o', 'ConnectTimeout=10',
    '-o', 'StrictHostKeyChecking=accept-new',
    '-o', 'ServerAliveInterval=15'
)

# 先探测是否已经能免密
$probe = $commonOpts + @('-o','BatchMode=yes','-i',$useKey,'-o','IdentitiesOnly=yes',
                        '-p',"$Port","$User@$Server",'true')
$already = ((Invoke-Native 'ssh' $probe -Quiet) -eq 0)

if ($already) {
    Ok "$User@$Server 已经免密可用，跳过安装"
} else {
    Say "安装公钥：$RootUser@$Server -> $User 的 authorized_keys"
    Warn '需要输入一次 SSH 密码（写 authorized_keys 用）'

    # 远端脚本：以 root 身份为 $User 建目录并追加公钥
    $remoteScript = @'
set -eu
TARGET_USER='__USER__'
PUB='__PUB__'

id "$TARGET_USER" >/dev/null 2>&1 || { echo "用户不存在：$TARGET_USER" >&2; exit 1; }

HOME_DIR="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
[ -n "$HOME_DIR" ] || { echo "取不到家目录：$TARGET_USER" >&2; exit 1; }

install -d -m 700 -o "$TARGET_USER" -g "$TARGET_USER" "$HOME_DIR/.ssh"
AK="$HOME_DIR/.ssh/authorized_keys"
touch "$AK"

if grep -qF "$PUB" "$AK" 2>/dev/null; then
  echo "  公钥已存在，跳过"
else
  printf '%s\n' "$PUB" >> "$AK"
  echo "  公钥已追加"
fi

chown "$TARGET_USER:$TARGET_USER" "$AK"
chmod 600 "$AK"
echo "  完成：$AK"
'@
    $remoteScript = $remoteScript.Replace('__USER__', $User).Replace('__PUB__', $pub)

    # 走 stdin 传脚本，避免 PowerShell 对含换行/引号的参数二次拆分
    $scriptFile = Join-Path $env:TEMP ("dp-keyinstall-" + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.sh')
    [System.IO.File]::WriteAllText($scriptFile, $remoteScript.Replace("`r`n", "`n"),
        (New-Object System.Text.UTF8Encoding($false)))

    $sshArgs = @('-p', "$Port") + $commonOpts + @("$RootUser@$Server", 'bash -s')
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $cmdLine = "ssh " + ($sshArgs -join ' ') + ' < "' + $scriptFile + '"'
        & cmd /c $cmdLine
        $rc = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
        Remove-Item $scriptFile -Force -ErrorAction SilentlyContinue
    }
    if ($rc -ne 0) { throw "安装公钥失败（退出码 $rc）。检查密码、用户是否存在、磁盘空间。" }
}

# ---------- 4. 验证免密 ----------
Say "验证免密：$User@$Server"
$verify = $commonOpts + @('-o','BatchMode=yes','-i',$useKey,'-o','IdentitiesOnly=yes',
                         '-p',"$Port","$User@$Server",'echo ok; id -un')
$rcVerify = Invoke-Native 'ssh' $verify -Quiet
if ($rcVerify -ne 0) {
    throw "免密验证失败。手工排查：ssh -i `"$useKey`" -p $Port $User@$Server"
}
Ok '免密可用'

Write-Host ''
Write-Host '========== 完成 ==========' -ForegroundColor Green
Write-Host @"

用户    : $User@$Server
私钥    : $useKey
指纹    : $fpLine

下一步：

  1) 初始化服务器（会创建 deployer 用户）
       APP_NAME=<应用名> SERVICE_EXEC='<启动命令>' HEALTH_URL='<健康检查地址>' \
         bash local/bootstrap.sh

  2) deployer 建好后，再跑一次本脚本把公钥装给它：
       .\install-deploy-key.ps1 -Server $Server -User deployer

  3) 在项目目录写 deploy.env，然后：
       bash local/deploy-here.sh --dry-run
       bash local/deploy-here.sh

"@ -ForegroundColor Gray
