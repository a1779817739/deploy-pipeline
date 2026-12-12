#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
deploy-panel 的单元测试 / 冒烟测试。

    python3 -m unittest -v test_panel.py

覆盖：
  - 内容摘要（代替 git commit 做版本标识）是否稳定
  - 打包结构、属主归零、可执行位、manifest 字段
  - 项目配置校验
  - HTTP 接口与静态文件（含路径穿越防护）
"""

import datetime
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import panel  # noqa: E402

SERVER_DIR = os.path.abspath(os.path.join(HERE, "..", "server"))


def to_posix(native_path):
    """把本机路径转成 bash 能直接用的路径（Windows 走 cygpath，其它平台原样）。"""
    if not panel.IS_WIN:
        return native_path.replace("\\", "/")
    bash = panel.find_bash()
    if not bash:
        return native_path.replace("\\", "/")
    r = subprocess.run([bash, "-c", 'cygpath -u "$1"', "_", native_path],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.stdout.decode("utf-8", "replace").strip() or native_path.replace("\\", "/")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="panel-test-")
        self.cfg_path = os.path.join(self.tmp, "projects.json")
        # 注意：paths.server_scripts_dir 是相对**配置文件**解析的。
        # 配置放在临时目录时，必须给绝对路径，否则初始化类用例会找不到 server 脚本。
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump({
                "server": {"bind": "127.0.0.1", "port": 0, "token": ""},
                "paths": {"server_scripts_dir": SERVER_DIR, "data_dir": "./data"},
                "defaults": {"ssh_user": "deployer", "remote_base": "/opt/apps"},
                "projects": [],
            }, f)
        panel.load_config(self.cfg_path)
        self.proj_dir = os.path.join(self.tmp, "demo")
        os.makedirs(os.path.join(self.proj_dir, "target"), exist_ok=True)
        with open(os.path.join(self.proj_dir, "target", "demo.jar"), "wb") as f:
            f.write(b"JAR-BYTES" * 100)
        self.project = panel.normalize_project({
            "id": "demo",
            "name": "演示",
            "transport": "local",
            "workdir": self.proj_dir,
            "build_cmd": "",
            "artifact": "target/demo.jar",
            "exec_start": "/usr/bin/java -jar {root}/current/app/demo.jar",
            "port": 8081,
            "hosts": ["localhost"],
        })

    def tearDown(self):
        # panel.CFG 是全局的：每个用例结束都重置成一份干净的默认配置，
        # 否则用例之间会互相污染（例如 ssh_keys 残留到下一条用例）。
        try:
            panel.CFG = panel.deep_merge(panel.DEFAULT_CONFIG, {})
            panel.CFG["_path"] = os.path.join(self.tmp, "projects.json")
            panel.CFG["projects"] = []
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestDigest(Base):
    def test_same_content_same_digest(self):
        root = os.path.join(self.tmp, "c1")
        os.makedirs(os.path.join(root, "sub"))
        with open(os.path.join(root, "a.txt"), "w") as f:
            f.write("hello")
        with open(os.path.join(root, "sub", "b.txt"), "w") as f:
            f.write("world")
        d1 = panel.content_digest(root)

        root2 = os.path.join(self.tmp, "c2")
        os.makedirs(os.path.join(root2, "sub"))
        with open(os.path.join(root2, "sub", "b.txt"), "w") as f:
            f.write("world")
        with open(os.path.join(root2, "a.txt"), "w") as f:
            f.write("hello")
        self.assertEqual(d1, panel.content_digest(root2), "内容相同、写入顺序不同，摘要必须一致")

    def test_content_change_changes_digest(self):
        root = os.path.join(self.tmp, "c3")
        os.makedirs(root)
        p = os.path.join(root, "a.txt")
        with open(p, "w") as f:
            f.write("hello")
        d1 = panel.content_digest(root)
        with open(p, "w") as f:
            f.write("hello!")
        self.assertNotEqual(d1, panel.content_digest(root))


class TestVersionStamp(Base):
    """版本号里的时间戳用北京时间（UTC+8），不再是 UTC。"""

    def test_version_uses_beijing_time(self):
        job = panel.Job("j1", "demo", "package", "打包")
        _pkg, meta = panel.build_package(job, self.project)
        stamp = meta["version"].rsplit("-", 1)[0]            # 20261208-102028
        built = datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S")
        beijing_now = panel.bj_now().replace(tzinfo=None)
        self.assertLess(abs((beijing_now - built).total_seconds()), 300,
                        "版本号时间应接近北京时间 %s，实际 %s" % (beijing_now, built))
        # 与 UTC 相差约 8 小时：确认不是旧的 gmtime
        utc_now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        self.assertGreater(abs((utc_now - built).total_seconds()), 3600)

    def test_history_time_is_beijing(self):
        now = datetime.datetime.strptime(panel.now_str(), "%Y-%m-%d %H:%M:%S")
        beijing_now = panel.bj_now().replace(tzinfo=None, microsecond=0)
        self.assertLessEqual(abs((beijing_now - now).total_seconds()), 60)


class TestPackage(Base):
    def test_package_structure(self):
        job = panel.Job("j1", "demo", "package", "打包")
        pkg, meta = panel.build_package(job, self.project)

        self.assertTrue(os.path.isfile(pkg))
        self.assertEqual(os.path.basename(pkg), "demo-%s.tar.gz" % meta["version"])
        self.assertEqual(meta["sha256"], panel.sha256_file(pkg))

        with tarfile.open(pkg) as tar:
            names = tar.getnames()
            self.assertIn("./app/demo.jar", names)
            self.assertIn("./.deploy-manifest.json", names)
            # app/ 里也要有一份 manifest：部署后备份能读出这一版是什么版本
            self.assertIn("./app/.deploy-manifest.json", names)

            for ti in tar.getmembers():
                self.assertEqual(ti.uid, 0, "包内 uid 必须归零：%s" % ti.name)
                self.assertEqual(ti.gid, 0)
                self.assertEqual(ti.uname, "")

            manifest = json.loads(tar.extractfile("./.deploy-manifest.json").read().decode())
            self.assertEqual(manifest["app"], "demo")
            self.assertEqual(manifest["version"], meta["version"])
            self.assertEqual(manifest["content_sha"], meta["content_sha"])
            self.assertEqual(manifest["source"], "panel")
            # built_at 带北京时间偏移，不再是不带时区的 UTC "Z"
            self.assertTrue(manifest["built_at"].endswith("+08:00"), manifest["built_at"])
            # 没有 git 时 commit 用内容摘要兜底，绝不能是 unknown
            self.assertNotIn(manifest["commit"], ("", "unknown"))
            app_manifest = json.loads(
                tar.extractfile("./app/.deploy-manifest.json").read().decode())
            self.assertEqual(app_manifest["version"], meta["version"])

    def test_exec_bit(self):
        proj = dict(self.project)
        proj["artifact"] = "target"
        proj["exec"] = ["demo.jar"]
        os.makedirs(os.path.join(self.proj_dir, "target"), exist_ok=True)
        job = panel.Job("j2", "demo", "package", "打包")
        pkg, _ = panel.build_package(job, proj)
        with tarfile.open(pkg) as tar:
            mode = tar.getmember("./app/demo.jar").mode & 0o777
        self.assertEqual(mode, 0o755)

    def test_jar_without_exec_stays_0644(self):
        job = panel.Job("j3", "demo", "package", "打包")
        pkg, _ = panel.build_package(job, self.project)
        with tarfile.open(pkg) as tar:
            mode = tar.getmember("./app/demo.jar").mode & 0o777
        self.assertEqual(mode, 0o644)

    def test_missing_artifact_fails(self):
        proj = dict(self.project)
        proj["artifact"] = "target/nope.jar"
        job = panel.Job("j4", "demo", "package", "打包")
        with self.assertRaises(panel.JobFailed):
            panel.build_package(job, proj)

    def test_versioned_jar_kept_by_name(self):
        """带版本号的 jar 按原名进包：极简流程不做稳定软链。"""
        proj = dict(self.project)
        src = os.path.join(self.proj_dir, "target", "demo-1.2.0.jar")
        with open(src, "wb") as f:
            f.write(b"JAR")
        proj["artifact"] = "target/demo-1.2.0.jar"

        job = panel.Job("j5", "demo", "package", "打包")
        pkg, _ = panel.build_package(job, proj)
        with tarfile.open(pkg) as tar:
            names = tar.getnames()
        self.assertIn("./app/demo-1.2.0.jar", names)
        # 不再生成额外软链
        self.assertNotIn("./app/demo.jar", names)

    def test_war_kept_by_name(self):
        """war 同样按原名进包，不造软链。"""
        proj = dict(self.project)
        src = os.path.join(self.proj_dir, "target", "demo-2.1.0.war")
        with open(src, "wb") as f:
            f.write(b"WAR")
        proj["artifact"] = "target/demo-2.1.0.war"

        job = panel.Job("j6", "demo", "package", "打包")
        pkg, _ = panel.build_package(job, proj)
        with tarfile.open(pkg) as tar:
            names = tar.getnames()
        self.assertIn("./app/demo-2.1.0.war", names)
        self.assertNotIn("./app/demo.war", names)


class TestTomcat(Base):
    """外部 Tomcat：war 不能靠软链生效，必须靠部署钩子写进 webapps。"""

    def tomcat_project(self, **kw):
        p = dict(self.project)
        p.update({
            "deploy_mode": "tomcat",
            "war_name": "",
            "context_path": "order-service",
            "tomcat_webapps": "/opt/tomcat/webapps",
        })
        p.update(kw)
        return p

    def test_is_tomcat_war(self):
        self.assertTrue(panel.is_tomcat_war(self.tomcat_project()))
        self.assertFalse(panel.is_tomcat_war(self.project))

    def test_hook_mentions_webapps_and_atomic_move(self):
        text = panel.render_tomcat_hook(self.tomcat_project())
        self.assertIn("/opt/tomcat/webapps", text)
        # 原子替换：先写临时名再 mv（按最终部署名，改名部署时也成立）
        self.assertIn('cp "$ROOT/app/$WAR_NAME" "$WEBAPPS/.$DEPLOY_AS.tmp"', text)
        self.assertIn('mv -f "$WEBAPPS/.$DEPLOY_AS.tmp" "$WEBAPPS/$DEPLOY_AS"', text)
        # 必须先删解包目录，否则 Tomcat 可能继续跑旧代码
        self.assertIn("rm -rf", text)
        self.assertLess(text.index("rm -rf"), text.index('mv -f "$WEBAPPS/.$DEPLOY_AS.tmp"'))
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))

    def test_hook_honors_explicit_war_name(self):
        p = self.tomcat_project(war_name="fixed.war")
        text = panel.render_tomcat_hook(p)
        self.assertIn('WAR_NAME="fixed.war"', text)
        self.assertNotIn("for f in \"$RELEASE_DIR/app\"/*.war", text)

    def test_hook_auto_detects_war(self):
        text = panel.render_tomcat_hook(self.tomcat_project())
        self.assertIn('for f in "$ROOT/app"/*.war', text)

    def test_hook_rename_to_root_war(self):
        """独占 Tomcat：包里的 order-service.war 部署成 ROOT.war，走根路径。"""
        p = self.tomcat_project(war_name="order-service.war", deploy_as="ROOT.war")
        text = panel.render_tomcat_hook(p)
        self.assertIn('WAR_NAME="order-service.war"', text)
        self.assertIn('DEPLOY_AS="ROOT.war"', text)
        # 必须按 DEPLOY_AS 落盘，而不是沿用包内原名
        self.assertIn('mv -f "$WEBAPPS/.$DEPLOY_AS.tmp" "$WEBAPPS/$DEPLOY_AS"', text)

    def test_hook_defaults_deploy_as_to_war_name(self):
        text = panel.render_tomcat_hook(self.tomcat_project())
        self.assertIn('DEPLOY_AS="$WAR_NAME"', text)

    def test_hook_cleans_both_exploded_dirs(self):
        """改名部署时，ROOT/ 和 order-service/ 两个解包目录都可能存在，都要清。"""
        p = self.tomcat_project(war_name="order-service.war", deploy_as="ROOT.war")
        text = panel.render_tomcat_hook(p)
        self.assertIn('for cand in "${DEPLOY_AS%.war}" "${WAR_NAME%.war}"', text)

    def test_hook_dup_pointer_is_relative(self):
        """去重指针只写文件名：部署目录搬家（<home>/deploy -> <home>）后绝对路径会失效。"""
        text = panel.render_tomcat_hook(self.tomcat_project())
        self.assertIn('printf \'%s\\n\' "$(basename "$DUP")" > "$WAR_BAK/.dup_of"', text)
        # 去重扫描用哈希比对，不依赖 bak/war 下的绝对路径
        self.assertIn('for f in "$BAKDIR"/*/*.war; do', text)

    def test_rollback_tolerates_stale_dup_pointer(self):
        """回滚脚本对老面板写下的绝对路径指针要能兜住（找不到就退回同名备份）。"""
        self.assertIn(".dup_of", panel.REMOTE_ROLLBACK)
        self.assertIn("回退到同名备份", panel.REMOTE_ROLLBACK)

    def test_validate_deploy_as_must_end_with_war(self):
        p = self.tomcat_project(deploy_as="ROOT")
        with self.assertRaises(ValueError):
            panel.validate_project(p)

    def test_validate_deploy_as_no_path(self):
        for bad in ("../ROOT.war", "a/ROOT.war", "a\\b.war"):
            p = self.tomcat_project(deploy_as=bad)
            with self.assertRaises(ValueError, msg="应拒绝 deploy_as=%r" % bad):
                panel.validate_project(p)

    def test_validate_tomcat_webapps_absolute(self):
        p = self.tomcat_project(tomcat_webapps="relative/webapps")
        with self.assertRaises(ValueError):
            panel.validate_project(p)

    def test_validate_deploy_mode_enum(self):
        p = dict(self.project)
        p["deploy_mode"] = "docker"
        with self.assertRaises(ValueError):
            panel.validate_project(p)

    def test_root_war_deploy_end_to_end(self):
        """真实执行钩子：确认 ROOT.war 落盘、两个旧解包目录都被清掉。"""
        bash = panel.find_bash()
        if not bash:
            self.skipTest("没有 bash")

        webapps = os.path.join(self.tmp, "tomcat", "webapps")
        os.makedirs(webapps)
        # 两个候选解包目录都造出来
        for d in ("ROOT", "order-service"):
            os.makedirs(os.path.join(webapps, d))
            with open(os.path.join(webapps, d, "stale.txt"), "w") as f:
                f.write("old")

        root = os.path.join(self.tmp, "opt", "order-service")
        os.makedirs(os.path.join(root, "hooks"))
        rel_app = os.path.join(root, "releases", "r1", "app")
        os.makedirs(rel_app)
        with open(os.path.join(rel_app, "order-service.war"), "wb") as f:
            f.write(b"ROOT-WAR-CONTENT")

        p = self.tomcat_project(war_name="order-service.war", deploy_as="ROOT.war",
                                tomcat_webapps=to_posix(webapps))
        hook = os.path.join(root, "hooks", "pre-deploy.sh")
        with open(hook, "w", encoding="utf-8", newline="\n") as f:
            f.write(panel.render_tomcat_hook(p))
        os.chmod(hook, 0o755)

        out = subprocess.run([bash, to_posix(hook), to_posix(os.path.join(root, "releases", "r1"))],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        log = out.stdout.decode("utf-8", "replace")
        self.assertEqual(out.returncode, 0, log)

        rootwar = os.path.join(webapps, "ROOT.war")
        self.assertTrue(os.path.isfile(rootwar), "必须落盘为 ROOT.war\n" + log)
        with open(rootwar, "rb") as f:
            self.assertEqual(f.read(), b"ROOT-WAR-CONTENT")
        self.assertFalse(os.path.exists(os.path.join(webapps, "order-service.war")),
                         "不应留下包内原名的 war")
        self.assertFalse(os.path.isdir(os.path.join(webapps, "ROOT")), "ROOT/ 解包目录必须清掉")
        self.assertFalse(os.path.isdir(os.path.join(webapps, "order-service")),
                         "order-service/ 解包目录也必须清掉")

class TestConfig(Base):
    def test_defaults_filled(self):
        self.assertEqual(self.project["service_name"], "demo")
        self.assertEqual(self.project["deploy_user"], "deployer")
        self.assertEqual(self.project["health_url"], "http://127.0.0.1:8081/health")

    def test_bad_id_rejected(self):
        for bad in ("Demo", "a", "../etc", "demo service", ""):
            p = dict(self.project)
            p["id"] = bad
            with self.assertRaises(ValueError, msg="应拒绝 id=%r" % bad):
                panel.validate_project(p)

    def test_empty_hosts_rejected(self):
        p = dict(self.project)
        p["hosts"] = []
        with self.assertRaises(ValueError):
            panel.validate_project(p)


class HttpBase(Base):
    """带真实 HTTP 服务端的小工具，供各接口用例复用。"""

    def setUp(self):
        super().setUp()
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump({
                "server": {"bind": "127.0.0.1", "port": 0, "token": ""},
                "paths": {"server_scripts_dir": "../server", "data_dir": "./data"},
                "defaults": {"ssh_user": "deployer", "remote_base": "/opt/apps"},
                "projects": [{
                    "id": "demo", "name": "演示", "transport": "local",
                    "workdir": self.proj_dir, "build_cmd": "",
                    "artifact": "target/demo.jar", "hosts": ["localhost"],
                }],
            }, f)
        panel.load_config(self.cfg_path)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), panel.Handler)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def get(self, path, raw=False):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                body = r.read()
                return r.status, (body if raw else body.decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def post(self, path, payload=None):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))


class TestHttp(HttpBase):
    """HTTP 接口与静态文件。"""

    def test_config_api(self):
        code, body = self.get("/api/config")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual(len(data["projects"]), 1)
        self.assertEqual(data["projects"][0]["id"], "demo")
        self.assertIn("deploy", data["actions"])

    def test_index_served(self):
        code, body = self.get("/", raw=True)
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertIn("部署面板", html)
        self.assertIn('type="module"', html)
        self.assertIn("/static/assets/", html)

    def test_static_js(self):
        code, body = self.get("/", raw=True)
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        match = re.search(r"/static/assets/index-[^\"']+\.js", html)
        self.assertIsNotNone(match, html[:500])
        code, body = self.get(match.group(0))
        self.assertEqual(code, 200)
        self.assertIn("EventSource", body)

    def test_path_traversal_blocked(self):
        code, _ = self.get("/static/../panel.py")
        self.assertEqual(code, 404)

    def test_unknown_project_404(self):
        code, _ = self.get("/api/projects/nope/status")
        self.assertEqual(code, 404)

    def test_action_runs_to_completion(self):
        """走完整链路：POST 启动作业 → 轮询作业状态 → 拿到日志。"""
        code, data = self.post("/api/projects/demo/action/package")
        self.assertEqual(code, 200, data)
        job_id = data["job"]

        state = None
        lines = []
        for _ in range(120):
            code, raw = self.get("/api/jobs/%s" % job_id)
            self.assertEqual(code, 200)
            body = json.loads(raw)
            state = body["state"]
            lines = body["lines"]
            if state not in ("queued", "running"):
                break
            import time as _t
            _t.sleep(0.2)

        self.assertEqual(state, "success", "\n".join(lines))
        self.assertTrue(any("包路径" in l for l in lines), "\n".join(lines))
        for l in lines:
            self.assertNotIn("TypeError", l, "作业调度接线错误：\n" + "\n".join(lines))

    def test_job_busy_conflict(self):
        """同一项目不允许并发发布。"""
        code, _ = self.post("/api/projects/demo/action/package")
        self.assertEqual(code, 200)
        code2, body2 = self.post("/api/projects/demo/action/package")
        self.assertEqual(code2, 409, body2)
        self.assertIn("正在进行的任务", body2.get("error", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)

class TestSshKeys(Base):
    """SSH 密钥库：登记一次、多项目复用，且不泄露私钥内容。"""

    def make_key(self, name="dk"):
        path = os.path.join(self.tmp, name)
        subprocess.run(["ssh-keygen", "-t", "ed25519", "-f", path, "-N", "", "-C", "t"],
                       capture_output=True)
        return path.replace("\\", "/")

    def test_validate_rejects_bad_id(self):
        for bad in ("BAD", "有中文", "", "x" * 40):
            with self.assertRaises(ValueError, msg="应拒绝 id=%r" % bad):
                panel.validate_key(panel.normalize_key({"id": bad, "path": "/tmp/k"}))

    def test_validate_requires_path(self):
        with self.assertRaises(ValueError):
            panel.validate_key(panel.normalize_key({"id": "k1", "path": ""}))

    def test_validate_rejects_duplicate_path(self):
        p = self.make_key()
        panel.CFG["ssh_keys"] = [panel.normalize_key({"id": "a", "path": p})]
        with self.assertRaises(ValueError):
            panel.validate_key(panel.normalize_key({"id": "b", "path": p}))

    def test_fingerprint_matches_ssh_keygen(self):
        p = self.make_key()
        if not os.path.isfile(p + ".pub"):
            self.skipTest("没有 ssh-keygen")
        fp = panel.key_fingerprint(p)
        self.assertTrue(fp.startswith("SHA256:"), fp)
        r = subprocess.run(["ssh-keygen", "-lf", p + ".pub"],
                           capture_output=True, text=True)
        self.assertIn(fp, r.stdout)

    def test_key_status_reports_missing_file(self):
        k = panel.normalize_key({"id": "gone", "path": "/nonexistent/key"})
        st = panel.key_status(k)
        self.assertFalse(st["exists"])
        self.assertEqual(st["fingerprint"], "")

    def test_ref_overrides_user_and_port(self):
        p = self.make_key()
        panel.CFG["ssh_keys"] = [panel.normalize_key(
            {"id": "prod", "path": p, "user": "root", "port": 2222})]
        prj = panel.normalize_project({
            "id": "demo", "transport": "ssh", "hosts": ["1.2.3.4"],
            "ssh_key_ref": "prod", "ssh_user": "ignored", "ssh_port": 22,
        })
        argv = panel.ssh_prefix(prj, "1.2.3.4")
        self.assertIn("2222", argv)
        self.assertIn("root@1.2.3.4", argv)
        self.assertIn(p, argv)

    def test_no_ref_keeps_project_own_key(self):
        prj = panel.normalize_project({
            "id": "demo", "transport": "ssh", "hosts": ["h"], "ssh_key": "/tmp/own"})
        argv = panel.ssh_prefix(prj, "h")
        self.assertIn("/tmp/own", argv)

    def test_usage_counts_referencing_projects(self):
        panel.CFG["ssh_keys"] = [panel.normalize_key({"id": "prod", "path": "/tmp/k"})]
        panel.CFG["projects"] = [
            panel.normalize_project({"id": "a", "hosts": ["h"], "ssh_key_ref": "prod"}),
            panel.normalize_project({"id": "b", "hosts": ["h"], "ssh_key_ref": "prod"}),
            panel.normalize_project({"id": "c", "hosts": ["h"]}),
        ]
        st = panel.key_status(panel.find_key("prod"))
        self.assertEqual(st["usage"], 2)
        self.assertEqual(sorted(st["used_by"]), ["a", "b"])

    def test_config_roundtrip_keeps_keys(self):
        panel.CFG["ssh_keys"] = [panel.normalize_key(
            {"id": "prod", "path": "/tmp/k", "test_host": "10.0.2.11"})]
        panel.save_config()
        panel.load_config(self.cfg_path)
        ids = [k["id"] for k in panel.ssh_keys()]
        self.assertIn("prod", ids, "手工登记的密钥必须保留")
        self.assertEqual(panel.find_key("prod")["test_host"], "10.0.2.11")
        # 仓库里存在 .ssh-deploy/deploy_key 时会额外自动登记 repo-deploy
        for k in panel.ssh_keys():
            self.assertNotEqual(k["path"], "", "每条密钥都应有路径")
            self.assertIn("test_host", k, "老配置加载后也应补上 test_host 字段")

class TestSshKeysExtra(Base):
    """密钥库：公钥读取、生成接口、指标准确性。"""

    def make_key(self, name="dk"):
        path = os.path.join(self.tmp, name)
        subprocess.run(["ssh-keygen", "-t", "ed25519", "-f", path, "-N", "", "-C", "t"],
                       capture_output=True)
        return path.replace("\\", "/")

    def test_pubkey_read_from_pub_file(self):
        p = self.make_key()
        if not os.path.isfile(p + ".pub"):
            self.skipTest("没有 ssh-keygen")
        k = panel.normalize_key({"id": "k", "path": p})
        pub = panel.key_pubkey(k)
        self.assertTrue(pub.startswith("ssh-ed25519"), pub[:40])

    def test_pubkey_derives_when_pub_missing(self):
        p = self.make_key()
        if not os.path.isfile(p + ".pub"):
            self.skipTest("没有 ssh-keygen")
        with open(p + ".pub", encoding="utf-8") as f:
            original = f.read().strip()
        os.unlink(p + ".pub")            # 只留私钥
        k = panel.normalize_key({"id": "k", "path": p})
        derived = panel.key_pubkey(k)
        self.assertEqual(derived.split()[1], original.split()[1],
                         "推导出的公钥应与原 .pub 一致")

    def test_pubkey_empty_for_missing_key(self):
        k = panel.normalize_key({"id": "gone", "path": "/nonexistent/x"})
        self.assertEqual(panel.key_pubkey(k), "")

    def test_pubkey_never_returns_private_key(self):
        """公钥接口绝不能吐出私钥内容。"""
        p = self.make_key()
        if not os.path.isfile(p):
            self.skipTest("没有 ssh-keygen")
        with open(p, encoding="utf-8", errors="replace") as f:
            private_body = f.read()
        pub = panel.key_pubkey(panel.normalize_key({"id": "k", "path": p}))
        self.assertNotIn("PRIVATE KEY", pub)
        self.assertNotIn(private_body[:120], pub)

    def test_default_ssh_dir_is_posix(self):
        d = panel._default_ssh_dir()
        self.assertNotIn("\\", d, "应统一用正斜杠，前端展示才一致")
        # 约定：密钥落在仓库内的 .ssh-deploy/，不是用户主目录
        self.assertTrue(d.endswith(".ssh-deploy"), d)
        self.assertIn("deploy-pipeline", d)


class TestSshKeyTestHost(HttpBase):
    """测试主机（test_host）随密钥保存，列表测试时直接复用。"""

    def make_key_file(self, name="dk"):
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as f:
            f.write(b"fake-private-key-for-test")
        return path.replace("\\", "/")

    def test_http_saves_test_host_with_key(self):
        p = self.make_key_file()
        code, data = self.post("/api/keys", {
            "id": "k1", "name": "K1", "path": p, "user": "root", "port": 22,
            "test_host": "10.0.2.11",
        })
        self.assertEqual(code, 200, data)
        self.assertEqual(data["key"]["test_host"], "10.0.2.11")

        code, raw = self.get("/api/keys")
        self.assertEqual(code, 200)
        k = next(x for x in json.loads(raw)["items"] if x["id"] == "k1")
        self.assertEqual(k["test_host"], "10.0.2.11", "测试主机必须持久化")

    def test_http_test_endpoint_uses_saved_test_host(self):
        p = self.make_key_file()
        self.post("/api/keys", {
            "id": "k1", "name": "K1", "path": p, "user": "root", "port": 22,
            "test_host": "10.0.2.11",
        })

        class FakeProc:
            returncode = 0
            stdout = b"ok\nroot"
            stderr = b""

        with mock.patch.object(panel.subprocess, "run", return_value=FakeProc()) as run:
            code, data = self.post("/api/keys/k1/test", {})
        self.assertEqual(code, 200, data)
        self.assertTrue(data["ok"], data)
        argv = run.call_args[0][0]
        # 具体是哪个 ssh 由 panel.find_ssh() 决定（Windows 上会挑版本更新的那个）
        self.assertIn(os.path.basename(argv[0]).lower(), ("ssh", "ssh.exe"), argv[0])
        self.assertIn("root@10.0.2.11", argv, "应使用保存的测试主机，不该要求再次输入")

    def test_http_test_endpoint_remembers_new_host(self):
        p = self.make_key_file()
        self.post("/api/keys", {
            "id": "k1", "name": "K1", "path": p, "user": "root", "port": 22,
            "test_host": "",
        })

        class FakeProc:
            returncode = 1
            stdout = b""
            stderr = b"connection refused"

        with mock.patch.object(panel.subprocess, "run", return_value=FakeProc()):
            code, _ = self.post("/api/keys/k1/test", {"host": "10.0.2.12"})
        self.assertEqual(code, 200)

        code, raw = self.get("/api/keys")
        k = next(x for x in json.loads(raw)["items"] if x["id"] == "k1")
        self.assertEqual(k["test_host"], "10.0.2.12", "测试过的主机应被记住")

    def test_validate_strips_test_host(self):
        k = panel.normalize_key({"id": "k", "path": "/tmp/k", "test_host": "  10.0.2.11  "})
        panel.validate_key(k)
        self.assertEqual(k["test_host"], "10.0.2.11")

    def test_validate_rejects_host_with_whitespace(self):
        k = panel.normalize_key({"id": "k", "path": "/tmp/k", "test_host": "10.0.2.11 bad"})
        with self.assertRaises(ValueError):
            panel.validate_key(k)

class TestTomcatRestartScript(Base):
    """Tomcat 标准重启脚本：路径推导、命令固定、脚本内容。"""

    def tomcat_project(self, **kw):
        p = dict(self.project)
        p.update({
            "deploy_mode": "tomcat",
            "artifact": "target/demo.war",
            "tomcat_webapps": "/root/soft/apache-tomcat-9.0.86-end/webapps",
            "deploy_as": "ROOT.war",
        })
        p.update(kw)
        return panel.normalize_project(p)

    def test_home_derived_from_webapps(self):
        p = self.tomcat_project()
        self.assertEqual(panel.tomcat_home(p), "/root/soft/apache-tomcat-9.0.86-end")

    def test_home_explicit_wins(self):
        p = self.tomcat_project(tomcat_home="/opt/tomcat9")
        self.assertEqual(panel.tomcat_home(p), "/opt/tomcat9")

    def test_exec_start_is_fixed_for_tomcat(self):
        """Tomcat 模式不读项目手写的 exec_start，固定用 bin/tc-restart.sh。"""
        p = self.tomcat_project(exec_start="whatever-user-typed")
        self.assertEqual(panel.effective_exec_start(p), "sh {root}/bin/tc-restart.sh")

    def test_exec_cwd_is_catalina_home(self):
        p = self.tomcat_project(exec_cwd="/wrong")
        self.assertEqual(panel.effective_exec_cwd(p), "/root/soft/apache-tomcat-9.0.86-end")

    def test_service_mode_keeps_own_command(self):
        p = panel.normalize_project({
            "id": "demo", "deploy_mode": "service", "hosts": ["h"],
            "exec_start": "start.sh start", "exec_cwd": "/opt/demo",
        })
        self.assertEqual(panel.effective_exec_start(p), "start.sh start")
        self.assertEqual(panel.effective_exec_cwd(p), "/opt/demo")

    def test_script_contains_home_and_safe_pid_match(self):
        p = self.tomcat_project()
        s = panel.render_tomcat_restart_script(p)
        self.assertIn('CATALINA_HOME="/root/soft/apache-tomcat-9.0.86-end"', s)
        # 精确匹配，不能是裸 pkill -f tomcat
        self.assertIn('[c]atalina.base=$CATALINA_HOME', s)
        self.assertNotIn("pkill -f tomcat", s)
        # 必须在 CATALINA_HOME 下启动
        self.assertIn('cd "$CATALINA_HOME"', s)

    def test_script_supports_actions(self):
        s = panel.render_tomcat_restart_script(self.tomcat_project())
        for act in ("start", "stop", "restart", "status"):
            self.assertIn(act, s, "脚本应支持 %s" % act)

    def test_script_is_valid_bash(self):
        bash = panel.find_bash()
        if not bash:
            self.skipTest("没有 bash")
        p = self.tomcat_project()
        path = os.path.join(self.tmp, "tc-restart.sh")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(panel.render_tomcat_restart_script(p))
        r = subprocess.run([bash, "-n", path], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

class TestArtifactResolve(Base):
    """构建产物路径：填目录/glob 自动挑，省去手写版本号。"""

    def setUp(self):
        super().setUp()
        self.wd = os.path.join(self.tmp, "proj")
        os.makedirs(self.wd)

    def make(self, rel, data=b"x", mtime=None):
        p = os.path.join(self.wd, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def proj(self, artifact, tomcat=False):
        return panel.normalize_project({
            "id": "demo", "hosts": ["h"], "workdir": self.wd,
            "artifact": artifact,
            "deploy_mode": "tomcat" if tomcat else "service",
            "tomcat_home": "/opt/tomcat" if tomcat else "",
        })

    def test_explicit_file(self):
        self.make("target/app.jar")
        art, kind = panel.resolve_artifact(self.proj("target/app.jar"), self.wd)
        self.assertEqual(kind, "file")
        self.assertTrue(art.endswith("app.jar"))

    def test_dir_picks_newest_war(self):
        """目录里有新旧两个 war，挑最新的 —— 升级版本不用改配置。"""
        self.make("target/app-1.0.war", b"old", mtime=1000)
        self.make("target/app-2.0.war", b"new", mtime=2000)
        art, kind = panel.resolve_artifact(self.proj("target", tomcat=True), self.wd)
        self.assertEqual(kind, "file")
        self.assertTrue(art.endswith("app-2.0.war"), art)

    def test_dir_ignores_sources_and_non_war(self):
        self.make("target/app-2.0.war", mtime=1000)
        self.make("target/app-2.0-sources.war", mtime=3000)
        self.make("target/notes.txt", mtime=3000)
        art, _ = panel.resolve_artifact(self.proj("target", tomcat=True), self.wd)
        self.assertTrue(art.endswith("app-2.0.war"), art)

    def test_glob_picks_newest(self):
        self.make("target/a-1.war", mtime=100)
        self.make("target/a-2.war", mtime=200)
        art, _ = panel.resolve_artifact(self.proj("target/*.war", tomcat=True), self.wd)
        self.assertTrue(art.endswith("a-2.war"), art)

    def test_empty_dir_fails_clearly(self):
        os.makedirs(os.path.join(self.wd, "target"))
        with self.assertRaises(panel.JobFailed) as cm:
            panel.resolve_artifact(self.proj("target", tomcat=True), self.wd)
        self.assertIn("war", str(cm.exception))

    def test_service_dir_keeps_whole_dir(self):
        """service 模式：目录里有 jar + 启动脚本是常见用法，整目录打包。"""
        self.make("build/a.bin")
        self.make("build/b.bin")
        art, kind = panel.resolve_artifact(self.proj("build"), self.wd)
        self.assertEqual(kind, "dir")
        self.assertTrue(art.endswith("build"))

    def test_missing_artifact_fails(self):
        with self.assertRaises(panel.JobFailed):
            panel.resolve_artifact(self.proj("nope"), self.wd)

    def test_build_package_uses_resolved_war(self):
        self.make("target/app-9.9.war", b"WARBYTES", mtime=5000)
        prj = self.proj("target", tomcat=True)
        job = panel.Job("j", "demo", "package", "p")
        pkg, meta = panel.build_package(job, prj)
        import tarfile
        with tarfile.open(pkg) as tar:
            names = tar.getnames()
        self.assertIn("./app/app-9.9.war", names)


class TestTomcatPathDerive(Base):
    """Tomcat 只填一个目录，webapps / 部署目录自动推导。"""

    def test_home_only(self):
        p = panel.normalize_project({
            "id": "demo", "hosts": ["h"], "deploy_mode": "tomcat",
            "tomcat_home": "/opt/tomcat9",
        })
        self.assertEqual(p["tomcat_webapps"], "/opt/tomcat9/webapps")
        # 部署目录就是 Tomcat 根目录本身，不多套一层 deploy/
        self.assertEqual(p["remote_root"], "/opt/tomcat9")
        self.assertEqual(p["deploy_as"], "ROOT.war")

    def test_remote_root_has_no_deploy_layer(self):
        """app/ bak/ bin/ temp/ 直接落在 Tomcat 根目录下，而不是 <home>/deploy 里。"""
        p = panel.normalize_project({
            "id": "demo", "hosts": ["h"], "deploy_mode": "tomcat",
            "tomcat_home": "/root/soft/apache-tomcat-9.0.86-end/",
        })
        self.assertEqual(panel.effective_exec_start(p),
                         "sh {root}/bin/tc-restart.sh")
        self.assertEqual(p["remote_root"] + "/bin/tc-restart.sh",
                         "/root/soft/apache-tomcat-9.0.86-end/bin/tc-restart.sh")
        self.assertEqual(p["remote_root"] + "/app",
                         "/root/soft/apache-tomcat-9.0.86-end/app")

    def test_empty_remote_root_falls_back_to_home(self):
        p = panel.normalize_project({
            "id": "demo", "hosts": ["h"], "deploy_mode": "tomcat",
            "tomcat_home": "/opt/tomcat9", "remote_root": "",
        })
        self.assertEqual(p["remote_root"], "/opt/tomcat9")

    def test_webapps_only(self):
        p = panel.normalize_project({
            "id": "demo", "hosts": ["h"], "deploy_mode": "tomcat",
            "tomcat_webapps": "/opt/tomcat9/webapps",
        })
        self.assertEqual(p["tomcat_home"], "/opt/tomcat9")
        self.assertEqual(p["remote_root"], "/opt/tomcat9")

    def test_explicit_values_win(self):
        p = panel.normalize_project({
            "id": "demo", "hosts": ["h"], "deploy_mode": "tomcat",
            "tomcat_home": "/opt/tomcat9",
            "tomcat_webapps": "/data/webapps",
            "remote_root": "/data/apps",
            "deploy_as": "svc.war",
        })
        self.assertEqual(p["tomcat_webapps"], "/data/webapps")
        self.assertEqual(p["remote_root"], "/data/apps")
        self.assertEqual(p["deploy_as"], "svc.war")

    def test_relative_remote_root_rejected(self):
        """相对路径会让日志源的 {root} 展开失败，保存时就该报错。"""
        p = panel.normalize_project({
            "id": "demo", "hosts": ["h"], "deploy_mode": "tomcat",
            "tomcat_home": "/opt/tomcat9", "remote_root": "deploy",
        })
        with self.assertRaises(ValueError):
            panel.validate_project(p)

    def test_service_mode_unaffected(self):
        p = panel.normalize_project({
            "id": "demo", "hosts": ["h"], "deploy_mode": "service",
            "artifact": "dist", "exec_start": "start.sh start",
        })
        self.assertEqual(p["tomcat_home"], "")
        self.assertEqual(p["remote_root"], os.path.join(
            panel.defaults().get("remote_base", "/opt/apps"), "demo").replace("\\", "/"))

class TestServiceScript(Base):
    """启动脚本模式：只填脚本名，命令自动拼 start/stop。"""

    def p(self, **kw):
        d = {"id": "demo", "hosts": ["h"], "deploy_mode": "service"}
        d.update(kw)
        return panel.normalize_project(d)

    def test_script_only(self):
        prj = self.p(service_script="program.sh")
        self.assertEqual(panel.effective_exec_start(prj), "./program.sh start")
        self.assertEqual(panel.effective_stop_cmd(prj), "./program.sh stop")
        self.assertEqual(panel.service_script_path(prj), "program.sh")

    def test_custom_actions(self):
        prj = self.p(service_script="bin/run.sh", service_start="up", service_stop="down")
        self.assertEqual(panel.effective_exec_start(prj), "./bin/run.sh up")
        self.assertEqual(panel.effective_stop_cmd(prj), "./bin/run.sh down")

    def test_none_stop_action_means_no_stop(self):
        """停止动作填 none 表示不执行停止（有些脚本只提供 start）。"""
        for v in ("none", "-", "off"):
            prj = self.p(service_script="program.sh", service_stop=v)
            self.assertEqual(panel.effective_stop_cmd(prj), "", v)

    def test_explicit_exec_start_still_works(self):
        prj = self.p(exec_start="sh run.sh start")
        self.assertEqual(panel.effective_exec_start(prj), "sh run.sh start")
        self.assertEqual(panel.effective_stop_cmd(prj), "")

    def test_script_wins_over_exec_start(self):
        prj = self.p(service_script="program.sh", exec_start="whatever")
        self.assertEqual(panel.effective_exec_start(prj), "./program.sh start")

    def test_tomcat_ignores_script(self):
        prj = panel.normalize_project({
            "id": "t", "hosts": ["h"], "deploy_mode": "tomcat",
            "tomcat_home": "/opt/tomcat", "service_script": "program.sh"})
        self.assertEqual(panel.effective_exec_start(prj), "sh {root}/bin/tc-restart.sh")
        self.assertEqual(panel.effective_stop_cmd(prj), "")


class TestBuildSettings(Base):
    """全局 JDK/Maven 设置 + 项目级覆盖。"""

    def setUp(self):
        super().setUp()
        panel.CFG["build"] = {
            "java_home": "/global/jdk21",
            "maven_home": "/global/maven",
            "mvn_cmd": "mvn",
            "default_build_cmd": "mvn -B -DskipTests package",
        }

    def p(self, **kw):
        d = {"id": "demo", "hosts": ["h"]}
        d.update(kw)
        return panel.normalize_project(d)

    def test_global_inherited(self):
        env = panel.resolve_build_env(self.p())
        self.assertEqual(env["JAVA_HOME"], "/global/jdk21")
        self.assertTrue(env["MAVEN_HOME"].startswith("/global/maven"))

    def test_project_override(self):
        env = panel.resolve_build_env(self.p(java_home="/proj/jdk8"))
        self.assertEqual(env["JAVA_HOME"], "/proj/jdk8")
        # Maven 仍继承全局
        self.assertTrue(env["MAVEN_HOME"].startswith("/global/maven"))

    def test_build_cmd_falls_back_to_global(self):
        cmd, src = panel.resolve_build_cmd(self.p(), ".")
        self.assertEqual(cmd, "mvn -B -DskipTests package")
        self.assertIn("全局", src)

    def test_build_cmd_project_wins(self):
        cmd, src = panel.resolve_build_cmd(self.p(build_cmd="npm run build"), ".")
        self.assertEqual(cmd, "npm run build")
        self.assertIn("项目", src)

    def test_empty_both_skips_build(self):
        panel.CFG["build"]["default_build_cmd"] = ""
        cmd, _ = panel.resolve_build_cmd(self.p(), ".")
        self.assertEqual(cmd, "")

    def test_settings_roundtrip(self):
        panel.save_config()
        panel.load_config(self.cfg_path)
        self.assertEqual(panel.build_settings()["java_home"], "/global/jdk21")

    def test_build_settings_defaults(self):
        panel.CFG["build"] = {}
        g = panel.build_settings()
        self.assertEqual(g["mvn_cmd"], "mvn")
        self.assertEqual(g["default_build_cmd"], "")

class TestExecCwd(Base):
    """启动工作目录的默认值：service 在 app/，tomcat 在 CATALINA_HOME。"""

    def test_service_defaults_to_app(self):
        p = panel.normalize_project({"id": "d", "hosts": ["h"], "deploy_mode": "service"})
        self.assertEqual(panel.effective_exec_cwd(p), "{root}/app")

    def test_service_override(self):
        p = panel.normalize_project({
            "id": "d", "hosts": ["h"], "deploy_mode": "service",
            "exec_cwd": "/opt/custom"})
        self.assertEqual(panel.effective_exec_cwd(p), "/opt/custom")

    def test_tomcat_uses_catalina_home(self):
        p = panel.normalize_project({
            "id": "t", "hosts": ["h"], "deploy_mode": "tomcat",
            "tomcat_home": "/opt/tomcat"})
        self.assertEqual(panel.effective_exec_cwd(p), "/opt/tomcat")


class TestHistory(Base):
    """构建历史：详情字段、按项目过滤、产物包状态、回滚目标。"""

    def hist_file(self):
        d = os.path.join(self.tmp, "data")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "history.jsonl")

    def write_records(self, recs):
        with open(self.hist_file(), "w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def test_record_has_detail_fields(self):
        job = panel.Job("demo-1", "demo", "deploy", "发布")
        job.started -= 2.0
        job.finish("success", 0)
        rec = panel.record_history(
            self.project,
            {"version": "20261207-101010-abcdef0", "commit": "abcdef0",
             "sha256": "s" * 64},
            "deploy", job=job)
        self.assertEqual(rec["project"], "demo")
        self.assertEqual(rec["job"], "demo-1")
        self.assertEqual(rec["hosts"], ["localhost"])
        self.assertGreaterEqual(rec["duration"], 1.5)
        self.assertFalse(rec["pkg_exists"])
        # 必须真的落盘到 history.jsonl（「最近活动 / 历史版本」都读这个文件）
        with open(self.hist_file(), encoding="utf-8") as f:
            saved = json.loads(f.readline())
        self.assertEqual(saved["version"], "20261207-101010-abcdef0")
        self.assertEqual(saved["job"], "demo-1")

    def test_pkg_backfilled_from_data_dir(self):
        os.makedirs(os.path.join(self.tmp, "data", "pkg"), exist_ok=True)
        name = "demo-20261207-101010-abcdef0.tar.gz"
        with open(os.path.join(self.tmp, "data", "pkg", name), "wb") as f:
            f.write(b"x" * 2048)
        rec = panel.record_history(
            self.project, {"version": "20261207-101010-abcdef0", "sha256": "s"},
            "deploy")
        self.assertEqual(rec["pkg"], name)
        self.assertTrue(rec["pkg_exists"])
        self.assertEqual(rec["pkg_size"], 2048)

    def test_filter_limit_and_counts(self):
        self.write_records([
            {"time": "2026-12-07 10:00:00", "project": "demo", "action": "deploy",
             "version": "a1"},
            {"time": "2026-12-07 10:05:00", "project": "other", "action": "deploy",
             "version": "b1"},
            {"time": "2026-12-07 10:10:00", "project": "demo", "action": "rollback",
             "version": "previous", "target": "20261207-100000"},
        ])
        items, total, counts = panel.history_report("demo", 10)
        self.assertEqual(total, 2)
        self.assertEqual([i["version"] for i in items], ["previous", "a1"])  # 最新在前
        self.assertEqual(counts, {"demo": 2, "other": 1})
        # 老记录没有 job/duration/pkg，也要补齐，前端按同一套字段渲染
        for k in ("job", "duration", "target", "pkg", "pkg_size",
                  "pkg_exists", "hosts"):
            self.assertIn(k, items[1])
        self.assertEqual(items[0]["hosts"], [])

        items, total, _ = panel.history_report("demo", 1)
        self.assertEqual(total, 2, "total 不受 limit 截断")
        self.assertEqual(len(items), 1)

    def test_restored_backup_ts(self):
        job = panel.Job("demo-rb", "demo", "rollback", "回滚")
        job.emit("--- 主机 localhost")
        job.emit("  已还原产物：bak/app/20261207-100000 -> app")
        self.assertEqual(panel.restored_backup_ts(job), "20261207-100000")
        empty = panel.Job("x", "demo", "deploy", "发布")
        self.assertEqual(panel.restored_backup_ts(empty), "")

    def test_job_kv_and_remote_scripts(self):
        job = panel.Job("j", "demo", "rollback", "回滚")
        job.emit("ROLLED_TS=20261207-100000")
        job.emit("ROLLED_VERSION=20261207-095500-abc1234")
        self.assertEqual(panel.job_kv(job, "ROLLED_TS"), "20261207-100000")
        self.assertEqual(panel.job_kv(job, "ROLLED_VERSION"), "20261207-095500-abc1234")
        self.assertEqual(panel.job_kv(job, "NOPE"), "")
        # 远端脚本必须回传这两个键，回滚历史才有版本号
        self.assertIn("ROLLED_VERSION=", panel.REMOTE_ROLLBACK)
        self.assertIn('printf \'VERSION=%s\\n\'', panel.REMOTE_STATUS)

    def test_infer_rollback_versions(self):
        """老记录只有 previous：按发布压栈 / 回滚弹栈回放，推出恢复的版本。"""
        self.write_records([
            {"time": "2026-12-07 10:00:00", "project": "demo", "action": "deploy",
             "version": "vA"},
            {"time": "2026-12-07 10:05:00", "project": "demo", "action": "deploy",
             "version": "vB"},
            {"time": "2026-12-07 10:06:00", "project": "demo", "action": "rollback",
             "version": "previous"},
            {"time": "2026-12-07 10:10:00", "project": "demo", "action": "deploy",
             "version": "vC"},
            {"time": "2026-12-07 10:11:00", "project": "demo", "action": "rollback",
             "version": "previous"},
        ])
        items, total, _ = panel.history_report("demo", 50)
        self.assertEqual(total, 5)
        # 最新在前：rollback@10:11 恢复到 vA（回滚前 live=vC，备份栈顶是 vA）
        self.assertEqual(items[0]["version"], "vA")
        self.assertTrue(items[0]["version_inferred"])
        # 更早的 rollback@10:06 也是恢复到 vA
        self.assertEqual(items[2]["version"], "vA")
        self.assertTrue(items[2]["version_inferred"])
        # 发布记录不受影响
        self.assertEqual(items[1]["version"], "vC")
        self.assertFalse(items[1].get("version_inferred"))

    def test_new_rollback_version_is_not_overwritten(self):
        """新记录已经从 manifest 拿到版本号，回放不能把它改掉。"""
        self.write_records([
            {"time": "2026-12-07 10:00:00", "project": "demo", "action": "deploy",
             "version": "vA"},
            {"time": "2026-12-07 10:05:00", "project": "demo", "action": "deploy",
             "version": "vB"},
            {"time": "2026-12-07 10:06:00", "project": "demo", "action": "rollback",
             "version": "vA", "target": "20261207-100500"},
        ])
        items, _, _ = panel.history_report("demo", 50)
        self.assertEqual(items[0]["version"], "vA")
        self.assertFalse(items[0]["version_inferred"])


class TestHistoryHttp(HttpBase):
    """GET /api/history：按项目过滤 + counts，卡片上的「历史版本 N」靠它。"""

    def write_history(self, recs):
        d = os.path.join(self.tmp, "data")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "history.jsonl"), "w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def test_filter_by_project(self):
        self.write_history([
            {"time": "2026-12-07 10:00:00", "project": "demo", "action": "deploy",
             "version": "v1"},
            {"time": "2026-12-07 10:01:00", "project": "other", "action": "deploy",
             "version": "v2"},
            {"time": "2026-12-07 10:02:00", "project": "demo", "action": "deploy",
             "version": "v3"},
        ])
        code, body = self.get("/api/history?project=demo&limit=1")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual(data["total"], 2)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["version"], "v3")
        self.assertEqual(data["counts"], {"demo": 2, "other": 1})

    def test_unknown_project_returns_empty(self):
        self.write_history([
            {"time": "2026-12-07 10:00:00", "project": "demo", "action": "deploy",
             "version": "v1"},
        ])
        code, body = self.get("/api/history?project=nope")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["counts"].get("demo"), 1)

    def test_default_returns_recent_and_counts(self):
        self.write_history([
            {"time": "2026-12-07 10:00:00", "project": "demo", "action": "deploy",
             "version": "v1"},
        ])
        code, body = self.get("/api/history")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual(len(data["items"]), 1)
        self.assertIn("counts", data)
        self.assertIn("total", data)

    def test_legacy_rollback_gets_inferred_version(self):
        """老回滚记录通过接口返回时就要带上「回滚到哪一版」。"""
        self.write_history([
            {"time": "2026-12-07 10:00:00", "project": "demo", "action": "deploy",
             "version": "vA"},
            {"time": "2026-12-07 10:05:00", "project": "demo", "action": "deploy",
             "version": "vB"},
            {"time": "2026-12-07 10:06:00", "project": "demo", "action": "rollback",
             "version": "previous"},
        ])
        code, body = self.get("/api/history?project=demo")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual(data["items"][0]["version"], "vA")
        self.assertTrue(data["items"][0]["version_inferred"])

class TestMavenHomeNormalize(Base):
    """Maven 目录：根目录 / bin / 可执行文件 三种写法都能识别。"""

    def test_root_dir_kept(self):
        self.assertEqual(panel.normalize_maven_home("D:/tool/apache-maven-3.8.8"),
                         "D:/tool/apache-maven-3.8.8")

    def test_bin_dir_stripped(self):
        self.assertEqual(panel.normalize_maven_home(r"D:\tool\apache-maven-3.8.8\bin"),
                         "D:/tool/apache-maven-3.8.8")

    def test_mvn_executable_stripped(self):
        self.assertEqual(panel.normalize_maven_home(r"D:\tool\apache-maven-3.8.8\bin\mvn"),
                         "D:/tool/apache-maven-3.8.8")
        self.assertEqual(panel.normalize_maven_home("D:/tool/apache-maven-3.8.8/bin/mvn.cmd"),
                         "D:/tool/apache-maven-3.8.8")

    def test_empty(self):
        self.assertEqual(panel.normalize_maven_home(""), "")
        self.assertEqual(panel.normalize_maven_home(None), "")

    def test_settings_normalizes_stored_value(self):
        panel.CFG["build"] = {"maven_home": r"D:\tool\apache-maven-3.8.8\bin\mvn"}
        self.assertEqual(panel.build_settings()["maven_home"], "D:/tool/apache-maven-3.8.8")

    def test_build_env_normalizes_project_override(self):
        panel.CFG["build"] = {"maven_home": ""}
        p = panel.normalize_project({
            "id": "d", "hosts": ["h"], "maven_home": r"D:\tool\maven\bin\mvn"})
        env = panel.resolve_build_env(p)
        self.assertTrue(env["MAVEN_HOME"].replace("\\", "/").startswith("D:/tool/maven"))


class TestHealth(Base):
    """健康检查：发布门禁 + 非 web 项目（cmd / port / process）。"""

    def p(self, **kw):
        d = {"id": "demo", "hosts": ["h"], "deploy_mode": "service", "port": 9978}
        d.update(kw)
        return panel.normalize_project(d)

    def fake_probe(self, ok, detail="", raw=""):
        def _probe(project, host=None, attempts=1, fresh=True):
            return {"ok": ok, "state": "healthy" if ok else "unhealthy",
                    "detail": detail, "raw": raw, "attempt": 1, "latency_ms": 1}
        return _probe

    # ---- 配置 ----
    def test_default_is_http_and_gate_on(self):
        prj = self.p(port=8081)
        self.assertEqual(prj["health_method"], "http")
        self.assertTrue(prj["health_gate"])
        self.assertEqual(prj["health_url"], "http://127.0.0.1:8081/health")
        self.assertTrue(panel.health_spec(prj)["configured"])

    def test_cmd_method_does_not_guess_url(self):
        """非 web 项目：只填端口不该被当成"有 /health 的 web 服务"。"""
        prj = self.p(health_method="cmd", port=9978)
        self.assertEqual(prj["health_url"], "")
        spec = panel.health_spec(prj)
        self.assertEqual(spec["method"], "cmd")
        self.assertFalse(spec["configured"], "没填命令就不该算配置好")
        self.assertIn("未配置", panel.probe_health(prj, "h")["detail"])

    def test_cmd_method_configured(self):
        spec = panel.health_spec(self.p(health_method="cmd",
                                        health_cmd="pgrep -f xxl-job-executor.jar"))
        self.assertTrue(spec["configured"])
        self.assertEqual(spec["cmd"], "pgrep -f xxl-job-executor.jar")

    def test_port_method_inherits_project_port(self):
        spec = panel.health_spec(self.p(health_method="port", port=9978))
        self.assertTrue(spec["configured"])
        self.assertEqual(spec["target"], "9978")

    def test_port_method_explicit_port(self):
        spec = panel.health_spec(self.p(health_method="port", health_port=18080))
        self.assertEqual(spec["target"], "18080")

    def test_process_method(self):
        spec = panel.health_spec(self.p(health_method="process",
                                        health_process="statistic-jar-with-dependencies.jar"))
        self.assertTrue(spec["configured"])

    def test_unknown_method_falls_back_to_http(self):
        self.assertEqual(self.p(health_method="ping")["health_method"], "http")

    def test_gate_off_is_kept(self):
        self.assertFalse(self.p(health_gate=False)["health_gate"])

    def test_validate_rejects_bad_method(self):
        with self.assertRaises(ValueError):
            panel.validate_project(self.p(health_method="carrier-pigeon"))

    def test_validate_rejects_bad_port(self):
        with self.assertRaises(ValueError):
            panel.validate_project(self.p(health_method="port", health_port=70000))

    def test_retries_are_clamped(self):
        spec = panel.health_spec(self.p(health_retries=99999, health_interval=-3))
        self.assertEqual(spec["retries"], 120)
        self.assertEqual(spec["interval"], 0)

    # ---- 脚本 ----
    def test_remote_health_script_is_valid_bash(self):
        bash = panel.find_bash()
        if not bash:
            self.skipTest("没有 bash")
        path = os.path.join(self.tmp, "health.sh")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(panel.REMOTE_HEALTH)
        r = subprocess.run([bash, "-n", path], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

    def test_remote_health_script_has_all_methods(self):
        for name in ("probe_http", "probe_cmd", "probe_port", "probe_process"):
            self.assertIn(name, panel.REMOTE_HEALTH)

    def test_cmd_probe_runs_on_bash(self):
        """真的跑一遍 cmd 方式：退出码决定结论。"""
        bash = panel.find_bash()
        if not bash:
            self.skipTest("没有 bash")
        root = to_posix(self.tmp)

        def run(command):
            spec = panel.health_spec(self.p(health_method="cmd", health_cmd=command))
            path = os.path.join(self.tmp, "health.sh")
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(panel.health_script(spec))
            return subprocess.run([bash, path, root, "cmd", "", "", "1", "0"],
                                  capture_output=True)

        ok = run("true")
        self.assertEqual(ok.returncode, 0, ok.stderr.decode("utf-8", "replace"))
        self.assertIn("HEALTH_STATE=healthy", ok.stdout.decode("utf-8", "replace"))

        bad = run("false")
        self.assertEqual(bad.returncode, 1, bad.stderr.decode("utf-8", "replace"))
        self.assertIn("HEALTH_STATE=unhealthy", bad.stdout.decode("utf-8", "replace"))

    def test_health_script_keeps_keywords_out_of_argv(self):
        """关键字只进脚本正文：不能出现在探测脚本自己的命令行里。

        否则 `pgrep -f <关键字>` 会命中执行探测的 bash，进程检查恒为健康。
        """
        spec = panel.health_spec(self.p(health_method="process",
                                        health_process="my-worker.jar"))
        script = panel.health_script(spec)
        self.assertIn("my-worker.jar", script)
        self.assertIn('PROC="${HEALTH_PROC:-}"', script)
        self.assertNotIn('PROC="$6"', script, "进程关键字不能再从 argv 读")
        self.assertNotIn('CMD="$4"', script, "健康命令不能再从 argv 读")

    # ---- 探测结果解析 ----
    def test_probe_parses_healthy_output(self):
        prj = self.p(health_method="cmd", health_cmd="true")
        out = ("健康检查方式：cmd（最多 1 次 / 间隔 2s）\n"
               "    命令退出码 0\n"
               "HEALTH_STATE=healthy\nHEALTH_METHOD=cmd\nHEALTH_ATTEMPT=2\n")
        with mock.patch.object(panel, "run_remote_capture", return_value=(0, out)):
            res = panel.probe_health(prj, "h", attempts=1, fresh=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["state"], "healthy")
        self.assertEqual(res["attempt"], 2)
        self.assertGreaterEqual(res["latency_ms"], 0)

    def test_probe_parses_unhealthy_output(self):
        prj = self.p(health_method="cmd", health_cmd="false")
        out = ("    命令退出码 1 · boom\n"
               "HEALTH_STATE=unhealthy\nHEALTH_METHOD=cmd\nHEALTH_ATTEMPT=3\n")
        with mock.patch.object(panel, "run_remote_capture", return_value=(1, out)):
            res = panel.probe_health(prj, "h", attempts=3, fresh=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "unhealthy")
        self.assertIn("命令退出码 1", res["detail"])

    def test_probe_ssh_failure_is_error_state(self):
        prj = self.p(health_method="cmd", health_cmd="true")
        with mock.patch.object(panel, "run_remote_capture", side_effect=OSError("ssh 断开")):
            res = panel.probe_health(prj, "h", fresh=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "error")
        self.assertIn("ssh 断开", res["detail"])

    def test_probe_skips_remote_when_unconfigured(self):
        prj = self.p(health_method="cmd")
        with mock.patch.object(panel, "run_remote_capture") as m:
            res = panel.probe_health(prj, "h")
        m.assert_not_called()
        self.assertEqual(res["state"], "unconfigured")

    # ---- 总开关 ----
    def test_switch_defaults_on(self):
        prj = self.p()
        self.assertTrue(prj["health_enabled"])
        self.assertTrue(panel.health_spec(prj)["enabled"])

    def test_switch_accepts_string_false(self):
        """手改 projects.json 写成 "false" 也要算关闭（bool("false") 是 True）。"""
        prj = self.p(health_enabled="false")
        self.assertFalse(prj["health_enabled"])
        self.assertFalse(panel.health_spec(prj)["enabled"])

    def test_probe_skips_remote_when_switched_off(self):
        prj = self.p(health_method="cmd", health_cmd="true", health_enabled=False)
        with mock.patch.object(panel, "run_remote_capture") as m:
            res = panel.probe_health(prj, "h", fresh=True)
        m.assert_not_called()
        self.assertFalse(res["ok"])
        self.assertEqual(res["state"], "disabled")
        self.assertIn("已关闭", res["detail"])

    def test_switch_off_does_not_overwrite_cached_health(self):
        """关掉开关后，内存里旧的 healthy 不能再被当成现状。"""
        panel.HEALTH.clear()
        prj = self.p(health_method="cmd", health_cmd="true")
        with mock.patch.object(panel, "run_remote_capture",
                               return_value=(0, "HEALTH_STATE=healthy\n")):
            panel.probe_health(prj, "h", fresh=True)
        self.assertEqual(panel.last_health("demo", ["h"])["state"], "healthy")
        prj["health_enabled"] = False
        res = panel.probe_health(prj, "h")
        self.assertEqual(res["state"], "disabled")

    # ---- 发布门禁 ----
    def test_gate_skips_when_unconfigured(self):
        job = panel.Job("j1", "demo", "deploy", "发布")
        with mock.patch.object(panel, "rollback_host") as rollback:
            res = panel.check_health_gate(job, self.p(health_method="cmd"), "h")
        self.assertIsNone(res)
        rollback.assert_not_called()
        self.assertTrue(any("未配置" in l for l in job.lines), job.lines)

    def test_gate_passes_without_rollback(self):
        job = panel.Job("j1", "demo", "deploy", "发布")
        prj = self.p(health_method="cmd", health_cmd="true")
        with mock.patch.object(panel, "probe_health", side_effect=self.fake_probe(True)), \
                mock.patch.object(panel, "rollback_host") as rollback:
            res = panel.check_health_gate(job, prj, "h")
        self.assertTrue(res["ok"])
        rollback.assert_not_called()

    def test_gate_rolls_back_and_fails_job(self):
        job = panel.Job("j1", "demo", "deploy", "发布")
        prj = self.p(health_method="cmd", health_cmd="false")
        with mock.patch.object(panel, "probe_health",
                               side_effect=self.fake_probe(False, detail="命令退出码 1")), \
                mock.patch.object(panel, "rollback_host") as rollback:
            with self.assertRaises(panel.JobFailed) as ctx:
                panel.check_health_gate(job, prj, "h")
        rollback.assert_called_once()
        self.assertIn("回滚", str(ctx.exception))

    def test_gate_off_only_warns(self):
        job = panel.Job("j1", "demo", "deploy", "发布")
        prj = self.p(health_method="cmd", health_cmd="false", health_gate=False)
        with mock.patch.object(panel, "probe_health",
                               side_effect=self.fake_probe(False, detail="命令退出码 1")), \
                mock.patch.object(panel, "rollback_host") as rollback:
            res = panel.check_health_gate(job, prj, "h")
        self.assertFalse(res["ok"])
        rollback.assert_not_called()
        self.assertTrue(any("门禁已关闭" in l for l in job.lines), job.lines)

    def test_gate_skips_when_switched_off(self):
        """总开关关掉：连探测都不做，更不该回滚。"""
        job = panel.Job("j1", "demo", "deploy", "发布")
        prj = self.p(health_method="cmd", health_cmd="false", health_enabled=False)
        with mock.patch.object(panel, "probe_health") as probe, \
                mock.patch.object(panel, "rollback_host") as rollback:
            res = panel.check_health_gate(job, prj, "h")
        self.assertIsNone(res)
        probe.assert_not_called()
        rollback.assert_not_called()
        self.assertTrue(any("已关闭" in l for l in job.lines), job.lines)

    # ---- 回滚之后 ----
    def test_rollback_skips_probe_when_unconfigured(self):
        job = panel.Job("j1", "demo", "rollback", "回滚")
        prj = self.p(health_method="cmd")
        with mock.patch.object(panel, "remote_exec"), \
                mock.patch.object(panel, "record_history"), \
                mock.patch.object(panel, "probe_health") as probe:
            panel.runner_rollback(job, prj)
        probe.assert_not_called()

    def test_rollback_skips_probe_when_switched_off(self):
        job = panel.Job("j1", "demo", "rollback", "回滚")
        prj = self.p(health_method="cmd", health_cmd="true", health_enabled=False)
        with mock.patch.object(panel, "remote_exec"), \
                mock.patch.object(panel, "record_history"), \
                mock.patch.object(panel, "probe_health") as probe:
            panel.runner_rollback(job, prj)
        probe.assert_not_called()
        self.assertTrue(any("已关闭" in l for l in job.lines), job.lines)

    def test_service_skips_probe_when_switched_off(self):
        job = panel.Job("j1", "demo", "restart", "执行脚本")
        prj = self.p(health_method="cmd", health_cmd="true", health_enabled=False,
                     exec_start="echo hi")
        with mock.patch.object(panel, "remote_exec"), \
                mock.patch.object(panel, "probe_health") as probe:
            panel.runner_service(job, prj, "restart")
        probe.assert_not_called()

    def test_rollback_probes_and_reports_unhealthy(self):
        """回滚先记账再探健康：回滚确实发生了，不能因为探失败就丢掉记录。"""
        job = panel.Job("j1", "demo", "rollback", "回滚")
        prj = self.p(health_method="cmd", health_cmd="false")
        with mock.patch.object(panel, "remote_exec"), \
                mock.patch.object(panel, "record_history") as record, \
                mock.patch.object(panel, "probe_health",
                                  return_value={"ok": False, "detail": "命令退出码 1"}):
            with self.assertRaises(panel.JobFailed):
                panel.runner_rollback(job, prj)
        record.assert_called_once()


class TestHealthHttp(HttpBase):
    """GET /api/projects/<id>/health —— 页面上的健康状态靠它。"""

    def test_health_unconfigured(self):
        code, body = self.get("/api/projects/demo/health")
        self.assertEqual(code, 200, body)
        data = json.loads(body)
        self.assertEqual(data["state"], "unconfigured")
        self.assertFalse(data["ok"])
        self.assertNotIn("raw", data, "接口不该把整段远端输出吐给前端")

    def test_health_unknown_project_404(self):
        code, _ = self.get("/api/projects/nope/health")
        self.assertEqual(code, 404)

    def test_health_shows_up_in_config(self):
        self.get("/api/projects/demo/health")
        code, body = self.get("/api/config")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual(data["projects"][0]["last_health"]["state"], "unconfigured")

    def test_health_disabled_reports_closed(self):
        """总开关关掉：接口直接回「已关闭」，不去碰目标机。"""
        panel.CFG["projects"][0]["health_enabled"] = False
        with mock.patch.object(panel, "run_remote_capture") as remote:
            code, body = self.get("/api/projects/demo/health")
        self.assertEqual(code, 200, body)
        data = json.loads(body)
        self.assertFalse(data["ok"])
        self.assertEqual(data["state"], "disabled")
        self.assertIn("已关闭", data["detail"])
        remote.assert_not_called()

    def test_disabled_health_shows_up_in_config(self):
        panel.CFG["projects"][0]["health_enabled"] = False
        code, body = self.get("/api/config")
        data = json.loads(body)
        self.assertEqual(data["projects"][0]["last_health"]["state"], "disabled")

    def test_save_keeps_health_switch(self):
        payload = {
            "id": "demo", "name": "演示", "transport": "local",
            "workdir": self.proj_dir, "artifact": "target/demo.jar",
            "hosts": ["localhost"],
            "health_method": "cmd", "health_cmd": "true", "health_enabled": False,
        }
        code, data = self.post("/api/projects", payload)
        self.assertEqual(code, 200, data)
        self.assertFalse(data["project"]["health_enabled"])
        self.assertEqual(data["project"]["last_health"]["state"], "disabled")
        self.assertFalse(panel.find_project("demo")["health_enabled"], "开关必须落盘")


class TestJobLogs(Base):
    """作业输出落盘：浏览器关了、面板重启了，那次的构建/部署输出还能查。"""

    def make_job(self, jid):
        job = panel.Job(jid, "demo", "deploy", "发布")
        job.attach_log(panel.job_log_path(jid))
        return job

    def finish(self, job):
        job.finish("success", 0)
        job.close_log()
        panel.write_job_meta(job)
        return job

    def test_log_file_has_timestamped_lines(self):
        job = self.make_job("demo-1-1")
        job.emit("==> 构建")
        job.emit("    $ mvn package")
        self.finish(job)
        path = panel.job_log_path(job.id)
        self.assertTrue(os.path.isfile(path), "emit 必须把输出写进日志文件")
        text = open(path, encoding="utf-8").read()
        self.assertRegex(text, r"\[\d{2}:\d{2}:\d{2}\] ==> 构建")
        self.assertIn("mvn package", text)

    def test_meta_written_after_finish(self):
        job = self.make_job("demo-1-2")
        job.emit("boom")
        job.finish("failed", 1)
        job.close_log()
        panel.write_job_meta(job)
        meta = json.load(open(panel.job_meta_path(job.id), encoding="utf-8"))
        self.assertEqual(meta["project"], "demo")
        self.assertEqual(meta["action"], "deploy")
        self.assertEqual(meta["state"], "failed")
        self.assertEqual(meta["exit_code"], 1)
        self.assertEqual(meta["lines"], 1)
        self.assertGreater(meta["size"], 0)
        self.assertTrue(meta["started"])

    def test_job_without_log_path_is_silent(self):
        job = panel.Job("temp-1-1", "temp", "package", "打包")
        job.emit("hello")
        self.assertEqual(job.lines, ["hello"])

    def test_read_job_log(self):
        job = self.make_job("demo-1-3")
        job.emit("line-a")
        self.finish(job)
        job.emit("late-line")           # close 之后不该再写
        data = panel.read_job_log(job.id)
        self.assertIsNotNone(data)
        self.assertEqual(data["id"], job.id)
        self.assertIn("line-a", data["text"])
        self.assertNotIn("late-line", data["text"])
        self.assertFalse(data["truncated"])

    def test_read_missing_log_returns_none(self):
        self.assertIsNone(panel.read_job_log("nope-1-1"))

    def test_read_truncates_big_log(self):
        job = self.make_job("demo-1-4")
        job.emit("x" * 500)
        self.finish(job)
        data = panel.read_job_log(job.id, max_bytes=100)
        self.assertTrue(data["truncated"])
        self.assertLessEqual(len(data["text"]), 200)

    def test_list_logs_filters_by_project(self):
        j1 = self.finish(self.make_job("demo-1-5"))
        job = panel.Job("other-1-1", "other", "package", "打包")
        job.attach_log(panel.job_log_path(job.id))
        job.emit("other")
        self.finish(job)

        ids = [i["id"] for i in panel.list_logs()]
        self.assertIn(j1.id, ids)
        self.assertIn("other-1-1", ids)
        only = panel.list_logs(project="demo")
        self.assertTrue(only)
        self.assertTrue(all(i["project"] == "demo" for i in only))
        self.assertNotIn("other-1-1", [i["id"] for i in only])

    def test_list_logs_reports_running_job(self):
        job = self.make_job("demo-9-1")
        job.state = "running"
        job.emit("streaming")
        with mock.patch.dict(panel.JOBS, {job.id: job}, clear=False):
            items = panel.list_logs(project="demo")
        self.assertIn(job.id, [i["id"] for i in items])

    def test_prune_keeps_newest(self):
        ids = []
        for i in range(4):
            job = self.finish(self.make_job("demo-3-%d" % i))
            ids.append(job.id)
            os.utime(panel.job_log_path(job.id), (1000 + i, 1000 + i))
        panel.prune_logs(keep=2)
        left = sorted(n[:-4] for n in os.listdir(panel.logs_dir()) if n.endswith(".log"))
        self.assertEqual(left, sorted(ids[2:]))
        self.assertFalse(os.path.isfile(panel.job_meta_path(ids[0])), "元信息要跟着删")


class TestLogsHttp(HttpBase):
    """GET /api/logs —— 构建详情里的「查看日志」靠它。"""

    def test_package_job_log_is_listed_and_readable(self):
        code, data = self.post("/api/projects/demo/action/package")
        self.assertEqual(code, 200, data)
        job_id = data["job"]

        import time as _t
        for _ in range(200):
            code, raw = self.get("/api/jobs/%s" % job_id)
            self.assertEqual(code, 200)
            if json.loads(raw)["state"] not in ("queued", "running"):
                break
            _t.sleep(0.1)

        code, raw = self.get("/api/logs?project=demo")
        self.assertEqual(code, 200)
        items = json.loads(raw)["items"]
        self.assertIn(job_id, [i["id"] for i in items])
        entry = next(i for i in items if i["id"] == job_id)
        self.assertEqual(entry["project"], "demo")
        self.assertEqual(entry["state"], "success")

        code, raw = self.get("/api/logs/%s" % job_id)
        self.assertEqual(code, 200)
        log = json.loads(raw)
        self.assertIn("包路径", log["text"])
        self.assertFalse(log["truncated"])

    def test_missing_log_404(self):
        code, _ = self.get("/api/logs/nope-1-1")
        self.assertEqual(code, 404)


class TestRetention(Base):
    """记录保留：作业日志和历史记录只留最近 N 天。"""

    def make_log(self, jid, mtime):
        log = panel.job_log_path(jid)
        meta = panel.job_meta_path(jid)
        for path in (log, meta):
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
            os.utime(path, (mtime, mtime))
        return log, meta

    def write_history(self, records):
        path = panel.history_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return path

    def beijing_stamp(self, days_ago):
        now = datetime.datetime.now(panel.BJ_TZ).replace(tzinfo=None)
        return (now - datetime.timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")

    def test_retention_days_default_and_fallback(self):
        panel.CFG.pop("retention", None)
        self.assertEqual(panel.retention_days(), 7)
        panel.CFG["retention"] = {"days": "30"}
        self.assertEqual(panel.retention_days(), 30)
        panel.CFG["retention"] = {"days": -1}
        self.assertEqual(panel.retention_days(), 7)
        panel.CFG["retention"] = {"days": "abc"}
        self.assertEqual(panel.retention_days(), 7)
        panel.CFG["retention"] = {"days": 0}
        self.assertEqual(panel.retention_days(), 0)

    def test_prune_old_logs_by_age(self):
        panel.CFG["retention"] = {"days": 7}
        now = time.time()
        old_log, old_meta = self.make_log("demo-old-1", now - 8 * 86400)
        new_log, new_meta = self.make_log("demo-new-1", now - 2 * 86400)

        self.assertEqual(panel.prune_old_logs(now=now), 1)
        self.assertFalse(os.path.exists(old_log), "超过 7 天的作业日志要删掉")
        self.assertFalse(os.path.exists(old_meta), "配套的 .json 也要删")
        self.assertTrue(os.path.exists(new_log))
        self.assertTrue(os.path.exists(new_meta))

    def test_prune_disabled_keeps_everything(self):
        panel.CFG["retention"] = {"days": 0}
        old_log, old_meta = self.make_log("demo-old-2", time.time() - 30 * 86400)
        self.assertEqual(panel.prune_old_logs(), 0)
        self.assertTrue(os.path.exists(old_log))
        self.assertTrue(os.path.exists(old_meta))

    def test_prune_history_keeps_recent(self):
        panel.CFG["retention"] = {"days": 7}
        path = self.write_history([
            {"time": self.beijing_stamp(10), "project": "demo", "action": "deploy", "version": "old"},
            {"time": self.beijing_stamp(3), "project": "demo", "action": "deploy", "version": "new"},
            {"time": "坏时间", "project": "demo", "action": "deploy", "version": "weird"},
        ])

        kept, removed = panel.prune_history()
        self.assertEqual((kept, removed), (2, 1))
        versions = [json.loads(line)["version"]
                    for line in open(path, encoding="utf-8").read().splitlines()]
        self.assertEqual(versions, ["new", "weird"], "近 7 天的保留，时间解析不出来的也保留")

    def test_prune_history_disabled(self):
        panel.CFG["retention"] = {"days": 0}
        path = self.write_history([
            {"time": self.beijing_stamp(100), "project": "demo", "action": "deploy", "version": "old"},
        ])
        self.assertEqual(panel.prune_history(), (0, 0))
        self.assertEqual(len(open(path, encoding="utf-8").read().splitlines()), 1)

    def test_prune_history_missing_file(self):
        panel.CFG["retention"] = {"days": 7}
        try:
            os.remove(panel.history_path())
        except OSError:
            pass
        self.assertEqual(panel.prune_history(), (0, 0))

    def test_prune_expired_summary(self):
        panel.CFG["retention"] = {"days": 7}
        now = time.time()
        self.make_log("demo-old-3", now - 9 * 86400)
        self.write_history([
            {"time": self.beijing_stamp(9), "project": "demo", "action": "deploy", "version": "old"},
            {"time": self.beijing_stamp(1), "project": "demo", "action": "deploy", "version": "new"},
        ])
        got = panel.prune_expired()
        self.assertEqual(got["days"], 7)
        self.assertEqual(got["logs"], 1)
        self.assertEqual(got["history"], 1)
        self.assertEqual(got["history_kept"], 1)
        self.assertEqual(got["pkg"], 0)

    def test_prune_expired_disabled(self):
        panel.CFG["retention"] = {"days": 0, "keep_pkg_days": 0, "keep_pkg_copies": 0}
        self.make_log("demo-old-4", time.time() - 30 * 86400)
        got = panel.prune_expired()
        self.assertEqual(got, {"days": 0, "logs": 0, "history": 0,
                               "history_kept": 0, "pkg": 0})


class TestPkgRetention(Base):
    """构建包：按天删 + 每个项目至少留最近 N 个（两条同时生效）。"""

    def make_pkg(self, pid, ident, mtime, size=16):
        name = "%s-20261208-010101-%s.tar.gz" % (pid, ident)
        path = os.path.join(panel.data_dir(), "pkg", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        os.utime(path, (mtime, mtime))
        return path

    def pkg_names(self):
        d = os.path.join(panel.data_dir(), "pkg")
        try:
            return sorted(os.listdir(d))
        except OSError:
            return []

    def test_pkg_name_parsing(self):
        cases = {
            "video3g-20261207-011737-a0cdc93.tar.gz": "video3g",
            "statistics-server-20261207-034328-4dd1d8d.tar.gz": "statistics-server",
            "statistical-analysis-executor-20261208-020800-d2bc225.tar.gz": "statistical-analysis-executor",
            "manual-backup.tar.gz": "",
            "notes.txt": "",
        }
        for name, expected in cases.items():
            self.assertEqual(panel.pkg_project_of(name), expected, name)

    def test_keeps_newest_even_if_all_expired(self):
        panel.CFG["retention"] = {"keep_pkg_days": 7, "keep_pkg_copies": 3}
        now = time.time()
        for i, days in enumerate([40, 30, 20, 10, 9, 8]):     # 全部超过 7 天
            self.make_pkg("demo", "aaaa00%d" % i, now - days * 86400)
        self.assertEqual(panel.prune_pkg(), 3, "6 个里只删最旧的 3 个，保底留 3 个")
        self.assertEqual(len(self.pkg_names()), 3)

    def test_recent_packages_never_deleted(self):
        panel.CFG["retention"] = {"keep_pkg_days": 7, "keep_pkg_copies": 3}
        now = time.time()
        for i, days in enumerate([1, 2, 3, 4, 5, 6]):         # 都没超 7 天
            self.make_pkg("demo", "bbbb00%d" % i, now - days * 86400)
        self.assertEqual(panel.prune_pkg(), 0)
        self.assertEqual(len(self.pkg_names()), 6)

    def test_copies_zero_deletes_only_expired(self):
        panel.CFG["retention"] = {"keep_pkg_days": 7, "keep_pkg_copies": 0}
        now = time.time()
        for i, days in enumerate([1, 2, 9, 10]):
            self.make_pkg("demo", "cccc00%d" % i, now - days * 86400)
        self.assertEqual(panel.prune_pkg(), 2)

    def test_days_zero_keeps_only_copies(self):
        panel.CFG["retention"] = {"keep_pkg_days": 0, "keep_pkg_copies": 2}
        now = time.time()
        for i, days in enumerate([1, 2, 3, 4]):
            self.make_pkg("demo", "dddd00%d" % i, now - days * 86400)
        self.assertEqual(panel.prune_pkg(), 2, "不按天数，只留最新 2 个")

    def test_both_zero_is_noop(self):
        panel.CFG["retention"] = {"keep_pkg_days": 0, "keep_pkg_copies": 0}
        self.make_pkg("demo", "eeee000", time.time() - 100 * 86400)
        self.assertEqual(panel.prune_pkg(), 0)
        self.assertEqual(len(self.pkg_names()), 1)

    def test_unknown_packages_are_untouched(self):
        panel.CFG["retention"] = {"keep_pkg_days": 1, "keep_pkg_copies": 1}
        path = os.path.join(panel.data_dir(), "pkg", "manual-backup.tar.gz")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x")
        os.utime(path, (time.time() - 100 * 86400,) * 2)
        self.assertEqual(panel.prune_pkg(), 0)
        self.assertTrue(os.path.exists(path), "认不出项目的包不能动")

    def test_floors_are_per_project(self):
        panel.CFG["retention"] = {"keep_pkg_days": 7, "keep_pkg_copies": 2}
        now = time.time()
        for i, days in enumerate([1, 8, 9]):
            self.make_pkg("demo", "ffff00%d" % i, now - days * 86400)
        for i, days in enumerate([1, 8, 9]):
            self.make_pkg("other", "gggg00%d" % i, now - days * 86400)
        # 每个项目各留最新 2 个，各删 1 个超期的最旧包
        self.assertEqual(panel.prune_pkg(), 2)
        self.assertEqual(len(self.pkg_names()), 4)

    def test_prune_expired_includes_packages(self):
        panel.CFG["retention"] = {"days": 7, "keep_pkg_days": 7, "keep_pkg_copies": 1}
        now = time.time()
        for i, days in enumerate([8, 9]):
            self.make_pkg("demo", "hhhh00%d" % i, now - days * 86400)
        got = panel.prune_expired()
        self.assertEqual(got["pkg"], 1)


class TestRetentionHttp(HttpBase):
    """记录保留的读取 / 修改 / 立即清理接口。"""

    def test_config_exposes_retention(self):
        code, raw = self.get("/api/config")
        self.assertEqual(code, 200)
        retention = json.loads(raw)["retention"]
        self.assertEqual(retention["days"], 7)
        self.assertEqual(retention["keep_pkg_days"], 7)
        self.assertEqual(retention["keep_pkg_copies"], 3)

    def test_save_retention(self):
        code, data = self.post("/api/retention", {"days": 3, "keep_pkg_days": 5, "keep_pkg_copies": 1})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["retention"], {"days": 3, "keep_pkg_days": 5, "keep_pkg_copies": 1})
        code, raw = self.get("/api/config")
        self.assertEqual(json.loads(raw)["retention"]["days"], 3)

    def test_save_retention_partial_keeps_others(self):
        code, _ = self.post("/api/retention", {"days": 4})
        self.assertEqual(code, 200)
        code, data = self.post("/api/retention", {"keep_pkg_copies": 2})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["retention"]["days"], 4, "只改一个字段不能把别的重置")
        self.assertEqual(data["retention"]["keep_pkg_copies"], 2)

    def test_save_retention_rejects_bad_values(self):
        for payload in ({"days": -5}, {"days": 5000}, {"days": "abc"},
                        {"keep_pkg_copies": 200}, {"keep_pkg_days": -1}, {}):
            code, data = self.post("/api/retention", payload)
            self.assertEqual(code, 400, "%r 应被拒绝：%s" % (payload, data))

    def test_prune_endpoint(self):
        code, data = self.post("/api/maintenance/prune", {})
        self.assertEqual(code, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["pruned"]["days"], 7)
        self.assertIn("pkg", data["pruned"])


class TestKeepAlive(HttpBase):
    """POST 必须把请求体读干净。

    服务端是 HTTP/1.1 长连接；请求体没读走就会留在 socket 里，
    被当成下一个请求的请求行 → `Unsupported method ('{}GET')`。
    """

    def test_post_then_get_on_same_connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            body = json.dumps({})
            conn.request("POST", "/api/maintenance/prune", body=body,
                         headers={"Content-Type": "application/json"})
            first = conn.getresponse()
            first_status, first_body = first.status, first.read()
            self.assertEqual(first_status, 200, first_body[:300])

            conn.request("GET", "/api/config")
            second = conn.getresponse()
            second_status, second_body = second.status, second.read()
            self.assertEqual(second_status, 200, second_body[:300])
            data = json.loads(second_body)
            self.assertIn("projects", data)
        finally:
            conn.close()

    def test_two_posts_then_get_on_same_connection(self):
        """body 缓存必须每个请求重置：否则第二个 POST 会拿到第一个的 body。"""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            for payload in ({"days": 7}, {"keep_pkg_copies": 3}):
                conn.request("POST", "/api/retention", body=json.dumps(payload),
                             headers={"Content-Type": "application/json"})
                response = conn.getresponse()
                status, body = response.status, response.read()
                self.assertEqual(status, 200, body[:300])

            conn.request("GET", "/api/config")
            third = conn.getresponse()
            status, body = third.status, third.read()
            self.assertEqual(status, 200, body[:300])
            self.assertEqual(json.loads(body)["retention"]["keep_pkg_copies"], 3)
        finally:
            conn.close()




class TestDiagnosticsStore(Base):
    """运行时诊断：配置默认值、报告落盘、列表、保留。"""

    def make_job(self, jid, started=None, ended=None, state="success"):
        job = panel.Job(jid, "demo", "diag", "性能诊断")
        job.started = started if started is not None else time.time() - 16
        job.ended = ended if ended is not None else job.started + 16
        job.finish(state, 0)
        return job

    def make_report(self, job, findings=None):
        return {
            "report_version": 1, "job": job.id, "project": "demo", "host": "localhost",
            "started": panel.bj_str(job.started), "ended": "", "duration": None,
            "partial": False, "source": {"pid": 123, "jdk_major": 8},
            "window": {"seconds": 15}, "process": {}, "system": {}, "jvm": {},
            "series": [], "threads": {}, "memory": {}, "findings": findings or [],
            "ai": {}, "raw": {}, "error": "",
        }

    def test_normalize_diag_defaults(self):
        p = panel.normalize_project({
            "id": "d", "health_process": "demo.jar", "remote_root": "/opt/d",
            "deploy_mode": "tomcat", "tomcat_home": "/opt/tc",
        })
        self.assertEqual(p["diag_match"], "demo.jar")
        self.assertEqual(p["diag_log_path"], "/opt/tc/logs/catalina.out")
        p2 = panel.normalize_project({
            "id": "e", "stack_packages": ["com.demo", "cn.foo"],
        })
        self.assertEqual(p2["stack_packages"], "com.demo,cn.foo")
        p3 = panel.normalize_project({
            "id": "f", "artifact": "target/statistics-server-0.0.1.jar",
        })
        self.assertEqual(p3["diag_match"], "statistics-server-0.0.1.jar")
        p4 = panel.normalize_project({"id": "g", "artifact": "target"})
        self.assertEqual(p4["diag_match"], "")

    def test_validate_opts(self):
        p = self.project
        opts = panel.validate_diag_opts(p, {"seconds": 999, "interval_ms": 1, "dumps": 9})
        self.assertEqual(opts["seconds"], 60)
        self.assertEqual(opts["interval_ms"], 500)
        self.assertEqual(opts["dumps"], 3)
        with self.assertRaises(ValueError):
            panel.validate_diag_opts(p, {"histo": "nope"})
        with self.assertRaises(ValueError):
            panel.validate_diag_opts(p, {"host": "10.0.0.9"})

    def test_remote_diag_tomcat_pid_uses_wide_ps(self):
        """Tomcat 的 java 命令行很长，PID 发现必须用 ps -ww 避免把 -Dcatalina.base= 截掉。"""
        script = panel.REMOTE_DIAG
        self.assertIn("ps -ww -eo pid=,args=", script)
        # 保留精确的 -F 全路径匹配，并兼容只有 catalina.home 的启动方式
        self.assertIn('-Dcatalina.base=$TOMCAT', script)
        self.assertIn('-Dcatalina.home=$TOMCAT', script)
        # 不能再退回会按终端宽度截断的写法
        self.assertNotIn("ps -eo pid=,args=", script)
        # PID 必须仍按 exe 指向 java 来校验（顺带过滤 grep 自身）
        self.assertIn('/proc/$candidate/exe', script)

    def test_save_read_list_raw(self):
        job = self.make_job("demo-1-1")
        report = self.make_report(job, findings=[
            {"rule": "heap-high", "severity": "warning", "title": "堆内存使用率偏高"},
        ])
        job.diag_raw_stack = "Full thread dump\n\"main\" ..."
        panel.save_diag_report(job, self.project, "localhost", report)
        self.assertTrue(os.path.isfile(panel.diag_report_path(job.id)))
        got = panel.read_diag_report(job.id)
        self.assertEqual(got["job"], job.id)
        meta = panel.read_diag_meta(job.id)
        self.assertEqual(meta["summary"], "堆内存使用率偏高")
        self.assertEqual(meta["severity"], "warning")
        items, total = panel.list_diag_reports("demo")
        self.assertIn(job.id, [item["id"] for item in items])
        self.assertEqual(total, len(items))
        self.assertIsNotNone(panel.latest_diag_report("demo"))
        self.assertIn("Full thread dump", panel.read_diag_raw(job.id, "stack"))
        self.assertIsNone(panel.read_diag_raw(job.id, "nope"))

    def test_history_order_uses_numeric_seq(self):
        """同一秒内的多次诊断要按 seq 数字倒序，而不是按字符串（-10 在 -9 前）。"""
        stamp = "2026-12-10 10:00:00"
        for seq in (9, 10, 11):
            job = panel.Job("demo-1796697709-%d" % seq, "demo", "diag", "性能诊断")
            job.started = time.time() - 10
            job.ended = job.started + 10
            report = self.make_report(job)
            report["started"] = stamp
            panel.save_diag_report(job, self.project, "localhost", report)
        items, _total = panel.list_diag_reports("demo")
        got = [item["id"] for item in items if item["id"].startswith("demo-1796697709-")]
        self.assertEqual(got, ["demo-1796697709-11",
                               "demo-1796697709-10",
                               "demo-1796697709-9"])

    def test_history_filter_and_paging(self):
        warn = self.make_job("demo-1-3")
        panel.save_diag_report(warn, self.project, "localhost", self.make_report(warn, findings=[
            {"rule": "heap-high", "severity": "warning", "title": "堆内存使用率偏高"},
        ]))
        crit = self.make_job("demo-1-4")
        panel.save_diag_report(crit, self.project, "localhost", self.make_report(crit, findings=[
            {"rule": "deadlock", "severity": "critical", "title": "检测到死锁"},
        ]))
        self.assertEqual([i["id"] for i in self.run_filter(severity="critical")["items"]],
                         [crit.id])
        self.assertEqual(self.run_filter(keyword="死锁")["total"], 1)
        page1 = self.run_filter(limit=1, offset=0)
        page2 = self.run_filter(limit=1, offset=1)
        self.assertEqual(page1["total"], page2["total"])
        self.assertNotEqual([i["id"] for i in page1["items"]],
                            [i["id"] for i in page2["items"]])

    def run_filter(self, **kwargs):
        items, total = panel.list_diag_reports("demo", **kwargs)
        return {"items": items, "total": total}

    def test_compare_and_auto_baseline(self):
        base = self.make_job("demo-2-1", started=time.time() - 7200,
                             ended=time.time() - 7184)
        base_report = self.make_report(base)
        base_report["jvm"] = {"heap": {"pct": 50.0, "used_mb": 1000.0}}
        base_report["process"] = {"cpu_pct": 10.0}
        panel.save_diag_report(base, self.project, "localhost", base_report)

        curr = self.make_job("demo-2-2", started=time.time() - 60,
                             ended=time.time() - 44)
        curr_report = self.make_report(curr, findings=[
            {"rule": "heap-high", "severity": "warning", "title": "堆内存使用率偏高"},
        ])
        curr_report["jvm"] = {"heap": {"pct": 92.0, "used_mb": 1800.0}}
        curr_report["process"] = {"cpu_pct": 25.0}
        panel.save_diag_report(curr, self.project, "localhost", curr_report)

        self.assertEqual(panel.diag_baseline_for(curr.id), base.id)
        diff = panel.diag_compare(curr.id, base.id)
        rows = {row["key"]: row for row in diff["rows"]}
        self.assertEqual(rows["heap_pct"]["delta"], 42.0)
        self.assertEqual(rows["heap_used_mb"]["pct"], 80.0)
        self.assertIn("heap-high", [f["rule"] for f in diff["findings"]["new"]])
        self.assertEqual(diff["base_meta"]["host"], "localhost")

    def test_compare_missing_base(self):
        job = self.make_job("demo-2-3")
        panel.save_diag_report(job, self.project, "localhost", self.make_report(job))
        with self.assertRaises(ValueError):
            panel.diag_compare(job.id, "demo-9-99")
        self.assertIsNone(panel.diag_baseline_for(job.id))

    def test_update_diag_meta_after_job_finish(self):
        job = panel.Job("demo-1-2", "demo", "diag", "性能诊断")
        job.started = time.time() - 16
        job.ended = time.time()
        job.state = "running"
        report = self.make_report(job)
        panel.save_diag_report(job, self.project, "localhost", report)
        job.finish("failed", 1)
        panel.update_diag_meta(job)
        meta = panel.read_diag_meta(job.id)
        self.assertEqual(meta["state"], "failed")
        self.assertTrue(meta["ended"])
        got = panel.read_diag_report(job.id)
        self.assertEqual(got["state"], "failed")

    def test_prune_by_age_and_keep(self):
        old = self.make_job("demo-1-3", started=time.time() - 9 * 86400)
        new = self.make_job("demo-1-4", started=time.time() - 60)
        for job in (old, new):
            panel.save_diag_report(job, self.project, "localhost", self.make_report(job))
        self.assertEqual(panel.prune_diag(7), 1)
        self.assertFalse(os.path.isdir(panel.diag_dir(old.id)))
        self.assertTrue(os.path.isdir(panel.diag_dir(new.id)))

    def test_runner_with_stream(self):
        """不让真的走 SSH：喂一段标记流，验证 runner → 解析 → 落盘。"""
        job = panel.Job("demo-1-9", "demo", "diag", "性能诊断")
        job.started = time.time() - 3
        job.diag_opts = {
            "seconds": 2, "interval_ms": 1000, "dumps": 1, "histo": "quick",
            "host": "localhost",
        }
        lines = [
            "@@PID 123 pid_file", "@@JAVA 8 /jdk",
            "@@TICK 1 1000", "@@PS 1024000 2048000 100",
            "@@STAT VmRSS=1024000 VmSize=2048000 Threads=100",
            "@@STAT utime=10 stime=5 clk=100", "@@FD 200 4096",
            "@@JSTAT Timestamp S0C S1C S0U S1U EC EU OC OU PC PU YGC YGCT FGC FGCT GCT",
            "@@JSTAT 100.0 1024 1024 0 0 5120 1024 20480 10240 2048 1024 10 0.1 1 0.2 0.3",
            "@@SAMPLE 1", '"main" #1 prio=5 os_prio=0 tid=0x1 nid=0x1 runnable [0x0]',
            "   java.lang.Thread.State: RUNNABLE",
            "        at com.demo.Main.main(Main.java:10)", "@@SAMPLE_END",
            "@@TICK 2 2000", "@@PS 1024000 2048000 100",
            "@@STAT VmRSS=1024000 VmSize=2048000 Threads=100",
            "@@STAT utime=20 stime=10 clk=100", "@@FD 200 4096",
            "@@JSTAT Timestamp S0C S1C S0U S1U EC EU OC OU PC PU YGC YGCT FGC FGCT GCT",
            "@@JSTAT 101.0 1024 1024 0 0 5120 2048 20480 12288 2048 1024 11 0.12 1 0.2 0.32",
            "@@FLAGS -XX:MaxHeapSize=2147483648 -XX:+UseParallelGC",
            "@@HISTO", "   1: 120000 48000000 [B",
            "@@SYS cores=4 load1=1.0 load5=0.8 load15=0.5 mem_total_mb=8192 "
            "mem_available_mb=2048 swap_used_mb=0 disk_total_kb=1000 disk_used_kb=600",
            "@@END",
        ]

        def fake(job, project, host, script, args, on_line):
            for line in lines:
                on_line(line)
            return 0

        with mock.patch.object(panel, "run_remote_stream", side_effect=fake):
            panel.runner_diagnose(job, self.project)

        self.assertTrue(os.path.isfile(panel.diag_report_path(job.id)))
        report = panel.read_diag_report(job.id)
        self.assertEqual(report["source"]["pid"], 123)
        self.assertEqual(len(report["series"]), 2)
        self.assertTrue(report["threads"]["hot_methods"])
        self.assertIn("main", job.diag_raw_stack)
        with panel.DIAG_LOCK:
            self.assertIn(job.id, panel.DIAG)
            panel.DIAG.pop(job.id, None)


class TestLlmSettingsHttp(HttpBase):
    """AI 模型配置：读写配置、Key 落文件、绝不回传明文。"""

    def test_settings_roundtrip_and_key_file(self):
        code, raw = self.get("/api/diagnostics/settings")
        self.assertEqual(code, 200)
        data = json.loads(raw)
        self.assertIn("base_url", data)
        self.assertNotIn("api_key", data)

        with mock.patch.object(panel, "PANEL_DIR", self.tmp), \
             mock.patch.dict(os.environ, {"PANEL_LLM_API_KEY": ""}):
            code, body = self.post("/api/diagnostics/settings", {
                "enabled": True,
                "base_url": "http://127.0.0.1:9999/v1",
                "model": "mock-model",
                "api_key_file": "test.key",
                "timeout": 15,
                "max_evidence_kb": 8,
                "allow_hostnames": False,
                "api_key": "sk-secret-value",
            })
            self.assertEqual(code, 200, body)
            self.assertTrue(body["has_key"])
            self.assertNotIn("sk-secret-value", json.dumps(body, ensure_ascii=False))
            key_path = os.path.join(self.tmp, "test.key")
            self.assertTrue(os.path.isfile(key_path))
            self.assertEqual(open(key_path, encoding="utf-8").read().strip(), "sk-secret-value")

            code, raw = self.get("/api/diagnostics/settings")
            self.assertEqual(code, 200)
            again = json.loads(raw)
            self.assertTrue(again["has_key"])
            self.assertEqual(again["model"], "mock-model")
            self.assertEqual(again["timeout"], 15)
            self.assertNotIn("sk-secret-value", raw)

            code, body = self.post("/api/diagnostics/settings", {
                "clear_key": True,
                "api_key_file": "test.key",
            })
            self.assertEqual(code, 200, body)
            self.assertFalse(body["has_key"])
            self.assertFalse(os.path.exists(key_path))

    def test_bad_base_url(self):
        code, body = self.post("/api/diagnostics/settings", {"base_url": "ftp://x"})
        self.assertEqual(code, 400, body)
        self.assertIn("base_url", body.get("error", ""))


class TestDiagnosticsHttp(HttpBase):
    """性能诊断的 HTTP 入口。"""

    def test_empty_list(self):
        code, raw = self.get("/api/projects/demo/diagnostics")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["items"], [])

    def test_history_list_paging_and_compare_http(self):
        """历史列表带 total / 分页参数，compare 走 HTTP 也能拿到差异。"""
        base = panel.Job("demo-7-1", "demo", "diag", "性能诊断")
        base.started = time.time() - 7200
        base.ended = base.started + 16
        base_report = {
            "report_version": 1, "job": base.id, "project": "demo", "host": "localhost",
            "started": panel.bj_str(base.started), "jvm": {"heap": {"pct": 40.0}},
            "findings": [], "series": [],
        }
        panel.save_diag_report(base, self.project, "localhost", base_report)

        cur = panel.Job("demo-7-2", "demo", "diag", "性能诊断")
        cur.started = time.time() - 60
        cur.ended = cur.started + 16
        cur_report = {
            "report_version": 1, "job": cur.id, "project": "demo", "host": "localhost",
            "started": panel.bj_str(cur.started), "jvm": {"heap": {"pct": 88.0}},
            "findings": [{"rule": "heap-high", "severity": "warning", "title": "堆偏高"}],
            "series": [],
        }
        panel.save_diag_report(cur, self.project, "localhost", cur_report)

        code, raw = self.get("/api/projects/demo/diagnostics?limit=1&offset=0")
        self.assertEqual(code, 200)
        page = json.loads(raw)
        self.assertEqual(page["total"], 2)
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(page["items"][0]["id"], cur.id)

        code, raw = self.get("/api/projects/demo/diagnostics?severity=warning")
        self.assertEqual([i["id"] for i in json.loads(raw)["items"]], [cur.id])

        # 不给 base 时自动取上一次
        code, raw = self.get("/api/diagnostics/%s/compare" % cur.id)
        self.assertEqual(code, 200, raw)
        diff = json.loads(raw)
        self.assertEqual(diff["base"], base.id)
        heap = [row for row in diff["rows"] if row["key"] == "heap_pct"][0]
        self.assertEqual(heap["delta"], 48.0)
        self.assertEqual([f["rule"] for f in diff["findings"]["new"]], ["heap-high"])

        code, raw = self.get("/api/diagnostics/%s/compare?base=demo-7-999" % cur.id)
        self.assertEqual(code, 404)

        for jid in (base.id, cur.id):
            panel.DIAG.pop(jid, None)

    def test_config_exposes_diag_action(self):
        code, raw = self.get("/api/config")
        self.assertEqual(code, 200)
        self.assertIn("diag", json.loads(raw)["actions"])

    def test_unknown_project(self):
        code, _ = self.get("/api/projects/nope/diagnostics")
        self.assertEqual(code, 404)

    def test_bad_params_400(self):
        code, body = self.post("/api/projects/demo/action/diag", {"histo": "nope"})
        self.assertEqual(code, 400, body)
        self.assertIn("直方图", body.get("error", ""))

    def test_cooldown_429(self):
        panel.DIAG_LAST["demo"] = time.time()
        code, body = self.post("/api/projects/demo/action/diag", {"seconds": 5})
        self.assertEqual(code, 429, body)
        self.assertIn("retry_after", body)
        panel.DIAG_LAST.pop("demo", None)

    def test_start_diag_job_and_report(self):
        """走完整 HTTP 链路：POST → 作业线程 → 解析 → 报告落盘 → GET。"""
        panel.DIAG_LAST.pop("demo", None)
        lines = [
            "@@PID 123 pid_file", "@@JAVA 8 /jdk",
            "@@TICK 1 1000", "@@PS 1024000 2048000 100",
            "@@STAT VmRSS=1024000 VmSize=2048000 Threads=100",
            "@@STAT utime=10 stime=5 clk=100", "@@FD 200 4096",
            "@@JSTAT Timestamp S0C S1C S0U S1U EC EU OC OU PC PU YGC YGCT FGC FGCT GCT",
            "@@JSTAT 100.0 1024 1024 0 0 5120 1024 20480 10240 2048 1024 10 0.1 1 0.2 0.3",
            "@@SAMPLE 1", '"main" #1 prio=5 os_prio=0 tid=0x1 nid=0x1 runnable [0x0]',
            "   java.lang.Thread.State: RUNNABLE",
            "        at com.demo.Main.main(Main.java:10)", "@@SAMPLE_END",
            "@@FLAGS -XX:MaxHeapSize=2147483648 -XX:+UseParallelGC",
            "@@HISTO", "   1: 120000 48000000 [B",
            "@@SYS cores=4 load1=1.0 load5=0.8 load15=0.5 mem_total_mb=8192 "
            "mem_available_mb=2048 swap_used_mb=0 disk_total_kb=1000 disk_used_kb=600",
            "@@END",
        ]

        def fake(job, project, host, script, args, on_line):
            for line in lines:
                on_line(line)
            return 0

        with mock.patch.object(panel, "run_remote_stream", side_effect=fake):
            code, body = self.post("/api/projects/demo/action/diag", {
                "seconds": 5, "interval_ms": 1000, "dumps": 1,
                "histo": "quick", "host": "localhost",
            })
            self.assertEqual(code, 200, body)
            job_id = body["job"]
            for _ in range(100):
                code, raw = self.get("/api/jobs/%s" % job_id)
                self.assertEqual(code, 200)
                if json.loads(raw)["state"] not in ("queued", "running"):
                    break
                time.sleep(0.05)

        code, raw = self.get("/api/diagnostics/%s" % job_id)
        self.assertEqual(code, 200)
        report = json.loads(raw)
        self.assertEqual(report["job"], job_id)
        self.assertEqual(report["source"]["pid"], 123)
        self.assertEqual(report["state"], "success")
        with panel.DIAG_LOCK:
            panel.DIAG.pop(job_id, None)

    def test_ai_preview_redacts_and_run_caches(self):
        job = panel.Job("demo-1-6", "demo", "diag", "性能诊断")
        job.started = time.time() - 16
        job.ended = time.time()
        job.finish("success", 0)
        report = {
            "report_version": 1, "job": job.id, "project": "demo", "host": "localhost",
            "started": panel.bj_str(job.started), "ended": "", "duration": None,
            "partial": False, "source": {"jdk": "8", "gc": "Parallel"},
            "window": {"seconds": 15}, "process": {}, "system": {},
            "jvm": {"heap": {"pct": 90.0, "used_mb": 1800, "max_mb": 2048}},
            "series": [], "threads": {}, "memory": {"top_classes": []},
            "findings": [{"rule": "heap-high", "severity": "warning", "title": "堆内存使用率偏高",
                          "detail": "手机号 13812345678 token=abcdef"}],
            "ai": {"enabled": False}, "raw": {}, "error": "",
        }
        panel.save_diag_report(job, self.project, "localhost", report)

        with mock.patch.object(panel, "PANEL_DIR", self.tmp), \
             mock.patch.dict(os.environ, {"PANEL_LLM_API_KEY": ""}):
            code, raw = self.get("/api/diagnostics/%s/ai/preview" % job.id)
            self.assertEqual(code, 200)
            preview = json.loads(raw)
            self.assertFalse(preview["enabled"])
            self.assertIn("evidence", preview)
            dumped = json.dumps(preview["evidence"], ensure_ascii=False)
            self.assertNotIn("13812345678", dumped)
            self.assertNotIn("abcdef", dumped)

            code, body = self.post("/api/diagnostics/%s/ai" % job.id, {"confirm": True})
            self.assertEqual(code, 400, body)

        cfg = {
            "enabled": True, "base_url": "http://127.0.0.1:1/v1", "model": "test",
            "api_key_env": "PANEL_TEST_KEY", "timeout": 5,
            "max_evidence_kb": 16, "allow_hostnames": False,
        }
        fake_ai = {
            "summary": "堆压力偏高", "hypotheses": [], "next_steps": [],
            "unknowns": [], "error": "", "model": "test", "usage": {},
        }
        with mock.patch.object(panel, "llm_cfg", return_value=cfg), \
             mock.patch.dict(os.environ, {"PANEL_TEST_KEY": "x"}), \
             mock.patch.object(panel.llm, "chat_completion", return_value=fake_ai) as called:
            code, body = self.post("/api/diagnostics/%s/ai" % job.id, {"confirm": True})
            self.assertEqual(code, 200, body)
            self.assertEqual(body["ai"]["summary"], "堆压力偏高")
            self.assertEqual(called.call_count, 1)
            code, cached = self.post("/api/diagnostics/%s/ai" % job.id, {"confirm": True})
            self.assertEqual(code, 200, cached)
            self.assertTrue(cached["cached"])
            self.assertEqual(called.call_count, 1)
        saved = panel.read_diag_report(job.id)
        self.assertEqual(saved["ai"]["summary"], "堆压力偏高")

    def test_report_and_raw(self):
        job = panel.Job("demo-1-5", "demo", "diag", "性能诊断")
        job.started = time.time() - 16
        job.ended = time.time()
        job.finish("success", 0)
        report = {
            "report_version": 1, "job": job.id, "project": "demo", "host": "localhost",
            "started": panel.bj_str(job.started), "ended": "", "duration": None,
            "partial": False, "source": {}, "window": {}, "process": {}, "system": {},
            "jvm": {}, "series": [], "threads": {}, "memory": {}, "findings": [],
            "ai": {}, "raw": {}, "error": "",
        }
        job.diag_raw_stack = "Full thread dump\nmain"
        panel.save_diag_report(job, self.project, "localhost", report)
        code, raw = self.get("/api/diagnostics/%s" % job.id)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["job"], job.id)
        code, text = self.get("/api/diagnostics/%s/raw?kind=stack" % job.id)
        self.assertEqual(code, 200)
        self.assertIn("Full thread dump", text)
        code, _ = self.get("/api/diagnostics/nope-1-1")
        self.assertEqual(code, 404)

class TestLiveLogs(Base):
    """实时日志：配置解析、历史列举、读取与检索（纯函数 + local 链路）。"""

    def make_project(self, **overrides):
        data = {
            "id": "statistics-server",
            "transport": "local",
            "remote_root": "/opt/apps/statistics-server",
            "log_sources": [
                {"id": "info", "name": "info 日志",
                 "path": "{root}/logs/{id}-info.log",
                 "history_dir": "{root}/logs/info",
                 "history_glob": "{id}-info-*.log"},
                {"id": "error", "name": "error 日志",
                 "path": "{root}/logs/{id}-error.log",
                 "history_dir": "{root}/logs/error",
                 "history_glob": "{id}-error-*.log"},
            ],
        }
        data.update(overrides)
        return data

    def test_default_sources_follow_project_id(self):
        p = {"id": "statistics-server", "remote_root": "/opt/apps/statistics-server"}
        configs = panel.log_source_configs(p)
        self.assertEqual([c["id"] for c in configs], ["info", "error"])
        self.assertEqual(configs[0]["path"],
                         "/opt/apps/statistics-server/logs/statistics-server-info.log")
        self.assertEqual(configs[0]["history_dir"],
                         "/opt/apps/statistics-server/logs/info")
        self.assertEqual(configs[0]["history_glob"], "statistics-server-info-*.log")

    def test_explicit_sources_expand_placeholders(self):
        p = self.make_project(id="order-service", remote_root="/srv/order")
        configs = panel.log_source_configs(p)
        self.assertEqual(configs[0]["path"], "/srv/order/logs/order-service-info.log")
        self.assertEqual(configs[0]["history_glob"], "order-service-info-*.log")
        self.assertEqual(configs[1]["history_dir"], "/srv/order/logs/error")

    def test_explicit_empty_list_means_no_sources(self):
        p = {"id": "demo", "remote_root": "/opt/apps/demo", "log_sources": []}
        self.assertEqual(panel.log_source_configs(p), [])
        with self.assertRaises(ValueError):
            panel.find_current_source(p)

    def test_history_listing_groups_and_filters(self):
        p = self.make_project()
        listing = (
            "statistics-server-info-2026-12-10.0.log\t300\t120\n"
            "statistics-server-info-2026-12-09.0.log\t200\t110\n"
            "other-info-2026-12-10.0.log\t300\t100\n"
            "statistics-server-info.log\t400\t90\n"
            "..\t300\t1\n"
        )
        catalog = panel.log_catalog_of(p, {"info": listing}, {})
        self.assertEqual([h["name"] for h in catalog["history"]], [
            "statistics-server-info-2026-12-10.0.log",
            "statistics-server-info-2026-12-09.0.log",
        ])
        self.assertTrue(all(h["source"] == "info" for h in catalog["history"]))
        self.assertIn("info@hist-statistics-server-info-2026-12-10-0-log",
                      [h["id"] for h in catalog["history"]])

    def test_history_is_capped_per_source(self):
        p = self.make_project()
        p["log_sources"][0]["max_history_files"] = 1
        listing = (
            "statistics-server-info-2026-12-10.0.log\t300\t1\n"
            "statistics-server-info-2026-12-09.0.log\t200\t1\n"
        )
        catalog = panel.log_catalog_of(p, {"info": listing}, {})
        self.assertEqual(len(catalog["history"]), 1)
        self.assertEqual(catalog["history"][0]["name"],
                         "statistics-server-info-2026-12-10.0.log")

    def test_parse_listings_keeps_per_source_errors(self):
        listings, errors = panel._parse_listings(
            "@@DIR info\n@@ERR 日志目录不存在：/x\n@@DIR error\nB\t1\t2\n")
        self.assertEqual(errors["info"], "日志目录不存在：/x")
        self.assertIn("B", listings["error"])
        self.assertEqual(listings.get("info"), "")

    def test_validation_rejects_bad_config(self):
        with self.assertRaises(ValueError):
            panel.validate_log_sources({"id": "demo", "log_sources": [{"path": "relative.log"}]})
        with self.assertRaises(ValueError):
            panel.validate_log_sources({"id": "demo", "log_sources": [
                {"id": "info", "path": "/a"}, {"id": "info", "path": "/b"}]})
        with self.assertRaises(ValueError):
            panel.validate_log_sources({"id": "demo", "log_sources": [
                {"id": "info", "path": "/a", "encoding": "no-such-encoding"}]})
        self.assertTrue(panel.validate_log_sources({"id": "demo"}))
        self.assertTrue(panel.validate_log_sources({"id": "demo", "log_sources": []}))

    def test_history_ids_stay_unique_for_long_names(self):
        sid1 = panel._history_id("a" * 70 + "x.log")
        sid2 = panel._history_id("a" * 70 + "y.log")
        self.assertNotEqual(sid1, sid2)
        self.assertTrue(sid1.startswith("hist-"))

    def test_read_and_search_local_file(self):
        if not panel.find_bash():
            self.skipTest("需要 bash 测 local 链路")
        root = os.path.join(self.tmp, "logs-demo")
        os.makedirs(os.path.join(root, "logs", "info"))
        log_path = os.path.join(root, "logs", "demo-info.log")
        with open(log_path, "w", encoding="utf-8", newline="\n") as f:
            for i in range(1, 6):
                f.write("2026-12-11 10:00:0%d INFO line %d\n" % (i, i))
                if i == 3:
                    f.write("2026-12-11 10:00:0%d ERROR boom\n" % i)
        with open(os.path.join(root, "logs", "info", "demo-info-2026-12-10.0.log"),
                  "w", encoding="utf-8", newline="\n") as f:
            f.write("old error\n")
        p = {"id": "demo", "transport": "local", "remote_root": to_posix(root),
             "log_sources": [{"id": "info", "path": "{root}/logs/{id}-info.log",
                              "history_dir": "{root}/logs/info",
                              "history_glob": "{id}-info-*.log"}]}
        catalog = panel.list_log_catalog(p, "localhost")
        self.assertEqual(len(catalog["current"]), 1)
        self.assertEqual(len(catalog["history"]), 1)
        read = panel.read_log_tail(p, "localhost", catalog["current"][0], 3)
        self.assertEqual(read["lines"][-1], "2026-12-11 10:00:05 INFO line 5")
        self.assertTrue(read["truncated"])
        found = panel.search_project_log(p, "localhost", catalog["current"][0], "ERROR",
                                         before=1, after=1)
        self.assertEqual(found["matched"], 1)
        self.assertEqual(found["items"][0]["line"], 4)
        self.assertEqual(found["items"][0]["before"], ["2026-12-11 10:00:03 INFO line 3"])
        self.assertEqual(found["items"][0]["after"], ["2026-12-11 10:00:04 INFO line 4"])


class TestLiveLogsHttp(HttpBase):
    """实时日志 HTTP 接口：sources / read / search / stream。"""

    def setUp(self):
        super().setUp()
        self.log_root = os.path.join(self.tmp, "logs-http")
        os.makedirs(os.path.join(self.log_root, "logs", "info"), exist_ok=True)
        self.log_file = os.path.join(self.log_root, "logs", "demo-info.log")
        with open(self.log_file, "w", encoding="utf-8", newline="\n") as f:
            f.write("2026-12-11 10:00:00 INFO one\n")
            f.write("2026-12-11 10:00:01 ERROR boom\n")
        with open(os.path.join(self.log_root, "logs", "info", "demo-info-2026-12-10.0.log"),
                  "w", encoding="utf-8", newline="\n") as f:
            f.write("old error\n")
        payload = {
            "id": "demo", "name": "演示", "transport": "local",
            "workdir": self.proj_dir, "build_cmd": "", "artifact": "target/demo.jar",
            "hosts": ["localhost"], "remote_root": to_posix(self.log_root),
            "log_sources": [{
                "id": "info", "name": "info 日志",
                "path": "{root}/logs/{id}-info.log",
                "history_dir": "{root}/logs/info",
                "history_glob": "{id}-info-*.log",
            }],
        }
        code, body = self.post("/api/projects", payload)
        self.assertEqual(code, 200, body)

    def test_sources_list_current_and_history(self):
        code, body = self.get("/api/projects/demo/log/sources")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual([item["id"] for item in data["current"]], ["info"])
        self.assertEqual(len(data["history"]), 1)
        self.assertEqual(data["history"][0]["source"], "info")
        self.assertEqual(data["errors"], [])

    def test_read_and_search(self):
        code, body = self.get("/api/projects/demo/log/read?source=info&tail=1")
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body)["lines"], ["2026-12-11 10:00:01 ERROR boom"])

        code, body = self.get("/api/projects/demo/log/search?source=info&q=ERROR&before=1&after=1")
        self.assertEqual(code, 200, body)
        data = json.loads(body)
        self.assertEqual(data["matched"], 1)
        self.assertEqual(data["items"][0]["line"], 2)
        self.assertEqual(data["items"][0]["before"], ["2026-12-11 10:00:00 INFO one"])

    def test_history_can_be_read_but_not_streamed(self):
        code, body = self.get("/api/projects/demo/log/sources")
        history_id = json.loads(body)["history"][0]["id"]
        code, body = self.get("/api/projects/demo/log/read?source=%s" % history_id)
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body)["lines"], ["old error"])
        code, body = self.get("/api/projects/demo/log/stream?source=%s" % history_id)
        self.assertEqual(code, 400, body)

    def test_stream_hello_and_line(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/projects/demo/log/stream?source=info&tail=2")
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn("text/event-stream", response.getheader("Content-Type", ""))
        chunks = []
        try:
            for _ in range(40):
                line = response.fp.readline().decode("utf-8", "replace")
                if not line:
                    break
                chunks.append(line)
                if "boom" in line:
                    break
        finally:
            response.close()
            conn.close()
        text = "".join(chunks)
        self.assertIn("event: hello", text)
        self.assertIn("data:", text)
        self.assertIn("boom", text)

    def test_stream_limit_returns_429(self):
        with panel.LOG_STREAM_LOCK:
            panel.LOG_STREAMS["held|host|src"] = panel.log_cfg()["max_streams"]
        try:
            code, body = self.get("/api/projects/demo/log/stream")
            self.assertEqual(code, 429, body)
        finally:
            with panel.LOG_STREAM_LOCK:
                panel.LOG_STREAMS.clear()

    def test_invalid_regex_reports_error(self):
        code, text = self.get("/api/projects/demo/log/search?source=info&q=%5B&mode=regex")
        self.assertEqual(code, 400, text)
        self.assertIn("grep", text.lower())

    def test_unknown_project_404(self):
        code, _ = self.get("/api/projects/nope/log/sources")
        self.assertEqual(code, 404)
        code, _ = self.get("/api/projects/nope/log/read?source=info")
        self.assertEqual(code, 404)

    def test_relative_log_path_rejected_on_save(self):
        payload = {
            "id": "demo", "name": "演示", "transport": "local",
            "workdir": self.proj_dir, "artifact": "target/demo.jar",
            "hosts": ["localhost"], "remote_root": "/tmp/x",
            "log_sources": [{"id": "info", "path": "relative.log"}],
        }
        code, body = self.post("/api/projects", payload)
        self.assertEqual(code, 400, body)
        self.assertIn("绝对路径", body.get("error", ""))
