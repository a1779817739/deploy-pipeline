#!/usr/bin/env python3
"""
webhook-server.py — 方案 B：服务器自建 webhook 接收器。

和方案 A（push 到本机裸仓库）的区别：
  - 代码仍托管在 GitHub / Gitee / 自建 GitLab
  - 平台只发一个 HTTP 请求，构建和部署都在你自己的服务器上完成
  - 适合"代码想放 GitHub，但不想用 GitHub Actions"的场景

两种模式（MODE）：
  webhook  平台推送 webhook → 校验签名 → 拉代码 → 构建 → 部署
  poll     定时 git fetch，发现新提交就部署（不需要平台配 webhook）

只用 Python 3 标准库，无第三方依赖。

用法：
  python3 webhook-server.py                # 读 ./deploy.conf 或环境变量
  MODE=poll python3 webhook-server.py
"""
import hashlib
import hmac
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- 配置


def load_conf(paths=None):
    """从 deploy.conf（shell 语法 KEY=VALUE）加载配置，环境变量优先。"""
    paths = paths or [
        os.environ.get("DEPLOY_CONF", ""),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy.conf"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "deploy.conf"),
        "/opt/app/deploy.conf",
    ]
    conf = {}
    for p in paths:
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip()
                    # 去掉包裹的引号
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                        v = v[1:-1]
                    conf[k] = v
            break
    # 环境变量覆盖配置文件
    for k in list(conf) + [
        "MODE", "LISTEN_PORT", "LISTEN_ADDR", "WEBHOOK_SECRET", "DEPLOY_BRANCH",
        "REMOTE_URL", "APP_ROOT", "APP_NAME", "POLL_INTERVAL", "MAX_BODY", "SHELL_BIN",
    ]:
        if k in os.environ:
            conf[k] = os.environ[k]
    return conf


CONF = load_conf()
MODE = CONF.get("MODE", "webhook")
LISTEN_PORT = int(CONF.get("LISTEN_PORT", "9000"))
LISTEN_ADDR = CONF.get("LISTEN_ADDR", "127.0.0.1")
WEBHOOK_SECRET = CONF.get("WEBHOOK_SECRET", "")
DEPLOY_BRANCH = CONF.get("DEPLOY_BRANCH", "main")
REMOTE_URL = CONF.get("REMOTE_URL", "")
APP_ROOT = CONF.get("APP_ROOT", "/opt/app")
APP_NAME = CONF.get("APP_NAME", "app")
POLL_INTERVAL = int(CONF.get("POLL_INTERVAL", "60"))
MAX_BODY = int(CONF.get("MAX_BODY", str(1024 * 1024)))

STATE_DIR = os.path.join(APP_ROOT, ".state")
LOG_FILE = os.path.join(STATE_DIR, "webhook.log")
TOOL = os.path.join(APP_ROOT, "bin", "build-and-deploy.sh")
# 执行部署脚本用的 shell。Linux 上就是 bash；
# Windows 上默认的 "bash" 是 WSL 占位程序，需要指向 Git Bash。
# 可用 SHELL_BIN 覆盖（例如 SHELL_BIN=/usr/bin/bash）。
SHELL = CONF.get("SHELL_BIN") or os.environ.get("SHELL_BIN") or "bash"

_lock = threading.Lock()


def log(msg):
    """写日志。必须永不抛异常：日志失败不能拖垮 webhook。"""
    line = "[%s] webhook %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        print(line, flush=True)
    except (UnicodeEncodeError, OSError):
        # 非 UTF-8 终端（如 GBK 控制台）打印中文/符号会炸，降级成可编码形式
        try:
            enc = sys.stdout.encoding or "utf-8"
            print(line.encode(enc, "replace").decode(enc, "replace"), flush=True)
        except Exception:  # noqa: BLE001
            pass
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- 部署触发


