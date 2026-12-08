#!/usr/bin/env bash
#
# bootstrap.sh — 一台全新的 Linux 服务器，一条命令装好部署所需的一切。
#
# 装的内容：
#   /opt/<app>/bin/deploy.sh         部署（切换/重启/健康检查/失败回滚）
#   /opt/<app>/bin/rollback.sh       回滚
#   /opt/<app>/bin/healthcheck.sh    健康检查
#   /opt/<app>/pipeline.env          服务器配置
#   /opt/<app>/{releases,shared,.state}
#   /etc/sudoers.d/deployer          最小权限白名单
#   /etc/systemd/system/<app>.service
#
# 不安装：git、CI runner、webhook 服务。发布由你本机的 deploy-here.sh 推送。
#
# 用法（root）：
#   APP_NAME=myapp SERVICE_EXEC='/usr/bin/java -jar /opt/myapp/current/app/myapp.jar' \
#     bash bootstrap.sh
#
set -euo pipefail

APP_NAME="${APP_NAME:?APP_NAME 未设置}"
APP_ROOT="${APP_ROOT:-/opt/$APP_NAME}"
SERVICE_NAME="${SERVICE_NAME:-$APP_NAME}"
DEPLOY_USER="${DEPLOY_USER:-deployer}"
NODE_EXEC="${NODE_EXEC:-}"
SERVICE_EXEC="${SERVICE_EXEC:-}"
HEALTH_METHOD="${HEALTH_METHOD:-http}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8080/health}"
HEALTH_CMD="${HEALTH_CMD:-}"
KEEP_RELEASES="${KEEP_RELEASES:-5}"
# 无 systemd 时的重启方式（裸进程 / supervisor / pm2 / 自研脚本）
RESTART_CMD="${RESTART_CMD:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[[ "$(id -u)" -eq 0 ]] || { echo "请用 root 运行：sudo APP_NAME=... bash $0" >&2; exit 1; }

say() { printf '\n\033[36m==> %s\033[0m\n' "$*"; }

# ---------- 0. 依赖检查 ----------
say "检查依赖"
missing=()
for c in tar gzip sha256sum flock; do
  command -v "$c" >/dev/null 2>&1 || missing+=("$c")
done
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "  缺少：${missing[*]}"
  if command -v apt-get >/dev/null 2>&1; then
    echo "  尝试安装（apt）"
    apt-get update -qq && apt-get install -y -qq tar gzip coreutils util-linux >/dev/null
  elif command -v yum >/dev/null 2>&1; then
    echo "  尝试安装（yum）"
    yum install -y -q tar gzip coreutils util-linux >/dev/null
  else
    echo "  ✗ 请先手动安装：${missing[*]}" >&2
    exit 1
  fi
fi
# 健康检查需要 curl 或 wget 之一
if [[ "$HEALTH_METHOD" == "http" ]]; then
  if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
    echo "  ! 没有 curl/wget，HTTP 健康检查将失败；尝试安装 curl"
    command -v apt-get >/dev/null 2>&1 && apt-get install -y -qq curl >/dev/null || true
  fi
fi
echo "  依赖就绪"

# ---------- 1. 部署用户 ----------
say "部署用户 $DEPLOY_USER"
if ! id "$DEPLOY_USER" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash "$DEPLOY_USER"
  echo "  已创建"
else
  echo "  已存在"
fi

# ---------- 2. 目录 ----------
say "目录 $APP_ROOT"
install -d -m 2775 -o root -g "$DEPLOY_USER" "$APP_ROOT"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/releases"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/releases/.incoming"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/shared"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/.state"
install -d -m 755 -o root -g root "$APP_ROOT/bin"
install -d -m 775 -o root -g "$DEPLOY_USER" "$APP_ROOT/hooks"
echo "  已创建"

# ---------- 3. 脚本 ----------
say "安装脚本到 $APP_ROOT/bin"
for f in deploy.sh rollback.sh healthcheck.sh; do
  src="$SCRIPT_DIR/../server/$f"
  [[ -f "$src" ]] || src="$SCRIPT_DIR/$f"
  if [[ -f "$src" ]]; then
    install -m 755 -o root -g root "$src" "$APP_ROOT/bin/$f"
    echo "  $f"
  else
    echo "  ✗ 找不到 $f（需与 deploy-pipeline/server/ 一起分发）" >&2
    exit 1
  fi
done

# ---------- 3.5 短命令 → 包装脚本 ----------
# 启动/重启命令可以只写产物内相对路径：start.sh start / sh bin/startup.sh / bin/agent
# 判定为「短命令」时自动包一层 restart.sh：先 cd 到 <root>/current/app 再执行。
# 绝对路径（/usr/bin/java ...）或含 {root} 的写法原样使用，不包装。
RESTART_SH="$APP_ROOT/bin/restart.sh"

