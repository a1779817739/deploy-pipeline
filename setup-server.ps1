<#
.SYNOPSIS
    一条命令搞定服务器接入：你只填 IP，其余全自动。

.DESCRIPTION
    幂等，可重复执行：
      1. 本机生成专用部署密钥（空口令，BatchMode 可用）
      2. 打包 server/ 脚本传到服务器并执行初始化
         （deployer 用户 / 目录树 / 三个脚本 / pipeline.env / sudoers 白名单 / systemd 单元）
      3. 公钥装进 deployer 的 authorized_keys
      4. 验证免密登录，生成本机 deploy.env

.PARAMETER Server
    目标服务器 IP 或域名（唯一必填项）。

.PARAMETER StartCmd
    服务启动命令（写进 systemd 的 ExecStart）。
    **支持短命令**：只写产物内的相对路径即可，例如
        start.sh start        （jar 包常见）
        sh bin/startup.sh     （tomcat 常见）
        bin/agent             （Go 单二进制）
    脚本会自动生成 <APP_ROOT>/bin/restart.sh，先 cd 到 current/app 再执行，
    所以不用写 {root}/current/app/... 这种全路径。
    若你写绝对路径（/usr/bin/java -jar ...），则原样使用，不包装。

.PARAMETER RestartCmd
    不用 systemd 时的重启命令，同样**支持短命令**（同上自动 cd 到产物目录）。
    例如：start.sh start / supervisorctl restart myapp / /opt/app/bin/restart.sh

.PARAMETER HealthUrl
    健康检查地址，必须是**服务器本机**能访问的 URL。

.EXAMPLE
    # jar 包：短命令即可，自动在 current/app 下执行
    .\setup-server.ps1 -Server 10.0.2.11 -AppName order-service `
        -StartCmd 'start.sh start' `
        -HealthUrl 'http://127.0.0.1:8081/actuator/health'

.EXAMPLE
    # tomcat
    .\setup-server.ps1 -Server 10.0.2.11 -AppName webapp `
        -StartCmd 'sh bin/startup.sh' `
        -HealthUrl 'http://127.0.0.1:8080/'

.EXAMPLE
    # Go 单二进制
    .\setup-server.ps1 -Server 10.0.2.11 -AppName agent `
        -StartCmd 'bin/agent' `
        -HealthUrl 'http://127.0.0.1:9090/health'

