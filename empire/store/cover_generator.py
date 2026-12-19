"""Cover Image Generator — 为产品生成专业封面图。

功能:
  1. 读取所有活跃产品
  2. 根据产品内容生成精准的封面图提示词
  3. 调用图像生成API生成封面图
  4. 保存图片到 data/cover_images/ 目录
  5. 更新数据库 cover_image_url 字段

Usage:
  python -m empire.store.cover_generator              # 为所有无封面图的产品生成
  python -m empire.store.cover_generator --product-id 2  # 为指定产品生成
  python -m empire.store.cover_generator --force         # 强制重新生成所有
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

log = logging.getLogger("empire.store.cover")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s", datefmt="%H:%M:%S")

# 图像生成 API
IMAGE_API_BASE = "https://trae-api-cn.mchost.guru/api/ide/v1/text_to_image"

# 项目路径
PROJECT_ROOT = Path(__file__).parent.parent.parent
DB_PATH = PROJECT_ROOT / "empire.db"
COVER_DIR = PROJECT_ROOT / "data" / "cover_images"

# 产品主题关键词到视觉元素的映射
TOPIC_VISUAL_MAP = {
    "ollama": "a sleek server rack with glowing AI model icons floating above, neural network connections, local AI deployment, futuristic server room",
    "stable diffusion": "AI art generation showcase, beautiful digital paintings being created on canvas, colorful pixel transformations, creative AI workflow",
    "comfyui": "node-based visual programming interface, connected workflow nodes forming a creative pipeline, artistic AI generation workspace",
    "autogpt": "autonomous AI agent robot executing tasks independently, circular task loop visualization, futuristic AI assistant",
    "whisper": "soundwave to text conversion, audio spectrum transforming into written words, speech recognition visualization, microphone and waveform",
    "hacker news": "curated tech news feed on clean interface, highlighted articles, knowledge filter concept, reading app design",
    "go 1.27": "Go programming language gopher mascot, clean code editor showing Go syntax, programming language evolution, modern development",
    "syncular": "data synchronization between multiple devices, connected nodes sharing information, real-time sync visualization, network topology",
    "openstreetmap": "detailed world map with POI markers, geographic data layers, cartographic interface, map application design",
    "uikit": "iOS app interface components, mobile UI elements, responsive design showcase, iPhone app development",
    "keyv": "key-value database visualization, data storage architecture, Node.js ecosystem, database management interface",
    ".env": "environment configuration files, secure vault with key-value pairs, development setup, security shield concept",
    "llm": "large language model brain visualization, AI text generation, neural network with text output, glowing AI core",
    "mcp": "model context protocol, AI tool integration hub, connected services and APIs, protocol bridge architecture",
    "adb": "android device control, smartphone debugging interface, mobile system management, device connection",
    "android": "android robot mascot, mobile device management, app uninstallation interface, smartphone customization",
    "usb-c": "USB-C cable with power delivery visualization, data transfer speed indicators, connector technology, cable design",
    "recommendation": "algorithm recommendation filtering, content curation, personalized feed, AI suggestion engine",
    "windows msi": "Windows installer package, software deployment, system registry and DLL configuration, installation wizard",
    "postgresql": "database elephant logo, SQL database management, high concurrency data processing, data warehouse",
    "claude": "AI coding assistant, code review interface, programming with AI help, developer tools",
    "iphone": "iPhone as server, mobile device running services, iOS system internals, smartphone technology",
    "monorepo": "unified code repository, multiple packages in one project, development architecture, code organization",
    "耳鸣": "tinnitus relief sound therapy, audio frequency treatment, health wellness app, sound wave healing",
    "voice": "voice-driven game interface, speech-controlled mystery game, interactive audio experience, voice recognition gaming",
    "weather": "Windows weather app optimization, system resource management, performance monitoring, weather dashboard",
    "ar glasses": "augmented reality glasses, AR overlay visualization, smart eyewear technology, futuristic HUD display",
}


def get_product_topic_key(name: str, tags: str) -> str:
    text = (name + " " + tags).lower()
    for key in TOPIC_VISUAL_MAP:
        if key.lower() in text:
            return key
    return ""


def craft_cover_prompt(product: dict) -> str:
    name = product["name"]
    ptype = str(product.get("product_type", ""))
    tags = product.get("tags", "")

    topic_key = get_product_topic_key(name, tags)
    visual_desc = TOPIC_VISUAL_MAP.get(topic_key, "modern digital product, technology concept, clean professional design")

    if "LAUNCHER" in ptype.upper():
        product_style = "one-click launcher, automated deployment, effortless setup, rocket launch concept"
    elif "INFO_GUIDE" in ptype.upper():
        product_style = "comprehensive guide book, knowledge resource, detailed tutorial, book and magnifying glass"
    else:
        product_style = "digital product, professional tool, software application"

    prompt = (
        f"Professional product cover image for a digital product. "
        f"Visual concept: {visual_desc}. "
        f"Style: modern, clean, tech-focused, with purple and blue gradient color scheme, "
        f"dark navy background, glowing neon accents, futuristic aesthetic. "
        f"The image should convey {product_style}. "
        f"High-quality, premium feel, eye-catching, suitable for e-commerce product listing. "
        f"3D render style, soft studio lighting, depth of field, no text, no watermark, no words. "
        f"Square composition, centered subject, clean negative space."
    )
    return prompt


def generate_cover_image(product: dict) -> tuple[str | None, str]:
    product_id = product["id"]
    prompt = craft_cover_prompt(product)

    log.info("Generating cover for product #%d: %s", product_id, product["name"])

    COVER_DIR.mkdir(parents=True, exist_ok=True)
    output_path = COVER_DIR / f"product_{product_id}.png"

    try:
        # 优先走 SAIG markyin 图片模型（wan2.7-image-pro），失败再走底座旧 API
        from config.settings import settings
        if settings.has_markyin:
            try:
                r = httpx.post(
                    f"{settings.markyin_base_url}/images/generations",
                    headers={"Authorization": f"Bearer {settings.markyin_api_key}"},
                    json={"model": settings.markyin_image_model, "prompt": prompt,
                          "n": 1, "size": "1024x1024", "stream": False},
                    timeout=180,
                )
                if r.status_code == 200:
                    data = r.json().get("data", [])
                    if data and data[0].get("url"):
                        img = httpx.get(data[0]["url"], timeout=120, follow_redirects=True)
                        if img.status_code == 200:
                            output_path.write_bytes(img.content)
                            log.info("Cover saved (markyin): %s (%d bytes)", output_path, len(img.content))
                            return f"/static/cover_images/product_{product_id}.png", prompt
                else:
                    log.warning("markyin image API %d: %s", r.status_code, r.text[:200])
            except Exception as e:
                log.warning("markyin image failed, falling back: %s", e)

        prompt_encoded = quote(prompt, safe="")
        url = f"{IMAGE_API_BASE}?prompt={prompt_encoded}&image_size=square"

        resp = httpx.get(url, timeout=120)

        if resp.status_code != 200:
            log.error("API error %d: %s", resp.status_code, resp.text[:200])
            return None, prompt

        content_type = resp.headers.get("content-type", "")
        if "image" not in content_type:
            log.error("Unexpected content type: %s", content_type)
            return None, prompt

        output_path.write_bytes(resp.content)
        log.info("Cover image saved: %s (%d bytes)", output_path, len(resp.content))

        cover_url = f"/static/cover_images/product_{product_id}.png"
        return cover_url, prompt

    except Exception as exc:
        log.error("Failed to generate cover for product #%d: %s", product_id, exc)
        return None, prompt


def update_database(product_id: int, cover_url: str, cover_prompt: str) -> None:
    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    cur.execute(
        "UPDATE products SET cover_image_url=?, cover_prompt=? WHERE id=?",
        (cover_url, cover_prompt, product_id),
    )
    conn.commit()
    conn.close()
    log.info("Database updated for product #%d: cover_image_url=%s", product_id, cover_url)


def generate_all_covers(force: bool = False) -> None:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        "SELECT id, name, product_type, price, description, marketing_copy, tags, cover_image_url "
        "FROM products WHERE is_active=1 ORDER BY id"
    )
    rows = cur.fetchall()
    conn.close()

    products = [dict(r) for r in rows]
    log.info("Found %d active products", len(products))

    name_to_cover: dict[str, str] = {}
    name_to_prompt: dict[str, str] = {}
    success_count = 0
    fail_count = 0
    skip_count = 0

    for p in products:
        pid = p["id"]
        name = p["name"]

        if p["cover_image_url"] and not force:
            log.info("Product #%d already has cover, skipping", pid)
            name_to_cover[name] = p["cover_image_url"]
            skip_count += 1
            continue

        if name in name_to_cover:
            cover_url = name_to_cover[name]
            prompt = name_to_prompt.get(name, craft_cover_prompt(p))
            update_database(pid, cover_url, prompt)
            log.info("Reused cover from same-name product for #%d", pid)
            success_count += 1
            continue

        cover_url, prompt = generate_cover_image(p)

        if cover_url:
            update_database(pid, cover_url, prompt)
            name_to_cover[name] = cover_url
            name_to_prompt[name] = prompt
            success_count += 1
            time.sleep(0.5)
        else:
            fail_count += 1

    log.info("Done: %d success, %d failed, %d skipped, %d total", success_count, fail_count, skip_count, len(products))


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--product-id", type=int, help="Generate cover for specific product")
    parser.add_argument("--force", action="store_true", help="Force regenerate all covers")
    args = parser.parse_args()

    if args.product_id:
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT id, name, product_type, price, description, marketing_copy, tags, cover_image_url "
            "FROM products WHERE id=?",
            (args.product_id,),
        )
        row = cur.fetchone()
        conn.close()
        if not row:
            log.error("Product #%d not found", args.product_id)
            sys.exit(1)
        product = dict(row)
        cover_url, prompt = generate_cover_image(product)
        if cover_url:
            update_database(product["id"], cover_url, prompt)
            log.info("Cover generated for product #%d", args.product_id)
        else:
            log.error("Failed to generate cover for product #%d", args.product_id)
    else:
        generate_all_covers(force=args.force)


if __name__ == "__main__":
    main()
