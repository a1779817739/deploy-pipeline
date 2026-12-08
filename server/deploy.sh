#!/usr/bin/env bash
#
# deploy.sh — 服务器端部署入口。由 CI 通过 SSH 调用，也可本地手动执行。
#
# 用法：
#   deploy.sh <包路径>           部署指定 tar.gz
#   deploy.sh                    部署 .incoming/ 中最新且校验通过的包
#   deploy.sh --dry-run <包路径> 只演练解压与校验，不切换、不重启
#
# 流程：校验 -> 解压到 releases/<id> -> 切换 current 软链 -> 重启 -> 健康检查
#       失败则切回上一个版本并重启，最后以非 0 退出。
#
set -euo pipefail

# ---------- 可配置项（一般由 /opt/app/pipeline.env 提供） ----------
# 用 systemd 时由单元的 EnvironmentFile 注入；裸进程部署（无 systemd）时
# 没有人帮我们注入，必须自己加载，否则 RESTART_CMD / HEALTH_URL 等全部失效。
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
KEEP_RELEASES="${KEEP_RELEASES:-5}"
HEALTH_RETRIES="${HEALTH_RETRIES:-30}"
HEALTH_INTERVAL="${HEALTH_INTERVAL:-2}"
DEPLOY_USER="${DEPLOY_USER:-deployer}"
LOG_FILE="${LOG_FILE:-/var/log/${APP_NAME}-deploy.log}"

RELEASES_DIR="${APP_ROOT}/releases"
INCOMING_DIR="${RELEASES_DIR}/.incoming"
STATE_DIR="${APP_ROOT}/.state"
SHARED_DIR="${APP_ROOT}/shared"
CURRENT_LINK="${APP_ROOT}/current"
MANIFEST_NAME=".deploy-manifest.json"

# ---------- 输出 ----------
if [[ -t 1 ]]; then
  C_INFO=$'\e[36m'; C_OK=$'\e[32m'; C_WARN=$'\e[33m'; C_ERR=$'\e[31m'; C_OFF=$'\e[0m'
else
  C_INFO=''; C_OK=''; C_WARN=''; C_ERR=''; C_OFF=''
fi

log()  { printf '%s[%s] %s %s%s\n' "$C_INFO" "$(date '+%F %T')" "$APP_NAME" "$*" "$C_OFF"; }
ok()   { printf '%s[%s] %s ✓ %s%s\n' "$C_OK" "$(date '+%F %T')" "$APP_NAME" "$*" "$C_OFF"; }
warn() { printf '%s[%s] %s ! %s%s\n' "$C_WARN" "$(date '+%F %T')" "$APP_NAME" "$*" "$C_OFF" >&2; }
die()  { printf '%s[%s] %s ✗ %s%s\n' "$C_ERR" "$(date '+%F %T')" "$APP_NAME" "$*" "$C_OFF" >&2; exit 1; }

# 同时写一份到日志文件（失败不致命）。stdout+stderr 都进日志。
if mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null && touch "$LOG_FILE" 2>/dev/null; then
  exec > >(tee -a "$LOG_FILE") 2>&1
fi

# ---------- 参数 ----------
DRY_RUN=0
PKG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    -*) die "未知参数：$1" ;;
    *) PKG="$1"; shift ;;
  esac
done

# ---------- 前置检查 ----------
[[ -d "$APP_ROOT" ]] || die "APP_ROOT 不存在：$APP_ROOT（先跑 install-server.sh）"
mkdir -p "$RELEASES_DIR" "$INCOMING_DIR" "$STATE_DIR" "$SHARED_DIR"

# 并发保护：同一时刻只允许一个部署
if command -v flock >/dev/null 2>&1; then
  exec 9>"${STATE_DIR}/deploy.lock"
  flock -n 9 || die "已有部署在进行中（锁：${STATE_DIR}/deploy.lock）"
fi

if [[ -z "$PKG" ]]; then
  PKG="$(find "$INCOMING_DIR" -maxdepth 1 -name '*.tar.gz' -printf '%T@ %p\n' 2>/dev/null \
        | sort -nr | head -n1 | cut -d' ' -f2- || true)"
  [[ -n "$PKG" ]] || die "未指定包，且 $INCOMING_DIR 中没有 tar.gz"
  log "未指定包，自动选取最新的：$PKG"
fi

