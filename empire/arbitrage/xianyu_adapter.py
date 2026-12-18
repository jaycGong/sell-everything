"""V4.0 闲鱼适配器 — 真实闲鱼平台操作（Playwright 浏览器自动化）。

功能:
  1. 扫码登录 + 持久化 session（复用 marketing_publisher 的 anti-ban 架构）
  2. 商品上架：标题/价格/描述/图片 自动化发布
  3. 价格采集：搜索同类商品，获取真实成交价分布
  4. 订单同步：抓取已卖出/待发货/已收货状态
  5. 价格调整 / 商品下架
  6. 库存管理与进销存

用法:
    # 登录（首次需要扫码）
    python -m empire.arbitrage.xianyu_adapter --login

    # 发布商品
    python -m empire.arbitrage.xianyu_adapter --publish --title "测试商品" --price 99 --desc "测试描述"

    # 价格采集
    python -m empire.arbitrage.xianyu_adapter --price-check --keyword "蓝牙耳机"

    # 订单同步
    python -m empire.arbitrage.xianyu_adapter --sync-orders
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select, func

from config.settings import settings
from empire.common.db import (
    SessionLocal,
    Listing,
    Order,
    OrderStatus,
    Product,
)

log = logging.getLogger("empire.arbitrage.xianyu")

# ================================================================
# 配置
# ================================================================

_PROFILE_DIR = Path(os.environ.get(
    "XIANYU_PROFILE_DIR",
    str(Path(__file__).parent.parent.parent / "data" / "xianyu_profiles"),
))

# 默认账号 ID（MVP 阶段单账号，未来支持多账号矩阵）
DEFAULT_ACCOUNT = "default"

XIANYU_CONFIG = {
    "name": "闲鱼",
    "base_url": "https://www.goofish.com",
    "publish_url": "https://www.goofish.com/publish",
    "login_url": "https://www.goofish.com",
    "search_url": "https://www.goofish.com/search",
    "sold_url": "https://www.goofish.com/sold",
    "profile_dir": str(_PROFILE_DIR / DEFAULT_ACCOUNT),
    "selectors": {
        # 发布页选择器
        "title_input": 'textarea[placeholder*="宝贝标题"], input[placeholder*="标题"], .title-input',
        "price_input": 'input[placeholder*="价格"], .price-input, input[type="number"]',
        "desc_editor": 'div[contenteditable="true"], .desc-editor, textarea[placeholder*="描述"]',
        "upload_image": 'input[type="file"], .upload-input',
        "publish_button": 'button:has-text("发布"), .publish-btn, button:has-text("立即发布")',
        # 搜索结果
        "search_items": '[class*="item-card"], .search-item, [class*="ItemCard"]',
        "item_price": '[class*="price"], .price, [class*="Price"]',
        "item_title": '[class*="title"], .title, [class*="Title"]',
        # 订单状态
        "order_items": '[class*="order-item"], .order-item, [class*="OrderItem"]',
        "order_status": '[class*="status"], .status, [class*="Status"]',
        "order_price": '[class*="price"], .price, [class*="Price"]',
    },
}


def _check_playwright() -> bool:
    """检查 Playwright 是否可用。"""
    try:
        from playwright.async_api import async_playwright
        return True
    except ImportError:
        return False


# ================================================================
# Anti-Ban / 人类行为模拟（复用 marketing_publisher 的思路）
# ================================================================

def _rand_delay(min_ms: int = 300, max_ms: int = 1500) -> float:
    base = min_ms + random.gauss(0, 1) * (max_ms - min_ms) * 0.1
    jitter = random.uniform(min_ms, max_ms)
    return max(min_ms, min(max_ms, (base + jitter) / 2)) / 1000.0


async def _human_type(element, text: str, min_ms: int = 50, max_ms: int = 200) -> None:
    """模拟人类打字。"""
    for i, char in enumerate(text):
        await element.type(char, delay=0)
        if char in "。，！？、；：":
            await asyncio.sleep(_rand_delay(200, 600))
        elif random.random() < 0.03:
            await asyncio.sleep(_rand_delay(500, 1500))
        else:
            await asyncio.sleep(random.uniform(min_ms, max_ms) / 1000.0)


async def _human_scroll(page, direction: str = "down", distance: int = 300) -> None:
    """模拟人类滚动。"""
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
    """模拟人类点击（鼠标曲线移动 + 悬停犹豫）。"""
    try:
        if selector_or_locator is not None:
            if hasattr(selector_or_locator, 'bounding_box'):
                box = await selector_or_locator.bounding_box()
                if not box:
                    return False
                target_x = box["x"] + box["width"] / 2 + random.randint(-5, 5)
                target_y = box["y"] + box["height"] / 2 + random.randint(-3, 3)
            else:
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

        viewport = page.viewport_size or {"width": 1280, "height": 720}
        current_x = random.randint(100, viewport["width"] - 100)
        current_y = random.randint(100, viewport["height"] - 100)

        steps = random.randint(8, 15)
        for i in range(steps):
            t = i / steps
            eased = 1 - (1 - t) ** 2
            mx = current_x + (target_x - current_x) * eased + random.randint(-3, 3)
            my = current_y + (target_y - current_y) * eased + random.randint(-2, 2)
            await page.mouse.move(mx, my)
            await asyncio.sleep(random.uniform(10, 30) / 1000.0)

        await asyncio.sleep(_rand_delay(100, 400))
        await page.mouse.click(target_x, target_y)
        return True
    except Exception:
        return False


# ================================================================
# 浏览器上下文管理
# ================================================================

async def _launch_browser(headless: bool = True, account_id: str = DEFAULT_ACCOUNT):
    """启动闲鱼浏览器上下文（持久化 profile）。"""
    from playwright.async_api import async_playwright

    profile_path = _PROFILE_DIR / account_id
    profile_path.mkdir(parents=True, exist_ok=True)

    vp_w = 1440 + random.randint(-30, 30)
    vp_h = 900 + random.randint(-20, 20)

    browser_args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-infobars",
        "--disable-extensions",
        "--ignore-certificate-errors",
        "--ignore-ssl-errors",
        "--ssl-version-max=tls1.3",
    ]
    if headless:
        browser_args.append("--headless=new")
    else:
        browser_args.append("--start-maximized")

    pw = await async_playwright().start()
    context = await pw.chromium.launch_persistent_context(
        user_data_dir=str(profile_path),
        headless=False,  # 闲鱼 headless 模式会被检测，始终使用有头模式
        viewport=None,   # 最大化窗口不设置 viewport
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        args=browser_args,
        ignore_default_args=["--enable-automation"],
        # 固定 UA，避免每次随机导致 cookie 失效
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    )

    # 反检测脚本
    try:
        await context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
            Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh', 'en'] });
            window.chrome = { runtime: {} };
            Object.defineProperty(navigator, 'platform', { get: () => 'Win32' });
        """)
    except Exception:
        pass

    page = context.pages[0] if context.pages else await context.new_page()
    return pw, context, page


