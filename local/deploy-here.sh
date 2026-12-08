#!/usr/bin/env bash
#
# deploy-here.sh — 在你自己的电脑上构建，然后推到服务器。零平台依赖。
#
# 这条命令干的事：
#   1. 在当前目录（你的代码目录）执行构建
#   2. 用 ci/package.sh 打成 tar.gz
#   3. scp 传到服务器
#   4. 远端调用 deploy.sh（切换 / 重启 / 健康检查 / 失败自动回滚）
#
# 不需要 GitHub、不需要 CI、不需要 webhook、不需要服务器上有源码。
#
# 用法：
#   bash deploy-here.sh                    用 ./deploy.env 或环境变量
#   bash deploy-here.sh --dry-run          只上传并演练解压，不切换
#   bash deploy-here.sh --env prod.env     指定配置文件
#   bash deploy-here.sh build              只构建打包，不部署
#
set -euo pipefail

# ---------- 定位仓库根（本脚本通常放在 deploy-pipeline/ 下，也可能被复制到项目里） ----------
SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
find_package_sh() {
  local cand
  for cand in \
    "$SELF/../ci/package.sh" \
    "$SELF/ci/package.sh" \
    "$PROJECT_DIR/ci/package.sh" \
    "$PROJECT_DIR/deploy-pipeline/ci/package.sh"; do
    [[ -f "$cand" ]] && { echo "$cand"; return 0; }
  done
  return 1
}

# ---------- 参数 ----------
ENV_FILE=""
DRY_RUN=0
ONLY_BUILD=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --env) ENV_FILE="$2"; shift 2 ;;
    build) ONLY_BUILD=1; shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 1 ;;
  esac
done

PROJECT_DIR="${PROJECT_DIR:-$PWD}"

# ---------- 载入配置 ----------
# 优先级：--env 指定的文件 > ./deploy.env > ~/.deploy/<目录名>.env > 环境变量
if [[ -z "$ENV_FILE" ]]; then
  for cand in "$PROJECT_DIR/deploy.env" "$HOME/.deploy/$(basename "$PROJECT_DIR").env"; do
    [[ -f "$cand" ]] && { ENV_FILE="$cand"; break; }
  done
fi
if [[ -n "$ENV_FILE" ]]; then
  [[ -f "$ENV_FILE" ]] || { echo "✗ 配置文件不存在：$ENV_FILE" >&2; exit 1; }
  # shellcheck disable=SC1090
  set -a; . "$ENV_FILE"; set +a
  echo "==> 配置：$ENV_FILE"
fi

APP_NAME="${APP_NAME:-}"
SSH_HOST="${SSH_HOST:-}"
SSH_PORT="${SSH_PORT:-22}"
SSH_USER="${SSH_USER:-deployer}"
SSH_KEY="${SSH_KEY:-}"                 # 私钥路径；留空则用 ssh 默认（agent / ~/.ssh/id_*）
APP_ROOT="${APP_ROOT:-/opt/$APP_NAME}"
SERVICE_NAME="${SERVICE_NAME:-$APP_NAME}"
BUILD_CMD="${BUILD_CMD:-}"
STAGE_CMD="${STAGE_CMD:-}"
ARTIFACT_PATH="${ARTIFACT_PATH:-}"
OUT_DIR="${OUT_DIR:-$PROJECT_DIR/dist-pkg}"
STRICT_HOST_KEY="${STRICT_HOST_KEY:-accept-new}"

die() { printf '✗ %s\n' "$*" >&2; exit 1; }

[[ -n "$APP_NAME" ]] || die "APP_NAME 未设置（写在 deploy.env 里，或 export APP_NAME=...）"
[[ -n "${BUILD_CMD}${ARTIFACT_PATH}" ]] || die "BUILD_CMD / ARTIFACT_PATH 都没设置，不知道要构建什么"

