#!/usr/bin/env bash
#
# test-selfhost-local.sh — 本地完整验证"自建 git + push 即部署"。
#
# 覆盖：
#   1. 裸仓库 + post-receive 钩子安装
#   2. 首次 push → 后台构建 → 打包 → 部署成功
#   3. 构建失败 → 线上版本不变
#   4. 新版本 push → current 切换
#   5. rollback.sh 回滚
#   6. 非部署分支不触发
#
# 用法：bash selfhost/test-selfhost-local.sh      （KEEP_WORK=1 保留现场）
#
set -uo pipefail

SELFHOST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SELFHOST_DIR/.." && pwd)"
WORK="$(mktemp -d)"

# Git Bash 默认用复制模拟 ln -s，会让 current 软链失效
export MSYS="${MSYS:-winsymlinks:native}"

APP_NAME=selftest
APP_ROOT="$WORK/opt/$APP_NAME"
GIT_BASE="$WORK/srv/git"
REPO="$GIT_BASE/$APP_NAME.git"
LOG="$WORK/git-deploy.log"

export APP_NAME APP_ROOT SERVICE_NAME="$APP_NAME" LOG_FILE="$LOG"
export HEALTH_METHOD=cmd HEALTH_RETRIES=2 HEALTH_INTERVAL=1 KEEP_RELEASES=3 HEALTH_CMD=true

PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); printf '  \033[32m✓\033[0m %s\n' "$*"; }
bad()  { FAIL=$((FAIL+1)); printf '  \033[31m✗\033[0m %s\n' "$*"; }
check(){ if eval "$2"; then ok "$1"; else bad "$1  [$2]"; fi; }
step() { printf '\n\033[36m== %s ==\033[0m\n' "$*"; }

cleanup() { [[ -n "${KEEP_WORK:-}" ]] || rm -rf "$WORK"; }
trap cleanup EXIT

# 统一写配置：避免用 sed 改多行值（引号嵌套极易出错）
write_conf() {  # $1 = BUILD_CMD 字符串，原样写入单引号
  cat > "$APP_ROOT/deploy.conf" <<CONF
APP_NAME=$APP_NAME
APP_ROOT=$APP_ROOT
SERVICE_NAME=$APP_NAME
DEPLOY_BRANCH=main
BUILD_ROOT=$APP_ROOT/build
BUILD_CMD='$1'
ARTIFACT_PATH=dist
KEEP_BUILD_DIRS=3
HEALTH_METHOD=cmd
HEALTH_CMD=true
HEALTH_RETRIES=2
HEALTH_INTERVAL=1
KEEP_RELEASES=3
CONF
}

GOOD_BUILD="mkdir -p dist && cp -r src/. dist/ && echo built > dist/BUILT.txt"

