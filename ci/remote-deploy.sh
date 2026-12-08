#!/usr/bin/env bash
#
# remote-deploy.sh — 从 CI 把包传到服务器并触发部署。
#
# 依赖：ssh / scp（CI 镜像里自带）。不需要 rsync。
#
# 环境变量：
#   SSH_HOST            服务器地址（必填）
#   SSH_PORT            默认 22
#   SSH_USER            默认 deployer
#   SSH_PRIVATE_KEY     私钥内容（必填，从 CI Secret 注入）
#   APP_NAME            默认 app
#   APP_ROOT            默认 /opt/app
#   SERVICE_NAME        默认 $APP_NAME
#   PKG_PATH            包路径（必填，或从 $OUT_DIR/.pkg-path 读）
#   DEPLOY_DRY_RUN      1 = 只上传并演练解压，不切换不重启
#   STRICT_HOST_KEY     默认 accept-new；生产建议 yes 并预置 known_hosts
#
set -euo pipefail

SSH_HOST="${SSH_HOST:?SSH_HOST 未设置}"
SSH_PORT="${SSH_PORT:-22}"
SSH_USER="${SSH_USER:-deployer}"
SSH_PRIVATE_KEY="${SSH_PRIVATE_KEY:?SSH_PRIVATE_KEY 未设置（CI Secret）}"
APP_NAME="${APP_NAME:-app}"
APP_ROOT="${APP_ROOT:-/opt/app}"
SERVICE_NAME="${SERVICE_NAME:-$APP_NAME}"
DEPLOY_DRY_RUN="${DEPLOY_DRY_RUN:-0}"
STRICT_HOST_KEY="${STRICT_HOST_KEY:-accept-new}"

if [[ -z "${PKG_PATH:-}" ]]; then
  [[ -f "${OUT_DIR:-dist-pkg}/.pkg-path" ]] || { echo "✗ 找不到包：请设置 PKG_PATH" >&2; exit 1; }
  # shellcheck disable=SC1091
  PKG_PATH="$(sed -n 's/^PKG_PATH=//p' "${OUT_DIR:-dist-pkg}/.pkg-path")"
fi
[[ -f "$PKG_PATH" ]] || { echo "✗ 包不存在：$PKG_PATH" >&2; exit 1; }

PKG_BASE="$(basename "$PKG_PATH")"

# ---------- 准备 ssh 环境 ----------
SSH_DIR="$(mktemp -d)"
chmod 700 "$SSH_DIR"
cleanup() { rm -rf "$SSH_DIR"; }
trap cleanup EXIT

KEY_FILE="$SSH_DIR/id_deploy"
# 支持"完整私钥"或"无换行的单行私钥"两种 Secret 写法
printf '%s\n' "$SSH_PRIVATE_KEY" > "$KEY_FILE"
if ! grep -q 'BEGIN .*PRIVATE KEY' "$KEY_FILE"; then
  # 单行形式：把字面 \n 还原
  printf '%b\n' "$SSH_PRIVATE_KEY" > "$KEY_FILE"
fi
chmod 600 "$KEY_FILE"
ssh-keygen -y -f "$KEY_FILE" >/dev/null 2>&1 || {
  echo "✗ 私钥无效：请检查 SSH_PRIVATE_KEY 是否是完整的 OpenSSH 私钥" >&2
  exit 1
}

SSH_OPTS=(
  -i "$KEY_FILE"
  -p "$SSH_PORT"
  -o IdentitiesOnly=yes
  -o StrictHostKeyChecking="$STRICT_HOST_KEY"
  -o ConnectTimeout=15
  -o ServerAliveInterval=15
  -o ServerAliveCountMax=4
  -o BatchMode=yes
)
[[ -n "${SSH_KNOWN_HOSTS:-}" ]] && SSH_OPTS+=(-o UserKnownHostsFile="$SSH_KNOWN_HOSTS")

SSH_TARGET="${SSH_USER}@${SSH_HOST}"

ssh_run() { ssh "${SSH_OPTS[@]}" "$SSH_TARGET" "$@"; }

echo "==> 测试连接：$SSH_TARGET:$SSH_PORT"
ssh_run 'echo ok' >/dev/null || { echo "✗ SSH 连接失败（检查 host/port/user/key/authorized_keys）" >&2; exit 1; }

echo "==> 上传：$PKG_BASE（$(du -h "$PKG_PATH" | cut -f1)）"
# 远端建目录也用 bash -s 传参，避免路径含空格/引号时被拆开
ssh_run bash -s -- "$APP_ROOT" <<'REMOTE_MKDIR'
set -euo pipefail
mkdir -p "$1/releases/.incoming"
REMOTE_MKDIR

