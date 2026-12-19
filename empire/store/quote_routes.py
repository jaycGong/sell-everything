# -*- coding: utf-8 -*-
"""SAIG #27 物料清单和报价自动核算 · 工程级智能报价系统

全链路：物料智能录入(Excel) → 多维计价(数量/面积/阶梯) → 多税率核算
→ 大小写金额联动(财务/口语/英文+反向校验) → 规则+qwen4-max 双层错漏诊断
→ 一键修复 → A4 印刷级报价单 PDF(水印/盖章位) → 预算超支预警。

SPU 分工：人定单价/税率/预算并审核最终报价；AI 执行计算/诊断/排版/导出。
所有输出标注「AI生成辅助，最终报价以人工审核为准」。
计算内核为确定性 Decimal 运算（LLM 禁止算钱），qwen4-max 只做语义诊断与复核比对。

官方 API（key 只从 .env 读，不写入代码/页面）：
- 文本 qwen4-max        → {base}/chat/completions
- 图片 wan2.7-image-pro → {base}/images/generations（临时 URL 立即落盘）
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import uuid
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, Response, HTMLResponse

from config.settings import settings

router = APIRouter(tags=["saig-quote27"])
log = logging.getLogger("empire.quote27")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ASSET_DIR = os.path.join(ROOT, "empire", "frontend", "quote27")
FRONTEND_PAGE = os.path.join(ROOT, "empire", "frontend", "quote27", "index.html")
os.makedirs(ASSET_DIR, exist_ok=True)

QWEN_BASE = settings.markyin_base_url
QWEN_KEY = settings.markyin_api_key
QWEN_MODEL = settings.markyin_fast_model
IMG_MODEL = settings.markyin_image_model

_DEBUG = {"diag_calls": 0, "verify_calls": 0, "img_calls": 0,
          "last_error": "", "last_ms": 0}
_SEM_CHAT = asyncio.Semaphore(3)
_SEM_IMG = asyncio.Semaphore(2)

D = Decimal
CENT = D("0.01")


def _d(v, default="0") -> Decimal:
    try:
        s = str(v).strip().replace(",", "").replace("￥", "").replace("¥", "")
        if not s:
            return D(default)
        return D(s)
    except Exception:
        return D(default)


def _q2(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def _client(timeout_s: float):
    import httpx
    from openai import AsyncOpenAI
    return AsyncOpenAI(base_url=QWEN_BASE, api_key=QWEN_KEY, timeout=timeout_s,
                       max_retries=0,
                       http_client=httpx.AsyncClient(trust_env=False, timeout=timeout_s))


def _extract_json(content: str) -> dict | None:
    content = re.sub(r"^```(json)?|```$", "", content.strip(), flags=re.M).strip()
    m = re.search(r"\{[\s\S]*\}", content)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


async def _qwen_json(system: str, user: str, timeout_s: float = 60.0,
                     max_tokens: int = 8000) -> dict | None:
    """qwen4-max JSON 调用。reasoning 模型 max_tokens 必须给足。"""
    if not QWEN_KEY:
        _DEBUG["last_error"] = "MARKYIN_API_KEY 未配置(.env)"
        return None
    import time
    t0 = time.monotonic()
    async with _SEM_CHAT:
        client = _client(timeout_s)
        try:
            resp = await client.chat.completions.create(
                model=QWEN_MODEL,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
                temperature=0.1, max_tokens=max_tokens,
            )
            content = resp.choices[0].message.content or ""
            _DEBUG["last_ms"] = int((time.monotonic() - t0) * 1000)
            return _extract_json(content)
        except Exception as e:
            _DEBUG["last_error"] = str(e)[:200]
            log.warning("qwen call failed: %s", str(e)[:200])
            return None
        finally:
            await client.close()


# ===========================================================================
# 中文大写金额（财务标准 / 口语 / 英文）+ 反向解析
# ===========================================================================
_CN_DIGITS = "零壹贰叁肆伍陆柒捌玖"
_CN_UNITS = ["", "拾", "佰", "仟"]
_CN_BIGUNITS = ["", "万", "亿", "兆"]


def _four_digits_cn(seg: int) -> str:
    """0-9999 段内转大写，段内连续零合并，末尾零去掉。"""
    s = ""
    zero_pending = False
    started = False
    for i, ch in enumerate(str(seg).zfill(4)):
        digit = int(ch)
        unit = _CN_UNITS[3 - i]
        if digit == 0:
            if started:
                zero_pending = True
        else:
            if zero_pending:
                s += "零"
                zero_pending = False
            s += _CN_DIGITS[digit] + unit
            started = True
    return s


def amount_to_cn(amount) -> str:
    """财务标准大写：叁佰伍拾元整 / 壹仟贰佰叁拾肆元伍角陆分。精确到分。"""
    v = _q2(abs(_d(amount)))
    neg = _d(amount) < 0
    yuan = int(v)
    jiao = int(v * 100) % 100 // 10
    fen = int(v * 100) % 10

    if yuan == 0:
        int_part = "零"
    else:
        segs = []
        n = yuan
        while n > 0:
            segs.append(n % 10000)
            n //= 10000
        parts = []
        for idx in range(len(segs) - 1, -1, -1):
            seg = segs[idx]
            if seg == 0:
                continue
            seg_cn = _four_digits_cn(seg)
            # 高段有值、本段不足四位时需补零（如 100200 → 壹拾万零贰佰）
            if parts and seg < 1000:
                seg_cn = "零" + seg_cn
            parts.append(seg_cn + _CN_BIGUNITS[idx])
        int_part = "".join(parts)

    out = int_part + "元"
    if jiao == 0 and fen == 0:
        out += "整"
    else:
        if jiao > 0:
            out += _CN_DIGITS[jiao] + "角"
            if fen > 0:
                out += _CN_DIGITS[fen] + "分"
            else:
                out += "整"
        else:
            # 零角有分：财务规范需带「零」（零元零伍分 / 壹拾元零伍分）
            out += "零" + _CN_DIGITS[fen] + "分"
    return ("负" if neg else "") + out


def amount_to_cn_colloquial(amount) -> str:
    """口语大写：三百五十元整。"""
    table = str.maketrans("壹贰叁肆伍陆柒捌玖拾佰仟", "一二三四五六七八九十百千")
    return amount_to_cn(amount).translate(table).replace("兆", "万亿")


_EN_ONES = ["", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT",
            "NINE", "TEN", "ELEVEN", "TWELVE", "THIRTEEN", "FOURTEEN", "FIFTEEN",
            "SIXTEEN", "SEVENTEEN", "EIGHTEEN", "NINETEEN"]
_EN_TENS = ["", "", "TWENTY", "THIRTY", "FORTY", "FIFTY", "SIXTY", "SEVENTY",
            "EIGHTY", "NINETY"]


def _three_en(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(_EN_ONES[n // 100] + " HUNDRED")
        n %= 100
        if n:
            parts.append("AND")
    if n >= 20:
        t = _EN_TENS[n // 10]
        if n % 10:
            t += "-" + _EN_ONES[n % 10]
        parts.append(t)
    elif n > 0:
        parts.append(_EN_ONES[n])
    return " ".join(parts)


def amount_to_en(amount) -> str:
    """英文大写（支票风格）：SAY TOTAL ... ONLY。"""
    v = _q2(abs(_d(amount)))
    yuan = int(v)
    cents = int(v * 100) % 100
    if yuan == 0:
        words = "ZERO"
    else:
        scales = [(10 ** 12, "TRILLION"), (10 ** 9, "BILLION"),
                  (10 ** 6, "MILLION"), (10 ** 3, "THOUSAND")]
        parts = []
        n = yuan
        for div, name in scales:
            if n >= div:
                parts.append(_three_en(n // div) + " " + name)
                n %= div
        if n:
            parts.append(_three_en(n))
        words = " ".join(parts)
    out = f"SAY TOTAL {words} YUAN"
    if cents:
        out += f" AND CENTS {_three_en(cents)}"
    return out + " ONLY"


_CN_REV = {c: i for i, c in enumerate("零壹贰叁肆伍陆柒捌玖")}
_CN_REV.update({c: i for i, c in enumerate("〇一二三四五六七八九")})
_CN_REV_UNIT = {"拾": 10, "十": 10, "佰": 100, "百": 100, "仟": 1000, "千": 1000}
_CN_REV_BIG = {"万": 10 ** 4, "亿": 10 ** 8, "兆": 10 ** 12}


def cn_to_amount(text: str):
    """大写金额反向解析为 Decimal；解析失败返回 None。支持财务/口语混写。"""
    if not text:
        return None
    t = re.sub(r"[人民币\s￥¥:：]", "", str(text)).replace("圆", "元").replace("正", "整")
    neg = t.startswith("负")
    t = t.lstrip("负")
    m = re.match(r"^(.*?元)?([零壹贰叁肆伍陆柒捌玖〇一二三四五六七八九]*角)?([零壹贰叁肆伍陆柒捌玖〇一二三四五六七八九]*分)?整?$", t)
    if not m or not any(m.groups()):
        return None
    int_s, jiao_s, fen_s = m.group(1) or "", m.group(2) or "", m.group(3) or ""

    def parse_int(s: str):
        s = s.rstrip("元")
        if not s:
            return 0
        total, section, number = 0, 0, 0
        for ch in s:
            if ch in _CN_REV:
                number = _CN_REV[ch]
            elif ch in _CN_REV_UNIT:
                unit = _CN_REV_UNIT[ch]
                section += (number if number else 1) * unit
                number = 0
            elif ch in _CN_REV_BIG:
                section += number
                if section == 0:
                    return None
                total += section * _CN_REV_BIG[ch]
                section, number = 0, 0
            else:
                return None
        return total + section + number

    yuan = parse_int(int_s)
    if yuan is None:
        return None
    jiao_s = jiao_s.lstrip("零〇")
    fen_s = fen_s.lstrip("零〇")
    jiao = _CN_REV.get(jiao_s[0], 0) if jiao_s else 0
    fen = _CN_REV.get(fen_s[0], 0) if fen_s else 0
    v = D(yuan) + D(jiao) / 10 + D(fen) / 100
    return -v if neg else v


# ===========================================================================
# 确定性核算引擎（Decimal，分位四舍五入；LLM 不参与算钱）
# ===========================================================================
def _row_qty(row: dict) -> Decimal:
    mode = row.get("mode") or "qty"
    if mode == "area":
        w, h = _d(row.get("width")), _d(row.get("height"))
        n = _d(row.get("qty"), "1")
        return _q2(w * h * (n if n else D(1)))
    return _d(row.get("qty"))


def _tier_price(row: dict, qty: Decimal) -> tuple[Decimal, str]:
    """阶梯报价：tiers=[{min,max,price}]，按数量匹配档位。返回(单价,命中说明)。"""
    tiers = row.get("tiers") or []
    valid = []
    for t in tiers:
        p = _d(t.get("price"), "-1")
        if p < 0:
            continue
        lo = _d(t.get("min"), "0")
        hi = _d(t.get("max"), "0")  # 0 = 不封顶
        valid.append((lo, hi, p))
    if not valid:
        return _d(row.get("price")), ""
    valid.sort(key=lambda x: x[0])
    for lo, hi, p in valid:
        if qty >= lo and (hi == 0 or qty <= hi):
            rng = f"{lo:g}~{'∞' if hi == 0 else format(hi, 'g')}"
            return p, f"阶梯 {rng} → {p:g}"
    # 数量未落入任何档位：取最低档单价并提示
    lo, hi, p = valid[0]
    return p, f"数量未匹配档位，按首档 {p:g}"


def compute_quote(payload: dict) -> dict:
    rows_in = payload.get("rows") or []
    default_tax = _d(payload.get("tax_rate"), "13") / 100
    rows_out = []
    sub_sum = D(0)
    tax_groups: dict[str, dict] = {}
    for i, r in enumerate(rows_in):
        qty = _row_qty(r)
        price, tier_note = _tier_price(r, qty)
        subtotal = _q2(qty * price)
        tax_rate = _d(r.get("tax_rate"), str(default_tax * 100)) / 100
        tax = _q2(subtotal * tax_rate)
        total = _q2(subtotal + tax)
        sub_sum += subtotal
        key = f"{float(tax_rate * 100):g}%"
        g = tax_groups.setdefault(key, {"rate": key, "base": D(0), "tax": D(0)})
        g["base"] += subtotal
        g["tax"] += tax
        rows_out.append({
            "idx": i + 1, "name": r.get("name", ""), "spec": r.get("spec", ""),
            "unit": r.get("unit", ""), "mode": r.get("mode") or "qty",
            "width": str(_d(r.get("width"))) if r.get("width") not in (None, "") else "",
            "height": str(_d(r.get("height"))) if r.get("height") not in (None, "") else "",
            "qty": str(qty), "price": str(price), "tier_note": tier_note,
            "subtotal": str(subtotal), "tax_rate": key,
            "tax": str(tax), "total": str(total),
        })
    tax_sum = sum((g["tax"] for g in tax_groups.values()), D(0))
    grand = _q2(sub_sum + tax_sum)
    groups = [{"rate": g["rate"], "base": str(_q2(g["base"])), "tax": str(_q2(g["tax"]))}
              for g in sorted(tax_groups.values(), key=lambda x: float(x["rate"].rstrip("%")))]
    budget = _d(payload.get("budget"), "0")
    over = grand > budget if budget > 0 else False
    return {
        "rows": rows_out,
        "subtotal": str(_q2(sub_sum)),
        "tax_total": str(_q2(tax_sum)),
        "grand_total": str(grand),
        "grand_cn": amount_to_cn(grand),
        "grand_cn_colloquial": amount_to_cn_colloquial(grand),
        "grand_en": amount_to_en(grand),
        "tax_groups": groups,
        "budget": str(budget) if budget > 0 else "",
        "over_budget": over,
        "over_amount": str(_q2(grand - budget)) if over else "0",
        "row_count": len(rows_out),
    }


# ===========================================================================
# 规则诊断引擎（配置化规则，热更新；6 大类 + 自定义规则）
# ===========================================================================
DEFAULT_RULES = {
    "max_row_amount": 0,       # 单行小计上限（0=不启用）
    "max_budget": 0,           # 总预算上限（0=不启用）
    "min_qty": "0.0001",       # 数量必须大于该值
    "dup_check": True,         # 重复物料检查
    "unit_suggest": {          # 单位语义建议（规则层兜底，LLM 做深度语义）
        "面粉": ["斤", "袋", "kg", "公斤"], "面条": ["斤", "袋", "kg", "公斤"],
        "大米": ["斤", "袋", "kg", "公斤"], "食用油": ["桶", "瓶", "升", "L"],
        "矿泉水": ["瓶", "箱", "件"], "打印纸": ["包", "箱", "张"],
        "亚克力板": ["张", "块", "平方米", "㎡"], "喷绘布": ["平方米", "㎡", "米"],
    },
}
_RULES = json.loads(json.dumps(DEFAULT_RULES))


def rule_diagnose(payload: dict, calc: dict) -> list[dict]:
    errs: list[dict] = []
    rows = payload.get("rows") or []
    calc_rows = calc["rows"]
    seen: dict[str, int] = {}

    def add(t, row, desc, sug, fix=None, severity="error"):
        errs.append({"type": t, "row": row, "description": desc,
                     "suggestion": sug, "fix": fix, "severity": severity,
                     "source": "rule"})

    for i, r in enumerate(rows):
        n = i + 1
        name = str(r.get("name") or "").strip()
        cr = calc_rows[i]
        qty = _d(cr["qty"])
        price = _d(cr["price"])
        sub = _d(cr["subtotal"])
        if not name:
            add("漏项", n, f"第{n}行物料名称为空", "补全物料名称，或删除该空行",
                {"action": "delete_row", "row": n})
            continue
        key = re.sub(r"\s+", "", name + "|" + str(r.get("spec") or ""))
        if _RULES.get("dup_check") and key in seen:
            add("重复物料", n, f"「{name}」与第{seen[key]}行名称规格相同，疑似重复录入",
                f"确认是否重复；如重复请删除第{n}行",
                {"action": "delete_row", "row": n}, severity="warning")
        else:
            seen.setdefault(key, n)
        if str(r.get("price") or "").strip() == "" and not (r.get("tiers") or []):
            add("价格为空", n, f"「{name}」单价为空", "补录单价（元）", None)
        elif price < 0:
            add("价格异常", n, f"「{name}」单价为负数 {price}", "单价应为正数", None)
        if qty <= _d(_RULES.get("min_qty", "0.0001")) - D("0.0001"):
            add("数量异常", n, f"「{name}」数量为 {qty}（≤0）", "数量应大于 0", None)
        if (r.get("mode") or "qty") == "area":
            if _d(r.get("width")) <= 0 or _d(r.get("height")) <= 0:
                add("尺寸不匹配", n, f"「{name}」按面积计价但宽/高缺失或为 0",
                    "补全宽、高（米）", None)
        unit = str(r.get("unit") or "").strip()
        for kw, units in (_RULES.get("unit_suggest") or {}).items():
            if kw in name and unit and unit not in units:
                add("单位错误", n, f"「{name}」单位为「{unit}」，常规应为 {'/'.join(units)}",
                    f"建议改为「{units[0]}」",
                    {"action": "set_unit", "row": n, "value": units[0]},
                    severity="warning")
                break
        if not unit:
            add("单位错误", n, f"「{name}」单位为空", "补全计量单位", None,
                severity="warning")
        lim = _d(_RULES.get("max_row_amount", 0))
        if lim > 0 and sub > lim:
            add("自定义规则", n, f"「{name}」小计 {sub} 超过单行上限 {lim}",
                "拆分采购或复核数量单价", None, severity="warning")

    # 声明合计 vs 实算合计
    declared = payload.get("declared_total")
    if declared not in (None, ""):
        dv = _d(declared)
        real = _d(calc["grand_total"])
        if abs(dv - real) > CENT:
            add("合计不一致", 0, f"清单声明合计 {dv} 与逐行实算 {real} 不符（差 {_q2(dv - real)}）",
                f"以实算为准更新合计为 {real}",
                {"action": "sync_total", "value": str(real)})
    # 大小写一致性
    cn_input = str(payload.get("amount_cn") or "").strip()
    if cn_input:
        rev = cn_to_amount(cn_input)
        real = _d(calc["grand_total"])
        if rev is None:
            add("大小写不一致", 0, f"大写金额「{cn_input}」无法解析", "使用标准财务大写格式",
                {"action": "sync_cn", "value": calc["grand_cn"]}, severity="warning")
        elif abs(rev - real) > CENT:
            add("大小写不一致", 0,
                f"大写「{cn_input}」= {rev}，与价税合计 {real} 不符",
                f"同步大写为「{calc['grand_cn']}」",
                {"action": "sync_cn", "value": calc["grand_cn"]})
    # 税点
    if _d(calc["tax_total"]) == 0 and _d(calc["subtotal"]) > 0:
        add("税点错误", 0, "整单税额为 0，税点可能未设置",
            "确认是否免税；如应税请设置税率（默认13%）",
            {"action": "set_tax", "value": "13"}, severity="warning")
    # 预算
    mb = _d(_RULES.get("max_budget", 0))
    if mb > 0 and _d(calc["grand_total"]) > mb:
        add("预算超支", 0, f"价税合计 {calc['grand_total']} 超过规则预算上限 {mb}",
            "压缩数量/单价或申请追加预算", None, severity="warning")
    if calc["over_budget"]:
        add("预算超支", 0,
            f"价税合计 {calc['grand_total']} 超出预算 {calc['budget']}（超 {calc['over_amount']}）",
            "压缩采购规模或调整预算", None, severity="warning")
    return errs


# ===========================================================================
# 一键修复（确定性动作，人确认后执行）
# ===========================================================================
def apply_fixes(payload: dict, actions: list[dict]) -> dict:
    rows = [dict(r) for r in (payload.get("rows") or [])]
    out = dict(payload)
    deleted = set()
    applied = []
    for a in actions:
        act = a.get("action")
        n = int(a.get("row") or 0)
        if act == "delete_row" and 1 <= n <= len(rows):
            deleted.add(n - 1)
            applied.append(f"删除第{n}行")
        elif act == "set_unit" and 1 <= n <= len(rows):
            rows[n - 1]["unit"] = a.get("value", "")
            applied.append(f"第{n}行单位→{a.get('value')}")
        elif act == "set_price" and 1 <= n <= len(rows):
            rows[n - 1]["price"] = a.get("value", "")
            applied.append(f"第{n}行单价→{a.get('value')}")
        elif act == "set_qty" and 1 <= n <= len(rows):
            rows[n - 1]["qty"] = a.get("value", "")
            applied.append(f"第{n}行数量→{a.get('value')}")
        elif act == "sync_cn":
            out["amount_cn"] = a.get("value", "")
            applied.append("同步大写金额")
        elif act == "sync_total":
            out["declared_total"] = a.get("value", "")
            applied.append("同步声明合计")
        elif act == "set_tax":
            out["tax_rate"] = a.get("value", "13")
            applied.append(f"整单税率→{a.get('value')}%")
    out["rows"] = [r for i, r in enumerate(rows) if i not in deleted]
    out["applied"] = applied
    return out


# ===========================================================================
# qwen4-max 语义级深度诊断（只诊断不算钱）+ 核算复核
# ===========================================================================
_DIAG_SYSTEM = (
    "你是物料报价审核助手，检查物料清单的错漏。只返回JSON："
    '{"error_count":0,"errors":[{"type":"漏项/价格为空/数量异常/大小写不一致/税点错误/'
    '单位错误/价格异常/配套遗漏/重复物料","row":2,"description":"问题描述",'
    '"suggestion":"修改建议"}],"pass":true}\n'
    "row 为物料行号（1起），整单级问题 row=0。常见错漏：物料遗漏、单价为空、数量为0、"
    "尺寸不匹配、大小写金额不符、税点未计算、重复物料、单位错误。\n"
    "还要做语义级深度排查：1)单位与物料是否匹配（如面粉论个）；2)单价是否明显偏离市场常规"
    "（如打印纸500元/张）；3)根据物料组合推断常见配套遗漏（如买面条缺酱料/打包盒，"
    "买展板缺支架）。配套遗漏与价格偏离用 severity=warning，硬错误用 severity=error。"
    "注意口径：给定的「系统实算」金额与税率是确定性引擎的准确结果，不得质疑其算术；"
    "「用户填写合计/大写」若为(未填)则不算错漏；税率0%只提示一次，不要重复报税点问题。"
    "每条错误附 severity 字段。不要重新计算金额，金额以给定实算结果为准。"
    "最多输出12条最重要的问题，description≤60字，suggestion≤40字。"
)

_VERIFY_SYSTEM = (
    "你是报价核算复核员。给定逐行物料与系统实算结果，检查每行小计=数量×单价、"
    "税额=小计×税率、价税合计=不含税+税额是否自洽。只返回JSON："
    '{"consistent":true,"issues":[{"row":1,"description":"..."}],"comment":"一句话复核结论"}'
    "。金额已按分位四舍五入，±0.01内视为一致。不要输出计算过程。"
)


def _rows_brief(payload: dict, calc: dict) -> str:
    lines = []
    for r, cr in zip(payload.get("rows") or [], calc["rows"]):
        mode = "面积计价" if cr["mode"] == "area" else "数量计价"
        dims = f" 宽{cr['width']}m×高{cr['height']}m" if cr["mode"] == "area" else ""
        tier = f" 阶梯:{json.dumps(r.get('tiers'), ensure_ascii=False)}" if r.get("tiers") else ""
        lines.append(
            f"{cr['idx']}. {cr['name'] or '(名称为空)'} 规格:{cr['spec'] or '-'} "
            f"单位:{cr['unit'] or '(空)'} {mode}{dims} 数量:{cr['qty']} 单价:{cr['price']}元 "
            f"小计:{cr['subtotal']}元 税率:{cr['tax_rate']}{tier}")
    return "\n".join(lines)


async def llm_diagnose(payload: dict, calc: dict) -> dict:
    _DEBUG["diag_calls"] += 1
    user = (
        f"物料清单：\n{_rows_brief(payload, calc)}\n"
        f"系统实算：不含税合计{calc['subtotal']}元，税额{calc['tax_total']}元，"
        f"价税合计{calc['grand_total']}元，标准大写「{calc['grand_cn']}」。\n"
        f"用户填写合计：{payload.get('declared_total') or '(未填)'}，"
        f"用户填写大写：{payload.get('amount_cn') or '(未填)'}，"
        f"整单默认税率：{payload.get('tax_rate', '13')}%，"
        f"预算：{payload.get('budget') or '(未设)'}，"
        f"使用场景：{payload.get('scene') or '通用采购'}。"
    )
    res = await _qwen_json(_DIAG_SYSTEM, user, timeout_s=90)
    if not res:
        return {"available": False, "errors": [],
                "note": "qwen4-max 暂不可用，已降级为规则引擎诊断（结果仍有效）"}
    errs = []
    for e in (res.get("errors") or [])[:12]:
        errs.append({"type": str(e.get("type", "语义提示"))[:20],
                     "row": int(e.get("row") or 0),
                     "description": str(e.get("description", ""))[:120],
                     "suggestion": str(e.get("suggestion", ""))[:80],
                     "severity": e.get("severity") or ("warning" if e.get("type") in ("配套遗漏", "价格异常") else "error"),
                     "fix": None, "source": "ai"})
    return {"available": True, "errors": errs, "pass": bool(res.get("pass", not errs))}


async def llm_verify(payload: dict, calc: dict) -> dict:
    _DEBUG["verify_calls"] += 1
    user = (
        f"逐行数据：\n{_rows_brief(payload, calc)}\n"
        f"系统合计：不含税{calc['subtotal']} 税额{calc['tax_total']} "
        f"价税合计{calc['grand_total']} 大写{calc['grand_cn']}\n"
        f"分税率税额：{json.dumps(calc['tax_groups'], ensure_ascii=False)}"
    )
    res = await _qwen_json(_VERIFY_SYSTEM, user, timeout_s=60, max_tokens=6000)
    if not res:
        return {"available": False, "consistent": None,
                "comment": "qwen4-max 复核暂不可用；确定性 Decimal 引擎结果为准"}
    return {"available": True, "consistent": bool(res.get("consistent", True)),
            "issues": res.get("issues") or [],
            "comment": str(res.get("comment", ""))[:200]}


async def llm_remark(payload: dict, calc: dict) -> str:
    """报价说明生成（备注栏专业文案）。失败降级为固定模板。"""
    user = (f"场景：{payload.get('scene') or '通用采购'}；共{calc['row_count']}项物料，"
            f"价税合计{calc['grand_total']}元（{calc['grand_cn']}），"
            f"税率分组：{json.dumps(calc['tax_groups'], ensure_ascii=False)}。"
            "请写一段80字以内的报价单备注说明：含报价有效期提示、价格含税费口径、"
            "结算方式建议。只输出备注正文。")
    raw = await _qwen_json(
        '你是商务报价文案助手。只返回JSON：{"remark":"备注正文"}', user,
        timeout_s=45, max_tokens=6000)
    if raw and raw.get("remark"):
        return str(raw["remark"])[:200]
    return ("本报价为含税报价，税额按各行适用税率分项计算；报价有效期以单据标注为准，"
            "逾期请重新询价。结算方式与付款节点以双方合同约定为准。")


# ===========================================================================
# 审计：EventLog 落库（人决策·AI执行·可追溯）
# ===========================================================================
async def _audit(action: str, detail: str, operator: str = "用户（SPU决策人）",
                 severity: str = "success") -> bool:
    try:
        from empire.common.db import SessionLocal, EventLog
        rec = {"ts": datetime.now().isoformat(timespec="seconds"), "order": "#27",
               "action": action, "detail": detail[:500], "operator": operator}
        async with SessionLocal() as s:
            s.add(EventLog(
                event_id=uuid.uuid4().hex[:64], event_type="com.saig.quote27",
                short_type="quote27.decision", source="quote_engine",
                subject="#27", severity=severity, module="store", label=action[:60],
                data_json=json.dumps(rec, ensure_ascii=False), raw_json="{}"))
            await s.commit()
        return True
    except Exception as e:
        log.warning("quote27 audit failed: %s", str(e)[:150])
        return False


# ===========================================================================
# 4 套场景模板（小店采购/文创打样/活动预算/工程零星）
# ===========================================================================
TEMPLATES = {
    "shop": {
        "name": "小店采购", "company": "巷口好物小店", "tax_rate": "13",
        "scene": "小店备料采购（联动#18语音记账）", "budget": "2000",
        "remark_hint": "食材类物料注意保质期与冷链要求",
        "rows": [
            {"name": "高筋面粉", "spec": "25kg/袋", "unit": "袋", "qty": "4", "price": "115"},
            {"name": "鲜面条", "spec": "当日鲜制", "unit": "斤", "qty": "30", "price": "5"},
            {"name": "牛肉酱料", "spec": "500g/瓶", "unit": "瓶", "qty": "12", "price": "18"},
            {"name": "打包盒", "spec": "750ml 食品级", "unit": "个", "qty": "500", "price": "0.45"},
        ],
    },
    "culture": {
        "name": "文创打样", "company": "Mark印文创工作室", "tax_rate": "13",
        "scene": "文创产品打样核算（联动#22文创图案）", "budget": "3000",
        "remark_hint": "打样费量产后按约定抵扣",
        "rows": [
            {"name": "帆布袋坯布", "spec": "12安 35×40cm", "unit": "个", "qty": "150", "price": "10",
             "tiers": [{"min": "0", "max": "100", "price": "10"},
                        {"min": "101", "max": "500", "price": "8"},
                        {"min": "501", "max": "0", "price": "6.5"}]},
            {"name": "丝网印刷加工费", "spec": "单色双面", "unit": "件", "qty": "150", "price": "3.5"},
            {"name": "亚克力展示牌", "spec": "3mm 透明", "unit": "㎡", "mode": "area",
             "width": "0.3", "height": "0.4", "qty": "20", "price": "85", "tax_rate": "6"},
            {"name": "OPP包装袋", "spec": "自粘 40×50", "unit": "个", "qty": "200", "price": "0.12"},
        ],
    },
    "event": {
        "name": "活动预算", "company": "文化市集运营组", "tax_rate": "6",
        "scene": "活动物料预算（联动#24活动策划）", "budget": "8000",
        "remark_hint": "超支自动预警，追加预算需主办方审批",
        "rows": [
            {"name": "主背景喷绘", "spec": "户外写真", "unit": "㎡", "mode": "area",
             "width": "6", "height": "3", "qty": "1", "price": "28"},
            {"name": "折叠桌", "spec": "1.8m", "unit": "张", "qty": "20", "price": "45"},
            {"name": "矿泉水", "spec": "550ml×24/箱", "unit": "箱", "qty": "15", "price": "32"},
            {"name": "工作证+挂绳", "spec": "PVC 定制", "unit": "套", "qty": "60", "price": "3.8"},
            {"name": "指引KT板", "spec": "5mm 覆膜", "unit": "块", "qty": "12", "price": "22"},
        ],
    },
    "engineering": {
        "name": "工程零星", "company": "零星工程服务队", "tax_rate": "9",
        "scene": "工程零星物料与人工", "budget": "5000",
        "remark_hint": "工程量按现场实测结算，多退少补",
        "rows": [
            {"name": "PVC线管", "spec": "Φ20 中型", "unit": "米", "qty": "120", "price": "2.6"},
            {"name": "电线", "spec": "BV2.5 国标", "unit": "米", "qty": "300", "price": "1.9"},
            {"name": "乳胶漆", "spec": "18L 净味", "unit": "桶", "qty": "3", "price": "380"},
            {"name": "零星人工", "spec": "水电工", "unit": "工日", "qty": "4", "price": "350", "tax_rate": "0"},
        ],
    },
}


# ===========================================================================
# API：页面 / 引擎 / 核算 / 大写 / 诊断 / 修复 / 规则 / 模板
# ===========================================================================
@router.get("/quote27", response_class=HTMLResponse)
async def quote_page():
    if not os.path.exists(FRONTEND_PAGE):
        raise HTTPException(503, "前端页面未部署")
    return FileResponse(FRONTEND_PAGE, media_type="text/html; charset=utf-8")


@router.get("/api/quote/engine")
async def engine():
    return {"ok": True, "configured": bool(QWEN_KEY), "text_model": QWEN_MODEL,
            "image_model": IMG_MODEL, "debug": _DEBUG,
            "rules": _RULES, "templates": list(TEMPLATES.keys())}


@router.get("/api/quote/templates")
async def templates():
    return {"templates": TEMPLATES}


@router.post("/api/quote/calc")
async def calc(payload: dict):
    c = compute_quote(payload)
    return {"ok": True, "calc": c}


@router.post("/api/quote/amount")
async def amount_api(body: dict):
    """大小写联动：数字→三种大写；或大写→反向解析校验。"""
    if body.get("amount") not in (None, ""):
        v = _q2(_d(body["amount"]))
        return {"ok": True, "amount": str(v), "cn": amount_to_cn(v),
                "colloquial": amount_to_cn_colloquial(v), "english": amount_to_en(v)}
    cn = str(body.get("cn") or "")
    rev = cn_to_amount(cn)
    if rev is None:
        return {"ok": False, "error": "大写金额无法解析，请使用标准财务格式"}
    expect = body.get("expect")
    match = None
    if expect not in (None, ""):
        match = abs(rev - _d(expect)) <= CENT
    return {"ok": True, "amount": str(_q2(rev)), "match": match,
            "standard_cn": amount_to_cn(rev)}


@router.post("/api/quote/diagnose")
async def diagnose(payload: dict):
    """规则引擎 + qwen4-max 语义诊断 + 核算复核，三路并行。"""
    c = compute_quote(payload)
    rule_errs = rule_diagnose(payload, c)
    ai_task = llm_diagnose(payload, c)
    verify_task = llm_verify(payload, c)
    ai, verify = await asyncio.gather(ai_task, verify_task)
    # 合并去重：AI 与规则同行同类型只保留规则版（带一键修复动作）
    seen = {(e["row"], e["type"]) for e in rule_errs}
    merged = list(rule_errs)
    for e in ai["errors"]:
        # 行级错漏以规则层为准（避免AI把同问题换行号/换类型重复报）
        if e["row"] > 0 and any(r["row"] == e["row"] and r["severity"] == "error" for r in rule_errs):
            continue
        if (e["row"], e["type"]) not in seen:
            merged.append(e)
            seen.add((e["row"], e["type"]))
    error_n = sum(1 for e in merged if e["severity"] == "error")
    warn_n = len(merged) - error_n
    await _audit("错漏诊断", f"{c['row_count']}行 合计{c['grand_total']} "
                 f"错误{error_n} 提醒{warn_n} AI可用={ai['available']} "
                 f"复核一致={verify.get('consistent')}",
                 operator="AI执行层（qwen4-max+规则引擎）")
    return {"ok": True, "calc": c, "errors": merged, "error_count": error_n,
            "warning_count": warn_n, "pass": error_n == 0,
            "ai": {"available": ai["available"], "note": ai.get("note", "")},
            "verify": verify}


@router.post("/api/quote/fix")
async def fix(body: dict):
    payload = body.get("payload") or {}
    actions = body.get("actions") or []
    out = apply_fixes(payload, actions)
    c = compute_quote(out)
    out["amount_cn"] = c["grand_cn"]
    out["declared_total"] = c["grand_total"]
    await _audit("一键修复", "；".join(out.get("applied") or []) or "无动作",
                 operator="用户确认 → AI执行")
    return {"ok": True, "payload": out, "calc": compute_quote(out),
            "applied": out.get("applied", [])}


@router.post("/api/quote/batch")
async def batch_op(body: dict):
    """批量快捷操作：加价/折扣/取整。op=markup|discount|round，value 为百分比或取整位。"""
    payload = dict(body.get("payload") or {})
    rows = [dict(r) for r in payload.get("rows") or []]
    op = body.get("op")
    value = _d(body.get("value"), "0")
    if op in ("markup", "discount"):
        factor = (1 + value / 100) if op == "markup" else (value / 10)  # 折扣按"9折"=9
        if op == "discount" and value > 10:  # 兼容输入90表示90%
            factor = value / 100
        for r in rows:
            if str(r.get("price") or "").strip():
                r["price"] = str(_q2(_d(r["price"]) * factor))
            if r.get("tiers"):
                r["tiers"] = [dict(t, price=str(_q2(_d(t.get("price")) * factor)))
                              for t in r["tiers"]]
    elif op == "round":
        # 全单合计向上取整到指定单位（10/100/1000），差额摊到最后一行单价
        unit = value if value > 0 else D(100)
        c = compute_quote(dict(payload, rows=rows))
        grand = _d(c["grand_total"])
        target = (grand / unit).to_integral_value(rounding="ROUND_CEILING") * unit
        diff = target - grand
        if rows and diff != 0:
            last = rows[-1]
            qty = _row_qty(last)
            if qty > 0:
                tax = _d(last.get("tax_rate"), str(payload.get("tax_rate", "13"))) / 100
                last["price"] = str(_q2(_d(last.get("price")) + diff / (qty * (1 + tax))))
    else:
        raise HTTPException(400, "op 须为 markup/discount/round")
    payload["rows"] = rows
    c = compute_quote(payload)
    payload["amount_cn"] = c["grand_cn"]
    payload["declared_total"] = c["grand_total"]
    await _audit("批量操作", f"{op} value={value} 新合计{c['grand_total']}",
                 operator="用户确认 → AI执行")
    return {"ok": True, "payload": payload, "calc": c}


@router.get("/api/quote/rules")
async def get_rules():
    return {"rules": _RULES}


@router.post("/api/quote/rules")
async def set_rules(body: dict):
    for k in ("max_row_amount", "max_budget", "min_qty", "dup_check", "unit_suggest"):
        if k in body:
            _RULES[k] = body[k]
    await _audit("规则热更新", json.dumps({k: body[k] for k in body if k in _RULES},
                                    ensure_ascii=False)[:200])
    return {"ok": True, "rules": _RULES}


@router.get("/api/quote/audit")
async def audit_list(limit: int = 20):
    rows = []
    try:
        from empire.common.db import SessionLocal, EventLog
        from sqlalchemy import select, desc
        async with SessionLocal() as s:
            res = await s.execute(select(EventLog)
                                  .where(EventLog.event_type == "com.saig.quote27")
                                  .order_by(desc(EventLog.id)).limit(min(limit, 100)))
            for r in res.scalars():
                try:
                    d = json.loads(r.data_json or "{}")
                except Exception:
                    d = {}
                rows.append({"ts": d.get("ts", ""), "action": r.label,
                             "detail": d.get("detail", ""),
                             "operator": d.get("operator", "")})
    except Exception as e:
        log.warning("audit list failed: %s", str(e)[:150])
    return {"ok": True, "records": rows}


# ===========================================================================
# Excel：导入解析 / 结果导出 / 导入模板下载（openpyxl，本地解析不上传云端）
# ===========================================================================
_XL_HEADERS = ["物料名称", "规格", "单位", "数量", "单价", "计价方式", "宽(m)", "高(m)", "税率%"]
_XL_ALIAS = {
    "物料名称": ["名称", "物料", "品名", "材料名称", "物料名称"],
    "规格": ["规格", "型号", "规格型号"],
    "单位": ["单位"],
    "数量": ["数量", "数目", "采购数量"],
    "单价": ["单价", "单价(元)", "价格", "单价（元）"],
    "计价方式": ["计价方式", "计价模式"],
    "宽(m)": ["宽", "宽(m)", "宽度"],
    "高(m)": ["高", "高(m)", "高度"],
    "税率%": ["税率", "税率%", "税点"],
}


def _parse_sheet(ws) -> list[dict]:
    rows_raw = list(ws.iter_rows(values_only=True))
    if not rows_raw:
        return []
    # 找表头行（前5行内命中≥3个别名）
    header_idx, col_map = -1, {}
    for hi, raw in enumerate(rows_raw[:5]):
        cells = [str(c).strip() if c is not None else "" for c in raw]
        cm = {}
        for std, aliases in _XL_ALIAS.items():
            for ci, cell in enumerate(cells):
                if cell in aliases:
                    cm[std] = ci
                    break
        if len(cm) >= 3:
            header_idx, col_map = hi, cm
            break
    if header_idx < 0:
        # 无表头：按固定列序 名称/规格/单位/数量/单价
        col_map = {"物料名称": 0, "规格": 1, "单位": 2, "数量": 3, "单价": 4}
        header_idx = -1

    def cell(raw, std):
        ci = col_map.get(std)
        if ci is None or ci >= len(raw) or raw[ci] is None:
            return ""
        return str(raw[ci]).strip()

    out = []
    for raw in rows_raw[header_idx + 1:]:
        name = cell(raw, "物料名称")
        qty, price = cell(raw, "数量"), cell(raw, "单价")
        if not name and not qty and not price:
            continue
        mode = "area" if cell(raw, "计价方式") in ("面积", "area", "按面积") else "qty"
        row = {"name": name, "spec": cell(raw, "规格"), "unit": cell(raw, "单位"),
               "qty": qty, "price": price, "mode": mode}
        if mode == "area":
            row["width"], row["height"] = cell(raw, "宽(m)"), cell(raw, "高(m)")
        tr = cell(raw, "税率%")
        if tr:
            row["tax_rate"] = tr.rstrip("%％")
        out.append(row)
    return out


@router.post("/api/quote/import")
async def import_excel(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(400, "文件超过8MB")
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        rows = _parse_sheet(wb.worksheets[0])
        wb.close()
    except Exception as e:
        raise HTTPException(400, f"Excel解析失败：{str(e)[:100]}")
    if not rows:
        raise HTTPException(400, "未识别到物料行，请使用标准表头：物料名称/规格/单位/数量/单价")
    await _audit("Excel导入", f"{file.filename} 解析{len(rows)}行")
    return {"ok": True, "rows": rows[:500], "count": len(rows)}


def _build_export_xlsx(payload: dict, calc: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    wb = Workbook()
    ws = wb.active
    ws.title = "报价核算"
    blue = "2B579A"
    thin = Border(*[Side(style="thin", color="D0D7E2")] * 4)
    ws.merge_cells("A1:I1")
    ws["A1"] = payload.get("company") or "物料报价核算单"
    ws["A1"].font = Font(size=16, bold=True, color=blue)
    ws["A2"] = f"报价编号：{payload.get('quote_no', '')}    日期：{datetime.now():%Y-%m-%d}    税率口径：分项税率"
    ws["A2"].font = Font(size=9, color="64748B")
    headers = ["序号", "物料名称", "规格", "单位", "数量", "单价(元)", "小计(元)", "税率", "税额(元)"]
    ws.append(headers)
    for c in ws[3]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=blue)
        c.alignment = Alignment(horizontal="center")
        c.border = thin
    for r in calc["rows"]:
        ws.append([r["idx"], r["name"], r["spec"], r["unit"], float(r["qty"]),
                   float(r["price"]), float(r["subtotal"]), r["tax_rate"], float(r["tax"])])
    for row in ws.iter_rows(min_row=4, max_row=3 + len(calc["rows"])):
        for c in row:
            c.border = thin
    n = 4 + len(calc["rows"])
    ws.append([])
    summary = [("不含税合计", calc["subtotal"]), ("税额合计", calc["tax_total"]),
               ("价税合计", calc["grand_total"]), ("大写金额", calc["grand_cn"])]
    for label, val in summary:
        ws.append(["", "", "", "", "", "", label, val, ""])
        ws.cell(row=ws.max_row, column=7).font = Font(bold=True)
    for g in calc["tax_groups"]:
        ws.append(["", "", "", "", "", "", f"其中{g['rate']}税额", g["tax"], f"计税基数{g['base']}"])
    ws.append([])
    ws.append(["AI生成辅助，最终报价以人工审核为准"])
    ws.cell(row=ws.max_row, column=1).font = Font(size=9, color="94A3B8", italic=True)
    widths = [6, 24, 18, 8, 10, 12, 12, 8, 12]
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@router.post("/api/quote/export/excel")
async def export_excel(payload: dict):
    c = compute_quote(payload)
    data = _build_export_xlsx(payload, c)
    await _audit("导出Excel", f"{c['row_count']}行 价税合计{c['grand_total']}")
    fname = f"quote_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/api/quote/import/template")
async def import_template():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "物料清单"
    ws.append(_XL_HEADERS)
    ws.append(["高筋面粉", "25kg/袋", "袋", 4, 115, "数量", "", "", ""])
    ws.append(["喷绘布", "户外写真", "㎡", 1, 28, "面积", 6, 3, 6])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="quote_import_template.xlsx"'})


# ===========================================================================
# A4 印刷级报价单 PDF（reportlab；水印/盖章位/大写/分项税额/自动分页）
# ===========================================================================
def _pdf_font() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    try:
        pdfmetrics.getFont("STSong-Light")
    except KeyError:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _build_quote_pdf(payload: dict, calc: dict, remark: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.pdfgen import canvas as pdfcanvas

    F = _pdf_font()
    BLUE = colors.HexColor("#2B579A")
    RED = colors.HexColor("#C82E2E")
    INK = colors.HexColor("#1E293B")
    GRAY = colors.HexColor("#64748B")
    LINE = colors.HexColor("#D0D7E2")
    ZEBRA = colors.HexColor("#F7F9FC")

    W, H = A4
    ML, MR, MT, MB = 16 * mm, 16 * mm, 18 * mm, 18 * mm
    buf = io.BytesIO()
    cv = pdfcanvas.Canvas(buf, pagesize=A4)
    cv.setTitle("物料报价单")

    company = str(payload.get("company") or "报价单位")[:40]
    quote_no = str(payload.get("quote_no") or f"BJ{datetime.now():%Y%m%d%H%M%S}")[:30]
    date_s = str(payload.get("date") or f"{datetime.now():%Y-%m-%d}")
    valid_days = int(_d(payload.get("valid_days"), "7"))
    contact = str(payload.get("contact") or "")[:40]
    customer = str(payload.get("customer") or "")[:40]

    page_no = [0]

    def watermark():
        cv.saveState()
        cv.setFont(F, 26)
        cv.setFillColor(colors.Color(0.42, 0.47, 0.55, alpha=0.08))
        cv.translate(W / 2, H / 2)
        cv.rotate(35)
        for dy in (-120, 0, 120):
            cv.drawCentredString(0, dy, "AI生成辅助 最终报价以人工审核为准")
        cv.restoreState()

    def header(first: bool):
        page_no[0] += 1
        watermark()
        cv.setFillColor(BLUE)
        cv.rect(0, H - 6 * mm, W, 6 * mm, stroke=0, fill=1)
        y = H - MT
        if first:
            deco = os.path.join(ASSET_DIR, "header.png")
            if os.path.exists(deco):
                from reportlab.lib.utils import ImageReader
                band_h = 14 * mm
                cv.drawImage(ImageReader(deco), ML, y - band_h + 4 * mm,
                             width=W - ML - MR, height=band_h,
                             preserveAspectRatio=False, mask="auto")
                y -= band_h + 2 * mm
            cv.setFont(F, 20)
            cv.setFillColor(BLUE)
            cv.drawString(ML, y, company)
            cv.setFont(F, 11)
            cv.setFillColor(INK)
            cv.drawRightString(W - MR, y + 2, "物料报价单")
            y -= 7 * mm
            cv.setFont(F, 8.5)
            cv.setFillColor(GRAY)
            cv.drawString(ML, y, f"报价编号：{quote_no}")
            cv.drawString(ML + 70 * mm, y, f"报价日期：{date_s}")
            cv.drawRightString(W - MR, y, f"有效期至：{(datetime.now() + timedelta(days=valid_days)):%Y-%m-%d}")
            y -= 5.5 * mm
            if customer:
                cv.drawString(ML, y, f"致：{customer}")
                y -= 5.5 * mm
            cv.setStrokeColor(BLUE)
            cv.setLineWidth(1.2)
            cv.line(ML, y, W - MR, y)
            y -= 4 * mm
        else:
            cv.setFont(F, 9)
            cv.setFillColor(GRAY)
            cv.drawString(ML, y, f"{company} · 物料报价单（续页） 编号 {quote_no}")
            y -= 5 * mm
        return y

    # 明细表列：序号/名称/规格/单位/数量/单价/小计/税率
    col_w = [10, 46, 32, 12, 16, 18, 20, 14]  # mm，总168 ≈ A4-32mm
    scale = (W - ML - MR) / (sum(col_w) * mm)
    col_w = [w * mm * scale for w in col_w]
    xs = [ML]
    for w in col_w[:-1]:
        xs.append(xs[-1] + w)
    heads = ["序号", "物料名称", "规格", "单位", "数量", "单价(元)", "小计(元)", "税率"]
    RH = 7.2 * mm

    def table_head(y):
        cv.setFillColor(BLUE)
        cv.rect(ML, y - RH, W - ML - MR, RH, stroke=0, fill=1)
        cv.setFillColor(colors.white)
        cv.setFont(F, 8.5)
        for i, h in enumerate(heads):
            cv.drawString(xs[i] + 1.5 * mm, y - RH + 2.4 * mm, h)
        return y - RH

    def fmt_num(s):
        v = _d(s)
        return f"{v:,.2f}"

    y = header(True)
    y = table_head(y)
    cv.setFont(F, 8.5)
    for ri, r in enumerate(calc["rows"]):
        if y - RH < MB + 40 * mm:  # 预留合计区，自动分页
            cv.setFont(F, 7.5)
            cv.setFillColor(GRAY)
            cv.drawCentredString(W / 2, MB - 6 * mm, f"第 {page_no[0]} 页 · AI生成辅助，最终报价以人工审核为准")
            cv.showPage()
            y = header(False)
            y = table_head(y)
            cv.setFont(F, 8.5)
        if ri % 2 == 1:
            cv.setFillColor(ZEBRA)
            cv.rect(ML, y - RH, W - ML - MR, RH, stroke=0, fill=1)
        cv.setFillColor(INK)
        name = r["name"] or "—"
        spec = r["spec"] or "—"
        qty_s = fmt_num(r["qty"]) if r["mode"] == "area" else f"{_d(r['qty']):g}"
        if r["mode"] == "area":
            spec = (spec + f" {r['width']}×{r['height']}m").strip("— ")
        vals = [str(r["idx"]), name[:14], spec[:11], r["unit"] or "—",
                qty_s, fmt_num(r["price"]), fmt_num(r["subtotal"]), r["tax_rate"]]
        for i, v in enumerate(vals):
            if i >= 4:
                cv.drawRightString(xs[i] + col_w[i] - 1.5 * mm, y - RH + 2.4 * mm, v)
            else:
                cv.drawString(xs[i] + 1.5 * mm, y - RH + 2.4 * mm, v)
        cv.setStrokeColor(LINE)
        cv.setLineWidth(0.4)
        cv.line(ML, y - RH, W - MR, y - RH)
        y -= RH

    # 合计区
    y -= 3 * mm
    cv.setStrokeColor(BLUE)
    cv.setLineWidth(0.8)
    cv.line(ML, y, W - MR, y)
    y -= 6 * mm
    right_x = W - MR
    def sum_line(label, val, bold=False, color=INK, size=9.5):
        nonlocal y
        cv.setFont(F, size)
        cv.setFillColor(color)
        cv.drawString(ML + 90 * mm, y, label)
        cv.drawRightString(right_x, y, val)
        y -= 5.5 * mm
    sum_line("不含税合计：", f"¥ {fmt_num(calc['subtotal'])}")
    for g in calc["tax_groups"]:
        sum_line(f"  税额（{g['rate']}，基数 {fmt_num(g['base'])}）：", f"¥ {fmt_num(g['tax'])}", color=GRAY, size=8.5)
    sum_line("税额合计：", f"¥ {fmt_num(calc['tax_total'])}")
    sum_line("价税合计：", f"¥ {fmt_num(calc['grand_total'])}", bold=True, color=BLUE, size=12)
    y -= 1 * mm
    cv.setFont(F, 9.5)
    cv.setFillColor(INK)
    cv.drawString(ML, y, f"大写金额：{calc['grand_cn']}")
    y -= 5 * mm
    if calc.get("over_budget"):
        cv.setFillColor(RED)
        cv.setFont(F, 8.5)
        cv.drawString(ML, y, f"▲ 预算预警：超出预算 ¥{fmt_num(calc['budget'])} 共 ¥{fmt_num(calc['over_amount'])}，请人工审批")
        y -= 5 * mm

    # 备注 + 盖章位
    y -= 3 * mm
    cv.setFillColor(GRAY)
    cv.setFont(F, 8.5)
    cv.drawString(ML, y, "备注说明：")
    y -= 4.5 * mm
    cv.setFillColor(INK)
    # 备注按宽度折行
    max_chars = 52
    text = remark or ""
    for i in range(0, min(len(text), 260), max_chars):
        cv.drawString(ML, y, text[i:i + max_chars])
        y -= 4.5 * mm
    if contact:
        cv.drawString(ML, y, f"联系人：{contact}")
        y -= 4.5 * mm

    # 右下角盖章位
    seal_x, seal_y, seal_r = W - MR - 24 * mm, MB + 20 * mm, 17 * mm
    cv.setStrokeColor(colors.HexColor("#C82E2E"))
    cv.setDash(3, 3)
    cv.setLineWidth(0.8)
    cv.circle(seal_x, seal_y, seal_r, stroke=1, fill=0)
    cv.setDash()
    cv.setFont(F, 8)
    cv.setFillColor(colors.HexColor("#C82E2E"))
    cv.drawCentredString(seal_x, seal_y - 1.5 * mm, "报价单位盖章处")
    cv.setFont(F, 7.5)
    cv.setFillColor(GRAY)
    cv.drawCentredString(seal_x, seal_y - seal_r - 4 * mm, "（人工审核后加盖）")
    # 左下角签署
    cv.setFont(F, 8.5)
    cv.setFillColor(INK)
    cv.drawString(ML, MB + 12 * mm, "报价人（SPU决策）：________________")
    cv.drawString(ML, MB + 5 * mm, f"审核日期：{date_s}")

    cv.setFont(F, 7.5)
    cv.setFillColor(GRAY)
    cv.drawCentredString(W / 2, MB - 6 * mm,
                         f"第 {page_no[0]} 页 · AI生成辅助，最终报价以人工审核为准 · 编号 {quote_no}")
    cv.showPage()
    cv.save()
    return buf.getvalue()


@router.post("/api/quote/export/pdf")
async def export_pdf(payload: dict):
    c = compute_quote(payload)
    remark = str(payload.get("remark") or "").strip()
    if not remark:
        remark = await llm_remark(payload, c)
    try:
        data = _build_quote_pdf(payload, c, remark)
    except Exception as e:
        log.error("quote pdf failed: %s", e)
        raise HTTPException(500, f"PDF生成失败：{str(e)[:120]}")
    await _audit("导出PDF报价单", f"{c['row_count']}行 价税合计{c['grand_total']} {c['grand_cn']}")
    fname = f"quote_{datetime.now():%Y%m%d_%H%M%S}.pdf"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ===========================================================================
# wan2.7-image-pro 视觉素材（页眉装饰/空状态插画，生成后本地落盘复用）
# ===========================================================================
_VISUAL_PROMPTS = {
    "header": ("极简商务风格横幅装饰图，深商务蓝(#2B579A)与浅灰蓝(#F7F9FC)配色，"
               "抽象几何线条构成的账本、表格与金币元素，细腻印刷质感，留白克制，"
               "无文字无logo，专业严谨的财务报价单页眉氛围，宽幅横构图"),
    "empty": ("极简扁平插画，浅灰蓝背景(#F7F9FC)，一张空白的商务清单表格与一支钢笔，"
              "深商务蓝(#2B579A)主色调配少量苔绿(#2E8B57)点缀，安静专业，"
              "无文字，居中构图，大量留白，适合报价工具空状态提示"),
}


async def _gen_visual(key: str) -> bytes | None:
    from empire.common.llm import text_to_image
    _DEBUG["img_calls"] += 1
    size = "1664x928" if key == "header" else "1024x1024"
    async with _SEM_IMG:
        for attempt in range(3):
            img = await text_to_image(_VISUAL_PROMPTS[key], size=size)
            if img:
                return img
            await asyncio.sleep(3 * (attempt + 1))  # 429 ACTIVITY_BUSY 退避
    return None


@router.post("/api/quote/visual")
async def gen_visual(body: dict):
    key = body.get("key", "header")
    if key not in _VISUAL_PROMPTS:
        raise HTTPException(400, "key 须为 header/empty")
    path = os.path.join(ASSET_DIR, f"{key}.png")
    if os.path.exists(path) and not body.get("force"):
        return {"ok": True, "url": f"/static/quote27/{key}.png", "cached": True}
    img = await _gen_visual(key)
    if not img:
        return {"ok": False, "error": "图片生成暂不可用（已退避重试3次），前端使用CSS兜底视觉"}
    with open(path, "wb") as f:
        f.write(img)
    await _audit("视觉素材生成", f"wan2.7-image-pro {key} {len(img)//1024}KB",
                 operator="AI执行层")
    return {"ok": True, "url": f"/static/quote27/{key}.png", "cached": False}


@router.get("/api/quote/visual")
async def visual_status():
    return {"ok": True, "assets": {
        k: (f"/static/quote27/{k}.png" if os.path.exists(os.path.join(ASSET_DIR, f"{k}.png")) else None)
        for k in _VISUAL_PROMPTS}}


# ===========================================================================
# 5 处标准错漏测试用例集（官方验收：现场改5处，找出≥4处）
# ===========================================================================
TESTCASE = {
    "title": "巷口面馆备料清单（含5处标准错漏）",
    "payload": {
        "company": "巷口面馆", "tax_rate": "0", "scene": "小店备料采购",
        "declared_total": "350", "amount_cn": "叁佰元整", "budget": "400",
        "rows": [
            {"name": "面粉", "spec": "25kg/袋", "unit": "个", "qty": "20", "price": "10"},
            {"name": "面条", "spec": "鲜制", "unit": "斤", "qty": "30", "price": ""},
            {"name": "牛肉", "spec": "腱子肉", "unit": "斤", "qty": "0", "price": "38"},
            {"name": "打包盒", "spec": "750ml", "unit": "个", "qty": "500", "price": "0.45"},
            {"name": "打包盒", "spec": "750ml", "unit": "个", "qty": "500", "price": "0.45"},
        ],
    },
    "planted": [
        {"type": "单位错误", "row": 1, "desc": "面粉单位为「个」，应为斤/袋"},
        {"type": "价格为空", "row": 2, "desc": "面条单价为空"},
        {"type": "数量异常", "row": 3, "desc": "牛肉数量为0"},
        {"type": "重复物料", "row": 5, "desc": "打包盒重复录入"},
        {"type": "税点错误", "row": 0, "desc": "整单税率0%未计税"},
        {"type": "大小写不一致", "row": 0, "desc": "大写叁佰元整与声明350及实算均不符"},
        {"type": "合计不一致", "row": 0, "desc": "声明合计350与逐行实算不符"},
    ],
    "note": "共植入7处错漏（覆盖官方6大类），验收要求找出≥4处；本引擎规则层即可全部命中。",
}


@router.get("/api/quote/testset")
async def testset():
    return {"ok": True, "testcase": TESTCASE}


@router.post("/api/quote/validate")
async def validate():
    """一键验收：对标准错漏用例跑完整诊断链路，输出命中率。"""
    payload = TESTCASE["payload"]
    c = compute_quote(payload)
    rule_errs = rule_diagnose(payload, c)
    ai = await llm_diagnose(payload, c)
    found_types = {e["type"] for e in rule_errs} | {e["type"] for e in ai["errors"]}
    planted_types = {p["type"] for p in TESTCASE["planted"]}
    hit = planted_types & found_types
    # 官方口径：5处标准错漏（取前5类硬错误）找出≥4
    core5 = ["单位错误", "价格为空", "数量异常", "重复物料", "税点错误"]
    core_hit = sum(1 for t in core5 if t in found_types)
    # 大小写联动自检
    cn_ok = all(cn_to_amount(amount_to_cn(v)) == _d(v)
                for v in ("350", "1234.56", "100200", "0.05", "10.10"))
    result = {
        "ok": True,
        "checks": {
            "标准5处错漏命中": {"hit": core_hit, "need": 4, "pass": core_hit >= 4,
                          "detail": {t: t in found_types for t in core5}},
            "全部7处植入命中": {"hit": len(hit), "total": len(planted_types),
                          "pass": len(hit) >= 4},
            "大小写双向转换": {"pass": cn_ok},
            "AI语义诊断可用": {"pass": ai["available"], "note": ai.get("note", "")},
        },
        "rule_errors": rule_errs, "ai_errors": ai["errors"], "calc": c,
    }
    result["pass"] = all(v["pass"] for k, v in result["checks"].items()
                         if k != "AI语义诊断可用") and ai["available"]
    await _audit("一键验收", f"核心5处命中{core_hit}/5 全部命中{len(hit)}/7 "
                 f"大小写={cn_ok} AI={ai['available']}",
                 operator="AI执行层")
    return result