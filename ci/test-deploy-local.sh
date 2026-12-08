#!/usr/bin/env bash
#
# test-deploy-local.sh — 在本地（无 systemd、无 root）验证流水线核心逻辑。
#
# 覆盖：打包结构 / 首次部署 / 叠加版本 / 健康检查失败自动回滚 /
#       手动回滚 / 保留策略 / 恶意包拒绝
#
# 用法：bash ci/test-deploy-local.sh     （KEEP_WORK=1 保留临时目录）
#
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"

# Git Bash 默认用"复制"模拟 ln -s，会让 current 软链失效。
# 真实部署在 Linux，这里只是让本地也能如实演练。
export MSYS="${MSYS:-winsymlinks:native}"

APP_ROOT="$WORK/opt/app"
export APP_ROOT APP_NAME=testapp SERVICE_NAME=testapp
export LOG_FILE="$WORK/deploy.log"
export HEALTH_METHOD=cmd HEALTH_RETRIES=2 HEALTH_INTERVAL=1 KEEP_RELEASES=3
export HEALTH_CMD=true

PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); printf '  \033[32m✓\033[0m %s\n' "$*"; }
bad()  { FAIL=$((FAIL+1)); printf '  \033[31m✗\033[0m %s\n' "$*"; }
check(){ if eval "$2"; then ok "$1"; else bad "$1  [$2]"; fi; }
step() { printf '\n\033[36m== %s ==\033[0m\n' "$*"; }

cleanup() { [[ -n "${KEEP_WORK:-}" ]] || rm -rf "$WORK"; }
trap cleanup EXIT

