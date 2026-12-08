#!/usr/bin/env python3
"""test-webhook-e2e.py — 真实启动 webhook 服务并发送 HTTP 请求，端到端验证。

覆盖：健康检查接口、路径白名单、方法限制、签名拒绝、非目标分支忽略、
以及"通过签名后确实触发了部署脚本"（用一个假的 build-and-deploy.sh 记录调用）。
"""
import hashlib
import hmac
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "webhook-server.py")

PASS = 0
FAIL = 0


def ok(m):
    global PASS
    PASS += 1
    print("  [OK]   " + m)


def bad(m):
    global FAIL
    FAIL += 1
    print("  [FAIL] " + m)


def check(name, cond, detail=""):
    if cond:
        ok(name)
    else:
        bad(name + (("  -> " + detail) if detail else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def post(url, body, headers):
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


work = tempfile.mkdtemp(prefix="wh-e2e-")
APP_ROOT = os.path.join(work, "opt", "app")
STATE = os.path.join(APP_ROOT, ".state")
os.makedirs(STATE)
os.makedirs(os.path.join(APP_ROOT, "bin"), exist_ok=True)

# 假的部署脚本：把收到的参数写进文件，便于断言
CALLS = os.path.join(work, "calls.log")
fake_tool = os.path.join(APP_ROOT, "bin", "build-and-deploy.sh")
with open(fake_tool, "w", encoding="utf-8") as f:
    f.write(
        "#!/usr/bin/env bash\n"
        'echo "$@" >> "%s"\n' % CALLS
    )
os.chmod(fake_tool, 0o755)

SECRET = "topsecret"
PORT = free_port()

conf = os.path.join(APP_ROOT, "deploy.conf")
with open(conf, "w", encoding="utf-8") as f:
    f.write(
        "MODE=webhook\n"
        "LISTEN_ADDR=127.0.0.1\n"
        "LISTEN_PORT=%d\n" % PORT +
        "DEPLOY_BRANCH=main\n"
        "WEBHOOK_SECRET=%s\n" % SECRET +
        "APP_ROOT=%s\n" % APP_ROOT
    )

# 需要镜像仓库（trigger_deploy 会检查它存在，并检查提交是否存在）
mirror = os.path.join(STATE, "mirror.git")
subprocess.run(["git", "init", "--bare", "-q", mirror], check=True)
# 造一个真实提交，让 webhook 收到的提交号在镜像里真实存在
tmp = os.path.join(work, "seed")
os.makedirs(tmp)
subprocess.run(["git", "init", "-q", tmp], check=True)
for k, v in (("user.email", "t@t.t"), ("user.name", "t"), ("commit.gpgsign", "false")):
    subprocess.run(["git", "-C", tmp, "config", k, v], check=True)
with open(os.path.join(tmp, "f.txt"), "w", encoding="utf-8") as f:
    f.write("seed\n")
subprocess.run(["git", "-C", tmp, "add", "-A"], check=True)
subprocess.run(["git", "-C", tmp, "commit", "-qm", "seed"], check=True)
REAL_SHA = subprocess.run(
    ["git", "-C", tmp, "rev-parse", "HEAD"], capture_output=True, text=True
).stdout.strip()
subprocess.run(["git", "-C", tmp, "push", "-q", mirror, "HEAD:refs/heads/main"], check=True)

env = dict(os.environ)
env["DEPLOY_CONF"] = conf
env["PYTHONIOENCODING"] = "utf-8"
# Windows 上默认 "bash" 是 WSL 占位程序，会直接失败；指向 Git Bash
if sys.platform == "win32":
    for cand in (
        r"D:\Git\bin\bash.exe",
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files (x86)\Git\bin\bash.exe",
    ):
        if os.path.isfile(cand):
            env["SHELL_BIN"] = cand
            break

proc = subprocess.Popen(
    [sys.executable, TARGET],
    env=env,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
    encoding="utf-8",
    errors="replace",
)

base = "http://127.0.0.1:%d" % PORT

# 等服务起来
ready = False
for _ in range(60):
    code, _body = get(base + "/health")
    if code == 200:
        ready = True
        break
    if proc.poll() is not None:
        break
    time.sleep(0.25)

print("== 0. 服务启动 ==")
if not ready:
    out = proc.stdout.read() if proc.stdout else ""
    bad("服务未能启动")
    print(out)
    proc.kill()
    sys.exit(1)
ok("服务已监听 %s" % base)

try:
    print()
    print("== 1. GET /health ==")
    code, body = get(base + "/health")
    check("/health 返回 200", code == 200, "code=%s" % code)
    check("/health 内容含 current", "current=" in body, body[:120])

    code, body = get(base + "/nope")
    check("未知路径返回 404", code == 404, "code=%s" % code)

    print()
    print("== 2. 方法限制 ==")
    code, body = get(base + "/deploy")
    check("GET /deploy 返回 404（只接受 POST）", code == 404, "code=%s body=%s" % (code, body[:80]))

    print()
    print("== 3. 签名校验 ==")
    body_ok = json.dumps({
        "ref": "refs/heads/main",
        "after": REAL_SHA,
    }).encode()

    code, _ = post(base + "/deploy", body_ok, {"Content-Type": "application/json"})
    check("无签名 → 403", code == 403, "code=%s" % code)

    wrong = "sha256=" + "0" * 64
    code, _ = post(base + "/deploy", body_ok,
                   {"Content-Type": "application/json", "X-Hub-Signature-256": wrong})
    check("错误签名 → 403", code == 403, "code=%s" % code)

    print()
    print("== 4. 非目标分支应被忽略 ==")
    body_other = json.dumps({"ref": "refs/heads/dev", "after": "b" * 40}).encode()
    sig = "sha256=" + hmac.new(SECRET.encode(), body_other, hashlib.sha256).hexdigest()
    code, resp = post(base + "/deploy", body_other, {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": sig,
        "X-GitHub-Event": "push",
    })
    check("非目标分支返回 200", code == 200, "code=%s" % code)
    check("响应说明被忽略", "ignored" in resp, resp[:120])

    print()
    print("== 5. 目标分支应触发部署 ==")
    if os.path.exists(CALLS):
        os.remove(CALLS)
    sig = "sha256=" + hmac.new(SECRET.encode(), body_ok, hashlib.sha256).hexdigest()
    code, resp = post(base + "/deploy", body_ok, {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": sig,
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": "test-1",
    })
    check("目标分支返回 200", code == 200, "code=%s" % code)
    check("响应说明已接收", "accepted" in resp, resp[:120])

    # 等后台脚本被调用
    called = False
    for _ in range(40):
        if os.path.exists(CALLS):
            called = True
            break
        time.sleep(0.25)
    check("部署脚本被调用", called)

    if called:
        with open(CALLS, encoding="utf-8") as f:
            args = f.read().strip()
        check("传给脚本的提交号正确", REAL_SHA in args, args)
        check("传给脚本的分支正确", "main" in args, args)

    print()
    print("== 6. GitLab token 方式 ==")
    if os.path.exists(CALLS):
        os.remove(CALLS)
    code, resp = post(base + "/deploy", body_ok, {
        "Content-Type": "application/json",
        "X-Gitlab-Token": SECRET,
        "X-Gitlab-Event": "Push Hook",
    })
    check("GitLab token 通过并返回 200", code == 200, "code=%s" % code)
    called = False
    for _ in range(40):
        if os.path.exists(CALLS):
            called = True
            break
        time.sleep(0.25)
    check("GitLab 方式也触发部署", called)

    print()
    print("== 7. 超大请求体 ==")
    big = b"x" * (2 * 1024 * 1024)
    code, _ = post(base + "/deploy", big, {
        "Content-Type": "application/json",
        "X-Gitlab-Token": SECRET,
    })
    check("超过 1MB 返回 413", code == 413, "code=%s" % code)

finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    shutil.rmtree(work, ignore_errors=True)

print()
print("结果：%d 通过，%d 失败" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