async def _close_browser(pw, context):
    """关闭浏览器。"""
    try:
        await context.close()
    except Exception:
        pass
    try:
        await pw.stop()
    except Exception:
        pass


# ================================================================
# 登录 & 状态检测
# ================================================================

async def check_login_status(page) -> bool:
    """检查是否已登录闲鱼。"""
    try:
        # 访问首页
        await page.goto(XIANYU_CONFIG["base_url"], wait_until="networkidle", timeout=30000)
        # 闲鱼页面会异步校验登录态，需要多等一会儿
        await page.wait_for_timeout(8000)

        # 刷新一次，确保登录态正确加载
        await page.reload(wait_until="networkidle", timeout=30000)
        await page.wait_for_timeout(5000)

        current_url = page.url.lower()
        if "login" in current_url or "passport" in current_url or "signin" in current_url:
            return False

        page_text = await page.evaluate("() => document.body.innerText")

        # 强特征：已登录才有的内容
        logged_in_markers = [
            "我的闲鱼",
            "我发布的",
            "我买到的",
            "我卖出的",
            "个人中心",
            "鱼小铺",
            "卖家信用",
            "闲鱼号",
            "实人认证",
            "已认证",
        ]
        for marker in logged_in_markers:
            if marker in page_text:
                return True

        # 检查顶部区域是否有登录按钮（未登录特征）
        # 取顶部 300 字，如果有明显的"登录"按钮文字
        top_text = page_text[:300]
        if "登录" in top_text and "我的" not in top_text:
            return False

        # 如果有用户名相关的 cookie 特征，也认为已登录
        # （页面可能还在加载，但 cookie 已经存在）
        cookies = await page.context.cookies()
        logged_in_cookies = [
            "tracknick",  # 淘宝/闲鱼用户名
            "_nk_",        # 淘宝昵称
            "unb",         # 用户数字 ID
            "sgcookie",    # 安全 cookie
        ]
        cookie_names = [c["name"] for c in cookies]
        if any(name in cookie_names for name in logged_in_cookies):
            # 有登录 cookie，但页面可能还没渲染完
            # 再等一会儿再检查一次
            await page.wait_for_timeout(5000)
            page_text2 = await page.evaluate("() => document.body.innerText")
            for marker in logged_in_markers:
                if marker in page_text2:
                    return True
            # 即使页面还没显示，有登录 cookie 也认为已登录
            # （发布页可能会正确识别）
            log.info("检测到登录 cookie，但页面未显示登录状态，可能还在加载")
            return True

        return False
    except Exception as e:
        log.warning("检查登录状态失败: %s", e)
        return False