def fetch_mirror(repo, branch, rev=None):
    """确保镜像里有目标提交。webhook 模式常见问题：平台先发请求，
    镜像里还没有那个 commit，直接部署会失败。这里先按需 fetch 一次。"""
    has = subprocess.run(
        ["git", "--git-dir", repo, "cat-file", "-e", rev + "^{commit}"],
        capture_output=True,
    )
    if has.returncode == 0:
        return True

    if not REMOTE_URL:
        log("[!] 镜像缺少提交 %s，且未配置 REMOTE_URL，无法自动拉取" % rev[:7])
        return False

    log("镜像缺少提交 %s，尝试 fetch" % rev[:7])
    r = subprocess.run(
        ["git", "--git-dir", repo, "fetch", "-q", "origin",
         "+refs/heads/%s:refs/heads/%s" % (branch, branch)],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        log("[!] fetch 失败：%s" % (r.stderr.strip()[:200] or "未知原因"))
        return False

    has = subprocess.run(
        ["git", "--git-dir", repo, "cat-file", "-e", rev + "^{commit}"],
        capture_output=True,
    )
    if has.returncode != 0:
        log("[!] fetch 后仍找不到提交 %s（可能不是该分支的提交）" % rev[:7])
        return False
    return True


def trigger_deploy(rev, branch):
    """后台启动构建部署，立刻返回（平台要求秒级响应）。"""
    if not (os.path.isfile(TOOL) and os.access(TOOL, os.X_OK)):
        log("[!] 缺少可执行文件 %s" % TOOL)
        return False

    # repo 参数：build-and-deploy.sh <repo> <rev> <branch>
    repo = os.path.join(STATE_DIR, "mirror.git")
    if not os.path.isdir(repo):
        log("[!] 镜像仓库不存在 %s（先运行一次 poll 或手动 clone --bare）" % repo)
        return False

    # 提交必须在镜像里，否则构建必然失败
    if not fetch_mirror(repo, branch, rev):
        return False

    cmd = [SHELL, TOOL, repo, rev, branch]
    log("触发构建部署：%s %s" % (branch, rev[:7]))
    try:
        with open(os.path.join(STATE_DIR, "deploy-trigger.log"), "a", encoding="utf-8") as out:
            subprocess.Popen(
                cmd,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # 脱离会话，webhook 退出也不影响
                close_fds=True,
            )
        return True
    except OSError as e:
        log("✗ 启动部署失败：%s" % e)
        return False


# ---------------------------------------------------------------- 轮询模式


def run_poll():
    if not REMOTE_URL:
        log("✗ MODE=poll 需要 REMOTE_URL")
        sys.exit(1)

    repo = os.path.join(STATE_DIR, "mirror.git")
    os.makedirs(STATE_DIR, exist_ok=True)

    if not os.path.isdir(repo):
        log("初始化镜像仓库：%s" % repo)
        r = subprocess.run(
            ["git", "clone", "--bare", REMOTE_URL, repo],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            log("✗ 克隆失败：%s" % r.stderr.strip())
            sys.exit(1)

    log("开始轮询（每 %ss）：%s 分支 %s" % (POLL_INTERVAL, REMOTE_URL, DEPLOY_BRANCH))
    marker = os.path.join(STATE_DIR, "last_built_commit")

    while True:
        try:
            r = subprocess.run(
                ["git", "--git-dir", repo, "fetch", "-q", "origin",
                 "+refs/heads/%s:refs/heads/%s" % (DEPLOY_BRANCH, DEPLOY_BRANCH)],
                capture_output=True, text=True,
            )
            if r.returncode != 0:
                log("fetch 失败，%ss 后重试：%s" % (POLL_INTERVAL, r.stderr.strip()[:200]))
            else:
                head = subprocess.run(
                    ["git", "--git-dir", repo, "rev-parse", "refs/heads/%s" % DEPLOY_BRANCH],
                    capture_output=True, text=True,
                ).stdout.strip()
                last = ""
                if os.path.isfile(marker):
                    with open(marker, encoding="utf-8") as f:
                        last = f.read().strip()
                if head and head != last:
                    log("发现新提交：%s（上次 %s）" % (head[:7], last[:7] or "<无>"))
                    if trigger_deploy(head, DEPLOY_BRANCH):
                        with open(marker, "w", encoding="utf-8") as f:
                            f.write(head + "\n")
        except Exception as e:  # noqa: BLE001 轮询不能因单次异常退出
            log("轮询异常：%s" % e)
        time.sleep(POLL_INTERVAL)


# ---------------------------------------------------------------- HTTP 模式


def verify_signature(headers, body):
    """返回 (是否通过, 原因)。支持 GitHub HMAC 与 GitLab token。"""
    if not WEBHOOK_SECRET:
        return True, "未配置 WEBHOOK_SECRET，跳过校验"

    gl_token = headers.get("X-Gitlab-Token")
    if gl_token is not None:
        if hmac.compare_digest(gl_token, WEBHOOK_SECRET):
            return True, "GitLab token 通过"
        return False, "GitLab token 不匹配"

    sig = headers.get("X-Hub-Signature-256") or headers.get("X-Hub-Signature")
    if not sig:
        return False, "缺少签名头"
    if "=" not in sig:
        return False, "签名格式错误"
    algo, digest = sig.split("=", 1)
    algo_map = {"sha256": hashlib.sha256, "sha1": hashlib.sha1}
    if algo not in algo_map:
        return False, "不支持的签名算法：%s" % algo
    expected = hmac.new(WEBHOOK_SECRET.encode(), body, algo_map[algo]).hexdigest()
    if hmac.compare_digest(expected, digest):
        return True, "HMAC 通过"
    return False, "HMAC 不匹配"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "deploy-webhook/1.0"

    def log_message(self, fmt, *args):  # 静默默认访问日志，用我们自己的
        pass

    def _send(self, code, text):
        data = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def do_GET(self):
        if self.path.rstrip("/") in ("/health", ""):
            # 健康检查顺带返回当前部署版本，便于监控
            cur = os.path.join(APP_ROOT, "current")
            target = os.path.realpath(cur) if os.path.islink(cur) else "<未部署>"
            self._send(200, "ok\ncurrent=%s\n" % target)
        else:
            self._send(404, "not found")

    def do_POST(self):
        path = self.path.rstrip("/") or "/"
        if path not in ("/deploy", "/"):
            self._send(404, "not found")
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send(400, "bad content-length")
            return

        if length > MAX_BODY:
            log("✗ 请求体过大：%s > %s" % (length, MAX_BODY))
            self._send(413, "payload too large")
            return

        body = self.rfile.read(length) if length else b""

        ok, why = verify_signature(self.headers, body)
        if not ok:
            log("✗ 拒绝请求：%s（来源 %s）" % (why, self.client_address[0]))
            self._send(403, "forbidden: %s" % why)
            return

        event = self.headers.get("X-GitHub-Event") or self.headers.get("X-Gitlab-Event") or "?"
        payload = {}
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            # 解析不了就用正则兜底（某些平台字段结构不同）
            text = body.decode("utf-8", "replace")
            m_ref = re.search(r'"ref"\s*:\s*"([^"]+)"', text)
            m_after = re.search(r'"after"\s*:\s*"([0-9a-fA-F]+)"', text)
            payload = {
                "ref": m_ref.group(1) if m_ref else "",
                "after": m_after.group(1) if m_after else "",
            }

        ref = payload.get("ref") or ""
        after = payload.get("after") or (payload.get("checkout_sha") or "")
        # GitLab 的 push 事件用 ref + after；ping 事件没有 ref
        log("收到事件=%s ref=%s after=%s 校验=%s" % (event, ref, after[:7] or "-", why))

        if not ref:
            self._send(200, "ignored: no ref (可能是 ping 事件)")
            return

        if ref != "refs/heads/%s" % DEPLOY_BRANCH:
            log("分支 %s 不是 %s，忽略" % (ref, DEPLOY_BRANCH))
            self._send(200, "ignored: branch %s" % ref)
            return

        if not after or re.fullmatch(r"0+", after):
            log("无有效提交（可能是删除分支），忽略")
            self._send(200, "ignored: no commit")
            return

        # 先回 200 再部署：平台通常要求 10 秒内响应
        self._send(200, "accepted %s" % after[:7])
        if not _lock.acquire(blocking=False):
            log("! 已有部署在进行，本次跳过（提交 %s）" % after[:7])
            return
        try:
            trigger_deploy(after, DEPLOY_BRANCH)
        finally:
            _lock.release()


def run_server():
    if LISTEN_ADDR == "0.0.0.0":
        log("! 正在监听 0.0.0.0，请务必放在 Nginx 后面并启用 HTTPS")
    if not WEBHOOK_SECRET:
        log("! 未配置 WEBHOOK_SECRET，任何人都能触发部署（生产环境必须配置）")

    log("监听 http://%s:%s/deploy （分支 %s）" % (LISTEN_ADDR, LISTEN_PORT, DEPLOY_BRANCH))
    srv = ThreadingHTTPServer((LISTEN_ADDR, LISTEN_PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("收到中断，退出")
        srv.shutdown()


def main():
    if MODE == "poll":
        run_poll()
    elif MODE == "webhook":
        run_server()
    else:
        log("未知 MODE：%s（可选 webhook / poll）" % MODE)
        sys.exit(1)


if __name__ == "__main__":
    main()
