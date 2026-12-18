"""Playwright 社交媒体适配器 — 浏览器自动化采集登录态平台内容。

覆盖平台:
  国内: 小红书、抖音、微博、知乎
  国外: TikTok、X/Twitter、Instagram、Facebook

核心设计:
  1. 持久化浏览器上下文 — 每个平台独立 profile，登录态跨会话保持
  2. 平台专属解析器 — 每个平台的 DOM 结构不同，使用专属 CSS 选择器
  3. 关键词搜索模式 — 在平台内搜索关键词，提取帖子/评论
  4. 优雅降级 — Playwright 未安装时返回明确错误

使用方式:
  1. 首次使用: 运行 login 命令打开浏览器手动登录
     python -m empire.intelligence.adapters.social_playwright_adapter login xiaohongshu
  2. 配置 Channel: platform_type="xiaohongshu", sentiment_config={"keywords": [...]}
  3. 自动采集: 系统定时调用 adapter.fetch() 使用已保存的登录态
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .base import BaseChannelAdapter, ChannelAdapterError, CollectedText

log = logging.getLogger("empire.adapters.social_playwright")

# 浏览器 profile 存储目录
_PROFILE_DIR = Path(os.environ.get(
    "SOCIAL_PROFILE_DIR",
    str(Path(__file__).parent.parent.parent.parent / "data" / "social_profiles"),
))
_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

# 各平台痛点关键词
_PLATFORM_PAIN_KEYWORDS = {
    "xiaohongshu": [
        "求推荐", "怎么用", "不会用", "有没有", "求助", "求教程",
        "新手", "小白", "替代", "平替", "踩雷", "避坑", "后悔",
    ],
    "douyin": [
        "求推荐", "怎么用", "不会用", "有没有", "求助", "报错",
        "崩溃", "闪退", "新手", "小白", "教程",
    ],
    "weibo": [
        "求推荐", "有没有", "怎么用", "求助", "替代", "问题",
        "报错", "崩溃", "新手",
    ],
    "zhihu": [
        "求推荐", "怎么用", "有没有", "求助", "替代", "哪个好",
        "新手", "小白", "求教程", "求建议",
    ],
    "tiktok": [
        "how to", "tutorial", "help", "not working", "alternative",
        "recommend", "beginner", "guide", "fix", "error",
    ],
    "twitter": [
        "how to", "help", "not working", "alternative", "recommend",
        "any tool", "looking for", "need help", "frustrated",
    ],
    "instagram": [
        "how to", "tutorial", "help", "alternative", "recommend",
        "beginner", "guide",
    ],
    "facebook": [
        "how to", "help", "recommend", "looking for", "need help",
        "alternative", "any tool",
    ],
}


# ────────────────────────────────────────────── 平台配置

class PlatformConfig:
    """每个平台的搜索URL模板和内容选择器。"""

    def __init__(
        self,
        name: str,
        search_url: str,  # {keyword} placeholder
        profile_dir: str,
        login_url: str,
        content_selectors: list[str],
        title_selectors: list[str],
        author_selectors: list[str],
        wait_selector: str = "",
        scroll_count: int = 3,
        extra_headers: dict | None = None,
    ):
        self.name = name
        self.search_url = search_url
        self.profile_dir = profile_dir
        self.login_url = login_url
        self.content_selectors = content_selectors
        self.title_selectors = title_selectors
        self.author_selectors = author_selectors
        self.wait_selector = wait_selector
        self.scroll_count = scroll_count
        self.extra_headers = extra_headers or {}


PLATFORMS: dict[str, "PlatformConfig"] = {
    "xiaohongshu": PlatformConfig(
        name="小红书",
        search_url="https://www.xiaohongshu.com/search_result?keyword={keyword}&source=web_explore_feed",
        profile_dir=str(_PROFILE_DIR / "xiaohongshu"),
        login_url="https://www.xiaohongshu.com",
        content_selectors=[
            'section.note-item a.title span',
            'section.note-item a.title',
            'a.title span',
            'div[class*="desc"]',
            'span[class*="desc"]',
            'div[class*="note-content"]',
            'div[class*="content"] span',
        ],
        title_selectors=[
            'a.title span',
            'a.title',
            'div[class*="title"]',
        ],
        author_selectors=[
            '.author [class*="name"]',
            '.author',
            'span[class*="name"]',
            'div[class*="author"] span',
        ],
        wait_selector='section.note-item, [class*="note-item"], [class*="feed"] section, div[class*="explore"]',
        scroll_count=3,
    ),
    "douyin": PlatformConfig(
        name="抖音",
        search_url="https://www.douyin.com/search/{keyword}",
        profile_dir=str(_PROFILE_DIR / "douyin"),
        login_url="https://www.douyin.com",
        content_selectors=[
            'div[class*="video-desc"]',
            'span[class*="desc"]',
            'div[class*="title"] span',
            'a[class*="title"]',
        ],
        title_selectors=[
            'div[class*="title"]',
            'h3',
            'a[class*="title"]',
        ],
        author_selectors=[
            'span[class*="author"]',
            'a[class*="nickname"]',
            'span[class*="name"]',
        ],
        wait_selector='[class*="search-result"], [class*="video"], [class*="card"]',
        scroll_count=3,
    ),
    "weibo": PlatformConfig(
        name="微博",
        search_url="https://s.weibo.com/weibo?q={keyword}",
        profile_dir=str(_PROFILE_DIR / "weibo"),
        login_url="https://weibo.com",
        content_selectors=[
            'p[node-type="feed_list_content"]',
            'p.txt',
            '.card-wrap p.txt',
        ],
        title_selectors=[
            'a[node-type="feed_list_title"]',
            'h3',
            '.card-wrap .title a',
        ],
        author_selectors=[
            'a.name',
            '.card-wrap a.name',
            'a[node-type="feed_list_originNick"]',
        ],
        wait_selector='.card-wrap, [class*="card"]',
        scroll_count=3,
    ),
    "zhihu": PlatformConfig(
        name="知乎",
        search_url="https://www.zhihu.com/search?type=content&q={keyword}",
        profile_dir=str(_PROFILE_DIR / "zhihu"),
        login_url="https://www.zhihu.com/signin",
        content_selectors=[
            'div.ContentItem-content span.RichText',
            'div.RichContent-inner span.RichText',
            'div.SearchResult-Card div.ContentItem-content',
            'span.RichText',
        ],
        title_selectors=[
            'div.ContentItem-title a',
            'h2.ContentItem-title',
            'a[class*="ContentItem"]',
        ],
        author_selectors=[
            'div.AuthorInfo-meta a',
            'meta[itemprop="name"]',
            'a[data-za-detail-view-name]',
        ],
        wait_selector='div.SearchResult-Card, div.ContentItem, [class*="SearchResult"]',
        scroll_count=3,
    ),
    "tiktok": PlatformConfig(
        name="TikTok",
        search_url="https://www.tiktok.com/search?q={keyword}",
        profile_dir=str(_PROFILE_DIR / "tiktok"),
        login_url="https://www.tiktok.com/login",
        content_selectors=[
            'a[data-e2e="search-desc"]',
            'div[data-e2e="search-desc"]',
            'div[class*="CaptionText"]',
            'div[class*="DivContainer"] span',
            'span[class*="desc"]',
            'div[class*="Desc"]',
            'a[class*="video"] span',
            'div[class*="video-desc"]',
        ],
        title_selectors=[
            'a[data-e2e="search-desc"]',
            'div[class*="CaptionText"]',
            'h3',
            'a[class*="title"]',
        ],
        author_selectors=[
            'a[data-e2e="search-user"]',
            'span[class*="UserLink"]',
            'a[class*="author"]',
            'div[class*="author"] a',
            'a[class*="nickname"]',
        ],
        wait_selector='div[data-e2e="search_top"], div[data-e2e="search_video-item"], div[class*="search"], [class*="Result"], div[class*="DivItemContainer"]',
        scroll_count=3,
    ),
    "twitter": PlatformConfig(
        name="X/Twitter",
        search_url="https://x.com/search?q={keyword}&src=typed_query&f=live",
        profile_dir=str(_PROFILE_DIR / "twitter"),
        login_url="https://x.com/i/flow/login",
        content_selectors=[
            'div[data-testid="tweetText"]',
            'article div[class*="tweetText"]',
            'div[dir="auto"][data-testid="tweetText"]',
        ],
        title_selectors=[
            'article div[class*="title"]',
        ],
        author_selectors=[
            'div[data-testid="User-Name"] a',
            'span[class*="username"]',
            'a[role="link"] span',
        ],
        wait_selector='article, div[data-testid="tweetText"]',
        scroll_count=3,
    ),
    "instagram": PlatformConfig(
        name="Instagram",
        search_url="https://www.instagram.com/explore/tags/{keyword}/",
        profile_dir=str(_PROFILE_DIR / "instagram"),
        login_url="https://www.instagram.com/accounts/login/",
        content_selectors=[
            'div[class*="caption"]',
            'span[class*="caption"]',
            'div[class*="content"]',
            'ul div[class*="caption"]',
        ],
        title_selectors=[
            'h2',
            'div[class*="title"]',
        ],
        author_selectors=[
            'a[title]',
            'span[class*="username"]',
            'a[class*="author"]',
        ],
        wait_selector='article, div[class*="post"], [class*="Item"]',
        scroll_count=3,
    ),
    "facebook": PlatformConfig(
        name="Facebook",
        search_url="https://www.facebook.com/search/posts/?q={keyword}",
        profile_dir=str(_PROFILE_DIR / "facebook"),
        login_url="https://www.facebook.com/login",
        content_selectors=[
            'div[data-ad-comet-preview="message"]',
            'div[class*="userContent"]',
            'div[dir="auto"]',
            'span[dir="auto"]',
        ],
        title_selectors=[
            'h3 a span',
            'h3 span',
        ],
        author_selectors=[
            'h3 a',
            'span[class*="profile"]',
            'a[class*="author"]',
        ],
        wait_selector='div[class*="userContent"], article, [class*="post"]',
        scroll_count=3,
    ),
}


def _check_playwright() -> bool:
    """检查 Playwright 是否可用。"""
    try:
        from playwright.async_api import async_playwright  # noqa: F401
        return True
    except ImportError:
        return False


# ────────────────────────────────────────────── 适配器实现

class SocialPlaywrightAdapter(BaseChannelAdapter):
    """基于 Playwright 的社交媒体采集器。

    支持小红书、抖音、微博、知乎、TikTok、X/Twitter、Instagram、Facebook。
    每个平台使用独立的持久化浏览器上下文，登录态跨会话保持。
    """

    platform_type = "social_playwright"

    def __init__(self) -> None:
        self._pw_available = _check_playwright()

    async def fetch(self, channel_config: dict, source_id: str = "") -> list[CollectedText]:
        """从社交媒体平台采集痛点文本。

        channel_config 支持以下字段:
            - platform: str       平台名称 (xiaohongshu/douyin/weibo/zhihu/tiktok/twitter/instagram/facebook)
            - keywords: list[str] 搜索关键词列表
            - max_depth: int      最大采集条数
            - headless: bool      是否无头模式 (默认 True)
            - scroll_count: int   滚动加载次数
        """
        platform = channel_config.get("platform", "")
        keywords = channel_config.get("keywords", [])
        max_depth = channel_config.get("max_depth", 50)
        headless = channel_config.get("headless", True)
        scroll_count = channel_config.get("scroll_count", 0)

        if not self._pw_available:
            raise ChannelAdapterError(
                "Playwright 未安装。请运行: pip install playwright && playwright install chromium"
            )

        config = PLATFORMS.get(platform)
        if not config:
            raise ChannelAdapterError(f"不支持的平台: {platform}。支持: {list(PLATFORMS.keys())}")

        if not keywords:
            raise ChannelAdapterError("未配置搜索关键词")

        # 全局超时：整个采集过程最多 90 秒，防止阻塞事件循环
        try:
            return await asyncio.wait_for(
                self._do_fetch(platform, config, keywords, max_depth, headless, scroll_count, source_id),
                timeout=240,
            )
        except asyncio.TimeoutError:
            log.error("%s: 采集全局超时 (240s)，返回已收集的 %d 条", config.name, 0)
            return []

    async def _do_fetch(
        self, platform: str, config: "PlatformConfig", keywords: list[str],
        max_depth: int, headless: bool, scroll_count: int, source_id: str,
    ) -> list[CollectedText]:
        """实际采集逻辑（带超时保护）。"""
        from playwright.async_api import async_playwright

        all_texts: list[CollectedText] = []
        context = None

        try:
            async with async_playwright() as pw:
                # 启动浏览器（30秒超时）
                context = await asyncio.wait_for(
                    pw.chromium.launch_persistent_context(
                        user_data_dir=config.profile_dir,
                        headless=headless,
                        viewport={"width": 1280, "height": 800},
                        locale="zh-CN" if platform in ("xiaohongshu", "douyin", "weibo", "zhihu") else "en-US",
                        args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
                        ignore_default_args=["--enable-automation"],
                    ),
                    timeout=30,
                )

                # 反检测：移除 webdriver 标记
                await context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                    Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
                    Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN','zh','en']});
                """)

                page = context.pages[0] if context.pages else await context.new_page()

                for kw in keywords:
                    try:
                        # 每个关键词最多 60 秒
                        texts = await asyncio.wait_for(
                            self._search_platform(
                                page, config, kw, source_id, platform,
                                scroll_count or config.scroll_count,
                            ),
                            timeout=60,
                        )
                        all_texts.extend(texts)
                        # 关键词之间间隔
                        await asyncio.sleep(1)
                    except asyncio.TimeoutError:
                        log.warning("%s: 关键词 '%s' 搜索超时 (60s)，跳过", config.name, kw)
                    except Exception as exc:
                        log.warning("%s 搜索 '%s' 失败: %s", config.name, kw, exc)

        except asyncio.TimeoutError:
            log.error("%s: 浏览器启动超时 (30s)", config.name)
        except Exception as exc:
            log.error("%s: 采集异常: %s", config.name, exc)
        finally:
            if context:
                try:
                    await asyncio.wait_for(context.close(), timeout=5)
                except Exception:
                    pass  # 强制关闭

        # 过滤痛点内容
        pain_kws = _PLATFORM_PAIN_KEYWORDS.get(platform, [])
        if pain_kws:
            all_texts = self._filter_by_keywords(all_texts, pain_kws)

        all_texts = self._limit_depth(all_texts, max_depth)

        log.info("%s: 采集到 %d 条文本 (keywords=%s)",
                 config.name, len(all_texts), keywords)
        return all_texts

    async def _search_platform(
        self,
        page,
        config: "PlatformConfig",
        keyword: str,
        source_id: str,
        platform: str,
        scroll_count: int,
    ) -> list[CollectedText]:
        """在单个平台搜索关键词并提取内容。"""
        from urllib.parse import quote
        url = config.search_url.format(keyword=quote(keyword))

        log.info("%s: 搜索 '%s' → %s", config.name, keyword, url)
        await page.goto(url, wait_until="domcontentloaded", timeout=20000)

        # 等待 JS 渲染完成（网络空闲）
        try:
            await page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass  # networkidle 超时不阻断流程

        # 额外等待 2 秒让动态内容渲染
        await asyncio.sleep(2)

        # 检测登录失效/IP风控/验证码等异常
        current_url = page.url
        page_title = await page.title()
        body_text = ""
        try:
            body_text = await page.evaluate("document.body?.innerText?.substring(0, 500) || ''")
        except Exception:
            pass

        # 检测各种异常状态
        url_lower = current_url.lower()
        title_lower = (page_title or "").lower()

        if "login" in url_lower or "signin" in url_lower or "登录" in (body_text or "")[:200]:
            raise ChannelAdapterError(
                f"{config.name}: 登录态已失效，被重定向到登录页 ({current_url})"
            )
        if "安全限制" in (body_text or "") or "风控" in (body_text or "") or "error_code=300012" in url_lower:
            raise ChannelAdapterError(
                f"{config.name}: IP被风控拦截，请切换网络环境后重试"
            )
        if "验证码" in (page_title or "") or "captcha" in url_lower or "验证码中间页" in (page_title or ""):
            raise ChannelAdapterError(
                f"{config.name}: 需要验证码验证，Playwright无法自动通过"
            )
        if "something went wrong" in (body_text or "").lower() and "try again" in (body_text or "").lower():
            log.warning("%s: 服务器临时错误，尝试继续提取", config.name)

        # 等待内容加载（增加到 15 秒，给 JS 渲染足够时间）
        if config.wait_selector:
            try:
                await page.wait_for_selector(config.wait_selector, timeout=15000)
            except Exception:
                log.warning("%s: 等待选择器超时，继续提取", config.name)

        # 滚动加载更多内容
        actual_scroll = min(scroll_count, 5)
        for i in range(actual_scroll):
            try:
                await page.evaluate("window.scrollBy(0, 800)")
                await asyncio.sleep(1.5)
            except Exception:
                break

        # 提取内容
        texts = await self._extract_content(page, config, keyword, source_id, platform)

        # 兜底：如果精确选择器未匹配到内容，尝试通用提取
        if not texts:
            texts = await self._fallback_extract(page, config, keyword, source_id, platform)

        return texts

    async def _extract_content(
        self, page, config: "PlatformConfig", keyword: str,
        source_id: str, platform: str,
    ) -> list[CollectedText]:
        """从页面提取内容。"""
        texts: list[CollectedText] = []

        # 构建选择器列表为 JS 可用的格式
        content_selectors = config.content_selectors
        title_selectors = config.title_selectors
        author_selectors = config.author_selectors

        # 使用 page.evaluate 提取所有匹配元素的文本
        items = await page.evaluate("""
            (config) => {
                const results = [];
                const seen = new Set();

                // 尝试每个内容选择器
                for (const selector of config.contentSelectors) {
                    let elements;
                    try {
                        elements = document.querySelectorAll(selector);
                    } catch(e) { continue; }

                    elements.forEach(el => {
                        const text = el.innerText || el.textContent || '';
                        if (text.length < 10) return;
                        if (seen.has(text)) return;
                        seen.add(text);

                        // 尝试找到父元素中的标题和作者
                        let title = '';
                        let author = '';
                        let parent = el.closest('article, [class*="item"], [class*="card"], [class*="feed"], li, div[class*="container"]') || el.parentElement;

                        if (parent) {
                            for (const ts of config.titleSelectors) {
                                try {
                                    const tEl = parent.querySelector(ts);
                                    if (tEl && tEl.innerText) {
                                        title = tEl.innerText.trim();
                                        break;
                                    }
                                } catch(e) {}
                            }
                            for (const as of config.authorSelectors) {
                                try {
                                    const aEl = parent.querySelector(as);
                                    if (aEl) {
                                        author = aEl.innerText || aEl.getAttribute('title') || '';
                                        if (author) { author = author.trim(); break; }
                                    }
                                } catch(e) {}
                            }
                        }

                        results.push({
                            text: text.trim(),
                            title: title || text.substring(0, 50),
                            author: author,
                            url: window.location.href,
                        });
                    });

                    if (results.length >= 30) break;
                }

                return results;
            }
        """, {
            "contentSelectors": content_selectors,
            "titleSelectors": title_selectors,
            "authorSelectors": author_selectors,
        })

        for item in items:
            text = item.get("text", "").strip()
            if len(text) < 10:
                continue
            texts.append(CollectedText(
                text=text,
                url=item.get("url", ""),
                title=item.get("title", ""),
                author=item.get("author", ""),
                source_id=source_id,
                platform=platform,
                extra={
                    "search_keyword": keyword,
                    "content_type": "post",
                    "extracted_by": "playwright",
                },
            ))

        return texts

    async def _fallback_extract(
        self, page, config: "PlatformConfig", keyword: str,
        source_id: str, platform: str,
    ) -> list[CollectedText]:
        """兜底提取：当精确选择器失效时，从通用内容元素提取文本。"""
        try:
            items = await page.evaluate("""
                () => {
                    const results = [];
                    const seen = new Set();
                    
                    // 通用内容选择器：段落、帖子文本、描述区域
                    const genericSelectors = [
                        'p', 'div[dir="auto"]', 'span[class*="text"]',
                        'div[class*="desc"]', 'div[class*="content"]',
                        'div[class*="caption"]', 'div[class*="comment"]',
                        'article', '[data-testid="tweetText"]',
                        'div[class*="RichText"]', 'span[class*="RichText"]',
                    ];
                    
                    for (const selector of genericSelectors) {
                        let elements;
                        try {
                            elements = document.querySelectorAll(selector);
                        } catch(e) { continue; }
                        
                        for (const el of elements) {
                            const text = (el.innerText || el.textContent || '').trim();
                            if (text.length < 15) continue;
                            if (text.length > 2000) continue;  // 跳过过长的文本
                            if (seen.has(text)) continue;
                            
                            // 跳过导航/菜单/广告等无用文本
                            const lowerText = text.toLowerCase();
                            if (lowerText.includes('cookie') && text.length < 100) continue;
                            if (lowerText === 'accept' || lowerText === 'decline') continue;
                            if (lowerText.includes('privacy policy') && text.length < 80) continue;
                            if (lowerText.includes('all rights reserved')) continue;
                            if (lowerText.includes('javascript') && text.length < 60) continue;
                            
                            seen.add(text);
                            results.push({
                                text: text,
                                title: text.substring(0, 60),
                                author: '',
                                url: window.location.href,
                            });
                            if (results.length >= 20) break;
                        }
                        if (results.length >= 20) break;
                    }
                    return results;
                }
            """)
            
            texts = []
            for item in items:
                text = item.get("text", "").strip()
                if len(text) < 15:
                    continue
                texts.append(CollectedText(
                    text=text,
                    url=item.get("url", ""),
                    title=item.get("title", ""),
                    author=item.get("author", ""),
                    source_id=source_id,
                    platform=platform,
                    extra={
                        "search_keyword": keyword,
                        "content_type": "post",
                        "extracted_by": "playwright_fallback",
                    },
                ))
            
            if texts:
                log.info("%s: 兜底提取到 %d 条文本", config.name, len(texts))
            else:
                log.warning("%s: 兜底提取仍为空，页面可能需要登录或被风控", config.name)
            
            return texts
        except Exception as exc:
            log.warning("%s: 兜底提取失败: %s", config.name, exc)
            return []

    async def test_connection(self, channel_config: dict) -> dict:
        """测试平台连接（检查登录态）。"""
        platform = channel_config.get("platform", "")
        config = PLATFORMS.get(platform)

        if not config:
            return {"success": False, "message": f"不支持的平台: {platform}", "sample_count": 0, "samples": []}

        if not self._pw_available:
            return {
                "success": False,
                "message": "Playwright 未安装。运行: pip install playwright && playwright install chromium",
                "sample_count": 0, "samples": [],
            }

        from playwright.async_api import async_playwright

        try:
            async with async_playwright() as pw:
                context = await pw.chromium.launch_persistent_context(
                    user_data_dir=config.profile_dir,
                    headless=True,
                    args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
                    ignore_default_args=["--enable-automation"],
                )

                await context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                """)

                page = context.pages[0] if context.pages else await context.new_page()

                # 先访问首页检查登录态
                await page.goto(config.login_url, wait_until="domcontentloaded", timeout=15000)
                await asyncio.sleep(2)

                current_url = page.url
                title = await page.title()
                body_text = ""
                try:
                    body_text = await page.evaluate("document.body?.innerText?.substring(0, 500) || ''")
                except Exception:
                    pass

                await context.close()

                # 综合判断登录状态
                url_lower = current_url.lower()
                is_logged_in = True
                error_reason = ""

                if "login" in url_lower or "signin" in url_lower:
                    is_logged_in = False
                    error_reason = "被重定向到登录页"
                elif "安全限制" in body_text or "error_code=300012" in url_lower:
                    is_logged_in = False
                    error_reason = "IP被风控拦截"
                elif "验证码中间页" in title or "captcha" in url_lower:
                    is_logged_in = False
                    error_reason = "需要验证码验证"
                elif "扫描二维码登录" in body_text or "登录/注册" in body_text:
                    is_logged_in = False
                    error_reason = "登录态已失效"

                message = f"{config.name} {'已登录' if is_logged_in else '登录失效: ' + error_reason}"

                return {
                    "success": True,
                    "message": message,
                    "sample_count": 0,
                    "samples": [],
                    "logged_in": is_logged_in,
                    "error_reason": error_reason,
                    "current_url": current_url,
                    "page_title": title,
                }
        except Exception as exc:
            return {"success": False, "message": f"{config.name} 连接失败: {exc}", "sample_count": 0, "samples": []}


# ────────────────────────────────────────────── 登录工具

async def interactive_login(platform: str, headless: bool = False) -> dict:
    """打开浏览器让用户手动登录，登录态会保存到 profile 目录。

    用法:
        python -m empire.intelligence.adapters.social_playwright_adapter login xiaohongshu
    """
    config = PLATFORMS.get(platform)
    if not config:
        return {"success": False, "message": f"不支持的平台: {platform}"}

    if not _check_playwright():
        return {"success": False, "message": "Playwright 未安装。运行: pip install playwright && playwright install chromium"}

    from playwright.async_api import async_playwright

    log.info("启动 %s 登录浏览器...", config.name)
    log.info("请在打开的浏览器中手动登录，登录完成后按回车键继续...")

    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=config.profile_dir,
            headless=headless,
            viewport={"width": 1280, "height": 800},
            locale="zh-CN" if platform in ("xiaohongshu", "douyin", "weibo", "zhihu") else "en-US",
        )
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(config.login_url, wait_until="domcontentloaded")

        # 等待用户手动登录
        log.info("浏览器已打开 %s，请手动登录...", config.login_url)
        log.info("登录完成后，这里会自动检测登录状态...")

        # 等待最多5分钟让用户登录
        try:
            for _ in range(300):  # 5分钟 = 300秒
                await asyncio.sleep(1)
                current_url = page.url
                # 检测是否已离开登录页
                if "login" not in current_url.lower() and "signin" not in current_url.lower():
                    log.info("检测到登录成功！URL: %s", current_url)
                    break
        except Exception:
            pass

        await context.close()

    return {"success": True, "message": f"{config.name} 登录态已保存到 {config.profile_dir}"}


# ────────────────────────────────────────────── CLI入口

if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 2 and sys.argv[1] == "login":
        platform = sys.argv[2] if len(sys.argv) >= 3 else "xiaohongshu"
        result = asyncio.run(interactive_login(platform))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("用法: python -m empire.intelligence.adapters.social_playwright_adapter login <platform>")
        print(f"支持的平台: {', '.join(PLATFORMS.keys())}")
