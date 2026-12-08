#!/usr/bin/env bash
#
# test-local-deploy.sh — 验证 local/deploy-here.sh 的完整流程。
#
# 没有真实服务器时，用假的 ssh / scp 把"服务器"映射到一个临时目录，
# 从而真实验证：构建、打包、上传、sha256 校验、远端脚本参数传递、部署结果。
#
# 用法：bash local/test-local-deploy.sh
#
set -uo pipefail

LOCAL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$LOCAL_DIR/.." && pwd)"
WORK="$(mktemp -d)"
export MSYS="${MSYS:-winsymlinks:native}"

SERVER_ROOT="$WORK/server"          # 模拟服务器的 /opt/myapp
PROJECT="$WORK/project"             # 模拟你的代码目录
FAKEBIN="$WORK/fakebin"

PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); printf '  \033[32m✓\033[0m %s\n' "$*"; }
bad()  { FAIL=$((FAIL+1)); printf '  \033[31m✗\033[0m %s\n' "$*"; }
check(){ if eval "$2"; then ok "$1"; else bad "$1  [$2]"; fi; }
step() { printf '\n\033[36m== %s ==\033[0m\n' "$*"; }

cleanup() { [[ -n "${KEEP_WORK:-}" ]] || rm -rf "$WORK"; }
trap cleanup EXIT

# ---------- 0. 造假的 ssh / scp ----------
step "0. 搭建模拟环境"
mkdir -p "$FAKEBIN" "$SERVER_ROOT" "$PROJECT"

# 假 ssh：剥掉选项与目标，把剩下的命令就地执行，stdin 原样传递
cat > "$FAKEBIN/ssh" <<FAKESSH
#!/usr/bin/env bash
# 记录调用便于断言
echo "ssh \$*" >> "$WORK/calls.log"
while [[ \$# -gt 0 && "\$1" == -* ]]; do
  case "\$1" in
    -p|-i|-o) shift 2 ;;
    *) shift ;;
  esac
