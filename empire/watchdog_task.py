# -*- coding: utf-8 -*-
"""EmpireWatchdog — 8000 底座健康检查守护（计划任务每分钟触发，幂等无竞态）。

设计：多个触发/多个实例并发时，谁先绑定 8000 谁活，另一个启动即退出（端口冲突
静默失败），不会造成双重实例或端口风暴。并行智能体杀掉 empire 后 ≤60s 自动拉回。
"""
import datetime
import os
import subprocess
import sys
import urllib.request

LOG = r"C:\Users\Administrator\AppData\Local\Temp\empire_watchdog.log"
PY = r"C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe"
WD = r"D:\work\硚口经信局\sell-everything"


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except Exception:
        pass


alive = False
try:
    with urllib.request.urlopen("http://127.0.0.1:8000/api/health", timeout=5) as r:
        alive = r.status == 200
except Exception:
    alive = False

if alive:
    sys.exit(0)

env = dict(os.environ)
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
    env.pop(k, None)

# 🔴 2026-12-19 修复：pythonw（计划任务宿主）内 subprocess.Popen spawn 子进程
# 不可靠（实测反复 exit code=5 且零输出——同"pythonw 内 spawn node 必挂死"族群）。
# 改用 Win32 ShellExecuteW（Explorer shell 代理启动，与 PowerShell Start-Process
# 同机制，实测可靠）。子进程 empire.server 自行读项目根 .env，不依赖继承环境。
def _spawn_server():
    import ctypes
    SW_HIDE = 0  # console 程序尽量隐藏；个别系统版本仍短暂可见（仅在服务已死时触发）
    r = ctypes.windll.shell32.ShellExecuteW(
        None, "open", PY, "-B -m empire.server", WD, SW_HIDE)
    return r  # >32 = 成功

try:
    ret = _spawn_server()
    if ret > 32:
        log("8000 not responding -> spawned new empire.server instance (ShellExecute)")
    else:
        log(f"8000 not responding -> ShellExecute failed, code={ret}; fallback Popen")
        CREATE_NO_WINDOW = 0x08000000
        DETACHED_PROCESS = 0x00000008
        subprocess.Popen([PY, "-B", "-m", "empire.server"], cwd=WD, env=env,
                         creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
                         close_fds=True)
        log("fallback Popen issued")
except Exception as e:
    log(f"spawn failed: {e}")
