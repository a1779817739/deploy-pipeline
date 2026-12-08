#!/usr/bin/env bash
#
# install-server.sh — 服务器首次初始化。以 root 在目标服务器上运行一次。
#
#   sudo bash install-server.sh
#
# 做的事：
#   1. 创建部署用户 deployer（无密码登录 shell，仅 SSH key）
#   2. 创建 /opt/app 目录树（releases / shared / .state / bin / hooks）
#   3. 安装 pipeline.env 模板（若不存在）
#   4. 安装 deploy/rollback/healthcheck 脚本到 /opt/app/bin
#   5. 安装 sudoers 白名单
#   6. 安装 systemd 单元（若提供 app.service）
#
set -euo pipefail

APP_NAME="${APP_NAME:-app}"
APP_ROOT="${APP_ROOT:-/opt/app}"
DEPLOY_USER="${DEPLOY_USER:-deployer}"
SERVICE_NAME="${SERVICE_NAME:-$APP_NAME}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[[ "$(id -u)" -eq 0 ]] || { echo "请用 root 运行：sudo bash $0" >&2; exit 1; }

say() { printf '\n\033[36m==> %s\033[0m\n' "$*"; }

say "创建部署用户 $DEPLOY_USER"
if ! id "$DEPLOY_USER" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash "$DEPLOY_USER"
  echo "  已创建 $DEPLOY_USER"
else
  echo "  $DEPLOY_USER 已存在，跳过"
fi
usermod -aG "$DEPLOY_USER" "$DEPLOY_USER" 2>/dev/null || true

say "创建目录树 $APP_ROOT"
# APP_ROOT 本身需让 deployer 组可写：deploy.sh 由部署用户执行，要在这一层创建 current 软链。
install -d -m 2775 -o root -g "$DEPLOY_USER" "$APP_ROOT"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/releases"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/releases/.incoming"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/shared"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/.state"
install -d -m 755 -o root -g root "$APP_ROOT/bin"
install -d -m 775 -o root -g "$DEPLOY_USER" "$APP_ROOT/hooks"
install -d -m 755 -o root -g root /var/log

say "安装脚本到 $APP_ROOT/bin"
for f in deploy.sh rollback.sh healthcheck.sh; do
  if [[ -f "$SCRIPT_DIR/$f" ]]; then
    install -m 755 -o root -g root "$SCRIPT_DIR/$f" "$APP_ROOT/bin/$f"
    echo "  $f"
  else
    echo "  跳过（未找到）$f"
  fi
done

say "安装 pipeline.env"
if [[ ! -f "$APP_ROOT/pipeline.env" ]]; then
  if [[ -f "$SCRIPT_DIR/pipeline.env.example" ]]; then
    install -m 640 -o root -g "$DEPLOY_USER" "$SCRIPT_DIR/pipeline.env.example" "$APP_ROOT/pipeline.env"
    echo "  已安装模板到 $APP_ROOT/pipeline.env —— 请立刻按实际情况编辑"
  else
    echo "  未找到 pipeline.env.example，跳过"
  fi
else
  echo "  pipeline.env 已存在，保持不动"
fi

# 部署日志：deployer 可写
touch "/var/log/${APP_NAME}-deploy.log"
chown "$DEPLOY_USER":"$DEPLOY_USER" "/var/log/${APP_NAME}-deploy.log"
chmod 664 "/var/log/${APP_NAME}-deploy.log"

say "安装 sudoers 白名单"
if [[ -f "$SCRIPT_DIR/sudoers/deployer" ]]; then
  sed -e "s|@DEPLOY_USER@|$DEPLOY_USER|g" \
      -e "s|@APP_ROOT@|$APP_ROOT|g" \
      -e "s|@SERVICE_NAME@|$SERVICE_NAME|g" \
      -e "s|@APP_NAME@|$APP_NAME|g" \
      "$SCRIPT_DIR/sudoers/deployer" > /etc/sudoers.d/"$DEPLOY_USER"
  chmod 440 /etc/sudoers.d/"$DEPLOY_USER"
  visudo -c -f /etc/sudoers.d/"$DEPLOY_USER" >/dev/null || { echo "sudoers 语法错误，已删除该文件"; rm -f /etc/sudoers.d/"$DEPLOY_USER"; exit 1; }
  echo "  已写入 /etc/sudoers.d/$DEPLOY_USER"
else
  echo "  未找到 sudoers 模板，跳过"
fi

say "安装 systemd 单元"
if [[ -f "$SCRIPT_DIR/systemd/app.service" ]]; then
  sed -e "s|@APP_NAME@|$APP_NAME|g" \
      -e "s|@APP_ROOT@|$APP_ROOT|g" \
      -e "s|@DEPLOY_USER@|$DEPLOY_USER|g" \
      -e "s|@SERVICE_NAME@|$SERVICE_NAME|g" \
      "$SCRIPT_DIR/systemd/app.service" > "/etc/systemd/system/${SERVICE_NAME}.service"
  systemctl daemon-reload
  echo "  已写入 /etc/systemd/system/${SERVICE_NAME}.service"
  echo "  提示：确认单元里的 ExecStart 与实际启动方式一致后再 systemctl enable --now $SERVICE_NAME"
else
  echo "  未找到 systemd 单元模板，跳过"
fi

say "完成"
cat <<EOF

后续手动步骤：
  1. 编辑配置：      sudo -u $DEPLOY_USER vi $APP_ROOT/pipeline.env
  2. 部署机公钥入：  将 CI 的公钥追加到 /home/$DEPLOY_USER/.ssh/authorized_keys
                      （建议加 restrict 前缀，见 docs/runbook.md）
  3. 放第一个版本：  scp app-*.tar.gz $DEPLOY_USER@<host>:$APP_ROOT/releases/.incoming/
                     sudo -u $DEPLOY_USER APP_NAME=$APP_NAME APP_ROOT=$APP_ROOT $APP_ROOT/bin/deploy.sh
  4. 启用任一：      sudo systemctl enable --now $SERVICE_NAME
  5. 验证：          $APP_ROOT/bin/healthcheck.sh
EOF