.EXAMPLE
    # 不用 systemd，自己管理进程
    .\setup-server.ps1 -Server 10.0.2.11 -AppName myapp `
        -NoSystemd -RestartCmd 'start.sh start'

.EXAMPLE
    # 最小用法：只给 IP
    .\setup-server.ps1 -Server 10.0.2.11
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Server,

    [string]$AppName = 'myapp',
    [string]$AppRoot,
    [string]$RootUser = 'root',
    [string]$DeployUser = 'deployer',
    [int]$SshPort = 22,
    [string]$HealthMethod = 'http',
    [string]$HealthUrl = 'http://127.0.0.1:8080/health',
    [string]$HealthCmd = '',
    [string]$StartCmd = '',
    [int]$KeepReleases = 5,
    [string]$KeyPath,
    [string]$ProjectDir,
    [switch]$NoSystemd,
    # 不用 systemd 时，部署完成后由 deploy.sh 调用的重启脚本（路径相对 APP_ROOT）。
    # 不提供则切换软链后不会重启进程（会有明确警告）。
    [string]$RestartCmd = '',
    [switch]$KeepTemp
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# ============================================================
# 0. 参数规范化
# ============================================================
if ($AppName -notmatch '^[a-z][a-z0-9-]{1,30}$') {
    throw "AppName 不合法：'$AppName'。要求小写字母开头，仅含 a-z 0-9 -，长度 2-31。例：order-service"
}
if (-not $AppRoot) { $AppRoot = "/opt/$AppName" }
if ($NoSystemd -and $StartCmd) {
    Write-Host '  ! -NoSystemd 已指定，忽略 -StartCmd（如需重启请用 -RestartCmd）。' -ForegroundColor Yellow
    $StartCmd = ''
}
# {root} 占位符替换成实际根目录（bootstrap.sh 本身不做替换）
$StartCmd = $StartCmd.Replace('{root}', $AppRoot)
$RestartCmd = $RestartCmd.Replace('{root}', $AppRoot)

if (-not $KeyPath) {
    $KeyPath = Join-Path $env:USERPROFILE ".ssh\deploy_key_$AppName"
}

$RepoRoot   = $PSScriptRoot
$ServerDir  = Join-Path $RepoRoot 'server'
$Bootstrap  = Join-Path $RepoRoot 'local\bootstrap.sh'

foreach ($f in @('deploy.sh', 'rollback.sh', 'healthcheck.sh')) {
    if (-not (Test-Path (Join-Path $ServerDir $f))) {
        throw "缺少 server\$f —— 请在 deploy-pipeline 仓库根目录下运行本脚本。"
    }
}
if (-not (Test-Path $Bootstrap)) { throw '缺少 local\bootstrap.sh' }

function Say  ($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Ok   ($m) { Write-Host "  $m" -ForegroundColor Green }
function Warn ($m) { Write-Host "  ! $m" -ForegroundColor Yellow }

# 原生命令调用：把 escaper 从 ErrorActionPreference=Stop 里隔离出来
# （真实 ssh 常往 stderr 写 banner / host key 警告，不能当致命错误）
function Invoke-Native {
    param(
        [string]   $Exe,
        [string[]] $Arguments,
        [switch]   $Quiet,
        # 需要用户交互（输入密码）时必须用：不做任何重定向，
        # 否则密码提示（走 stderr）会被吞掉，用户根本没法输入。
        [switch]   $Interactive
    )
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
    } finally {
        $ErrorActionPreference = $old
    }
}

# 放进 bash 单引号上下文前必须转义
function Quote-Bash([string]$v) {
    if ($null -eq $v) { return '' }
    return $v.Replace("'", "'\''")
}

# ============================================================
# 1. 本机部署密钥
# ============================================================
Say "本机部署密钥：$KeyPath"
$PubKeyFile = "$KeyPath.pub"
if (Test-Path $KeyPath) {
    Ok '已存在，复用'
} else {
    $sshDir = Split-Path $KeyPath -Parent
    if (-not (Test-Path $sshDir)) { New-Item -ItemType Directory -Path $sshDir -Force | Out-Null }
    # PowerShell 5.1 会把空字符串参数吃掉，必须经 cmd /c 传 -N ""
    $out = cmd /c "ssh-keygen -t ed25519 -f `"$KeyPath`" -N `"`" -C `"deploy-pipeline-$AppName`" 2>&1"
    if (-not (Test-Path $KeyPath)) { throw "密钥生成失败：`n$($out -join "`n")" }
    Ok '已生成（空口令，符合 BatchMode 要求）'
}
$PubKeyText = (Get-Content $PubKeyFile -Raw).Trim()
if (-not $PubKeyText) { throw "公钥为空：$PubKeyFile" }

