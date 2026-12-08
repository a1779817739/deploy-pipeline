#!/usr/bin/env bash
#
# rollback.sh — 回滚到上一个版本或指定版本。
#
# 用法：
#   rollback.sh                 回滚到上一版（.state/previous）
#   rollback.sh <release-id>    回到指定版本（releases/ 下的目录名）
#   rollback.sh --list          列出所有可回滚的版本
#
set -euo pipefail

# 无 systemd 时没有人注入 pipeline.env，必须自己加载（RESTART_CMD 等依赖它）
ENV_FILE_DEFAULT="${APP_ROOT:-/opt/app}/pipeline.env"
if [[ -f "$ENV_FILE_DEFAULT" ]]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE_DEFAULT"
  set +a
fi

APP_NAME="${APP_NAME:-app}"
APP_ROOT="${APP_ROOT:-/opt/app}"
SERVICE_NAME="${SERVICE_NAME:-$APP_NAME}"
RELEASES_DIR="${APP_ROOT}/releases"
STATE_DIR="${APP_ROOT}/.state"
CURRENT_LINK="${APP_ROOT}/current"
HEALTH_RETRIES="${HEALTH_RETRIES:-30}"
HEALTH_INTERVAL="${HEALTH_INTERVAL:-2}"

log()  { printf '[%s] %s %s\n' "$(date '+%F %T')" "$APP_NAME" "$*"; }
die()  { printf '[%s] %s ✗ %s\n' "$(date '+%F %T')" "$APP_NAME" "$*" >&2; exit 1; }

list_releases() {
  log "可用版本（当前标记为 *）："
  local cur; cur="$(readlink -f "$CURRENT_LINK" 2>/dev/null || true)"
  for d in $(find "$RELEASES_DIR" -mindepth 1 -maxdepth 1 -type d ! -name '.*' \
             -printf '%T@ %p\n' | sort -nr | cut -d' ' -f2-); do
    if [[ "$d" == "$cur" ]]; then echo "  * $(basename "$d")"; else echo "    $(basename "$d")"; fi
  done
}

TARGET_ARG="${1:-}"

if [[ "$TARGET_ARG" == "--list" ]]; then list_releases; exit 0; fi

if [[ -n "$TARGET_ARG" ]]; then
  TARGET="${RELEASES_DIR}/${TARGET_ARG}"
  [[ -d "$TARGET" ]] || die "版本不存在：$TARGET_ARG（用 --list 查看）"
else
  [[ -f "${STATE_DIR}/previous" ]] || die "没有记录上一版本（.state/previous 不存在），请用 --list 指定版本"
  TARGET="$(cat "${STATE_DIR}/previous")"
  [[ -d "$TARGET" ]] || die "上一版本目录已不存在（可能被清理）：$TARGET"
fi

CURRENT="$(readlink -f "$CURRENT_LINK" 2>/dev/null || true)"
[[ "$TARGET" == "$CURRENT" ]] && die "目标版本就是当前版本：$(basename "$TARGET")"

restart_service() {
  # 自定义重启命令优先（与 deploy.sh 保持一致）
  if [[ -n "${RESTART_CMD:-}" ]]; then
    log "执行自定义重启：$RESTART_CMD"
    sh -c "$RESTART_CMD" >/dev/null 2>&1 \
      || log "自定义重启命令失败：$RESTART_CMD，请人工确认"
    return 0
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    log "本机没有 systemctl，跳过重启"
    return 0
  fi
  if ! systemctl cat "${SERVICE_NAME}.service" >/dev/null 2>&1; then
    log "未找到 systemd 单元 ${SERVICE_NAME}.service，跳过重启"
    return 0
  fi
  sudo -n systemctl restart "$SERVICE_NAME" >/dev/null 2>&1 \
    || systemctl restart "$SERVICE_NAME" >/dev/null 2>&1 \
    || log "重启失败，请人工确认"
}

log "回滚：${CURRENT:+$(basename "$CURRENT")} -> $(basename "$TARGET")"
# 先删再建：ln -sfn 在 current 已存在且指向目录时，某些平台/文件系统会报
# "Not a directory"（它把已存在的软链当目录处理）。删掉再建更可靠。
rm -f "$CURRENT_LINK"
ln -s "$TARGET" "$CURRENT_LINK"
[[ -L "$CURRENT_LINK" ]] || die "创建 current 软链失败：$CURRENT_LINK"
if [[ "${DEPLOY_SYNC:-1}" == "1" ]]; then sync; fi

# 钩子是「让这个版本真正生效」的挂点。外部 Tomcat 不读 current 软链，
# 必须靠钩子把 war 重新放进 webapps，否则回滚只是换了个软链、线上还是坏的那份。
hook_failed=0
if [[ -x "${APP_ROOT}/hooks/pre-deploy.sh" ]]; then
  log "执行 pre-deploy hook：$(basename "$TARGET")"
  if ! "${APP_ROOT}/hooks/pre-deploy.sh" "$TARGET"; then
    log "✗ 回滚钩子失败，目标版本可能未真正生效，请人工确认"
    hook_failed=1
  fi
fi

restart_service

HEALTH_SCRIPT="$(dirname "$0")/healthcheck.sh"
[[ -x "$HEALTH_SCRIPT" ]] || HEALTH_SCRIPT="${APP_ROOT}/bin/healthcheck.sh"

if "$HEALTH_SCRIPT"; then
  # 交换 previous，使再次回滚可以回到原来的版本
  [[ -n "$CURRENT" ]] && printf '%s\n' "$CURRENT" > "${STATE_DIR}/previous" \
    || rm -f "${STATE_DIR}/previous"
  printf '%s\t%s\t%s\t%s\n' "$(date '+%F %T')" "rollback" "$(basename "$TARGET")" "-" >> "${STATE_DIR}/history.tsv"
  if [[ "$hook_failed" -eq 1 ]]; then
    # 健康检查过了、但钩子没跑通：版本指针对了，实际生效的可能不是它
    log "! 回滚完成但钩子失败：current 已指向 $(basename "$TARGET")，请确认应用是否真的切换"
    exit 1
  fi
  log "✓ 回滚完成，当前版本：$(basename "$TARGET")"
else
  log "✗ 回滚后健康检查失败，请人工确认（当前指向：$(basename "$TARGET")）"
  exit 1
fi