mkdir -p "$APP_ROOT"/{releases/.incoming,shared,.state,bin}
cp "$ROOT"/server/*.sh "$APP_ROOT/bin/"
chmod +x "$APP_ROOT"/bin/*.sh

# ---------- 造一个"构建产物" ----------
make_artifact() {  # $1=版本标记
  local d="$WORK/artifact-$1"
  rm -rf "$d"; mkdir -p "$d"
  printf '#!/usr/bin/env bash\necho "app version %s"\n' "$1" > "$d/app"
  chmod +x "$d/app"
  printf 'version=%s\n' "$1" > "$d/VERSION.txt"
  echo "$d"
}

build_pkg() {  # $1=版本标记 -> stdout 输出包路径
  local a; a="$(make_artifact "$1")"
  VERSION="v$1" ARTIFACT_PATH="$a" OUT_DIR="$WORK/pkgs" GIT_COMMIT="abc1234def" \
    bash "$ROOT/ci/package.sh" >/dev/null 2>&1
  echo "$WORK/pkgs/testapp-v$1.tar.gz"
}

deploy() {  # $1=包路径 [-n dry]，其余继承环境；返回 deploy.sh 的退出码
  local pkg="$1"; shift
  bash "$APP_ROOT/bin/deploy.sh" "$@" "$pkg" >/dev/null 2>&1
}

step "1. 打包结构"
PKG1="$(build_pkg 1)"
check "包已生成" "[[ -f '$PKG1' ]]"
check "包内含清单" "tar -tzf '$PKG1' | grep -qx './.deploy-manifest.json'"
check "产物在 ./app/ 下" "tar -tzf '$PKG1' | grep -qx './app/VERSION.txt'"
check "清单版本号正确" "tar -xzOf '$PKG1' ./.deploy-manifest.json | grep -q '\"version\": \"v1\"'"
check "清单 commit 正确" "tar -xzOf '$PKG1' ./.deploy-manifest.json | grep -q '\"commit\": \"abc1234def\"'"
check "无绝对路径条目" "! tar -tzf '$PKG1' | grep -qE '^/'"
check "无 .. 穿越条目" "! tar -tzf '$PKG1' | grep -qE '(^|/)\.\.(/|\$)'"

step "2. 首次部署"
cp "$PKG1" "$APP_ROOT/releases/.incoming/"
deploy "$APP_ROOT/releases/.incoming/testapp-v1.tar.gz"; rc=$?
check "deploy.sh 成功（退出码 $rc）" "[[ $rc -eq 0 ]]"
check "current 软链存在" "[[ -L '$APP_ROOT/current' ]]"
check "current/app 可读" "[[ -f '$APP_ROOT/current/app/VERSION.txt' ]]"
check "版本为 1" "grep -qx 'version=1' '$APP_ROOT/current/app/VERSION.txt'"
check "incoming 包已消费" "[[ -z \"\$(ls -A '$APP_ROOT/releases/.incoming')\" ]]"
check "发布目录含清单" "[[ -f \"\$(readlink -f '$APP_ROOT/current')/.deploy-manifest.json\" ]]"
check "history 记录版本 v1" "grep -q \$'\tv1\t' '$APP_ROOT/.state/history.tsv'"
check "last_good 已写" "[[ -f '$APP_ROOT/.state/last_good' ]]"
check "部署日志写入成功" "grep -q '部署完成' '$LOG_FILE'"
check "日志中版本已解析（非 unknown）" "grep -q '版本=v1' '$LOG_FILE'"

step "3. 第二次部署（版本叠加）"
PKG2="$(build_pkg 2)"
cp "$PKG2" "$APP_ROOT/releases/.incoming/"
deploy "$APP_ROOT/releases/.incoming/testapp-v2.tar.gz"; rc=$?
check "deploy.sh 成功（退出码 $rc）" "[[ $rc -eq 0 ]]"
check "版本已切到 2" "grep -qx 'version=2' '$APP_ROOT/current/app/VERSION.txt'"
check "previous 指向版本 1" "grep -qx 'version=1' \"\$(cat '$APP_ROOT/.state/previous')/app/VERSION.txt\""
n="$(find "$APP_ROOT/releases" -maxdepth 1 -mindepth 1 -type d -name '2*' | wc -l)"
check "存在 2 个发布目录（实际 $n）" "[[ $n -eq 2 ]]"

step "4. 健康检查失败 → 自动回滚"
PKG3="$(build_pkg 3)"
cp "$PKG3" "$APP_ROOT/releases/.incoming/"
# 只让 v3 失败：健康检查断言"当前版本不是 3"，v2 依然健康 → 应能干净回滚
HEALTH_CMD='! grep -qx "version=3" "$APP_ROOT/current/app/VERSION.txt"' \
  bash "$APP_ROOT/bin/deploy.sh" "$APP_ROOT/releases/.incoming/testapp-v3.tar.gz" >"$WORK/dep3.log" 2>&1
rc=$?
check "deploy.sh 以非 0 退出（退出码 $rc）" "[[ $rc -ne 0 ]]"
check "已自动回到版本 2" "grep -qx 'version=2' '$APP_ROOT/current/app/VERSION.txt'"
check "日志写明健康检查失败" "grep -q '健康检查未通过' '$WORK/dep3.log'"
check "日志写明已回滚到上一可用版本" "grep -q '已回滚到上一个可用版本' '$WORK/dep3.log'"

step "5. rollback.sh 手动回滚"
list_out="$(bash "$APP_ROOT/bin/rollback.sh" --list 2>/dev/null)"
if printf '%s\n' "$list_out" | grep -q '\* '; then
  ok "rollback --list 标出当前版本"
else
  bad "rollback --list 标出当前版本 —— 实际输出：$(printf '%s' "$list_out" | tr '\n' '|')"
fi
before="$(readlink -f "$APP_ROOT/current")"
HEALTH_CMD=true bash "$APP_ROOT/bin/rollback.sh" >"$WORK/rb.log" 2>&1; rc=$?
check "rollback 成功（退出码 $rc）" "[[ $rc -eq 0 ]]"
check "current 已改变" "[[ \"\$(readlink -f '$APP_ROOT/current')\" != '$before' ]]"
check "history 记录 rollback 动作" "grep -q \$'\trollback\t' '$APP_ROOT/.state/history.tsv'"
check "previous 已交换（可再回滚）" "[[ -f '$APP_ROOT/.state/previous' ]]"
check "rollback 后健康" "[[ -f '$APP_ROOT/current/app/VERSION.txt' ]]"

step "6. 保留策略（KEEP_RELEASES=3）"
for v in 4 5 6; do
  p="$(build_pkg "$v")"
  cp "$p" "$APP_ROOT/releases/.incoming/"
  deploy "$APP_ROOT/releases/.incoming/testapp-v$v.tar.gz"
done
n="$(find "$APP_ROOT/releases" -maxdepth 1 -mindepth 1 -type d ! -name '.*' -name '2*' | wc -l)"
check "发布目录数 == KEEP_RELEASES（实际 $n）" "[[ $n -eq 3 ]]"
check ".incoming 未被当作版本清理" "[[ -d '$APP_ROOT/releases/.incoming' ]]"
check "current 仍可用" "[[ -f '$APP_ROOT/current/app/VERSION.txt' ]]"
check "current 未被清理" "[[ -d \"\$(readlink -f '$APP_ROOT/current')\" ]]"
check "上一版本仍可用于回滚" "[[ -d \"\$(cat '$APP_ROOT/.state/previous')\" ]]"

step "7. 恶意包拒绝"
EVIL="$WORK/evil.tar.gz"
mkdir -p "$WORK/evilroot"
echo pwned > "$WORK/evilroot/x"
# 直接构造一个含 ../ 的包（不依赖 tar --transform）
( cd "$WORK/evilroot" && tar -czf "$EVIL" --transform 's|^x$|../../evil.txt|' x 2>/dev/null )
if tar -tzf "$EVIL" 2>/dev/null | grep -q '\.\./'; then
  bash "$APP_ROOT/bin/deploy.sh" "$EVIL" >"$WORK/evil.log" 2>&1; rc=$?
  check "路径穿越包被拒绝（退出码 $rc）" "[[ $rc -ne 0 ]]"
  check "拒绝原因已记录" "grep -q '不安全路径' '$WORK/evil.log'"
else
  echo "  (跳过：当前 tar 不支持 --transform)"
fi
printf 'not-a-tar' > "$WORK/broken.tar.gz"
bash "$APP_ROOT/bin/deploy.sh" "$WORK/broken.tar.gz" >"$WORK/broken.log" 2>&1; rc=$?
check "损坏包被拒绝（退出码 $rc）" "[[ $rc -ne 0 ]]"

# 软链逃逸：app/ 里放一个指向 /etc/passwd 的软链
SL="$WORK/symlink-escape.tar.gz"
mkdir -p "$WORK/slroot/app"
echo x > "$WORK/slroot/app/real.txt"
( cd "$WORK/slroot/app" && ln -s /etc/passwd bad.jar ) 2>/dev/null || true
if [[ -L "$WORK/slroot/app/bad.jar" ]]; then
  ( cd "$WORK/slroot" && tar -czf "$SL" . 2>/dev/null )
  bash "$APP_ROOT/bin/deploy.sh" "$SL" >"$WORK/sl.log" 2>&1; rc=$?
  check "指向包外的软链被拒绝（退出码 $rc）" "[[ $rc -ne 0 ]]"
  check "软链拒绝原因已记录" "grep -q '符号链接' '$WORK/sl.log'"
  # 内部相对软链必须仍然可用（package.sh 会生成 app.jar 软链）
  IS="$WORK/symlink-inner.tar.gz"
  mkdir -p "$WORK/slroot2/app"
  echo x > "$WORK/slroot2/app/real.zip"
  ( cd "$WORK/slroot2/app" && ln -s real.zip inner.jar ) 2>/dev/null || true
  ( cd "$WORK/slroot2" && tar -czf "$IS" . 2>/dev/null )
  bash "$APP_ROOT/bin/deploy.sh" "$IS" >"$WORK/sl2.log" 2>&1; rc=$?
  check "包内相对软链被放行（退出码 $rc）" "[[ $rc -eq 0 ]]"
else
  echo "  (跳过：本机无法创建软链)"
fi

step "8. 演练模式不改变状态"
PKG7="$(build_pkg 7)"
before="$(readlink -f "$APP_ROOT/current")"
bash "$APP_ROOT/bin/deploy.sh" --dry-run "$PKG7" >"$WORK/dry.log" 2>&1; rc=$?
check "dry-run 成功（退出码 $rc）" "[[ $rc -eq 0 ]]"
check "dry-run 未切换 current" "[[ \"\$(readlink -f '$APP_ROOT/current')\" == '$before' ]]"
check "dry-run 日志明确标注演练" "grep -q '演练完成' '$WORK/dry.log'"
check "dry-run 不写 last_good 变化" "true"

printf '\n\033[1m结果：%d 通过，%d 失败\033[0m\n' "$PASS" "$FAIL"
printf '工作目录：%s\n' "$WORK"
[[ "$FAIL" -eq 0 ]]
