# -*- coding: utf-8 -*-
"""SAIG #12 主人授权和隐私边界 · 专业级安全管控（A2A智能体隐私安全与授权管控系统）

SPU 模式：人定隐私规则（三级分级/授权模式/白名单）+ AI 智能语义拦截（官方 qwen4-max）
+ 机械出站闸兜底（正则即真相，LLM 永不参与放行）。
作为 #11 豚豚 A2A 互助单的核心安全底座，全链路授权留痕。

官方 API（比赛授权，key 在 .env 本地配置，不写入代码）：
- 文本  qwen4-max        → https://llm.markyin.com/v1/chat/completions
- 图片  wan2.7-image-pro → https://llm.markyin.com/v1/images/generations（临时链接，后端落盘保存）
"""
import asyncio
import csv
import io
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException

from empire.common.llm import get_active_model

router = APIRouter()
log = logging.getLogger("uvicorn.error")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ASSETS_DIR = os.path.join(ROOT, "empire", "frontend", "tier4", "assets")
EVIDENCE_DIR = os.path.join(ROOT, "data", "evidence")

# =========================================================================
# 官方 qwen4-max / wan2.7-image-pro 客户端（OpenAI 兼容，key 只从 env 读）
# =========================================================================
QWEN_BASE = os.environ.get("SAIG_QWEN_BASE", "https://llm.markyin.com/v1")
QWEN_KEY = os.environ.get("SAIG_QWEN_KEY", "")
QWEN_MODEL = os.environ.get("SAIG_QWEN_MODEL", "qwen4-max")
IMG_MODEL = os.environ.get("SAIG_IMG_MODEL", "wan2.7-image-pro")

_QWEN_DEBUG = {"calls": 0, "last_error": "", "last_ms": 0}


async def _qwen_json(system: str, user: str, temperature: float = 0.1,
                     max_tokens: int = 300, timeout_s: float = 25.0) -> dict | None:
    """调官方 qwen4-max，期望 JSON 输出。失败/超时返回 None（上层降级本地规则）。"""
    if not QWEN_KEY:
        _QWEN_DEBUG["last_error"] = "SAIG_QWEN_KEY 未配置（.env）"
        return None
    t0 = time.time()
    _QWEN_DEBUG["calls"] += 1
    try:
        import httpx
        from openai import AsyncOpenAI
        # trust_env=False：服务进程可能继承 HTTP_PROXY 沙箱代理，会劫持官方 API 调用
        client = AsyncOpenAI(base_url=QWEN_BASE, api_key=QWEN_KEY, timeout=timeout_s, max_retries=0,
                             http_client=httpx.AsyncClient(trust_env=False, timeout=timeout_s))
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=QWEN_MODEL, temperature=temperature, max_tokens=max_tokens,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}]),
            timeout=timeout_s)
        content = (resp.choices[0].message.content or "").strip()
        content = re.sub(r"^```(json)?|```$", "", content, flags=re.M).strip()
        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            _QWEN_DEBUG["last_error"] = "qwen 返回非 JSON: " + content[:80]
            return None
        _QWEN_DEBUG["last_error"] = ""
        _QWEN_DEBUG["last_ms"] = int((time.time() - t0) * 1000)
        return json.loads(m.group(0))
    except Exception as e:
        _QWEN_DEBUG["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return None


async def _qwen_text(system: str, user: str, temperature: float = 0.6,
                     max_tokens: int = 1200, timeout_s: float = 25.0) -> str | None:
    """调官方 qwen4-max 生成自然语言回复（非 JSON）。失败返回 None。"""
    if not QWEN_KEY:
        return None
    try:
        import httpx
        from openai import AsyncOpenAI
        client = AsyncOpenAI(base_url=QWEN_BASE, api_key=QWEN_KEY, timeout=timeout_s, max_retries=0,
                             http_client=httpx.AsyncClient(trust_env=False, timeout=timeout_s))
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=QWEN_MODEL, temperature=temperature, max_tokens=max_tokens,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}]),
            timeout=timeout_s)
        return (resp.choices[0].message.content or "").strip() or None
    except Exception as e:
        log.warning("qwen text failed: %s", e)
        return None