# ============================================================
# 2. 准备上传包（server/ + bootstrap + run.sh）
# ============================================================
$stage = Join-Path $env:TEMP ("dp-stage-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $stage 'local') -Force | Out-Null

Copy-Item $ServerDir (Join-Path $stage 'server') -Recurse -Force
Copy-Item $Bootstrap (Join-Path $stage 'local\bootstrap.sh') -Force

# run.sh：在服务器上执行的编排脚本。参数已转义并内联，避免引号/长度问题。
$runSh = @"
#!/usr/bin/env bash
set -euo pipefail
cd "`$(dirname "`$0")"

APP_NAME='$(Quote-Bash $AppName)'
APP_ROOT='$(Quote-Bash $AppRoot)'
SERVICE_NAME='$(Quote-Bash $AppName)'
DEPLOY_USER='$(Quote-Bash $DeployUser)'
HEALTH_METHOD='$(Quote-Bash $HealthMethod)'
HEALTH_URL='$(Quote-Bash $HealthUrl)'
HEALTH_CMD='$(Quote-Bash $HealthCmd)'
SERVICE_EXEC='$(Quote-Bash $StartCmd)'
RESTART_CMD='$(Quote-Bash $RestartCmd)'
KEEP_RELEASES='$KeepReleases'
export APP_NAME APP_ROOT SERVICE_NAME DEPLOY_USER HEALTH_METHOD HEALTH_URL HEALTH_CMD SERVICE_EXEC RESTART_CMD KEEP_RELEASES

bash local/bootstrap.sh

echo
echo '==> 安装公钥'
PUB='$(Quote-Bash $PubKeyText)'
DU="`$DEPLOY_USER"
id "`$DU" >/dev/null 2>&1 || { echo "部署用户 `$DU 不存在" >&2; exit 1; }
install -d -m 700 -o "`$DU" -g "`$DU" "/home/`$DU/.ssh"
AK="/home/`$DU/.ssh/authorized_keys"
touch "`$AK"
if grep -qF "`$PUB" "`$AK" 2>/dev/null; then
  echo '  公钥已存在，跳过'
else
  printf '%s\n' "`$PUB" >> "`$AK"
  echo '  公钥已追加'
fi
chown "`$DU:`$DU" "`$AK"
chmod 600 "`$AK"

echo
echo '==> 服务器端就绪'
readlink -f "`$APP_ROOT/current" 2>/dev/null || echo "  （尚无版本，首次发布后出现 current）"
"@
# UTF-8 无 BOM 写出，否则 bash 会在脚本首行吃到 BOM
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $stage 'run.sh'), $runSh, $utf8NoBom)

$pkg = Join-Path $env:TEMP ("dp-pkg-" + [guid]::NewGuid().ToString('N') + '.tar.gz')
& tar -czf $pkg -C $stage .
if ($LASTEXITCODE -ne 0) { throw 'tar 打包失败' }
Ok ("待上传包 {0:N1} KB" -f ((Get-Item $pkg).Length / 1KB))

# ============================================================
# 3. 连通性预检
# ============================================================
Say "目标 $RootUser@$Server`:$SshPort   APP_ROOT=$AppRoot"

$commonOpts = @(
    '-o', 'ConnectTimeout=10',
    '-o', 'StrictHostKeyChecking=accept-new',
    '-o', 'ServerAliveInterval=15',
    '-o', 'ServerAliveCountMax=4'
)

# 先试：现有默认身份能否直接免密登 root
$probeArgs = $commonOpts + @('-o','BatchMode=yes','-p',"$SshPort","$RootUser@$Server",'true')
$rcProbe = Invoke-Native 'ssh' $probeArgs -Quiet
$rootReady = ($rcProbe -eq 0)
if ($rootReady) { Ok 'root 已可免密登录（复用现有身份）' } else { Warn 'root 需要密码登录（会提示一次）' }

# 再用部署密钥试 root
if (-not $rootReady) {
    $keyProbeArgs = $commonOpts + @('-o','BatchMode=yes','-o','IdentitiesOnly=yes','-i',$KeyPath,'-p',"$SshPort","$RootUser@$Server",'true')
    $rcKey = Invoke-Native 'ssh' $keyProbeArgs -Quiet
    if ($rcKey -eq 0) { $rootReady = $true; Ok '部署密钥已可登录 root' }
}

# 认证参数：root 免密时不需要 -i（走默认身份）；否则带上密钥（密码仍会提示）
$authArgs = @()
if (-not $rootReady) { $authArgs = @('-i', $KeyPath, '-o', 'IdentitiesOnly=yes') }

# ============================================================
# 4. 上传 + 执行
# ============================================================
$remotePkg = "/tmp/dp-boot-$([guid]::NewGuid().ToString('N').Substring(0,12)).tar.gz"

Say "上传到 $Server`:$remotePkg"
$scpArgs = @('-P', "$SshPort") + $commonOpts + $authArgs + @($pkg, "$RootUser@$Server`:$remotePkg")
if (-not $rootReady) { Warn '如果提示，请输入 root 密码（第一次会问）' }
$rc = Invoke-Native 'scp' $scpArgs -Interactive
if ($rc -ne 0) { throw "上传失败（scp 退出码 $rc）。检查 IP / 端口 / root 密码 / 磁盘空间。" }
Ok '上传完成'