# 注意：不能写 "${VAR:+-o ...}" —— 变量为空时仍会留下一个空参数，scp 会把它当源文件报错。
# 因此 known_hosts 选项用数组单独拼，未设置时数组为空。
SCP_OPTS=(
  -i "$KEY_FILE"
  -P "$SSH_PORT"
  -o IdentitiesOnly=yes
  -o StrictHostKeyChecking="$STRICT_HOST_KEY"
  -o BatchMode=yes
)
[[ -n "${SSH_KNOWN_HOSTS:-}" ]] && SCP_OPTS+=(-o UserKnownHostsFile="$SSH_KNOWN_HOSTS")

scp "${SCP_OPTS[@]}" "$PKG_PATH" "${SSH_TARGET}:${APP_ROOT}/releases/.incoming/${PKG_BASE}"

echo "==> 校验传输完整性"
LOCAL_SHA="$(sha256sum "$PKG_PATH" | cut -d' ' -f1)"
REMOTE_SHA="$(ssh_run bash -s -- "$APP_ROOT/releases/.incoming/$PKG_BASE" <<'REMOTE_SHA_SUM'
set -euo pipefail
sha256sum "$1"
REMOTE_SHA_SUM
)"
REMOTE_SHA="$(printf '%s' "$REMOTE_SHA" | cut -d' ' -f1)"
if [[ "$LOCAL_SHA" != "$REMOTE_SHA" ]]; then
  echo "✗ sha256 不一致：本地 $LOCAL_SHA / 远端 $REMOTE_SHA" >&2
  exit 1
fi
echo "    sha256 一致：$LOCAL_SHA"

DRY_FLAG=""
[[ "$DEPLOY_DRY_RUN" == "1" ]] && DRY_FLAG="--dry-run"

echo "==> 触发服务器端部署${DRY_FLAG:+（演练）}"
# 远端脚本以部署用户身份执行：加载 pipeline.env 后调用 deploy.sh，
# 脚本内部的 sudo 已是白名单内的最小权限，不需要整段 root。
# 用 bash -s 传参而不是拼接字符串：路径里的空格/特殊字符不会破坏命令。
ssh_run bash -s -- \
  "$APP_NAME" "$APP_ROOT" "$SERVICE_NAME" "$DRY_FLAG" "$APP_ROOT/releases/.incoming/$PKG_BASE" \
  <<'REMOTE'
set -euo pipefail

# 命令行传入的值只作为"兜底默认"；服务器上的 pipeline.env 是权威配置，
# 加载后覆盖同名变量（路径、服务名以服务器实际安装为准，避免 CI 与服务器配置漂移）。
export APP_NAME="$1" APP_ROOT="$2" SERVICE_NAME="$3"
DRY_FLAG="$4"; PKG="$5"

if [[ -f "$APP_ROOT/pipeline.env" ]]; then
  set -a
  # shellcheck disable=SC1090
  . "$APP_ROOT/pipeline.env"
  set +a
else
  echo "! 未找到 $APP_ROOT/pipeline.env，使用命令行传入的默认值" >&2
fi

# 一致性校验：pipeline.env 里若声明了 APP_ROOT，必须与 CI 使用的路径一致。
# 不一致就是配置漂移（包传到一个目录、服务却从另一个目录读），直接失败，
# 不要"猜"用户想要哪个根目录。
if [[ "$APP_ROOT" != "$2" ]]; then
  echo "✗ 配置漂移：$2/pipeline.env 中 APP_ROOT=$APP_ROOT，与上传路径 $2 不一致。" >&2
  echo "  修正 $2/pipeline.env 里的 APP_ROOT，或改 CI 的 APP_ROOT，使两者一致。" >&2
  exit 1
fi
[[ -f "$PKG" ]] || { echo "✗ 包不存在：$PKG（检查上一步上传是否成功）" >&2; exit 1; }

echo "==> 部署参数：APP_NAME=$APP_NAME APP_ROOT=$APP_ROOT SERVICE_NAME=$SERVICE_NAME DRY_RUN=${DRY_FLAG:-0}"

ARGS=()
if [[ -n "$DRY_FLAG" ]]; then ARGS+=("$DRY_FLAG"); fi
ARGS+=("$PKG")
exec "$APP_ROOT/bin/deploy.sh" "${ARGS[@]}"
REMOTE

echo "==> 部署后状态"
ssh_run bash -s -- "$APP_ROOT" "$SERVICE_NAME" <<'REMOTE_STATUS'
set -uo pipefail
APP_ROOT="$1"; SERVICE_NAME="$2"
printf 'current -> %s\n' "$(readlink -f "$APP_ROOT/current" 2>/dev/null || echo '<未就绪>')"
sudo -n systemctl is-active "$SERVICE_NAME" 2>/dev/null || echo 'is-active: 无法查询'
REMOTE_STATUS

echo "✓ 远程部署完成：$PKG_BASE"