is_short_cmd() {
  local c="$1"
  [[ -z "$c" ]] && return 1
  [[ "$c" == /* ]] && return 1
  [[ "$c" == *"/current/"* ]] && return 1
  return 0
}

make_restart_sh() {
  local cmd="$1" note="$2"
  cat > "$RESTART_SH" <<EOF
#!/usr/bin/env bash
# 由 bootstrap.sh 生成：$note
# 命令是产物内相对路径，这里自动 cd 到 current/app 再执行。
set -uo pipefail
ROOT="$APP_ROOT"
cd "\$ROOT/current/app" || { echo "产物目录不存在：\$ROOT/current/app" >&2; exit 1; }
exec $cmd
EOF
  chmod 755 "$RESTART_SH"
  chown root:root "$RESTART_SH"
}

if is_short_cmd "$SERVICE_EXEC"; then
  say "启动命令是短命令，生成包装脚本 $RESTART_SH"
  make_restart_sh "$SERVICE_EXEC" "ExecStart 包装"
  echo "  实际执行：cd $APP_ROOT/current/app && $SERVICE_EXEC"
  SERVICE_EXEC="$RESTART_SH"
fi

if is_short_cmd "$RESTART_CMD"; then
  say "重启命令是短命令，生成包装脚本 $RESTART_SH"
  make_restart_sh "$RESTART_CMD" "RESTART_CMD 包装"
  echo "  实际执行：cd $APP_ROOT/current/app && $RESTART_CMD"
  RESTART_CMD="$RESTART_SH"
fi

# ---------- 4. 配置 ----------
say "服务器配置 $APP_ROOT/pipeline.env"
if [[ ! -f "$APP_ROOT/pipeline.env" ]]; then
  cat > "$APP_ROOT/pipeline.env" <<EOF
APP_NAME=$APP_NAME
APP_ROOT=$APP_ROOT
SERVICE_NAME=$SERVICE_NAME
DEPLOY_USER=$DEPLOY_USER
HEALTH_METHOD=$HEALTH_METHOD
HEALTH_URL=$HEALTH_URL
HEALTH_CMD=$HEALTH_CMD
HEALTH_RETRIES=30
HEALTH_INTERVAL=2
KEEP_RELEASES=$KEEP_RELEASES
RESTART_CMD='$RESTART_CMD'
LOG_FILE=/var/log/$APP_NAME-deploy.log
EOF
  chown root:"$DEPLOY_USER" "$APP_ROOT/pipeline.env"
  chmod 640 "$APP_ROOT/pipeline.env"
  echo "  已生成（按需编辑：sudo vi $APP_ROOT/pipeline.env）"
else
  echo "  已存在，保留现有配置"
  # 单引号包裹：RESTART_CMD 通常含空格，裸写会被 shell 当命令执行
  rc_quoted="'${RESTART_CMD//\'/\'\\\'\'}'"
  # 幂等增补：老版本生成的配置里没有 RESTART_CMD，缺了就补上，不动已有值
  if ! grep -q '^RESTART_CMD=' "$APP_ROOT/pipeline.env" 2>/dev/null; then
    printf 'RESTART_CMD=%s\n' "$rc_quoted" >> "$APP_ROOT/pipeline.env"
    echo "  已补充 RESTART_CMD"
  elif [[ -n "$RESTART_CMD" ]]; then
    # 用户显式传了新值 → 覆盖
    tmpf="$(mktemp)"
    awk -v v="RESTART_CMD=$rc_quoted" \
      '/^RESTART_CMD=/ { print v; next } { print }' \
      "$APP_ROOT/pipeline.env" > "$tmpf"
    cat "$tmpf" > "$APP_ROOT/pipeline.env"
    rm -f "$tmpf"
    echo "  已更新 RESTART_CMD"
  fi
fi

touch "/var/log/$APP_NAME-deploy.log"
chown "$DEPLOY_USER":"$DEPLOY_USER" "/var/log/$APP_NAME-deploy.log"
chmod 664 "/var/log/$APP_NAME-deploy.log"

# ---------- 5. sudoers ----------
say "sudo 白名单"
sudoers_tmp="$(mktemp)"
# 同时写 /usr/bin 和 /bin 两种路径：不同发行版 systemctl 位置不同
SYSCTL="$(command -v systemctl || echo /usr/bin/systemctl)"
{
  cat <<EOF
Defaults:$DEPLOY_USER !requiretty

$DEPLOY_USER ALL=(root) NOPASSWD: $SYSCTL restart $SERVICE_NAME
$DEPLOY_USER ALL=(root) NOPASSWD: $SYSCTL stop $SERVICE_NAME
$DEPLOY_USER ALL=(root) NOPASSWD: $SYSCTL start $SERVICE_NAME
$DEPLOY_USER ALL=(root) NOPASSWD: $SYSCTL status $SERVICE_NAME
$DEPLOY_USER ALL=(root) NOPASSWD: $SYSCTL is-active $SERVICE_NAME
EOF
  # 无 systemd：自定义重启命令若需要 root，才放行那一条（最小权限，不开 ALL）
  # 约定：RESTART_CMD 里的命令用绝对路径，sudo 才能精确匹配。
  if [[ -n "$RESTART_CMD" ]]; then
    rc_bin="$(printf '%s' "$RESTART_CMD" | awk '{print $1}')"
    printf '%s\n' "# 自定义重启：$RESTART_CMD"
    if [[ "$rc_bin" == /* ]]; then
      printf '%s ALL=(root) NOPASSWD: %s\n' "$DEPLOY_USER" "$rc_bin"
    else
      printf '%s\n' "# 注意：$rc_bin 不是绝对路径，以下规则可能不匹配"
      printf '%s ALL=(root) NOPASSWD: %s\n' "$DEPLOY_USER" "$rc_bin"
    fi
  fi
} > "$sudoers_tmp"
install -m 440 -o root -g root "$sudoers_tmp" "/etc/sudoers.d/$DEPLOY_USER"
rm -f "$sudoers_tmp"
if visudo -c -f "/etc/sudoers.d/$DEPLOY_USER" >/dev/null 2>&1; then
  echo "  /etc/sudoers.d/$DEPLOY_USER（语法检查通过）"
else
  rm -f "/etc/sudoers.d/$DEPLOY_USER"
  echo "  ✗ sudoers 语法错误，已删除" >&2
  exit 1
fi

# ---------- 6. systemd ----------
# 启动命令可以是「短命令」：start.sh start / sh bin/startup.sh / bin/agent
# 只要它不以 / 开头、也不含 {root}，就自动包一层 restart.sh：
#   先 cd 到 <root>/current/app，再执行——所以你只需要写产物内相对路径。
SERVICE_EXEC_RAW="$SERVICE_EXEC"
say "systemd 单元"
if [[ -z "$SERVICE_EXEC" ]]; then
  echo "  ! 未提供 SERVICE_EXEC，跳过单元安装"
  echo "    提供后重新运行：SERVICE_EXEC='<启动命令>' bash $0"
else
  cat > "/etc/systemd/system/$SERVICE_NAME.service" <<EOF
[Unit]
Description=$APP_NAME (managed by bootstrap.sh)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$DEPLOY_USER
Group=$DEPLOY_USER
WorkingDirectory=$APP_ROOT/current/app
EnvironmentFile=-$APP_ROOT/pipeline.env
ExecStart=$SERVICE_EXEC
Restart=on-failure
RestartSec=3
TimeoutStartSec=120
TimeoutStopSec=30
KillSignal=SIGTERM
SuccessExitStatus=143
NoNewPrivileges=true
PrivateTmp=true
StandardOutput=journal
StandardError=journal
SyslogIdentifier=$APP_NAME

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  echo "  /etc/systemd/system/$SERVICE_NAME.service"
  echo "  启用：systemctl enable --now $SERVICE_NAME"
fi

# ---------- 7. 完成 ----------
say "完成"
cat <<EOF

下一步：

  1) 在你自己的电脑上（代码目录）建 deploy.env：

       APP_NAME=$APP_NAME
       APP_ROOT=$APP_ROOT
       SSH_HOST=<这台服务器>
       SSH_USER=$DEPLOY_USER
       BUILD_CMD='<构建命令>'
       ARTIFACT_PATH=<产物路径>

  2) 把公钥放到服务器（一次性）：

       # 本机
       ssh-keygen -t ed25519 -f ~/.ssh/deploy_key -N ''
       cat ~/.ssh/deploy_key.pub
       # 服务器
       sudo -u $DEPLOY_USER bash -c 'mkdir -p ~/.ssh && chmod 700 ~/.ssh'
       echo '<公钥内容>' | sudo -u $DEPLOY_USER tee -a /home/$DEPLOY_USER/.ssh/authorized_keys
       sudo -u $DEPLOY_USER chmod 600 /home/$DEPLOY_USER/.ssh/authorized_keys

  3) 发布：

       bash deploy-pipeline/local/deploy-here.sh

  4) 验证：

       readlink -f $APP_ROOT/current
       $APP_ROOT/bin/healthcheck.sh
       systemctl status $SERVICE_NAME

EOF
