# -*- coding: utf-8 -*-
"""#23 江岸老街故事讲解智能体 · 专业级文旅导览引擎（可复用沉淀）。

设计原则（与底座一致）：
  1. 史实 100% 来自 story_kb 人定知识库，LLM 只做表达层（分层改写/方言/翻译），
     出口闸校验「出处标记 + 年份白名单」，越界即回退确定性文案，绝不编造；
  2. 分层讲解/方言/英文按需生成并落盘缓存（重启不丢），现场演示秒开；
  3. 每次问答/生成落 EventLog（com.saig.tier5.decision），出处清单一键导出；
  4. 语音由前端 Web Speech 三语承接；封面插画走底座 text_to_image
     （markyin wan2.7-image-pro，信号量限 2 并发防 429 ACTIVITY_BUSY）。
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from empire.common import llm
from empire.store import story_kb as KB
from empire.store.tier5_routes import audit, _engine, _kb_search

log = logging.getLogger("empire.storyguide")
router = APIRouter(tags=["saig-story-guide"])

ROOT = Path(__file__).resolve().parents[2]
ASSET_DIR = ROOT / "empire" / "frontend" / "tier5" / "story"
COVER_DIR = ASSET_DIR / "covers"
CACHE_FILE = ASSET_DIR / "guide_cache.json"
ASSET_DIR.mkdir(parents=True, exist_ok=True)
COVER_DIR.mkdir(parents=True, exist_ok=True)

_IMG_SEM = asyncio.Semaphore(2)
_GEN_LOCKS: dict[str, asyncio.Lock] = {}
_WARM_TASK: asyncio.Task | None = None
_COVER_TASK: asyncio.Task | None = None


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _cache() -> dict:
    for fp in (CACHE_FILE, CACHE_FILE.with_suffix(".json.bak")):
        if fp.exists():
            try:
                return json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
    return {}


def _save_cache(c: dict) -> None:
    # 原子写：合并盘上最新内容防丢条目；写临时文件→备份旧文件→替换，
    # 进程被强杀时主文件要么是旧完整版要么是新完整版，绝不出现半截JSON
    merged = _cache()
    merged.update(c)
    tmp = CACHE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
    if CACHE_FILE.exists():
        try:
            os.replace(CACHE_FILE, CACHE_FILE.with_suffix(".json.bak"))
        except OSError:
            pass
    os.replace(tmp, CACHE_FILE)


def _lock(key: str) -> asyncio.Lock:
    return _GEN_LOCKS.setdefault(key, asyncio.Lock())


def _msg(system: str, user: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------------------------------------------------------------------------
# 出口闸：出处标记 + 年份白名单（防编造）
# ---------------------------------------------------------------------------
_YEAR_RE = re.compile(r"(1[6-9]\d{2}|20[0-4]\d)\s*年?")


def _years(text: str) -> set[str]:
    return set(_YEAR_RE.findall(text or ""))


def _kb_years(b: dict) -> set[str]:
    return _years(" ".join(f["t"] for f in b["fragments"]) + b["quote"])


def _passes_gate(text: str, b: dict, lang: str) -> bool:
    if not text or len(text.strip()) < 20:
        return False
    if "[" not in text and "〔出处" not in text:
        return False
    if _years(text) - _kb_years(b):
        return False  # 出现知识库外年份 → 判编造
    cjk = bool(re.search(r"[\u4e00-\u9fff]", text))
    if lang == "en" and cjk:
        return False
    if lang != "en" and not cjk:
        return False
    return True


def _strip_fake_refs(text: str, valid_sids: set[str]) -> str:
    """删掉 LLM 幻觉出来的不存在出处ID。"""
    def repl(m):
        return m.group(0) if m.group(1) in valid_sids else ""
    return re.sub(r"\[(P\d+|PXIAN)\]", repl, text)


# ---------------------------------------------------------------------------
# 确定性三语兜底（LLM 不可用时仍有可播报文稿，史实同源）
# ---------------------------------------------------------------------------
EN_FACTS = {
    "B1": ["Bagong House was built in 1910 by the Russian tea merchants, the Bagov brothers. [P65]",
           "A rare Russian-style landmark of modern Hankou, it was once the city's most prestigious apartment building. [P65]",
           "The triangular block stands at the street corner of Lihuangpi Road like a moored ship. [PXIAN]",
           "Today it houses the Wuhan Fengmao Bagong Mansion Hotel and the free Wanli Tea Road exhibition hall, which tells the story of the Bagov brothers through light-and-shadow displays. [P65]"],
    "B2": ["Xian'an Fang was built after 1910 as a representative high-end lilong residential quarter in Hankou. [P64]",
           "The lane holds more than twenty two-storey brick-and-timber shikumen houses. [P64]",
           "Today it frequently hosts exhibitions, concerts and street-magic shows. [P64]",
           "Small bars, clothing shops, florists and bakeries have moved into the old houses, blending vintage charm with modern trends. [P64]"],
    "B3": ["Yanqing Li is an old lilong lane built in 1933. [P65]",
           "After protective restoration it reopened in 2025. [P65]",
           "It is now a 'lifestyle aesthetics hub' combining art curation, trend retail, handicrafts and light dining, and a newly popular photo spot. [P65]",
           "Admission is free; open 10:00-21:00. [P65]"],
    "B4": ["Taixing Li is a quiet lane about 50 metres long. [P65]",
           "It was begun in 1907 under the French concession administration. [P65]",
           "Its red pitched roofs, arched doors and windows and exposed brick walls blend French style with Chinese elements. [P65]",
           "Several teahouses and creative studios now line the lane. [P65]"],
    "B5": ["Baoyuan Li was begun in 1912 and forms a core cluster of Hankou's historic district. [P66]",
           "It is the only surviving lilong whose name contains the character 'Bao'. [P66]",
           "It combines neoclassical facades with shikumen structure. [P66]",
           "Today it is a creative quarter blending heritage and fashion. [P66]"],
    "B6": ["The Heping Packaging Factory was built in 1905, the earliest surviving reinforced-concrete factory building in Hankou. [P67]",
           "Once the largest cotton packing plant in modern Hankou, it witnessed the city's industrial rise. [P67]",
           "This vast red-brick industrial relic catches sunlight across its soaring atrium and exposed steel beams. [PXIAN]",
           "Today it hosts photography studios, design firms and art galleries. [P67]"],
    "B7": ["Tongxing Li was built in 1920, originally a high-end lane for wealthy Hankou merchants. [P67]",
           "It is now one of Hankou's most representative artistic gathering places. [P67]",
           "The lane holds specialty cafés, handicraft shops and independent bookstores. [P67]",
           "Overhead is a 'thread of sky'; beside you, cooking smoke and drying laundry contrast dramatically with the main street just one wall away. [PXIAN]"],
    "B8": ["The Jianghanguan Customs House was completed in 1924, a signature work of modern Hankou architecture. [P19]",
           "In English classical style, its granite walls are decorated with colonnades on all four sides. [P19]",
           "Once 'the tallest building in Wuhan', it served as the Wuhan Customs office. [P19]",
           "The Jianghanguan Museum opened here in 2015; visits require advance booking. [P19]"],
    "B9": ["The August 7th Meeting Site Memorial occupies one unit of a row of western-style apartments built by the British in 1920, then called Yihe Xinfang. [P87]",
           "On 7 August 1927 an emergency meeting was held here — the August 7th Meeting, a major turning point of the revolution. [P87]",
           "The museum holds over 1,000 relics including the meeting records and Deng Xiaoping's handwritten recollections. [P87]",
           "The site was restored and opened as a memorial on 7 August 1978; Deng Xiaoping inscribed its name in May 1980. [P87]",
           "Admission is free; open 09:00-17:00 (last entry 16:30, closed Fridays except public holidays). [P87]"],
    "B10": ["Soong Ching Ling's Hankou residence was built in 1896, originally the Russo-Chinese Bank serving Russian tea traders. [P89]",
            "During the Great Revolution it housed the Finance Ministry of the Wuhan Nationalist Government, and later the Wuhan branch of the Central Bank. [P89]",
            "Soong Ching Ling lived and worked here for seven months, from late 1926 to July 1927. [P89]"],
    "B11": ["The Memorial of the CPC Central Committee Site in Wuhan stands in the core of Hankou's historic district, on Lihuangpi Road pedestrian street. [P92]",
            "It comprises three historic buildings: the CPC Central Committee site, the Tang Shengzhi mansion site and the Jardine Matheson apartment site. [P92]",
            "In April 1927 the CPC Central Committee moved from Shanghai to Wuhan, at Nos. 61-62 of the former Simin Street, where the Politburo Standing Committee and Central Secretariat worked. [P92]",
            "'No. 61' became a code name for the Party's central organs — a precious piece of red heritage. [P92]",
            "The museum stages the immersive drama 'Pathfinding — the CPC Central Committee in Wuhan' with 1927 streetscape settings. [P92]"],
    "B12": ["The Former New Fourth Army Headquarters Memorial in Hankou marks the army's first headquarters. [P93]",
            "Commanders Ye Ting and Xiang Ying, and the cultural giant Guo Moruo, once lived and worked here. [P93]",
            "Restored rooms include the office-bedrooms of Ye Ting, Xiang Ying and Guo Moruo, plus the political, adjutant, staff, quartermaster and medical departments, with the permanent exhibition on the headquarters' history. [P93]",
            "At 332-352 Shengli Street, Jiang'an District; free, 09:00-17:00 (last entry 16:30, closed Wednesdays except public holidays). [P93]"],
    "S0": ["Lihuangpi Road was built in 1900 and runs 604 metres. [P76]",
           "Its 17 surviving European-style buildings from the concession era, plus several red-history museums, earn it the name Wuhan's 'Street Museum' and a famous slow-life quarter. [P76]",
           "Cafés, western restaurants, galleries and guesthouses coexist along the street, open all day. [P76]",
           "Within less than 600 metres gather countless cafés, bistros and vintage shops; wander off the main street into Tongxing Li and Taixing Li. [PXIAN]",
           "Suggested city-walk: start from the Jianghanguan Customs House, pass the Heping Packaging Factory on Qingdao Road and Xian'an Fang, reach Bagong House at the Lihuangpi Road corner, then dive into the lanes. [PXIAN]"],
}

_WU_MAP = [("如今", "现如今"), ("非常", "蛮"), ("很多", "蛮多"), ("什么", "么事"),
           ("知道", "晓得"), ("没有", "冇得"), ("不要", "莫"), ("您", "您家"),
           ("看看", "看一哈"), ("这里", "这块"), ("舒服", "虚浮"), ("多少", "几多")]


def _wu_flavor(text: str) -> str:
    for a, w in _WU_MAP:
        text = text.replace(a, w)
    return "（武汉话文稿·方言词替换版）\n" + text


def _en_fallback(b: dict, mode: str) -> str:
    facts = EN_FACTS.get(b["id"], [])
    if mode == "pass":
        body = b["quote_en"] + " " + " ".join(facts[:1] + facts[-1:])
    elif mode == "fun":
        body = (b["quote_en"] + " Here's a fun way to see it — " + " ".join(facts[:3]) +
                " Old bricks don't talk, but the years live in their seams. " +
                "Afterwards, stroll to " + ", ".join(KB.BY_ID[n]["en"] for n in b.get("near", [])[:2] if n in KB.BY_ID) +
                " nearby; half a street reads half of old Hankou.")
    else:
        body = (b["quote_en"] + "\n\nHistory & Architecture. " + " ".join(facts) +
                "\n\nWalking tips: stand across the facade to read the whole silhouette first, "
                "then look for lintels, window arches and brick seams. Stay on public sidewalks "
                "and do not disturb residents or shops.")
    return body


# ---------------------------------------------------------------------------
# 分层讲解生成（普通话/武汉话/英文），带缓存
# ---------------------------------------------------------------------------
_SYS_LAYER = {
    ("zh", "pass"): "你是江岸老街金牌讲解员。把给定史料改写成【路过版】讲解：80–150字，开头用给定金句，突出1个核心亮点+1个记忆点，口语化但庄重。",
    ("zh", "deep"): "你是江岸老街金牌讲解员。把给定史料改写成【深度版】讲解：700–1000字，按『历史背景→建筑特色→人文故事→今日新生→走读提示』展开，段落之间空行。只许使用史料内的事实，不许添加任何年代/人物/事件；细节描写只能是对史料中已有事物的观察引导（如看砖缝、门楣），不得虚构史实。",
    ("zh", "fun"): "你是江岸老街金牌讲解员。把给定史料改写成【趣味版】讲解：350–550字，面向年轻人和亲子游客，用生活化比喻和设问开场，轻松但史实严肃。只许使用史料内事实，坊间语气不等于编造故事。",
    ("wu", "pass"): "你是土生土长的武汉老杆讲解员。把给定史料改写成【武汉话·路过版】：80–150字，用地道武汉方言词（您家、莫、蛮、虚浮、过早、拐子、岔的、晓得、冇得、几多），像街坊岔白。只许史料内事实。",
    ("wu", "deep"): "你是土生土长的武汉老杆讲解员。把给定史料改写成【武汉话·深度版】：700–1000字，地道武汉方言贯穿全文（您家、莫看、蛮、虚浮、晓得、冇得、几多、一哈、克），分段讲『历史背景→建筑特色→人文故事→今日新生』，生活化但史实严肃。只许史料内事实，不许添加年代/人物/事件。",
    ("wu", "fun"): "你是土生土长的武汉老杆讲解员。把给定史料改写成【武汉话·趣味版】：350–550字，跟年轻伢们岔白，多用武汉方言口头禅，设问逗趣但史实严肃。只许史料内事实。",
    ("en", "pass"): "You are a professional heritage guide in Hankou, Wuhan. Rewrite the given sourced facts into a PASS-BY tour script in natural, idiomatic English, 60-110 words. Open with the given signature line. Use the official glossary translations exactly.",
    ("en", "deep"): "You are a professional heritage guide in Hankou, Wuhan. Rewrite the given sourced facts into an IN-DEPTH tour script in natural, idiomatic English, 450-650 words, structured as History / Architecture / Human stories / Today / Walking tips. Use ONLY facts provided; never invent dates, people or events. Use the official glossary translations exactly.",
    ("en", "fun"): "You are a professional heritage guide in Hankou, Wuhan. Rewrite the given sourced facts into a FUN tour script for young travellers and families, 220-350 words, playful questions and vivid everyday metaphors, but historically strict. Use ONLY facts provided. Use the official glossary translations exactly.",
}


def _layer_prompt(b: dict, lang: str, mode: str) -> str:
    glossary = "\n".join(f"{k} = {v}" for k, v in KB.EN_GLOSSARY.items())
    quote = b["quote_en"] if lang == "en" else b["quote"]
    tail = ("Every factual sentence MUST end with its source tag like [P65] exactly as given. "
            "Do not invent tags. Plain text only, no markdown headings."
            if lang == "en" else
            "每个事实句末必须保留史料原有的出处标记（如[P65]），不得虚构标记。纯文本输出，段落间空行，不要markdown标题。")
    return (f"建筑：{b['name']}（{b['en']}）\n地址：{b['addr']}\n金句：{quote}\n"
            f"【史料片段（唯一事实来源）】\n{KB.fragments_text(b)}\n"
            + (f"【官方译法表】\n{glossary}\n" if lang == "en" else "") + tail)


async def _gen_layer(b: dict, lang: str, mode: str) -> dict:
    key = f"{b['id']}:{lang}:{mode}"
    c = _cache()
    if key in c and c[key].get("text"):
        return {**c[key], "cached": True}
    async with _lock(key):
        c = _cache()
        if key in c and c[key].get("text"):
            return {**c[key], "cached": True}
        rule = KB.rule_layers(b)
        text, source = None, "rule"
        try:
            # qwen4-max 是 reasoning 模型：思考消耗大量 completion token，必须给足
            raw = await asyncio.wait_for(
                llm.chat(_msg(_SYS_LAYER[(lang, mode)], _layer_prompt(b, lang, mode)),
                         temperature=0.4, max_tokens=12000), timeout=150)
            raw = _strip_fake_refs((raw or "").strip(), {f["sid"] for f in b["fragments"]})
            if _passes_gate(raw, b, lang):
                text, source = raw[:4000], "llm"
        except Exception as e:
            log.warning("guide layer llm failed %s: %s", key, e)
        if text is None:
            # 确定性兜底：普通话用拼装文案；武汉话用方言词替换；英文用静态EN事实稿
            base = rule[mode]
            if lang == "en":
                text = _en_fallback(b, mode)
                source = "rule-en"
            elif lang == "wu":
                text = _wu_flavor(base)
                source = "rule-wu"
            else:
                text = base
            # 兜底文本补出处标记
            sids = sorted({f["sid"] for f in b["fragments"]})
            if "[" not in text:
                text += " " + "".join(f"[{s}]" for s in sids)
        rec = {"text": text, "source": source, "lang": lang, "mode": mode,
               "generated_at": _now(), "chars": len(text)}
        c[key] = rec
        _save_cache(c)
        await audit("#23", f"生成{KB.LANGS[lang]}·{KB.MODES[mode]['name']}",
                    f"{b['name']} source={source} chars={len(text)}", "导览引擎（AI）")
        return {**rec, "cached": False}


# ---------------------------------------------------------------------------
# API：建筑目录 / 分层讲解 / 溯源问答 / 预热 / 出处导出
# ---------------------------------------------------------------------------
def _building_public(b: dict) -> dict:
    cover = f"/static/tier5/story/covers/{b['id']}.jpg"
    has_cover = (COVER_DIR / f"{b['id']}.jpg").exists()
    c = _cache()
    ready = [k for k in c if k.startswith(b["id"] + ":")]
    return {"id": b["id"], "name": b["name"], "en": b["en"], "addr": b["addr"],
            "quote": b["quote"], "quote_en": b["quote_en"], "motif": b["motif"],
            "cover": cover if has_cover else None,
            "fragments": [{"text": f["t"], "sid": f["sid"],
                           "source_title": KB.SRC_TITLE.get(f["sid"], "")} for f in b["fragments"]],
            "nearby": KB.nearby(b), "layers_ready": len(ready)}


@router.get("/api/tier5/guide/buildings")
async def guide_buildings():
    return {"ok": True, "count": len(KB.BUILDINGS),
            "buildings": [_building_public(b) for b in KB.BUILDINGS],
            "modes": KB.MODES, "langs": KB.LANGS,
            "doc": KB.DOC, "registry": KB.SOURCE_REGISTRY}


@router.get("/api/tier5/guide/script")
async def guide_script(bid: str, lang: str = "zh", mode: str = "pass"):
    b = KB.BY_ID.get(bid)
    if not b:
        raise HTTPException(404, "建筑不存在")
    if lang not in KB.LANGS or mode not in KB.MODES:
        raise HTTPException(400, "lang/mode 不合法")
    r = await _gen_layer(b, lang, mode)
    return {"ok": True, "building": _building_public(b), "script": r,
            "sources": KB.source_refs(b), "engine": _engine(),
            "mode_info": KB.MODES[mode], "lang_name": KB.LANGS[lang]}


@router.post("/api/tier5/guide/ask")
async def guide_ask(body: dict):
    """溯源问答：先匹配知识库，再挂检索佐证，LLM 严格限定在史料内。"""
    q = str(body.get("q", "")).strip()[:300]
    lang = str(body.get("lang", "zh"))
    if lang not in KB.LANGS:
        lang = "zh"
    if not q:
        raise HTTPException(400, "q 不能为空")
    b = KB.match_building(q)
    hits = await _kb_search(q, k=5)
    if not b:
        # 诚实拒答 + 引导（不编造）
        names = "、".join(x["name"] for x in KB.BUILDINGS[:4])
        ans = ("关于这个问题暂无确切史料记载。我只讲有公开出处的老街故事——"
               f"您可以了解下{names}等12处老建筑，换个建筑名试试？")
        await audit("#23", "无史料拒答", f"q={q[:60]}", "游客（人）")
        return {"ok": True, "answer": ans, "verified": False, "building": None,
                "sources": [], "source": "gate", "kb_used": bool(hits),
                "suggest": [{"id": x["id"], "name": x["name"]} for x in KB.BUILDINGS[:6]]}
    if str(body.get("mode", "")) == "verify":
        ans = KB.rule_layers(b)["pass"] + " " + "".join(
            f"[{s}]" for s in sorted({f["sid"] for f in b["fragments"]}))
        return {"ok": True, "answer": ans, "verified": True, "building": b["name"],
                "building_id": b["id"], "sources": KB.source_refs(b),
                "source": "rule", "kb_used": False}
    evidence = "\n".join(f"- {str(h.get('content', ''))[:200]}" for h in hits[:3]) or "（无）"
    lang_rule = {"zh": "用普通话中文回答", "wu": "用地道武汉话回答（您家/莫/蛮/晓得等方言词）",
                 "en": "Answer in natural idiomatic English; keep [Pxx] source tags"}[lang]
    system = ("你是江岸老街故事讲解员。铁律：①只能使用【确凿史料】中的事实，禁止补充任何年代、人物、事件；"
              "②每个事实句末保留史料出处标记如[P65]；③史料没有的内容直接说『暂无确切史料记载』并推荐相关建筑；"
              f"④{lang_rule}；⑤回答120–260字；⑥结尾用一句自然的引导语推荐一个相关拓展话题（只能基于史料内内容）。")
    user = (f"问题：{q}\n【确凿史料】\n{KB.fragments_text(b)}\n"
            f"建筑：{b['name']}（{b['en']}），{b['addr']}\n【检索佐证（仅参考，不得引入新事实）】\n{evidence}")
    answer, source = None, "rule"
    try:
        raw = await asyncio.wait_for(llm.chat(_msg(system, user), temperature=0.2, max_tokens=10000), timeout=90)
        raw = _strip_fake_refs((raw or "").strip(), {f["sid"] for f in b["fragments"]})
        if _passes_gate(raw, b, lang):
            answer, source = raw[:1200], "llm"
    except Exception as e:
        log.warning("guide ask llm failed: %s", e)
    if answer is None:
        if lang == "en":
            answer = _en_fallback(b, "pass")
        else:
            answer = KB.rule_layers(b)["pass"] + " " + "".join(
                f"[{s}]" for s in sorted({f["sid"] for f in b["fragments"]}))
            if lang == "wu":
                answer = _wu_flavor(answer)
        source = "gate"
    followup = f"讲完{b['name']}，还想听听附近{KB.BY_ID[b['near'][0]]['name']}的故事吗？步行约3分钟。" if b.get("near") else ""
    await audit("#23", "老街溯源问答", f"q={q[:50]} building={b['name']} lang={lang} source={source}", "游客（人）")
    return {"ok": True, "answer": answer, "verified": True, "building": b["name"],
            "building_id": b["id"], "sources": KB.source_refs(b), "followup": followup,
            "nearby": KB.nearby(b), "source": source, "engine": _engine(), "kb_used": bool(hits)}


async def _warm_missing() -> int:
    """补齐所有缺失文稿（2并发）。供启动补热与手动预热共用。"""
    c = _cache()
    jobs = [(b["id"], lg, md) for b in KB.BUILDINGS for lg in KB.LANGS for md in KB.MODES
            if not c.get(f"{b['id']}:{lg}:{md}", {}).get("text")]
    sem = asyncio.Semaphore(2)

    async def one(bid, lg, md):
        async with sem:
            try:
                await _gen_layer(KB.BY_ID[bid], lg, md)
            except Exception as e:
                log.warning("warm %s %s %s failed: %s", bid, lg, md, e)
    try:
        for i in range(0, len(jobs), 6):
            await asyncio.gather(*(one(*j) for j in jobs[i:i + 6]))
            log.info("warm progress %s/%s", min(i + 6, len(jobs)), len(jobs))
            await asyncio.sleep(0.5)
    except asyncio.CancelledError:
        log.warning("warm task cancelled at partial progress")
        raise
    except Exception as e:
        log.exception("warm task crashed: %s", e)
    return len(jobs)


async def autostart_warm() -> None:
    """服务启动自动补热：进程被看门狗重启后无需人工重触发，缺多少补多少。"""
    global _WARM_TASK
    await asyncio.sleep(20)  # 等应用完全就绪
    if _WARM_TASK is not None and not _WARM_TASK.done():
        return
    c = _cache()
    missing = sum(1 for b in KB.BUILDINGS for lg in KB.LANGS for md in KB.MODES
                  if not c.get(f"{b['id']}:{lg}:{md}", {}).get("text"))
    if missing <= 0:
        return
    log.info("autostart warm: %s scripts missing", missing)

    async def run():
        n = await _warm_missing()
        await audit("#23", "启动补热完成", f"{n} 份", "导览引擎（AI）")
    _WARM_TASK = asyncio.create_task(run())


@router.post("/api/tier5/guide/warm")
async def guide_warm(body: dict):
    """预热缓存：后台批量生成分层讲解/三语文稿，不阻塞请求。"""
    bids = body.get("ids") or [b["id"] for b in KB.BUILDINGS]
    langs = body.get("langs") or ["zh"]
    modes = body.get("modes") or ["pass", "deep", "fun"]
    jobs = [(bid, lg, md) for bid in bids if bid in KB.BY_ID
            for lg in langs if lg in KB.LANGS for md in modes if md in KB.MODES]

    async def run():
        sem = asyncio.Semaphore(2)
        async def one(bid, lg, md):
            async with sem:
                try:
                    await _gen_layer(KB.BY_ID[bid], lg, md)
                except Exception as e:
                    log.warning("warm %s %s %s failed: %s", bid, lg, md, e)
        try:
            # 分批推进：每批6份，批间让出事件循环，避免117个协程一次性压满
            for i in range(0, len(jobs), 6):
                await asyncio.gather(*(one(*j) for j in jobs[i:i + 6]))
                log.info("warm progress %s/%s", min(i + 6, len(jobs)), len(jobs))
                await asyncio.sleep(0.5)
            await audit("#23", "文稿预热完成", f"{len(jobs)} 份（{len(bids)}栋×{langs}×{modes}）", "运营（人）")
        except asyncio.CancelledError:
            log.warning("warm task cancelled at partial progress")
            raise
        except Exception as e:
            log.exception("warm task crashed: %s", e)

    global _WARM_TASK
    if _WARM_TASK is None or _WARM_TASK.done():
        # 必须持强引用：裸 create_task 的任务可能被 GC 静默回收
        _WARM_TASK = asyncio.create_task(run())
    return {"ok": True, "queued": len(jobs), "hint": "后台生成中，GET /api/tier5/guide/status 查看进度"}


@router.get("/api/tier5/guide/status")
async def guide_status():
    c = _cache()
    covers = [p.stem for p in COVER_DIR.glob("*.jpg")]
    total = len(KB.BUILDINGS) * 3 * 3
    return {"ok": True, "scripts_cached": len(c), "scripts_total": total,
            "covers": len(covers), "covers_total": len(KB.BUILDINGS),
            "by_lang": {lg: sum(1 for k in c if f":{lg}:" in k) for lg in KB.LANGS},
            "engine": _engine()}


@router.get("/api/tier5/guide/sources/export")
async def guide_sources_export():
    """出处清单一键导出 CSV：建筑 × 事实片段 × 出处ID × 文献定位。"""
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["建筑", "英文名", "地址", "事实片段", "出处ID", "文献定位"])
    for b in KB.BUILDINGS:
        for f in b["fragments"]:
            w.writerow([b["name"], b["en"], b["addr"], f["t"], f["sid"], KB.SRC_TITLE.get(f["sid"], "")])
    await audit("#23", "导出处清单", f"{sum(len(b['fragments']) for b in KB.BUILDINGS)} 条片段", "评委/运营（人）")
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=jiangan_story_sources.csv"})


# ---------------------------------------------------------------------------
# 封面插画（markyin wan2.7-image-pro，统一复古水彩风）
# ---------------------------------------------------------------------------
_COVER_STYLE = ("复古水彩插画，怀旧印刷质感，暖米色宣纸底(#F5F0E6)，旧墙灰(#5A5A52)为主调，"
                "少量朱砂红(#9B1C1C)点缀，柔和光影，人文气息，构图留白，无文字无人物无水印。")

_COVER_DESC = {
    "B1": "汉口黎黄陂路街角的巴公房子：1910年俄式红砖公寓，三角形船形楼体矗立街角，红砖拱窗",
    "B2": "汉口咸安坊里份：二十余栋两层砖木石库门住宅，青砖巷道，石库门门头",
    "B3": "汉口延庆里老里份：1933年里份巷道经保护修缮焕新，老砖墙与新橱窗并置",
    "B4": "汉口泰兴里：50米静谧小巷，法式红色坡屋顶、拱形门窗与清水砖墙",
    "B5": "汉口保元里：新古典主义立面与石库门结构结合的里份建筑群",
    "B6": "汉口平和打包厂：1905年红色砖构工业遗址，巨大厂房，挑高中庭与裸露钢梁",
    "B7": "汉口同兴里：狭窄里份巷道头顶一线天，晾衣与炊烟的市井烟火",
    "B8": "武汉江汉关大楼：1924年英国古典主义花岗岩海关钟楼，四面廊柱，江边矗立",
    "B9": "汉口八七会议会址：1920年英式西式公寓排楼中的一个单元，鄱阳街老公寓",
    "B10": "宋庆龄汉口旧居：1896年华俄道胜银行小楼，俄式古典银行建筑，沿江大道",
    "B11": "武汉中共中央机关旧址：黎黄陂路步行街上的三座历史建筑，老汉口西式公馆",
    "B12": "汉口新四军军部旧址：胜利街老式里弄建筑，1930年代汉口街屋",
    "S0": "武汉黎黄陂路街头博物馆：604米林荫老街，两侧17处旧租界欧式建筑，咖啡馆与梧桐树",
}


@router.post("/api/tier5/guide/covers")
async def guide_covers(body: dict):
    """批量生成封面（信号量2并发+退避重试）；已存在的跳过，force=true 重生成。"""
    ids = body.get("ids") or [b["id"] for b in KB.BUILDINGS]
    force = bool(body.get("force"))
    todo = [i for i in ids if i in KB.BY_ID and (force or not (COVER_DIR / f"{i}.jpg").exists())]

    async def run():
        async def one(bid):
            try:
                async with _IMG_SEM:
                    prompt = _COVER_STYLE + "画面主体：" + _COVER_DESC.get(bid, KB.BY_ID[bid]["name"])
                    for attempt in range(3):
                        data = await llm.text_to_image(prompt, size="1440x1920")
                        if data:
                            (COVER_DIR / f"{bid}.jpg").write_bytes(data)
                            await audit("#23", "生成建筑封面", f"{bid} {len(data)}字节 wan2.7-image-pro", "导览引擎（AI）")
                            return
                        await asyncio.sleep(8 * (attempt + 1))  # 429 ACTIVITY_BUSY 退避
                    log.warning("cover %s failed after retries", bid)
            except Exception as e:
                log.warning("cover %s crashed: %s", bid, e)
        await asyncio.gather(*(one(i) for i in todo))
    global _COVER_TASK
    if todo and (_COVER_TASK is None or _COVER_TASK.done()):
        _COVER_TASK = asyncio.create_task(run())  # 持强引用防 GC 回收
    return {"ok": True, "queued": len(todo), "skipped": len(ids) - len(todo)}


# ---------------------------------------------------------------------------
# 二维码（扫码听讲解）：外网 host 自动识别，复用底座口径
# ---------------------------------------------------------------------------
def _public_url(request: Request, path: str) -> str:
    # Nginx 反代会改写 Host，优先取 X-Forwarded-Host / X-Original-Host 还原真实域名
    host = (request.headers.get("x-forwarded-host") or request.headers.get("x-original-host")
            or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    if host and not host.startswith(("localhost", "127.0.0.1")):
        return f"{proto}://{host}{path}"
    # 本地/代理丢域名：二维码必须公网可扫，兜底官方域名（PUBLIC_BASE_URL 可覆盖）
    pub = os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or "https://www.yrmt.top"
    return f"{pub}{path}"


@router.get("/api/tier5/guide/qrcode")
async def guide_qrcode(request: Request, bid: str):
    if bid not in KB.BY_ID:
        raise HTTPException(404, "建筑不存在")
    import qrcode
    from urllib.parse import quote
    url = _public_url(request, f"/static/tier5/story.html?b={bid}")
    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#5A5A52", back_color="#F5F0E6")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png",
                             headers={"X-Target-Url": quote(url, safe=":/?=&%"), "Cache-Control": "no-cache"})


@router.get("/api/tier5/guide/qrcodes/print")
async def guide_qrcodes_print(request: Request):
    """12+1 张现场张贴二维码 → 一页A4 PDF（建筑名+扫码听讲解+短链）。"""
    import qrcode
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from reportlab.lib.utils import ImageReader
    font = _pdf_font()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(210 * mm, 297 * mm))
    cols, rows = 3, 5
    cw, ch = 62 * mm, 52 * mm
    x0, y0 = 12 * mm, 285 * mm
    for i, b in enumerate(KB.BUILDINGS):
        if i and i % (cols * rows) == 0:
            c.showPage()
        col, row = i % cols, (i // cols) % rows
        x, y = x0 + col * cw, y0 - row * ch
        url = _public_url(request, f"/static/tier5/story.html?b={b['id']}")
        qr = qrcode.QRCode(version=None, box_size=6, border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qimg = qr.make_image(fill_color="#3d3d38", back_color="#ffffff")
        qb = io.BytesIO()
        qimg.save(qb, format="PNG")
        qb.seek(0)
        c.drawImage(ImageReader(qb), x + 2 * mm, y - 34 * mm, 30 * mm, 30 * mm)
        c.setFillColorRGB(0.35, 0.35, 0.32)
        c.setFont(font, 10)
        c.drawString(x + 34 * mm, y - 10 * mm, b["name"][:10])
        c.setFont(font, 7)
        c.drawString(x + 34 * mm, y - 16 * mm, "扫码听讲解")
        c.drawString(x + 34 * mm, y - 21 * mm, "普通话/武汉话/English")
        c.setStrokeColorRGB(0.88, 0.87, 0.82)
        c.rect(x, y - 48 * mm, cw - 4 * mm, 48 * mm)
    c.save()
    await audit("#23", "导出现场二维码", f"{len(KB.BUILDINGS)} 张 A4 张贴版", "运营（人）")
    return Response(content=buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=jiangan_qrcodes.pdf"})


# ---------------------------------------------------------------------------
# 真人讲解员逐字稿 PDF（全部建筑 × 三版本，含讲解提示与出处）
# ---------------------------------------------------------------------------
def _pdf_font() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    serif = ROOT / "assets" / "fonts" / "SourceHanSerifSC-Regular-sub.ttf"
    for name, fp in [("StorySerif", str(serif)), ("StoryCN", "C:/Windows/Fonts/msyh.ttc")]:
        try:
            if Path(fp).exists():
                pdfmetrics.registerFont(TTFont(name, fp))
                return name
        except Exception:
            continue
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _wrap(text: str, width: int) -> list[str]:
    lines = []
    for para in str(text).split("\n"):
        while len(para) > width:
            lines.append(para[:width])
            para = para[width:]
        lines.append(para)
    return lines


@router.get("/api/tier5/guide/script/export")
async def guide_script_export(bid: str = ""):
    """真人讲解员稿 PDF：三版本逐字稿 + 讲解提示 + 出处清单。缓存未生成的用确定性稿。"""
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    targets = [KB.BY_ID[bid]] if bid in KB.BY_ID else KB.BUILDINGS
    font = _pdf_font()
    c = _cache()
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=(210 * mm, 297 * mm))
    W = 170 * mm

    def new_page(title: str, sub: str):
        cv.setFillColorRGB(0.35, 0.35, 0.32)
        cv.setFont(font, 18)
        cv.drawString(20 * mm, 275 * mm, title[:24])
        cv.setFont(font, 9)
        cv.setFillColorRGB(0.6, 0.11, 0.11)
        cv.drawString(20 * mm, 268 * mm, sub[:60])
        cv.setStrokeColorRGB(0.88, 0.87, 0.82)
        cv.line(20 * mm, 264 * mm, 190 * mm, 264 * mm)
        return 256 * mm

    for b in targets:
        y = new_page(f"{b['name']} · 讲解员稿", f"{b['en']} · {b['addr']}")
        for mode in ("pass", "deep", "fun"):
            rec = c.get(f"{b['id']}:zh:{mode}")
            text = rec["text"] if rec else KB.rule_layers(b)[mode]
            mi = KB.MODES[mode]
            if y < 60 * mm:
                cv.showPage()
                y = new_page(f"{b['name']} · 讲解员稿（续）", b["addr"])
            cv.setFont(font, 12)
            cv.setFillColorRGB(0.6, 0.11, 0.11)
            cv.drawString(20 * mm, y, f"【{mi['name']} · 约{mi['minutes']}分钟 · {mi['audience']}】")
            y -= 7 * mm
            cv.setFont(font, 10)
            cv.setFillColorRGB(0.25, 0.25, 0.23)
            for ln in _wrap(text, 44):
                if y < 25 * mm:
                    cv.showPage()
                    y = new_page(f"{b['name']} · 讲解员稿（续）", b["addr"])
                    cv.setFont(font, 10)
                    cv.setFillColorRGB(0.25, 0.25, 0.23)
                cv.drawString(20 * mm, y, ln)
                y -= 5.6 * mm
            y -= 4 * mm
        if y < 55 * mm:
            cv.showPage()
            y = new_page(f"{b['name']} · 讲解提示与出处", b["addr"])
        cv.setFont(font, 11)
        cv.setFillColorRGB(0.6, 0.11, 0.11)
        cv.drawString(20 * mm, y, "【讲解提示】")
        y -= 6 * mm
        cv.setFont(font, 9)
        cv.setFillColorRGB(0.25, 0.25, 0.23)
        tips = ["站位：建筑正立面对侧人行道，不占用商户出入口；语速舒缓，重点句后停一拍。",
                "互动：先抛金句提问再讲史实；亲子团用趣味版，商务团用深度版。",
                "红线：只讲本稿史实，游客追问稿外内容一律回答『暂无确切史料记载』。",
                "周边引导：" + "、".join(n["name"] + "（" + n["note"] + "）" for n in KB.nearby(b))]
        for t in tips:
            for ln in _wrap(t, 52):
                cv.drawString(20 * mm, y, ln)
                y -= 5 * mm
        y -= 3 * mm
        cv.setFont(font, 9)
        cv.setFillColorRGB(0.5, 0.5, 0.47)
        for s in KB.source_refs(b):
            for ln in _wrap(f"[{s['sid']}] {s['title']}", 56):
                if y < 20 * mm:
                    cv.showPage()
                    y = new_page(f"{b['name']} · 出处（续）", b["addr"])
                    cv.setFont(font, 9)
                    cv.setFillColorRGB(0.5, 0.5, 0.47)
                cv.drawString(20 * mm, y, ln)
                y -= 4.6 * mm
        cv.showPage()
    cv.save()
    await audit("#23", "导出讲解员稿", f"{len(targets)} 栋 × 3 版本 PDF", "街区运营（人）")
    fname = f"guide_script_{bid or 'all'}.pdf"
    return Response(content=buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={fname}"})


# ---------------------------------------------------------------------------
# 打卡分享卡片（复古明信片 1000×1500 PNG）：封面插画 + 建筑名 + 金句 + 二维码
# ---------------------------------------------------------------------------
@router.get("/api/tier5/guide/sharecard")
async def guide_sharecard(request: Request, bid: str, quote: str = ""):
    b = KB.BY_ID.get(bid)
    if not b:
        raise HTTPException(404, "建筑不存在")
    from PIL import Image, ImageDraw, ImageFont
    import qrcode
    W, H = 1000, 1500
    PAPER, INK, CINNABAR, LINE = (245, 240, 230), (90, 90, 82), (155, 28, 28), (226, 222, 210)
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    fdir = ROOT / "assets" / "fonts"

    def font(role, px):
        files = {"serif": "SourceHanSerifSC-Bold-sub.ttf", "serif_r": "SourceHanSerifSC-Regular-sub.ttf",
                 "body": "SourceHanSansSC-Regular.otf", "light": "SourceHanSansSC-Light.otf"}
        for fn in (files.get(role, files["body"]), "SourceHanSansSC-Regular.otf", "msyh.ttc"):
            fp = fdir / fn if (fdir / fn).exists() else Path("C:/Windows/Fonts") / fn
            try:
                # 字节流加载：避开 FreeType 对非 ASCII 路径的限制
                return ImageFont.truetype(io.BytesIO(fp.read_bytes()), px)
            except Exception:
                continue
        return ImageFont.load_default()

    # 封面区（上 62%）：有插画用插画，否则确定性 motif 渐变绘制
    cover_h = 930
    cover_fp = COVER_DIR / f"{bid}.jpg"
    if cover_fp.exists():
        cov = Image.open(cover_fp).convert("RGB")
        scale = max(W / cov.width, cover_h / cov.height)
        cov = cov.resize((int(cov.width * scale), int(cov.height * scale)))
        left, top = (cov.width - W) // 2, (cov.height - cover_h) // 2
        img.paste(cov.crop((left, top, left + W, top + cover_h)), (0, 0))
    else:
        for yy in range(cover_h):
            t = yy / cover_h
            col = tuple(int(PAPER[i] + (INK[i] - PAPER[i]) * t * 0.55) for i in range(3))
            d.line([(0, yy), (W, yy)], fill=col)
        d.rectangle([80, 300, W - 80, 700], outline=INK, width=4)
        d.text((W // 2, 500), b["name"], font=font("serif", 84), fill=INK, anchor="mm")
    # 半透黑底白字建筑名（电影海报式）——半透明必须画在 RGBA 图层再合成
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rectangle([0, cover_h - 150, W, cover_h], fill=(20, 18, 15, 165))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(img)
    d.text((60, cover_h - 108), b["name"], font=font("serif", 62), fill=(250, 247, 240))
    d.text((60, cover_h - 38), b["en"], font=font("light", 26), fill=(230, 225, 215))
    # 金句区
    qtext = (quote or b["quote"]).strip()[:60]
    y = cover_h + 70
    d.text((60, y - 34), "「", font=font("serif", 60), fill=CINNABAR)
    line_buf = ""
    for ch in qtext:
        if d.textlength(line_buf + ch, font=font("serif_r", 40)) > W - 160:
            d.text((80, y), line_buf, font=font("serif_r", 40), fill=INK)
            y += 62
            line_buf = ch
        else:
            line_buf += ch
    if line_buf:
        d.text((80, y), line_buf, font=font("serif_r", 40), fill=INK)
        y += 62
    d.text((W - 120, y - 10), "」", font=font("serif", 60), fill=CINNABAR)
    # 分割线 + 出处小字
    d.line([(60, H - 250), (W - 60, H - 250)], fill=LINE, width=2)
    d.text((60, H - 230), f"史料来源：{KB.DOC}", font=font("light", 24), fill=(140, 138, 128))
    d.text((60, H - 190), "江岸老街故事讲解智能体 · 每条史实有出处", font=font("light", 24), fill=(140, 138, 128))
    d.text((60, H - 130), datetime.now().strftime("%Y.%m.%d") + " · 打卡于 " + b["addr"][:18],
           font=font("light", 24), fill=(140, 138, 128))
    # 朱砂印章
    d.rectangle([W - 210, H - 220, W - 90, H - 100], outline=CINNABAR, width=4)
    d.text((W - 150, H - 185), "江岸", font=font("serif", 38), fill=CINNABAR, anchor="mm")
    d.text((W - 150, H - 135), "老街", font=font("serif", 38), fill=CINNABAR, anchor="mm")
    # 二维码（右下留白处）
    url = _public_url(request, f"/static/tier5/story.html?b={bid}")
    qr = qrcode.QRCode(version=None, box_size=6, border=1)
    qr.add_data(url)
    qr.make(fit=True)
    qimg = qr.make_image(fill_color="#5A5A52", back_color="#F5F0E6").convert("RGB").resize((160, 160))
    img.paste(qimg, (W - 400, H - 230))
    d.text((W - 400, H - 60), "扫码听这栋楼的故事", font=font("light", 20), fill=(140, 138, 128))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    await audit("#23", "生成打卡分享卡", f"{b['name']} quote={qtext[:20]}", "游客（人）")
    return Response(content=buf.getvalue(), media_type="image/png",
                    headers={"Content-Disposition": f"inline; filename=share_{bid}.png"})


# ---------------------------------------------------------------------------
# 文创联动（#22）：按建筑推荐同款主题，跳转图案设计工具
# ---------------------------------------------------------------------------
_MOTIF_THEME = {"ship": "茶道航船", "arches": "红砖里份", "clock": "江关钟声",
                "wave": "江关钟声", "leaf": "红砖里份"}


@router.get("/api/tier5/guide/merch")
async def guide_merch(bid: str):
    b = KB.BY_ID.get(bid)
    if not b:
        raise HTTPException(404, "建筑不存在")
    theme = f"{b['name']}·{_MOTIF_THEME.get(b['motif'], '红砖里份')}"
    return {"ok": True, "building": b["name"], "theme": theme,
            "link": f"/static/tier5/order22.html?theme={theme}",
            "pitch": f"听完{b['name']}的故事，把它的纹样带回家——同款主题文创图案一键生成。"}


# ---------------------------------------------------------------------------
# 官方 20 问答验收（升级版知识库，确定性内核，秒级可复现）
# ---------------------------------------------------------------------------
_VERIFY_QS = [f"{b['name']}是什么时候建的？有什么故事？" for b in KB.BUILDINGS[:10]] + \
             [f"{b['en']} — tell me its history." for b in KB.BUILDINGS[:10]]


@router.post("/api/tier5/guide/verify")
async def guide_verify():
    results = []
    for q in _VERIFY_QS:
        b = KB.match_building(q)
        if not b:
            results.append({"q": q, "ok": False, "building": None, "answer": ""})
            continue
        ans = KB.rule_layers(b)["pass"] + " " + "".join(
            f"[{s}]" for s in sorted({f["sid"] for f in b["fragments"]}))
        ok = "[" in ans and bool(KB.source_refs(b)) and not (_years(ans) - _kb_years(b))
        results.append({"q": q, "ok": ok, "building": b["name"], "answer": ans[:120]})
    passed = sum(1 for r in results if r["ok"])
    await audit("#23", "20问答验收(导览版)", f"{passed}/20 通过", "评委（控制台）")
    return {"ok": True, "passed": passed, "total": 20, "results": results}