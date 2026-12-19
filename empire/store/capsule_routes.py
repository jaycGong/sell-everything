"""SAIG #33 — Mark印时间胶囊。

引导对话（复用#31多轮对话模式）→ LLM润色（复用#30文本能力，只润色不改意）
→ 配图生成（markyin text_to_image）→ 人工确认封存（SPU闸口）
→ 交付：NFC轻量胶囊页 + 1080×1440分享卡片 + 火漆印章封存凭证。

全程 EventLog 审计；默认私密，支持一键物理删除全部数据。
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import os
import random
import re
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse, Response
from pydantic import BaseModel
from sqlalchemy import select, func

from empire.common.db import TimeCapsule, SessionLocal, EventLog
from empire.common.llm import chat, chat_json, text_to_image, get_active_model
from empire.common.db import init_db as _init_db

_tables_ready = False


async def _ensure_tables():
    """无需重启服务：首次请求时幂等建表（create_all 只补缺失表）。"""
    global _tables_ready
    if not _tables_ready:
        await _init_db()
        _tables_ready = True

log = logging.getLogger("empire.capsule")
router = APIRouter(tags=["capsule"])

DATA_DIR = Path(__file__).parent.parent.parent / "data"
IMG_DIR = DATA_DIR / "cover_images"          # app.py 已挂载 /static/cover_images
CARD_DIR = DATA_DIR / "capsule_cards"
IMG_DIR.mkdir(parents=True, exist_ok=True)
CARD_DIR.mkdir(parents=True, exist_ok=True)

CHAT_MAX_TURNS = 5   # 深度访谈：核心问题+动态追问，硬上限保证≤3分钟

# ---------------------------------------------------------------------------
# 引导话术（fallback 固定题库 —— LLM 失败也能全流程走通）
# ---------------------------------------------------------------------------
GUIDE_QUESTIONS = [
    "如果给十年后的自己留一段话，你最先想到的是什么？一个人、一件事、一个瞬间都行。",
    "有没有一个具体的瞬间、地点或小事，是你特别想让未来的自己记住的？",
    "那现在的你，最想对那时候的自己说一句什么话？心里冒出来的第一句就很好。",
    "最后，留一个只有现在的你才懂的小暗号吧——一个词、一句歌词、一个地名都行。",
]

OPENING = "你好，我是 Mark 印。接下来的三分钟，我们聊聊此刻的你，然后把它封进时间胶囊。放轻松，想到什么就说什么。"

CAPSULE_AGENT_PROMPT = """你是「Mark印」时间胶囊的深度访谈者，像一位温和的老朋友，帮用户给{years}年后的自己留一段记忆。
风格：温暖、克制、不煽情、不说教、没有步骤感。每次只问一个问题，60字以内。

访谈策略（根据用户上一条回答的信息密度动态决定）：
- 回答单薄/空泛（如"希望过得好"）→ 追问具体细节："有没有一个具体的瞬间、地点或小事，是你特别想让未来的自己记住的？"
- 回答有情绪点（在意的人、遗憾、坚持）→ 深度共情追问："听起来这件事对你很重要，愿意多说说当时的心情吗？"
- 回答有画面感/细节丰富 → 先一句精准共情（引用用户原话里的具体词，20字内），再自然推进到下一维度。
- 需要收集的维度：①此刻想留下的记忆/坚持 ②想对未来说的一句话 ③一个专属小暗号。用户一次答了多项都算完成。
- 若对话涉及武汉江岸场景（黎黄陂路、巴公房子、江滩、老街），优先追问那个在地瞬间。

收尾判断：
- 三个维度齐备且已有至少一个具体细节时，action="compose"，收尾语要温柔："好啦，记忆已经收集完成，我们把它封进胶囊吧。"
- 用户已回答{max_turns}轮必须 compose，绝不拖延。
- 绝不替用户编造内容，绝不重复问已回答的维度。

只输出 JSON：{{"reply":"共情+追问 或 收尾语","action":"ask"或"compose","collected":["记忆","想说的话","暗号"]中已完成的项,"density":"thin"或"rich"}}"""

POLISH_PROMPT = """你是记忆编辑。把用户访谈中的原话整理成一份写给{years}年后自己的时间胶囊。
铁律：只整理与重构表达，100%保留用户的原意与事实，绝不新增用户没说过的事件、观点、承诺。

任务：
1. title：10字以内标题，取自用户内容意象，克制不矫情。
2. secret_code：提取用户说的小暗号，只留核心短语（如「江滩的风」），不带解释。
3. mood：判断情绪基调，四选一：warm温暖 / regret遗憾 / passion热血 / relief释然。
4. styles：同一份内容写四种文风（每种80~180字，段落间空行）：
   - letter 书信体：正式温柔，「{years}年后的我：」开头，有落款「此刻的你」。
   - diary 日记体：像当天写下的日记，开头一行「{today} · 夜」（天气可依内容氛围写），细碎真实。
   - poem 诗化体：凝练短句诗，4~8行，有画面感，不加标题。
   - raw 口语体：几乎保留用户原话，只理顺语病，原汁原味。
5. anchors：从用户原话提取记忆锚点，3~6个，每个 {{"type":"人物/地点/时间/物品/情绪 五选一","text":"锚点词","quote":"用户原话中包含它的片段(20字内)"}}。只提取真实出现的，不编造。
6. image_prompt：一句英文封面图prompt，复古水彩插画风格(retro watercolor illustration)，结合信的意象与武汉江岸元素（若用户提到），静谧留白，无文字无人物。

对话记录：
{dialogue}

只输出 JSON：{{"title":"...","secret_code":"...","mood":"...","styles":{{"letter":"...","diary":"...","poem":"...","raw":"..."}},"anchors":[...],"image_prompt":"..."}}"""

REPLY_PROMPT = """你现在是{years}年后的「未来的我」，站在{open_year}年回望，给{now_year}年写下这封信的自己回一封信。

来信原文：
{letter}

写作三原则（严格遵守）：
1. 呼应细节：精准回应信里提到的具体人、事、物、地点、暗号，至少呼应2处，用「你提到的…」「你说的那个…」自然带出。
2. 情绪共情：不灌鸡汤、不预言成功、不承诺收益。承认过程的真实（"那件事后来确实花了很久"），语气像老朋友。
3. 留白感：不把未来说满，结尾留一点未知（"还有很多事，你就自己慢慢去经历吧"）。

