#!/usr/bin/env bash
#
# healthcheck.sh — 健康检查。deploy.sh / rollback.sh 复用，也可单独运行。
#
# 两种模式（由 HEALTH_METHOD 指定）：
#   http（默认）: 轮询 $HEALTH_URL，期望 2xx/3xx
#   cmd         : 执行 $HEALTH_CMD，退出码 0 视为健康
#
set -euo pipefail

APP_NAME="${APP_NAME:-app}"
HEALTH_METHOD="${HEALTH_METHOD:-http}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8080/health}"
HEALTH_CMD="${HEALTH_CMD:-}"
HEALTH_RETRIES="${HEALTH_RETRIES:-30}"
HEALTH_INTERVAL="${HEALTH_INTERVAL:-2}"

try_http() {
  local code
  if command -v curl >/dev/null 2>&1; then
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$HEALTH_URL" 2>/dev/null || echo 000)"
  elif command -v wget >/dev/null 2>&1; then
    if wget -q -T 5 -O /dev/null "$HEALTH_URL" 2>/dev/null; then code=200; else code=000; fi
  else
    echo "健康检查需要 curl 或 wget" >&2
    return 1
  fi
  case "$code" in
    2??|3??) return 0 ;;
    *) echo "HTTP $code" >&2; return 1 ;;
  esac
}

try_cmd() {
  [[ -n "$HEALTH_CMD" ]] || { echo "HEALTH_METHOD=cmd 但 HEALTH_CMD 为空" >&2; return 1; }
  bash -c "$HEALTH_CMD" >/dev/null 2>&1
}

for ((i = 1; i <= HEALTH_RETRIES; i++)); do
  if [[ "$HEALTH_METHOD" == "cmd" ]]; then
    if try_cmd; then echo "${APP_NAME}: 健康（cmd，第 ${i} 次）"; exit 0; fi
  else
    if try_http; then echo "${APP_NAME}: 健康（${HEALTH_URL}，第 ${i} 次）"; exit 0; fi
  fi
  if [[ "$i" -lt "$HEALTH_RETRIES" ]]; then sleep "$HEALTH_INTERVAL"; fi
done

echo "${APP_NAME}: 健康检查失败（尝试 ${HEALTH_RETRIES} 次）" >&2
exit 1