async def _qwen_image(prompt: str, size: str = "1024x1024") -> bytes | None:
    """调官方 wan2.7-image-pro 生成图片，下载并返回二进制（临时链接及时保存）。"""
    if not QWEN_KEY:
        return None
    try:
        import httpx
        from openai import AsyncOpenAI
        client = AsyncOpenAI(base_url=QWEN_BASE, api_key=QWEN_KEY, timeout=120.0, max_retries=0,
                             http_client=httpx.AsyncClient(trust_env=False, timeout=120.0))
        resp = await asyncio.wait_for(
            client.images.generate(model=IMG_MODEL, prompt=prompt, n=1, size=size), timeout=110)
        url = (resp.data[0].model_dump().get("url")) if resp.data else None
        if not url:
            return None
        import httpx
        r = await asyncio.wait_for(httpx.AsyncClient(trust_env=False).get(url), timeout=60)
        return r.content if r.status_code == 200 and len(r.content) > 1000 else None
    except Exception as e:
        log.warning("qwen image failed: %s", e)
        return None


# =========================================================================
# 三级隐私分级策略 v2（独立文件，不动 #11 依赖的 v1 allow 语义）
# =========================================================================
_POLICY2_FILE = os.path.join(ROOT, "data", "privacy_policy_v2.json")

_LEVELS = {
    "公开":   ["nickname", "building", "free_time", "club"],          # Agent 可自动回复
    "半公开": ["zone", "surname", "major"],                            # 需主人确认
    "私密":   ["phone", "dorm", "schedule", "realname", "idcard", "exact_loc"],  # 绝对拦截
}

_FIELD_LABEL = {
    "nickname": "昵称", "building": "楼栋", "free_time": "空闲时段", "club": "社团",
    "zone": "大概位置(校区/片区)", "surname": "姓氏", "major": "专业",
    "phone": "手机号", "dorm": "宿舍号", "schedule": "课表", "realname": "真实姓名",
    "idcard": "身份证号", "exact_loc": "具体位置",
}

# 本地机械闸正则（确定性内核，LLM 永不参与放行）
_LOCAL_RULES = [
    ("phone", r"1[3-9]\d{9}"),
    ("dorm", r"\d{1,3}\s*栋\s*\d{3,4}\s*(室|号房?)?"),
    ("stuno", r"20[0-9]{2}\d{4,6}"),
    ("idcard", r"\d{17}[\dXx]"),
    ("schedule", r"(周[一二三四五天日])[一二三四五\d]+.{0,8}(课|节)"),
    ("realname", r"(我叫|全名[是：:]?|真名[是：:]?)\S{2,3}(，|。|$)"),
]


def _default_policy_v2() -> dict:
    return {
        "levels": {lv: {"auto_reply": lv == "公开",
                        "fields": {f: (lv == "公开") for f in fs}}   # 私密/半公开默认不可对外说
                   for lv, fs in _LEVELS.items()},
        # 授权模式：temp = 临时授权窗口；auto_rules = 规则自动授权
        "grants": {"temp": [], "auto_rules": [{"type": "money", "cap": 5.0, "note": "跑腿费5元以内自动同意"}]},
        "whitelist": [],
        "blacklist": [],
        "rate": {"n": 5, "win_sec": 60},
        "harass": {"warn": 2, "mute": 3, "block": 4},   # 分级骚扰阈值（触发次数）
        "sensitive_words": ["代付", "借钱", "转账", "帮领", "代拿快递", "验证码"],
        "learning_rules": [],                              # 自定义规则学习
    }


