#!/usr/bin/env python3
"""test-webhook.py — 验证 webhook 接收器的签名校验与配置加载（不用 bash，避免引号/编码问题）。"""
import hashlib
import hmac
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "webhook-server.py")

PASS = 0
FAIL = 0


def ok(msg):
    global PASS
    PASS += 1
    print("  [OK]   " + msg)


def bad(msg):
    global FAIL
    FAIL += 1
    print("  [FAIL] " + msg)


def check(name, cond, detail=""):
    if cond:
        ok(name)
    else:
        bad(name + (("  -> " + detail) if detail else ""))


def load(conf_path=None):
    """独立加载模块（每次重新执行，避免全局状态串味）。"""
    if conf_path:
        os.environ["DEPLOY_CONF"] = conf_path
    else:
        os.environ.pop("DEPLOY_CONF", None)
    spec = importlib.util.spec_from_file_location("wh_%d" % id(conf_path), TARGET)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


print("== 1. 加载模块 ==")
wh = load()
ok("模块导入成功")

print()
print("== 2. 签名校验 ==")
body = b'{"ref":"refs/heads/main","after":"abc1234"}'
secret = "s3cr3t"

wh.WEBHOOK_SECRET = ""
passed, why = wh.verify_signature({}, body)
check("未配置 secret 时放行", passed, why)

wh.WEBHOOK_SECRET = secret

sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
passed, why = wh.verify_signature({"X-Hub-Signature-256": sig}, body)
check("GitHub sha256 正确签名通过", passed, why)

sig1 = "sha1=" + hmac.new(secret.encode(), body, hashlib.sha1).hexdigest()
passed, why = wh.verify_signature({"X-Hub-Signature": sig1}, body)
check("GitHub sha1 正确签名通过", passed, why)

passed, why = wh.verify_signature({"X-Hub-Signature-256": "sha256=" + "0" * 64}, body)
check("错误签名被拒绝", not passed, why)

passed, why = wh.verify_signature({}, body)
check("缺少签名头被拒绝", not passed, why)

passed, why = wh.verify_signature({"X-Gitlab-Token": secret}, body)
check("GitLab token 正确通过", passed, why)

passed, why = wh.verify_signature({"X-Gitlab-Token": "wrong"}, body)
check("GitLab token 错误被拒绝", not passed, why)

passed, why = wh.verify_signature({"X-Hub-Signature-256": "md5=abc"}, body)
check("不支持的算法被拒绝", not passed, why)

# 篡改 body 后原签名必须失效
sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
tampered = b'{"ref":"refs/heads/main","after":"deadbee"}'
passed, why = wh.verify_signature({"X-Hub-Signature-256": sig}, tampered)
check("篡改请求体后签名失效", not passed, why)

print()
print("== 3. 配置加载 ==")
d = tempfile.mkdtemp()
conf = os.path.join(d, "deploy.conf")
with open(conf, "w", encoding="utf-8") as f:
    f.write(
        "APP_NAME=myapp\n"
        "DEPLOY_BRANCH=prod\n"
        "BUILD_CMD='npm run build'\n"
        "ARTIFACT_PATH=\"dist\"\n"
        "LISTEN_PORT=9100\n"
        "# 注释行应被忽略\n"
        "\n"
    )

for k in ("APP_NAME", "DEPLOY_BRANCH", "BUILD_CMD", "ARTIFACT_PATH", "LISTEN_PORT"):
    os.environ.pop(k, None)

wh2 = load(conf)
check("读取 APP_NAME", wh2.CONF.get("APP_NAME") == "myapp", repr(wh2.CONF.get("APP_NAME")))
check("读取 DEPLOY_BRANCH", wh2.CONF.get("DEPLOY_BRANCH") == "prod")
check("单引号被剥离", wh2.CONF.get("BUILD_CMD") == "npm run build", repr(wh2.CONF.get("BUILD_CMD")))
check("双引号被剥离", wh2.CONF.get("ARTIFACT_PATH") == "dist", repr(wh2.CONF.get("ARTIFACT_PATH")))
check("端口转成 int", wh2.LISTEN_PORT == 9100, str(wh2.LISTEN_PORT))

# 环境变量应覆盖配置文件
os.environ["APP_NAME"] = "override"
wh3 = load(conf)
check("环境变量覆盖配置文件", wh3.CONF.get("APP_NAME") == "override", repr(wh3.CONF.get("APP_NAME")))
os.environ.pop("APP_NAME", None)

print()
print("== 4. 触发部署的失败路径 ==")
wh4 = load()
wh4.TOOL = "/nonexistent/build-and-deploy.sh"
ok_flag = wh4.trigger_deploy("abc1234", "main")
check("缺少部署脚本时返回 False", ok_flag is False)

# 镜像里没有该提交、又没有 REMOTE_URL 时必须拒绝（否则会静默失败）
d4 = tempfile.mkdtemp()
app4 = os.path.join(d4, "app")
os.makedirs(os.path.join(app4, ".state", "mirror.git"))
os.makedirs(os.path.join(app4, "bin"))
tool4 = os.path.join(app4, "bin", "build-and-deploy.sh")
with open(tool4, "w", encoding="utf-8") as f:
    f.write("#!/usr/bin/env bash\nexit 0\n")
os.chmod(tool4, 0o755)
conf4 = os.path.join(app4, "deploy.conf")
with open(conf4, "w", encoding="utf-8") as f:
    f.write("APP_ROOT=%s\nREMOTE_URL=\n" % app4)
wh5 = load(conf4)
wh5.TOOL = tool4
ok_flag = wh5.trigger_deploy("f" * 40, "main")
check("镜像缺少提交且无 REMOTE_URL 时返回 False", ok_flag is False)

print()
print("结果：%d 通过，%d 失败" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)