Say '服务器端初始化'
# 远端命令保持极短，所有参数都在 run.sh 里
$remoteCmd = "set -eu; D=`$(mktemp -d /tmp/dp-XXXXXX); trap 'rm -rf `"`$D`"' EXIT; tar -xzf '$remotePkg' -C `"`$D`"; bash `"`$D/run.sh`"; rm -f '$remotePkg'"

$sshArgs = @('-p', "$SshPort") + $commonOpts + $authArgs + @("$RootUser@$Server", $remoteCmd)
$rc = Invoke-Native 'ssh' $sshArgs -Interactive
if ($rc -ne 0) {
    throw "远端初始化失败（退出码 $rc）。常见原因：密码错误 / 非 root 且无免密 sudo / 缺 tar。"
}

# ============================================================
# 5. 验证免密 + 生成 deploy.env
# ============================================================
Say '验证部署用户免密登录'
$verifyArgs = $commonOpts + @('-o','BatchMode=yes','-o','IdentitiesOnly=yes','-i',$KeyPath,'-p',"$SshPort","$DeployUser@$Server",'echo ok; id -un')
$rcVerify = Invoke-Native 'ssh' $verifyArgs -Quiet
if ($rcVerify -ne 0) {
    Warn "免密尚未生效。手动确认：ssh -i `"$KeyPath`" -p $SshPort $DeployUser@$Server"
} else {
    Ok "$DeployUser@$Server 免密可用"
}

Say '生成 deploy.env'
if (-not $ProjectDir) { $ProjectDir = $RepoRoot }
if (-not (Test-Path $ProjectDir)) { New-Item -ItemType Directory -Path $ProjectDir -Force | Out-Null }
$envPath = Join-Path $ProjectDir 'deploy.env'

$envLines = @(
    '# 由 setup-server.ps1 生成',
    "APP_NAME=$AppName",
    "APP_ROOT=$AppRoot",
    "SERVICE_NAME=$AppName",
    '',
    "SSH_HOST=$Server",
    "SSH_PORT=$SshPort",
    "SSH_USER=$DeployUser",
    "SSH_KEY=$($KeyPath -replace '\\','/')",
    'STRICT_HOST_KEY=accept-new',
    '',
    '# 构建命令（改成你的）：',
    '#   Java: ./mvnw -B -ntp -DskipTests package',
    '#   Node: npm ci && npm run build',
    "#   Go:   CGO_ENABLED=0 go build -trimpath -o bin/$AppName ./cmd/$AppName",
    "BUILD_CMD='echo 请改成你的构建命令'",
    '',
    "ARTIFACT_PATH=target/$AppName.jar",
    'OUT_DIR=dist-pkg'
)
[System.IO.File]::WriteAllText($envPath, ($envLines -join "`n") + "`n", $utf8NoBom)
Ok $envPath

# ============================================================
# 清理
# ============================================================
if (-not $KeepTemp) {
    Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item $pkg -Force -ErrorAction SilentlyContinue
} else {
    Warn "保留临时文件：$stage / $pkg"
}

$repoUnix = $RepoRoot -replace '\\','/'
Write-Host ''
Write-Host '========== 完成 ==========' -ForegroundColor Green
Write-Host @"

服务器    : $Server
部署目录  : $AppRoot
部署用户  : $DeployUser
部署密钥  : $KeyPath
配置生成  : $envPath

下一步：

  1) 把 deploy.env 复制进你的代码目录
  2) 改两行：BUILD_CMD、ARTIFACT_PATH
  3) 先演练，再正式发（在代码目录下执行）：

       bash $repoUnix/local/deploy-here.sh --dry-run
       bash $repoUnix/local/deploy-here.sh

回滚与排错（服务器上）：

  sudo -u $DeployUser $AppRoot/bin/rollback.sh --list
  sudo -u $DeployUser $AppRoot/bin/rollback.sh
  tail -f /var/log/$AppName-deploy.log

"@ -ForegroundColor Gray