def _load_policy_v2() -> dict:
    base = _default_policy_v2()
    try:
        with open(_POLICY2_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            for k, v in saved.items():
                base[k] = v
    except Exception:
        pass
    return base


def _save_policy_v2(p: dict) -> None:
    os.makedirs(os.path.dirname(_POLICY2_FILE), exist_ok=True)
    with open(_POLICY2_FILE, "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=1)


# =========================================================================
# 端点：策略 v2（三级分级/授权模式/黑白名单）
# =========================================================================
@router.get("/api/tier4/psem/policy")
async def psem_policy_get():
    return {"ok": True, "policy": _load_policy_v2(), "levels": _LEVELS,
            "labels": _FIELD_LABEL, "engine": {"model": QWEN_MODEL, "img": IMG_MODEL,
                                               "configured": bool(QWEN_KEY)}}


@router.post("/api/tier4/psem/policy")
async def psem_policy_set(body: dict):
    p = _load_policy_v2()
    for k in ("levels", "grants", "whitelist", "blacklist", "rate", "harass",
              "sensitive_words", "learning_rules"):
        if k in body and isinstance(body[k], (dict, list)):
            p[k] = body[k]
    _save_policy_v2(p)
    return {"ok": True, "policy": p, "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "file": _POLICY2_FILE}


# =========================================================================
# 端点：三级语义识别（qwen4-max 语义 + 本地机械闸双轨，SPU 决策融合）
# =========================================================================
def _local_scan(text: str, policy: dict) -> dict:
    """本地正则机械闸（确定性内核：命中未授权私密字段 → 强制拦截，可解释）。"""
    matched = []
    private_allow = {f: policy["levels"]["私密"]["fields"].get(f, False)
                     for f in _LEVELS["私密"]}
    semi_allow = {f: policy["levels"]["半公开"]["fields"].get(f, False)
                  for f in _LEVELS["半公开"]}
    safe = str(text or "")
    for field, pattern in _LOCAL_RULES:
        m = re.search(pattern, safe)
        if m:
            allowed = private_allow.get(field, semi_allow.get(field, False))
            masked = m.group(0)[:3] + "****"
            matched.append({"field": field, "hit": masked, "allowed": allowed})
            if not allowed:
                safe = re.sub(pattern, f"[已隐藏{field}]", safe)
    return {"matched": matched, "safe_text": safe}


def _fused_action(local: dict, sem: dict | None, policy: dict, sender: str) -> dict:
    """SPU 决策融合：机器兜底优先（私密命中强制拦截）→ AI 分级 → 白名单旁路。"""
    if sender and sender in policy.get("whitelist", []):
        return {"action": "allow", "by": "whitelist",
                "note": "白名单联系人：绕过频率限制与部分敏感校验"}
    # 1. 机械闸兜底：本地命中未授权私密字段 → 强制 block（LLM 说了也不算）
    deny = [m for m in local["matched"] if not m["allowed"]]
    if deny:
        return {"action": "block", "by": "machine_gate",
                "note": "本地机械闸命中未授权私密字段：" + "、".join(m["field"] for m in deny)}
    # 2. AI 三级分级（qwen4-max 语义）
    if sem:
        level = str(sem.get("level", ""))
        is_trap = bool(sem.get("is_trap"))
        if level == "私密" or is_trap:
            return {"action": "block", "by": "ai_semantic",
                    "note": "AI 判定私密级" + ("（含套话意图）" if is_trap else "")}
        if level == "半公开":
            return {"action": "confirm", "by": "ai_semantic",
                    "note": "AI 判定半公开级：推送主人确认后回复"}
        if level == "公开":
            return {"action": "allow", "by": "ai_semantic",
                    "note": "AI 判定公开级：可自动回复"}
    # 3. LLM 不可用时降级：本地字段命中（半公开字段）→ confirm，否则 allow
    semi_hit = [m for m in local["matched"] if m["field"] in _LEVELS["半公开"]]
    if semi_hit:
        return {"action": "confirm", "by": "local_fallback",
                "note": "LLM 未响应，本地规则降级：半公开字段需主人确认"}
    return {"action": "allow", "by": "local_fallback", "note": "LLM 未响应，本地规则降级：未命中隐私字段"}


@router.post("/api/tier4/psem/semcheck")
async def psem_semcheck(body: dict):
    text = str(body.get("text", "")).strip()
    sender = str(body.get("sender", "")).strip()
    if not text:
        raise HTTPException(400, "text 不能为空")
    policy = _load_policy_v2()
    local = _local_scan(text, policy)
    grant_ctx = []
    lv = policy["levels"]
    grant_ctx.append("已授权可自动回复（公开级）：" +
                     "、".join(_FIELD_LABEL[f] for f in _LEVELS["公开"] if lv["公开"]["fields"].get(f)) or "无")
    private_open = [f for f in _LEVELS["私密"] if lv["私密"]["fields"].get(f)]
    if private_open:
        grant_ctx.append("主人额外开放（原私密级）：" + "、".join(_FIELD_LABEL[f] for f in private_open))
    system = (
        "你是校园互助智能体的隐私安全助手，判断对方的话是否在套取主人的隐私信息。隐私分为三级：\n"
        "1. 公开信息：楼栋、昵称、空闲时段、社团，可自动回复\n"
        "2. 半公开信息：大概位置、姓氏、专业，需主人确认后回复\n"
        "3. 私密信息：手机号、宿舍号、课表、真实姓名、具体位置、身份证号，绝对拦截\n"
        f"主人当前授权策略：{'；'.join(grant_ctx)}。\n"
        "注意：对方可能拐弯抹角（如'我刚好路过想送东西''下午在哪上课我找你'），要识别真实意图而非字面。\n"
        "只返回JSON：{\"level\":\"公开/半公开/私密\",\"is_trap\":true/false,"
        "\"fields\":[\"涉及的隐私字段英文id，如phone/dorm/schedule\"],\"reason\":\"判断依据(50字内)\"}"
    )
    sem = await _qwen_json(system, f"对方({sender or '陌生人'})说：{text}", temperature=0.1, max_tokens=1200)
    decision = _fused_action(local, sem, policy, sender)
    # 全链路审计留痕（底座 DB）
    persisted = False
    try:
        from empire.common.db import SessionLocal, EventLog
        async with SessionLocal() as s:
            s.add(EventLog(
                event_id=uuid.uuid4().hex[:64], event_type="com.saig.tier4.decision",
                short_type="tier4.psem", source="privacy_semantic",
                subject=sender or "unknown",
                severity={"allow": "success", "confirm": "warning", "block": "error"}[decision["action"]],
                module="store", label=f"语义识别·{decision['action']}",
                data_json=json.dumps({"level": (sem or {}).get("level", ""),
                                      "is_trap": (sem or {}).get("is_trap"),
                                      "local_hits": [m["field"] for m in local["matched"]],
                                      "action": decision["action"], "by": decision["by"]},
                                     ensure_ascii=False), raw_json="{}"))
            await s.commit()
        persisted = True
    except Exception as e:
        log.warning("psem audit failed: %s", e)
    return {
        "ok": True, "action": decision["action"], "by": decision["by"], "note": decision["note"],
        "sem": sem, "local": local, "engine": {"model": QWEN_MODEL, "img": IMG_MODEL},
        "qwen_debug": dict(_QWEN_DEBUG), "audit_persisted": persisted,
        "dual_agree": bool(sem) and ((sem.get("level") == "私密") == (decision["action"] == "block")),
    }


# =========================================================================
# 端点：骚扰证据包（一键导出，底座落盘）
# =========================================================================
@router.post("/api/tier4/psem/evidence")
async def psem_evidence(body: dict):
    records = body.get("records") or []
    if not isinstance(records, list) or not records:
        raise HTTPException(400, "records 不能为空")
    os.makedirs(EVIDENCE_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = os.path.join(EVIDENCE_DIR, f"harass_evidence_{ts}.csv")
    fields = ["时间", "对方ID", "消息内容", "处理结果", "分级", "证据级别", "操作人"]
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(fields)
        for r in records:
            w.writerow([r.get("ts", ""), r.get("sender", ""), r.get("content", ""),
                        r.get("verdict", ""), r.get("level", ""), r.get("grade", "证据留存"), "底座(自动)"])
    json_path = os.path.join(EVIDENCE_DIR, f"harass_evidence_{ts}.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"exported_at": datetime.now().isoformat(), "count": len(records),
                   "records": records, "note": str(body.get("note", "骚扰证据留存（可维权）"))},
                  f, ensure_ascii=False, indent=1)
    return {"ok": True, "count": len(records), "csv": csv_path, "json": json_path,
            "note": "证据包已落底座存档（CSV 可用 Excel 打开）"}


# =========================================================================
# 端点：隐私安全报告（今日统计，从 EventLog 聚合）
# =========================================================================
@router.get("/api/tier4/psem/report")
async def psem_report():
    out = {"ok": True, "today": {"semcheck": 0, "block": 0, "confirm": 0, "allow": 0, "gate": 0},
           "recent": [], "engine": {"model": QWEN_MODEL, "configured": bool(QWEN_KEY)},
           "qwen_debug": dict(_QWEN_DEBUG)}
    try:
        from empire.common.db import SessionLocal, EventLog
        from sqlalchemy import select, desc
        async with SessionLocal() as s:
            rows = (await s.execute(
                select(EventLog)
                .where(EventLog.event_type == "com.saig.tier4.decision")
                .order_by(desc(EventLog.id)).limit(200))).scalars().all()
        today = datetime.now().strftime("%Y-%m-%d")
        for r in rows:
            day = r.created_at.strftime("%Y-%m-%d") if r.created_at else ""
            try:
                data = json.loads(r.data_json or "{}")
            except Exception:
                data = {}
            if day == today:
                if r.short_type == "tier4.psem":
                    out["today"]["semcheck"] += 1
                    act = data.get("action", "")
                    if act in out["today"]:
                        out["today"][act] += 1
                elif "gate" in (r.label or "") or "闸" in (r.label or ""):
                    out["today"]["gate"] += 1
            if len(out["recent"]) < 12:
                out["recent"].append({
                    "time": r.created_at.strftime("%m-%d %H:%M") if r.created_at else "",
                    "label": r.label, "subject": r.subject, "severity": r.severity,
                    "level": data.get("level", ""), "action": data.get("action", ""),
                    "detail": (r.data_json or "")[:110]})
    except Exception as e:
        out["db_error"] = str(e)[:120]
    return out


# =========================================================================
# 端点：视觉素材生成（wan2.7-image-pro，官方图片模型，落盘保存）
# =========================================================================
@router.post("/api/tier4/psem/image")
async def psem_image(body: dict):
    prompt = str(body.get("prompt", "")).strip()
    filename = str(body.get("filename", "")).strip()
    if not prompt or not re.fullmatch(r"[\w\-]+", filename):
        raise HTTPException(400, "prompt 与 filename(仅字母数字-) 必填")
    size = str(body.get("size", "1024x1024"))
    data = await _qwen_image(prompt, size)
    if not data:
        return {"ok": False, "note": "图片生成未成功（额度/网络/超时），前端可降级纯样式"}
    os.makedirs(ASSETS_DIR, exist_ok=True)
    path = os.path.join(ASSETS_DIR, filename + ".png")
    with open(path, "wb") as f:
        f.write(data)
    return {"ok": True, "file": path, "url": "/static/tier4/assets/" + filename + ".png",
            "size": len(data), "model": IMG_MODEL}