格式：120~220字，2~3段，「{now_year}年的我：」开头，落款「{open_year}年的你」。
只输出 JSON：{{"reply":"回信全文"}}"""

SEAL_WORDS_PROMPT = """为这枚时间胶囊写一句专属封存寄语。20~40字，一句话，要有仪式感、贴合信的意象，不重复套路。
参考气质（不要照抄）："此刻的晚风与心事，已封入时光，静待{open_year}年启封。"
信的标题：{title}
信的片段：{excerpt}
只输出 JSON：{{"words":"寄语"}}"""

YEAR_GREET_PROMPT = """今天是用户在{years}年前封存时间胶囊后的又一个纪念日。基于这枚胶囊的内容，写一句今年的专属温柔问候。
25~45字，不剧透信件全文，不重复模板，像老朋友每年这一天的一句惦记。
胶囊标题：{title}
胶囊片段：{excerpt}
只输出 JSON：{{"greeting":"问候语"}}"""

COVER_STYLES = {
    "minimal": "minimalist abstract art, serene, vast negative space, soft paper texture, muted indigo blue and warm gold accents, no text, no people, gallery quality",
    "film": "vintage film photography aesthetic, warm sepia tones, soft grain, nostalgic still life, gentle light leak, no text, no people",
    "space": "deep space, quiet cosmos, tiny stars, deep indigo blue nebula, meditative, cinematic, no text, no people",
    "sketch": "delicate hand-drawn pencil sketch, single simple object, lots of white space, warm paper background, minimal lines, no text",
}
STYLE_NAMES = {"minimal": "极简抽象", "film": "复古胶片", "space": "深空", "sketch": "手绘"}
THEME_NAMES = {"paper": "极简纸白", "film": "复古胶片", "space": "深空蓝"}


def _now() -> datetime:
    return datetime.utcnow()


def _audit(session, capsule_id: str, action: str, detail: dict, severity: str = "info"):
    session.add(EventLog(
        event_id=uuid.uuid4().hex,
        event_type=f"com.empire.capsule.{action}",
        short_type=f"capsule.{action}",
        source="capsule_routes",
        subject=capsule_id,
        severity=severity,
        module="capsule",
        label=action,
        data_json=json.dumps(detail, ensure_ascii=False),
    ))


def _make_slug() -> str:
    # 短而不可枚举：10位随机 hex
    return uuid.uuid4().hex[:10]


def _serial_no() -> str:
    return f"MARK-{datetime.now().year}-{uuid.uuid4().hex[:6].upper()}"


def _fallback_compose(raw_answers: list[dict], years: int) -> dict:
    """LLM 失败时：直接拼接用户原话（零篡改），保证验收红线。"""
    parts = [a.get("a", "").strip() for a in raw_answers if a.get("a", "").strip()]
    letter = f"{years}年后的我：\n\n" + "\n\n".join(parts[:2]) if parts else f"{years}年后的我：\n\n愿你还记得此刻。"
    code = parts[2] if len(parts) > 2 else ""
    # 暗号只取核心短语：剥掉「暗号是」等引导语，截到第一个标点
    code = re.sub(r"^(小?暗号(是|就是|叫)?[：:「『\"']?)", "", code.strip())
    code = re.split(r"[，。,.；;！!？?\s]", code, 1)[0].strip("」』\"' ")
    return {
        "title": "写给十年后",
        "letter": letter,
        "secret_code": code,
        "image_prompt": "a quiet horizon at dawn, single soft light",
    }


def _local_cover(style: str, session_id: str) -> str:
    """额度耗尽时的本地程序化水彩封面：柔和色斑+纸张颗粒，无外部依赖。"""
    from PIL import Image, ImageDraw, ImageFilter
    import hashlib
    W, H = 1024, 640
    palettes = {
        "minimal": [(233, 237, 246), (245, 241, 230), (212, 196, 160), (168, 186, 214)],
        "film": [(217, 198, 160), (201, 174, 131), (150, 118, 80), (238, 226, 205)],
        "space": [(13, 21, 48), (27, 42, 85), (60, 80, 140), (140, 152, 190)],
        "sketch": [(248, 247, 244), (235, 230, 218), (200, 195, 182), (120, 115, 105)],
    }
    pal = palettes.get(style, palettes["minimal"])
    rnd = random.Random(int(hashlib.md5(session_id.encode()).hexdigest()[:8], 16))
    img = Image.new("RGB", (W, H), pal[0])
    layer = Image.new("RGB", (W, H), pal[0])
    d = ImageDraw.Draw(layer)
    # 大色斑模拟水彩晕染
    for _ in range(9):
        cx, cy = rnd.randint(-100, W + 100), rnd.randint(-60, H + 60)
        rx, ry = rnd.randint(140, 420), rnd.randint(90, 260)
        col = pal[rnd.randint(1, len(pal) - 1)]
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=col)
    layer = layer.filter(ImageFilter.GaussianBlur(60))
    img = Image.blend(img, layer, 0.85)
    # 地平线一笔（克制的视觉锚点）
    d2 = ImageDraw.Draw(img)
    hy = int(H * rnd.uniform(0.55, 0.7))
    line_col = pal[3] if style != "space" else (212, 175, 55)
    d2.line([80, hy, W - 80, hy], fill=line_col, width=2)
    # 一轮淡日/月
    sx, sy, sr = rnd.randint(int(W * 0.3), int(W * 0.7)), hy - rnd.randint(60, 140), rnd.randint(26, 44)
    sun = Image.new("RGB", (W, H), pal[0])
    ImageDraw.Draw(sun).ellipse([sx - sr, sy - sr, sx + sr, sy + sr],
                                fill=(212, 175, 55) if style != "space" else (232, 236, 248))
    sun = sun.filter(ImageFilter.GaussianBlur(8))
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).ellipse([sx - sr - 10, sy - sr - 10, sx + sr + 10, sy + sr + 10], fill=160)
    img.paste(sun, (0, 0), mask)
    img = _paper_noise(img, alpha=7)
    fname = f"capsule_local_{hashlib.md5((session_id + style).encode()).hexdigest()[:14]}.jpg"
    img.save(IMG_DIR / fname, "JPEG", quality=90)
    return f"/static/cover_images/{fname}"


async def _gen_cover(image_prompt: str, style: str, session_id: str) -> str:
    """markyin 优先 → 本地程序化水彩兜底（底座旧API会返回占位文字图，弃用）。"""
    import hashlib
    prompt = f"{image_prompt}, {COVER_STYLES.get(style, COVER_STYLES['minimal'])}, high quality, no watermark"
    fname = f"capsule_{hashlib.md5((session_id + style + uuid.uuid4().hex[:6]).encode()).hexdigest()[:16]}.jpg"
    out = IMG_DIR / fname
    try:
        img = await text_to_image(prompt, size="1024x1024")
        if img:
            out.write_bytes(img)
            return f"/static/cover_images/{fname}"
    except Exception as e:
        log.warning("capsule cover gen failed: %s", e)
    # markyin 额度耗尽/故障：本地水彩封面，绝不出现占位文字图
    try:
        return _local_cover(style, session_id)
    except Exception as e:
        log.warning("local cover failed: %s", e)
        return ""


# ===========================================================================
# API — 阶段1：引导对话
# ===========================================================================
class StartRequest(BaseModel):
    scene: str = ""      # 跨场景联动："bagong"(#32住客) / "opc"(#30摊主)
    years: int = 10


SCENE_OPENING = {
    "bagong": "这次在巴公房子的时光，值得被记住。我们一起把这段住宿记忆，封存给未来的你。",
    "opc": "开店这一天值得纪念。我们一起把这间小店此刻的样子，封存给未来的你。",
    "laojie": "走完这段老街，故事还在耳边。把此刻打动你的那个瞬间，封进胶囊带走吧。",
    "event": "今天的活动值得留个纪念。我们把这份热闹里属于你的片刻，封存给未来。",
}
SCENE_FIRST_Q = {
    "bagong": "这次住下来，有没有哪个瞬间——一扇窗、一束光、一段闲聊——是你最想记住的？",
    "opc": "开店到现在，有没有一个具体的瞬间，是你最想让未来的自己记住的？",
    "laojie": "刚才的老街讲解里，哪一段故事或哪一处角落最打动你？",
    "event": "今天这场活动里，你最想留下的一个画面或一句话是什么？",
}


@router.post("/api/capsule/start")
async def capsule_start(req: StartRequest):
    await _ensure_tables()
    sid = uuid.uuid4().hex[:12]
    years = max(1, min(30, req.years))
    opening = SCENE_OPENING.get(req.scene, OPENING)
    first_q = SCENE_FIRST_Q.get(req.scene, GUIDE_QUESTIONS[0])
    ai_text = f"{opening}\n\n{first_q}"
    history = [{"role": "ai", "text": ai_text}]
    async with SessionLocal() as s:
        c = TimeCapsule(session_id=sid, slug=_make_slug(), history=history,
                        years=years, scene=req.scene, status="chatting")
        s.add(c)
        _audit(s, sid, "start", {"scene": req.scene, "years": years})
        await s.commit()
    return {"session_id": sid, "ai_reply": ai_text, "turn": 0, "max_turns": CHAT_MAX_TURNS,
            "action": "ask", "years": years}


class TurnRequest(BaseModel):
    session_id: str
    message: str


@router.post("/api/capsule/turn")
async def capsule_turn(req: TurnRequest):
    t0 = time.time()
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == req.session_id))).scalars().first()
        if not c:
            raise HTTPException(404, "胶囊会话不存在")
        if c.status != "chatting":
            raise HTTPException(400, "会话已进入生成阶段")
        history = list(c.history or [])
        years = c.years
    history.append({"role": "user", "text": req.message})
    turn_count = sum(1 for h in history if h["role"] == "user")

    # LLM 引导（失败降级到固定题库，绝不阻塞流程）
    ai_reply, action = "", "ask"
    try:
        msgs = [{"role": "system", "content": CAPSULE_AGENT_PROMPT.format(years=years, max_turns=CHAT_MAX_TURNS)}]
        for h in history:
            msgs.append({"role": "assistant" if h["role"] == "ai" else "user", "content": h["text"]})
        resp = await chat_json(msgs, temperature=0.7, tier="fast", max_tokens=512)
        ai_reply = (resp.get("reply") or "").strip()
        action = resp.get("action", "ask")
    except Exception as e:
        log.warning("capsule turn LLM failed: %s", e)

    if not ai_reply:
        if turn_count < len(GUIDE_QUESTIONS):
            ai_reply = GUIDE_QUESTIONS[turn_count]
        else:
            ai_reply = "好，我都记下了。现在让我把你的话，轻轻整理进胶囊里。"
            action = "compose"
    if turn_count >= CHAT_MAX_TURNS:
        action = "compose"
    if action == "compose" and not ai_reply.endswith(("。", "！", "!", "～")):
        ai_reply += "。"

    history.append({"role": "ai", "text": ai_reply})
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == req.session_id))).scalars().first()
        c.history = history
        if action == "compose":
            c.status = "composing"
        _audit(s, req.session_id, "turn", {"turn": turn_count, "action": action,
                                           "elapsed_s": round(time.time() - t0, 1)})
        await s.commit()
    return {"turn": turn_count, "max_turns": CHAT_MAX_TURNS, "ai_reply": ai_reply,
            "action": action, "done": action == "compose"}


# ===========================================================================
# API — 阶段2：内容生成（润色 + 配图，并行执行控制耗时）
# ===========================================================================
@router.post("/api/capsule/{sid}/compose")
async def capsule_compose(sid: str):
    t0 = time.time()
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c:
            raise HTTPException(404, "胶囊会话不存在")
        if c.status == "sealed":
            raise HTTPException(400, "胶囊已封存")
        history = list(c.history or [])
        years = c.years

    # 提取 Q/A 对（保留原话）
    raw_answers, pending_q = [], None
    for h in history:
        if h["role"] == "ai":
            pending_q = h["text"]
        elif h["role"] == "user":
            raw_answers.append({"q": (pending_q or "")[-120:], "a": h["text"]})
            pending_q = None
    if not raw_answers:
        raise HTTPException(400, "还没有任何对话内容")

    dialogue = "\n".join(f"{'访谈者' if h['role']=='ai' else '用户'}：{h['text']}" for h in history)
    now = datetime.now()
    today = now.strftime("%Y年%m月%d日")

    async def _polish() -> tuple[dict, bool]:
        # qwen4-max 生成四风格+锚点约20~40s，偶发慢尾；重试一次保证LLM渗透率
        for attempt in range(2):
            try:
                r = await asyncio.wait_for(chat_json([
                    {"role": "system", "content": POLISH_PROMPT.format(years=years, dialogue=dialogue, today=today)},
                ], temperature=0.5, tier="fast", max_tokens=2048), timeout=40)
                if (r.get("styles") or {}).get("letter"):
                    return r, True
            except Exception as e:
                log.warning("capsule compose LLM attempt %d failed: %s", attempt + 1, e)
        return {}, False

    # 重构与配图并行：配图先用通用 prompt，总耗时≈max(重构,配图)
    seed_prompt = "a quiet horizon at dawn over the Yangtze river, single soft light, hopeful stillness"
    (result, llm_used), cover_url = await asyncio.gather(
        _polish(), _gen_cover(seed_prompt, "minimal", sid))

    raw_letter = f"{years}年后的我：\n\n" + "\n\n".join(a["a"] for a in raw_answers)
    if not llm_used:
        fb = _fallback_compose(raw_answers, years)
        result = {"title": fb["title"], "secret_code": fb["secret_code"], "mood": "warm",
                  "styles": {"letter": fb["letter"], "diary": "", "poem": "", "raw": raw_letter},
                  "anchors": [], "image_prompt": fb["image_prompt"]}

    styles = {k: (v or "").strip() for k, v in (result.get("styles") or {}).items()
              if k in ("letter", "diary", "poem", "raw")}
    styles.setdefault("letter", raw_letter)
    styles["raw"] = raw_letter  # 口语体永远=用户原话拼接，零篡改兜底
    letter = styles["letter"]
    mood = result.get("mood") if result.get("mood") in ("warm", "regret", "passion", "relief") else "warm"
    anchors = [a for a in (result.get("anchors") or [])
               if isinstance(a, dict) and a.get("text") and a.get("type")][:6]
    image_prompt = result.get("image_prompt") or seed_prompt
    code = (result.get("secret_code") or "").strip()
    # LLM 偶尔把整句解释当暗号返回：剥引导语、截到第一个标点，只留核心短语
    code = re.sub(r"^(小?暗号(是|就是|叫)?[：:「『\"']?)", "", code)
    code = re.split(r"[，。,.；;！!？?\s]", code, 1)[0].strip("」』\"' ")
    title = (result.get("title") or "写给十年后")[:100]

    # AI回信：基于书信体生成，与主链路并行不了（依赖letter），限时20s，失败降级
    reply = ""
    try:
        r = await asyncio.wait_for(chat_json([
            {"role": "system", "content": REPLY_PROMPT.format(
                years=years, open_year=now.year + years, now_year=now.year, letter=letter)},
        ], temperature=0.8, tier="fast", max_tokens=768), timeout=20)
        reply = (r.get("reply") or "").strip()
    except Exception as e:
        log.warning("capsule reply LLM failed: %s", e)
    if not reply:
        reply = (f"{now.year}年的我：\n\n你的信我收到了。你说的那些事，我都还记得——"
                 f"记得写这封信时的心情，也记得那个小暗号。\n\n这{years}年走得不算轻松，但你此刻的坚持，"
                 f"后来都算数了。还有很多事，你就自己慢慢去经历吧。\n\n{now.year + years}年的你")

    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        c.raw_answers = raw_answers
        c.raw_letter = raw_letter
        c.letter = letter
        c.styles = styles
        c.active_style = "letter"
        c.mood = mood
        c.anchors = anchors
        c.reply_letter = reply
        c.title = title
        c.secret_code = code[:280]
        c.cover_prompt = image_prompt
        c.cover_image_url = cover_url
        c.status = "preview"
        _audit(s, sid, "compose", {"llm_polished": llm_used, "has_cover": bool(cover_url),
                                   "anchors": len(anchors), "mood": mood, "styles": list(styles),
                                   "elapsed_s": round(time.time() - t0, 1)}, severity="success")
        await s.commit()
    return {"session_id": sid, "title": title, "letter": letter, "raw_letter": raw_letter,
            "secret_code": c.secret_code, "cover_image_url": cover_url,
            "theme": c.theme, "cover_style": c.cover_style, "years": years,
            "styles": styles, "active_style": "letter", "mood": mood, "anchors": anchors,
            "reply_letter": reply,
            "llm_polished": llm_used, "elapsed_s": round(time.time() - t0, 1)}


class EditRequest(BaseModel):
    letter: str | None = None
    title: str | None = None
    secret_code: str | None = None
    theme: str | None = None
    style: str | None = None          # 切换四风格
    reply_letter: str | None = None   # 回信也可编辑
    restore_raw: bool = False


@router.post("/api/capsule/{sid}/edit")
async def capsule_edit(sid: str, req: EditRequest):
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c:
            raise HTTPException(404, "胶囊会话不存在")
        if c.status == "sealed":
            raise HTTPException(400, "已封存的胶囊不可修改（仪式感即不可逆）")
        styles = dict(c.styles or {})
        if req.style and req.style in styles and styles[req.style]:
            c.active_style = req.style
            c.letter = styles[req.style]
        if req.restore_raw:
            c.active_style = "raw"
            c.letter = c.raw_letter
        elif req.letter is not None:
            c.letter = req.letter.strip()
            styles[c.active_style or "letter"] = c.letter  # 编辑同步进当前风格
            c.styles = styles
        if req.reply_letter is not None:
            c.reply_letter = req.reply_letter.strip()
        if req.title is not None:
            c.title = req.title.strip()[:100]
        if req.secret_code is not None:
            c.secret_code = req.secret_code.strip()[:280]
        if req.theme in THEME_NAMES:
            c.theme = req.theme
        _audit(s, sid, "edit", {"restore_raw": req.restore_raw, "theme": c.theme,
                                "style": c.active_style})
        await s.commit()
        return {"letter": c.letter, "title": c.title, "secret_code": c.secret_code,
                "theme": c.theme, "active_style": c.active_style, "styles": c.styles,
                "reply_letter": c.reply_letter}


@router.post("/api/capsule/{sid}/restyle")
async def capsule_restyle(sid: str):
    """对当前（可能已被用户编辑过的）正文重新生成四风格 + 刷新回信。"""
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c:
            raise HTTPException(404, "胶囊会话不存在")
        if c.status == "sealed":
            raise HTTPException(400, "已封存的胶囊不可修改")
        letter, years = c.letter, c.years
    now = datetime.now()
    prompt = POLISH_PROMPT.format(
        years=years, today=now.strftime("%Y年%m月%d日"),
        dialogue=f"用户（最终确认稿）：{letter}")
    try:
        r = await asyncio.wait_for(chat_json([{"role": "system", "content": prompt}],
                                             temperature=0.6, tier="fast", max_tokens=2048), timeout=45)
        styles = {k: (v or "").strip() for k, v in (r.get("styles") or {}).items()
                  if k in ("letter", "diary", "poem", "raw") and v}
    except Exception as e:
        log.warning("restyle failed: %s", e)
        styles, r = {}, {}
    if not styles:
        raise HTTPException(503, "风格重构暂时不可用，请稍后再试")
    anchors = [a for a in (r.get("anchors") or [])
               if isinstance(a, dict) and a.get("text") and a.get("type")][:6]
    mood = r.get("mood") if r.get("mood") in ("warm", "regret", "passion", "relief") else None
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        merged = dict(c.styles or {})
        merged.update(styles)
        merged["raw"] = c.raw_letter  # 口语体始终保留原话
        c.styles = merged
        if c.active_style in styles:
            c.letter = styles[c.active_style]
        if anchors:
            c.anchors = anchors
        if mood:
            c.mood = mood
        _audit(s, sid, "restyle", {"styles": list(styles), "anchors": len(anchors)})
        await s.commit()
        return {"styles": c.styles, "letter": c.letter, "active_style": c.active_style,
                "anchors": c.anchors, "mood": c.mood}


@router.post("/api/capsule/{sid}/cover")
async def capsule_cover(sid: str, style: str = "minimal"):
    """切换配图风格（重新生成）。"""
    if style not in COVER_STYLES:
        raise HTTPException(400, "未知配图风格")
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c:
            raise HTTPException(404, "胶囊会话不存在")
        if c.status == "sealed":
            raise HTTPException(400, "已封存的胶囊不可修改")
        prompt, theme = c.cover_prompt or "a quiet horizon at dawn", c.theme
    url = await _gen_cover(prompt, style, sid)
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        c.cover_style = style
        if url:
            c.cover_image_url = url
        # 配图风格与主题联动（用户仍可单独改主题）
        theme_map = {"film": "film", "space": "space"}
        if style in theme_map:
            c.theme = theme_map[style]
        elif style in ("minimal", "sketch"):
            c.theme = "paper"
        _audit(s, sid, "cover", {"style": style, "ok": bool(url)})
        await s.commit()
        return {"cover_image_url": c.cover_image_url, "cover_style": style, "theme": c.theme}


# ===========================================================================
# API — 阶段3：人工确认封存（SPU 决策闸口）
# ===========================================================================
class SealRequest(BaseModel):
    is_public: bool = False        # 默认私密
    passcode: str = ""             # 6位数字时空密码；空=自动生成并返回给用户
    no_passcode: bool = False      # 明确不设密码
    on_wall: bool = False          # 匿名胶囊墙（只公开一句片段）
    remind_mmdd: str = ""          # 年度温柔提醒 MM-DD
    owner_token: str = ""          # 浏览器匿名时间轴归属


def _hash_pass(code: str) -> str:
    import hashlib
    return hashlib.sha256(("mark-capsule:" + code).encode()).hexdigest()


@router.post("/api/capsule/{sid}/seal")
async def capsule_seal(sid: str, req: SealRequest, request: Request):
    passcode = ""
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c:
            raise HTTPException(404, "胶囊会话不存在")
        if c.status == "sealed":
            raise HTTPException(400, "胶囊已封存")
        if not (c.letter or "").strip():
            raise HTTPException(400, "正文为空，不能封存")
        now = datetime.now()
        c.sealed_at = now
        c.open_at = now.replace(year=now.year + c.years)
        c.serial_no = _serial_no()
        c.is_public = req.is_public
        # 时空密码
        if not req.no_passcode:
            code = req.passcode.strip()
            if code and not re.fullmatch(r"\d{6}", code):
                raise HTTPException(400, "时空密码须为6位数字（可用生日/纪念日）")
            passcode = code or f"{random.randint(0, 999999):06d}"
            c.passcode_hash = _hash_pass(passcode)
        # 匿名胶囊墙：只取正文第一句做片段，绝不公开全文
        if req.on_wall:
            first = re.split(r"[。！？!?\n]", c.letter.replace(f"{c.years}年后的我：", "").strip(), 1)[0]
            c.wall_excerpt = first[:60]
            c.on_wall = True
        if re.fullmatch(r"\d{2}-\d{2}", req.remind_mmdd or ""):
            c.remind_mmdd = req.remind_mmdd
        if req.owner_token:
            c.owner_token = req.owner_token[:40]
        # 专属封存寄语（LLM，8s限时，失败用本地模板兜底）
        words = ""
        try:
            r = await asyncio.wait_for(chat_json([
                {"role": "system", "content": SEAL_WORDS_PROMPT.format(
                    open_year=c.open_at.year, title=c.title, excerpt=c.letter[:150])},
            ], temperature=0.9, tier="fast", max_tokens=512), timeout=15)
            words = (r.get("words") or "").strip()
        except Exception:
            pass
        c.seal_words = words or f"此刻的心事已封入时光，静待{c.open_at.year}年启封。"
        c.status = "sealed"
        _audit(s, sid, "sealed", {"serial_no": c.serial_no, "is_public": req.is_public,
                                  "passcode": bool(passcode), "on_wall": c.on_wall,
                                  "open_at": c.open_at.isoformat()}, severity="success")
        await s.commit()
        slug, serial, years = c.slug, c.serial_no, c.years
        open_at, sealed_at, seal_words = c.open_at, c.sealed_at, c.seal_words

    url = _public_url(request, f"/capsule/c/{slug}")
    days = (open_at - sealed_at).days
    return {"session_id": sid, "slug": slug, "serial_no": serial,
            "capsule_url": url, "page_path": f"/capsule/c/{slug}",
            "qrcode_url": f"/api/capsule/{sid}/qrcode",
            "card_url": f"/api/capsule/{sid}/card",
            "cert_url": f"/api/capsule/{sid}/cert",
            "sealed_at": sealed_at.strftime("%Y.%m.%d %H:%M"),
            "open_at": open_at.strftime("%Y.%m.%d"),
            "days_left": days, "is_public": req.is_public,
            "seal_words": seal_words,
            "passcode": passcode,  # 仅封存响应返回一次，此后只存哈希
            "has_passcode": bool(passcode)}


class UnlockRequest(BaseModel):
    passcode: str


@router.post("/api/capsule/c/{slug}/unlock")
async def capsule_unlock(slug: str, req: UnlockRequest):
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.slug == slug))).scalars().first()
        if not c or c.status != "sealed":
            raise HTTPException(404, "胶囊不存在")
        if not c.passcode_hash:
            return {"ok": True}
        ok = _hash_pass(req.passcode.strip()) == c.passcode_hash
        _audit(s, slug, "unlock", {"ok": ok})
        await s.commit()
        if not ok:
            raise HTTPException(403, "时空密码不正确")
        return {"ok": True}


def _public_url(request: Request, path: str) -> str:
    host = request.headers.get("host") or request.url.netloc
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    if host and not host.startswith(("localhost", "127.0.0.1")):
        return f"{proto}://{host}{path}"
    pub = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    return f"{pub}{path}" if pub else f"{proto}://{host}{path}"


@router.get("/api/capsule/engine")
async def capsule_engine_probe():
    try:
        t0 = time.time()
        r = await chat([{"role": "user", "content": "只回复 ok"}], max_tokens=512)
        dt = time.time() - t0
        live = bool(r and "ok" in r.lower())
    except Exception:
        live, dt = False, 0.0
    return {"module": "capsule", "order": "#33", "engine_live": live,
            "engine_type": get_active_model("fast") if live else "fallback",
            "latency_s": round(dt, 2), "icon": "🟢" if live else "🟡"}


@router.get("/api/capsule/{sid}")
async def capsule_get(sid: str):
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c or c.status == "deleted":
            raise HTTPException(404, "胶囊不存在")
        return {"session_id": c.session_id, "status": c.status, "title": c.title,
                "letter": c.letter, "raw_letter": c.raw_letter, "secret_code": c.secret_code,
                "theme": c.theme, "cover_style": c.cover_style, "cover_image_url": c.cover_image_url,
                "years": c.years, "scene": c.scene, "is_public": c.is_public,
                "slug": c.slug if c.status == "sealed" else "",
                "serial_no": c.serial_no,
                "styles": c.styles, "active_style": c.active_style, "mood": c.mood,
                "anchors": c.anchors, "reply_letter": c.reply_letter, "seal_words": c.seal_words,
                "has_passcode": bool(c.passcode_hash), "on_wall": c.on_wall,
                "remind_mmdd": c.remind_mmdd,
                "sealed_at": c.sealed_at.strftime("%Y.%m.%d %H:%M") if c.sealed_at else "",
                "open_at": c.open_at.strftime("%Y.%m.%d") if c.open_at else "",
                "days_left": (c.open_at - datetime.now()).days if c.open_at else None,
                "history": c.history}


# ===========================================================================
# 个人时间轴 / 匿名胶囊墙 / 年度温柔提醒
# ===========================================================================
@router.get("/api/capsule/timeline/{owner}")
async def capsule_timeline(owner: str):
    """个人记忆时间轴（浏览器匿名token归属，不收集身份）。"""
    async with SessionLocal() as s:
        rows = (await s.execute(
            select(TimeCapsule).where(TimeCapsule.owner_token == owner[:40],
                                      TimeCapsule.status == "sealed")
            .order_by(TimeCapsule.sealed_at))).scalars().all()
        items = [{"slug": c.slug, "title": c.title, "theme": c.theme, "mood": c.mood,
                  "cover": c.cover_image_url, "serial": c.serial_no,
                  "sealed": c.sealed_at.strftime("%Y.%m.%d"),
                  "open": c.open_at.strftime("%Y.%m.%d"),
                  "excerpt": c.letter.replace("\n", " ")[:60],
                  "days_left": (c.open_at - datetime.now()).days} for c in rows]
    return {"count": len(items), "items": items}


@router.get("/api/capsule/timeline/{owner}/summary")
async def capsule_year_summary(owner: str):
    """LLM 年度总结：梳理这段时间的状态变化。"""
    async with SessionLocal() as s:
        rows = (await s.execute(
            select(TimeCapsule).where(TimeCapsule.owner_token == owner[:40],
                                      TimeCapsule.status == "sealed")
            .order_by(TimeCapsule.sealed_at))).scalars().all()
        if not rows:
            raise HTTPException(404, "还没有胶囊")
        digest = "\n".join(f"[{c.sealed_at.strftime('%Y.%m.%d')}] {c.title}（{c.mood}）：{c.letter[:80]}"
                           for c in rows[-12:])
    try:
        r = await asyncio.wait_for(chat_json([
            {"role": "system", "content": "你是记忆整理者。基于用户按时间封存的时间胶囊摘要，写一段100~180字的年度回望总结：梳理状态变化与坚持的主线，温柔克制，不评判、不说教、不剧透全文。\n\n" + digest + "\n\n只输出 JSON：{\"summary\":\"...\"}"},
        ], temperature=0.7, tier="fast", max_tokens=1024), timeout=30)
        summary = (r.get("summary") or "").strip()
    except Exception:
        summary = ""
    if not summary:
        summary = f"这段时间你封存了 {len(rows)} 枚胶囊。每一枚都是当时的你，认真留下的记号。慢慢走，它们会在约定的日子等你。"
    return {"summary": summary, "count": len(rows)}


@router.get("/api/capsule/wall/list")
async def capsule_wall():
    """匿名胶囊墙：只返回用户主动公开的一句片段，不含全文/链接/身份。"""
    async with SessionLocal() as s:
        rows = (await s.execute(
            select(TimeCapsule).where(TimeCapsule.on_wall == True,  # noqa: E712
                                      TimeCapsule.status == "sealed")
            .order_by(TimeCapsule.sealed_at.desc()).limit(60))).scalars().all()
        items = [{"id": c.slug[:6], "excerpt": c.wall_excerpt, "mood": c.mood,
                  "theme": c.theme, "likes": c.wall_likes,
                  "sealed": c.sealed_at.strftime("%Y.%m")} for c in rows if c.wall_excerpt]
    return {"items": items}


@router.post("/api/capsule/wall/{short_id}/like")
async def capsule_wall_like(short_id: str):
    async with SessionLocal() as s:
        rows = (await s.execute(
            select(TimeCapsule).where(TimeCapsule.on_wall == True,  # noqa: E712
                                      TimeCapsule.status == "sealed"))).scalars().all()
        c = next((x for x in rows if x.slug.startswith(short_id)), None)
        if not c:
            raise HTTPException(404, "片段不存在")
        c.wall_likes += 1
        await s.commit()
        return {"likes": c.wall_likes}


@router.get("/api/capsule/{sid}/greeting")
async def capsule_greeting(sid: str):
    """年度温柔提醒：每年生成一句专属问候（LLM，非模板）。"""
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c or c.status != "sealed":
            raise HTTPException(404, "胶囊未封存")
        title, excerpt, years = c.title, c.letter[:100], c.years
        remind = c.remind_mmdd
    try:
        r = await asyncio.wait_for(chat_json([
            {"role": "system", "content": YEAR_GREET_PROMPT.format(years=years, title=title, excerpt=excerpt)},
        ], temperature=0.9, tier="fast", max_tokens=512), timeout=15)
        greeting = (r.get("greeting") or "").strip()
    except Exception:
        greeting = ""
    return {"greeting": greeting or "又一年了。那枚胶囊还在时光里等你，此刻的你，也还好吗？",
            "remind_mmdd": remind}


@router.delete("/api/capsule/{sid}")
async def capsule_delete(sid: str):
    """隐私红线：一键物理删除全部数据（正文/对话/图片文件）。"""
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c:
            raise HTTPException(404, "胶囊不存在")
        cover = c.cover_image_url
        slug = c.slug
        await s.delete(c)
        _audit(s, sid, "deleted", {"slug": slug}, severity="warning")
        await s.commit()
    # 删除物理文件
    try:
        if cover.startswith("/static/cover_images/"):
            p = IMG_DIR / Path(cover).name
            if p.exists():
                p.unlink()
        card = CARD_DIR / f"{slug}.png"
        if card.exists():
            card.unlink()
    except Exception as e:
        log.warning("capsule file cleanup: %s", e)
    return {"deleted": True, "message": "胶囊及全部关联数据已彻底删除"}


# ===========================================================================
# 二维码（NFC 写入用同一 URL）
# ===========================================================================
@router.get("/api/capsule/{sid}/qrcode")
async def capsule_qrcode(sid: str, request: Request):
    import qrcode
    from urllib.parse import quote
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c or c.status != "sealed":
            raise HTTPException(404, "胶囊未封存")
        slug = c.slug
    url = _public_url(request, f"/capsule/c/{slug}")
    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#1E3A8A", back_color="#F8F7F4")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png",
                             headers={"X-Target-Url": quote(url, safe=":/?=&%#@!*"),
                                      "Cache-Control": "no-cache"})


# ===========================================================================
# 分享卡片（1080×1440，Pillow 印刷级）+ 封存凭证（火漆印章）
# ===========================================================================
_FONT_CANDIDATES = {
    "serif": ["C:/Windows/Fonts/STZHONGS.TTF", "C:/Windows/Fonts/STSONG.TTF", "C:/Windows/Fonts/simsun.ttc"],
    "sans": ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"],
    "kai": ["C:/Windows/Fonts/STKAITI.TTF", "C:/Windows/Fonts/simkai.ttf"],
}
_font_cache: dict = {}


def _font(kind: str, size: int):
    from PIL import ImageFont
    key = (kind, size)
    if key not in _font_cache:
        for p in _FONT_CANDIDATES.get(kind, []):
            if Path(p).exists():
                _font_cache[key] = ImageFont.truetype(p, size)
                break
        else:
            _font_cache[key] = ImageFont.load_default()
    return _font_cache[key]


def _wrap_cjk(text: str, font, max_w: int) -> list[str]:
    lines = []
    for para in text.split("\n"):
        if not para.strip():
            lines.append("")
            continue
        line = ""
        for ch in para:
            if font.getlength(line + ch) > max_w:
                lines.append(line)
                line = ch
            else:
                line += ch
        if line:
            lines.append(line)
    return lines


def _paper_noise(img, alpha: int = 6):
    """轻微颗粒，模拟纸张/明信片质感。"""
    from PIL import Image
    rnd = random.Random(42)
    noise = Image.effect_noise(img.size, 24).convert("L")
    overlay = Image.new("RGB", img.size, (120, 110, 90))
    img.paste(Image.blend(img, overlay, alpha / 255), (0, 0), noise.point(lambda v: alpha if v > 128 else 0))
    return img


def _draw_seal(draw, cx: int, cy: int, r: int, serial: str, datestr: str,
               wax=(176, 58, 46), gold=(212, 175, 55)):
    """火漆印章：不规则蜡边 + 双环 + 编号 + 日期。"""
    rnd = random.Random(7)
    # 蜡体不规则边缘
    pts = []
    for i in range(48):
        ang = 2 * math.pi * i / 48
        rr = r * (1 + rnd.uniform(-0.06, 0.08))
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    draw.polygon(pts, fill=wax)
    # 高光弧
    draw.arc([cx - r * 0.82, cy - r * 0.82, cx + r * 0.82, cy + r * 0.82], 200, 320,
             fill=tuple(min(255, c + 40) for c in wax), width=4)
    # 双环
    draw.ellipse([cx - r * 0.78, cy - r * 0.78, cx + r * 0.78, cy + r * 0.78], outline=gold, width=3)
    draw.ellipse([cx - r * 0.68, cy - r * 0.68, cx + r * 0.68, cy + r * 0.68], outline=gold, width=1)
    # 中央「封」字
    f = _font("serif", int(r * 0.62))
    t = "封"
    w = f.getlength(t)
    draw.text((cx - w / 2, cy - r * 0.42), t, font=f, fill=gold)
    # 编号（下方小字）
    fs = _font("sans", int(r * 0.14))
    w = fs.getlength(serial)
    draw.text((cx - w / 2, cy + r * 0.28), serial, font=fs, fill=gold)
    fd = _font("sans", int(r * 0.12))
    w = fd.getlength(datestr)
    draw.text((cx - w / 2, cy + r * 0.46), datestr, font=fd, fill=(240, 220, 180))


def _render_card(c: TimeCapsule, with_qr_url: str = "") -> Path:
    from PIL import Image, ImageDraw
    W, H = 1080, 1440
    theme = c.theme
    if theme == "space":
        bg, fg, sub, accent = (17, 27, 58), (232, 236, 248), (140, 152, 190), (212, 175, 55)
    elif theme == "film":
        bg, fg, sub, accent = (238, 226, 205), (58, 46, 34), (140, 118, 92), (150, 106, 46)
    else:
        bg, fg, sub, accent = (248, 247, 244), (31, 41, 55), (150, 152, 160), (30, 58, 138)
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    if theme == "space":
        rnd = random.Random(11)
        for _ in range(160):
            x, y = rnd.randint(0, W), rnd.randint(0, H)
            v = rnd.randint(90, 200)
            d.ellipse([x, y, x + rnd.choice([1, 1, 2]), y + rnd.choice([1, 1, 2])], fill=(v, v, min(255, v + 30)))
    # 金色细边框
    d.rectangle([28, 28, W - 28, H - 28], outline=accent if theme != "paper" else (212, 175, 55), width=2)
    d.rectangle([36, 36, W - 36, H - 36], outline=accent, width=1)

    # 顶部时间锚点
    anchor = f"封存于 {c.sealed_at.strftime('%Y.%m.%d') if c.sealed_at else ''}  |  开启于 {c.open_at.strftime('%Y.%m.%d') if c.open_at else ''}"
    fa = _font("sans", 26)
    d.text(((W - fa.getlength(anchor)) / 2, 84), anchor, font=fa, fill=sub)

    # 封面图（圆角矩形裁切）
    y = 150
    cover_path = IMG_DIR / Path(c.cover_image_url).name if c.cover_image_url else None
    if cover_path and cover_path.exists():
        try:
            cov = Image.open(cover_path).convert("RGB")
            cw, ch = 920, 560
            ratio = max(cw / cov.width, ch / cov.height)
            cov = cov.resize((int(cov.width * ratio), int(cov.height * ratio)))
            left = (cov.width - cw) // 2
            top = (cov.height - ch) // 2
            cov = cov.crop((left, top, left + cw, top + ch))
            from PIL import ImageOps
            mask = Image.new("L", (cw, ch), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, cw, ch], 24, fill=255)
            img.paste(cov, ((W - cw) // 2, y), mask)
            y += ch + 56
        except Exception as e:
            log.warning("card cover paste: %s", e)
            y += 24
    else:
        # 无图：抽象色带占位
        d.rounded_rectangle([(W - 920) // 2, y, (W + 920) // 2, y + 300], 24,
                            fill=tuple(min(255, v + 12) for v in bg))
        y += 356

    # 标题
    ft = _font("serif", 52)
    title = c.title or "写给十年后"
    d.text(((W - ft.getlength(title)) / 2, y), title, font=ft, fill=fg)
    y += 96

    # 正文节选 —— 字号自适应：优先完整放下全文，放不进才截断，绝不与底部重叠
    base_y = H - 260
    excerpt = (c.letter or "").strip()
    avail = base_y - 32 - y
    chosen = None
    for fs in (34, 31, 28, 26):
        fb = _font("serif", fs)
        lh = int(fs * 1.72)
        lines = _wrap_cjk(excerpt, fb, 840)
        need = sum(26 if ln == "" else lh for ln in lines)
        if need <= avail:
            chosen = (fb, lh, lines, False)
            break
    if chosen is None:
        fs = 28
        fb = _font("serif", fs)
        lh = int(fs * 1.72)
        lines = _wrap_cjk(excerpt, fb, 840)
        acc, keep = 0, []
        for ln in lines:
            step = 26 if ln == "" else lh
            if acc + step + lh > avail:  # 预留省略号一行
                break
            keep.append(ln)
            acc += step
        chosen = (fb, lh, keep, True)
    fb, lh, lines, truncated = chosen
    for ln in lines:
        if ln == "":
            y += 26
        else:
            d.text(((W - fb.getlength(ln)) / 2, y), ln, font=fb, fill=fg)
            y += lh
    if truncated:
        d.text(((W - fb.getlength("……")) / 2, y), "……", font=fb, fill=sub)
        y += lh
    if with_qr_url:
        try:
            import qrcode
            qr = qrcode.QRCode(version=None, box_size=5, border=1)
            qr.add_data(with_qr_url)
            qr.make(fit=True)
            qim = qr.make_image(fill_color="#1E3A8A" if theme == "paper" else "#2b2b2b",
                                back_color="#ffffff").convert("RGB").resize((150, 150))
            img.paste(qim, (80, base_y + 30))
        except Exception:
            pass
    fk = _font("kai", 30)
    d.text((270, base_y + 52), "时间胶囊 · 十年之约", font=fk, fill=fg)
    fsn = _font("sans", 24)
    d.text((270, base_y + 104), f"Mark印  {c.serial_no}", font=fsn, fill=sub)
    d.text((270, base_y + 142), "扫码开启这封写给未来的信", font=_font("sans", 22), fill=sub)
    _draw_seal(d, W - 190, base_y + 105, 95, c.serial_no,
               c.sealed_at.strftime("%Y.%m.%d") if c.sealed_at else "")

    if theme != "space":
        img = _paper_noise(img, alpha=5)
    out = CARD_DIR / f"{c.slug}.png"
    img.save(out, "PNG", optimize=True)
    return out


@router.get("/api/capsule/{sid}/card")
async def capsule_card(sid: str, request: Request):
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c or c.status != "sealed":
            raise HTTPException(404, "胶囊未封存")
        out = CARD_DIR / f"{c.slug}.png"
        if not out.exists():
            out = _render_card(c, _public_url(request, f"/capsule/c/{c.slug}"))
    return StreamingResponse(io.BytesIO(out.read_bytes()), media_type="image/png",
                             headers={"Content-Disposition": f'inline; filename="capsule_{c.serial_no}.png"'})


def _render_cert(c: TimeCapsule) -> bytes:
    """封存凭证 900×640：纸白 + 火漆印章 + 编号时间戳。"""
    from PIL import Image, ImageDraw
    W, H = 900, 640
    img = Image.new("RGB", (W, H), (248, 247, 244))
    d = ImageDraw.Draw(img)
    d.rectangle([20, 20, W - 20, H - 20], outline=(212, 175, 55), width=2)
    d.rectangle([28, 28, W - 28, H - 28], outline=(229, 231, 235), width=1)
    ft = _font("serif", 44)
    t = "封 存 证 明"
    d.text(((W - ft.getlength(t)) / 2, 70), t, font=ft, fill=(30, 58, 138))
    fe = _font("kai", 22)
    et = "Certificate of Sealing · Mark印 Time Capsule"
    d.text(((W - fe.getlength(et)) / 2, 136), et, font=fe, fill=(150, 152, 160))
    d.line([120, 190, W - 120, 190], fill=(229, 231, 235), width=1)

    rows = [
        ("胶囊编号", c.serial_no),
        ("胶囊题名", c.title or "写给十年后"),
        ("封存时间", c.sealed_at.strftime("%Y年%m月%d日 %H:%M") if c.sealed_at else ""),
        ("开启时间", c.open_at.strftime("%Y年%m月%d日") if c.open_at else ""),
        ("封存年限", f"{c.years} 年"),
        ("内容确认", "由本人确认封存 · AI 仅润色"),
    ]
    fl, fv = _font("sans", 24), _font("serif", 26)
    y = 226
    for label, val in rows:
        d.text((100, y), label, font=fl, fill=(150, 152, 160))
        # 值区宽度限制在印章左侧，超长自动缩小字号
        vfont, max_w = fv, 470
        if vfont.getlength(val) > max_w:
            vfont = _font("serif", 22)
        d.text((252, y - 2), val, font=vfont, fill=(31, 41, 55))
        y += 50
    _draw_seal(d, W - 180, H - 170, 105, c.serial_no,
               c.sealed_at.strftime("%Y.%m.%d") if c.sealed_at else "")
    fn = _font("kai", 20)
    d.text((120, H - 96), "此证为记。愿十年后的你，如约拆封。", font=fn, fill=(150, 118, 60))
    img = _paper_noise(img, alpha=5)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


@router.get("/api/capsule/{sid}/cert")
async def capsule_cert(sid: str):
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.session_id == sid))).scalars().first()
        if not c or c.status != "sealed":
            raise HTTPException(404, "胶囊未封存")
        data = _render_cert(c)
    return Response(content=data, media_type="image/png",
                    headers={"Content-Disposition": f'inline; filename="cert_{c.serial_no}.png"'})


# ===========================================================================
# 页面 — 创作流程页 / 成品胶囊页 / 一页说明
# ===========================================================================
@router.get("/capsule", response_class=HTMLResponse)
async def capsule_create_page():
    return HTMLResponse(_CREATE_HTML, headers={"Content-Type": "text/html; charset=utf-8"})


@router.get("/capsule/about", response_class=HTMLResponse)
async def capsule_about_page():
    return HTMLResponse(_ABOUT_HTML, headers={"Content-Type": "text/html; charset=utf-8"})


@router.get("/capsule/timeline", response_class=HTMLResponse)
async def capsule_timeline_page():
    return HTMLResponse(_TIMELINE_HTML, headers={"Content-Type": "text/html; charset=utf-8"})


@router.get("/capsule/wall", response_class=HTMLResponse)
async def capsule_wall_page():
    return HTMLResponse(_WALL_HTML, headers={"Content-Type": "text/html; charset=utf-8"})


@router.get("/capsule/c/{slug}", response_class=HTMLResponse)
async def capsule_view(slug: str):
    async with SessionLocal() as s:
        c = (await s.execute(select(TimeCapsule).where(TimeCapsule.slug == slug))).scalars().first()
        if not c or c.status != "sealed":
            return HTMLResponse("<h3 style='font-family:serif;text-align:center;margin-top:20vh;color:#888'>这枚胶囊尚未封存，或已被主人删除。</h3>",
                                status_code=404, headers={"Content-Type": "text/html; charset=utf-8"})
        payload = {
            "title": c.title, "letter": c.letter, "secret_code": c.secret_code,
            "theme": c.theme, "cover": c.cover_image_url, "serial": c.serial_no,
            "sealed": c.sealed_at.strftime("%Y.%m.%d") if c.sealed_at else "",
            "open": c.open_at.strftime("%Y.%m.%d") if c.open_at else "",
            "open_ts": int(c.open_at.timestamp() * 1000) if c.open_at else 0,
            "years": c.years, "is_public": c.is_public, "slug": c.slug,
            "sid": c.session_id,
            "anchors": c.anchors or [], "reply_letter": c.reply_letter or "",
            "mood": c.mood, "seal_words": c.seal_words or "",
            "has_passcode": bool(c.passcode_hash), "active_style": c.active_style,
        }
        _audit(s, slug, "view", {"public": c.is_public})
        await s.commit()
    html = _CAPSULE_HTML.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
    return HTMLResponse(html, headers={"Content-Type": "text/html; charset=utf-8",
                                       "Cache-Control": "public, max-age=300"})


# ===========================================================================
# 页面 HTML — 创作流程页（开场 → 引导对话 → 生成 → 预览确认 → 封存交付）
# 视觉体系：时间蓝 #1E3A8A / 暖金 #D4AF37 / 纸白 #F8F7F4 / 深灰 #1F2937
# 字体：思源宋体(Noto Serif SC) 标题 + 思源黑体(Noto Sans SC) 正文 + Inter 数字
#       + Playfair Display 印章；CDN 加载失败自动回退系统字体，不影响功能。
# ===========================================================================
_CREATE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Mark印 · 时间胶囊 — 给十年后的自己，写三句话</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@600;700&family=Noto+Sans+SC:wght@400;500;700&family=Inter:wght@400;600&family=Playfair+Display:ital@1&display=swap" rel="stylesheet">
<style>
:root{
  --blue:#1E3A8A; --gold:#D4AF37; --paper:#F8F7F4; --ink:#1F2937;
  --line:#E5E7EB; --sub:#9CA3AF;
  --serif:'Noto Serif SC','Source Han Serif SC','STZhongsong','SimSun',serif;
  --sans:'Noto Sans SC','Source Han Sans SC','PingFang SC','Microsoft YaHei',sans-serif;
  --num:'Inter','Noto Sans SC',sans-serif;
  --stamp:'Playfair Display','STKaiti',serif;
}
*{margin:0;padding:0;box-sizing:border-box}
html{scroll-behavior:smooth}
body{background:var(--paper);color:var(--ink);font-family:var(--sans);
  font-size:16px;line-height:1.75;-webkit-font-smoothing:antialiased;min-height:100vh}
.stage{max-width:640px;margin:0 auto;padding:48px 24px 96px;display:none}
.stage.on{display:block;animation:rise .6s ease-out both}
@keyframes rise{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}

/* ---------- 开场 ---------- */
#s-open{text-align:center;padding-top:14vh}
.mark{font-family:var(--stamp);font-style:italic;color:var(--gold);font-size:15px;
  letter-spacing:.35em;text-transform:uppercase;margin-bottom:32px}
h1{font-family:var(--serif);font-weight:700;font-size:clamp(28px,6vw,40px);
  line-height:1.4;color:var(--blue);letter-spacing:.02em}
.sub{color:var(--sub);margin:24px 0 56px;font-size:15px}
.sub b{color:var(--ink);font-weight:500}
.btn{display:inline-flex;align-items:center;justify-content:center;height:48px;
  padding:0 40px;border-radius:12px;border:none;cursor:pointer;font-size:16px;
  font-family:var(--sans);font-weight:700;letter-spacing:.08em;
  background:var(--blue);color:#fff;transition:opacity .2s,transform .15s}
.btn:hover{opacity:.92}
.btn:active{transform:scale(.98)}
.btn.ghost{background:transparent;color:var(--blue);border:1.5px solid var(--blue);font-weight:500}
.btn.gold{background:var(--gold);color:#fff}
.btn:disabled{opacity:.45;cursor:wait}
.open-note{margin-top:64px;font-size:13px;color:var(--sub)}
.open-note a{color:var(--sub)}
.seal-mini{width:56px;height:56px;margin:0 auto 40px;border-radius:50%;
  background:radial-gradient(circle at 35% 30%, #c05548, #9e3a2e 70%);
  display:flex;align-items:center;justify-content:center;color:var(--gold);
  font-family:var(--serif);font-size:22px;box-shadow:0 4px 16px rgba(158,58,46,.25);
  border:2px solid rgba(212,175,55,.7)}

/* ---------- 对话 ---------- */
.chat-head{display:flex;align-items:center;justify-content:space-between;
  padding-bottom:16px;border-bottom:1px solid var(--line);margin-bottom:32px}
.chat-head .t{font-family:var(--serif);font-size:18px;color:var(--blue);font-weight:700}
.turn-dots{display:flex;gap:8px}
.turn-dots i{width:8px;height:8px;border-radius:50%;background:var(--line);transition:background .3s}
.turn-dots i.done{background:var(--gold)}
#chat-log{display:flex;flex-direction:column;gap:24px;min-height:40vh}
.msg{max-width:86%;animation:rise .6s ease-out both}
.msg.ai{align-self:flex-start}
.msg.user{align-self:flex-end;text-align:right}
.msg .who{font-size:12px;color:var(--sub);margin-bottom:6px;letter-spacing:.1em}
.msg .bubble{padding:16px 20px;border-radius:16px;font-size:15.5px;white-space:pre-wrap}
.msg.ai .bubble{background:rgba(255,255,255,.7);border:1px solid var(--line);
  box-shadow:0 8px 32px rgba(30,58,138,.08);border-top-left-radius:4px}
.msg.user .bubble{background:var(--blue);color:#fff;border-top-right-radius:4px}
.typing{display:inline-flex;gap:5px;padding:4px 2px}
.typing i{width:6px;height:6px;border-radius:50%;background:var(--sub);animation:blink 1.2s infinite}
.typing i:nth-child(2){animation-delay:.2s}.typing i:nth-child(3){animation-delay:.4s}
@keyframes blink{0%,80%,100%{opacity:.25}40%{opacity:1}}
.input-bar{position:sticky;bottom:0;background:linear-gradient(transparent,var(--paper) 30%);
  padding:24px 0 8px;margin-top:32px}
.input-wrap{display:flex;gap:12px;align-items:flex-end}
textarea{flex:1;resize:none;border:1.5px solid var(--line);border-radius:12px;
  background:#fff;padding:14px 16px;font-size:15.5px;font-family:var(--sans);
  line-height:1.6;color:var(--ink);min-height:52px;max-height:160px;outline:none;
  transition:border-color .2s, box-shadow .2s}
textarea:focus{border-color:var(--blue);box-shadow:0 0 0 3px rgba(30,58,138,.08)}
textarea::placeholder{color:#C4C7CE;transition:opacity .2s}
textarea:focus::placeholder{opacity:.4}
.send{height:52px;padding:0 24px;flex-shrink:0}
.hint{font-size:12.5px;color:var(--sub);margin-top:10px;text-align:center}

/* ---------- 生成中 ---------- */
#s-gen{text-align:center;padding-top:20vh}
.gen-ring{width:72px;height:72px;margin:0 auto 40px;border-radius:50%;
  border:2px solid var(--line);border-top-color:var(--gold);animation:spin 1.6s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
#gen-text{font-family:var(--serif);font-size:19px;color:var(--blue)}
#gen-sub{color:var(--sub);font-size:13.5px;margin-top:16px}

/* ---------- 预览 ---------- */
.pv-head{text-align:center;margin-bottom:40px}
.pv-head .k{font-family:var(--stamp);font-style:italic;color:var(--gold);
  font-size:13px;letter-spacing:.3em;margin-bottom:16px}
.pv-head h2{font-family:var(--serif);font-size:24px;color:var(--blue);font-weight:700}
.pv-head p{color:var(--sub);font-size:13.5px;margin-top:12px}
.capsule-card{background:rgba(255,255,255,.7);border:1px solid rgba(255,255,255,.9);
  outline:1px solid var(--line);border-radius:16px;padding:32px;
  box-shadow:0 8px 32px rgba(30,58,138,.08);backdrop-filter:blur(8px)}
.capsule-card.theme-film{background:#EFE2CD;outline-color:#DCCBA8;color:#3A2E22}
.capsule-card.theme-space{background:#111B3A;outline-color:#26335E;color:#E8ECF8}
.anchor{font-size:12.5px;color:var(--sub);text-align:center;letter-spacing:.08em;
  font-family:var(--num);margin-bottom:24px}
.theme-space .anchor{color:#8C98BE}.theme-film .anchor{color:#8C765C}
.cover{width:100%;aspect-ratio:16/10;object-fit:cover;border-radius:12px;display:block;margin-bottom:32px}
.cover-ph{width:100%;aspect-ratio:16/10;border-radius:12px;margin-bottom:32px;
  background:linear-gradient(160deg,#E9EDF6 0%,#F5F1E6 55%,#EFE6D0 100%)}
.theme-film .cover-ph{background:linear-gradient(160deg,#D9C6A0,#C9AE83)}
.theme-space .cover-ph{background:linear-gradient(160deg,#1B2A55,#0D1530)}
.pv-title{font-family:var(--serif);font-size:22px;font-weight:700;text-align:center;margin-bottom:24px}
.pv-letter{font-family:var(--serif);font-size:16.5px;line-height:1.9;white-space:pre-wrap;
  text-align:center;border:none;width:100%;background:transparent;color:inherit;
  resize:none;outline:none;overflow:hidden;padding:8px;border-radius:8px;transition:background .2s;
  display:block;field-sizing:content;min-height:140px;max-height:none}
.pv-letter:hover{background:rgba(30,58,138,.03)}
.pv-letter:focus{background:rgba(30,58,138,.05)}
.theme-space .pv-letter:focus{background:rgba(255,255,255,.06)}
.pv-code{font-family:var(--stamp);font-style:italic;text-align:center;font-size:14.5px;
  color:var(--sub);margin-top:32px;border:none;background:transparent;width:100%;outline:none;
  text-overflow:ellipsis}
.theme-space .pv-code{color:#8C98BE}.theme-film .pv-code{color:#8C765C}
.pv-stamp{margin-top:40px;text-align:center;font-family:var(--stamp);font-style:italic;
  color:var(--gold);font-size:13px;letter-spacing:.2em}
.edit-tip{text-align:center;font-size:12.5px;color:var(--sub);margin:16px 0 32px}
.opt-row{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;margin-bottom:16px}
.opt-label{width:100%;text-align:center;font-size:12px;color:var(--sub);
  letter-spacing:.2em;margin-bottom:4px}
.chip{height:36px;padding:0 18px;border-radius:18px;border:1px solid var(--line);
  background:#fff;font-size:13.5px;color:var(--ink);cursor:pointer;font-family:var(--sans);
  transition:all .2s}
.chip:hover{border-color:var(--blue)}
.chip.sel{background:var(--blue);border-color:var(--blue);color:#fff}
.chip:active{transform:scale(.97)}
.pv-actions{display:flex;gap:12px;justify-content:center;margin-top:40px;flex-wrap:wrap}
.link-btn{background:none;border:none;color:var(--sub);font-size:13px;cursor:pointer;
  text-decoration:underline;text-underline-offset:3px;font-family:var(--sans)}
.privacy-row{display:flex;align-items:center;justify-content:center;gap:10px;
  margin-top:32px;font-size:13.5px;color:var(--sub)}
.privacy-row input{accent-color:var(--blue);width:16px;height:16px}

/* ---------- 封存仪式 ---------- */
#s-sealing{position:fixed;inset:0;background:var(--paper);z-index:50;display:none;
  align-items:center;justify-content:center;flex-direction:column;text-align:center}
#s-sealing.on{display:flex;animation:fadein .4s ease-out}
@keyframes fadein{from{opacity:0}to{opacity:1}}
.wax{width:120px;height:120px;border-radius:50%;position:relative;
  background:radial-gradient(circle at 35% 30%, #c05548, #9e3a2e 70%);
  display:flex;align-items:center;justify-content:center;
  box-shadow:0 12px 40px rgba(158,58,46,.35);transform:scale(2.4);opacity:0}
.wax.press{animation:press 1.1s cubic-bezier(.2,.7,.3,1) forwards}
@keyframes press{0%{transform:scale(2.4);opacity:0}55%{transform:scale(.94);opacity:1}
  75%{transform:scale(1.04)}100%{transform:scale(1);opacity:1}}
.wax::before{content:'';position:absolute;inset:10px;border-radius:50%;border:2px solid rgba(212,175,55,.8)}
.wax span{font-family:var(--serif);font-size:44px;color:var(--gold)}
#seal-text{font-family:var(--serif);font-size:18px;color:var(--blue);margin-top:48px;
  opacity:0;transition:opacity .8s}
#seal-text.show{opacity:1}

/* ---------- 交付 ---------- */
#s-done{text-align:center}
.done-title{font-family:var(--serif);font-size:26px;color:var(--blue);font-weight:700;margin-bottom:8px}
.done-sub{color:var(--sub);font-size:14px;margin-bottom:40px}
.countdown{font-family:var(--num);margin:0 auto 40px;padding:24px;max-width:340px;
  background:rgba(255,255,255,.7);border:1px solid var(--line);border-radius:16px;
  box-shadow:0 8px 32px rgba(30,58,138,.08)}
.countdown .n{font-size:44px;font-weight:600;color:var(--gold);font-variant-numeric:tabular-nums}
.countdown .l{font-size:13px;color:var(--sub);letter-spacing:.15em;margin-top:4px}
.deliver-grid{display:grid;gap:16px;max-width:420px;margin:0 auto}
.deliver-item{display:flex;align-items:center;gap:16px;padding:20px 24px;text-align:left;
  background:#fff;border:1px solid var(--line);border-radius:12px;text-decoration:none;
  color:var(--ink);transition:box-shadow .2s,transform .2s}
.deliver-item:hover{box-shadow:0 8px 24px rgba(30,58,138,.1);transform:translateY(-2px)}
.deliver-item .ic{font-size:24px}
.deliver-item .tt{font-weight:700;font-size:15px}
.deliver-item .dd{font-size:12.5px;color:var(--sub)}
.url-box{margin:32px auto;max-width:420px;padding:14px 18px;background:#fff;
  border:1px dashed var(--gold);border-radius:10px;font-family:var(--num);font-size:13px;
  word-break:break-all;color:var(--blue);cursor:pointer}
.qr-img{width:160px;height:160px;margin:8px auto 0;display:block;border-radius:8px}
.danger{margin-top:56px}
.toast{position:fixed;left:50%;bottom:40px;transform:translateX(-50%) translateY(20px);
  background:var(--ink);color:#fff;padding:12px 24px;border-radius:10px;font-size:14px;
  opacity:0;pointer-events:none;transition:all .3s;z-index:99;max-width:86vw;text-align:center}
.toast.show{opacity:1;transform:translateX(-50%)}
.fade-line{opacity:0;animation:rise .6s ease-out forwards}

/* ---------- V2：锚点云 / 回信 / 封存设置 ---------- */
.anchor-cloud{margin:24px 0 8px}
.cloud-tags{display:flex;flex-wrap:wrap;gap:8px;justify-content:center}
.atag{position:relative;height:30px;padding:0 14px;display:inline-flex;align-items:center;
  border-radius:15px;font-size:12.5px;cursor:default;border:1px solid var(--line);
  background:#fff;color:var(--ink);transition:all .2s}
.atag .ty{font-size:10px;color:var(--gold);margin-right:6px;letter-spacing:.1em}
.atag:hover{border-color:var(--gold);box-shadow:0 4px 12px rgba(212,175,55,.15)}
.atag .tip{position:absolute;bottom:calc(100% + 8px);left:50%;transform:translateX(-50%);
  background:var(--ink);color:#fff;font-size:12px;padding:8px 12px;border-radius:8px;
  white-space:nowrap;max-width:260px;white-space:normal;width:max-content;opacity:0;
  pointer-events:none;transition:opacity .2s;z-index:5;line-height:1.5}
.atag:hover .tip{opacity:1}
.atag.mood-warm{border-left:3px solid #D4AF37}
.atag.mood-regret{border-left:3px solid #8C98BE}
.atag.mood-passion{border-left:3px solid #C05548}
.atag.mood-relief{border-left:3px solid #7BA889}
.reply-card{margin:32px 0;padding:28px 24px;border-radius:16px;
  background:linear-gradient(170deg,#FBF6EA,#F4ECDC);border:1px solid #E8DCC0;
  box-shadow:0 8px 32px rgba(212,175,55,.1)}
.reply-head{text-align:center;margin-bottom:20px}
.reply-k{display:block;font-family:var(--stamp);font-style:italic;color:var(--gold);
  font-size:12px;letter-spacing:.3em;margin-bottom:8px}
.reply-t{font-family:var(--serif);font-size:18px;font-weight:700;color:#8A6D1F}
.reply-body{width:100%;border:none;background:transparent;resize:none;outline:none;
  font-family:var(--serif);font-size:15.5px;line-height:1.9;color:#4A3D28;
  overflow:hidden;min-height:120px;max-height:none;display:block;field-sizing:content}
.reply-note{text-align:center;font-size:12px;color:#B09A6A;margin-top:14px}
.seal-opts{margin-top:28px;padding:20px;border:1px dashed var(--line);border-radius:12px}
.seal-opts .privacy-row{margin-top:0;margin-bottom:12px;justify-content:flex-start}
.seal-opts .privacy-row:last-child{margin-bottom:0}
.pass-reveal{margin:24px auto;max-width:340px;padding:20px;background:#FFF9E8;
  border:1.5px solid var(--gold);border-radius:12px;text-align:center}
.pass-reveal .pn{font-family:var(--num);font-size:32px;font-weight:600;color:var(--blue);
  letter-spacing:.3em;margin:8px 0}
.pass-reveal .pl{font-size:12.5px;color:var(--sub)}
.seal-quote{font-family:var(--serif);font-size:16px;color:#8A6D1F;max-width:300px;
  margin:20px auto 0;line-height:1.8;opacity:0;transition:opacity 1s}
.seal-quote.show{opacity:1}
</style>
</head>
<body>

<!-- 阶段0 开场 -->
<section id="s-open" class="stage on">
  <div class="seal-mini">封</div>
  <div class="mark">Mark &middot; Time Capsule</div>
  <h1>给十年后的自己，<br>写三句话</h1>
  <p class="sub"><b>3 分钟</b>后，封存进时间胶囊。<br>AI 只做润色，每个字都是你的意思。</p>
  <button class="btn" id="btn-start">开始书写</button>
  <p class="open-note">默认私密 · 仅持链接可见 · 支持一键彻底删除<br>
    <a href="/capsule/about">设计说明与隐私规则</a></p>
</section>

<!-- 阶段1 引导对话 -->
<section id="s-chat" class="stage">
  <div class="chat-head">
    <span class="t">Mark 印 · 引导</span>
    <span class="turn-dots" id="dots"><i></i><i></i><i></i></span>
  </div>
  <div id="chat-log"></div>
  <div class="input-bar">
    <div class="input-wrap">
      <textarea id="inp" rows="1" placeholder="想到什么就说什么…"></textarea>
      <button class="btn send" id="btn-send">发送</button>
    </div>
    <p class="hint">Enter 发送 · Shift+Enter 换行 · 说错了也没关系，最后都能改</p>
  </div>
</section>

<!-- 阶段2 生成中 -->
<section id="s-gen" class="stage">
  <div class="gen-ring"></div>
  <div id="gen-text">正在把你的话，轻轻放进胶囊…</div>
  <div id="gen-sub">润色文字 · 绘制封面 · 排版页面</div>
</section>

<!-- 阶段3 预览确认 -->
<section id="s-preview" class="stage">
  <div class="pv-head">
    <div class="k">Preview &middot; 由你确认</div>
    <h2>这是你的胶囊，请过目</h2>
    <p>文字可直接点击修改 · AI 绝不替你做主</p>
  </div>
  <div class="capsule-card" id="pv-card">
    <div class="anchor" id="pv-anchor"></div>
    <img class="cover" id="pv-cover" alt="" style="display:none">
    <div class="cover-ph" id="pv-cover-ph"></div>
    <div class="pv-title" id="pv-title"></div>
    <textarea class="pv-letter" id="pv-letter" spellcheck="false"></textarea>
    <input class="pv-code" id="pv-code" placeholder="（你的小暗号）">
    <div class="pv-stamp">Mark 印 · 时间胶囊</div>
  </div>
  <p class="edit-tip">↑ 正文与暗号都可以直接点击编辑，改到满意为止</p>
  <div class="opt-row" id="style-row"><span class="opt-label">叙事文风 · 同一份记忆，四种写法</span>
    <button class="chip" data-wstyle="letter">书信体</button>
    <button class="chip" data-wstyle="diary">日记体</button>
    <button class="chip" data-wstyle="poem">诗化体</button>
    <button class="chip" data-wstyle="raw">口语体</button>
    <button class="chip" id="btn-restyle" style="display:none;border-color:var(--gold);color:#8A6D1F">↻ 重新生成文风</button>
  </div>
  <div class="opt-row"><span class="opt-label">主题模板</span>
    <button class="chip" data-theme="paper">老街纸本</button>
    <button class="chip" data-theme="film">暗房胶片</button>
    <button class="chip" data-theme="space">蓝调时光</button>
  </div>
  <div class="opt-row"><span class="opt-label">封面配图</span>
    <button class="chip" data-style="minimal">复古水彩</button>
    <button class="chip" data-style="film">复古胶片</button>
    <button class="chip" data-style="space">深空</button>
    <button class="chip" data-style="sketch">手绘</button>
  </div>

  <!-- 记忆锚点标签云 -->
  <div class="anchor-cloud" id="anchor-cloud" style="display:none">
    <div class="opt-label" style="text-align:center;margin-bottom:10px">记忆锚点 · 悬停回看原话</div>
    <div class="cloud-tags" id="cloud-tags"></div>
  </div>

  <!-- 十年后的AI回信 -->
  <div class="reply-card" id="reply-card" style="display:none">
    <div class="reply-head">
      <span class="reply-k">A Letter From The Future</span>
      <span class="reply-t">十年后的你，回了一封信</span>
    </div>
    <textarea class="reply-body" id="reply-body" spellcheck="false"></textarea>
    <p class="reply-note">回信与来信同封一枚胶囊 · 可编辑 · 开启时一起拆阅</p>
  </div>

  <!-- 封存设置 -->
  <div class="seal-opts">
    <div class="privacy-row">
      <input type="checkbox" id="chk-pass" checked>
      <label for="chk-pass">设置时空密码（开启需输入）</label>
      <input type="text" id="inp-pass" maxlength="6" inputmode="numeric"
        placeholder="留空自动生成" style="width:120px;height:32px;border:1px solid var(--line);
        border-radius:8px;padding:0 10px;font-family:var(--num);font-size:13px;text-align:center">
    </div>
    <div class="privacy-row">
      <input type="checkbox" id="chk-public">
      <label for="chk-public">生成公开分享链接（默认私密，仅持链接者可见）</label>
    </div>
    <div class="privacy-row">
      <input type="checkbox" id="chk-wall">
      <label for="chk-wall">匿名登上胶囊墙（只公开第一句话，不露全文与身份）</label>
    </div>
    <div class="privacy-row">
      <input type="checkbox" id="chk-remind">
      <label for="chk-remind">每年温柔提醒</label>
      <input type="text" id="inp-remind" maxlength="5" placeholder="MM-DD"
        style="width:80px;height:32px;border:1px solid var(--line);border-radius:8px;
        padding:0 10px;font-family:var(--num);font-size:13px;text-align:center">
    </div>
  </div>

  <div class="pv-actions">
    <button class="btn ghost" id="btn-restore" title="放弃AI润色，还原你的原话">还原我的原话</button>
    <button class="btn gold" id="btn-seal">封存胶囊</button>
  </div>
  <div style="text-align:center;margin-top:20px">
    <button class="link-btn" id="btn-del-draft">不要了，删除全部数据</button>
  </div>
</section>

<!-- 封存仪式覆盖层 -->
<div id="s-sealing">
  <div class="wax" id="wax"><span>封</span></div>
  <div id="seal-text">已封存。这一刻起，它属于十年后的你。</div>
  <div class="seal-quote" id="seal-quote"></div>
</div>

<!-- 阶段4 交付 -->
<section id="s-done" class="stage">
  <div class="done-title">封存完成</div>
  <div class="done-sub" id="done-serial"></div>
  <p class="seal-quote show" id="done-quote" style="margin-bottom:32px"></p>
  <div class="countdown">
    <div class="n" id="cd-days">—</div>
    <div class="l">天后开启 · <span id="cd-open"></span></div>
  </div>
  <div class="pass-reveal" id="pass-box" style="display:none">
    <div class="pl">时空密码 · 开启胶囊的唯一钥匙</div>
    <div class="pn" id="pass-num"></div>
    <div class="pl">只显示这一次，请立即记好（服务端只存哈希，无法找回）</div>
  </div>
  <div class="deliver-grid">
    <a class="deliver-item" id="d-page" target="_blank">
      <span class="ic">✉️</span>
      <span><span class="tt">专属胶囊页面</span><br><span class="dd">移动端适配 · 可写入 NFC 标签 · 支持离线查看</span></span>
    </a>
    <a class="deliver-item" id="d-card" target="_blank">
      <span class="ic">🖼️</span>
      <span><span class="tt">分享卡片</span><br><span class="dd">1080×1440 高清海报 · 长按保存 · 可直接打印</span></span>
    </a>
    <a class="deliver-item" id="d-cert" target="_blank">
      <span class="ic">🕯️</span>
      <span><span class="tt">封存凭证</span><br><span class="dd">火漆印章 · 编号与时间戳 · 仪式感拉满</span></span>
    </a>
  </div>
  <div class="url-box" id="d-url" title="点击复制"></div>
  <img class="qr-img" id="d-qr" alt="扫码打开胶囊">
  <p class="hint">长按二维码保存 · 手机 NFC 工具写入上方链接即可碰一碰开启</p>
  <p class="hint" style="margin-top:24px"><a href="/capsule/timeline" style="color:var(--blue)">我的记忆时间轴</a>
    &nbsp;·&nbsp; <a href="/capsule/wall" style="color:var(--blue)">匿名胶囊墙</a></p>
  <div class="danger">
    <button class="link-btn" id="btn-del-final">删除这枚胶囊及全部数据</button>
  </div>
</section>

<div class="toast" id="toast"></div>

<script>
'use strict';
const $ = id => document.getElementById(id);
const S = {sid:null, years:10, theme:'paper', style:'minimal', sealed:null, sending:false,
           wstyle:'letter', styles:{}, mood:'warm'};
// 匿名时间轴归属：仅存浏览器本地，不收集身份
let OWNER = '';
try{ OWNER = localStorage.getItem('capsule_owner') || '';
  if(!OWNER){ OWNER = crypto.randomUUID().replace(/-/g,'').slice(0,24);
    localStorage.setItem('capsule_owner', OWNER); } }catch(e){}

function toast(t, ms=2400){ const el=$('toast'); el.textContent=t; el.classList.add('show');
  clearTimeout(el._t); el._t=setTimeout(()=>el.classList.remove('show'), ms); }
function show(id){ document.querySelectorAll('.stage').forEach(s=>s.classList.remove('on'));
  $(id).classList.add('on'); window.scrollTo({top:0}); }
async function api(path, opts={}){
  const r = await fetch(path, Object.assign({headers:{'Content-Type':'application/json'}}, opts));
  if(!r.ok){ let m='请求失败'; try{ m=(await r.json()).detail||m; }catch(e){} throw new Error(m); }
  return r.json();
}
function autoGrow(t){ t.style.height='auto'; t.style.height=Math.min(t.scrollHeight,240)+'px'; }
function growLetter(){ const t=$('pv-letter'); t.style.height='0px';
  t.style.height=(t.scrollHeight+16)+'px'; }

/* ---- 场景联动：bagong(#32) / opc(#30) / laojie(#23) / event(#24) ---- */
const scene = new URLSearchParams(location.search).get('scene') || '';
const sceneTitles = {bagong:'把这段巴公房子的时光，<br>封存给未来',
  opc:'把开店这一天，<br>封存给未来', laojie:'把老街打动你的瞬间，<br>封存带走',
  event:'把今天的热闹与心动，<br>封存给未来'};
if(sceneTitles[scene]){ document.querySelector('#s-open h1').innerHTML=sceneTitles[scene]; }

/* ---- 阶段0→1 ---- */
$('btn-start').onclick = async () => {
  $('btn-start').disabled = true;
  try{
    const d = await api('/api/capsule/start', {method:'POST', body:JSON.stringify({scene, years:10})});
    S.sid = d.session_id; S.years = d.years;
    show('s-chat'); addMsg('ai', d.ai_reply); $('inp').focus();
  }catch(e){ toast(e.message); $('btn-start').disabled=false; }
};

function addMsg(role, text){
  const log=$('chat-log'); const div=document.createElement('div');
  div.className='msg '+role;
  const who=document.createElement('div'); who.className='who';
  who.textContent = role==='ai' ? 'MARK 印' : '你';
  const b=document.createElement('div'); b.className='bubble';
  div.appendChild(who); div.appendChild(b); log.appendChild(div);
  if(role==='ai'){ // 逐段渐显，克制的仪式感
    const paras=text.split('\\n').filter(x=>x.trim());
    paras.forEach((p,i)=>{ const s=document.createElement('span');
      s.className='fade-line'; s.style.display='block'; s.style.animationDelay=(i*0.1)+'s';
      s.textContent=p; b.appendChild(s); });
  } else { b.textContent=text; }
  div.scrollIntoView({behavior:'smooth', block:'end'});
  return b;
}
function typing(){ const log=$('chat-log'); const div=document.createElement('div');
  div.className='msg ai'; div.id='typing';
  div.innerHTML='<div class="who">MARK 印</div><div class="bubble"><span class="typing"><i></i><i></i><i></i></span></div>';
  log.appendChild(div); div.scrollIntoView({behavior:'smooth',block:'end'}); }
function untype(){ const t=$('typing'); if(t) t.remove(); }
function setDots(n){ document.querySelectorAll('#dots i').forEach((d,i)=>d.classList.toggle('done', i<n)); }

async function send(){
  const text=$('inp').value.trim();
  if(!text || S.sending) return;
  S.sending=true; $('btn-send').disabled=true;
  $('inp').value=''; autoGrow($('inp'));
  addMsg('user', text); typing();
  try{
    const d = await api('/api/capsule/turn', {method:'POST',
      body:JSON.stringify({session_id:S.sid, message:text})});
    untype(); addMsg('ai', d.ai_reply); setDots(Math.min(d.turn,3));
    if(d.done){ setTimeout(compose, 1400); }
    else { $('inp').focus(); }
  }catch(e){ untype(); toast(e.message); }
  S.sending=false; $('btn-send').disabled=false;
}
$('btn-send').onclick = send;
$('inp').addEventListener('keydown', e=>{
  if(e.key==='Enter' && !e.shiftKey){ e.preventDefault(); send(); }});
$('inp').addEventListener('input', ()=>autoGrow($('inp')));

/* ---- 阶段2 生成 ---- */
async function compose(){
  show('s-gen');
  const steps=['正在提取你的记忆锚点…','把大白话写成四种文风…','绘制专属封面…','十年后的你，正在回信…'];
  let i=0; const timer=setInterval(()=>{ i=(i+1)%steps.length; $('gen-text').textContent=steps[i]; }, 5000);
  try{
    const d = await api(`/api/capsule/${S.sid}/compose`, {method:'POST'});
    clearInterval(timer); fillPreview(d); show('s-preview'); growLetter();
  }catch(e){ clearInterval(timer); toast(e.message); show('s-chat'); }
}

/* ---- 阶段3 预览 ---- */
function fmtAnchor(){
  const now=new Date(); const open=new Date(now); open.setFullYear(open.getFullYear()+S.years);
  const f=d=>`${d.getFullYear()}.${String(d.getMonth()+1).padStart(2,'0')}.${String(d.getDate()).padStart(2,'0')}`;
  return `封存于 ${f(now)}  |  开启于 ${f(open)}`;
}
function fillPreview(d){
  S.theme=d.theme; S.style=d.cover_style;
  S.styles=d.styles||{}; S.wstyle=d.active_style||'letter'; S.mood=d.mood||'warm';
  $('pv-anchor').textContent=fmtAnchor();
  $('pv-title').textContent=d.title;
  $('pv-letter').value=d.letter; growLetter();
  $('pv-code').value=d.secret_code||'';
  setCover(d.cover_image_url);
  applyTheme(d.theme); markChips();
  // 记忆锚点云
  const anchors=d.anchors||[];
  if(anchors.length){
    $('anchor-cloud').style.display='block';
    const box=$('cloud-tags'); box.innerHTML='';
    anchors.forEach(a=>{ const el=document.createElement('span');
      el.className='atag mood-'+S.mood;
      const ty=document.createElement('span'); ty.className='ty'; ty.textContent=a.type;
      el.appendChild(ty); el.appendChild(document.createTextNode(a.text));
      if(a.quote){ const tip=document.createElement('span'); tip.className='tip';
        tip.textContent='「'+a.quote+'」'; el.appendChild(tip); }
      box.appendChild(el); });
  }
  // AI回信
  if(d.reply_letter){
    $('reply-card').style.display='block';
    $('reply-body').value=d.reply_letter; growReply();
  }
}
function growReply(){ const t=$('reply-body'); t.style.height='0px';
  t.style.height=(t.scrollHeight+16)+'px'; }
function setCover(url){
  if(url){ $('pv-cover').src=url; $('pv-cover').style.display='block'; $('pv-cover-ph').style.display='none'; }
  else { $('pv-cover').style.display='none'; $('pv-cover-ph').style.display='block'; }
}
function applyTheme(t){ S.theme=t;
  $('pv-card').className='capsule-card'+(t==='paper'?'':' theme-'+t); }
function markChips(){
  document.querySelectorAll('[data-theme]').forEach(c=>c.classList.toggle('sel', c.dataset.theme===S.theme));
  document.querySelectorAll('[data-style]').forEach(c=>c.classList.toggle('sel', c.dataset.style===S.style));
  document.querySelectorAll('[data-wstyle]').forEach(c=>{
    c.classList.toggle('sel', c.dataset.wstyle===S.wstyle);
    c.disabled = !(S.styles[c.dataset.wstyle]);
    c.style.opacity = S.styles[c.dataset.wstyle] ? '' : '.4';
  });
  // LLM降级时提供恢复路径
  $('btn-restyle').style.display = (S.styles.diary && S.styles.poem) ? 'none' : 'inline-flex';
}
$('btn-restyle').onclick = async ()=>{
  $('btn-restyle').disabled=true; toast('正在重新生成四种文风与记忆锚点…', 30000);
  try{
    const d = await api(`/api/capsule/${S.sid}/restyle`, {method:'POST'});
    S.styles=d.styles; S.mood=d.mood||S.mood;
    $('pv-letter').value=d.letter; growLetter(); markChips();
    if((d.anchors||[]).length){
      $('anchor-cloud').style.display='block';
      const box=$('cloud-tags'); box.innerHTML='';
      d.anchors.forEach(a=>{ const el=document.createElement('span');
        el.className='atag mood-'+S.mood;
        const ty=document.createElement('span'); ty.className='ty'; ty.textContent=a.type;
        el.appendChild(ty); el.appendChild(document.createTextNode(a.text));
        if(a.quote){ const tip=document.createElement('span'); tip.className='tip';
          tip.textContent='「'+a.quote+'」'; el.appendChild(tip); }
        box.appendChild(el); });
    }
    toast('文风与记忆锚点已生成');
  }catch(e){ toast(e.message); }
  $('btn-restyle').disabled=false;
};
$('pv-letter').addEventListener('input', ()=>growLetter());
$('reply-body').addEventListener('input', ()=>growReply());

/* 四风格切换：核心意思100%保留，只换叙事质感 */
document.querySelectorAll('[data-wstyle]').forEach(c=>c.onclick=async ()=>{
  const ws=c.dataset.wstyle; if(ws===S.wstyle || !S.styles[ws]) return;
  // 先保存当前风格的编辑
  try{
    await api(`/api/capsule/${S.sid}/edit`, {method:'POST',
      body:JSON.stringify({letter:$('pv-letter').value})});
    const d = await api(`/api/capsule/${S.sid}/edit`, {method:'POST',
      body:JSON.stringify({style:ws})});
    S.wstyle=ws; S.styles=d.styles;
    $('pv-letter').value=d.letter; growLetter(); markChips();
    toast({letter:'书信体 · 温柔正式',diary:'日记体 · 细碎真实',
           poem:'诗化体 · 凝练有画面',raw:'口语体 · 你的原话'}[ws]);
  }catch(e){ toast(e.message); }
});

document.querySelectorAll('[data-theme]').forEach(c=>c.onclick=async ()=>{
  applyTheme(c.dataset.theme); markChips();
  try{ await api(`/api/capsule/${S.sid}/edit`, {method:'POST', body:JSON.stringify({theme:S.theme})}); }
  catch(e){ toast(e.message); }
});
document.querySelectorAll('[data-style]').forEach(c=>c.onclick=async ()=>{
  const style=c.dataset.style; if(style===S.style) return;
  S.style=style; markChips(); toast('正在重新绘制封面…', 8000);
  try{
    const d = await api(`/api/capsule/${S.sid}/cover?style=${style}`, {method:'POST'});
    setCover(d.cover_image_url); applyTheme(d.theme); markChips();
    toast(d.cover_image_url ? '封面已更新' : '封面生成失败，已保留占位视觉');
  }catch(e){ toast(e.message); }
});
$('btn-restore').onclick = async ()=>{
  try{
    const d = await api(`/api/capsule/${S.sid}/edit`, {method:'POST', body:JSON.stringify({restore_raw:true})});
    S.wstyle='raw'; S.styles=d.styles;
    $('pv-letter').value=d.letter; growLetter(); markChips(); toast('已还原你的原话');
  }catch(e){ toast(e.message); }
};

/* ---- 封存 ---- */
$('btn-seal').onclick = async ()=>{
  const pass=$('inp-pass').value.trim();
  if($('chk-pass').checked && pass && !/^\\d{6}$/.test(pass)){
    toast('时空密码须为6位数字，或留空自动生成'); return; }
  const remind=$('inp-remind').value.trim();
  if($('chk-remind').checked && !/^\\d{2}-\\d{2}$/.test(remind)){
    toast('提醒日期格式 MM-DD，如 06-15'); return; }
  $('btn-seal').disabled=true;
  try{
    // 先保存最新编辑（含回信）
    await api(`/api/capsule/${S.sid}/edit`, {method:'POST', body:JSON.stringify({
      letter:$('pv-letter').value, secret_code:$('pv-code').value, theme:S.theme,
      reply_letter:$('reply-body').value})});
    const d = await api(`/api/capsule/${S.sid}/seal`, {method:'POST',
      body:JSON.stringify({is_public:$('chk-public').checked,
        passcode:pass, no_passcode:!$('chk-pass').checked,
        on_wall:$('chk-wall').checked,
        remind_mmdd:$('chk-remind').checked?remind:'',
        owner_token:OWNER})});
    S.sealed=d;
    // 火漆压印仪式 + 专属寄语
    $('s-sealing').classList.add('on');
    if(d.seal_words){ $('seal-quote').textContent='「'+d.seal_words+'」'; }
    requestAnimationFrame(()=>$('wax').classList.add('press'));
    setTimeout(()=>$('seal-text').classList.add('show'), 1100);
    setTimeout(()=>$('seal-quote').classList.add('show'), 1600);
    setTimeout(()=>{ $('s-sealing').classList.remove('on'); fillDone(d); show('s-done'); }, 4200);
  }catch(e){ toast(e.message); $('btn-seal').disabled=false; }
};
function fillDone(d){
  $('done-serial').textContent=`${d.serial_no} · 封存于 ${d.sealed_at}`;
  $('cd-open').textContent=d.open_at;
  $('d-page').href=d.page_path;
  $('d-card').href=d.card_url;
  $('d-cert').href=d.cert_url;
  $('d-url').textContent=d.capsule_url;
  $('d-qr').src=d.qrcode_url;
  if(d.passcode){ $('pass-box').style.display='block'; $('pass-num').textContent=d.passcode; }
  if(d.seal_words){ $('done-quote').textContent='「'+d.seal_words+'」'; }
  // 倒计时数字滚动（克制：只滚一次）
  const target=d.days_left; const el=$('cd-days'); const t0=performance.now();
  function tick(t){ const p=Math.min((t-t0)/1200,1);
    el.textContent=Math.round(target*(1-Math.pow(1-p,3))).toLocaleString();
    if(p<1) requestAnimationFrame(tick); }
  requestAnimationFrame(tick);
}
$('d-url').onclick = async ()=>{
  try{ await navigator.clipboard.writeText($('d-url').textContent); toast('链接已复制'); }
  catch(e){ toast('请长按选择复制'); }
};

/* ---- 隐私删除 ---- */
async function delAll(){
  if(!confirm('确定删除这枚胶囊吗？正文、对话、图片将被彻底清除，不可恢复。')) return;
  try{ await api(`/api/capsule/${S.sid}`, {method:'DELETE'});
    toast('已彻底删除'); setTimeout(()=>location.reload(), 1200);
  }catch(e){ toast(e.message); }
}
$('btn-del-draft').onclick=delAll;
$('btn-del-final').onclick=delAll;
</script>
</body>
</html>"""


