"""Daemon launcher for the deploy panel.

start-panel.ps1 starts this file with pythonw.exe through WMI, so that

  * the panel gets no console window at all (pythonw is a GUI-subsystem
    interpreter: it never allocates one, so nothing can pop up),
  * the process is not tied to the terminal/session that started it
    (WMI-created processes are parented to WmiPrvSE.exe),
  * stdout/stderr still land in data/panel.log, because they are pointed
    at the log file here before panel.py runs.

Run it by hand only for debugging; normally start-panel.vbs/.bat does it.
"""

import io
import os
import runpy
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
PANEL_PY = os.path.join(HERE, "panel.py")
LOG = os.path.join(DATA, "panel.log")

CREATE_NO_WINDOW = 0x08000000


def silence_child_consoles() -> None:
    """让面板派生的每个子进程都不开控制台窗口。

    pythonw 自己没有控制台，ssh / git / tar / bash 这些控制台程序被启动时
    Windows 会给它们各建一个控制台窗口——短则几十毫秒的黑框闪现，正好出现在
    启动面板的健康探测、以及点「发布」时的构建/上传阶段。

    逐处给 subprocess 调用加 creationflags 容易漏，所以在这里一次性给
    subprocess.Popen 打上 CREATE_NO_WINDOW（run/check_output 内部都走 Popen）。
    只在 Windows 且本脚本（无控制台）运行时才需要。
    """
    if os.name != "nt":
        return
    original = subprocess.Popen.__init__

    def init(self, *args, **kwargs):
        flags = int(kwargs.get("creationflags") or 0)
        kwargs["creationflags"] = flags | CREATE_NO_WINDOW
        return original(self, *args, **kwargs)

    subprocess.Popen.__init__ = init


def stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    os.makedirs(DATA, exist_ok=True)
    os.chdir(HERE)

    silence_child_consoles()

    # line-buffered so the log is readable while the panel is running;
    # "locale" keeps the same encoding the old console redirect used (cp936 on
    # Chinese Windows), so Notepad shows the whole file correctly
    log = io.open(LOG, "a", encoding="locale", errors="replace", buffering=1)
    sys.stdout = log
    sys.stderr = log

    print("\n[%s] ---- panel starting (pythonw) ----" % stamp())
    sys.argv = [PANEL_PY]
    code = 0
    try:
        runpy.run_path(PANEL_PY, run_name="__main__")
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0
    except BaseException:
        print("[%s] panel crashed:" % stamp())
        import traceback
        traceback.print_exc()
        code = 1
    finally:
        print("[%s] ---- panel exited, code %s ----" % (stamp(), code))
        try:
            log.flush()
        except Exception:
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