done
[[ \$# -gt 0 ]] && shift    # target
exec "\$@"
FAKESSH

# 假 scp：把 user@host:/abs/path 落到本机同一绝对路径
cat > "$FAKEBIN/scp" <<FAKESCP
#!/usr/bin/env bash
echo "scp \$*" >> "$WORK/calls.log"
args=()
while [[ \$# -gt 0 ]]; do
  case "\$1" in
    -P|-i|-o) shift 2 ;;
    -*) shift ;;
    *) args+=("\$1"); shift ;;
  esac
done
SRC="\${args[0]}"; DST="\${args[1]}"
# 目标形如 user@host:/abs/path。模拟环境与"服务器"共享同一文件系统根，
# 所以去掉 user@host: 前缀后直接用该绝对路径（不要再拼 SERVER_ROOT，否则路径翻倍）。
path="\${DST#*:}"
[[ -f "\$SRC" ]] || { echo "scp: 源文件不存在：\$SRC" >&2; exit 1; }
mkdir -p "\$(dirname "\$path")"
cp "\$SRC" "\$path"
FAKESCP

chmod +x "$FAKEBIN/ssh" "$FAKEBIN/scp"
export PATH="$FAKEBIN:$PATH"
check "假 ssh 可用" "command -v ssh | grep -q '$FAKEBIN'"

# ---------- 1. 造一个"服务器" ----------
step "1. 初始化模拟服务器"
APP_NAME=myapp
APP_ROOT="$SERVER_ROOT"
mkdir -p "$APP_ROOT"/{releases/.incoming,shared,.state,bin}
cp "$ROOT"/server/*.sh "$APP_ROOT/bin/"
chmod +x "$APP_ROOT"/bin/*.sh
cat > "$APP_ROOT/pipeline.env" <<EOF
APP_NAME=$APP_NAME
APP_ROOT=$APP_ROOT
SERVICE_NAME=myapp
HEALTH_METHOD=cmd
HEALTH_CMD=true
HEALTH_RETRIES=2
HEALTH_INTERVAL=1
KEEP_RELEASES=3
LOG_FILE=$WORK/server-deploy.log
EOF
check "服务器目录就绪" "[[ -x '$APP_ROOT/bin/deploy.sh' ]]"

# ---------- 2. 造一个"项目" ----------
step "2. 准备项目与 deploy.env"
cd "$PROJECT" || exit 1
git init -q 2>/dev/null || true
git config user.email t@t.t 2>/dev/null || true
git config user.name t 2>/dev/null || true
git config commit.gpgsign false 2>/dev/null || true
mkdir -p src
echo "hello v1" > src/index.html
git add -A 2>/dev/null && git commit -qm init 2>/dev/null || true

# 项目里带上 ci/package.sh（deploy-here.sh 会找它）
mkdir -p ci
cp "$ROOT/ci/package.sh" ci/package.sh

cat > deploy.env <<EOF
APP_NAME=$APP_NAME
APP_ROOT=$APP_ROOT
SERVICE_NAME=myapp
SSH_HOST=fakehost
SSH_PORT=22
SSH_USER=deployer
SSH_KEY=
STRICT_HOST_KEY=accept-new
BUILD_CMD='mkdir -p dist && cp -r src/. dist/ && echo built > dist/BUILT.txt'
ARTIFACT_PATH=dist
OUT_DIR=$PROJECT/dist-pkg
EOF
check "deploy.env 已生成" "[[ -f '$PROJECT/deploy.env' ]]"

# ---------- 3. 只构建 ----------
step "3. build 子命令（只构建不部署）"
bash "$LOCAL_DIR/deploy-here.sh" build > "$WORK/build-only.log" 2>&1
rc=$?
check "build 退出码 0（实际 $rc）" "[[ $rc -eq 0 ]]"
check "产出了 tar.gz" "ls '$PROJECT'/dist-pkg/*.tar.gz >/dev/null 2>&1"
check "未上传任何东西" "[[ -z \"\$(ls -A '$APP_ROOT/releases/.incoming')\" ]]"

# ---------- 4. 完整部署 ----------
step "4. 完整部署（构建+打包+上传+远端部署）"
bash "$LOCAL_DIR/deploy-here.sh" > "$WORK/full.log" 2>&1
rc=$?
check "部署退出码 0（实际 $rc）" "[[ $rc -eq 0 ]]"
check "current 软链存在" "[[ -L '$APP_ROOT/current' ]]"
check "产物落在 current/app" "[[ -f '$APP_ROOT/current/app/index.html' ]]"
check "内容正确" "grep -q 'hello v1' '$APP_ROOT/current/app/index.html'"
check "BUILD_CMD 生效" "[[ -f '$APP_ROOT/current/app/BUILT.txt' ]]"
check "incoming 已清空（包被消费）" "[[ -z \"\$(ls -A '$APP_ROOT/releases/.incoming')\" ]]"
check "manifest 含 commit" "grep -q '\"commit\"' \"\$(readlink -f '$APP_ROOT/current')/.deploy-manifest.json\""
check "调用了 ssh 和 scp" "grep -q '^ssh ' '$WORK/calls.log' && grep -q '^scp ' '$WORK/calls.log'"

# ---------- 5. dry-run 不切换 ----------
step "5. --dry-run 不改变线上版本"
BEFORE="$(readlink -f "$APP_ROOT/current")"
echo "hello v2" > src/index.html
bash "$LOCAL_DIR/deploy-here.sh" --dry-run > "$WORK/dry.log" 2>&1
rc=$?
check "dry-run 退出码 0（实际 $rc）" "[[ $rc -eq 0 ]]"
check "current 未改变" "[[ \"\$(readlink -f '$APP_ROOT/current')\" == '$BEFORE' ]]"
check "线上仍是 v1" "grep -q 'hello v1' '$APP_ROOT/current/app/index.html'"

# ---------- 6. 正常部署新版本 ----------
step "6. 部署新版本"
bash "$LOCAL_DIR/deploy-here.sh" > "$WORK/v2.log" 2>&1
rc=$?
check "部署退出码 0（实际 $rc）" "[[ $rc -eq 0 ]]"
check "current 已切换" "[[ \"\$(readlink -f '$APP_ROOT/current')\" != '$BEFORE' ]]"
check "线上内容为 v2" "grep -q 'hello v2' '$APP_ROOT/current/app/index.html'"
check "旧版本仍保留" "[[ -d '$BEFORE' ]]"

# ---------- 7. 构建失败不部署 ----------
step "7. 构建失败时服务器不受影响"
CURRENT_NOW="$(readlink -f "$APP_ROOT/current")"
sed -i.bak "s|^BUILD_CMD=.*|BUILD_CMD='exit 9'|" deploy.env
bash "$LOCAL_DIR/deploy-here.sh" > "$WORK/failbuild.log" 2>&1
rc=$?
check "构建失败退出码非 0（实际 $rc）" "[[ $rc -ne 0 ]]"
check "current 未改变" "[[ \"\$(readlink -f '$APP_ROOT/current')\" == '$CURRENT_NOW' ]]"
check "日志说明构建失败" "grep -q '构建失败' '$WORK/failbuild.log'"
mv deploy.env.bak deploy.env 2>/dev/null || true

# ---------- 8. 配置漂移必须报错 ----------
step "8. APP_ROOT 与服务器 pipeline.env 不一致时报错"
sed -i.bak "s|^APP_ROOT=.*|APP_ROOT=$WORK/wrong-root|" deploy.env
bash "$LOCAL_DIR/deploy-here.sh" > "$WORK/drift.log" 2>&1
rc=$?
check "漂移时退出码非 0（实际 $rc）" "[[ $rc -ne 0 ]]"
mv deploy.env.bak deploy.env 2>/dev/null || true

# ---------- 9. 缺配置时明确报错 ----------
step "9. 缺少关键配置时快速失败"
( cd "$PROJECT" && APP_NAME= SSH_HOST= bash "$LOCAL_DIR/deploy-here.sh" --env /dev/null \
  > "$WORK/noconf.log" 2>&1 )
rc=$?
check "缺 APP_NAME 时报错（退出码 $rc）" "[[ $rc -ne 0 ]]"

printf '\n\033[1m结果：%d 通过，%d 失败\033[0m\n' "$PASS" "$FAIL"
printf '工作目录：%s（KEEP_WORK=1 保留）\n' "$WORK"
[[ "$FAIL" -eq 0 ]]
