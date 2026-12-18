"""Launcher factory — generates a cross-platform one-click launcher.

Produces a Python script (with tkinter GUI) that:
  1. Checks for Docker installation
  2. Builds + runs the product's Docker container
  3. Waits for the service health check
  4. Opens the browser to the service URL

For distribution, the script is bundled with a PyInstaller spec so it can be
compiled to a standalone .exe. In MVP mode, it ships as run.py (requires Python).
"""
from __future__ import annotations

import logging
from pathlib import Path

from config.settings import settings

log = logging.getLogger("empire.factory.launcher")

LAUNCHER_TEMPLATE = '''#!/usr/bin/env python3
"""Auto-generated one-click launcher for {product_name}.
Created by the Digital Empire Factory. Do not edit manually.
"""
import os
import sys
import time
import subprocess
import threading
import urllib.request
import tkinter as tk
from tkinter import ttk, messagebox

PRODUCT_NAME = "{product_name}"
SERVICE_URL = "{service_url}"
SERVICE_PORT = {service_port}
COMPOSE_FILE = "docker-compose.yml"
INTRO_TEXT = """{intro_text}"""


def is_docker_installed() -> bool:
    """Check if Docker is available on the system."""
    try:
        result = subprocess.run(
            ["docker", "--version"],
            capture_output=True, text=True, timeout=10,
            shell=(os.name == "nt"),
        )
        return result.returncode == 0
    except Exception:
        return False


def run_compose() -> subprocess.Popen:
    """Start the Docker Compose stack in the background."""
    cmd = ["docker", "compose", "-f", COMPOSE_FILE, "up", "-d", "--build"]
    if os.name == "nt":
        cmd = cmd  # keep as list; shell not needed
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=os.path.dirname(os.path.abspath(__file__)),
    )


def wait_for_service(timeout: int = 120, log_fn=print) -> bool:
    """Poll the service URL until it responds or timeout."""
    start = time.time()
    while time.time() - start < timeout:
        try:
            req = urllib.request.urlopen(SERVICE_URL, timeout=5)
            if req.status < 500:
                return True
        except Exception:
            pass
        time.sleep(3)
        log_fn(f"  Waiting for service... ({int(time.time() - start)}s)")
    return False


def open_browser():
    """Open the default browser to the service URL."""
    import webbrowser
    webbrowser.open(SERVICE_URL)


class LauncherApp:
    def __init__(self, root):
        self.root = root
        root.title(PRODUCT_NAME + " - 启动器")
        root.geometry("520x420")
        root.resizable(False, False)

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        # Header
        ttk.Label(root, text=PRODUCT_NAME, font=("", 18, "bold")).pack(pady=(20, 5))
        ttk.Label(root, text="一键启动 · 自动配置 · 无需命令行", font=("", 10)).pack(pady=(0, 15))

        # Intro frame
        intro_frame = ttk.LabelFrame(root, text="说明", padding=12)
        intro_frame.pack(fill="x", padx=20, pady=5)
        ttk.Label(intro_frame, text=INTRO_TEXT, wraplength=440, justify="left").pack()

        # Log area
        self.log_text = tk.Text(root, height=8, width=60, font=("Consolas", 9))
        self.log_text.pack(padx=20, pady=10)
        self.log_text.insert("end", "准备就绪。点击下方按钮启动。\\n")

        # Start button
        self.btn = ttk.Button(root, text="🚀 一键启动", command=self.on_start)
        self.btn.pack(pady=10)

        self.status = ttk.Label(root, text="状态: 待机", font=("", 9))
        self.status.pack(pady=(0, 10))

    def log(self, msg: str):
        self.log_text.insert("end", msg + "\\n")
        self.log_text.see("end")
        self.root.update_idletasks()

    def set_status(self, text: str):
        self.status.config(text=f"状态: {text}")

    def on_start(self):
        self.btn.config(state="disabled")
        self.set_status("检查环境...")
        threading.Thread(target=self._run_pipeline, daemon=True).start()

    def _run_pipeline(self):
        # Step 1: check Docker
        self.log("▶ 检查 Docker 安装...")
        if not is_docker_installed():
            self.set_status("需要 Docker")
            self.log("✗ 未检测到 Docker。")
            self.log("请先安装 Docker Desktop: https://docs.docker.com/desktop/")
            self.log("安装后重启此启动器。")
            self.root.after(0, lambda: messagebox.showwarning(
                "需要 Docker",
                "未检测到 Docker。\\n请安装 Docker Desktop 后重试。\\n\\n下载地址:\\nhttps://docs.docker.com/desktop/",
            ))
            self.btn.config(state="normal")
            return
        self.log("✓ Docker 已安装")

        # Step 2: docker compose up
        self.set_status("正在启动服务...")
        self.log("▶ 正在构建并启动容器（首次可能需要几分钟）...")
        try:
            proc = run_compose()
            for line in proc.stdout:
                self.log(f"  {line.rstrip()}")
            proc.wait(timeout=300)
        except subprocess.TimeoutExpired:
            self.log("⚠ 构建超时，但服务可能已启动，继续检测...")
        except Exception as e:
            self.log(f"✗ 启动出错: {e}")
            self.set_status("启动失败")
            self.btn.config(state="normal")
            return

        # Step 3: wait for health
        self.set_status("等待服务就绪...")
        self.log(f"▶ 等待服务就绪 ({SERVICE_URL})...")
        if wait_for_service(timeout=120, log_fn=self.log):
            self.log("✓ 服务已就绪！")
            self.set_status("运行中 ✓")
            self.log(f"▶ 正在打开浏览器: {SERVICE_URL}")
            open_browser()
        else:
            self.log("⚠ 服务未在超时内响应。")
            self.log("请检查 Docker Desktop 是否正常运行。")
            self.set_status("超时")
            self.root.after(0, lambda: messagebox.showwarning(
                "服务未就绪",
                f"服务未在120秒内响应。\\n请检查 Docker 是否正常运行，然后重试。\\n\\n手动访问: {SERVICE_URL}",
            ))
            self.btn.config(state="normal")


def main():
    # Ensure we run from the script's directory (so compose file is found)
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    root = tk.Tk()
    LauncherApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
'''

