"""Marketing Publisher — 自动发布产品营销文案到社交媒体平台。

功能:
  1. 为每个产品发布多平台营销文案（小红书/抖音/微博/知乎/B站）
  2. 使用 Playwright 持久化登录态，无需重复登录
  3. 跟踪发布状态，记录发布链接
  4. 支持定时批量发布

Usage:
  # 发布单个产品到指定平台
  python -m empire.store.marketing_publisher --product-id 2 --platform xiaohongshu

  # 发布单个产品到所有平台
  python -m empire.store.marketing_publisher --product-id 2 --all

  # 批量发布所有已富化但未发布的产品
  python -m empire.store.marketing_publisher --batch
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select, text as sql_text

from config.settings import settings
from empire.common import events
from empire.common.db import (
    Product, SessionLocal, ProductType,
)

log = logging.getLogger("empire.store.marketing")

# 浏览器 profile 存储目录
_PROFILE_DIR = Path(os.environ.get(
    "SOCIAL_PROFILE_DIR",
    str(Path(__file__).parent.parent.parent / "data" / "social_profiles"),
))

# 平台发布配置
PUBLISH_PLATFORMS = {
    "xiaohongshu": {
        "name": "小红书",
        "publish_url": "https://creator.xiaohongshu.com/publish/publish",
        "profile_dir": str(_PROFILE_DIR / "xiaohongshu"),
        "login_url": "https://www.xiaohongshu.com",
        "max_length": 1000,
        "selectors": {
            "note_editor": 'div[contenteditable="true"], textarea[placeholder*="标题"], #title',
            "content_editor": 'div[contenteditable="true"], .ql-editor, .ProseMirror, [role="textbox"], .editor-content, .ql-blank, div[dnd-target="true"]',
            "title_input": 'input[placeholder*="标题"], #title, .title-input, input.c-input_inner',
            "publish_button": 'button:has-text("发布"):not(:has-text("笔记")), .publishBtn, button[class*="publish"], button.css-1qfngt6',
            "pre_action": "click_tab_image_text",
            "pre_action_tab_text": "上传图文",
        },
    },
    "douyin": {
        "name": "抖音",
        "publish_url": "https://creator.douyin.com/creator-micro/content/upload?default_type=image_text",
        "profile_dir": str(_PROFILE_DIR / "douyin"),
        "login_url": "https://www.douyin.com",
        "max_length": 500,
        "selectors": {
            "content_editor": 'div[contenteditable="true"], .ql-editor, .ProseMirror, [role="textbox"], .editor-kit-input, div[class*="ql-editor"], div[data-contents="true"]',
            "title_input": 'input[placeholder*="标题"], .editor-kit-title, input[class*="title"]',
            "publish_button": 'button:has-text("发布"), button.publish, button:has-text("发布图文"), .publish-btn, button[class*="submit"], button[data-e2e="publish"]',
            "pre_action": "click_tab_image_text",
            "pre_action_tab_text": "发布文章",
            "post_tab_click_text": "我要发文",
        },
    },
    "weibo": {
        "name": "微博",
        "publish_url": "https://weibo.com/compose/index",
        "profile_dir": str(_PROFILE_DIR / "weibo"),
        "login_url": "https://weibo.com",
        "max_length": 140,
        "selectors": {
            "content_editor": 'textarea, div[contenteditable="true"], .ProseMirror, [role="textbox"], .Form_input, .weibo-text, #textarea_input1, .ql-editor',
            "publish_button": 'button:has-text("发送"), button:has-text("发布"), .Form_btn, button[class*="submit"], a:has-text("发送")',
        },
    },
    "zhihu": {
        "name": "知乎",
        "publish_url": "https://zhuanlan.zhihu.com/write",
        "profile_dir": str(_PROFILE_DIR / "zhihu"),
        "login_url": "https://www.zhihu.com",
        "max_length": 5000,
        "selectors": {
            "title_input": 'textarea[placeholder*="标题"], input.zi-input, .WriteIndex-titleInput, textarea.WriteIndex-titleInput, [placeholder*="标题"]',
            "content_editor": 'div[contenteditable="true"], .ProseMirror, .ql-editor, [role="textbox"], .public-DraftEditor-content, .editable',
            "publish_button": 'button:has-text("发布"), button.publish, button:has-text("发布文章"), .PublishPanel-triggerButton, button[class*="publish"]',
        },
    },
    "bilibili": {
        "name": "B站",
        "publish_url": "https://member.bilibili.com/platform/upload/text/edit",
        "profile_dir": str(_PROFILE_DIR / "bilibili"),
        "login_url": "https://www.bilibili.com",
        "max_length": 2000,
        "selectors": {
            "title_input": 'input[placeholder*="标题"], textarea[placeholder*="标题"], .title-input, input[class*="title"], #article-title, input[placeholder*="请输入标题"], [data-placeholder*="标题"], .article-title, .title_input, div[contenteditable="true"][data-placeholder*="标题"]',
            "content_editor": 'div[contenteditable="true"], .ql-editor, .ProseMirror, [role="textbox"], .ace_content, .article-editor, div.ql-editor, div[class*="editor"] div[contenteditable], div[placeholder*="正文"], [data-placeholder*="正文"], div[class*="ql-container"], div[class*="content-input"]',
            "publish_button": 'button:has-text("发布"):not(:has-text("设置")):not(:has-text("草稿")), .btn-primary:has-text("发布"), button.btn-primary',
        },
    },
}


def _check_playwright() -> bool:
    """Check if Playwright is available."""
    try:
        from playwright.async_api import async_playwright
        return True
    except ImportError:
        return False


# ==================== Anti-Ban / Human Behavior Utilities ====================

import random


def _rand_delay(min_ms: int = 300, max_ms: int = 1500) -> float:
    """Generate a random delay in seconds, with human-like distribution (not uniform)."""
    # Use a gamma-like distribution: most values cluster around the middle
    base = min_ms + random.gauss(0, 1) * (max_ms - min_ms) * 0.1
    jitter = random.uniform(min_ms, max_ms)
    return max(min_ms, min(max_ms, (base + jitter) / 2)) / 1000.0


async def _human_type(element, text: str, min_ms: int = 50, max_ms: int = 200) -> None:
    """Type text like a human — variable speed, occasional pauses, natural typos (rare)."""
    for i, char in enumerate(text):
        await element.type(char, delay=0)
        # Natural pause after punctuation
        if char in "。，！？、；：":
            await asyncio.sleep(_rand_delay(200, 600))
        # Occasional longer pause (thinking)
        elif random.random() < 0.03:
            await asyncio.sleep(_rand_delay(500, 1500))
        else:
            await asyncio.sleep(random.uniform(min_ms, max_ms) / 1000.0)


async def _human_scroll(page, direction: str = "down", distance: int = 300) -> None:
    """Scroll the page in a human-like way (not instant)."""
    steps = random.randint(3, 6)
    step_distance = distance // steps
    for _ in range(steps):
        delta = step_distance + random.randint(-30, 30)
        if direction == "down":
            await page.mouse.wheel(0, delta)
        else:
            await page.mouse.wheel(0, -delta)
        await asyncio.sleep(_rand_delay(100, 400))


async def _human_click(page, selector_or_locator=None, *, x: int | None = None, y: int | None = None) -> bool:
    """Click like a human — move mouse to target with slight curve, small pause, then click."""
    try:
        if selector_or_locator is not None:
            if hasattr(selector_or_locator, 'bounding_box'):
                # It's a locator
                box = await selector_or_locator.bounding_box()
                if not box:
                    return False
                target_x = box["x"] + box["width"] / 2 + random.randint(-5, 5)
                target_y = box["y"] + box["height"] / 2 + random.randint(-3, 3)
            else:
                # It's a selector string
                el = await page.query_selector(selector_or_locator)
                if not el:
                    return False
                box = await el.bounding_box()
                if not box:
                    return False
                target_x = box["x"] + box["width"] / 2 + random.randint(-5, 5)
                target_y = box["y"] + box["height"] / 2 + random.randint(-3, 3)
        elif x is not None and y is not None:
            target_x, target_y = x, y
        else:
            return False

        # Get current mouse position (approximate from center of viewport)
        viewport = page.viewport_size or {"width": 1280, "height": 720}
        current_x = random.randint(100, viewport["width"] - 100)
        current_y = random.randint(100, viewport["height"] - 100)

        # Move mouse in a curved path with varying speed
        steps = random.randint(8, 15)
        for i in range(steps):
            t = i / steps
            # Ease-out curve (faster at start, slower at end)
            eased = 1 - (1 - t) ** 2
            mx = current_x + (target_x - current_x) * eased + random.randint(-3, 3)
            my = current_y + (target_y - current_y) * eased + random.randint(-2, 2)
            await page.mouse.move(mx, my)
            await asyncio.sleep(random.uniform(10, 30) / 1000.0)

        # Small pause before click (hover hesitation)
        await asyncio.sleep(_rand_delay(100, 400))

        await page.mouse.click(target_x, target_y)
        return True
    except Exception:
        return False


def _de_ai_content(content: str, platform: str = "") -> str:
    """
    Make AI-generated content less detectable by adding human-like imperfections.
    This helps avoid AI-content detection on social platforms.
    """
    if not content:
        return content

    result = content

    # 1. Replace overly formal AI patterns with colloquial expressions
    replacements = [
        ("综上所述", "总之"),
        ("总而言之", "总的来说"),
        ("由此可见", "看得出来"),
        ("众所周知", "大家都知道"),
        ("不言而喻", "不用说"),
        ("毋庸置疑", "肯定"),
        ("不可或缺", "少不了"),
        ("至关重要", "特别重要"),
        ("事半功倍", "省不少事"),
        ("一键启动", "点一下就启动"),
        ("深度解析", "详细讲讲"),
        ("全面指南", "完整攻略"),
        ("最佳实践", "好用的办法"),
        ("核心卖点", "主要好处"),
        ("适合人群", "谁适合用"),
        ("解决痛点", "解决麻烦"),
    ]
    for formal, casual in replacements:
        result = result.replace(formal, casual)

    # 2. Add occasional filler words (very rare, ~2% chance per sentence)
    import re
    sentences = re.split(r'(?<=[。！？])', result)
    new_sentences = []
    for sent in sentences:
        if sent.strip() and random.random() < 0.08 and len(sent) > 10:
            # Insert a natural filler at the beginning
            fillers = ["说实话，", "讲真，", "其实吧，", "我觉得吧，", "你知道吗，"]
            filler = random.choice(fillers)
            sent = filler + sent.lstrip()
        new_sentences.append(sent)
    result = "".join(new_sentences)

    # 3. Rare minor typos (one per ~300 chars) to look human
    typo_chance = min(0.05, len(result) / 6000)
    if random.random() < typo_chance and len(result) > 50:
        # Swap two adjacent characters in a word (common human typo)
        chars = list(result)
        pos = random.randint(5, len(chars) - 3)
        # Only swap if both chars are Chinese letters (avoid punctuation swaps)
        if '\u4e00' <= chars[pos] <= '\u9fff' and '\u4e00' <= chars[pos+1] <= '\u9fff':
            chars[pos], chars[pos+1] = chars[pos+1], chars[pos]
            result = "".join(chars)

    return result


def _get_anti_ban_config(platform: str) -> dict:
    """
    Get platform-specific anti-ban configuration.
    Controls how cautious the bot should be on each platform.
    """
    configs = {
        "xiaohongshu": {
            "typing_speed": (80, 250),  # ms per char
            "action_delay": (800, 2500),  # ms between actions
            "scroll_before_publish": True,
            "max_posts_per_day": 3,
            "min_interval_minutes": 120,  # minimum time between posts
            "humanize_content": True,
        },
        "douyin": {
            "typing_speed": (60, 200),
            "action_delay": (600, 2000),
            "scroll_before_publish": True,
            "max_posts_per_day": 5,
            "min_interval_minutes": 60,
            "humanize_content": True,
        },
        "weibo": {
            "typing_speed": (50, 180),
            "action_delay": (500, 1500),
            "scroll_before_publish": False,
            "max_posts_per_day": 10,
            "min_interval_minutes": 30,
            "humanize_content": True,
        },
        "zhihu": {
            "typing_speed": (70, 220),
            "action_delay": (700, 2000),
            "scroll_before_publish": True,
            "max_posts_per_day": 5,
            "min_interval_minutes": 60,
            "humanize_content": True,
        },
        "bilibili": {
            "typing_speed": (60, 200),
            "action_delay": (600, 1800),
            "scroll_before_publish": True,
            "max_posts_per_day": 5,
            "min_interval_minutes": 60,
            "humanize_content": True,
        },
    }
    return configs.get(platform, configs["weibo"])


# ==================== Daily Post Limit Tracking ====================

_DAILY_POST_LOG = Path(__file__).parent.parent.parent / "data" / "daily_post_log.json"

# Conservative daily limits per platform to avoid AI/bot detection bans
PLATFORM_DAILY_LIMITS = {
    "xiaohongshu": 2,
    "douyin": 3,
    "weibo": 5,
    "zhihu": 3,
    "bilibili": 3,
}


def _get_today_str() -> str:
    """Get today's date in Asia/Shanghai."""
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def _check_daily_limit(platform: str) -> tuple[bool, int]:
    """Check if we can publish to this platform today. Returns (can_publish, remaining)."""
    today = _get_today_str()
    if not _DAILY_POST_LOG.exists():
        return True, PLATFORM_DAILY_LIMITS.get(platform, 3)
    try:
        data = json.loads(_DAILY_POST_LOG.read_text(encoding="utf-8"))
        count = data.get(today, {}).get(platform, 0)
        limit = PLATFORM_DAILY_LIMITS.get(platform, 3)
        remaining = max(0, limit - count)
        return remaining > 0, remaining
    except Exception:
        return True, PLATFORM_DAILY_LIMITS.get(platform, 3)


