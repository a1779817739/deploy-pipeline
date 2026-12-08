#!/usr/bin/env bash
#
# build-and-deploy.sh — 在服务器上"自己构建 + 自己发布"。
#
# 调用方：
#   - 裸仓库的 post-receive 钩子（方案 A：git push 即部署）
#   - webhook 接收器（方案 B）
#   - 手动执行（方案 C）
#
# 用法：
#   build-and-deploy.sh <裸仓库路径> <提交号> <分支>
#
# 流程：git archive 检出到独立目录 → 构建 → 打包 → deploy.sh（切换/重启/健康检查/回滚）
#
set -euo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT_GUESS="${APP_ROOT:-}"

# 配置文件查找顺序（install-selfhost.sh 把配置放在 $APP_ROOT/deploy.conf，
# 而本脚本通常装在 $APP_ROOT/bin/ 下，所以必须显式找上级目录，不能只看自己所在目录）。
CONF=""
for cand in \
  "${DEPLOY_CONF:-}" \
  "${APP_ROOT_GUESS:+${APP_ROOT_GUESS}/deploy.conf}" \
  "${SELF_DIR}/deploy.conf" \
  "${SELF_DIR}/../deploy.conf"; do
  if [[ -n "$cand" && -f "$cand" ]]; then CONF="$cand"; break; fi
done

if [[ -n "$CONF" ]]; then
  # shellcheck disable=SC1090
  . "$CONF"
else
  echo "! 未找到 deploy.conf（已尝试 \$APP_ROOT/deploy.conf、${SELF_DIR}/deploy.conf）" >&2
  echo "  将使用内置默认值；请在 $APP_ROOT/deploy.conf 配置 BUILD_CMD 与 ARTIFACT_PATH" >&2
fi

REPO="${1:?用法：build-and-deploy.sh <裸仓库路径> <提交号> <分支>}"
REV="${2:?缺少提交号}"
BRANCH="${3:?缺少分支名}"

APP_NAME="${APP_NAME:-$(basename "$REPO" .git)}"
APP_ROOT="${APP_ROOT:-/opt/app}"
SERVICE_NAME="${SERVICE_NAME:-$APP_NAME}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-main}"
BUILD_ROOT="${BUILD_ROOT:-${APP_ROOT}/build}"
BUILD_CMD="${BUILD_CMD:-}"
ARTIFACT_PATH="${ARTIFACT_PATH:-}"
KEEP_BUILD_DIRS="${KEEP_BUILD_DIRS:-3}"

say()  { printf '[%s] build %s\n' "$(date '+%F %T')" "$*"; }
fail() { printf '[%s] build ✗ %s\n' "$(date '+%F %T')" "$*" >&2; exit 1; }

# 只部署指定分支
if [[ "$BRANCH" != "$DEPLOY_BRANCH" ]]; then
  say "分支 $BRANCH 不是部署分支（$DEPLOY_BRANCH），跳过"
  exit 0
fi

[[ -d "$REPO" ]] || fail "仓库不存在：$REPO"

# 提交必须真实存在，防止伪造参数注入
git --git-dir="$REPO" rev-parse --verify --quiet "${REV}^{commit}" >/dev/null \
  || fail "提交不存在：$REV"
FULL_REV="$(git --git-dir="$REPO" rev-parse "${REV}^{commit}")"

say "开始：$APP_NAME @ ${FULL_REV:0:7}（分支 $BRANCH）"

# ---------- 并发保护 ----------
mkdir -p "$BUILD_ROOT"
if command -v flock >/dev/null 2>&1; then
  exec 8>"${BUILD_ROOT}/.build.lock"
  flock -n 8 || fail "已有构建/部署在进行中，本次放弃"
fi

# ---------- 检出（git archive，不需要裸仓库的 index） ----------
WORK="${BUILD_ROOT}/${FULL_REV:0:12}-$(date '+%Y%m%d-%H%M%S')"
mkdir -p "$WORK"
say "检出到：$WORK"
git --git-dir="$REPO" archive --format=tar "$FULL_REV" | tar -xf - -C "$WORK" \
  || fail "检出失败：$FULL_REV"