COMPOSE_TEMPLATE = """version: "3.9"

services:
  {service_name}:
    build: .
    ports:
      - "{service_port}:{service_port}"
    environment:
      - TZ=Asia/Shanghai
{env_vars}
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:{service_port}/"]
      interval: 10s
      timeout: 5s
      retries: 5
"""

FAQ_TEMPLATE = """{product_name} — 常见问题
==================================================

Q: 启动器提示"未检测到 Docker"怎么办？
A: 请先安装 Docker Desktop（免费）。
   下载地址: https://docs.docker.com/desktop/
   安装后重启电脑，再次双击启动器即可。

Q: 启动很慢怎么办？
A: 首次启动需要下载依赖和构建镜像，通常需要 3-10 分钟。
   后续启动会快很多（秒级）。

Q: 浏览器没有自动打开？
A: 请手动访问: http://localhost:{port}

Q: 想要停止服务？
A: 打开终端，进入本文件夹，运行: docker compose down

Q: 遇到其他问题？
A: 请截图启动器日志窗口，联系卖家。

{custom_faq}
"""

USAGE_TEMPLATE = """{product_name} — 使用说明
==================================================

1. 确保 Docker Desktop 已安装并正在运行
2. 双击 run.py（或 run.exe）启动
3. 点击"一键启动"按钮
4. 等待浏览器自动打开

系统要求:
  - Windows 10/11 64位 或 macOS 或 Linux
  - Docker Desktop
  - 至少 4GB 可用内存

技术支持: 请通过购买渠道联系卖家
"""


def generate_launcher(
    product_name: str,
    service_port: int = 7860,
    service_url: str | None = None,
    intro_text: str = "",
    env_vars: list[str] | None = None,
    custom_faq: str = "",
    output_dir: Path | None = None,
) -> Path:
    """Generate launcher.py + docker-compose.yml + FAQ + usage docs.

    Returns the output directory containing all files.
    """
    if output_dir is None:
        output_dir = settings.storage_path / "launchers" / product_name.replace(" ", "_")
    output_dir.mkdir(parents=True, exist_ok=True)

    url = service_url or f"http://localhost:{service_port}"
    intro = intro_text or f"{product_name} 是一个开箱即用的工具包。点击下方按钮，系统将自动配置环境并启动服务，无需任何命令行操作。"

    # Launcher script — use .replace() instead of .format() to avoid
    # collisions with f-string expressions in the generated code.
    launcher_code = LAUNCHER_TEMPLATE
    launcher_code = launcher_code.replace("{product_name}", product_name)
    launcher_code = launcher_code.replace("{service_url}", url)
    launcher_code = launcher_code.replace("{service_port}", str(service_port))
    launcher_code = launcher_code.replace("{intro_text}", intro.replace('"', '\\"').replace("\n", "\\n"))
    (output_dir / "run.py").write_text(launcher_code, encoding="utf-8")

    # Docker compose
    env_block = ""
    if env_vars:
        env_block = "\n".join(f"      - {v}" for v in env_vars)
    compose = COMPOSE_TEMPLATE.format(
        service_name=product_name.replace(" ", "_").lower()[:30],
        service_port=service_port,
        env_vars=env_block,
    )
    (output_dir / "docker-compose.yml").write_text(compose, encoding="utf-8")

    # FAQ
    faq = FAQ_TEMPLATE.format(
        product_name=product_name,
        port=service_port,
        custom_faq=custom_faq,
    )
    (output_dir / "常见问题.txt").write_text(faq, encoding="utf-8")

    # Usage
    usage = USAGE_TEMPLATE.format(product_name=product_name)
    (output_dir / "使用说明.txt").write_text(usage, encoding="utf-8")

    # Windows batch wrapper (so users can double-click without Python installed if they have it)
    bat = f'@echo off\npython "%~dp0run.py"\npause\n'
    (output_dir / "启动.bat").write_text(bat, encoding="utf-8")

    # PyInstaller spec for building a standalone .exe
    spec = f'''# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for {product_name}
# Build with: pyinstaller {product_name.replace(" ", "_")}.spec
block_cipher = None
a = Analysis(['run.py'], pathex=[], binaries=[], datas=[], hiddenimports=[], hookspath=[], runtime_hooks=[], excludes=[], win_no_prefer_redirects=False, win_private_assemblies=False, cipher=block_cipher, noarchive=False)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='{product_name.replace(" ", "_")}_Launcher', debug=False, bootloader_ignore_signals=False, strip=False, upx=True, console=False, icon=None)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=True, upx_exclude=[], name='{product_name.replace(" ", "_")}_Launcher')
'''
    (output_dir / f"{product_name.replace(' ', '_')}.spec").write_text(spec, encoding="utf-8")

    log.info("Launcher generated at %s", output_dir)
    return output_dir
