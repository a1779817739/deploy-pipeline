#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极简面板流程的端到端测试（真跑 bash，不 mock 解压/备份/执行）。

覆盖新流程：
    上传包 → 备份旧目录 → 解压 → 执行启动脚本 → 失败自动还原

用 transport=local，把"服务器上的目标目录"放在临时目录里，
所以整个过程在 Linux / Windows(Git Bash) 上都能真跑。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import panel  # noqa: E402


def to_posix(p):
    """Windows 路径转 MSYS 形式（/c/Users/...），bash 里才好用。"""
    if os.name != "nt":
        return p
    p = os.path.abspath(p).replace("\\", "/")
    if len(p) > 1 and p[1] == ":":
        return "/" + p[0].lower() + p[2:]
    return p


class TestSimpleDeploy(unittest.TestCase):
    """极简流程：目录级部署，用 .bak.<时间戳> 做备份，没有软链、没有 systemd。"""

    def setUp(self):
        panel.BASH = panel.find_bash()
        if not panel.BASH:
            self.skipTest("没有 bash")

        self.tmp = tempfile.mkdtemp(prefix="simple-e2e-")
        self.work = os.path.join(self.tmp, "src")
        os.makedirs(os.path.join(self.work, "build"))
        self.root_native = os.path.join(self.tmp, "opt", "demo")

        self.cfg = os.path.join(self.tmp, "projects.json")
        with open(self.cfg, "w", encoding="utf-8") as f:
            json.dump({
                "server": {"bind": "127.0.0.1", "port": 0, "token": ""},
                "paths": {"data_dir": os.path.join(self.tmp, "data")},
                "projects": [],
            }, f)
        panel.load_config(self.cfg)

        self.root = to_posix(self.root_native)
        self.project = panel.normalize_project({
            "id": "demo",
            "transport": "local",
            "workdir": self.work,
            "build_cmd": "",
            # 用目录当产物：jar 和启动脚本一起进包，部署后脚本能在同目录执行
            "artifact": "build",
            "exec_start": "sh run.sh",
            "hosts": ["localhost"],
            "remote_root": self.root,
            "keep_releases": 3,
        })
        self.write_artifact(b"v1", 'echo started-v1 > .started\n')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- 辅助 ---------------------------------------------------------
    def write_artifact(self, jar_data, run_script=None):
        with open(os.path.join(self.work, "build", "out.jar"), "wb") as f:
            f.write(jar_data)
        if run_script is not None:
            with open(os.path.join(self.work, "build", "run.sh"), "w",
                      encoding="utf-8", newline="\n") as f:
                f.write(run_script)

    def deployed_files(self):
        """当前版本产物：ROOT/app/ 下的文件。"""
        app = os.path.join(self.root_native, "app")
        if not os.path.isdir(app):
            return []
        return sorted(os.listdir(app))

    def backups(self):
        """产物备份：ROOT/bak/app/<时间戳>/，返回时间戳列表（升序）。"""
        d = os.path.join(self.root_native, "bak", "app")
        if not os.path.isdir(d):
            return []
        return sorted(x for x in os.listdir(d) if os.path.isdir(os.path.join(d, x)))

    def read(self, name):
        with open(os.path.join(self.root_native, "app", name), "rb") as f:
            return f.read()

    def read_backup(self, stamp, name):
        with open(os.path.join(self.root_native, "bak", "app", stamp, name), "rb") as f:
            return f.read()

    def temp_packages(self):
        """ROOT/temp 里残留的包（部署完应该被清掉）。"""
        d = os.path.join(self.root_native, "temp")
        if not os.path.isdir(d):
            return []
        return [x for x in os.listdir(d) if x.endswith(".tar.gz")]

    def run_job(self, fn):
        job = panel.Job("t-" + str(time.time()), "demo", "deploy", "测试")
        fn(job, self.project)
        return job

    # -- 用例 ---------------------------------------------------------
    def test_first_deploy_creates_app_and_runs_script(self):
        """首次部署：产物落进 ROOT/app，脚本在 app 里执行，不产生备份。"""
        job = self.run_job(panel.runner_deploy)
        log = "\n".join(job.lines)

        app = os.path.join(self.root_native, "app")
        self.assertTrue(os.path.isdir(app), "ROOT/app 必须被创建\n" + log)
        self.assertIn("out.jar", self.deployed_files(), "产物必须落进 app/\n" + log)
        self.assertEqual(self.read("out.jar"), b"v1")
        self.assertEqual(self.backups(), [], "首次部署不应该有备份\n" + log)

        # 启动脚本在 app/ 里执行
        started = os.path.join(app, ".started")
        self.assertTrue(os.path.isfile(started), "启动脚本必须在 app/ 里执行\n" + log)
        with open(started, encoding="utf-8") as f:
            self.assertIn("started-v1", f.read())

        # 临时包已清理
        self.assertEqual(self.temp_packages(), [], "部署后不应残留临时包\n" + log)

    def test_no_files_outside_project_dir(self):
        """所有动作只在 ROOT 内：不应在 ROOT 的兄弟目录留下 .bak.*。"""
        self.run_job(panel.runner_deploy)
        self.write_artifact(b"v2", 'echo ok > .started\n')
        self.run_job(panel.runner_deploy)

        parent = os.path.dirname(self.root_native)
        stray = [x for x in os.listdir(parent) if ".bak." in x]
        self.assertEqual(stray, [], "不应在项目目录外创建备份：%s" % stray)
        # 备份应在 ROOT/bak 下
        self.assertTrue(self.backups(), "备份应在 ROOT/bak 下")

    def test_second_deploy_backs_up_previous(self):
        """第二次部署：上一版移进 ROOT/bak/<时间戳>，内容保留。"""
        self.run_job(panel.runner_deploy)
        self.write_artifact(b"v2", 'echo started-v2 > .started\n')
        job = self.run_job(panel.runner_deploy)
        log = "\n".join(job.lines)

        self.assertEqual(self.read("out.jar"), b"v2")
        baks = self.backups()
        self.assertEqual(len(baks), 1, "必须产生一个备份\n" + log)
        self.assertEqual(self.read_backup(baks[0], "out.jar"), b"v1",
                         "备份里必须是上一版内容")

    def test_failed_script_restores_previous(self):
        """启动脚本失败 → 自动还原上一版，退出码非 0。"""
        self.run_job(panel.runner_deploy)  # v1 就位
        self.write_artifact(b"v3-broken", "echo boom >&2\nexit 1\n")

        with self.assertRaises(panel.JobFailed):
            self.run_job(panel.runner_deploy)

        # 当前内容应仍是 v1（v3 被丢弃）
        self.assertEqual(self.read("out.jar"), b"v1", "失败后必须还原到上一版")
        # 坏版本的备份已被还原消耗掉，不该额外残留
        self.assertEqual(len(self.backups()), 0, "还原后不应留下多余备份")

    def test_dry_run_changes_nothing(self):
        """演练：解包检查，但不落盘、不备份、不执行脚本。"""
        job = self.run_job(panel.runner_dryrun)
        log = "\n".join(job.lines)
        self.assertFalse(os.path.isdir(os.path.join(self.root_native, "app")),
                         "演练不应创建 app/\n" + log)
        self.assertEqual(self.backups(), [])
        self.assertEqual(self.temp_packages(), [], "演练后临时包应清理\n" + log)

    def test_keep_releases_limit(self):
        """备份数量受 keep_releases 限制。"""
        for i in range(1, 5):
            self.write_artifact(("v%d" % i).encode(), 'echo ok > .started\n')
            self.run_job(panel.runner_deploy)
            time.sleep(1.05)  # 时间戳精度到秒
        self.assertLessEqual(len(self.backups()), 3,
                             "备份数不应超过 keep_releases=3，实际 %d" % len(self.backups()))

    def test_rollback_restores_latest_backup(self):
        """回滚：把最近一次备份换回 app。"""
        self.run_job(panel.runner_deploy)                      # v1
        self.write_artifact(b"v2", 'echo ok > .started\n')
        self.run_job(panel.runner_deploy)                      # v2，v1 进 bak
        self.assertEqual(self.read("out.jar"), b"v2")

        self.run_job(panel.runner_rollback)
        self.assertEqual(self.read("out.jar"), b"v1", "回滚后应回到 v1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
