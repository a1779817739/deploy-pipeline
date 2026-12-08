#!/usr/bin/env bash
#
# package.sh — 把构建产物打成可部署的 tar.gz，输出稳定、可复现。
#
# 包结构（固定约定，deploy.sh 依赖它）：
#   ./app/...                 产物内容（jar / dist / 二进制，原样放进 app/）
#   ./.deploy-manifest.json   版本、commit、构建环境
#
# 服务器上对应的路径：
#   /opt/app/current        -> releases/<id>        （发布目录）
#   /opt/app/current/app    -> 应用主目录            （systemd 的 WorkingDirectory）
#
# 输出：$OUT_DIR/<APP_NAME>-<VERSION>.tar.gz
#
set -euo pipefail

APP_NAME="${APP_NAME:-app}"
ARTIFACT_PATH="${ARTIFACT_PATH:?ARTIFACT_PATH 未设置（构建产物路径）}"
OUT_DIR="${OUT_DIR:-dist-pkg}"

COMMIT="${GIT_COMMIT:-${CI_COMMIT_SHA:-$(git rev-parse HEAD 2>/dev/null || echo unknown)}}"
BRANCH="${GIT_BRANCH:-${CI_COMMIT_REF_NAME:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)}}"
SHORT="$(printf '%s' "$COMMIT" | cut -c1-7)"
VERSION="${VERSION:-$(date -u '+%Y%m%d-%H%M%S')-${SHORT}}"
BUILT_AT="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

# 构建来源（GitHub Actions / GitLab CI 各有不同变量，都没有就留空）
BUILD_URL="${BUILD_URL:-}"
if [[ -z "$BUILD_URL" ]]; then
  if [[ -n "${GITHUB_REPOSITORY:-}" && -n "${GITHUB_RUN_ID:-}" ]]; then
    BUILD_URL="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
  elif [[ -n "${CI_PIPELINE_URL:-}" ]]; then
    BUILD_URL="$CI_PIPELINE_URL"
  fi
fi

[[ -e "$ARTIFACT_PATH" ]] || { echo "✗ 构建产物不存在：$ARTIFACT_PATH" >&2; exit 1; }

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/app"

if [[ -d "$ARTIFACT_PATH" ]]; then
  cp -a "$ARTIFACT_PATH"/. "$STAGE/app"/
else
  base="$(basename "$ARTIFACT_PATH")"
  cp -a "$ARTIFACT_PATH" "$STAGE/app/$base"
  # 版本化文件名额外挂一个稳定软链，systemd 单元不用随版本改
  case "$base" in
    *.jar) ( cd "$STAGE/app" && ln -sfn "$base" "${APP_NAME}.jar" ) ;;
  esac
fi

# 清单：值做基础 JSON 转义，不引入 jq
json_escape() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }

cat > "$STAGE/.deploy-manifest.json" <<EOF
{
  "app": "$(json_escape "$APP_NAME")",
  "version": "$(json_escape "$VERSION")",
  "commit": "$(json_escape "$COMMIT")",
  "short_commit": "$(json_escape "$SHORT")",
  "branch": "$(json_escape "$BRANCH")",
  "built_at": "$(json_escape "$BUILT_AT")",
  "build_url": "$(json_escape "$BUILD_URL")"
}
EOF

mkdir -p "$OUT_DIR"
PKG="$OUT_DIR/${APP_NAME}-${VERSION}.tar.gz"

# --owner/--group 归零：避免 CI 跑批用户的 uid 进服务器
# --mtime 固定：同样的产物重复打包得到同样的字节（便于校验）
tar --numeric-owner --owner=0 --group=0 \
    --sort=name --mtime="${SOURCE_DATE_EPOCH:-$(date -u '+%Y-%m-%dT%H:%M:%SZ')}" \
    -czf "$PKG" -C "$STAGE" .

echo "==> 打包完成：$PKG"
echo "    大小：$(du -h "$PKG" | cut -f1)"
echo "    sha256：$(sha256sum "$PKG" | cut -d' ' -f1)"
echo "    内容（前 20 项）："
tar -tzf "$PKG" | head -n 20 | sed 's/^/      /'

# 供下游步骤读取
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "package=$PKG"
    echo "version=$VERSION"
    echo "artifact_name=${APP_NAME}-${VERSION}.tar.gz"
  } >> "$GITHUB_OUTPUT"
fi
printf '%s\n' "$PKG" > "${OUT_DIR}/.pkg-path"
