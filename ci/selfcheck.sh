#!/usr/bin/env bash
# 本地语法与静态检查（Git Bash / Linux 均可运行）
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

fail=0
files=(
  server/deploy.sh server/healthcheck.sh server/rollback.sh server/install-server.sh
  server/tomcat/tc-restart.sh
  ci/build.sh ci/package.sh ci/remote-deploy.sh
  local/deploy-here.sh local/bootstrap.sh local/test-local-deploy.sh
  selfhost/build-and-deploy.sh selfhost/install-selfhost.sh
  selfhost/post-receive.template
)

echo "== bash -n =="
for f in "${files[@]}"; do
  if out=$(bash -n "$f" 2>&1); then
    printf '  OK    %s\n' "$f"
  else
    printf '  FAIL  %s\n%s\n' "$f" "$out"
    fail=1
  fi
done

echo
echo "== shellcheck =="
if command -v shellcheck >/dev/null 2>&1; then
  shellcheck -S warning -x "${files[@]}" || fail=1
else
  echo "  (未安装 shellcheck，跳过)"
fi

echo
echo "== Python 语法 =="
PY=""
for cand in python3 python; do
  command -v "$cand" >/dev/null 2>&1 && { PY="$cand"; break; }
done
if [[ -n "$PY" ]]; then
  for f in selfhost/webhook-server.py selfhost/test-webhook.py selfhost/test-webhook-e2e.py; do
    if out=$("$PY" -m py_compile "$f" 2>&1); then
      printf '  OK    %s\n' "$f"
    else
      printf '  FAIL  %s\n%s\n' "$f" "$out"
      fail=1
    fi
  done
else
  echo "  (未找到 python，跳过)"
fi

echo
echo "== 模板占位符检查 =="
for f in server/systemd/app.service server/sudoers/deployer server/nginx/app.conf selfhost/systemd/webhook.service; do
  printf '  %-38s 占位符: %s\n' "$f" "$(grep -o '@[A-Z_]*@' "$f" | sort -u | tr '\n' ' ')"
done

echo
echo "== 退出码：$fail =="
exit "$fail"