cd "$WORK"

# ---------- 构建 ----------
if [[ -n "$BUILD_CMD" ]]; then
  say "构建：$BUILD_CMD"
  bash -c "$BUILD_CMD" || fail "构建失败，服务器保持当前版本不变"
else
  say '未配置 BUILD_CMD，按“产物已在仓库内”处理'
fi

if [[ -n "$ARTIFACT_PATH" ]]; then
  ARTIFACT_ABS="$ARTIFACT_PATH"
  [[ "$ARTIFACT_ABS" = /* ]] || ARTIFACT_ABS="${WORK}/${ARTIFACT_PATH}"
else
  ARTIFACT_ABS="$WORK"
fi
[[ -e "$ARTIFACT_ABS" ]] || fail "构建产物不存在：$ARTIFACT_ABS"

# ---------- 打包（复用仓库内 ci/package.sh，与 CI 方案产物结构一致） ----------
[[ -f "${WORK}/ci/package.sh" ]] || fail "仓库内缺少 ci/package.sh（用它保证包结构一致）"
PKG_DIR="${BUILD_ROOT}/pkg"
mkdir -p "$PKG_DIR"

say "打包：ci/package.sh"
APP_NAME="$APP_NAME" ARTIFACT_PATH="$ARTIFACT_ABS" OUT_DIR="$PKG_DIR" \
  GIT_COMMIT="$FULL_REV" GIT_BRANCH="$BRANCH" \
  bash "${WORK}/ci/package.sh" || fail "打包失败"

PKG="$(ls -t "$PKG_DIR"/*.tar.gz 2>/dev/null | head -n1 || true)"
[[ -n "$PKG" ]] || fail "未产出 tar.gz"

# ---------- 部署（切换/重启/健康检查/失败自动回滚都在这） ----------
DEPLOY_SH="${APP_ROOT}/bin/deploy.sh"
[[ -x "$DEPLOY_SH" ]] || fail "缺少 $DEPLOY_SH（先跑 install-server.sh）"

INCOMING="${APP_ROOT}/releases/.incoming"
mkdir -p "$INCOMING"
cp -f "$PKG" "$INCOMING/"

say "部署：$(basename "$PKG")"
# deploy.sh 会把输出 tee 到它自己的 LOG_FILE；如果这里把钩子的 LOG_FILE 传下去，
# 会与钩子的 stdout 重定向写同一个文件，导致每行日志重复两遍。
# 因此显式让 deploy.sh 使用它自己的默认日志文件（除非 deploy.conf 单独指定了 DEPLOY_LOG_FILE）。
DEPLOY_LOG="${DEPLOY_LOG_FILE:-/var/log/${APP_NAME}-deploy.log}"

# deploy.sh 失败时 set -e 会直接中断，这里显式捕获退出码以便给出准确提示
if ! APP_NAME="$APP_NAME" APP_ROOT="$APP_ROOT" SERVICE_NAME="$SERVICE_NAME" \
     LOG_FILE="$DEPLOY_LOG" \
     "$DEPLOY_SH" "$INCOMING/$(basename "$PKG")"; then
  fail "部署失败（deploy.sh 已自动回滚到上一版），详见 $DEPLOY_LOG 与部署日志"
fi

# ---------- 清理 ----------
mapfile -t old_work < <(find "$BUILD_ROOT" -mindepth 1 -maxdepth 1 -type d ! -name '.*' ! -name pkg \
                        -printf '%T@ %p\n' 2>/dev/null | sort -nr | tail -n +"$((KEEP_BUILD_DIRS + 1))" | cut -d' ' -f2-)
for d in "${old_work[@]:-}"; do
  [[ -z "$d" ]] && continue
  say "清理旧构建目录：$(basename "$d")"
  rm -rf -- "$d"
done

say "✓ 完成：$APP_NAME 已更新到 ${FULL_REV:0:7}"