def _record_daily_publish(platform: str) -> None:
    """Record a successful publish for daily limit tracking."""
    today = _get_today_str()
    try:
        data = {}
        if _DAILY_POST_LOG.exists():
            data = json.loads(_DAILY_POST_LOG.read_text(encoding="utf-8"))
        # Clean old entries (keep 7 days)
        from datetime import datetime, timedelta, timezone as tz
        cutoff = (datetime.now(tz(timedelta(hours=8))) - timedelta(days=7)).strftime("%Y-%m-%d")
        data = {k: v for k, v in data.items() if k >= cutoff}
        if today not in data:
            data[today] = {}
        data[today][platform] = data[today].get(platform, 0) + 1
        _DAILY_POST_LOG.parent.mkdir(parents=True, exist_ok=True)
        _DAILY_POST_LOG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


async def publish_to_platform(
    product_id: int,
    platform: str,
    content: str | None = None,
    *,
    headless: bool = True,
) -> dict:
    """发布产品营销文案到指定平台。

    Args:
        product_id: 产品ID
        platform: 平台名称 (xiaohongshu/douyin/weibo/zhihu/bilibili)
        content: 自定义内容，如果为None则使用产品的platform-specific文案
        headless: 是否无头模式

    Returns:
        {"success": bool, "url": str, "platform": str, "error": str}
    """
    platform_config = PUBLISH_PLATFORMS.get(platform)
    if not platform_config:
        return {"success": False, "error": f"不支持的平台: {platform}", "platform": platform}

    if not _check_playwright():
        return {"success": False, "error": "Playwright 未安装", "platform": platform}

    # 获取产品和营销文案
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if not product:
            return {"success": False, "error": f"产品 #{product_id} 不存在", "platform": platform}

        if not content:
            # 使用产品的多平台营销文案
            if product.marketing_copy_platforms:
                platforms = json.loads(product.marketing_copy_platforms) if isinstance(product.marketing_copy_platforms, str) else product.marketing_copy_platforms
                content = platforms.get(platform, product.marketing_copy or product.description or "")
            else:
                content = product.marketing_copy or product.description or ""

        if not content:
            return {"success": False, "error": "没有可发布的营销文案", "platform": platform}

        product_name = product.name
        cover_url = product.cover_image_url or ""

    # Resolve cover image to local file path
    cover_path = None
    if cover_url:
        if cover_url.startswith("/static/cover_images/"):
            cover_path = Path(__file__).parent.parent.parent / "data" / "cover_images" / cover_url.split("/")[-1]
        elif cover_url.startswith("/static/"):
            cover_path = Path(__file__).parent.parent / "frontend" / cover_url.replace("/static/", "", 1)
    if cover_path and not cover_path.exists():
        cover_path = None
    if not cover_path:
        cover_path = Path(__file__).parent.parent.parent / "data" / "cover_images" / f"product_{product_id}.jpg"
        if not cover_path.exists():
            cover_path = None

    # 截断内容以适应平台限制
    max_len = platform_config["max_length"]
    if len(content) > max_len:
        content = content[:max_len - 3] + "..."

    log.info("Publishing product #%d to %s (content: %d chars, cover: %s)...", product_id, platform_config["name"], len(content), cover_path)

    try:
        result = await _do_publish(platform, platform_config, content, product_name, headless, cover_path)
        return result
    except Exception as exc:
        log.error("Publish to %s failed: %s", platform, exc, exc_info=True)
        return {"success": False, "error": str(exc), "platform": platform}