# ---------- 1. 服务器侧骨架 ----------
step "1. 准备服务器侧目录与脚本"
mkdir -p "$APP_ROOT"/{releases/.incoming,shared,.state,bin,build/pkg}
cp "$ROOT"/server/*.sh "$APP_ROOT/bin/"
cp "$SELFHOST_DIR/build-and-deploy.sh" "$APP_ROOT/bin/"
chmod +x "$APP_ROOT"/bin/*.sh
write_conf "$GOOD_BUILD"

check "deploy.sh 可执行" "[[ -x '$APP_ROOT/bin/deploy.sh' ]]"
check "build-and-deploy.sh 可执行" "[[ -x '$APP_ROOT/bin/build-and-deploy.sh' ]]"
check "配置文件就位（在 APP_ROOT，不在 bin/）" "[[ -f '$APP_ROOT/deploy.conf' ]] && [[ ! -f '$APP_ROOT/bin/deploy.conf' ]]"

# 直接验证配置能被加载（这是之前漏掉的真实 bug）
conf_probe="$(bash -c "APP_ROOT='$APP_ROOT'; \
  for c in \"\$APP_ROOT/deploy.conf\" '$APP_ROOT/bin/deploy.conf' '$APP_ROOT/bin/../deploy.conf'; do
    [[ -f \"\$c\" ]] && { echo \"FOUND:\$c\"; break; }; done")"
check "从 bin/ 能回溯找到 APP_ROOT/deploy.conf" "echo '$conf_probe' | grep -q 'deploy.conf'"

# ---------- 2. 裸仓库 + 钩子 ----------
step "2. 建裸仓库并安装钩子"
mkdir -p "$GIT_BASE"
git init --bare "$REPO" >/dev/null 2>&1
HOOK="$REPO/hooks/post-receive"
{
  cat <<HEADER
#!/usr/bin/env bash
APP_ROOT="$APP_ROOT"
DEPLOY_TOOL_DIR="$APP_ROOT/bin"
LOG_FILE="$LOG"
HEADER
  sed -n '/^set -uo pipefail/,$p' "$SELFHOST_DIR/post-receive.template"
} > "$HOOK"
chmod +x "$HOOK"
check "钩子已安装" "[[ -x '$HOOK' ]]"
check "钩子语法正确" "bash -n '$HOOK'"

# ---------- 3. 造项目并首次 push ----------
step "3. 造项目仓库并首次 push"
SRC="$WORK/src"
mkdir -p "$SRC/src" "$SRC/ci"
cd "$SRC" || exit 1
git init -q
git config user.email t@t.t
git config user.name t
git config commit.gpgsign false
git config core.autocrlf false
echo "hello v1" > src/index.html
cp "$ROOT/ci/package.sh" ci/package.sh
echo "test project" > README.md
git add -A && git commit -qm "v1"
git remote add deploy "$REPO"

if git push -q deploy HEAD:refs/heads/main 2>/dev/null; then
  ok "push 返回成功"
else
  bad "push 失败"
fi

echo "  等待后台构建部署完成……"
for _ in $(seq 1 60); do
  [[ -f "$APP_ROOT/.state/last_deploy_id" ]] && break
  sleep 1
done

check "钩子写入日志" "grep -q '已在后台启动构建部署' '$LOG'"
check "配置被加载（日志无'未找到 deploy.conf'）" "! grep -q '未找到 deploy.conf' '$LOG'"
check "执行了 BUILD_CMD（日志有构建行）" "grep -q '构建：' '$LOG'"
check "产生了部署记录" "[[ -f '$APP_ROOT/.state/last_deploy_id' ]]"
check "current 软链存在" "[[ -L '$APP_ROOT/current' ]]"
check "产物是构建后的 dist（含 index.html）" "[[ -f '$APP_ROOT/current/app/index.html' ]]"
check "产物内容正确" "grep -q 'hello v1' '$APP_ROOT/current/app/index.html'"
check "BUILD_CMD 生效（生成 BUILT.txt）" "[[ -f '$APP_ROOT/current/app/BUILT.txt' ]]"
check "产物不含源码目录（说明打包的是 dist 而非整棵树）" "[[ ! -d '$APP_ROOT/current/app/src' ]]"
check "发布目录含清单" "[[ -f \"\$(readlink -f '$APP_ROOT/current')/.deploy-manifest.json\" ]]"

EXPECTED_COMMIT="$(git -C "$SRC" rev-parse HEAD)"
check "清单 commit 与 push 一致" \
  "grep -q \"\\\"commit\\\": \\\"$EXPECTED_COMMIT\\\"\" \"\$(readlink -f '$APP_ROOT/current')/.deploy-manifest.json\""
check "日志显示部署完成" "grep -q '部署完成' '$LOG'"
check "构建目录数受控" "[[ \$(find '$APP_ROOT/build' -mindepth 1 -maxdepth 1 -type d ! -name pkg | wc -l) -le 3 ]]"
check "部署日志不重复（tee 与 stdout 未冲同一文件）" \
  "[[ \$(grep -c 'selftest 校验包' '$LOG') -le 2 ]]"

# ---------- 4. 构建失败不改线上 ----------
step "4. 构建失败时线上版本不变"
V1_TARGET="$(readlink -f "$APP_ROOT/current")"
V1_ID="$(cat "$APP_ROOT/.state/last_deploy_id")"

write_conf "exit 7"   # 故意失败
cd "$SRC" || exit 1
echo "hello v2-broken" > src/index.html
git add -A && git commit -qm "v2 broken build"
git push -q deploy HEAD:refs/heads/main 2>/dev/null

echo "  等待失败流程结束……"
for _ in $(seq 1 40); do
  grep -q '构建失败' "$LOG" && break
  sleep 1
done

check "current 未改变" "[[ \"\$(readlink -f '$APP_ROOT/current')\" == '$V1_TARGET' ]]"
check "部署记录未变" "[[ \"\$(cat '$APP_ROOT/.state/last_deploy_id')\" == '$V1_ID' ]]"
check "日志记录了构建失败" "grep -q '构建失败' '$LOG'"
check "线上内容仍是 v1" "grep -q 'hello v1' '$APP_ROOT/current/app/index.html'"

# ---------- 5. 正常新版本应切换 ----------
step "5. 推送新版本，应完成切换"
write_conf "$GOOD_BUILD"
ID_BEFORE_V3="$(cat "$APP_ROOT/.state/last_deploy_id")"
echo "hello v3" > src/index.html
git add -A && git commit -qm "v3 good"
git push -q deploy HEAD:refs/heads/main 2>/dev/null

# 等部署真正结束：不能只看页面内容（内容在切换时就变了，
# 但 last_deploy_id 是 deploy.sh 最后一步才写的）。否则后续步骤会读到半截状态。
for _ in $(seq 1 60); do
  [[ "$(cat "$APP_ROOT/.state/last_deploy_id" 2>/dev/null)" != "$ID_BEFORE_V3" ]] && break
  sleep 1
done

check "完成了一次新部署（last_deploy_id 已更新）" \
  "[[ \"\$(cat '$APP_ROOT/.state/last_deploy_id')\" != '$ID_BEFORE_V3' ]]"
check "current 已切换" "[[ \"\$(readlink -f '$APP_ROOT/current')\" != '$V1_TARGET' ]]"
check "线上内容为 v3" "grep -q 'hello v3' '$APP_ROOT/current/app/index.html'"
check "旧版本仍在（可回滚）" "[[ -d '$V1_TARGET' ]]"
check "previous 指向 v1（回滚目标）" \
  "grep -q 'hello v1' \"\$(cat '$APP_ROOT/.state/previous')/app/index.html\""

# ---------- 6. 回滚 ----------
step "6. rollback.sh 回滚"
# rollback.sh 需要 APP_ROOT/APP_NAME 才能定位 .state 与 releases，
# 不传会退化到默认 /opt/app（这正是之前测试误报的原因）。
APP_ROOT="$APP_ROOT" APP_NAME="$APP_NAME" SERVICE_NAME="$SERVICE_NAME" HEALTH_CMD=true \
  bash "$APP_ROOT/bin/rollback.sh" >"$WORK/rb.log" 2>&1
rc=$?
check "rollback 成功（退出码 $rc）" "[[ $rc -eq 0 ]]"
check "回滚后内容为 v1" "grep -q 'hello v1' '$APP_ROOT/current/app/index.html'"
check "previous 已交换（可再回滚）" "[[ -f '$APP_ROOT/.state/previous' ]]"

# ---------- 7. 非部署分支不触发 ----------
step "7. 非部署分支不触发部署"
before="$(cat "$APP_ROOT/.state/last_deploy_id" 2>/dev/null || echo none)"
cd "$SRC" || exit 1
git push -q deploy HEAD:refs/heads/feature 2>/dev/null
# 钩子会立即写"不是部署分支"，等它落盘即可（不需要等构建）
for _ in $(seq 1 30); do
  grep -q '不是部署分支' "$LOG" && break
  sleep 1
done
sleep 2   # 再留一点余量，确保没有意外的后台任务
after="$(cat "$APP_ROOT/.state/last_deploy_id" 2>/dev/null || echo none)"
check "部署记录未变化" "[[ '$before' == '$after' ]]"
check "日志说明分支被跳过" "grep -q '不是部署分支' '$LOG'"

printf '\n\033[1m结果：%d 通过，%d 失败\033[0m\n' "$PASS" "$FAIL"
printf '工作目录：%s（KEEP_WORK=1 保留）\n' "$WORK"
[[ "$FAIL" -eq 0 ]]