[[ -f "$PKG" ]] || die "包不存在：$PKG"
[[ "$PKG" = /* ]] || PKG="$PWD/$PKG"

# ---------- 校验包 ----------
log "校验包：$PKG"
tar -tzf "$PKG" >/dev/null 2>&1 || die "不是合法的 tar.gz：$PKG"

# 拒绝绝对路径、.. 穿越、以及符号链接条目（symlink 可能指向 releases 之外的路径）
bad="$(tar -tzf "$PKG" | grep -nE '^/|(^|/)\.\.(/|$)' | head -n5 || true)"
[[ -z "$bad" ]] || die "包内含有不安全路径，拒绝部署：$(echo "$bad" | tr '\n' ' ')"

# 符号链接检查：允许"包内相对路径"的软链（例如 package.sh 生成的 app.jar -> app-1.2.3.jar），
# 但拒绝指向包外的（绝对路径、含 .. 的）——那会绕过目录边界。
# 目录逃逸由上面的绝对路径/`..` 检查兜住；这里补软链目标这一层。
if links="$(tar -tvzf "$PKG" 2>/dev/null | awk '$1 ~ /^l/ {print}')" && [[ -n "$links" ]]; then
  bad_link="$(printf '%s\n' "$links" | awk -F' -> ' '{
      tgt = $2
      if (tgt == "") { print; next }          # 无法解析目标，保守拒绝
      if (tgt ~ /^\//) { print; next }        # 绝对路径，拒绝
      if (tgt ~ /(^|\/)\.\.(\/|$)/) { print } # 含 ..，拒绝
    }' | head -n5)"
  [[ -z "$bad_link" ]] || die "包内存在指向包外的符号链接，拒绝部署：$(printf '%s' "$bad_link" | awk -F' -> ' '{print $1}' | awk '{print $NF}' | tr '\n' ' ')"
fi

PKG_SHA="$(sha256sum "$PKG" | cut -d' ' -f1)"
PKG_SIZE="$(du -h "$PKG" | cut -f1)"

# 读取包内的清单（若有）。tar 条目带 ./ 前缀，需按后缀匹配。
MANIFEST_TMP="$(mktemp -d)"
trap 'rm -rf "$MANIFEST_TMP"' EXIT
MANIFEST_ENTRY=""
if entry="$(tar -tzf "$PKG" | grep -E "(^|/)${MANIFEST_NAME}\$" | head -n1)" && [[ -n "$entry" ]]; then
  MANIFEST_ENTRY="$entry"
  tar -xzf "$PKG" -C "$MANIFEST_TMP" "$entry" 2>/dev/null || true
fi
COMMIT="unknown"; VERSION="unknown"; BUILT_AT="unknown"
MFILE=""
[[ -n "$MANIFEST_ENTRY" && -f "$MANIFEST_TMP/$MANIFEST_ENTRY" ]] && MFILE="$MANIFEST_TMP/$MANIFEST_ENTRY"
if [[ -n "$MFILE" ]]; then
  # 不依赖 jq：按固定键名抽取字符串值
  json_val() { grep -oE "\"$1\"[[:space:]]*:[[:space:]]*\"[^\"]*\"" "$MFILE" | head -n1 | sed -E 's/.*:[[:space:]]*"([^"]*)"$/\1/'; }
  COMMIT="$(json_val commit)"; VERSION="$(json_val version)"; BUILT_AT="$(json_val built_at)"
  COMMIT="${COMMIT:-unknown}"; VERSION="${VERSION:-unknown}"; BUILT_AT="${BUILT_AT:-unknown}"
fi
log "包信息：版本=${VERSION} commit=${COMMIT:0:12} 构建于=${BUILT_AT} 大小=${PKG_SIZE}"

# ---------- 准备新版本目录 ----------
STAMP="$(date '+%Y%m%d-%H%M%S')"
SHORT_COMMIT="$(printf '%s' "$COMMIT" | cut -c1-7)"
RELEASE_ID="${STAMP}-${SHORT_COMMIT}"
RELEASE_DIR="${RELEASES_DIR}/${RELEASE_ID}"

[[ -e "$RELEASE_DIR" ]] && RELEASE_ID="${RELEASE_ID}-$$" && RELEASE_DIR="${RELEASES_DIR}/${RELEASE_ID}"

log "解压到：$RELEASE_DIR"
mkdir -p "$RELEASE_DIR"
# -o 不给解压保留属主（全部归当前部署用户），防止包内 uid 造成权限提权
tar -xzf "$PKG" -C "$RELEASE_DIR" --no-same-owner --no-same-permissions 2>/dev/null \
  || tar -xzf "$PKG" -C "$RELEASE_DIR" --no-same-owner

# 包结构约定：<root>/app/ 放产物，<root>/.deploy-manifest.json 放清单。
# 因此发布目录 = 包原样，应用主目录 = current/app。
# 兜底：如果包里没有 app/（手工打的包），就把发布目录本身当应用目录。
if [[ -d "$RELEASE_DIR/app" ]]; then
  APP_DIR="$RELEASE_DIR/app"
else
  warn '包内没有 app/ 目录，按“发布目录即应用目录”处理'
  APP_DIR="$RELEASE_DIR"
fi
log "应用目录：$APP_DIR"

# 权限：部署用户可读可执行
chmod -R u+rwX,go+rX "$RELEASE_DIR" 2>/dev/null || true

# 共享目录软链（持久化数据不入包）
if [[ -d "$SHARED_DIR" ]]; then
  for d in config logs uploads data; do
    [[ -d "$SHARED_DIR/$d" && ! -e "$APP_DIR/$d" ]] && ln -sfn "$SHARED_DIR/$d" "$APP_DIR/$d"
  done
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  ok "演练完成：$RELEASE_DIR（未切换、未重启）"
  exit 0
fi

# ---------- 切换 ----------
# switch_current <目标目录>：把 current 指向目标。
# 用"临时软链 + rename"实现原子替换，避免 ln -sfn 在已存在软链上的平台差异，
# 也避免直接删掉 current 出现的短暂"无 current"窗口。
switch_current() {
  local target="$1"
  local tmp_link="${CURRENT_LINK}.new.$$"
  rm -f "$tmp_link"
  ln -s "$target" "$tmp_link" || return 1
  # rename 是原子操作：要么旧指向生效，要么新指向生效，不会出现空档
  mv -Tf "$tmp_link" "$CURRENT_LINK" 2>/dev/null || {
    # mv -T 不可用（老 coreutils / BusyBox）时退回删了重建
    rm -f "$CURRENT_LINK"
    mv "$tmp_link" "$CURRENT_LINK"
  }
  [[ -L "$CURRENT_LINK" ]] || return 1
}

PREVIOUS_TARGET=""
if [[ -L "$CURRENT_LINK" ]]; then
  PREVIOUS_TARGET="$(readlink -f "$CURRENT_LINK" || true)"
fi
log "当前版本：${PREVIOUS_TARGET:-<无>}"

# ---------- pre-deploy hook ----------
# 钩子是「让某个版本真正生效」的挂点。
# 标准场景（jar + systemd）下 systemd 直接读 current 软链，钩子可有可无；
# 外部 Tomcat 场景下 current 软链对 Tomcat 无效，必须靠钩子把 war 放进 webapps。
# 因此钩子必须**在回滚时也被调用**，否则回滚只切了软链、Tomcat 里还是坏的那份。
run_pre_deploy_hook() {
  local target="$1"
  local hook="${APP_ROOT}/hooks/pre-deploy.sh"
  [[ -x "$hook" ]] || return 0
  "$hook" "$target"
}

if [[ -x "${APP_ROOT}/hooks/pre-deploy.sh" ]]; then
  log "执行 pre-deploy hook：$(basename "$RELEASE_DIR")"
  run_pre_deploy_hook "$RELEASE_DIR" || die "pre-deploy hook 失败，未切换版本"
fi

# ---------- 切换 ----------
log "切换 current -> $RELEASE_ID"
switch_current "$RELEASE_DIR" || die "切换 current 失败：$CURRENT_LINK"
# 落盘。默认开启；在 msys/Cygwin 这类 sync 极慢的环境（例如 Windows 本机演示）
# 可以 DEPLOY_SYNC=0 关掉，只影响"崩溃后是否可能丢失这次软链变更"，不影响正确性。
if [[ "${DEPLOY_SYNC:-1}" == "1" ]]; then sync; fi

# ---------- 重启 ----------
restart_service() {
  # 自定义重启命令优先：没有 systemd 的环境（裸进程 / supervisor / pm2 / 自研脚本）
  # 必须靠这个把新版本真正跑起来，否则只是切了个软链，进程还在跑旧代码。
  if [[ -n "${RESTART_CMD:-}" ]]; then
    log "执行自定义重启：$RESTART_CMD"
    # 直接跑 → 不行再试 sudo（无 systemd 时重启常需 root）
    if sh -c "$RESTART_CMD" >/dev/null 2>&1; then return 0; fi
    if sudo -n sh -c "$RESTART_CMD" >/dev/null 2>&1; then return 0; fi
    warn "自定义重启命令失败：$RESTART_CMD"
    return 1
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    warn "本机没有 systemctl，跳过重启（如为容器环境请自行替换重启方式）"
    return 0
  fi
  if ! systemctl cat "${SERVICE_NAME}.service" >/dev/null 2>&1; then
    warn "未找到 systemd 单元 ${SERVICE_NAME}.service，跳过重启"
    return 0
  fi
  # 优先用白名单 sudo（部署用户无 root 权限时唯一可行路径）
  if sudo -n systemctl restart "$SERVICE_NAME" >/dev/null 2>&1; then return 0; fi
  if systemctl restart "$SERVICE_NAME" >/dev/null 2>&1; then return 0; fi
  return 1
}

log "重启服务：$SERVICE_NAME"
if ! restart_service; then
  warn "服务重启失败，回滚"
  if [[ -n "$PREVIOUS_TARGET" ]]; then
    switch_current "$PREVIOUS_TARGET" && restart_service || warn "回滚后重启失败，需人工介入"
  fi
  die "重启失败，已回滚到 ${PREVIOUS_TARGET:-<无>}"
fi

# ---------- 健康检查 ----------
log "健康检查（最多 ${HEALTH_RETRIES} 次 / 间隔 ${HEALTH_INTERVAL}s）"
HEALTH_SCRIPT="$(dirname "$0")/healthcheck.sh"
if [[ ! -x "$HEALTH_SCRIPT" ]]; then
  HEALTH_SCRIPT="${APP_ROOT}/bin/healthcheck.sh"
fi

if ! "$HEALTH_SCRIPT"; then
  warn "健康检查失败，开始回滚"
  if [[ -n "$PREVIOUS_TARGET" ]]; then
    switch_current "$PREVIOUS_TARGET" || warn "切回上一版失败，需人工介入"
    # 回滚同样要让「上一个版本」真正生效：外部 Tomcat 必须重新放 war，
    # 只切 current 软链对它是无效的。钩子失败不阻断（尽力回滚），但要明确告警。
    log "回滚：执行 pre-deploy hook（上一个版本）"
    run_pre_deploy_hook "$PREVIOUS_TARGET" \
      || warn "回滚钩子失败，Tomcat 里可能仍是新版本，需人工介入"
    restart_service || warn "回滚后重启失败，需人工介入"
    if "$HEALTH_SCRIPT"; then
      warn "已回滚到上一个可用版本：$(basename "$PREVIOUS_TARGET")"
    else
      warn "回滚后健康检查仍失败，服务可能整体不可用，需人工介入"
    fi
  else
    warn "没有可回滚的上一版本，服务保持当前状态"
  fi
  die "部署失败：健康检查未通过（新版本：$RELEASE_ID）"
fi
ok "健康检查通过"

# ---------- 收尾 ----------
printf '%s\n' "$RELEASE_DIR" > "${STATE_DIR}/last_good"
[[ -n "$PREVIOUS_TARGET" ]] && printf '%s\n' "$PREVIOUS_TARGET" > "${STATE_DIR}/previous" \
  || rm -f "${STATE_DIR}/previous"

printf '%s\t%s\t%s\t%s\t%s\t%s\n' \
  "$(date '+%F %T')" "$RELEASE_ID" "$VERSION" "$COMMIT" "$PKG_SHA" "$PKG_SIZE" \
  >> "${STATE_DIR}/history.tsv"

# 部署成功后删除已消费的包
case "$PKG" in
  "$INCOMING_DIR"/*) rm -f "$PKG" ;;
esac

# 清理旧版本，保留 KEEP_RELEASES 个（按修改时间，跳过 .incoming 等点目录）
# 保护清单：当前版本、刚记录的上一版、last_good。任何一个都不删。
CURRENT_REAL="$(readlink -f "$CURRENT_LINK" 2>/dev/null || true)"
PREV_REAL=""; [[ -f "${STATE_DIR}/previous" ]] && PREV_REAL="$(cat "${STATE_DIR}/previous")"
GOOD_REAL=""; [[ -f "${STATE_DIR}/last_good" ]] && GOOD_REAL="$(cat "${STATE_DIR}/last_good")"

mapfile -t old_releases < <(find "$RELEASES_DIR" -mindepth 1 -maxdepth 1 -type d ! -name '.*' \
                            -printf '%T@ %p\n' | sort -nr | tail -n +"$((KEEP_RELEASES + 1))" | cut -d' ' -f2-)
for old in "${old_releases[@]:-}"; do
  [[ -z "$old" ]] && continue
  # 路径必须确实位于 releases 之下，避免异常值导致误删
  case "$(readlink -f "$old" 2>/dev/null || echo "$old")" in
    "$RELEASES_DIR"/*) ;;
    *) warn "跳过可疑路径：$old"; continue ;;
  esac
  [[ "$CURRENT_REAL" == "$(readlink -f "$old")" ]] && continue
  [[ -n "$PREV_REAL" && "$PREV_REAL" == "$old" ]] && continue
  [[ -n "$GOOD_REAL" && "$GOOD_REAL" == "$old" ]] && continue
  log "清理旧版本：$(basename "$old")"
  rm -rf -- "$old"
done

ok "部署完成：$RELEASE_ID（commit ${COMMIT:0:12}）"
echo "$RELEASE_ID" > "${STATE_DIR}/last_deploy_id"