if [[ "$ONLY_BUILD" -eq 0 ]]; then
  [[ -n "$SSH_HOST" ]] || die "SSH_HOST 未设置（写在 deploy.env 里）"
fi

PACKAGE_SH="$(find_package_sh)" || die "找不到 ci/package.sh（从 deploy-pipeline 目录运行，或把 ci/ 一起复制过来）"

# ---------- 1. 构建 ----------
echo
echo "==> [1/4] 构建：$APP_NAME"
echo "    目录：$PROJECT_DIR"
echo "    命令：${BUILD_CMD:-<无，视为产物已存在>}"

cd "$PROJECT_DIR"

# 本地提示：工作区有未提交改动时发出警告（不阻止，你可能就是想临时发一版）
if command -v git >/dev/null 2>&1 && git rev-parse --git-dir >/dev/null 2>&1; then
  if [[ -n "$(git status --porcelain 2>/dev/null)" ]]; then
    echo "    ! 工作区有未提交的改动，本次发布包含这些改动"
  fi
  LOCAL_COMMIT="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
else
  LOCAL_COMMIT=unknown
fi

if [[ -n "$BUILD_CMD" ]]; then
  bash -c "$BUILD_CMD" || die "构建失败，未做任何部署"
fi
if [[ -n "$STAGE_CMD" ]]; then
  bash -c "$STAGE_CMD" || die "收拢产物失败"
fi

[[ -e "$ARTIFACT_PATH" ]] || die "构建产物不存在：$ARTIFACT_PATH"

# ---------- 2. 打包 ----------
echo
echo "==> [2/4] 打包"
mkdir -p "$OUT_DIR"
APP_NAME="$APP_NAME" ARTIFACT_PATH="$ARTIFACT_PATH" OUT_DIR="$OUT_DIR" \
  GIT_COMMIT="${GIT_COMMIT:-$LOCAL_COMMIT}" GIT_BRANCH="${GIT_BRANCH:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo local)}" \
  bash "$PACKAGE_SH"

PKG="$(ls -t "$OUT_DIR"/*.tar.gz 2>/dev/null | head -n1)"
[[ -n "$PKG" ]] || die "打包未产出 tar.gz"
PKG_BASE="$(basename "$PKG")"

if [[ "$ONLY_BUILD" -eq 1 ]]; then
  echo
  echo "✓ 仅构建完成：$PKG"
  exit 0
fi

# ---------- 3. 上传 ----------
echo
echo "==> [3/4] 上传到 $SSH_USER@$SSH_HOST:$APP_ROOT"

SSH_OPTS=(
  -p "$SSH_PORT"
  -o StrictHostKeyChecking="$STRICT_HOST_KEY"
  -o ConnectTimeout=15
  -o ServerAliveInterval=15
  -o ServerAliveCountMax=4
)
SCP_OPTS=(
  -P "$SSH_PORT"
  -o StrictHostKeyChecking="$STRICT_HOST_KEY"
  -o ConnectTimeout=15
)
if [[ -n "$SSH_KEY" ]]; then
  [[ -f "$SSH_KEY" ]] || die "私钥不存在：$SSH_KEY"
  SSH_OPTS+=(-i "$SSH_KEY" -o IdentitiesOnly=yes)
  SCP_OPTS+=(-i "$SSH_KEY" -o IdentitiesOnly=yes)
fi

TARGET="${SSH_USER}@${SSH_HOST}"
ssh "${SSH_OPTS[@]}" "$TARGET" bash -s -- "$APP_ROOT" <<'REMOTE_MKDIR' \
  || die "无法连接服务器或在服务器上建目录（检查 SSH host/user/key 与 $APP_ROOT 权限）"
set -euo pipefail
mkdir -p "$1/releases/.incoming"
REMOTE_MKDIR