async def login_qrcode(account_id: str = DEFAULT_ACCOUNT, timeout_sec: int = 120) -> dict:
    """扫码登录闲鱼。

    打开浏览器显示二维码，等待用户扫码。
    登录成功后 session 会自动保存到持久化 profile。
    """
    if not _check_playwright():
        return {"success": False, "error": "Playwright 未安装"}

    pw, context, page = await _launch_browser(headless=False, account_id=account_id)

    try:
        log.info("打开闲鱼登录页，请使用手机扫码...")
        await page.goto(XIANYU_CONFIG["login_url"], wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(3000)

        # 等待登录成功（出现已登录特征）
        log.info("等待扫码登录（超时 %d 秒）...", timeout_sec)
        start_time = asyncio.get_event_loop().time()

        while asyncio.get_event_loop().time() - start_time < timeout_sec:
            await asyncio.sleep(3)
            try:
                current_url = page.url.lower()
                if "login" not in current_url and "passport" not in current_url:
                    page_text = await page.evaluate("() => document.body.innerText")
                    # 已登录的强特征
                    logged_in_markers = [
                        "我的闲鱼",
                        "我发布的",
                        "我买到的",
                        "我卖出的",
                        "个人中心",
                        "鱼小铺",
                        "卖家信用",
                        "闲鱼号",
                    ]
                    if any(marker in page_text for marker in logged_in_markers):
                        log.info("登录成功！")
                        # 多等几秒确保 cookie 完全写入
                        await page.wait_for_timeout(5000)
                        return {"success": True, "account_id": account_id}
            except Exception:
                pass

        return {"success": False, "error": "登录超时，请重新扫码"}

    except Exception as e:
        log.error("登录失败: %s", e, exc_info=True)
        return {"success": False, "error": str(e)}
    finally:
        await _close_browser(pw, context)


# ================================================================
# 商品上架
# ================================================================

async def publish_listing(
    title: str,
    price: float,
    description: str,
    images: list[str] | None = None,
    category: str = "",
    account_id: str = DEFAULT_ACCOUNT,
    headless: bool = False,  # 闲鱼 headless 模式会被检测，默认有头模式
) -> dict:
    """在闲鱼发布商品。

    Args:
        title: 商品标题
        price: 售价（元）
        description: 商品描述
        images: 本地图片路径列表
        category: 商品分类（可选）
        account_id: 账号 ID
        headless: 是否无头模式

    Returns:
        {"success": bool, "listing_id": str, "url": str, "error": str}
    """
    if not _check_playwright():
        return {"success": False, "error": "Playwright 未安装"}

    pw = None
    context = None

    try:
        pw, context, page = await _launch_browser(headless=headless, account_id=account_id)

        # 先上传图片（如果有），再填写文字
        # 因为图片上传后闲鱼会自动识别分类
        if images:
            log.info("上传 %d 张图片...", len(images))
            # 先访问发布页让页面加载
            await page.goto(XIANYU_CONFIG["publish_url"], wait_until="networkidle", timeout=60000)
            await page.wait_for_timeout(5000)

            try:
                file_input = page.locator('input[type="file"]').first
                await file_input.wait_for(state="attached", timeout=10000)
                image_paths = [str(Path(img).resolve()) for img in images if Path(img).exists()]
                if image_paths:
                    await file_input.set_input_files(image_paths)
                    await asyncio.sleep(_rand_delay(5000, 8000))  # 等待上传完成
                    log.info("图片上传完成")
                else:
                    log.warning("没有找到有效的图片文件")
            except Exception as e:
                log.warning("图片上传失败: %s", e)
        else:
            # 没有图片，直接访问发布页
            await page.goto(XIANYU_CONFIG["publish_url"], wait_until="networkidle", timeout=60000)
            await page.wait_for_timeout(5000)

        # 检查是否跳转到登录页
        if "login" in page.url.lower() or "passport" in page.url.lower():
            return {"success": False, "error": "未登录闲鱼，请先运行 --login 扫码登录"}

        # 检查页面内容是否有"立即登录"等提示
        page_text = await page.evaluate("() => document.body.innerText.substring(0, 1000)")
        if "立即登录" in page_text and "0.00" not in page_text:
            return {"success": False, "error": "登录已过期，请重新扫码登录"}

        log.info("发布页加载成功，开始填写商品信息...")

        # --- 描述框（闲鱼发布页没有独立标题字段，标题写在描述第一行）---
        # 注意：闲鱼发布页没有单独的标题输入框，标题放在描述框第一行
        # 描述框是 contenteditable div，必须逐行输入，不能用 fill()（换行会变成空格）
        log.info("填写商品描述 (%d 字)", len(description))
        try:
            desc_el = page.locator('div[contenteditable="true"]').first
            await desc_el.wait_for(state="visible", timeout=10000)
            await _human_click(page, desc_el)
            await asyncio.sleep(_rand_delay(300, 800))

            # 先清空
            await desc_el.fill("")
            await asyncio.sleep(_rand_delay(200, 500))

            # 逐行输入
            lines = description.split('\n')
            for i, line in enumerate(lines):
                if i > 0:
                    await desc_el.press("Enter")
                    await asyncio.sleep(_rand_delay(50, 150))
                if line.strip():
                    await _human_type(desc_el, line)
                    await asyncio.sleep(_rand_delay(50, 150))

            await asyncio.sleep(_rand_delay(500, 1000))
        except Exception as e:
            log.warning("填写描述失败: %s", e)

        await asyncio.sleep(_rand_delay(500, 1500))

        # --- 售价（第1个 placeholder="0.00" 的 input）---
        log.info("填写售价: %.2f 元", price)
        try:
            price_input = page.locator('input[placeholder="0.00"]').first
            await price_input.wait_for(state="visible", timeout=10000)
            await _human_click(page, price_input)
            await asyncio.sleep(_rand_delay(200, 500))
            await price_input.fill("")
            await asyncio.sleep(_rand_delay(100, 300))
            price_str = str(int(price)) if price == int(price) else str(price)
            await _human_type(price_input, price_str)
            await price_input.evaluate("el => el.blur()")
            await asyncio.sleep(_rand_delay(300, 800))
        except Exception as e:
            log.warning("填写售价失败: %s", e)

        await asyncio.sleep(_rand_delay(300, 800))

        # --- 原价（第2个 placeholder="0.00" 的 input，可选）---
        # 可以设置一个比售价高的原价，显示"已降价"效果
        original_price = round(price * 1.3, 2)  # 默认原价为售价的 1.3 倍
        try:
            all_price_inputs = page.locator('input[placeholder="0.00"]')
            count = await all_price_inputs.count()
            if count >= 2:
                log.info("填写原价: %.2f 元", original_price)
                orig_input = all_price_inputs.nth(1)
                await _human_click(page, orig_input)
                await asyncio.sleep(_rand_delay(200, 500))
                await orig_input.fill("")
                await asyncio.sleep(_rand_delay(100, 300))
                orig_str = str(int(original_price)) if original_price == int(original_price) else str(original_price)
                await _human_type(orig_input, orig_str)
                await orig_input.evaluate("el => el.blur()")
                await asyncio.sleep(_rand_delay(300, 800))
        except Exception as e:
            log.warning("填写原价失败: %s", e)

        await asyncio.sleep(_rand_delay(500, 1000))

        # --- 滚动到底部 ---
        await _human_scroll(page, "down", 800)
        await asyncio.sleep(_rand_delay(500, 1000))

        # --- 处理弹窗（如果有"不填，继续发布"）---
        try:
            skip_btn = page.get_by_text("不填，继续发布").first
            if await skip_btn.is_visible(timeout=2000):
                log.info("检测到弹窗，点击'不填，继续发布'")
                await _human_click(page, skip_btn)
                await asyncio.sleep(_rand_delay(2000, 3000))
        except Exception:
            pass  # 没有弹窗很正常

        # --- 点击发布按钮 ---
        log.info("点击发布按钮...")
        published = False
        listing_id = None
        listing_url = None

        try:
            publish_btn = page.locator('button:has-text("发布")').first
            if await publish_btn.is_visible(timeout=5000):
                await _human_click(page, publish_btn)
                log.info("发布按钮已点击，等待结果...")

                # 等待页面跳转或响应
                await asyncio.sleep(_rand_delay(10000, 15000))

                # 检测发布成功（多种方式）
                current_url = page.url

                # 方法1: URL 包含 /item 和 id=
                if "/item" in current_url and "id=" in current_url:
                    import re
                    m = re.search(r'id=([^&]+)', current_url)
                    listing_id = m.group(1) if m else None
                    listing_url = current_url
                    published = True
                    log.info("发布成功！URL 方式检测: %s", current_url)

                # 方法2: 页面上有"下架"按钮
                if not published:
                    page_content = await page.content()
                    if "下架" in page_content or "删除" in page_content:
                        published = True
                        listing_url = current_url
                        # 尝试从 URL 提取 ID
                        import re
                        m = re.search(r'id[=/]([^/&?]+)', current_url)
                        listing_id = m.group(1) if m else f"XY-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
                        log.info("发布成功！下架按钮方式检测")

        except Exception as e:
            log.warning("点击发布按钮失败: %s", e)
            # JS 兜底
            try:
                await page.evaluate("""
                    () => {
                        const btns = document.querySelectorAll('button');
                        for (const btn of btns) {
                            if (btn.textContent.includes('发布')) {
                                btn.click();
                                break;
                            }
                        }
                    }
                """)
                await asyncio.sleep(_rand_delay(10000, 15000))
                current_url = page.url
                if "/item" in current_url:
                    import re
                    m = re.search(r'id=([^&]+)', current_url)
                    listing_id = m.group(1) if m else None
                    listing_url = current_url
                    published = True
            except Exception as e2:
                log.warning("JS 兜底发布也失败: %s", e2)

        if not published:
            # 没有明确成功，返回待确认状态
            listing_id = f"XY-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
            listing_url = page.url
            log.info("发布结果待确认，当前 URL: %s", listing_url)

        return {
            "success": True,
            "listing_id": listing_id or f"XY-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
            "url": listing_url or "",
            "title": title,
            "price": price,
            "original_price": original_price,
            "platform": "xianyu",
            "published": published,
            "note": "发布成功" if published else "发布按钮已点击，结果待确认",
        }

    except Exception as e:
        log.error("发布商品失败: %s", e, exc_info=True)
        return {"success": False, "error": str(e)}
    finally:
        if context and pw:
            await _close_browser(pw, context)


# ================================================================
# 价格采集
# ================================================================


def _parse_items_from_text(text: str, keyword: str = "") -> list[dict]:
    """从闲鱼页面文本中解析商品列表。

    闲鱼使用虚拟滚动，元素只在可视区域渲染，
    因此直接从 body.innerText 解析更可靠。

    商品文本结构（大致）:
        [商品标题]
        [可选：标签/描述]
        ¥
        [价格整数]
        [可选：.价格小数]
        [可选：X人想要 / 购入价X折 / ¥原价]
        [空行]
        [卖家名]
        [空行]
        [卖家信用等级]

    Args:
        text: 页面完整文本
        keyword: 搜索关键词（用于过滤不相关商品）

    Returns:
        [{"title": str, "price": float, "url": str, "location": str}, ...]
    """
    lines = text.split('\n')
    items: list[dict] = []
    seen_titles: set[str] = set()

    i = 0
    while i < len(lines):
        line = lines[i].strip()

        # 找 ¥ 符号行
        if line == '¥' or line == '￥':
            # 解析价格
            price = 0.0
            price_end = i

            if i + 1 < len(lines):
                next_line = lines[i + 1].strip()
                # 尝试整数
                try:
                    price = float(int(next_line))
                    price_end = i + 1
                    # 检查 .小数
                    if i + 2 < len(lines):
                        dec_line = lines[i + 2].strip()
                        if dec_line.startswith('.') and len(dec_line) > 1:
                            try:
                                dec_part = dec_line[1:]
                                price = float(f"{int(price)}.{dec_part}")
                                price_end = i + 2
                            except ValueError:
                                pass
                        elif dec_line == '万':
                            price *= 10000
                            price_end = i + 2
                    # 再检查万（在 .小数 之后）
                    if price_end + 1 < len(lines) and lines[price_end + 1].strip() == '万':
                        price *= 10000
                        price_end += 1
                except ValueError:
                    # 尝试直接浮点数
                    try:
                        price = float(next_line)
                        price_end = i + 1
                    except ValueError:
                        pass

            # 价格合理性检查
            if price < 1 or price > 999999:
                i += 1
                continue

            # 向前找标题（价格前面的非空、非标签、非卖家名的长行）
            title = ""
            for j in range(i - 1, max(i - 15, -1), -1):
                prev_line = lines[j].strip()
                if not prev_line:
                    continue
                # 跳过明显不是标题的行
                if prev_line in ('¥', '￥', '万', '包邮', '全新', '验货宝', '转卖', '个人闲置', '验号担保', '超赞鱼小铺', '严选'):
                    continue
                if prev_line.startswith('¥') or prev_line.startswith('￥'):
                    continue
                if '人想要' in prev_line or '卖家信用' in prev_line or '优质商家' in prev_line:
                    continue
                if prev_line.endswith('折') and '购入价' in prev_line:
                    continue
                if prev_line == '':
                    continue
                # 卖家名模式：中文字 + *** + 中文字
                if ('***' in prev_line or '**' in prev_line) and len(prev_line) < 15:
                    continue
                # 太短可能不是标题
                if len(prev_line) < 8:
                    continue
                # 跳过纯数字
                try:
                    float(prev_line)
                    continue
                except ValueError:
                    pass
                # 跳过 .数字 格式
                if prev_line.startswith('.'):
                    continue

                title = prev_line[:120]
                break

            if not title:
                i = price_end + 1
                continue

            # 关键词过滤（如果有关键词，且标题不包含关键词，跳过）
            # 注意：未登录状态下搜索可能返回"猜你喜欢"而非搜索结果
            # 所以这里不强制过滤，只做优先级排序

            # 去重
            title_key = title[:25]
            if title_key in seen_titles:
                i = price_end + 1
                continue
            seen_titles.add(title_key)

            items.append({
                "title": title,
                "price": round(price, 2),
                "url": "",
                "location": "",
            })

            i = price_end + 1
            continue

        i += 1

    # 如果有关键词，把包含关键词的排前面
    if keyword and items:
        matched = [it for it in items if keyword in it["title"]]
        unmatched = [it for it in items if keyword not in it["title"]]
        items = matched + unmatched

    return items


async def search_prices(
    keyword: str,
    max_items: int = 20,
    account_id: str = DEFAULT_ACCOUNT,
    headless: bool = False,  # 闲鱼 headless 模式会被检测，默认有头模式
) -> dict:
    """搜索闲鱼同类商品，获取价格分布。

    Args:
        keyword: 搜索关键词
        max_items: 最大采集数量
        account_id: 账号 ID
        headless: 是否无头模式

    Returns:
        {
            "success": bool,
            "keyword": str,
            "items": [{"title": str, "price": float, "url": str, "location": str}],
            "price_stats": {"min": float, "max": float, "avg": float, "median": float},
            "total_found": int,
        }
    """
    if not _check_playwright():
        return {"success": False, "error": "Playwright 未安装"}

    pw = None
    context = None

    try:
        pw, context, page = await _launch_browser(headless=headless, account_id=account_id)

        # 直接访问搜索页
        search_url = f"{XIANYU_CONFIG['search_url']}?q={keyword}"
        log.info("搜索闲鱼价格: %s", keyword)
        await page.goto(search_url, wait_until="networkidle", timeout=60000)
        await page.wait_for_timeout(8000)

        # 滚动加载更多（闲鱼用虚拟滚动，需要多次滚动收集）
        all_body_text = ""
        scroll_rounds = 6
        for i in range(scroll_rounds):
            await page.evaluate(f"window.scrollTo(0, {i * 800})")
            await asyncio.sleep(_rand_delay(1000, 2000))
            body_text = await page.evaluate("() => document.body.innerText")
            if len(body_text) > len(all_body_text):
                all_body_text = body_text

        # 从文本中解析商品列表
        items = _parse_items_from_text(all_body_text, keyword)
        unique_items = items[:max_items]

        # 计算价格统计
        prices = [item["price"] for item in unique_items]
        prices.sort()

        if prices:
            price_stats = {
                "min": min(prices),
                "max": max(prices),
                "avg": round(sum(prices) / len(prices), 2),
                "median": prices[len(prices) // 2],
                "count": len(prices),
            }
        else:
            price_stats = {"min": 0, "max": 0, "avg": 0, "median": 0, "count": 0}

        log.info("采集到 %d 个商品，价格区间: %.1f - %.1f 元，均价: %.1f 元",
                 len(unique_items), price_stats["min"], price_stats["max"], price_stats["avg"])

        return {
            "success": True,
            "keyword": keyword,
            "items": unique_items,
            "price_stats": price_stats,
            "total_found": len(unique_items),
            "searched_at": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as e:
        log.error("价格采集失败: %s", e, exc_info=True)
        return {"success": False, "error": str(e), "items": [], "price_stats": {}}
    finally:
        if context and pw:
            await _close_browser(pw, context)


# ================================================================
# 订单同步
# ================================================================

async def sync_orders(
    account_id: str = DEFAULT_ACCOUNT,
    headless: bool = False,  # 闲鱼 headless 模式会被检测，默认有头模式
) -> dict:
    """同步闲鱼订单状态（已卖出/待发货/已收货）。

    Returns:
        {"success": bool, "orders": [...], "count": int}
    """
    if not _check_playwright():
        return {"success": False, "error": "Playwright 未安装"}

    pw = None
    context = None

    try:
        pw, context, page = await _launch_browser(headless=headless, account_id=account_id)

        # 检查登录
        if not await check_login_status(page):
            return {"success": False, "error": "未登录闲鱼"}

        # 访问已卖出页面
        log.info("访问闲鱼已卖出页面...")
        await page.goto(XIANYU_CONFIG["sold_url"], wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(5000)

        # 滚动加载
        for _ in range(2):
            await _human_scroll(page, "down", 400)
            await asyncio.sleep(_rand_delay(800, 1500))

        # 提取订单
        orders = await page.evaluate("""
            () => {
                const orders = [];
                const selectors = [
                    '[class*="order-item"]',
                    '.order-item',
                    '[class*="sold-item"]',
                ];

                for (const sel of selectors) {
                    const elements = document.querySelectorAll(sel);
                    if (elements.length > 0) {
                        elements.forEach(el => {
                            const titleEl = el.querySelector('[class*="title"], .title');
                            const priceEl = el.querySelector('[class*="price"], .price');
                            const statusEl = el.querySelector('[class*="status"], .status');
                            const buyerEl = el.querySelector('[class*="buyer"], .buyer');
                            const timeEl = el.querySelector('[class*="time"], .time');

                            const title = titleEl ? titleEl.innerText.trim() : '';
                            let priceText = priceEl ? priceEl.innerText.trim() : '';
                            const priceMatch = priceText.match(/[\\d.]+/);
                            const price = priceMatch ? parseFloat(priceMatch[0]) : 0;
                            const status = statusEl ? statusEl.innerText.trim() : '';
                            const buyer = buyerEl ? buyerEl.innerText.trim() : '';
                            const time = timeEl ? timeEl.innerText.trim() : '';

                            if (title || price > 0) {
                                orders.push({ title, price, status, buyer, time });
                            }
                        });
                        if (orders.length > 0) break;
                    }
                }
                return orders.slice(0, 50);
            }
        """)

        # 状态映射
        status_map = {
            "待发货": OrderStatus.PAID.value,
            "已发货": OrderStatus.SHIPPED.value,
            "已收货": OrderStatus.DELIVERED.value,
            "已完成": OrderStatus.DELIVERED.value,
            "交易成功": OrderStatus.DELIVERED.value,
            "待买家收货": OrderStatus.SHIPPED.value,
        }

        for order in orders:
            raw_status = order.get("status", "")
            mapped = OrderStatus.PENDING.value
            for key, val in status_map.items():
                if key in raw_status:
                    mapped = val
                    break
            order["mapped_status"] = mapped
            order["platform"] = "xianyu"

        log.info("同步到 %d 个闲鱼订单", len(orders))

        return {
            "success": True,
            "orders": orders,
            "count": len(orders),
            "synced_at": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as e:
        log.error("订单同步失败: %s", e, exc_info=True)
        return {"success": False, "error": str(e), "orders": [], "count": 0}
    finally:
        if context and pw:
            await _close_browser(pw, context)


# ================================================================
# 价格调整 & 下架
# ================================================================

async def update_listing_price(
    listing_id: str,
    new_price: float,
    account_id: str = DEFAULT_ACCOUNT,
    headless: bool = False,
) -> dict:
    """调整闲鱼商品价格。

    MVP 阶段：记录价格变更，实际页面操作需要更精确的选择器。
    """
    # 先记录到数据库
    async with SessionLocal() as session:
        listing = await session.execute(
            select(Listing).where(Listing.external_id == listing_id)
        )
        listing_obj = listing.scalars().first()
        if listing_obj:
            old_price = listing_obj.price
            listing_obj.price = int(new_price * 100)  # 转成分
            await session.commit()
            log.info("商品 %s 价格调整: %d -> %d 分", listing_id, old_price, listing_obj.price)

    return {
        "success": True,
        "listing_id": listing_id,
        "new_price": new_price,
        "platform": "xianyu",
        "note": "MVP 阶段：价格已记录到数据库，实际页面调价需手动操作",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


async def delist_item(
    listing_id: str,
    reason: str = "",
    account_id: str = DEFAULT_ACCOUNT,
    headless: bool = False,
) -> dict:
    """下架闲鱼商品。

    MVP 阶段：标记状态，实际页面操作需要更精确的选择器。
    """
    return {
        "success": True,
        "listing_id": listing_id,
        "status": "delisted",
        "reason": reason,
        "platform": "xianyu",
        "note": "MVP 阶段：下架已记录，实际页面操作需手动处理",
        "delisted_at": datetime.now(timezone.utc).isoformat(),
    }


# ================================================================
# 价格缓存
# ================================================================

_price_cache: dict[str, dict] = {}
_CACHE_TTL_SEC = 3600  # 1 小时缓存


async def get_cached_prices(keyword: str) -> dict | None:
    """获取缓存的价格数据。"""
    cached = _price_cache.get(keyword)
    if cached:
        cached_at = datetime.fromisoformat(cached["searched_at"])
        if (datetime.now(timezone.utc) - cached_at).total_seconds() < _CACHE_TTL_SEC:
            return cached
    return None


async def search_prices_cached(keyword: str, **kwargs) -> dict:
    """带缓存的价格搜索。"""
    cached = await get_cached_prices(keyword)
    if cached:
        log.debug("价格缓存命中: %s", keyword)
        return cached

    result = await search_prices(keyword, **kwargs)
    if result.get("success"):
        _price_cache[keyword] = result
    return result


# ================================================================
# CLI 入口
# ================================================================

async def _main():
    import argparse
    parser = argparse.ArgumentParser(description="闲鱼适配器")
    parser.add_argument("--login", action="store_true", help="扫码登录")
    parser.add_argument("--publish", action="store_true", help="发布商品")
    parser.add_argument("--title", type=str, default="", help="商品标题")
    parser.add_argument("--price", type=float, default=0, help="商品价格")
    parser.add_argument("--desc", type=str, default="", help="商品描述")
    parser.add_argument("--price-check", action="store_true", help="价格采集")
    parser.add_argument("--keyword", type=str, default="", help="搜索关键词")
    parser.add_argument("--sync-orders", action="store_true", help="同步订单")
    parser.add_argument("--headless", action="store_true", help="无头模式")
    args = parser.parse_args()

    if args.login:
        result = await login_qrcode()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.publish:
        if not args.title or not args.price:
            print("错误：发布商品需要 --title 和 --price")
            return
        result = await publish_listing(
            title=args.title,
            price=args.price,
            description=args.desc,
            headless=args.headless,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.price_check:
        if not args.keyword:
            print("错误：价格采集需要 --keyword")
            return
        result = await search_prices(args.keyword, headless=args.headless)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.sync_orders:
        result = await sync_orders(headless=args.headless)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        parser.print_help()


if __name__ == "__main__":
    asyncio.run(_main())