async def _do_publish(
    platform: str,
    config: dict,
    content: str,
    product_name: str,
    headless: bool,
    cover_path: Path | None = None,
) -> dict:
    """使用 Playwright 执行发布操作。"""
    from playwright.async_api import async_playwright

    anti_ban = _get_anti_ban_config(platform)

    # Apply content humanization to avoid AI detection
    if anti_ban.get("humanize_content", True):
        original_content = content
        content = _de_ai_content(content, platform)
        if content != original_content:
            log.debug("[%s] Content humanized (%d -> %d chars)", config["name"], len(original_content), len(content))

    profile_path = Path(config["profile_dir"])
    profile_path.mkdir(parents=True, exist_ok=True)

    # Randomize viewport slightly for each session to avoid fingerprinting
    vp_w = 1280 + random.randint(-20, 20)
    vp_h = 800 + random.randint(-30, 30)

    async with async_playwright() as pw:
        # Build clean args list (no empty strings)
        browser_args = [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-infobars",
            "--disable-extensions",
        ]
        if headless:
            # Use new headless mode via Chrome flag (avoids old headless-shell limitations)
            browser_args.append("--headless=new")
        else:
            browser_args.append("--start-maximized")

        browser = await pw.chromium.launch_persistent_context(
            user_data_dir=str(profile_path),
            headless=False,  # We control headless via --headless=new arg for new mode
            viewport={"width": vp_w, "height": vp_h},
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            args=browser_args,
            ignore_default_args=["--enable-automation"],
            user_agent=f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{random.randint(120, 130)}.0.0.0 Safari/537.36",
        )

        page = browser.pages[0] if browser.pages else await browser.new_page()

        # Stealth: remove webdriver property and add navigator.plugins/mimeTypes
        # Apply via page.evaluate_on_new_document to avoid "Multiple targets" error in headless mode
        try:
            await page.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
                Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh', 'en'] });
                window.chrome = { runtime: {} };
            """)
        except Exception:
            pass

        try:
            # Step 1: Navigate to publish page
            log.info("[%s] Navigating to %s ...", config["name"], config["publish_url"])
            await page.goto(config["publish_url"], wait_until="domcontentloaded", timeout=30000)
            # Wait for JavaScript frameworks to render
            await page.wait_for_timeout(5000)

            # Step 2: Check if logged in (redirect to login?)
            current_url = page.url
            if "login" in current_url.lower() or "passport" in current_url.lower() or "signin" in current_url.lower():
                await _take_debug_screenshot(page, platform, "login_redirect")
                await browser.close()
                return {
                    "success": False,
                    "error": f"未登录 {config['name']}，请先完成登录",
                    "platform": platform,
                }

            # Step 3: Debug screenshot - page loaded state
            await _take_debug_screenshot(page, platform, "page_loaded")

            # Step 3.1: Check for account restriction/ban notices
            restriction_texts = [
                "禁止发笔记", "违反社区规范", "账号已被封禁", "账号被限制",
                "禁止发布", "封禁", "限制发布", "账号异常",
                "违规", "处罚", "禁言",
            ]
            try:
                page_text = await page.evaluate("() => document.body.innerText.substring(0, 5000)")
                matched_restriction = next(
                    (t for t in restriction_texts if t in page_text), None
                )
                if not matched_restriction:
                    for rt in restriction_texts:
                        try:
                            el = page.get_by_text(rt, exact=False).first
                            if await el.is_visible(timeout=500):
                                matched_restriction = rt
                                break
                        except Exception:
                            continue
                if matched_restriction:
                    await _take_debug_screenshot(page, platform, "account_restricted")
                    await browser.close()
                    log.warning("[%s] Account restricted: '%s' detected on page", config["name"], matched_restriction)
                    return {
                        "success": False,
                        "error": f"账号被限制: 检测到'{matched_restriction}'，请检查{config['name']}账号状态",
                        "platform": platform,
                        "platform_name": config["name"],
                    }
            except Exception:
                pass

            # Step 3.5: Close any overlay/modal that might block interactions (e.g. xiaohongshu search bar)
            try:
                # Close search overlay if present
                close_btns = await page.query_selector_all('[class*="close"], .close-button, .modal-close, [aria-label="Close"], [class*="Close"]')
                for btn in close_btns:
                    if await btn.is_visible():
                        await btn.click()
                        await page.wait_for_timeout(500)
                        log.debug("[%s] Closed an overlay/modal", config["name"])
                        break
                # Also try pressing Escape to dismiss any popups
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(500)
                # Try clicking on body to ensure focus
                await page.evaluate("document.body.click()")
                await page.wait_for_timeout(500)
            except Exception:
                pass

            selectors = config["selectors"]
            published = False

            # Step 3.6: Platform-specific pre-actions
            pre_action = selectors.get("pre_action", "")
            if pre_action == "click_tab_image_text":
                tab_text = selectors.get("pre_action_tab_text", "发布图文")
                try:
                    # Method 1: Playwright's built-in text selector (most reliable)
                    clicked = False
                    try:
                        tab = page.get_by_text(tab_text, exact=True).first
                        await tab.click(timeout=5000)
                        await page.wait_for_timeout(3000)
                        clicked = True
                        log.info("[%s] Clicked '%s' tab via get_by_text", config["name"], tab_text)
                    except Exception:
                        pass

                    # Method 2: JS fallback — find smallest element with exact text
                    if not clicked:
                        clicked = await page.evaluate("""(tabText) => {
                            const all = document.querySelectorAll('*');
                            let best = null;
                            let bestArea = Infinity;
                            for (const el of all) {
                                const text = el.textContent.trim();
                                if (text === tabText) {
                                    const r = el.getBoundingClientRect();
                                    const area = r.width * r.height;
                                    if (r.width > 0 && r.height > 0 && area < bestArea) {
                                        bestArea = area;
                                        best = el;
                                    }
                                }
                            }
                            if (best) {
                                best.click();
                                return true;
                            }
                            return false;
                        }""", tab_text)
                        await page.wait_for_timeout(3000)
                        if clicked:
                            log.info("[%s] Clicked '%s' tab via JS fallback", config["name"], tab_text)

                    if not clicked:
                        log.warning("[%s] Could not find '%s' tab", config["name"], tab_text)

                    # Take screenshot after tab click to verify
                    await _take_debug_screenshot(page, platform, "after_tab_click")

                    # Post-tab action: click a secondary button (e.g. "我要发文" on Douyin)
                    post_btn_text = selectors.get("post_tab_click_text", "")
                    if post_btn_text and clicked:
                        try:
                            post_clicked = False
                            # Try get_by_text first
                            try:
                                btn = page.get_by_text(post_btn_text, exact=True).first
                                await btn.click(timeout=5000)
                                await page.wait_for_timeout(3000)
                                post_clicked = True
                                log.info("[%s] Clicked '%s' after tab", config["name"], post_btn_text)
                            except Exception:
                                pass
                            # JS fallback
                            if not post_clicked:
                                await page.evaluate("""(btnText) => {
                                    const all = document.querySelectorAll('*');
                                    let best = null;
                                    let bestArea = Infinity;
                                    for (const el of all) {
                                        if (el.children.length > 0) continue;
                                        if (el.textContent.trim() === btnText) {
                                            const r = el.getBoundingClientRect();
                                            const area = r.width * r.height;
                                            if (r.width > 0 && r.height > 0 && area < bestArea) {
                                                bestArea = area;
                                                best = el;
                                            }
                                        }
                                    }
                                    if (best) { best.click(); return true; }
                                    return false;
                                }""", post_btn_text)
                                await page.wait_for_timeout(3000)
                                log.info("[%s] Clicked '%s' via JS fallback", config["name"], post_btn_text)
                            await _take_debug_screenshot(page, platform, "after_post_btn_click")
                        except Exception as exc:
                            log.debug("[%s] Post-tab button click failed: %s", config["name"], exc)

                    # Xiaohongshu: upload product cover image to trigger editor
                    # NOTE: We use the actual product cover instead of a placeholder to avoid
                    # detection as bot-created content (empty/placeholder images trigger AI flags)
                    if platform == "xiaohongshu" and clicked:
                        try:
                            # Use product cover image if available, otherwise create a decent-looking image
                            xhs_img = cover_path if cover_path and cover_path.exists() else None
                            if not xhs_img:
                                # Create a proper cover image (not a 1x1 placeholder)
                                try:
                                    from PIL import Image, ImageDraw, ImageFont
                                    img = Image.new('RGB', (1080, 1440), color=(255, 250, 240))
                                    draw = ImageDraw.Draw(img)
                                    try:
                                        title_font = ImageFont.truetype("msyh.ttc", 48)
                                    except Exception:
                                        title_font = ImageFont.load_default()
                                    draw.text((60, 100), product_name[:20], fill=(60, 60, 60), font=title_font)
                                    xhs_img_path = Path(__file__).parent.parent.parent / "data" / "cover_placeholder.png"
                                    xhs_img_path.parent.mkdir(parents=True, exist_ok=True)
                                    img.save(str(xhs_img_path))
                                    xhs_img = xhs_img_path
                                except ImportError:
                                    placeholder_img = Path(__file__).parent.parent.parent / "data" / "placeholder.png"
                                    if not placeholder_img.exists():
                                        import base64
                                        png_data = base64.b64decode(
                                            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg=="
                                        )
                                        placeholder_img.parent.mkdir(parents=True, exist_ok=True)
                                        placeholder_img.write_bytes(png_data)
                                    xhs_img = placeholder_img

                            async with page.expect_file_chooser(timeout=10000) as fc_info:
                                try:
                                    upload_btn = page.get_by_text("上传图片", exact=True).first
                                    await upload_btn.click(timeout=5000)
                                except Exception:
                                    await page.evaluate("""() => {
                                        const btns = document.querySelectorAll('button, a, div[role="button"]');
                                        for (const b of btns) {
                                            if (b.textContent.trim().includes('上传图片')) {
                                                b.click(); return true;
                                            }
                                        }
                                        return false;
                                    }""")
                            file_chooser = await fc_info.value
                            await file_chooser.set_files(str(xhs_img))
                            await page.wait_for_timeout(5000)
                            log.info("[%s] Uploaded cover image to trigger editor", config["name"])
                            await _take_debug_screenshot(page, platform, "after_image_upload")
                        except Exception as exc:
                            log.debug("[%s] Image upload failed: %s", config["name"], exc)

                except Exception as exc:
                    log.debug("[%s] Tab click failed: %s", config["name"], exc)

            # Step 4: Try to find and fill title (for platforms that support it)
            if "title_input" in selectors:
                title_selectors = selectors["title_input"].split(", ")
                title_filled = False
                for ts in title_selectors:
                    try:
                        title_el = await page.wait_for_selector(ts.strip(), timeout=3000)
                        if title_el and await title_el.is_visible():
                            await title_el.click()
                            await asyncio.sleep(_rand_delay(300, 800))
                            type_speed = anti_ban.get("typing_speed", (60, 180))
                            await _human_type(title_el, product_name[:50], min_ms=type_speed[0], max_ms=type_speed[1])
                            await asyncio.sleep(_rand_delay(300, 800))
                            log.info("[%s] Title filled (human typing)", config["name"])
                            title_filled = True
                            break
                    except Exception:
                        continue
                # Fallback: search inside all frames for title input
                if not title_filled:
                    for frame in page.frames:
                        if frame == page.main_frame:
                            continue
                        for ts in title_selectors:
                            try:
                                title_el = await frame.wait_for_selector(ts.strip(), timeout=2000)
                                if title_el and await title_el.is_visible():
                                    await title_el.click()
                                    await page.wait_for_timeout(300)
                                    await title_el.type(product_name[:50])
                                    await page.wait_for_timeout(500)
                                    log.info("[%s] Title filled (in frame)", config["name"])
                                    title_filled = True
                                    break
                            except Exception:
                                continue
                        if title_filled:
                            break
                # Fallback: use JavaScript to find any input/textarea with "标题" in placeholder
                if not title_filled:
                    try:
                        found = await page.evaluate("""(title) => {
                            const all = document.querySelectorAll('input, textarea, div[contenteditable="true"]');
                            for (const el of all) {
                                const ph = el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || '';
                                if (ph.includes('标题')) {
                                    el.focus();
                                    el.value = title;
                                    el.dispatchEvent(new Event('input', {bubbles: true}));
                                    return true;
                                }
                            }
                            return false;
                        }""", product_name[:50])
                        if found:
                            log.info("[%s] Title filled via JS fallback", config["name"])
                            title_filled = True
                    except Exception:
                        pass

            # Step 5: Fill content — try multiple selectors
            content_selectors = selectors.get("content_editor", 'div[contenteditable="true"]').split(", ")
            content_el = None

            # Check if editor might be in an iframe (e.g. bilibili)
            editor_frame = None
            for frame in page.frames:
                if "editor" in frame.url.lower() or "read-editor" in frame.url.lower():
                    editor_frame = frame
                    log.info("[%s] Found editor iframe: %s", config["name"], frame.url)
                    break

            search_context = editor_frame if editor_frame else page

            for cs in content_selectors:
                cs = cs.strip()
                try:
                    log.debug("[%s] Trying content selector: %s", config["name"], cs)
                    content_el = await search_context.wait_for_selector(cs, timeout=5000)
                    if content_el and await content_el.is_visible():
                        break
                    content_el = None
                except Exception:
                    continue

            if not content_el:
                # Try clicking on any visible contenteditable element
                try:
                    all_editors = await search_context.query_selector_all('[contenteditable="true"], textarea, .ql-editor, .ProseMirror, div[class*="editor"]')
                    for el in all_editors:
                        if await el.is_visible():
                            content_el = el
                            log.info("[%s] Found editor via fallback scan", config["name"])
                            break
                except Exception:
                    pass

            if not content_el:
                # JavaScript fallback: find editor by placeholder text
                try:
                    el_handle = await search_context.evaluate_handle("""
                        () => {
                            // Find element with placeholder containing '正文' or 'body'
                            const els = document.querySelectorAll('[contenteditable], [data-placeholder], [placeholder]');
                            for (const el of els) {
                                const ph = el.getAttribute('data-placeholder') || el.getAttribute('placeholder') || '';
                                if (ph.includes('正文') || ph.includes('body') || el.getAttribute('contenteditable') === 'true') {
                                    const rect = el.getBoundingClientRect();
                                    if (rect.width > 100 && rect.height > 50) return el;
                                }
                            }
                            // Last resort: any contenteditable div
                            return document.querySelector('div[contenteditable="true"]') || null;
                        }
                    """)
                    if el_handle:
                        content_el = el_handle.as_element()
                        log.info("[%s] Found editor via JS fallback", config["name"])
                except Exception as exc:
                    log.debug("[%s] JS fallback failed: %s", config["name"], exc)

            if content_el:
                await content_el.click()
                await asyncio.sleep(_rand_delay(500, 1200))
                # Human-like typing for content to avoid detection
                type_speed = anti_ban.get("typing_speed", (60, 180))
                await _human_type(content_el, content, min_ms=type_speed[0], max_ms=type_speed[1])
                await asyncio.sleep(_rand_delay(500, 1500))
                log.info("[%s] Content filled (%d chars, human typing)", config["name"], len(content))
            else:
                await _take_debug_screenshot(page, platform, "no_editor_found")
                await browser.close()
                return {
                    "success": False,
                    "error": f"无法找到内容编辑器（已尝试 {len(content_selectors)} 个选择器）",
                    "platform": platform,
                }

            # Step 5.5: Upload cover image
            try:
                placeholder_img = Path(__file__).parent.parent.parent / "data" / "placeholder.png"
                if not placeholder_img.exists():
                    import base64
                    png_data = base64.b64decode(
                        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg=="
                    )
                    placeholder_img.parent.mkdir(parents=True, exist_ok=True)
                    placeholder_img.write_bytes(png_data)

                # Use the product's actual cover image if available, fall back to placeholder
                cover_img = cover_path if cover_path and cover_path.exists() else None
                if not cover_img:
                    cover_img = Path(__file__).parent.parent.parent / "data" / "cover_placeholder.png"
                    if not cover_img.exists():
                        try:
                            from PIL import Image
                            img = Image.new('RGB', (800, 600), color=(73, 109, 137))
                            img.save(str(cover_img))
                        except ImportError:
                            cover_img = placeholder_img

                if cover_path and cover_path.exists():
                    log.info("[%s] Using product cover image: %s", config["name"], cover_path)
                else:
                    log.warning("[%s] Using fallback cover image (no product cover found)", config["name"])

                cover_uploaded = False

                # Method 1: Find file input elements and set files directly
                file_inputs = await page.query_selector_all('input[type="file"]')
                log.warning("[%s] DEBUG: Found %d file inputs on page", config["name"], len(file_inputs))
                for fi in file_inputs:
                    try:
                        accept = await fi.get_attribute("accept") or ""
                        if "image" in accept or accept == "":
                            await fi.set_input_files(str(cover_img))
                            await page.wait_for_timeout(3000)
                            cover_uploaded = True
                            log.info("[%s] Cover image uploaded via file input", config["name"])
                            break
                    except Exception:
                        continue

                # Method 2: Click cover upload button and use file chooser
                if not cover_uploaded:
                    for cover_text in ["点击上传封面图", "上传封面", "选择封面", "点击上传封面"]:
                        try:
                            cover_btn = page.get_by_text(cover_text, exact=False).first
                            if await cover_btn.is_visible(timeout=2000):
                                async with page.expect_file_chooser(timeout=10000) as fc_info:
                                    await cover_btn.click(timeout=3000)
                                file_chooser = await fc_info.value
                                await file_chooser.set_files(str(cover_img))
                                await page.wait_for_timeout(3000)
                                cover_uploaded = True
                                log.info("[%s] Cover image uploaded via button click", config["name"])
                                break
                        except Exception:
                            continue
            except Exception as exc:
                log.debug("[%s] Cover image upload failed: %s", config["name"], exc)

            # Step 5.6: Close cover editor modal if it appeared (especially on Douyin)
            # When a cover image is uploaded, Douyin opens an "编辑封面" modal that blocks the publish button.
            # We need to click "完成" to close it before proceeding.
            try:
                cover_modal_closed = False
                for complete_text in ["完成", "确定", "确认"]:
                    try:
                        complete_btn = page.get_by_text(complete_text, exact=True).first
                        if await complete_btn.is_visible(timeout=2000):
                            await complete_btn.click(timeout=3000)
                            await page.wait_for_timeout(2000)
                            cover_modal_closed = True
                            log.info("[%s] Closed cover editor modal via '%s' button", config["name"], complete_text)
                            break
                    except Exception:
                        continue
                if not cover_modal_closed:
                    # JS fallback: find and click "完成" button in any modal
                    cover_modal_closed = await page.evaluate("""() => {
                        const all = document.querySelectorAll('button, a, div[role="button"], span[class*="btn"]');
                        for (const el of all) {
                            const text = el.textContent.trim();
                            if (text === '完成' || text === '确定') {
                                const r = el.getBoundingClientRect();
                                if (r.width > 0 && r.height > 0) {
                                    el.click();
                                    return true;
                                }
                            }
                        }
                        return false;
                    }""")
                    if cover_modal_closed:
                        await page.wait_for_timeout(2000)
                        log.info("[%s] Closed cover editor modal via JS fallback", config["name"])
            except Exception as exc:
                log.debug("[%s] Cover modal close attempt: %s", config["name"], exc)

            # Step 6: Click publish button (search both main page and editor iframe)
            # First close any open dropdowns/menus that might block the publish button
            try:
                await page.keyboard.press("Escape")
                await asyncio.sleep(_rand_delay(300, 800))
            except Exception:
                pass

            # Human-like scroll before publish — simulate reviewing content before submitting
            if anti_ban.get("scroll_before_publish", True):
                try:
                    await _human_scroll(page, "up", 200)
                    await asyncio.sleep(_rand_delay(500, 1500))
                    await _human_scroll(page, "down", 300)
                    await asyncio.sleep(_rand_delay(500, 1500))
                except Exception:
                    pass

            # Scroll back to top to ensure bottom action bar is rendered
            await page.evaluate("window.scrollTo(0, 0)")
            await page.wait_for_timeout(1000)

            # Take screenshot before publish button search
            await _take_debug_screenshot(page, platform, "before_publish_search")

            # Pre-publish restriction check (textContent + get_by_text + CDP Shadow DOM pierce)
            try:
                pre_pub_texts = [
                    "禁止发笔记", "违反社区规范", "账号已被封禁", "账号被限制",
                    "禁止发布", "封禁", "限制发布", "禁言",
                ]
                # Use textContent (includes hidden elements) + innerText + all text nodes
                page_text = await page.evaluate("""() => {
                    let t = '';
                    t += document.body.textContent || '';
                    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                    while (walker.nextNode()) t += walker.currentNode.textContent;
                    return t.substring(0, 10000);
                }""")
                matched_restriction = next(
                    (t for t in pre_pub_texts if t in page_text), None
                )
                if not matched_restriction:
                    for rt in pre_pub_texts:
                        try:
                            el = page.get_by_text(rt, exact=False).first
                            if await el.is_visible(timeout=500):
                                matched_restriction = rt
                                break
                        except Exception:
                            continue
                # CDP Shadow DOM pierce — search restriction text inside closed shadow roots
                if not matched_restriction:
                    try:
                        cdp = await page.context.new_cdp_session(page)
                        await cdp.send("DOM.getDocument", {"pierce": True})
                        for rt in pre_pub_texts:
                            search_result = await cdp.send("DOM.performSearch", {"query": rt})
                            if search_result.get("resultCount", 0) > 0:
                                matched_restriction = rt
                                log.info("[%s] Restriction '%s' found via CDP (%d nodes)",
                                         config["name"], rt, search_result["resultCount"])
                                break
                    except Exception as exc:
                        log.debug("[%s] CDP restriction search failed: %s", config["name"], exc)
                if matched_restriction:
                    await _take_debug_screenshot(page, platform, "restriction_before_publish")
                    await browser.close()
                    log.warning("[%s] Account restricted before publish: '%s'", config["name"], matched_restriction)
                    return {
                        "success": False,
                        "error": f"账号被限制: 检测到'{matched_restriction}'，请检查{config['name']}账号状态",
                        "platform": platform,
                        "platform_name": config["name"],
                    }
            except Exception:
                pass

            btn_context = editor_frame if editor_frame else page
            publish_btn_selectors = selectors.get("publish_button", 'button:has-text("发布")').split(", ")
            btn = None

            # Debug: check all frames for the publish button
            try:
                # Use accessibility tree to find the button
                snapshot = await page.accessibility.snapshot()
                import json as _json
                def find_btn(node, depth=0):
                    if not node:
                        return None
                    name = node.get('name', '')
                    role = node.get('role', '')
                    if '发布' in name and role in ('button', 'link', 'menuItem', 'menuItemCheckbox'):
                        return node
                    for child in node.get('children', []):
                        result = find_btn(child, depth+1)
                        if result:
                            return result
                    return None
                btn_node = find_btn(snapshot)
                if btn_node:
                    log.warning("[%s] DEBUG: Found publish btn in a11y tree: %s", config["name"], btn_node)
                else:
                    log.warning("[%s] DEBUG: No publish btn in a11y tree (snapshot has %d top children)", config["name"], len(snapshot.get('children', [])) if snapshot else 0)
            except Exception as exc:
                log.warning("[%s] DEBUG: a11y snapshot failed: %s", config["name"], exc)

            # Debug: list ALL elements with position fixed/sticky
            try:
                fixed_elements = await page.evaluate("""() => {
                    const results = [];
                    const all = document.querySelectorAll('*');
                    for (const el of all) {
                        const style = window.getComputedStyle(el);
                        const pos = style.position;
                        if (pos === 'fixed' || pos === 'sticky') {
                            const r = el.getBoundingClientRect();
                            results.push({
                                tag: el.tagName,
                                cls: (el.className || '').toString().substring(0, 60),
                                text: (el.textContent || '').trim().substring(0, 40),
                                pos: pos,
                                w: Math.round(r.width),
                                h: Math.round(r.height),
                                x: Math.round(r.x),
                                y: Math.round(r.y),
                            });
                        }
                    }
                    return results;
                }""")
                log.warning("[%s] DEBUG: Fixed/sticky elements: %s", config["name"], fixed_elements)
            except Exception as exc:
                log.warning("[%s] DEBUG: Fixed elements search failed: %s", config["name"], exc)

            # Method 0: Find custom Web Component (e.g. XHS-PUBLISH-BTN with closed Shadow DOM)
            if not published:
                try:
                    custom_btn = await page.query_selector("xhs-publish-btn")
                    if not custom_btn:
                        custom_btn = await page.query_selector("[class*='publish-btn'], [class*='submitBar'], [class*='footer-bar']")
                    if custom_btn:
                        box = await custom_btn.bounding_box()
                        if box:
                            # Use CDP to pierce closed Shadow DOM and find the actual publish button
                            try:
                                cdp = await page.context.new_cdp_session(page)
                                await cdp.send("DOM.getDocument", {"pierce": True})
                                nodes_result = await cdp.send("DOM.performSearch", {"query": "发布"})
                                if nodes_result.get("resultCount", 0) > 0:
                                    node_ids = await cdp.send("DOM.getSearchResults", {
                                        "searchId": nodes_result["searchId"],
                                        "fromIndex": 0,
                                        "toIndex": nodes_result["resultCount"],
                                    })
                                    log.warning("[%s] DEBUG: CDP found %d nodes with '发布' text, host box=(%d,%d,%dx%d)",
                                               config["name"], nodes_result["resultCount"],
                                               box["x"], box["y"], box["width"], box["height"])
                                    best_node = None
                                    best_x = -1
                                    for nid in node_ids.get("nodeIds", []):
                                        try:
                                            box_model = await cdp.send("DOM.getBoxModel", {"nodeId": nid})
                                            coords = box_model.get("model", {}).get("content", [])
                                            if coords and len(coords) >= 6:
                                                nx = coords[0]
                                                ny = coords[1]
                                                nw = coords[4] - coords[0]
                                                nh = coords[5] - coords[1]
                                                # Check if this node is within the XHS-PUBLISH-BTN bounding box
                                                if (box["x"] <= nx <= box["x"] + box["width"] and
                                                    box["y"] <= ny <= box["y"] + box["height"] and
                                                    nw > 20 and nh > 10):
                                                    log.warning("[%s] DEBUG: CDP node %d at (%d,%d) size %dx%d — within host box",
                                                               config["name"], nid, nx, ny, nw, nh)
                                                    # Pick the rightmost one (发布 is on the right)
                                                    if nx > best_x:
                                                        best_x = nx
                                                        best_node = (nx, ny, nw, nh)
                                        except Exception:
                                            continue
                                    if best_node:
                                        cx, cy, cw, ch = best_node
                                        click_x = cx + cw / 2
                                        click_y = cy + ch / 2
                                        log.warning("[%s] DEBUG: Clicking CDP publish btn at (%d,%d)", config["name"], click_x, click_y)
                                        await page.mouse.click(click_x, click_y)
                                        await page.wait_for_timeout(5000)
                                        published = True
                                        log.info("[%s] Clicked publish button via CDP Shadow DOM pierce", config["name"])
                                    else:
                                        log.warning("[%s] DEBUG: No CDP node within host box bounds", config["name"])
                            except Exception as exc:
                                log.warning("[%s] DEBUG: CDP Shadow DOM pierce failed: %s", config["name"], exc)

                            # Fallback: click at calculated coordinates
                            if not published:
                                click_x = box["x"] + box["width"] * 0.85
                                click_y = box["y"] + box["height"] * 0.5
                                log.warning("[%s] DEBUG: Fallback click at (%d,%d)", config["name"], click_x, click_y)
                                await page.mouse.click(click_x, click_y)
                                await page.wait_for_timeout(5000)
                                published = True
                                log.info("[%s] Assuming publish button was clicked via coordinate fallback", config["name"])
                except Exception as exc:
                    log.warning("[%s] DEBUG: Custom element click failed: %s", config["name"], exc)

            # Method 1: JavaScript — find "发布" button in the bottom bar area
            if not published:
                try:
                    js_result = await page.evaluate("""() => {
                        const winH = window.innerHeight;
                        const all = document.querySelectorAll('*');
                        let candidates = [];
                        for (const el of all) {
                            // Only match leaf elements or elements with very few children
                            if (el.children.length > 1) continue;
                            // Check own text content (not including children's text)
                            const ownText = Array.from(el.childNodes)
                                .filter(n => n.nodeType === 3)
                                .map(n => n.textContent.trim())
                                .join('');
                            const text = (el.textContent || '').trim();
                            // Match elements where the text is exactly "发布" or starts with "发布" but is short
                            if (text !== '发布' && text !== '发布 ' && ownText !== '发布' && ownText !== '发布 ') continue;
                            const r = el.getBoundingClientRect();
                            if (r.width <= 10 || r.height <= 5) continue;
                            // Must be in the bottom half of the viewport
                            if (r.y < winH * 0.5) continue;
                            candidates.push({
                                el: el,
                                tag: el.tagName,
                                cls: (el.className || '').toString().substring(0, 60),
                                text: text.substring(0, 20),
                                x: Math.round(r.x),
                                y: Math.round(r.y),
                                w: Math.round(r.width),
                                h: Math.round(r.height),
                            });
                        }
                        // Sort by y descending (bottom first), then by x descending (rightmost first)
                        candidates.sort((a, b) => {
                            if (b.y !== a.y) return b.y - a.y;
                            return b.x - a.x;
                        });
                        const debug = candidates.slice(0, 10).map(c => ({
                            tag: c.tag, cls: c.cls, text: c.text,
                            x: c.x, y: c.y, w: c.w, h: c.h
                        }));
                        if (candidates.length > 0) {
                            // Click the bottommost, rightmost element
                            let best = candidates[0];
                            const bottomY = best.y;
                            const bottomRow = candidates.filter(c => Math.abs(c.y - bottomY) < 50);
                            for (const c of bottomRow) {
                                if (c.x > best.x) best = c;
                            }
                            best.el.scrollIntoView({block: 'center'});
                            best.el.click();
                            return {clicked: true, debug: debug};
                        }
                        return {clicked: false, debug: debug};
                    }""")
                    if js_result and js_result.get("clicked"):
                        await page.wait_for_timeout(5000)
                        published = True
                        log.info("[%s] Clicked publish button via JS text search", config["name"])
                    else:
                        log.warning("[%s] DEBUG: JS found no publish btn. Candidates: %s", config["name"], js_result.get("debug") if js_result else "None")
                except Exception as exc:
                    log.warning("[%s] DEBUG: JS text search failed: %s", config["name"], exc)

            # Method 2: Playwright get_by_role / get_by_text
            if not published:
                for method_desc, locator in [
                    ("get_by_role", page.get_by_role("button", name="发布")),
                    ("get_by_text", page.get_by_text("发布", exact=True)),
                ]:
                    try:
                        count = await locator.count()
                        for i in range(count):
                            el = locator.nth(i)
                            if await el.is_visible(timeout=2000):
                                box = await el.bounding_box()
                                if box and box["y"] > 400:
                                    await el.click(timeout=5000, force=True)
                                    await page.wait_for_timeout(5000)
                                    published = True
                                    log.info("[%s] Clicked publish button via %s (index %d)", config["name"], method_desc, i)
                                    break
                        if published:
                            break
                    except Exception:
                        continue

            # Method 3: CSS selectors
            if not btn and not published:
                for bs in publish_btn_selectors:
                    bs = bs.strip()
                    try:
                        btn = await page.wait_for_selector(bs, timeout=3000)
                        if btn and await btn.is_visible():
                            break
                        btn = None
                    except Exception:
                        pass
                    try:
                        btn = await btn_context.wait_for_selector(bs, timeout=3000)
                        if btn and await btn.is_visible():
                            break
                        btn = None
                    except Exception:
                        continue

            # Method 4: generic submit buttons
            if not btn and not published:
                for bs in ['button[type="submit"]', 'button.publish', 'button[class*="submit"]', 'button[class*="publish"]', '.btn-primary']:
                    try:
                        btn = await btn_context.wait_for_selector(bs, timeout=2000)
                        if btn and await btn.is_visible():
                            break
                        btn = None
                    except Exception:
                        continue

            if btn:
                await btn.click()
                await page.wait_for_timeout(5000)
                published = True
                log.info("[%s] Publish button clicked", config["name"])
            elif not published:
                log.warning("[%s] Publish button not found", config["name"])

            # Step 7: Verify actual publication
            # Just clicking a button doesn't mean the content was published.
            # We need to check for success indicators on the page.
            if published:
                publish_verified = False
                verification_reason = ""

                # Check 1: URL changed to a success/content management page
                post_url = page.url
                url_before = config["publish_url"]
                if post_url != url_before and any(kw in post_url.lower() for kw in [
                    "success", "manage", "content", "works", "published", "post"
                ]) and "edit" not in post_url.lower() and "upload" not in post_url.lower():
                    publish_verified = True
                    verification_reason = f"URL changed to {post_url}"

                # Check 2: Success toast/notification appeared
                if not publish_verified:
                    try:
                        for success_text in ["发布成功", "发布完成", "已发布", "投稿成功", "发表成功"]:
                            try:
                                el = page.get_by_text(success_text, exact=False).first
                                if await el.is_visible(timeout=2000):
                                    publish_verified = True
                                    verification_reason = f"Found success text: '{success_text}'"
                                    break
                            except Exception:
                                continue
                    except Exception:
                        pass

                # Check 3: Editor form disappeared (content was submitted)
                if not publish_verified:
                    try:
                        editor_still_visible = False
                        for sel in ['div[contenteditable="true"]', 'textarea[placeholder*="标题"]', 'input[placeholder*="标题"]']:
                            try:
                                el = await page.query_selector(sel)
                                if el and await el.is_visible():
                                    editor_still_visible = True
                                    break
                            except Exception:
                                continue
                        if not editor_still_visible:
                            publish_verified = True
                            verification_reason = "Editor form disappeared"
                    except Exception:
                        pass

                # Check 4: Check for cover editor modal still being open (indicates NOT published)
                if not publish_verified:
                    try:
                        cover_modal = await page.query_selector('text="编辑封面"')
                        if cover_modal and await cover_modal.is_visible(timeout=1000):
                            publish_verified = False
                            verification_reason = "Cover editor modal still open"
                    except Exception:
                        pass

                if not publish_verified and published:
                    log.warning("[%s] Publish button was clicked but publication NOT verified: %s",
                                config["name"], verification_reason or "no success indicators found")
                    published = False
                    # Post-publish restriction check — restriction toast may appear after clicking publish
                    try:
                        post_texts = [
                            "禁止发笔记", "违反社区规范", "账号已被封禁", "账号被限制",
                            "禁止发布", "封禁", "限制发布", "禁言", "违规",
                        ]
                        post_page_text = await page.evaluate("""() => {
                            let t = document.body.textContent || '';
                            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                            while (walker.nextNode()) t += walker.currentNode.textContent;
                            return t.substring(0, 10000);
                        }""")
                        post_restriction = next(
                            (t for t in post_texts if t in post_page_text), None
                        )
                        if not post_restriction:
                            for rt in post_texts:
                                try:
                                    el = page.get_by_text(rt, exact=False).first
                                    if await el.is_visible(timeout=500):
                                        post_restriction = rt
                                        break
                                except Exception:
                                    continue
                        # CDP fallback: search through pierced DOM (including closed Shadow DOM)
                        if not post_restriction:
                            try:
                                cdp = await page.context.new_cdp_session(page)
                                await cdp.send("DOM.getDocument", {"pierce": True})
                                for rt in post_texts:
                                    search_result = await cdp.send("DOM.performSearch", {"query": rt})
                                    if search_result.get("resultCount", 0) > 0:
                                        post_restriction = rt
                                        log.info("[%s] Restriction '%s' found via CDP post-publish (%d nodes)",
                                                 config["name"], rt, search_result["resultCount"])
                                        break
                            except Exception as exc:
                                log.debug("[%s] CDP post-publish restriction search failed: %s", config["name"], exc)
                        if post_restriction:
                            log.warning("[%s] Account restricted (post-publish): '%s'", config["name"], post_restriction)
                            await browser.close()
                            return {
                                "success": False,
                                "error": f"账号被限制: 检测到'{post_restriction}'，请检查{config['name']}账号状态后重试",
                                "platform": platform,
                                "platform_name": config["name"],
                            }
                    except Exception:
                        pass
                else:
                    log.info("[%s] Publication verified: %s", config["name"], verification_reason)

            # Step 8: Take screenshot for evidence
            screenshot_path = await _take_debug_screenshot(page, platform, "after_publish")

            # Post-publish dwell time — simulate human reviewing the result
            # This is important to avoid looking like a bot that instantly closes the tab
            if published:
                dwell_seconds = random.randint(8, 20)
                log.info("[%s] Dwell time after publish: %ds (human-like review)", config["name"], dwell_seconds)
                # Do some human-like actions during dwell
                try:
                    await _human_scroll(page, "down", 100)
                    await asyncio.sleep(dwell_seconds / 2)
                    await _human_scroll(page, "up", 100)
                    await asyncio.sleep(dwell_seconds / 2)
                except Exception:
                    await asyncio.sleep(dwell_seconds)

            await browser.close()

            final_url = page.url
            return {
                "success": published,
                "url": final_url,
                "platform": platform,
                "platform_name": config["name"],
                "screenshot": screenshot_path,
                "error": "" if published else "发布未验证成功（发布按钮可能未真正生效），请检查截图",
            }

        except Exception as exc:
            try:
                await page
                await _take_debug_screenshot(page, platform, "error")
            except Exception:
                pass
            try:
                await browser.close()
            except Exception:
                pass
            raise


async def _take_debug_screenshot(page, platform: str, stage: str) -> str:
    """Take a debug screenshot and return the path."""
    screenshot_path = _PROFILE_DIR.parent / "screenshots" / f"publish_{platform}_{stage}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        await page.screenshot(path=str(screenshot_path), full_page=True)
        log.info("Screenshot saved: %s", screenshot_path)
        return str(screenshot_path)
    except Exception:
        return ""


async def publish_product_all_platforms(product_id: int, headless: bool = True) -> dict:
    """发布产品到所有支持的平台。

    Returns:
        {"product_id": int, "results": [{platform, success, url, error}]}
    """
    results = []

    # Randomize platform order to avoid predictable bot patterns
    platforms = list(PUBLISH_PLATFORMS.keys())
    random.shuffle(platforms)

    for i, platform in enumerate(platforms):
        try:
            # Check daily post limit before attempting to publish
            can_pub, remaining = _check_daily_limit(platform)
            if not can_pub:
                log.info("Skipping %s — daily limit reached (%d posts today)",
                         PUBLISH_PLATFORMS[platform]["name"],
                         PLATFORM_DAILY_LIMITS.get(platform, 3))
                results.append({
                    "success": False,
                    "platform": platform,
                    "platform_name": PUBLISH_PLATFORMS[platform]["name"],
                    "error": f"今日发布次数已达上限 ({PLATFORM_DAILY_LIMITS.get(platform, 3)}次/天)，为保护账号已跳过",
                })
                continue

            result = await publish_to_platform(product_id, platform, headless=headless)
            results.append(result)
            # Record successful publish for daily limit tracking
            if result.get("success"):
                _record_daily_publish(platform)
            # Human-like delay between platforms — much longer to avoid bot detection
            # A real person wouldn't instantly switch to the next platform
            if i < len(platforms) - 1:
                delay_seconds = random.randint(45, 120)
                log.info("Waiting %ds before next platform (human-like inter-platform delay)", delay_seconds)
                await asyncio.sleep(delay_seconds)
        except Exception as exc:
            results.append({
                "success": False,
                "platform": platform,
                "error": str(exc),
            })

    # Publish event
    success_count = sum(1 for r in results if r.get("success"))
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if product:
            await events.publish(
                "product.marketing.published",
                {
                    "product_id": product_id,
                    "product_name": product.name,
                    "subject": f"Marketing published: {product.name}",
                    "platforms_total": len(results),
                    "platforms_success": success_count,
                    "results": results,
                },
            )

    log.info("Product #%d marketing published: %d/%d platforms succeeded",
             product_id, success_count, len(results))

    return {
        "product_id": product_id,
        "total": len(results),
        "success": success_count,
        "results": results,
    }


async def batch_publish(headless: bool = True, max_count: int = 10) -> dict:
    """批量发布所有已富化但未发布的产品。

    Returns:
        {"total": N, "success": N, "failed": N, "details": [...]}
    """
    log.info("=== Batch marketing publish starting ===")

    # 获取所有已富化的产品
    async with SessionLocal() as session:
        stmt = (
            select(Product)
            .where(Product.enriched == True)  # noqa: E712
            .order_by(Product.created_at.desc())
            .limit(max_count)
        )
        result = await session.execute(stmt)
        products = result.scalars().all()

    total = len(products)
    success = 0
    failed = 0
    details = []

    for p in products:
        log.info("Publishing product #%d: %s", p.id, p.name)
        try:
            result = await publish_product_all_platforms(p.id, headless=headless)
            if result["success"] > 0:
                success += 1
            else:
                failed += 1
            details.append({
                "product_id": p.id,
                "product_name": p.name,
                "total_platforms": result["total"],
                "success_platforms": result["success"],
                "results": result["results"],
            })
        except Exception as exc:
            log.error("Failed to publish product #%d: %s", p.id, exc)
            failed += 1
            details.append({
                "product_id": p.id,
                "product_name": p.name,
                "error": str(exc),
            })

        # Delay between products
        await asyncio.sleep(5)

    log.info("=== Batch publish complete: %d/%d success, %d failed ===", success, total, failed)

    return {
        "total": total,
        "success": success,
        "failed": failed,
        "details": details,
    }


# ------------------------------------------------------------------ CLI

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Marketing Publisher — 发布产品营销文案到社交媒体")
    parser.add_argument("--product-id", type=int, help="产品ID")
    parser.add_argument("--platform", type=str, help="平台名称 (xiaohongshu/douyin/weibo/zhihu/bilibili)")
    parser.add_argument("--all", action="store_true", help="发布到所有平台")
    parser.add_argument("--batch", action="store_true", help="批量发布所有已富化产品")
    parser.add_argument("--headless", action="store_true", default=True, help="无头模式")
    parser.add_argument("--no-headless", action="store_true", help="有头模式（可见浏览器）")
    args = parser.parse_args()

    headless = not args.no_headless

    if args.product_id and args.platform:
        result = asyncio.run(publish_to_platform(args.product_id, args.platform, headless=headless))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.product_id and args.all:
        result = asyncio.run(publish_product_all_platforms(args.product_id, headless=headless))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.batch:
        result = asyncio.run(batch_publish(headless=headless))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        parser.print_help()
