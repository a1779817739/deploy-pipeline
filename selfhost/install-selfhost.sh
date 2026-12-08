#!/usr/bin/env bash
#
# install-selfhost.sh — 在一台服务器上搭出"自己的 git + push 即部署"。
#
# 产生的结构：
#   /srv/git/<app>.git                      裸仓库（开发机 push 到这里）
#   /srv/git/<app>.git/hooks/post-receive   钩子：push 后后台构建部署
#   <APP_ROOT>/bin/build-and-deploy.sh      构建 + 打包 + 部署
#   <APP_ROOT>/deploy.conf                  项目配置（构建命令、产物路径、分支）
#   /var/log/git-deploy.log                 构建与部署日志
#
# 前置：已运行过 server/install-server.sh（创建了 deployer 用户与 <APP_ROOT> 目录树）。
#
# 用法（root）：
#   APP_NAME=myapp APP_ROOT=/opt/myapp sudo -E bash install-selfhost.sh
#
set -euo pipefail

APP_NAME="${APP_NAME:-app}"
APP_ROOT="${APP_ROOT:-/opt/${APP_NAME}}"
DEPLOY_USER="${DEPLOY_USER:-deployer}"
GIT_BASE="${GIT_BASE:-/srv/git}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-main}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="${GIT_BASE}/${APP_NAME}.git"

[[ "$(id -u)" -eq 0 ]] || { echo "请用 root 运行：sudo bash $0" >&2; exit 1; }

say() { printf '\n\033[36m==> %s\033[0m\n' "$*"; }

# ---------- 1. 目录 ----------
say "准备目录"
install -d -m 755 -o root -g root "$GIT_BASE"
install -d -m 2775 -o root -g "$DEPLOY_USER" "$APP_ROOT"
install -d -m 755 -o root -g root "$APP_ROOT/bin"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/build"
install -d -m 2775 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_ROOT/build/pkg"

# ---------- 2. 工具脚本 ----------
say "安装构建部署脚本：$APP_ROOT/bin/build-and-deploy.sh"
install -m 755 -o root -g root "$SCRIPT_DIR/build-and-deploy.sh" "$APP_ROOT/bin/build-and-deploy.sh"

if [[ ! -f "$APP_ROOT/deploy.conf" ]]; then
  install -m 640 -o root -g "$DEPLOY_USER" "$SCRIPT_DIR/deploy.conf.example" "$APP_ROOT/deploy.conf"
  echo "  已写入配置模板，请编辑：$APP_ROOT/deploy.conf"
else
  echo "  deploy.conf 已存在，保持不动"
fi

# ---------- 3. 裸仓库 ----------
if [[ ! -d "$REPO" ]]; then
  say "创建裸仓库：$REPO"
  git init --bare --shared=group "$REPO" >/dev/null
  echo "  已创建（分支默认 $DEPLOY_BRANCH）"
else
  say "裸仓库已存在：$REPO"
fi
chown -R "$DEPLOY_USER":"$DEPLOY_USER" "$REPO"

# ---------- 4. 生成钩子（模板 + 头部，避免运行时猜路径） ----------
say "生成 post-receive 钩子"
HOOK="$REPO/hooks/post-receive"
TMP_HOOK="$(mktemp)"
{
  cat <<EOF
#!/usr/bin/env bash
# 由 install-selfhost.sh 生成于 $(date '+%F %T')
# 修改配置请编辑 $APP_ROOT/deploy.conf，不要改本文件。
APP_ROOT="$APP_ROOT"
DEPLOY_TOOL_DIR="$APP_ROOT/bin"
LOG_FILE="/var/log/git-deploy.log"
GIT_BASE="$GIT_BASE"
EOF
  # 模板主体（跳过其 shebang 与说明行，从第一个空行后的代码开始）
  sed -n '/^set -uo pipefail/,$p' "$SCRIPT_DIR/post-receive.template"
} > "$TMP_HOOK"

install -m 755 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$TMP_HOOK" "$HOOK"
rm -f "$TMP_HOOK"

# 语法自检：钩子写错会导致 push 静默失败，这里必须先验证
if ! bash -n "$HOOK"; then
  echo "✗ 生成的钩子语法错误，已保留现场：$HOOK" >&2
  exit 1
fi
echo "  $HOOK（语法检查通过）"

# ---------- 5. 日志与轮转 ----------
say "配置日志"
touch /var/log/git-deploy.log
chown "$DEPLOY_USER":"$DEPLOY_USER" /var/log/git-deploy.log
chmod 664 /var/log/git-deploy.log
cat > /etc/logrotate.d/git-deploy <<'ROTATE'
/var/log/git-deploy.log {
    weekly
    rotate 8
    compress
    missingok
    notifempty
    copytruncate
}
ROTATE
chmod 644 /etc/logrotate.d/git-deploy
echo "  /var/log/git-deploy.log（logrotate: /etc/logrotate.d/git-deploy）"

# ---------- 6. 提示 ----------
say "完成，下一步在开发机上"
cat <<EOF

  # 加远端（把 <server> 换成服务器地址）
  git remote add deploy ${DEPLOY_USER}@<server>:${REPO}

  # 推送即部署（只认分支 ${DEPLOY_BRANCH}）
  git push deploy ${DEPLOY_BRANCH}

服务器上观察：

  tail -f /var/log/git-deploy.log
  readlink -f ${APP_ROOT}/current
  cat ${APP_ROOT}/current/.deploy-manifest.json
  ${APP_ROOT}/bin/healthcheck.sh

说明：钩子把构建部署放到后台执行，所以 git push 会立即返回；
      日志出现 "已在后台启动构建部署" 即表示钩子生效。

如需改构建命令：

  sudo -u ${DEPLOY_USER} vi ${APP_ROOT}/deploy.conf

EOF