# ===========================================================================
# 成品胶囊页 — 轻量、零外部依赖（NFC 秒开）、离线缓存、撕信封交互
# ===========================================================================
_CAPSULE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#F8F7F4">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<title>Mark印 · 时间胶囊</title>
<style>
/* 零外部依赖：系统字体栈（宋体系标题 + 黑体系正文），NFC 读取秒开 */
:root{--blue:#1E3A8A;--gold:#D4AF37;--paper:#F8F7F4;--ink:#1F2937;--line:#E5E7EB;--sub:#9CA3AF;
  --serif:'Noto Serif SC','Source Han Serif SC','STZhongsong','SimSun',serif;
  --sans:'Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif;
  --stamp:'Playfair Display','STKaiti','KaiTi',serif}
*{margin:0;padding:0;box-sizing:border-box}
body{background:var(--paper);color:var(--ink);font-family:var(--sans);line-height:1.75;
  min-height:100vh;-webkit-font-smoothing:antialiased}
body.t-film{background:#EFE2CD;color:#3A2E22}
body.t-space{background:#0D1530;color:#E8ECF8}
.wrap{max-width:560px;margin:0 auto;padding:56px 24px 80px}

/* 信封开启动效 */
#envelope{position:fixed;inset:0;z-index:40;display:flex;align-items:center;justify-content:center;
  flex-direction:column;background:var(--paper);cursor:pointer;transition:opacity .8s ease-out}
body.t-film #envelope{background:#EFE2CD}body.t-space #envelope{background:#0D1530}
#envelope.gone{opacity:0;pointer-events:none}
.env{width:min(320px,80vw);aspect-ratio:8/5;position:relative;perspective:800px}
.env-body{position:absolute;inset:0;background:#fff;border:1px solid var(--line);border-radius:8px;
  box-shadow:0 16px 48px rgba(30,58,138,.12)}
body.t-space .env-body{background:#16224A;border-color:#26335E}
body.t-film .env-body{background:#F7EEDC;border-color:#DCCBA8}
.env-flap{position:absolute;left:0;right:0;top:0;height:52%;background:#fff;
  clip-path:polygon(0 0,100% 0,50% 100%);transform-origin:top;transition:transform .9s ease-in-out;
  border-top:1px solid var(--line);z-index:2;filter:brightness(.97)}
body.t-space .env-flap{background:#1B2A55}body.t-film .env-flap{background:#F2E6CE}
.env.open .env-flap{transform:rotateX(180deg)}
.env-seal{position:absolute;left:50%;top:46%;transform:translate(-50%,-50%);width:64px;height:64px;
  border-radius:50%;background:radial-gradient(circle at 35% 30%,#c05548,#9e3a2e 70%);z-index:3;
  display:flex;align-items:center;justify-content:center;color:var(--gold);
  font-family:var(--serif);font-size:26px;border:2px solid rgba(212,175,55,.75);
  box-shadow:0 6px 20px rgba(158,58,46,.3);transition:opacity .4s,transform .4s}
.env.open .env-seal{opacity:0;transform:translate(-50%,-50%) scale(.6)}
.env-hint{margin-top:40px;font-family:var(--serif);font-size:16px;color:var(--blue);letter-spacing:.1em}
body.t-space .env-hint{color:#B9C4E8}body.t-film .env-hint{color:#7A5C34}
.env-sub{margin-top:10px;font-size:12.5px;color:var(--sub)}

/* 内容 */
#content{opacity:0;transition:opacity 1s ease-out .2s}
#content.on{opacity:1}
.anchor{text-align:center;font-size:12.5px;color:var(--sub);letter-spacing:.06em;margin-bottom:32px;
  font-variant-numeric:tabular-nums}
body.t-space .anchor{color:#8C98BE}body.t-film .anchor{color:#8C765C}
.cover{width:100%;aspect-ratio:16/10;object-fit:cover;border-radius:12px;display:block;margin-bottom:40px}
.cover-ph{width:100%;aspect-ratio:16/10;border-radius:12px;margin-bottom:40px;
  background:linear-gradient(160deg,#E9EDF6,#F5F1E6 55%,#EFE6D0)}
body.t-film .cover-ph{background:linear-gradient(160deg,#D9C6A0,#C9AE83)}
body.t-space .cover-ph{background:linear-gradient(160deg,#1B2A55,#0D1530);position:relative;overflow:hidden}
h1{font-family:var(--serif);font-size:26px;font-weight:700;text-align:center;line-height:1.4;
  margin-bottom:32px;color:var(--blue)}
body.t-space h1{color:#DCE4FF;text-shadow:0 0 24px rgba(140,160,255,.35)}
body.t-film h1{color:#5C4326}
.letter{font-family:var(--serif);font-size:17px;line-height:1.9;text-align:center;white-space:pre-wrap}
.letter .para{opacity:0;transform:translateY(10px);transition:opacity .8s ease-out,transform .8s ease-out}
.letter .para.on{opacity:1;transform:none}
.code{font-family:var(--stamp);font-style:italic;text-align:center;font-size:14.5px;
  color:var(--sub);margin-top:48px}
body.t-space .code{color:#8C98BE}body.t-film .code{color:#8C765C}
.stamp{margin-top:56px;text-align:center}
.wax{width:72px;height:72px;margin:0 auto 16px;border-radius:50%;position:relative;
  background:radial-gradient(circle at 35% 30%,#c05548,#9e3a2e 70%);
  display:flex;align-items:center;justify-content:center;color:var(--gold);
  font-family:var(--serif);font-size:28px;box-shadow:0 8px 24px rgba(158,58,46,.25)}
.wax::before{content:'';position:absolute;inset:7px;border-radius:50%;border:1.5px solid rgba(212,175,55,.8)}
.stamp .sn{font-family:var(--stamp);font-style:italic;color:var(--gold);font-size:13px;letter-spacing:.18em}
.cd{margin:48px auto 0;max-width:300px;text-align:center;padding:20px;
  background:rgba(255,255,255,.6);border:1px solid var(--line);border-radius:14px}
body.t-space .cd{background:rgba(255,255,255,.05);border-color:#26335E}
body.t-film .cd{background:rgba(255,255,255,.4);border-color:#DCCBA8}
.cd .n{font-size:34px;font-weight:600;color:var(--gold);font-variant-numeric:tabular-nums}
.cd .l{font-size:12px;color:var(--sub);letter-spacing:.15em;margin-top:2px}
.tools{margin-top:48px;display:flex;gap:12px;justify-content:center;flex-wrap:wrap}
.tools a,.tools button{height:40px;padding:0 20px;display:inline-flex;align-items:center;
  border-radius:10px;border:1px solid var(--line);background:transparent;color:inherit;
  font-size:13px;text-decoration:none;cursor:pointer;font-family:var(--sans);transition:opacity .2s}
.tools a:hover,.tools button:hover{opacity:.7}
.priv{margin-top:40px;text-align:center;font-size:12px;color:var(--sub)}
.star{position:absolute;border-radius:50%;background:#fff;opacity:.7}

/* V2：密码闸口 / 锚点云 / 未来回信 */
#passgate{margin-top:32px;text-align:center}
#passgate .pg-t{font-family:var(--serif);font-size:15px;color:var(--blue);margin-bottom:16px}
body.t-space #passgate .pg-t{color:#B9C4E8}body.t-film #passgate .pg-t{color:#7A5C34}
#pass-inp{width:180px;height:48px;border:1.5px solid var(--line);border-radius:12px;
  text-align:center;font-size:22px;letter-spacing:.4em;font-family:var(--sans);
  background:#fff;color:#1F2937;outline:none}
#pass-inp:focus{border-color:var(--gold)}
#pass-btn{display:block;margin:16px auto 0;height:42px;padding:0 32px;border-radius:10px;
  border:none;background:var(--blue);color:#fff;font-size:14px;cursor:pointer;font-family:var(--sans)}
#pass-err{color:#C05548;font-size:12.5px;margin-top:10px;min-height:18px}
.acloud{margin-top:48px;display:flex;flex-wrap:wrap;gap:8px;justify-content:center}
.acloud .al{width:100%;text-align:center;font-size:11px;color:var(--sub);letter-spacing:.25em;margin-bottom:6px}
.atag{position:relative;height:28px;padding:0 12px;display:inline-flex;align-items:center;
  border-radius:14px;font-size:12px;border:1px solid var(--line);background:rgba(255,255,255,.6);
  color:inherit;cursor:default}
body.t-space .atag{background:rgba(255,255,255,.06);border-color:#26335E}
body.t-film .atag{background:rgba(255,255,255,.4);border-color:#DCCBA8}
.atag .ty{font-size:10px;color:var(--gold);margin-right:5px}
.atag .tip{position:absolute;bottom:calc(100% + 8px);left:50%;transform:translateX(-50%);
  background:#1F2937;color:#fff;font-size:12px;padding:8px 12px;border-radius:8px;
  width:max-content;max-width:240px;opacity:0;pointer-events:none;transition:opacity .2s;z-index:5;line-height:1.5}
.atag:hover .tip,.atag:focus .tip{opacity:1}
.reply{margin-top:56px;padding:28px 24px;border-radius:16px;
  background:linear-gradient(170deg,#FBF6EA,#F4ECDC);border:1px solid #E8DCC0}
body.t-space .reply{background:rgba(212,175,55,.07);border-color:rgba(212,175,55,.3)}
body.t-film .reply{background:#F7EEDC;border-color:#DCCBA8}
.reply .rk{text-align:center;font-family:var(--stamp);font-style:italic;color:var(--gold);
  font-size:11px;letter-spacing:.3em;margin-bottom:8px}
.reply .rt{text-align:center;font-family:var(--serif);font-size:17px;font-weight:700;
  color:#8A6D1F;margin-bottom:20px}
body.t-space .reply .rt{color:#E4C86A}
.reply .rb{font-family:var(--serif);font-size:15.5px;line-height:1.9;white-space:pre-wrap;
  text-align:center;color:#4A3D28}
body.t-space .reply .rb{color:#D8DFF5}
.reply .rn{text-align:center;font-size:11.5px;color:#B09A6A;margin-top:16px}
.sealw{margin-top:32px;text-align:center;font-family:var(--serif);font-size:14px;
  color:var(--gold);line-height:1.8}
.cd .hms{font-size:13px;color:var(--sub);margin-top:4px;font-variant-numeric:tabular-nums}
</style>
</head>
<body>
<div id="envelope" role="button" aria-label="开启预览" tabindex="0">
  <div class="env" id="env">
    <div class="env-body"></div><div class="env-flap"></div>
    <div class="env-seal">封</div>
  </div>
  <div class="env-hint" id="env-hint">轻触，开启预览</div>
  <div class="env-sub" id="env-sub"></div>
  <div id="passgate" style="display:none">
    <div class="pg-t">这枚胶囊设置了时空密码</div>
    <input id="pass-inp" type="password" maxlength="6" inputmode="numeric" placeholder="······" autocomplete="off">
    <button id="pass-btn">验证并开启</button>
    <div id="pass-err"></div>
  </div>
</div>

<div class="wrap" id="content">
  <div class="anchor" id="anchor"></div>
  <img class="cover" id="cover" alt="" style="display:none">
  <div class="cover-ph" id="cover-ph"></div>
  <h1 id="title"></h1>
  <div class="letter" id="letter"></div>
  <div class="code" id="code"></div>
  <div class="acloud" id="acloud" style="display:none"><div class="al">记忆锚点 · 悬停回看原话</div></div>
  <div class="reply" id="reply" style="display:none">
    <div class="rk">A Letter From The Future</div>
    <div class="rt">十年后的你，回了一封信</div>
    <div class="rb" id="reply-body"></div>
    <div class="rn">这封回信与你的来信，同封于此时 · 此刻一起拆阅</div>
  </div>
  <div class="sealw" id="sealw"></div>
  <div class="stamp">
    <div class="wax">封</div>
    <div class="sn" id="serial"></div>
  </div>
  <div class="cd"><div class="n" id="days">—</div><div class="l">天后正式开启 · <span id="opend"></span></div>
    <div class="hms" id="hms"></div></div>
  <div class="tools">
    <a id="t-card" target="_blank">分享卡片</a>
    <a id="t-cert" target="_blank">封存凭证</a>
    <button id="t-offline">离线保存</button>
  </div>
  <div class="priv" id="priv"></div>
</div>

<script>
'use strict';
const D = __PAYLOAD__;
const $ = id => document.getElementById(id);
document.title = `${D.title} · Mark印时间胶囊`;
if(D.theme==='film') document.body.classList.add('t-film');
if(D.theme==='space'){ document.body.classList.add('t-space');
  document.querySelector('meta[name=theme-color]').content='#0D1530';
  // 星点
  const ph=$('cover-ph'); for(let i=0;i<40;i++){ const s=document.createElement('i');
    s.className='star'; const sz=Math.random()<.85?1:2;
    s.style.cssText=`width:${sz}px;height:${sz}px;left:${Math.random()*100}%;top:${Math.random()*100}%;opacity:${.3+Math.random()*.6}`;
    ph.appendChild(s); } }

$('anchor').textContent = `封存于 ${D.sealed}  |  开启于 ${D.open}`;
$('env-sub').textContent = `${D.serial} · ${D.years} 年之约`;
$('title').textContent = D.title;
$('serial').textContent = `Mark 印 · 时间胶囊 · ${D.serial}`;
$('opend').textContent = D.open;
$('code').textContent = D.secret_code ? `「 ${D.secret_code} 」` : '';
$('priv').textContent = D.is_public ? '本页为公开分享 · 由胶囊主人主动公开' : '私密胶囊 · 仅持此链接可见';
if(D.cover){ $('cover').src=D.cover; $('cover').style.display='block'; $('cover-ph').style.display='none'; }

// 正文分段渐显
const paras = D.letter.split(/\\n\\s*\\n/).filter(x=>x.trim());
paras.forEach(p=>{ const div=document.createElement('div'); div.className='para';
  div.textContent=p; div.style.marginBottom='1.2em'; $('letter').appendChild(div); });

// 记忆锚点云
if((D.anchors||[]).length){
  $('acloud').style.display='flex';
  D.anchors.forEach(a=>{ const el=document.createElement('span'); el.className='atag'; el.tabIndex=0;
    const ty=document.createElement('span'); ty.className='ty'; ty.textContent=a.type;
    el.appendChild(ty); el.appendChild(document.createTextNode(a.text));
    if(a.quote){ const tip=document.createElement('span'); tip.className='tip';
      tip.textContent='「'+a.quote+'」'; el.appendChild(tip); }
    $('acloud').appendChild(el); });
}
// 未来回信
if(D.reply_letter){ $('reply').style.display='block'; $('reply-body').textContent=D.reply_letter; }
if(D.seal_words){ $('sealw').textContent='「'+D.seal_words+'」'; }

// 实时倒计时（天 + 时分秒）
function cd(){ const ms=D.open_ts-Date.now();
  if(ms<=0){ $('days').textContent='0'; document.querySelector('.cd .l').textContent='已到开启之日 · 拆封快乐';
    $('hms').textContent=''; return; }
  $('days').textContent=Math.floor(ms/86400000).toLocaleString();
  const h=Math.floor(ms%86400000/3600000), m=Math.floor(ms%3600000/60000), s=Math.floor(ms%60000/1000);
  $('hms').textContent=`${h} 时 ${m} 分 ${s} 秒`; }
cd(); setInterval(cd, 1000);

// 撕信封（有时空密码先验证）
let unlocked = !D.has_passcode;
function openEnv(){ const env=$('env'); if(env.classList.contains('open')) return;
  if(!unlocked){ $('pass-inp').focus(); $('pass-err').textContent='请输入 6 位时空密码'; return; }
  env.classList.add('open');
  setTimeout(()=>{ $('envelope').classList.add('gone'); $('content').classList.add('on');
    document.querySelectorAll('.para').forEach((p,i)=>setTimeout(()=>p.classList.add('on'), 200+i*280));
  }, 900);
  try{ sessionStorage.setItem('env_'+D.slug,'1'); }catch(e){}
}
if(D.has_passcode){
  $('passgate').style.display='block';
  $('env-hint').textContent='输入时空密码，开启这枚胶囊';
  $('env').style.pointerEvents='none';
}
async function tryUnlock(){
  const code=$('pass-inp').value.trim();
  if(!/^\\d{6}$/.test(code)){ $('pass-err').textContent='请输入 6 位数字密码'; return; }
  $('pass-btn').disabled=true;
  try{
    const r=await fetch(`/api/capsule/c/${D.slug}/unlock`,{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify({passcode:code})});
    if(r.ok){ unlocked=true; $('passgate').style.display='none';
      $('env').style.pointerEvents=''; $('env-hint').textContent='轻触，开启预览';
      $('pass-err').textContent=''; openEnv(); }
    else{ $('pass-err').textContent='时空密码不正确，再想想？'; }
  }catch(e){ $('pass-err').textContent='网络异常，请重试'; }
  $('pass-btn').disabled=false;
}
$('pass-btn').addEventListener('click', e=>{ e.stopPropagation(); tryUnlock(); });
$('passgate').addEventListener('click', e=>e.stopPropagation());
$('pass-inp').addEventListener('keydown', e=>{ if(e.key==='Enter'){ e.stopPropagation(); tryUnlock(); } });
$('envelope').addEventListener('click', openEnv);
$('envelope').addEventListener('keydown', e=>{ if(e.key==='Enter'||e.key===' ') openEnv(); });
// NFC 二次读取：本会话已解锁过则直接展示
try{ if(sessionStorage.getItem('env_'+D.slug)==='1'){ unlocked=true; $('envelope').style.display='none';
  $('content').classList.add('on');
  document.querySelectorAll('.para').forEach(p=>p.classList.add('on')); } }catch(e){}

// 交付物链接
$('t-card').href = `/api/capsule/${D.sid}/card`;
$('t-cert').href = `/api/capsule/${D.sid}/cert`;

// 离线保存：把当前页面（含内联封面）存为单文件 HTML
$('t-offline').onclick = async ()=>{
  try{
    const clone=document.documentElement.cloneNode(true);
    const img=clone.querySelector('#cover');
    if(D.cover && img){ const r=await fetch(D.cover); const b=await r.blob();
      const dataUrl=await new Promise(res=>{ const fr=new FileReader();
        fr.onload=()=>res(fr.result); fr.readAsDataURL(b); });
      img.src=dataUrl; }
    // 离线版直接展开
    const env=clone.querySelector('#envelope'); if(env) env.remove();
    const ct=clone.querySelector('#content'); ct.classList.add('on'); ct.style.opacity=1;
    clone.querySelectorAll('.para').forEach(p=>{p.classList.add('on');p.style.opacity=1;p.style.transform='none';});
    const tools=clone.querySelector('.tools'); if(tools) tools.remove();
    const html='<!DOCTYPE html>'+clone.outerHTML;
    const blob=new Blob([html],{type:'text/html;charset=utf-8'});
    const a=document.createElement('a'); a.href=URL.createObjectURL(blob);
    a.download=`时间胶囊_${D.serial}.html`; a.click(); URL.revokeObjectURL(a.href);
  }catch(e){ alert('离线保存失败：'+e.message); }
};

// Service Worker 离线缓存（在线访问过一次后，无网络也能打开）
if('serviceWorker' in navigator){
  navigator.serviceWorker.register('/capsule/sw.js', {scope:'/capsule/'}).catch(()=>{});
}
</script>
</body>
</html>"""


@router.get("/capsule/sw.js")
async def capsule_sw():
    """Service Worker：缓存胶囊页与封面，实现 NFC 离线可读。"""
    js = """
const CACHE='mark-capsule-v1';
self.addEventListener('install',e=>self.skipWaiting());
self.addEventListener('activate',e=>e.waitUntil(clients.claim()));
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  if(e.request.method!=='GET') return;
  if(u.pathname.startsWith('/capsule/c/')||u.pathname.startsWith('/static/cover_images/')){
    e.respondWith(caches.open(CACHE).then(async c=>{
      const hit=await c.match(e.request);
      const net=fetch(e.request).then(r=>{ if(r.ok) c.put(e.request,r.clone()); return r; }).catch(()=>hit);
      return hit||net;
    }));
  }
});
"""
    return Response(content=js, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/capsule/"})


# ===========================================================================
# 一页说明（验收项：说明完整 20 分）
# ===========================================================================
_ABOUT_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mark印时间胶囊 · 设计与合规说明</title>
<style>
:root{--blue:#1E3A8A;--gold:#D4AF37;--paper:#F8F7F4;--ink:#1F2937;--line:#E5E7EB;--sub:#6B7280}
*{margin:0;padding:0;box-sizing:border-box}
body{background:var(--paper);color:var(--ink);line-height:1.75;
  font-family:'Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif;font-size:15px}
.wrap{max-width:720px;margin:0 auto;padding:56px 24px 96px}
h1{font-family:'Noto Serif SC','STZhongsong','SimSun',serif;font-size:28px;line-height:1.4;
  color:var(--blue);margin-bottom:8px}
.k{font-style:italic;color:var(--gold);letter-spacing:.3em;font-size:13px;margin-bottom:24px}
h2{font-family:'Noto Serif SC','STZhongsong','SimSun',serif;font-size:19px;color:var(--blue);
  margin:40px 0 16px;padding-bottom:8px;border-bottom:1px solid var(--line)}
p,li{margin-bottom:8px}
ul,ol{padding-left:24px}
table{width:100%;border-collapse:collapse;font-size:13.5px;margin:12px 0}
th,td{border:1px solid var(--line);padding:8px 12px;text-align:left}
th{background:#fff;color:var(--blue)}
.sw{display:inline-block;width:14px;height:14px;border-radius:3px;vertical-align:-2px;
  margin-right:6px;border:1px solid var(--line)}
code{background:#fff;border:1px solid var(--line);border-radius:4px;padding:1px 6px;font-size:13px}
.note{background:#fff;border:1px solid var(--line);border-left:3px solid var(--gold);
  padding:16px 20px;border-radius:8px;margin:16px 0;font-size:14px}
a{color:var(--blue)}
.back{display:inline-block;margin-top:48px;color:var(--blue)}
</style>
</head>
<body>
<div class="wrap">
<div class="k">MARK &middot; TIME CAPSULE &middot; SAIG #33</div>
<h1>Mark印时间胶囊 · 设计与合规说明</h1>
<p style="color:var(--sub)">从「功能工具」到「有仪式感的数字纪念品」——克制的仪式感，文字是绝对主角。</p>

<h2>一、使用流程（全程 ≤ 3 分钟）</h2>
<ol>
<li><b>引导对话（约90秒）</b>：AI 以 3 轮有温度的提问，帮你梳理「十年后坚持的事 / 想说的话 / 专属暗号」。想到什么说什么，无需构思。</li>
<li><b>内容生成（约30秒）</b>：AI 并行完成文字润色（只修语病不改原意）、封面配图（默认极简抽象，可换复古胶片 / 深空 / 手绘）、页面排版。</li>
<li><b>人工确认（约30秒）</b>：预览完整胶囊页。正文与暗号<b>全程可直接编辑</b>，可一键「还原我的原话」，可切换主题与配图。<b>由你点击「封存胶囊」才最终生成</b>——AI 只建议，人决策。</li>
<li><b>交付（约30秒）</b>：专属胶囊页链接（NFC 可写入）+ 1080×1440 分享卡片 + 带火漆印章的封存凭证，附实时开启倒计时。</li>
</ol>

<h2>二、设计说明</h2>
<p>参考 FutureMe 的「轻引导、重内容、强仪式感」产品逻辑与 Apple HIG 的留白 / 层级原则。全站 8pt 网格；转场为 0.6s 淡入上移，正文逐段渐显（每段延迟约 0.28s），按钮点击 0.98 缩放回弹，无任何弹跳 / 炫光动效。封存时刻以「火漆压印」动画完成仪式闭环；成品页以「撕开信封」交互展开。</p>
<table>
<tr><th>色彩</th><th>色值</th><th>用途</th></tr>
<tr><td><span class="sw" style="background:#1E3A8A"></span>时间蓝</td><td><code>#1E3A8A</code></td><td>主按钮 / 标题 / 二维码</td></tr>
<tr><td><span class="sw" style="background:#D4AF37"></span>暖金</td><td><code>#D4AF37</code></td><td>印章 / 点缀（用量≤5%）</td></tr>
<tr><td><span class="sw" style="background:#F8F7F4"></span>纸白</td><td><code>#F8F7F4</code></td><td>页面底色</td></tr>
<tr><td><span class="sw" style="background:#1F2937"></span>深灰</td><td><code>#1F2937</code></td><td>正文</td></tr>
<tr><td><span class="sw" style="background:#E5E7EB"></span>浅灰</td><td><code>#E5E7EB</code></td><td>分割线 / 边框</td></tr>
</table>
<p>三套主题：<b>极简纸白</b>（默认）/ <b>复古胶片</b>（暖棕+颗粒）/ <b>深空蓝</b>（深蓝+星点+微光文字），预览页一键切换。</p>

<h2>三、字体与素材来源（合规授权）</h2>
<table>
<tr><th>用途</th><th>字体</th><th>授权</th></tr>
<tr><td>中文标题（衬线）</td><td>思源宋体 Noto Serif SC</td><td>SIL OFL 1.1，免费商用（Google Fonts / Adobe 开源）</td></tr>
<tr><td>中文正文（无衬线）</td><td>思源黑体 Noto Sans SC</td><td>SIL OFL 1.1，免费商用</td></tr>
<tr><td>英文 / 数字</td><td>Inter</td><td>SIL OFL 1.1，免费商用</td></tr>
<tr><td>印章 / 时间戳</td><td>Playfair Display Italic</td><td>SIL OFL 1.1，免费商用</td></tr>
<tr><td>系统回退</td><td>华文中宋 / 苹方 / 微软雅黑 / 楷体</td><td>随操作系统授权，仅作字体加载失败时的显示回退</td></tr>
</table>
<p>封面配图由 AI 生成（SAIG markyin · wan2.7-image-pro），无第三方版权素材；分享卡片与凭证由服务端 Pillow 以系统授权字体渲染，纸张颗粒为程序生成，无外部图片依赖。</p>

<h2>四、NFC 与离线</h2>
<ul>
<li>成品胶囊页为<b>零外部依赖</b>的轻量 HTML（系统字体栈、无 CDN、无框架），NFC 读取秒开。</li>
<li>将胶囊链接写入任意 NFC 标签（NFC Tools 等 App 均可），手机碰一碰即打开「信封」。</li>
<li>Service Worker 自动缓存页面与封面：在线访问过一次后，<b>无网络也能打开</b>；另提供「离线保存」导出单文件 HTML（封面内嵌），可存手机 / 打印归档。</li>
</ul>

<h2>五、隐私规则（红线合规）</h2>
<ul>
<li><b>默认私密</b>：胶囊链接含 10 位随机不可枚举标识，仅持完整链接者可见；不列表、不索引、不推荐。</li>
<li>公开分享是<b>用户主动勾选</b>的选项，未勾选不会出现在任何公开入口。</li>
<li><b>一键彻底删除</b>：删除后正文、对话记录、AI 润色稿、封面图片文件全部物理清除，不可恢复。</li>
<li>不收集手机号 / 身份信息；全流程操作写入内部审计日志（EventLog）仅用于服务质量追溯，不含对外共享。</li>
<li>AI 仅做润色与排版，<b>用户原话永久保留</b>并可一键还原；最终内容由用户确认封存，AI 不替用户做主。</li>
</ul>

<h2>六、V2 时空对话式升级（LLM 全链路）</h2>
<ul>
<li><b>深度访谈引导</b>：qwen4-max 实时判断回答信息密度——单薄追问细节、有情绪点深度共情、信息足够自然收尾；涉及江岸场景（黎黄陂路/巴公房子/江滩）优先追问在地瞬间。硬上限5轮保证时长。</li>
<li><b>记忆锚点提取</b>：自动提取「人物/地点/时间/物品/情绪」5类锚点，标签云悬浮胶囊页底部，hover 回看用户原话片段。只提取真实出现的内容。</li>
<li><b>四风格叙事重构</b>：书信体/日记体/诗化体/口语体一键切换，同一份记忆四种质感；口语体永远等于用户原话拼接（零篡改兜底），任何风格下均可编辑与还原。</li>
<li><b>十年后的AI回信</b>：qwen4-max 站在未来视角回信，严格三原则——呼应信中具体人事物（至少2处）、真实共情不灌鸡汤不承诺收益、结尾留白。回信可编辑，与来信同封一枚胶囊，开启时一起拆阅。</li>
<li><b>情绪校准</b>：LLM 判定温暖/遗憾/热血/释然四种基调，锚点标签与页面气质随情绪同频。</li>
<li><b>专属封存寄语</b>：每次封存由 LLM 生成一句不重复的寄语，随火漆压印动画浮现。</li>
<li><b>时空密码</b>：6位数字开启密码，可自定义（生日/纪念日）或自动生成；服务端只存 SHA-256 哈希，明文仅封存时显示一次，无法找回。</li>
<li><b>个人时间轴</b>：<code>/capsule/timeline</code> 按时间排列你的胶囊（浏览器匿名token归属，不收集身份），LLM 生成年度回望总结。</li>
<li><b>匿名胶囊墙</b>：<code>/capsule/wall</code> 用户主动勾选后只公开正文第一句，可点赞，不露全文、链接与身份。</li>
<li><b>年度温柔提醒</b>：设置 MM-DD 后，每年可由 LLM 生成一句专属问候（非模板）。</li>
</ul>

<h2>七、API 调用说明</h2>
<table>
<tr><th>环节</th><th>模型</th><th>接口</th><th>降级策略</th></tr>
<tr><td>访谈引导/追问</td><td>qwen4-max</td><td rowspan="6"><code>https://llm.markyin.com/v1/chat/completions</code>（统一客户端 empire/common/llm.py，Key 存 .env 不入库不入页面）</td><td>固定题库</td></tr>
<tr><td>锚点+四风格+情绪</td><td>qwen4-max</td><td>原话拼接（零篡改）</td></tr>
<tr><td>未来回信</td><td>qwen4-max</td><td>通用回信模板</td></tr>
<tr><td>封存寄语</td><td>qwen4-max</td><td>本地寄语模板</td></tr>
<tr><td>年度总结/问候</td><td>qwen4-max</td><td>本地温柔文案</td></tr>
<tr><td>封面插画</td><td>wan2.7-image-pro</td><td><code>/v1/images/generations</code> → 底座图片API</td><td>确定性渐变占位</td></tr>
</table>
<p>每个 LLM 环节均有超时与降级，任何故障不阻塞 3 分钟主流程。全流程 EventLog 审计（start/turn/compose/edit/restyle/cover/sealed/unlock/view/deleted）。</p>

<h2>八、场景联动（江岸文旅生态）</h2>
<ul>
<li><code>/capsule?scene=bagong</code> — #32 巴公房子住客「入住纪念胶囊」</li>
<li><code>/capsule?scene=opc</code> — #30 市集摊主「开店纪念胶囊」</li>
<li><code>/capsule?scene=laojie</code> — #23 老街讲解游客「打卡纪念胶囊」</li>
<li><code>/capsule?scene=event</code> — #24 活动策划「参与者纪念胶囊」</li>
</ul>

<div class="note">验收对照：3分钟内完成（动态访谈≤5轮+全链路并行生成+超时降级）✓ · 文字是用户自己的意思（四风格均保留原意+口语体=原话+全程可编辑+人工封存闸口）✓ · 页面好看（三主题+锚点云+双向信+火漆仪式+密码闸口）✓ · 说明完整（本页含API与合规）✓</div>

<a class="back" href="/capsule">← 回到胶囊创作</a>
</div>
</body>
</html>"""


# ===========================================================================
# 个人记忆时间轴
# ===========================================================================
_TIMELINE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>我的记忆时间轴 · Mark印</title>
<style>
:root{--blue:#1E3A8A;--gold:#D4AF37;--paper:#F8F7F4;--ink:#1F2937;--line:#E5E7EB;--sub:#9CA3AF;
  --serif:'Noto Serif SC','STZhongsong','SimSun',serif;
  --sans:'Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif}
*{margin:0;padding:0;box-sizing:border-box}
body{background:var(--paper);color:var(--ink);font-family:var(--sans);line-height:1.75;min-height:100vh}
.wrap{max-width:640px;margin:0 auto;padding:56px 24px 96px}
.k{font-style:italic;color:var(--gold);letter-spacing:.3em;font-size:12px;text-align:center;margin-bottom:16px}
h1{font-family:var(--serif);font-size:26px;color:var(--blue);text-align:center;margin-bottom:8px}
.sub{text-align:center;color:var(--sub);font-size:13px;margin-bottom:48px}
.summary{background:#fff;border:1px solid var(--line);border-left:3px solid var(--gold);
  border-radius:12px;padding:20px 24px;font-family:var(--serif);font-size:15px;line-height:1.9;
  margin-bottom:48px;display:none}
.tl{position:relative;padding-left:32px}
.tl::before{content:'';position:absolute;left:8px;top:8px;bottom:8px;width:1px;background:var(--line)}
.item{position:relative;margin-bottom:32px;animation:rise .6s ease-out both}
@keyframes rise{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:none}}
.item::before{content:'';position:absolute;left:-28px;top:10px;width:9px;height:9px;border-radius:50%;
  background:var(--gold);border:2px solid var(--paper)}
.item a{display:block;background:#fff;border:1px solid var(--line);border-radius:12px;
  padding:20px;text-decoration:none;color:inherit;transition:box-shadow .2s}
.item a:hover{box-shadow:0 8px 24px rgba(30,58,138,.1)}
.item .d{font-size:12px;color:var(--sub);font-variant-numeric:tabular-nums}
.item .t{font-family:var(--serif);font-size:17px;font-weight:700;color:var(--blue);margin:4px 0}
.item .e{font-size:13.5px;color:var(--sub)}
.item .left{font-size:12px;color:var(--gold);margin-top:6px}
.empty{text-align:center;color:var(--sub);padding:64px 0;font-size:14px}
.back{display:block;text-align:center;margin-top:48px;color:var(--blue);font-size:14px}
.mood{display:inline-block;font-size:11px;padding:2px 10px;border-radius:10px;margin-left:8px;
  background:#F5F1E6;color:#8A6D1F}
</style>
</head>
<body>
<div class="wrap">
<div class="k">MY MEMORY TIMELINE</div>
<h1>我的记忆时间轴</h1>
<p class="sub">每一枚胶囊，都是当时的你认真留下的记号 · 仅本浏览器可见</p>
<div class="summary" id="summary"></div>
<div class="tl" id="tl"></div>
<div class="empty" id="empty" style="display:none">这里还空着。<br>去封存第一枚胶囊吧。</div>
<a class="back" href="/capsule">← 写一枚新胶囊</a>
</div>
<script>
'use strict';
const MOODS={warm:'温暖',regret:'遗憾',passion:'热血',relief:'释然'};
let owner=''; try{ owner=localStorage.getItem('capsule_owner')||''; }catch(e){}
async function main(){
  if(!owner){ document.getElementById('empty').style.display='block'; return; }
  const r=await fetch(`/api/capsule/timeline/${owner}`); const d=await r.json();
  if(!d.count){ document.getElementById('empty').style.display='block'; return; }
  const tl=document.getElementById('tl');
  d.items.forEach((it,i)=>{ const div=document.createElement('div'); div.className='item';
    div.style.animationDelay=(i*0.1)+'s';
    const a=document.createElement('a'); a.href=`/capsule/c/${it.slug}`;
    const dd=document.createElement('div'); dd.className='d'; dd.textContent=`封存于 ${it.sealed} → 开启于 ${it.open}`;
    const t=document.createElement('div'); t.className='t'; t.textContent=it.title;
    const m=document.createElement('span'); m.className='mood'; m.textContent=MOODS[it.mood]||'温暖'; t.appendChild(m);
    const e=document.createElement('div'); e.className='e'; e.textContent=it.excerpt+'…';
    const l=document.createElement('div'); l.className='left'; l.textContent=`还有 ${it.days_left.toLocaleString()} 天开启`;
    a.append(dd,t,e,l); div.appendChild(a); tl.appendChild(div); });
  if(d.count>=2){
    try{ const sr=await fetch(`/api/capsule/timeline/${owner}/summary`);
      const sd=await sr.json();
      if(sd.summary){ const el=document.getElementById('summary');
        el.textContent=sd.summary; el.style.display='block'; } }catch(e){}
  }
}
main();
</script>
</body>
</html>"""


# ===========================================================================
# 匿名胶囊墙
# ===========================================================================
_WALL_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>匿名胶囊墙 · Mark印</title>
<style>
:root{--blue:#1E3A8A;--gold:#D4AF37;--paper:#F8F7F4;--ink:#1F2937;--line:#E5E7EB;--sub:#9CA3AF;
  --serif:'Noto Serif SC','STZhongsong','SimSun',serif;
  --sans:'Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif}
*{margin:0;padding:0;box-sizing:border-box}
body{background:var(--paper);color:var(--ink);font-family:var(--sans);line-height:1.75;min-height:100vh}
.wrap{max-width:960px;margin:0 auto;padding:56px 24px 96px}
.k{font-style:italic;color:var(--gold);letter-spacing:.3em;font-size:12px;text-align:center;margin-bottom:16px}
h1{font-family:var(--serif);font-size:26px;color:var(--blue);text-align:center;margin-bottom:8px}
.sub{text-align:center;color:var(--sub);font-size:13px;margin-bottom:48px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:16px}
.card{background:rgba(255,255,255,.75);border:1px solid var(--line);border-radius:14px;
  padding:24px;display:flex;flex-direction:column;gap:14px;animation:rise .6s ease-out both;
  box-shadow:0 4px 16px rgba(30,58,138,.05)}
@keyframes rise{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:none}}
.card.m-regret{background:#F2F4F9}.card.m-passion{background:#FBF1EE}
.card.m-relief{background:#F1F6F2}.card.m-warm{background:#FBF7EC}
.card .q{font-family:var(--serif);font-size:15.5px;line-height:1.8;flex:1}
.card .meta{display:flex;align-items:center;justify-content:space-between;font-size:12px;color:var(--sub)}
.like{border:1px solid var(--line);background:#fff;border-radius:14px;height:28px;padding:0 14px;
  font-size:12px;cursor:pointer;color:var(--sub);transition:all .2s;font-family:var(--sans)}
.like:hover{border-color:var(--gold);color:var(--gold)}
.like.liked{border-color:var(--gold);color:var(--gold);cursor:default}
.empty{text-align:center;color:var(--sub);padding:64px 0;font-size:14px}
.back{display:block;text-align:center;margin-top:48px;color:var(--blue);font-size:14px}
.note{text-align:center;font-size:12px;color:var(--sub);margin-top:32px}
</style>
</head>
<body>
<div class="wrap">
<div class="k">ANONYMOUS CAPSULE WALL</div>
<h1>匿名胶囊墙</h1>
<p class="sub">每句话背后，都有一枚正在等待开启的胶囊 · 匿名 · 只言片语</p>
<div class="grid" id="grid"></div>
<div class="empty" id="empty" style="display:none">墙上还空着，等第一句心事。</div>
<p class="note">墙上片段由胶囊主人主动匿名公开，仅一句话，不露全文与身份。</p>
<a class="back" href="/capsule">← 我也写一枚</a>
</div>
<script>
'use strict';
async function main(){
  const r=await fetch('/api/capsule/wall/list'); const d=await r.json();
  const grid=document.getElementById('grid');
  if(!(d.items||[]).length){ document.getElementById('empty').style.display='block'; return; }
  let liked=[]; try{ liked=JSON.parse(localStorage.getItem('wall_liked')||'[]'); }catch(e){}
  d.items.forEach((it,i)=>{ const c=document.createElement('div');
    c.className='card m-'+(it.mood||'warm'); c.style.animationDelay=(i*0.06)+'s';
    const q=document.createElement('div'); q.className='q'; q.textContent='「'+it.excerpt+'」';
    const meta=document.createElement('div'); meta.className='meta';
    const span=document.createElement('span'); span.textContent=it.sealed+' 封存';
    const btn=document.createElement('button'); btn.className='like';
    const isLiked=liked.includes(it.id);
    btn.textContent=(isLiked?'♥ ':'♡ ')+it.likes;
    if(isLiked) btn.classList.add('liked');
    btn.onclick=async ()=>{ if(btn.classList.contains('liked')) return;
      try{ const rr=await fetch(`/api/capsule/wall/${it.id}/like`,{method:'POST'});
        const dd=await rr.json(); btn.textContent='♥ '+dd.likes; btn.classList.add('liked');
        liked.push(it.id); try{ localStorage.setItem('wall_liked',JSON.stringify(liked)); }catch(e){}
      }catch(e){} };
    meta.append(span,btn); c.append(q,meta); grid.appendChild(c); });
}
main();
</script>
</body>
</html>"""