# 上传失败必须立刻中止：否则接下来的 sha256 校验会拿到"文件不存在"，
# 报出一个和真实原因（网络/权限/磁盘）无关的错误。
scp "${SCP_OPTS[@]}" "$PKG" "${TARGET}:${APP_ROOT}/releases/.incoming/${PKG_BASE}" \
  || die "上传失败（scp 返回非 0）：请检查网络、SSH 权限、$APP_ROOT/releases/.incoming 可写、磁盘空间"

# 校验传输完整性：传坏了就别部署
LOCAL_SHA="$(sha256sum "$PKG" | cut -d' ' -f1)"
REMOTE_SHA="$(ssh "${SSH_OPTS[@]}" "$TARGET" bash -s -- "$APP_ROOT/releases/.incoming/$PKG_BASE" <<'REMOTE_SHA'
set -euo pipefail
sha256sum "$1" | cut -d' ' -f1
REMOTE_SHA
)"
REMOTE_SHA="$(printf '%s' "$REMOTE_SHA" | tr -d '[:space:]')"
[[ "$LOCAL_SHA" == "$REMOTE_SHA" ]] || die "sha256 不一致（本地 $LOCAL_SHA / 远端 $REMOTE_SHA），已中止部署"
echo "    sha256 一致"

# ---------- 4. 远端部署 ----------
echo
echo "==> [4/4] 远端部署"
DRY_FLAG=""
[[ "$DRY_RUN" -eq 1 ]] && DRY_FLAG="--dry-run"

ssh "${SSH_OPTS[@]}" "$TARGET" bash -s -- \
  "$APP_NAME" "$APP_ROOT" "$SERVICE_NAME" "$DRY_FLAG" \
  "$APP_ROOT/releases/.incoming/$PKG_BASE" <<'REMOTE_DEPLOY'
set -euo pipefail
APP_NAME_CLI="$1"; APP_ROOT_CLI="$2"; SERVICE_CLI="$3"; DRY_FLAG="$4"; PKG="$5"

# 服务器上的 pipeline.env 是权威配置；但 APP_ROOT 必须与上传路径一致
if [[ -f "$APP_ROOT_CLI/pipeline.env" ]]; then
  set -a
  # shellcheck disable=SC1090
  . "$APP_ROOT_CLI/pipeline.env"
  set +a
fi
APP_NAME="${APP_NAME:-$APP_NAME_CLI}"
APP_ROOT="${APP_ROOT:-$APP_ROOT_CLI}"
SERVICE_NAME="${SERVICE_NAME:-$SERVICE_CLI}"

if [[ "$APP_ROOT" != "$APP_ROOT_CLI" ]]; then
  echo "✗ 配置漂移：$APP_ROOT_CLI/pipeline.env 里 APP_ROOT=$APP_ROOT，与上传路径 $APP_ROOT_CLI 不一致" >&2
  echo "  改其中一个，使两者相同" >&2
  exit 1
fi
[[ -f "$PKG" ]] || { echo "✗ 包不在服务器上：$PKG" >&2; exit 1; }

export APP_NAME APP_ROOT SERVICE_NAME
ARGS=()
[[ -n "$DRY_FLAG" ]] && ARGS+=("$DRY_FLAG")
ARGS+=("$PKG")
exec "$APP_ROOT/bin/deploy.sh" "${ARGS[@]}"
REMOTE_DEPLOY

echo
echo "==> 部署后状态"
ssh "${SSH_OPTS[@]}" "$TARGET" bash -s -- "$APP_ROOT" "$SERVICE_NAME" <<'REMOTE_STATUS'
set -uo pipefail
APP_ROOT="$1"; SERVICE_NAME="$2"
printf '    current -> %s\n' "$(readlink -f "$APP_ROOT/current" 2>/dev/null || echo '<未就绪>')"
printf '    service -> %s\n' "$(sudo -n systemctl is-active "$SERVICE_NAME" 2>/dev/null || echo '未知')"
REMOTE_STATUS

echo
echo "✓ 完成：$PKG_BASE"
