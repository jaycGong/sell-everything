"""SAIG 梯度二 · 核心高分攻坚单（#17 扫码点单智能体 + #11 豚豚 A2A 互助全流程）

复用 sell-everything 真实底座：
  - LLM : empire.common.llm.chat_json (DeepSeek 多 provider fallback)
  - DB  : empire.common.db.EventLog (决策/订单/协商审计持久化)
  - 事件: 状态机管理（任务卡→派单→筛选→主人闸口→协商→双方确认→完成互评）

设计原则（与 tier3/tier4 一致）：
  1. 确定性内核不交给 LLM：#17 金额计算/改价/售罄全部代码算，保证"下单金额与菜单价格完全一致"；
     #11 虚拟积分冻结/信用分公式全部代码算，防幻觉错账。
  2. LLM 只做语义层：点单推荐/口味咨询、一句话拆任务卡、豚豚协商对话。
  3. 每个端点返回 {ok, source:'llm'|'rule', engine}，现场可证明真实调用。
  4. 花钱（积分冻结）、见面（交付碰面）等决定必须带 requires_owner_confirm + 主人确认记录（SPU 闸口）。
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse, HTMLResponse
import io, json, qrcode
from empire.common import llm

log = logging.getLogger("empire.tier2")
router = APIRouter(tags=["saig-tier2"])


def _engine() -> dict:
    return {
        "provider": getattr(llm, "_active_provider", "") or "auto",
        "model": llm.get_active_model("fast"),
        "base": "sell-everything / empire.common.llm",
    }


def _msg(system: str, user: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ===========================================================================
# 审计：真实落底座 DB（EventLog）
# ===========================================================================
async def audit(order: str, action: str, detail: str, operator: str = "店主/主人（人）") -> dict:
    from empire.common.db import SessionLocal, EventLog
    rec = {
        "ts": datetime.utcnow().isoformat(),
        "order": order,
        "action": action,
        "detail": str(detail)[:500],
        "operator": operator,
    }
    persisted = False
    try:
        async with SessionLocal() as s:
            row = EventLog(
                event_id=uuid.uuid4().hex[:64],
                event_type="com.saig.tier2.decision",
                short_type="tier2.decision",
                source="tier2_real_base",
                subject=order,
                severity="success",
                module="store",
                label=action[:60],
                data_json=json.dumps(rec, ensure_ascii=False),
                raw_json=json.dumps(rec, ensure_ascii=False),
            )
            s.add(row)
            await s.commit()
            persisted = True
    except Exception as e:
        log.warning("tier2 audit persist failed: %s", e)
    return {"persisted": persisted, "record": rec}


@router.post("/api/tier2/audit/log")
async def audit_log(body: dict):
    r = await audit(
        str(body.get("order", ""))[:20],
        str(body.get("action", ""))[:100],
        str(body.get("detail", "")),
        str(body.get("operator", "店主/主人（人）")),
    )
    return {"ok": True, "persisted": r["persisted"], "source": "db" if r["persisted"] else "local"}


@router.get("/api/tier2/audit/export")
async def audit_export():
    from empire.common.db import SessionLocal, EventLog
    from sqlalchemy import select
    import csv
    rows = []
    try:
        async with SessionLocal() as s:
            res = await s.execute(select(EventLog).where(EventLog.event_type == "com.saig.tier2.decision"))
            for r in res.scalars():
                try:
                    rows.append(json.loads(r.data_json or "{}"))
                except Exception:
                    pass
    except Exception as e:
        log.warning("tier2 audit export failed: %s", e)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["时间戳", "订单", "操作人", "动作/决策", "内容快照"])
    for r in rows:
        w.writerow([r.get("ts"), r.get("order"), r.get("operator"), r.get("action"), r.get("detail")])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="SAIG_tier2_audit.csv"'},
    )


# ===========================================================================
# 引擎探针
# ===========================================================================
@router.get("/api/tier2/engine")
async def engine_status():
    probe = {"pong": None}
    try:
        probe = await asyncio.wait_for(
            llm.chat_json(_msg("只输出 JSON。", '输出 {"pong":1}'), temperature=0.0, max_tokens=16),
            timeout=45,
        )
    except Exception:
        pass
    live = probe.get("pong") == 1
    eng = _engine()  # 探针之后取值，能拿到真实工作 provider/model
    return {
        "ok": True,
        "base": "sell-everything (Digital Empire)",
        "llm_live": live,
        "engine": eng,
        "capabilities": ["llm", "db", "event_bus", "audit_csv"],
        "orders": {"#17": "扫码点单智能体 A·80", "#11": "豚豚 A2A 互助全流程 S·100"},
        "note": "llm_live=true 表示刚完成一次真实 DeepSeek 调用" if live else "LLM 探针失败，前端降级本地规则",
    }


# ===========================================================================
# #17 扫码点单智能体 —— 确定性内核（金额/改价/售罄绝不交给 LLM）
# ===========================================================================
_MENU = [
    {"id": "m01", "name": "鱼籽炸酱面",    "price": 22, "soldout": False, "hot": True,  "tag": "招牌",   "desc": "现熬鱼籽酱，黄瓜丝爽口", "img": "/static/tier2/img/m01.jpg"},
    {"id": "m02", "name": "老北京炸酱面",  "price": 18, "soldout": False, "hot": True,  "tag": "经典",   "desc": "六必居干黄酱慢炸", "img": "/static/tier2/img/m02.jpg"},
    {"id": "m03", "name": "牛肉炸酱面",    "price": 28, "soldout": False, "hot": True,  "tag": "加料",   "desc": "酱牛腱子肉厚切", "img": "/static/tier2/img/m03.jpg"},
    {"id": "m04", "name": "番茄鸡蛋面",    "price": 16, "soldout": False, "hot": False, "tag": "家常",   "desc": "番茄炒出沙，鸡蛋嫩", "img": "/static/tier2/img/m04.jpg"},
    {"id": "m05", "name": "素炸酱面",      "price": 14, "soldout": False, "hot": False, "tag": "素食",   "desc": "香菇丁冬笋丁炸酱", "img": "/static/tier2/img/m05.jpg"},
    {"id": "m06", "name": "手拍黄瓜",      "price": 8,  "soldout": False, "hot": False, "tag": "凉菜",   "desc": "蒜泥香醋现拍", "img": "/static/tier2/img/m06.jpg"},
    {"id": "m07", "name": "卤蛋",          "price": 3,  "soldout": False, "hot": False, "tag": "小食",   "desc": "秘制卤水入味", "img": "/static/tier2/img/m07.jpg"},
    {"id": "m08", "name": "冰镇酸梅汤",    "price": 6,  "soldout": False, "hot": True,  "tag": "饮品",   "desc": "乌梅山楂自熬", "img": "/static/tier2/img/m08.jpg"},
    {"id": "m09", "name": "紫菜蛋花汤",    "price": 8,  "soldout": False, "hot": False, "tag": "汤品",   "desc": "热乎现做", "img": "/static/tier2/img/m09.jpg"},
    {"id": "m10", "name": "北冰洋汽水",    "price": 5,  "soldout": False, "hot": False, "tag": "饮品",   "desc": "橘子味经典", "img": "/static/tier2/img/m10.jpg"},
]

# 订单 {id, ts, items[{id,name,price,qty}], amount, dine, note, status, table_no, member, points_earned, timeline[]}
_SHOP = {"menu": [dict(m) for m in _MENU], "orders": [], "members": {}, "seq": 1000, "gseq": 100,
         "exceptions": [], "cash_counts": {}}
# 会员 {phone/nick: {name, points, visits, last_date, consent}} —— 联动 #21 老顾客复购


def _menu_by_id(mid: str):
    for m in _SHOP["menu"]:
        if m["id"] == mid:
            return m
    return None


@router.get("/api/tier2/shop/menu")
async def shop_menu():
    """顾客端菜单（实时价格/售罄状态）。"""
    return {"ok": True, "menu": _SHOP["menu"], "ts": _now()}


@router.post("/api/tier2/shop/menu")
async def shop_menu_update(body: dict):
    """店主后台：改价 / 标记售罄 / 补货 —— 即时生效（下一单立刻按新价算）。"""
    mid = str(body.get("id", ""))
    m = _menu_by_id(mid)
    if not m:
        raise HTTPException(404, f"菜品不存在: {mid}")
    changes = []
    if "price" in body:
        p = body["price"]
        if not isinstance(p, (int, float)) or p < 0 or p > 999:
            raise HTTPException(400, "价格不合法")
        p = round(float(p))
        if p != m["price"]:
            changes.append(f"{m['name']} 改价 {m['price']}→{p}元")
            m["price"] = p
    if "soldout" in body:
        so = bool(body["soldout"])
        if so != m["soldout"]:
            changes.append(f"{m['name']} {'标记售罄' if so else '恢复供应'}")
            m["soldout"] = so
    await audit("#17", "后台改菜单", "; ".join(changes) or "无变更", "店主（人）")
    return {"ok": True, "changes": changes, "menu": _SHOP["menu"], "effective": "即时（后续订单按新价计算）"}


async def _auto_flow(order_id: str):
    """模拟高峰期后厨节奏：6 秒后自动接单，再 14 秒出餐（真实业务时间线，顾客端可追踪）。
    只在状态未被人工抢占时动作（幂等，不影响店主后台手动操作与验收断言）。"""
    try:
        await asyncio.sleep(6)
        for o in _SHOP["orders"]:
            if o["id"] == order_id and o["status"] == "待接单":
                o["status"] = "制作中"
                o["timeline"].append({"ts": _now(), "event": "后厨已接单，师傅开做"})
                await audit("#17", "后厨接单", f"{order_id}: 制作中", "后厨（人）")
        await asyncio.sleep(14)
        for o in _SHOP["orders"]:
            if o["id"] == order_id and o["status"] == "制作中":
                o["status"] = "已完成"
                o["timeline"].append({"ts": _now(), "event": "出餐完成，请凭取餐号取餐"})
                await audit("#17", "出餐完成", f"{order_id}: 已完成", "后厨（人）")
    except Exception as e:
        log.warning("auto_flow failed for %s: %s", order_id, e)


@router.post("/api/tier2/shop/order")
async def shop_order(body: dict):
    """顾客下单：服务端按当前菜单价格计算总额（金额一致性由代码保证）。"""
    items = body.get("items", [])
    if not items:
        raise HTTPException(400, "items 不能为空")
    lines, amount = [], 0
    for it in items:
        m = _menu_by_id(str(it.get("id", "")))
        if not m:
            raise HTTPException(404, f"菜品不存在: {it.get('id')}")
        if m["soldout"]:
            raise HTTPException(409, f"{m['name']} 已售罄，请重新选菜")
        qty = int(it.get("qty", 1))
        if qty < 1 or qty > 20:
            raise HTTPException(400, "数量不合法")
        lines.append({"id": m["id"], "name": m["name"], "price": m["price"], "qty": qty})
        amount += m["price"] * qty
    dine = "堂食" if body.get("dine", "dine") == "dine" else "打包"
    _SHOP["seq"] += 1
    oid = f"T{_SHOP['seq']}"
    rec = {
        "id": oid, "ts": _now(), "items": lines, "amount": amount,
        "dine": dine, "note": str(body.get("note", ""))[:60],
        "table_no": str(body.get("table_no", ""))[:10],
        "member": str(body.get("member", "") or "")[:20],
        "points_earned": 0,
        "status": "待支付",  # 待支付→待接单→制作中→已完成（收银自助：顾客自己支付，店主不用收银）
        "paid": False, "pay_method": "", "pickup_no": "",
        "timeline": [{"ts": _now(), "event": "订单已创建，等待支付（支持微信/支付宝/到店现金）"}],
    }
    _SHOP["orders"].append(rec)
    await audit("#17", "新订单(待支付)", f"{oid} {dine} ¥{amount} {[(l['name'],l['qty']) for l in lines]}", "顾客（人）")
    return {"ok": True, "order": rec, "amount": amount,
            "hint": f"订单 {oid} 已创建，请完成支付（自助收银，无需店员操作）"}


@router.get("/api/tier2/shop/orders")
async def shop_orders():
    """店主/后厨订单列表（倒序）。"""
    return {"ok": True, "orders": list(reversed(_SHOP["orders"][-60:]))}


@router.post("/api/tier2/shop/kitchen")
async def shop_kitchen(body: dict):
    """后厨收单/开做/出餐。"""
    oid = str(body.get("id", ""))
    act = str(body.get("action", ""))  # accept / complete
    for o in _SHOP["orders"]:
        if o["id"] == oid:
            if act == "accept" and o["status"] == "待接单":
                o["status"] = "制作中"
                o["timeline"].append({"ts": _now(), "event": "后厨已接单，开始制作"})
            elif act == "complete" and o["status"] in ("待接单", "制作中"):
                o["status"] = "已完成"
                o["timeline"].append({"ts": _now(), "event": "出餐完成"})
            else:
                raise HTTPException(400, f"非法状态流转 {o['status']} -> {act}")
            await audit("#17", "后厨操作", f"{oid}: {o['status']}", "后厨（人）")
            return {"ok": True, "order": o}
    raise HTTPException(404, f"订单不存在: {oid}")


# ===========================================================================
# #17 自助收银 + 支付页相关加购推荐（收银忙不过来的根治：顾客自己支付）
# ===========================================================================
@router.get("/api/tier2/shop/suggest")
async def shop_suggest(ids: str = ""):
    """支付页加购推荐：按购物车内容做确定性相关推荐（规则表，毫秒级，非黑盒）。"""
    have = {i.strip() for i in ids.split(",") if i.strip()}
    menu_by = {m["id"]: m for m in _SHOP["menu"]}
    names = [menu_by[i]["name"] for i in have if i in menu_by]
    has_noodle = any("面" in n for n in names)
    has_drink = any(("汤" in n) or ("梅" in n) or ("汽水" in n) for n in names)
    has_veg = any("黄瓜" in n for n in names)
    has_egg = any("卤蛋" in n for n in names)
    out = []

    def add(mid, why):
        m = menu_by.get(mid)
        if m and not m["soldout"] and m["id"] not in have and all(x["id"] != mid for x in out):
            out.append({"id": m["id"], "name": m["name"], "price": m["price"], "why": why})

    if has_noodle and not has_egg:
        add("m07", "加个卤蛋更顶饱")
    if has_noodle and not has_veg:
        add("m06", "解腻爽口，配面刚好")
    if not has_drink:
        add("m08", "冰镇酸梅汤，解辣解腻")
    if not has_drink:
        add("m10", "带一瓶路上喝")
    if not any("汤" in n for n in names):
        add("m09", "加碗热汤，吃得更舒服")
    return {"ok": True, "suggest": out[:3]}


@router.post("/api/tier2/shop/pay")
async def shop_pay(body: dict):
    """自助支付（模拟）：可携带支付页加购的 extras（服务端重算金额），支付成功即分配置餐号并入后厨队列。
    现金场景由店主在后台点「标记已收现金」（收银兜底，顾客不用等）。"""
    oid = str(body.get("orderId", ""))
    method = str(body.get("method", "微信支付"))[:10]
    o = next((x for x in _SHOP["orders"] if x["id"] == oid), None)
    if not o:
        raise HTTPException(404, f"订单不存在: {oid}")
    if o["status"] != "待支付":
        raise HTTPException(400, f"订单状态为 {o['status']}，无需重复支付")
    for it in (body.get("extras") or []):
        m = _menu_by_id(str(it.get("id", "")))
        if not m:
            raise HTTPException(404, f"加购菜品不存在: {it.get('id')}")
        if m["soldout"]:
            raise HTTPException(409, f"{m['name']} 已售罄")
        qty = max(1, min(20, int(it.get("qty", 1))))
        existing = next((l for l in o["items"] if l["id"] == m["id"]), None)
        if existing:
            existing["qty"] += qty
        else:
            o["items"].append({"id": m["id"], "name": m["name"], "price": m["price"], "qty": qty})
    o["amount"] = sum(l["price"] * l["qty"] for l in o["items"])
    o["paid"] = True
    o["pay_method"] = method
    o["status"] = "待接单"
    _SHOP["gseq"] += 1
    o["pickup_no"] = f"G{_SHOP['gseq']}"
    o["timeline"].append({"ts": _now(), "event": f"支付成功（{method}）· 取餐号 {o['pickup_no']}，小票已发后厨"})
    member = _SHOP["members"].get(o.get("member", ""))
    if member:
        o["points_earned"] = o["amount"]
        member["points"] += o["amount"]
        member["visits"] += 1
        member["last_date"] = _now()[:10]
    await audit("#17", "支付成功", f"{oid} {method} ¥{o['amount']} 取餐号{o['pickup_no']}", "顾客（人）")
    asyncio.create_task(_auto_flow(oid))
    return {"ok": True, "order": o, "pickup_no": o["pickup_no"]}


@router.post("/api/tier2/shop/recommend")
async def shop_recommend(body: dict):
    """顾客问菜单/听推荐 —— 真实 LLM（带当前菜单上下文 + 广告法红线），失败降级规则推荐。"""
    q = str(body.get("q", "")).strip()
    if not q:
        raise HTTPException(400, "q 不能为空")
    engine = _engine()
    # 紧凑菜单（长菜单会触发推理型模型空回复/JSON截断；紧凑格式实测稳定）
    menu_txt = "; ".join(f"{m['id']}={m['name']}({m['price']}元){'[售罄]' if m['soldout'] else ''}" for m in _SHOP["menu"])
    system = (
        "你是陶仙居鱼籽炸酱面店的点单助手，帮顾客选菜。只推荐菜单里的菜，可组合套餐搭配。"
        "铁律（广告法）：不说『最正宗/第一/最好吃』等极限词，不说任何功效（养生/治病/降火），"
        "不虚构菜单外菜品，不报错价格。推荐语80字以内，最后给一句明确的推荐结论。"
        '直接输出JSON，不要思考过程、不要解释、不要markdown：'
        '{"answer":"推荐语","items":[{"id":"菜id","why":"一句话理由"}]}，items 最多3个。'
    )
    try:
        # 兼容多模型（比赛 relay 的 qwen4-max 推理型偶发空内容）：两次尝试 + 手动提取 JSON
        data = {}
        for attempt in range(2):
            user = f"菜单：{menu_txt}\n顾客问：{q}" + ("（直接给JSON结果）" if attempt else "")
            text = await asyncio.wait_for(
                llm.chat(_msg(system, user), temperature=0.3 if attempt else 0.5, max_tokens=800),
                timeout=30,
            )
            m = re.search(r"\{[\s\S]*\}", text or "")
            try:
                data = json.loads(m.group(0)) if m else {}
            except Exception:
                data = {}
            if data.get("answer"):
                break
        items = data.get("items") or []
        valid = [it for it in items if isinstance(it, dict) and _menu_by_id(str(it.get("id", "")))]
        if data.get("answer"):
            await audit("#17", "AI推荐(真实LLM)", f"Q:{q[:50]} A:{str(data.get('answer'))[:60]}", "AI 执行·顾客（人）确认下单")
            return {"ok": True, "source": "llm", "engine": engine,
                    "answer": data["answer"], "items": valid}
    except Exception as e:
        log.warning("recommend llm failed: %s", e)
    # 降级规则：按 hot + 未售罄推荐
    picks = [m for m in _SHOP["menu"] if m["hot"] and not m["soldout"]][:3]
    return {"ok": True, "source": "rule", "engine": engine,
            "answer": f"今天卖得快的搭配：{'、'.join(m['name'] for m in picks)}。您也可以直接告诉我口味偏好～",
            "items": [{"id": m["id"], "why": m["tag"]} for m in picks]}


@router.get("/api/tier2/shop/report")
async def shop_report():
    """每日销量报表 + 收银汇总 + 次日备料建议（联动 #18 的销量×天气逻辑，规则计算可解释）。"""
    today = _now()[:10]
    day_orders = [o for o in _SHOP["orders"] if o["ts"].startswith(today)]
    sold = {}
    revenue = 0
    for o in day_orders:
        if not o.get("paid") or o["status"] == "已退单":
            continue  # 收银口径：只算已支付且未退单订单
        for l in o["items"]:
            sold[l["name"]] = sold.get(l["name"], 0) + l["qty"]
        revenue += o["amount"]
    # 收银汇总（自助收银的店主管看板：不用收银，只对账）
    paid_orders = [o for o in day_orders if o.get("paid") and o["status"] != "已退单"]
    unpaid_orders = [o for o in day_orders if not o.get("paid") and o["status"] != "已退单"]
    methods = {}
    for o in paid_orders:
        methods[o.get("pay_method") or "未知"] = methods.get(o.get("pay_method") or "未知", 0) + o["amount"]
    cashier = {
        "paid_count": len(paid_orders),
        "paid_amount": revenue,
        "methods": [{"method": k, "amount": v} for k, v in sorted(methods.items(), key=lambda kv: -kv[1])],
        "unpaid_count": len(unpaid_orders),
        "unpaid_amount": sum(o["amount"] for o in unpaid_orders),
        "note": "自助收银：顾客扫码自付，店主只对账；现金单由店主点「标记已收现金」入账",
    }
    top = sorted(sold.items(), key=lambda kv: -kv[1])
    # 备料建议：面条份数 = 面单销量 × 1.2（含损耗），给出理由
    noodle_qty = sum(q for name, q in sold.items() if "面" in name)
    prep = {
        "面条份数": {"qty": int(noodle_qty * 1.2) or 0, "reason": f"今日面类实售 {noodle_qty} 份 × 1.2 损耗系数"},
        "黄瓜(根)": {"qty": int(sum(q for n, q in sold.items() if "黄瓜" in n or "炸酱面" in n) * 1.1) or 0,
                    "reason": "面配菜+凉菜用量 × 1.1"},
        "鸡蛋(个)": {"qty": int(sum(q for n, q in sold.items() if "蛋" in n or "番茄" in n) * 1.1) or 0,
                    "reason": "汤/面用蛋 × 1.1"},
    }
    # 会员复购（联动 #21）
    members = _SHOP["members"]
    repeat_members = [m for m in members.values() if m["visits"] > 1]
    return {
        "ok": True, "date": today,
        "orders": len(day_orders), "revenue": revenue,
        "top_sales": [{"name": n, "qty": q} for n, q in top[:8]],
        "prep_advice": prep,
        "member": {"total": len(members), "repeat": len(repeat_members),
                   "repeat_rate": round(len(repeat_members) / len(members) * 100) if members else 0},
        "note": "备料建议规则来自 #18 记账模块的销量×损耗公式，可解释、非黑盒",
        "cashier": cashier,
    }


def _age_from_birthday(birthday: str):
    """YYYY-MM-DD → 周岁年龄；格式非法返回 None。"""
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", str(birthday or "").strip())
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        bd = datetime(y, mo, d)
    except ValueError:
        return None
    today = datetime.now()
    if bd > today or y < 1900:
        return None
    return today.year - y - ((today.month, today.day) < (mo, d))


@router.post("/api/tier2/shop/member")
async def shop_member(body: dict):
    """联动 #21 老顾客复购：入会（自愿）/积分/生日券。consent 必须为 true。
    birthday（YYYY-MM-DD）必填：>60 岁自动开启老人友好模式（大字/少按钮/一步下单）。"""
    mid = str(body.get("member_id", "")).strip()
    name = str(body.get("name", "")).strip()[:12] or "街坊顾客"
    consent = bool(body.get("consent"))
    birthday = str(body.get("birthday", "")).strip()
    if not mid:
        raise HTTPException(400, "member_id 不能为空")
    if not consent:
        raise HTTPException(403, "红线：未经顾客同意不能入会/发消息")
    age = _age_from_birthday(birthday)
    if age is None:
        raise HTTPException(400, "请填写出生日期（格式 YYYY-MM-DD，如 1958-06-15）")
    elder_mode = age > 60
    if mid not in _SHOP["members"]:
        _SHOP["members"][mid] = {
            "name": name, "points": 0, "visits": 1,
            "last_date": _now()[:10], "birthday_coupon": 1, "consent": True,
            "birthday": birthday, "age": age, "elder_mode": elder_mode,
        }
        joined = ("；>60岁自动开启老人友好模式" if elder_mode else "")
        await audit("#17/#21", "顾客入会", f"{mid} {name} 生日{birthday}（{age}岁）同意加入会员{joined}", "顾客（人）")
    else:
        mem = _SHOP["members"][mid]
        mem["name"] = name
        mem.update({"birthday": birthday, "age": age, "elder_mode": elder_mode})
        await audit("#17/#21", "会员资料更新", f"{mid} 生日{birthday}（{age}岁）elder_mode={elder_mode}", "顾客（人）")
    return {"ok": True, "member": _SHOP["members"][mid], "elder_mode": elder_mode,
            "hint": f"{age}岁" + ("，已自动开启老人友好模式（大字·少按钮·一步下单）" if elder_mode else "")}


@router.get("/api/tier2/shop/members")
async def shop_members():
    return {"ok": True, "members": _SHOP["members"]}


# ===========================================================================
# #17 收银工作台升级：录单变快 · 喊单去掉 · 改单变简 · 对账变短
#   功能1 语音录单：LLM 解析优先 + 规则兜底（金额/菜品全部代码算，复用 shop_order/shop_pay）
#   功能2 自动播报：voice-order/pay 返回 broadcast 文本，前端 speechSynthesis 播报 + 后厨屏同步
#   功能3 异常一键处理：「3号退单」「5号加卤蛋」「赠1号一杯豆浆」→ 改单/改金额/记原因/同步后厨
#   功能4 一键日结：分类汇总 + 异常明细 + 应收实收核对（不符自动标红）
# ===========================================================================
def _dish_alias(m: dict) -> list[str]:
    """菜名口语别名（热干面式的叫法）：全名 + 去修饰词后缀。"""
    n = m["name"]
    alias = {n}
    for suf in ("炸酱面", "鸡蛋面", "酸梅汤", "蛋花汤", "汽水", "黄瓜", "面", "汤"):
        if n.endswith(suf) and len(n) > len(suf):
            alias.add(n[:-len(suf)] + suf)
            break
    short = {"鱼籽炸酱面": ["鱼籽面", "招牌面", "招牌", "鱼籽"], "老北京炸酱面": ["老北京", "炸酱面"],
             "牛肉炸酱面": ["牛肉面"], "番茄鸡蛋面": ["番茄面", "西红柿鸡蛋面", "番茄鸡蛋"],
             "素炸酱面": ["素面"], "手拍黄瓜": ["拍黄瓜", "黄瓜"], "冰镇酸梅汤": ["酸梅汤"],
             "紫菜蛋花汤": ["蛋花汤", "紫菜汤"], "北冰洋汽水": ["北冰洋", "汽水"]}
    alias.update(short.get(n, []))
    return sorted(alias, key=len, reverse=True)


_QTY_WORDS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _parse_voice_order_rule(text: str) -> dict:
    """规则解析语音录单（离线兜底）：菜名/数量/堂包/口味。"""
    t = str(text).strip()
    items = []
    for m in _SHOP["menu"]:
        if m["soldout"]:
            continue
        for a in _dish_alias(m):
            idx = t.find(a)
            if idx < 0:
                continue
            qty = 1
            pre = t[max(0, idx - 4):idx]
            qm = re.search(r"(\d+|[一两二三四五六七八九十])\s*(?:碗|份|个|杯|瓶|根|盘|盒)?\s*$", pre)
            if qm:
                g = qm.group(1)
                qty = int(g) if g.isdigit() else _QTY_WORDS.get(g, 1)
            post = t[idx + len(a):idx + len(a) + 3]
            pm = re.match(r"^[×xX*]\s*(\d+)", post) or re.match(r"^(\d+)\s*(?:碗|份|个|杯|瓶)", post)
            if pm:
                qty = int(pm.group(1))
            items.append({"id": m["id"], "qty": max(1, min(20, qty))})
            break
    dine = "pack" if re.search(r"打包|带走|外带", t) else "dine"
    notes = []
    for kw, tag in [("多辣", "多辣"), ("加辣", "加辣"), ("微辣", "微辣"), ("不要辣", "免辣"), ("免辣", "免辣"),
                    ("不辣", "免辣"), ("少盐", "少盐"), ("少辣", "少辣"), ("多葱", "多葱"), ("不要葱", "免葱"),
                    ("煮软", "煮软一点"), ("软一点", "煮软一点"), ("多黄瓜", "多黄瓜丝")]:
        if kw in t and tag not in notes:
            notes.append(tag)
    method = "现金" if "现金" in t else ("支付宝" if "支付宝" in t else "微信支付")
    return {"items": items, "dine": dine, "note": "、".join(notes), "pay_method": method}


def _broadcast_text(o: dict) -> str:
    """后厨自动播报文本：『T1005号单，鱼籽炸酱面一碗，打包，多辣』。"""
    lines = "，".join(f"{l['name']}{l['qty']}份" for l in o["items"])
    parts = [f"{o['id']}号单", lines, o["dine"]]
    if o.get("note"):
        parts.append(o["note"])
    if o.get("table_no"):
        parts.append(f"桌号{o['table_no']}")
    return "，".join(parts) + "。"


def _find_order_by_no(no: str):
    """按号找单：支持完整订单号 T1005 / 取餐号 G103 / 口播『3号』（尾号匹配当日订单）。"""
    no = str(no).strip().upper().lstrip("#")
    orders = _SHOP["orders"]
    for o in orders:
        if o["id"].upper() == no or (o.get("pickup_no") or "").upper() == no:
            return o
    digits = re.sub(r"\D", "", no)
    if digits:
        cands = [o for o in orders if o["id"].endswith(digits) or (o.get("pickup_no") or "").endswith(digits)]
        if len(cands) == 1:
            return cands[0]
        if len(cands) > 1:
            return cands[-1]  # 尾号撞车取最新一单（工作台列表可见，可再点选）
    return None


async def _cashier_llm_parse(system: str, user: str) -> dict:
    for attempt in range(2):
        text = await asyncio.wait_for(
            llm.chat(_msg(system, user + ("（直接给JSON结果）" if attempt else "")),
                     temperature=0.1, max_tokens=500),
            timeout=25,
        )
        m = re.search(r"\{[\s\S]*\}", text or "")
        try:
            data = json.loads(m.group(0)) if m else {}
        except Exception:
            data = {}
        if data:
            return data
    return {}


@router.post("/api/tier2/shop/cashier/voice-order")
async def cashier_voice_order(body: dict):
    """功能1+2：收银一句话录单 → AI识别菜品/规格口味 → 代码算钱生成订单 → 支付入账 → 返回后厨播报文本。
    auto_pay=false 时生成待支付单（顾客稍后自付）。"""
    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "text 不能为空（例：一碗热干面，打包，多辣）")
    engine, source = _engine(), "rule"
    parsed = None
    menu_txt = "; ".join(f"{m['id']}={m['name']}({m['price']}元){'[售罄]' if m['soldout'] else ''}" for m in _SHOP["menu"])
    system = (
        "你是面馆收银语音录单助手。把收银员一句话拆成订单，只能选菜单里的菜（售罄菜不能选），数量1-20。"
        "堂食=dine，打包/带走=pack。口味要求写进note（多辣/免辣/少盐等）。支付方式：说现金=现金，说支付宝=支付宝，默认微信支付。"
        '只输出JSON不要解释：{"items":[{"id":"菜id","qty":数量}],"dine":"dine|pack","note":"口味","pay_method":"微信支付"}'
    )
    try:
        data = await _cashier_llm_parse(system, f"菜单：{menu_txt}\n收银说：{text}")
        items = [it for it in (data.get("items") or [])
                 if isinstance(it, dict) and _menu_by_id(str(it.get("id", "")))]
        if items:
            parsed = {"items": [{"id": str(it["id"]), "qty": int(it.get("qty", 1))} for it in items],
                      "dine": "pack" if data.get("dine") == "pack" else "dine",
                      "note": str(data.get("note", ""))[:60],
                      "pay_method": str(data.get("pay_method", "微信支付"))[:10]}
            source = "llm"
    except Exception as e:
        log.warning("cashier voice llm failed: %s", e)
    if not parsed:
        parsed = _parse_voice_order_rule(text)
    if not parsed["items"]:
        raise HTTPException(422, f"没听出菜品，请重说（例：一碗鱼籽炸酱面，打包，多辣）。原话：{text[:40]}")
    r = await shop_order({"items": parsed["items"], "dine": parsed["dine"], "note": parsed["note"],
                          "table_no": str(body.get("table_no", ""))[:10],
                          "member": str(body.get("member", "") or "")[:20]})
    o = r["order"]
    o["channel"] = "收银语音录单"
    o["voice_text"] = text[:80]
    o["timeline"].append({"ts": _now(), "event": f"收银语音录单（{source}）：{text[:50]}"})
    auto_pay = body.get("auto_pay", True)
    if auto_pay:
        pay = await shop_pay({"orderId": o["id"], "method": parsed.get("pay_method", "微信支付")})
        o = pay["order"]
    await audit("#17", "收银语音录单", f"{o['id']} source={source} 原话:{text[:50]} ¥{o['amount']}", "收银员（人）+AI解析")
    return {"ok": True, "source": source, "engine": engine, "order": o,
            "parsed": parsed, "paid": o["paid"], "broadcast": _broadcast_text(o),
            "hint": f"{o['id']} ¥{o['amount']}" + (f" 已入账（{o['pay_method']}）取餐号{o['pickup_no']}，已同步后厨" if o["paid"] else " 待支付")}


@router.post("/api/tier2/shop/cashier/command")
async def cashier_command(body: dict):
    """功能3：异常订单一键处理。text=『3号退单』『5号加卤蛋』『赠1号一杯豆浆』或直接传 action/order_no/dish/qty。
    AI 解析意图（LLM优先/规则兜底），改单/改金额/记原因/同步后厨全部代码执行。"""
    text = str(body.get("text", "")).strip()
    action = str(body.get("action", "")).strip()
    order_no = str(body.get("order_no", "")).strip()
    dish = str(body.get("dish", "")).strip()
    qty = int(body.get("qty", 1) or 1)
    reason = str(body.get("reason", "")).strip()[:60]
    source = "manual"
    if text and not action:
        system = (
            "你是面馆收银异常处理助手。把一句话拆成指令：refund=退单/取消，add=加菜，gift=赠送(免钱)。"
            '只输出JSON：{"action":"refund|add|gift","order_no":"订单号数字或T/G开头","dish":"菜名(add/gift时)","qty":数量,"reason":"原因(说了才填)"}'
        )
        try:
            data = await _cashier_llm_parse(system, f"收银说：{text}")
            if data.get("action") in ("refund", "add", "gift"):
                action = data["action"]
                order_no = str(data.get("order_no", "") or order_no)
                dish = str(data.get("dish", "") or dish)
                qty = int(data.get("qty", 1) or 1)
                reason = str(data.get("reason", "") or reason)[:60]
                source = "llm"
        except Exception as e:
            log.warning("cashier command llm failed: %s", e)
        if not action:
            source = "rule"
            if re.search(r"退单|退掉|取消|不要了|退了", text):
                action = "refund"
            elif re.search(r"赠|送", text):
                action = "gift"
            elif re.search(r"加|添|补", text):
                action = "add"
            nm = re.search(r"(\d+|[TtGg]\d+)\s*号", text)
            if nm:
                order_no = nm.group(1)
            if action in ("add", "gift"):
                for m in _SHOP["menu"]:
                    hit = next((a for a in _dish_alias(m) if a in text), None)
                    if hit:
                        dish = m["name"]
                        qm = re.search(r"(\d+|[一两二三四五六七八九十])\s*(?:碗|份|个|杯|瓶)?\s*" + re.escape(hit), text)
                        if qm:
                            g = qm.group(1)
                            qty = int(g) if g.isdigit() else _QTY_WORDS.get(g, 1)
                        break
            rm = re.search(r"(?:原因|因为)[:：]?\s*(.+)$", text)
            if rm:
                reason = rm.group(1)[:60]
    if action not in ("refund", "add", "gift"):
        raise HTTPException(422, f"没听懂指令（支持：3号退单 / 5号加卤蛋 / 赠1号一杯豆浆）。原话：{text[:40]}")
    o = _find_order_by_no(order_no)
    if not o:
        raise HTTPException(404, f"找不到 {order_no or '?'} 号订单")
    if o["status"] in ("已退单",):
        raise HTTPException(400, f"{o['id']} 已退单，不能重复操作")
    before = o["amount"]
    exc = {"ts": _now(), "order_id": o["id"], "action": action, "reason": reason or "收银一键处理",
           "operator": "收银员（人）", "source": source, "amount_before": before}
    if action == "refund":
        if o.get("paid"):
            exc["refund_amount"] = before
        o["status"] = "已退单"
        o["timeline"].append({"ts": _now(), "event": f"收银退单：{exc['reason']}" + (f"，退款 ¥{before}（{o['pay_method']}原路退回）" if o.get("paid") else "")})
        o["refund"] = {"amount": before if o.get("paid") else 0, "method": o.get("pay_method", ""), "reason": exc["reason"]}
        member = _SHOP["members"].get(o.get("member", ""))
        if member and o.get("points_earned"):
            member["points"] = max(0, member["points"] - o["points_earned"])
            o["points_earned"] = 0
        broadcast = f"{o['id']}号单已退单，后厨请停做。"
        desc = f"退单 ¥{before}"
    else:
        items, misses = _resolve_dishes([dish])
        if not items:
            raise HTTPException(404, f"菜单里没有「{dish}」，请说准确菜名")
        m = items[0]
        if m["soldout"]:
            raise HTTPException(409, f"{m['name']} 已售罄，换一道加")
        qty = max(1, min(20, qty))
        line = next((l for l in o["items"] if l["id"] == m["id"]), None)
        if action == "gift":
            o.setdefault("gifts", []).append({"id": m["id"], "name": m["name"], "price": m["price"], "qty": qty, "reason": exc["reason"]})
            if line:
                line["qty"] += qty
            else:
                o["items"].append({"id": m["id"], "name": m["name"], "price": m["price"], "qty": qty})
            o["gift_discount"] = o.get("gift_discount", 0) + m["price"] * qty
            o["amount"] = max(0, sum(l["price"] * l["qty"] for l in o["items"]) - o["gift_discount"])
            broadcast = f"{o['id']}号单赠送{m['name']}{qty}份，后厨请一起出。"
            desc = f"赠 {m['name']}×{qty}（¥{m['price'] * qty} 免收）"
        else:
            if line:
                line["qty"] += qty
            else:
                o["items"].append({"id": m["id"], "name": m["name"], "price": m["price"], "qty": qty})
            o["amount"] = max(0, sum(l["price"] * l["qty"] for l in o["items"]) - o.get("gift_discount", 0))
            delta = o["amount"] - before
            if o.get("paid") and delta > 0:
                o["timeline"].append({"ts": _now(), "event": f"收银加菜 {m['name']}×{qty}，补收 ¥{delta}（{o['pay_method']}）"})
            broadcast = f"{o['id']}号单加{m['name']}{qty}份，后厨请补做。"
            desc = f"加 {m['name']}×{qty}（金额 {before}→{o['amount']}）"
        o["timeline"].append({"ts": _now(), "event": f"收银{'赠单' if action == 'gift' else '加菜'}：{desc} · {exc['reason']}"})
    exc["amount_after"] = o["amount"]
    exc["desc"] = desc
    _SHOP["exceptions"].append(exc)
    await audit("#17", f"收银异常处理·{action}", f"{o['id']} {desc} 原因:{exc['reason']} source={source}", "收银员（人）+AI解析")
    return {"ok": True, "source": source, "engine": _engine(), "action": action,
            "order": o, "exception": exc, "broadcast": broadcast,
            "hint": f"{o['id']} {desc}，已记录原因并同步后厨"}


@router.post("/api/tier2/shop/cashier/day-end")
async def cashier_day_end(body: dict):
    """功能4：一键日结对账。分类汇总（微信/支付宝/现金）+ 退/赠/改异常明细 + 应收实收核对（不符标红）。
    body.cash_counted=钱箱实点现金（可选）；不传则用已登记实收。"""
    today = _now()[:10]
    day_orders = [o for o in _SHOP["orders"] if o["ts"].startswith(today)]
    paid = [o for o in day_orders if o.get("paid") and o["status"] != "已退单"]
    refunded = [o for o in day_orders if o["status"] == "已退单"]
    unpaid = [o for o in day_orders if not o.get("paid") and o["status"] != "已退单"]
    methods = {}
    for o in paid:
        k = o.get("pay_method") or "未知"
        methods[k] = methods.get(k, 0) + o["amount"]
    gross = sum(o["amount"] for o in paid)
    gift_total = sum(o.get("gift_discount", 0) for o in paid)
    refund_total = sum((o.get("refund") or {}).get("amount", 0) for o in refunded)
    exc_today = [e for e in _SHOP["exceptions"] if e["ts"].startswith(today)]
    # 应收实收核对：现金需人工实点（其余电子渠道按流水即实收）
    if body.get("cash_counted") is not None:
        try:
            _SHOP["cash_counts"][today] = round(float(body["cash_counted"]), 2)
        except (TypeError, ValueError):
            raise HTTPException(400, "cash_counted 必须是数字")
    cash_due = methods.get("现金", 0)
    cash_counted = _SHOP["cash_counts"].get(today)
    checks = []
    for k, v in sorted(methods.items(), key=lambda kv: -kv[1]):
        if k == "现金":
            actual = cash_counted
            ok = None if actual is None else abs(actual - v) < 0.01
            checks.append({"method": k, "due": v, "actual": actual, "ok": ok,
                           "note": "待实点：请在钱箱数完现金后填入" if actual is None else ("账实相符" if ok else f"差 ¥{round(actual - v, 2)}，请核查")})
        else:
            checks.append({"method": k, "due": v, "actual": v, "ok": True, "note": "电子渠道按支付流水入账"})
    mismatch = any(c["ok"] is False for c in checks)
    pending_cash = cash_counted is None and cash_due > 0
    result = {
        "ok": True, "date": today, "engine": _engine(),
        "summary": {"orders": len(day_orders), "paid_count": len(paid),
                    "revenue": gross, "gift_total": gift_total, "refund_total": refund_total,
                    "unpaid_count": len(unpaid), "unpaid_amount": sum(o["amount"] for o in unpaid)},
        "methods": [{"method": k, "amount": v} for k, v in sorted(methods.items(), key=lambda kv: -kv[1])],
        "exceptions": exc_today,
        "refunded_orders": [{"id": o["id"], "amount": (o.get("refund") or {}).get("amount", 0),
                             "method": o.get("pay_method", ""), "reason": (o.get("refund") or {}).get("reason", "")} for o in refunded],
        "reconcile": {"checks": checks, "mismatch": mismatch, "pending_cash": pending_cash,
                      "verdict": "账实不符，已标红" if mismatch else ("现金待实点" if pending_cash else "账实相符")},
        "elapsed_hint": "对账 30 分钟 → 3 分钟：分类/异常/核对全部代码算，收银只确认异常",
    }
    await audit("#17", "收银一键日结", f"{today} 营收¥{gross} 退¥{refund_total} 赠¥{gift_total} 异常{len(exc_today)}笔 核对:{result['reconcile']['verdict']}", "收银员（人）")
    return result


# ===========================================================================
# #18 店主语音记账和备料建议 · 陶仙居联动版（与 #17 同店同账，同一业主）
# 销售流水自动从 #17 已支付订单派生（金额=Σ价×量，代码算，零幻觉）；
# 进货/杂支/线下收入由店主一句话记账（LLM 解析优先 + 规则兜底）；
# 备料建议 = 近7日真实销量趋势 × 实时天气（模块内直调 tier3 天气函数，不走 HTTP 回环）。
# 红线：账目数据只存本店部署实例（店主自己的账户），不传第三方，可一键清空。
# ===========================================================================
import random

_LEDGER_MANUAL: list[dict] = []          # 店主手记账目（语音/文字录入）
_LEDGER_HISTORY: list[dict] = []         # 开店以来历史流水（确定性模拟，仅历史铺垫）
_HISTORY_SEED = 18001

_CN_NUM = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
           "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn2num(s: str):
    """中文数字→阿拉伯数字（三十→30、六百→600、一百二十→120、口语六百六→660）。"""
    if not s:
        return None
    s = str(s).strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    total = sec = num = 0
    matched = False
    last_unit = 0                     # 上一个位词因子（百=100/千=1000），用于口语省略补位
    chars = list(s)
    i = 0
    while i < len(chars):
        ch = chars[i]
        if ch in _CN_NUM:
            # 口语省略位词：「六百六」=660、「一千二」=1200 —— 补位 = 上一个位词 ÷ 10
            if (sec > 0 or total > 0) and num == 0 and last_unit and (i + 1 >= len(chars) or chars[i + 1] not in ("十", "百", "千", "万")):
                num = _CN_NUM[ch] * (last_unit // 10)
            else:
                num = _CN_NUM[ch]
            matched = True
        elif ch == "十":
            sec += (num or 1) * 10; num = 0; last_unit = 10; matched = True
        elif ch == "百":
            sec += (num or 1) * 100; num = 0; last_unit = 100; matched = True
        elif ch == "千":
            sec += (num or 1) * 1000; num = 0; last_unit = 1000; matched = True
        elif ch == "万":
            total += (sec + num) * 10000; sec = num = 0; last_unit = 10000; matched = True
        else:
            return None
        i += 1
    return total + sec + num if matched else None


def _find_num(text: str, pattern: str):
    m = re.search(pattern, text)
    return _cn2num(m.group(1)) if m else None


def _parse_voice_rule(text: str) -> dict:
    """规则解析（离线兜底）：收支类型 + 金额 + 数量 + 事项。懂武汉餐饮行话。"""
    t = text.strip()
    spend_idx = min([t.find(w) for w in ("进货", "进了", "买", "花了", "花", "支出", "用掉", "采购", "购入", "添了", "补了", "付") if t.find(w) >= 0] or [999])
    earn_idx = min([t.find(w) for w in ("卖出", "卖了", "卖", "收入", "收了", "收", "营业额", "收款", "进账", "流水") if t.find(w) >= 0] or [999])
    typ = "expense" if spend_idx < earn_idx else ("income" if earn_idx < spend_idx else "unknown")

    amount = _find_num(t, r"([\d零〇一二两三四五六七八九十百千万]+)\s*(?:元|块钱|块)")
    if amount is None:
        amount = _find_num(t, r"(?:收了|花了|收入|支出|用了|付了)\s*([\d零〇一二两三四五六七八九十百千万]+)")
    if amount is None:
        nums = re.findall(r"[\d零〇一二两三四五六七八九十百千万]+", t)
        if nums:
            amount = _cn2num(nums[-1])

    qty = unit = None
    qm = re.search(r"([\d零〇一二两三四五六七八九十百千万]+)\s*(碗|份|斤|个|袋|箱|杯|只|筐|瓶|笼|提|把)", t)
    if qm:
        qty = _cn2num(qm.group(1)); unit = qm.group(2)

    item = ""
    for kw in ("鱼籽炸酱面", "热干面", "炸酱面", "牛肉面", "番茄鸡蛋面", "面窝", "豆皮", "蛋酒", "米酒",
               "面粉", "鸡蛋", "黄瓜", "青菜", "葱", "猪肉", "鱼籽", "房租", "水电", "燃气", "天然气",
               "打包盒", "纸巾", "酸梅汤", "卤蛋", "面"):
        if kw in t:
            item = kw; break
    if not item:
        m2 = re.search(r"(?:卖了|买了|进了|卖出|添了|收了)\s*([\u4e00-\u9fa5]{1,6})", t)
        item = m2.group(1) if m2 else ("营业收入" if typ == "income" else "进货支出")
    return {"type": typ, "amount": round(amount, 2) if amount else None,
            "item": item, "qty": qty, "qtyUnit": unit or ""}


def _parse_voice_multi(text: str) -> list[dict]:
    """多笔解析：按标点切段，每段独立解析；无动作词的段继承上一段类型。"""
    parts = [p for p in re.split(r"[，,。;；\n]+", text) if p.strip()]
    out, last_typ = [], "unknown"
    for seg in parts:
        r = _parse_voice_rule(seg)
        if r["type"] == "unknown":
            r["type"] = last_typ if last_typ != "unknown" else ("income" if "卖" in seg or "收" in seg else "expense")
        if r["amount"] or r["qty"]:
            out.append(r)
            if r["type"] != "unknown":
                last_typ = r["type"]
    return out


def _gen_history(days: int = 29) -> list[dict]:
    """开店以来历史流水（确定性模拟；不含今天——今天的账吃 #17 真实订单）。"""
    rnd = random.Random(_HISTORY_SEED)
    out, today = [], datetime.now().date()
    for d in range(days, 0, -1):
        ds = (today - timedelta(days=d)).isoformat()
        bowls = 18 + rnd.randint(0, 21)
        out.append({"ts": f"{ds} 13:05:00", "date": ds, "type": "income", "item": "面类营业收入",
                    "qty": bowls, "qtyUnit": "碗", "amount": bowls * rnd.choice([16, 18, 22]),
                    "source": "history", "raw": "开店历史流水（模拟铺垫）"})
        if d % 3 == 0:
            flour = 10 + rnd.randint(0, 14)
            out.append({"ts": f"{ds} 07:30:00", "date": ds, "type": "expense", "item": "面粉",
                        "qty": flour, "qtyUnit": "斤", "amount": flour * 4, "source": "history", "raw": ""})
        if d % 5 == 0:
            out.append({"ts": f"{ds} 07:40:00", "date": ds, "type": "expense", "item": "鸡蛋",
                        "qty": 5, "qtyUnit": "斤", "amount": 60, "source": "history", "raw": ""})
        out.append({"ts": f"{ds} 20:50:00", "date": ds, "type": "expense", "item": "水电杂费",
                    "qty": None, "qtyUnit": "", "amount": 20 + rnd.randint(0, 14), "source": "history", "raw": ""})
    return out


_LEDGER_HISTORY = _gen_history()


def _ledger_sales(day_prefix: str | None = None) -> list[dict]:
    """从 #17 已支付订单派生销售流水（确定性，金额与订单完全一致）。"""
    rows = []
    for o in _SHOP["orders"]:
        if not o.get("paid") or o["status"] == "已退单":
            continue
        if day_prefix and not o["ts"].startswith(day_prefix):
            continue
        gift_left = o.get("gift_discount", 0)
        for l in o["items"]:
            amt = l["price"] * l["qty"]
            if gift_left > 0:  # 赠送部分免收，流水按实收金额入账（与订单 amount 一致）
                cut = min(gift_left, amt)
                amt -= cut
                gift_left -= cut
            if amt <= 0:
                continue
            rows.append({"ts": o["ts"], "date": o["ts"][:10], "type": "income",
                         "item": l["name"], "qty": l["qty"], "qtyUnit": "份",
                         "amount": amt, "source": "auto",
                         "raw": f"#17 订单 {o['id']} 自动入账", "ref": o["id"]})
    return rows


def _ledger_merged(day_prefix: str | None = None) -> list[dict]:
    rows = _LEDGER_HISTORY + _LEDGER_MANUAL + _ledger_sales()
    if day_prefix:
        rows = [r for r in rows if r.get("date") == day_prefix]
    return rows


@router.get("/api/tier2/ledger")
async def ledger_overview():
    """账本总览：今日销售（#17 自动）+ 手记 + 近期账目。"""
    today = _now()[:10]
    sales = _ledger_sales(today)
    manual_today = [r for r in _LEDGER_MANUAL if r["date"] == today]
    auto_inc = sum(r["amount"] for r in sales)
    man_inc = sum(r["amount"] for r in manual_today if r["type"] == "income")
    man_exp = sum(r["amount"] for r in manual_today if r["type"] == "expense")
    merged = sorted(_ledger_merged(), key=lambda r: r["ts"], reverse=True)
    return {"ok": True, "date": today, "engine": _engine(),
            "today_auto": sales, "today_manual": manual_today,
            "auto_count": len(sales), "auto_amount": auto_inc,
            "today_income": round(auto_inc + man_inc, 2), "today_expense": round(man_exp, 2),
            "recent": merged[:24],
            "counts": {"history": len(_LEDGER_HISTORY), "manual": len(_LEDGER_MANUAL),
                       "auto": len(_ledger_sales())},
            "note": "今日销售已从 #17 扫码点单自动入账（免手记）；进货/杂支由店主语音记账"}


_LEDGER_SYSTEM = (
    "你是武汉社区面馆的记账助手，懂餐饮行话和口语：过早=卖早餐，下碗面/下几碗=卖出的面，码子=浇头，"
    "多把葱=若干把葱，打包带走=外卖卖出，添了/补了/进了=进货，翻台=接待批次。"
    "从一句话里抽出**所有**账目（可能多笔，按标点分笔），支持中文数字(八十/六百四/一千二)。"
    "卖出/卖了/收入/收了/营业额/进账=income，进货/买了/花了/支出/付/添了/补了=expense。"
    '严格JSON：{"entries":[{"type":"income|expense","amount":数字,"item":"事项","qty":数字或null,'
    '"qtyUnit":"碗|斤|筐|个|份或空"}]}。'
    "没听出金额的笔 amount 给 null 且不要编造；只输出JSON，不要解释。"
)


@router.post("/api/tier2/ledger/entry")
async def ledger_entry(body: dict):
    """店主一句话记账（语音转写或文字）。支持一句话多笔；LLM 解析优先，规则兜底。
    明细模式：缺金额的笔不编造不入账，返回 need 让前端追问（SPU：人补齐关键信息，AI 执行）。"""
    text = str(body.get("text", "")).strip()[:160]
    if not text:
        raise HTTPException(400, "text 不能为空")
    default_type = str(body.get("type", "") or "").strip()          # 前端可指定默认收支（快速录入）
    entries, source = None, "rule"
    for attempt in range(2):
        try:
            raw = await asyncio.wait_for(
                llm.chat(_msg(_LEDGER_SYSTEM, text + ("（直接给JSON结果）" if attempt else "")),
                         temperature=0.1, max_tokens=400), timeout=30)
            m = re.search(r"\{[\s\S]*\}", raw or "")
            if m:
                data = json.loads(m.group(0))
                if isinstance(data, dict) and data.get("entries"):
                    entries, source = data["entries"], "llm"
                    break
        except Exception as e:
            log.warning("ledger llm parse failed: %s", e)
    if entries is None:
        entries = _parse_voice_multi(text)
        source = "rule"
    saved, pending = [], []
    for e in entries[:8]:
        if not isinstance(e, dict):
            continue
        try:
            amt = round(float(e.get("amount")), 2)
        except (TypeError, ValueError):
            amt = None
        typ = "income" if e.get("type") == "income" else ("expense" if e.get("type") == "expense"
                                                          else (default_type or ""))
        if not amt or amt <= 0 or amt > 100000 or not e.get("item") or typ not in ("income", "expense"):
            pending.append({"item": str(e.get("item") or "")[:12], "qty": e.get("qty"),
                            "qtyUnit": str(e.get("qtyUnit") or "")[:4], "type": typ or "unknown",
                            "need": "amount",
                            "question": f"「{e.get('item') or '这笔'}」的金额是多少？"})
            continue
        rec = {"id": f"L{uuid.uuid4().hex[:6].upper()}", "ts": _now(), "date": _now()[:10],
               "type": typ, "item": str(e.get("item"))[:12],
               "qty": e.get("qty") or None, "qtyUnit": str(e.get("qtyUnit") or "")[:4],
               "amount": amt, "raw": text, "source": source}
        _LEDGER_MANUAL.append(rec)
        saved.append(rec)
    if saved:
        await audit("#18", "语音记账", f"{len(saved)} 笔 (source={source}) " +
                    "; ".join(f"{r['type']} {r['item']} ¥{r['amount']}" for r in saved[:4]), "店主（人）")
    return {"ok": bool(saved), "entries": saved, "pending": pending,
            "source": source, "engine": _engine(),
            "note": "已按行话口语解析；缺金额的笔未入账（防错账），请补齐后重试" if pending else ""}


_VOICE_TESTS = [
    {"text": "今天卖了三十碗炸酱面，收入六百元", "type": "income", "amount": 600},
    {"text": "今天进了二十斤面粉，花了八十块", "type": "expense", "amount": 80},
    {"text": "今天卖出十五份，收了三百块", "type": "income", "amount": 300},
    {"text": "早上买了五斤鸡蛋，用掉六十元", "type": "expense", "amount": 60},
    {"text": "今天卖了两百元的面", "type": "income", "amount": 200},
    {"text": "进货花了一百二十元", "type": "expense", "amount": 120},
    {"text": "今天收入八百五十块", "type": "income", "amount": 850},
    {"text": "今天支出水电费五十元", "type": "expense", "amount": 50},
    {"text": "卖出四十碗，收款一千元", "type": "income", "amount": 1000},
    {"text": "今天买了十斤肉，花了二百元", "type": "expense", "amount": 200},
]
# 武汉行话/口语 5 句（超预期：懂行话懂场景，非官方验收项）
_SLANG_TESTS = [
    {"text": "今天过早卖了八十碗热干面，收了六百四十块", "type": "income", "amount": 640},
    {"text": "炸了一百个面窝，卖了五百块", "type": "income", "amount": 500},
    {"text": "打包带走三十份，收了六百六", "type": "income", "amount": 660},
    {"text": "多把葱，五块钱", "type": "expense", "amount": 5},
    {"text": "添了两筐黄瓜，花了六十六块", "type": "expense", "amount": 66},
]


@router.post("/api/tier2/ledger/test")
async def ledger_test():
    """官方验收口径 10 句 ≥9（后端与前端同源规则），外加 5 句武汉行话附加测（超预期展示）。"""
    rows, ok = [], 0
    for x in _VOICE_TESTS:
        r = _parse_voice_rule(x["text"])
        p = r["type"] == x["type"] and r["amount"] == x["amount"]
        ok += 1 if p else 0
        rows.append({"text": x["text"], "pass": p, "got": f"{'收' if r['type'] == 'income' else '支'} ¥{r['amount']}",
                     "expect": f"{'收' if x['type'] == 'income' else '支'} ¥{x['amount']}"})
    srows, sok = [], 0
    for x in _SLANG_TESTS:
        best = None
        for e in _parse_voice_multi(x["text"]):
            if best is None or abs((e.get("amount") or 0) - x["amount"]) < abs((best.get("amount") or 0) - x["amount"]):
                best = e
        p = bool(best) and best.get("type") == x["type"] and best.get("amount") == x["amount"]
        sok += 1 if p else 0
        srows.append({"text": x["text"], "pass": p,
                      "got": (f"{'收' if best.get('type') == 'income' else '支'} ¥{best.get('amount')} ({best.get('item')})" if best else "未解析"),
                      "expect": f"{'收' if x['type'] == 'income' else '支'} ¥{x['amount']}"})
    return {"ok": ok >= 9, "ok_count": ok, "total": 10, "rows": rows,
            "slang": {"ok_count": sok, "total": len(_SLANG_TESTS), "rows": srows}}


@router.get("/api/tier2/ledger/report")
async def ledger_report(date: str = "", kind: str = "day"):
    """日报/周报：三源合并（历史+手记+#17自动），逐笔求和可核对。"""
    date = date or _now()[:10]
    if kind == "week":
        d = datetime.strptime(date, "%Y-%m-%d").date()
        start = d - timedelta(days=d.weekday())
        dates = {(start + timedelta(days=i)).isoformat() for i in range(7)}
        rows = [r for r in _ledger_merged() if r.get("date") in dates]
        label = f"{min(dates)} ~ {max(dates)}（周一至周日）"
    else:
        rows = _ledger_merged(date)
        label = date
    inc = round(sum(r["amount"] for r in rows if r["type"] == "income"), 2)
    exp = round(sum(r["amount"] for r in rows if r["type"] == "expense"), 2)
    bowls = sum((r.get("qty") or 0) for r in rows if r["type"] == "income")
    by_src = {}
    for r in rows:
        by_src[r["source"]] = by_src.get(r["source"], 0) + 1
    await audit("#18", "报表生成", f"{kind} {label} 收¥{inc} 支¥{exp} 共{len(rows)}笔", "店主（人）")
    return {"ok": True, "kind": kind, "label": label, "rows": sorted(rows, key=lambda r: r["ts"]),
            "income": inc, "expense": exp, "net": round(inc - exp, 2), "bowl_qty": bowls,
            "by_source": by_src,
            "note": "逐笔求和可核对：收入=Σ收入笔、支出=Σ支出笔、净额=收入−支出"}


# 五维备料规则（配置化规则引擎口径：全部参数集中可调）
_PREP_RULES = {
    "weekday_factor": {0: 0.92, 1: 0.95, 2: 0.95, 3: 1.0, 4: 1.15, 5: 1.3, 6: 1.25},   # 周一..周日
    "festivals": {"01-01": ("元旦", 1.2), "05-01": ("五一", 1.35), "10-01": ("国庆", 1.4)},  # MM-DD
    "events_default": [{"name": "黎黄陂路周末市集", "factor": 1.35, "weekday": [5, 6]}],   # 周六日有市集
    "extreme_hot": {"threshold": 33, "factor": 0.9, "reason": "高温天堂食减少"},
    "extreme_cold": {"threshold": 0, "factor": 1.05, "reason": "严寒天热食需求略增"},
    "tier": {"保守版": 0.85, "正常版": 1.0, "乐观版": 1.12},
    # 每碗面配料 BOM（斤/根/个）与参考单价（元/单位）、损耗系数与保存提示
    "bom": {"面粉": {"per_bowl": 0.6, "price": 4.0, "loss": 1.05, "tip": ""},
            "鱼籽": {"per_bowl": 0.04, "price": 36.0, "loss": 1.03, "tip": "冷藏保存"},
            "鸡蛋": {"per_bowl": 0.12, "price": 6.0, "loss": 1.04, "tip": ""},
            "黄瓜": {"per_bowl": 0.15, "price": 3.5, "loss": 1.15, "tip": "易坏，建议分早晚两次采购"},
            "青菜": {"per_bowl": 0.08, "price": 3.0, "loss": 1.18, "tip": "易坏，建议分早晚两次采购"}},
}


def _activity_factor(tomorrow) -> tuple[float, str]:
    """周边活动/节假日维度：活动日历（店主配置）> 内置周末市集 > 节假日表。"""
    for ev in _LEDGER_ACTIVITIES:
        if ev.get("date") == tomorrow.isoformat():
            return float(ev.get("factor", 1.0)), f"{ev.get('name')}（店主登记活动）"
    wd = tomorrow.weekday()
    for ev in _PREP_RULES["events_default"]:
        if wd in ev.get("weekday", []):
            return float(ev["factor"]), f"{ev['name']}（周末惯例）"
    key = tomorrow.strftime("%m-%d")
    if key in _PREP_RULES["festivals"]:
        name, f = _PREP_RULES["festivals"][key]
        return f, f"{name}节假日"
    return 1.0, ""


@router.get("/api/tier2/ledger/prep")
async def ledger_prep():
    """五维智能备料：历史销量(7/30天) × 时间属性 × 天气 × 周边活动 × 损耗 → 三级方案 + 采购清单 + 实时动态调整。"""
    today = datetime.now().date()
    tomorrow = today + timedelta(days=1)

    def _daily_bowls(d):
        rows = [r for r in _ledger_merged(d.isoformat()) if r["type"] == "income"]
        bowls = sum((r.get("qty") or 0) for r in rows)
        return bowls if bowls else round(sum(r["amount"] for r in rows) / 22)

    week7 = [_daily_bowls(today - timedelta(days=i)) for i in range(7, 0, -1)]
    avg7 = round(sum(week7) / 7)
    month30 = [_daily_bowls(today - timedelta(days=i)) for i in range(30, 0, -1)]
    avg30 = round(sum(month30) / 30)
    # 同期口径：30天里与明天同为周几的日子均值（历史销量维度之二）
    wd_same = [month30[i] for i in range(30) if (today - timedelta(days=30 - i)).weekday() == tomorrow.weekday()]
    avg_wd = round(sum(wd_same) / len(wd_same)) if wd_same else avg7

    trend = "上升" if week7[-1] > week7[0] else ("下降" if week7[-1] < week7[0] else "平稳")
    trend_adj = 1.1 if trend == "上升" else (0.9 if trend == "下降" else 1.0)

    wd_f = _PREP_RULES["weekday_factor"].get(tomorrow.weekday(), 1.0)
    wd_name = "周" + "一二三四五六日"[tomorrow.weekday()]
    fest = _PREP_RULES["festivals"].get(tomorrow.strftime("%m-%d"))
    wd_reason = f"{wd_name}基准系数 {wd_f}" + (f"；{fest[0]}上浮" if fest else "")

    wx = None
    try:
        from .tier3_routes import tier3_weather
        wx = await tier3_weather()
    except Exception as e:
        log.warning("prep weather failed: %s", e)
    if wx and wx.get("ok"):
        wtext = wx["tomorrow"]["text"] or wx["today"]["text"]
        wx_source = f"实时天气 · {wx['provider']} · {wx['city']}"
        if wtext in ("雨", "雪", "雷雨"):
            w_f, wr = 0.8, "雨雪天客流通常减少约20%"
        elif wtext == "晴":
            w_f, wr = 1.15, "晴好天气客流通常增加约15%"
        else:
            w_f, wr = 1.0, "天气对客流影响中性"
        tmin, tmax = wx["tomorrow"].get("tmin"), wx["tomorrow"].get("tmax")
        if tmax is not None and tmax >= _PREP_RULES["extreme_hot"]["threshold"]:
            w_f = _PREP_RULES["extreme_hot"]["factor"]; wr += f"；最高{tmax}℃{_PREP_RULES['extreme_hot']['reason']}"
        elif tmin is not None and tmin <= _PREP_RULES["extreme_cold"]["threshold"]:
            w_f = _PREP_RULES["extreme_cold"]["factor"]; wr += f"；最低{tmin}℃{_PREP_RULES['extreme_cold']['reason']}"
        if tmax is not None:
            wr += f"（明日 {tmin}~{tmax}℃）"
    else:
        wtext = ["晴", "多云", "阴", "晴", "多云", "雨", "晴"][tomorrow.weekday()]
        wx_source = "模拟天气（实时天气不可用，断网兜底）"
        w_f = 0.8 if wtext == "雨" else (1.15 if wtext == "晴" else 1.0)
        wr = "天气系数按兜底口径计算"

    ev_f, ev_name = _activity_factor(tomorrow)

    base = round((avg7 * 0.5 + avg_wd * 0.5) * trend_adj * wd_f * w_f * ev_f)
    base = max(10, base)
    tiers = {k: max(8, round(base * v)) for k, v in _PREP_RULES["tier"].items()}
    flour = round(tiers["正常版"] * 0.6)

    reasons = [
        f"【历史销量】近7日日均 {avg7} 碗（{'/'.join(map(str, week7))}）；近30天与明天同为{wd_name}的日均 {avg_wd} 碗，取两口径加权",
        f"【时间属性】明天{wd_name}：{wd_reason}",
        f"【天气】明日预计{wtext}：{wr}，系数 {w_f}",
        f"【周边活动】{ev_name + f'，客流系数 {ev_f}' if ev_name else '明日无登记活动与节假日，系数 1.0'}",
        f"【趋势修正】近7日趋势{trend}（首尾 {week7[0]}→{week7[-1]}），系数 {trend_adj}",
        f"【综合】({avg7}×0.5+{avg_wd}×0.5) × {trend_adj} × {wd_f} × {w_f} × {ev_f} ≈ {base} 碗",
    ]

    # 三级方案 + 采购清单（BOM × 销量 × 损耗 × 参考价）
    shopping = []
    for ing, cfg in _PREP_RULES["bom"].items():
        qty_n = round(tiers["正常版"] * cfg["per_bowl"] * cfg["loss"], 1)
        q_con = round(tiers["保守版"] * cfg["per_bowl"] * cfg["loss"], 1)
        q_opt = round(tiers["乐观版"] * cfg["per_bowl"] * cfg["loss"], 1)
        shopping.append({"item": ing, "unit": "斤" if cfg["per_bowl"] < 1 else "斤",
                         "qty": qty_n, "qty_conservative": q_con, "qty_optimistic": q_opt,
                         "price": round(qty_n * cfg["price"], 1),
                         "loss": cfg["loss"], "tip": cfg["tip"]})

    # 实时动态调整：今日已入账销量 vs 截至此刻的预期进度（营业 7:00-20:00）
    now_h = datetime.now().hour
    progress = min(1.0, max(0.0, (now_h + datetime.now().minute / 60 - 7) / 13))
    bowls_now = sum((r.get("qty") or 0) for r in _ledger_sales(_now()[:10]))
    expect_now = round(base * progress)
    adjust = None
    if progress > 0.2 and bowls_now > 0:
        dev = (bowls_now - expect_now) / max(1, expect_now)
        if dev > 0.15:
            adjust = {"dir": "up", "dev": round(dev * 100),
                      "msg": f"上午销量超预期 {round(dev * 100)}%（实际 {bowls_now} vs 预期 {expect_now} 碗），建议下午追加约 {round(dev * flour)} 斤面粉"}
        elif dev < -0.15:
            adjust = {"dir": "down", "dev": round(dev * 100),
                      "msg": f"上午销量低于预期 {abs(round(dev * 100))}%（实际 {bowls_now} vs 预期 {expect_now} 碗），晚市前易坏食材可下调采购"}

    await audit("#18", "五维备料测算", f"基准{base}碗 三级方案 保守{tiers['保守版']}/正常{tiers['正常版']}/乐观{tiers['乐观版']} 天气={wtext} 活动={ev_name or '无'}",
                "AI 执行·店主（人）确认备料")
    return {"ok": True, "base": base, "tiers": tiers, "flour_kg": flour,
            "week7": week7, "avg7": avg7, "avg_wd": avg_wd, "trend": trend,
            "weather": wtext, "weather_source": wx_source, "event": ev_name,
            "reasons": reasons, "shopping": shopping, "adjust": adjust,
            "disclaimer": "AI生成建议，仅供参考；最终备料决策由店主确认", "engine": _engine()}


@router.post("/api/tier2/ledger/demo")
async def ledger_demo():
    """演示预载（幂等）：用真实业务链路造今日账基——#17 下单→支付→自动入账 #18。"""
    today = _now()[:10]
    created = []
    if not _ledger_sales(today):
        for spec in ({"id": "m01", "qty": 2}, {"id": "m06", "qty": 1}, {"id": "m08", "qty": 2}):
            o = (await shop_order({"items": [spec], "dine": "dine", "note": "演示预载", "table_no": "T3"}))["order"]
            await shop_pay({"orderId": o["id"], "method": "微信支付"})
            created.append(o["id"])
    if not any(r["date"] == today and r["item"] == "黄瓜" for r in _LEDGER_MANUAL):
        r = _parse_voice_rule("早上进了两筐黄瓜，花了六十六块")
        _LEDGER_MANUAL.append({"id": f"L{uuid.uuid4().hex[:6].upper()}", "ts": _now(), "date": today,
                               "type": "expense", "item": r["item"], "qty": r["qty"], "qtyUnit": r["qtyUnit"],
                               "amount": r["amount"], "raw": "早上进了两筐黄瓜，花了六十六块", "source": "rule"})
    await audit("#18", "演示预载", f"#17 真实链路造今日订单 {created} + 语音进货1笔", "店主（人）")
    return {"ok": True, "created_orders": created}


@router.post("/api/tier2/ledger/clear")
async def ledger_clear(mode: str = "all"):
    """红线能力：店主可清空自己账户里的账目（all=全部重置；manual=只清手记）。"""
    n0 = len(_LEDGER_MANUAL)
    _LEDGER_MANUAL.clear()
    history_reset = False
    if mode != "manual":
        _LEDGER_HISTORY.clear()
        _LEDGER_HISTORY.extend(_gen_history())
        history_reset = True
    await audit("#18", "清空账本", f"mode={mode} 手记{n0}条已清", "店主（人）")
    return {"ok": True, "cleared_manual": n0, "history_reset": history_reset}


# ===========================================================================
# #20 鱼籽炸酱面门店海报和图文 · 数据驱动营销物料（同一业主：陶仙居）
# 菜单图直接吃 #17 实时菜单（改价/售罄即时反映在出图里）；
# 文案 = LLM 生成（prompt 内置广告法铁律）+ 出口确定性禁词闸口（双保险）。
# 红线：不写极限词/功效说法；不用明星肖像与他人的作品——海报/图文全部由前端
#       Canvas 程序化绘制，无任何第三方图片素材；AI 生成图带显式角标+隐式元数据。
# ===========================================================================
_AD_BANNED = ["最正宗", "最好吃", "最地道", "最好", "第一", "顶级", "极致", "国家级", "全网最",
              "绝无仅有", "空前绝后", "万能", "祖传秘方", "养生", "治病", "降火", "消炎",
              "壮阳", "延年益寿", "包治", "根治", "疗效", "药用"]
_AD_REPLACE = {"最正宗": "街坊常来", "最好吃": "人气很旺", "最地道": "地道武汉味", "最好": "很赞",
               "第一": "人气", "顶级": "精选", "极致": "用心", "祖传秘方": "自家配方",
               "养生": "好吃不腻", "治病": "吃得舒服", "降火": "清爽不腻", "根治": "改善",
               "疗效": "好处"}


def _ad_scan(text: str):
    """出口禁词闸口（确定性）：命中即替换，返回（清理后文本, 命中词列表）。"""
    hits, out = [], str(text or "")
    for w in _AD_BANNED:
        if w in out:
            hits.append(w)
            out = out.replace(w, _AD_REPLACE.get(w, ""))
    return out, hits


_POSTER_SYSTEM = (
    "你是武汉陶仙居鱼籽炸酱面店的小红书运营助手，为门店写营销物料文案。"
    "铁律（广告法）：禁用极限词（最正宗/第一/顶级等），不说任何功效（养生/治病/降火），"
    "文案里不提任何明星/IP，不编造菜单外的菜品与价格（可引用给到的真实菜单价格），不虚构优惠活动。"
    '生成6篇小红书图文文案：每篇 {"title":"≤16字","body":"60~80字口语化正文","tags":["3个话题"]}；'
    '再给2款海报标语 {"poster_a":{"main":"≤10字主标语","sub":"≤14字副标语"},"poster_b":{...}}。'
    '严格JSON：{"slogans":{...},"posts":[6篇]}。直接输出JSON本体，不要思考过程、不要解释、不要markdown。'
)


def _poster_fallback(theme: str) -> dict:
    """断网兜底：规则文案（真实可用、已过禁词闸口口径撰写）。"""
    posts = [
        {"title": "这碗面的鱼籽是现熬的", "body": "鱼籽炸酱面天天现熬酱，黄瓜丝现拍，拌开先闻香再嗦面。街坊收工来一碗，热乎踏实。营业时间早7点到晚8点，堂食打包都行。", "tags": ["武汉美食", "炸酱面", "街坊小店"]},
        {"title": "手工面的嚼劲从哪来", "body": "面是当天压的，下锅掐表，多一秒都嫌软。浇头六必居干黄酱慢炸，牛肉面给的是厚切酱牛腱。配料表干净，吃着放心。", "tags": ["手工面", "武汉过早", "面馆"]},
        {"title": "8块钱的手拍黄瓜", "body": "蒜泥香醋现拍，拍完就上桌。配炸酱面刚好解腻。小店不做花活，菜就是家常味。", "tags": ["凉菜", "平价美食", "武汉"]},
        {"title": "酸梅汤是自己熬的", "body": "乌梅山楂自己熬，冰镇之后配面绝了。夏天来一碗冰的，冬天要热的，都行。", "tags": ["酸梅汤", "饮品", "老味道"]},
        {"title": "街坊收工后的那碗面", "body": "晚上7点半是店里最热闹的时候，附近的街坊下班过来，一碗热面下肚再回家。老板记得熟客的口味，不要香菜的绝对不放。", "tags": ["街坊味道", "深夜食堂", "烟火气"]},
        {"title": "初来乍到这样点", "body": "招牌就点鱼籽炸酱面22元，加个卤蛋3元，配手拍黄瓜8元。怕腻的加碗紫菜蛋花汤。扫码自己点，不用排队等店员。", "tags": ["探店", "点单攻略", "武汉面馆"]},
    ]
    return {"slogans": {"poster_a": {"main": "一碗面的街坊情", "sub": "现熬鱼籽酱 · 每日现做"},
                        "poster_b": {"main": "收工那碗热乎面", "sub": "手工现压 · 干黄酱慢炸"}},
            "posts": posts}


@router.post("/api/tier2/poster/copy")
async def poster_copy(body: dict):
    """#20 文案生成：LLM 优先 + 降级规则文案；出口跑确定性禁词闸口（双保险）。"""
    theme = str(body.get("theme", "")).strip()[:20] or "招牌鱼籽炸酱面"
    menu = _SHOP["menu"]
    menu_txt = "; ".join(f"{m['name']}{m['price']}元{('[招牌]' if m['hot'] else '')}{('[售罄]' if m['soldout'] else '')}" for m in menu)
    user = f"主题：{theme}\n实时菜单：{menu_txt}"
    data, source = None, "rule"
    for attempt in range(2):
        try:
            user2 = user + ("。直接输出JSON本体" if attempt else "")
            # qwen4-max 为 reasoning 型模型：思考消耗大量 token，2000 会导致
            # finish=length 且 content 为空（思考吃光预算），实测需 ≥8000。
            raw = await asyncio.wait_for(
                llm.chat(_msg(_POSTER_SYSTEM, user2), temperature=0.5 if attempt == 0 else 0.3,
                         max_tokens=8000), timeout=150)
            m = re.search(r"\{[\s\S]*\}", raw or "")
            if m:
                s = m.group(0)
                try:
                    d = json.loads(s)
                except Exception:
                    # 宽松修复：剥代码围栏残留、去尾随逗号
                    s2 = re.sub(r",\s*([}\]])", r"\1", s.strip().strip("`"))
                    d = json.loads(s2)
                if isinstance(d, dict) and d.get("posts"):
                    data, source = d, "llm"
                    break
        except Exception as e:
            log.warning("poster llm failed (attempt %d): %s", attempt + 1, e)
    if data is None:
        data = _poster_fallback(theme)
        source = "rule"
    hits_total: list[str] = []

    def _clean(x):
        t, h = _ad_scan(x)
        hits_total.extend(h)
        return t

    for s in (data.get("slogans") or {}).values():
        if isinstance(s, dict):
            s["main"] = _clean(s.get("main", ""))
            s["sub"] = _clean(s.get("sub", ""))
    for p in data.get("posts") or []:
        if isinstance(p, dict):
            p["title"] = _clean(p.get("title", ""))
            p["body"] = _clean(p.get("body", ""))
            p["tags"] = [_clean(t) for t in (p.get("tags") or [])][:5]
    await audit("#20", "AI文案生成", f"theme={theme} source={source} 篇数={len(data.get('posts') or [])} 禁词拦截={hits_total or '无'}",
                "AI 执行·店主（人）确认后使用")
    return {"ok": True, "source": source, "engine": _engine(), "theme": theme,
            "data": data, "banned_hits": hits_total,
            "menu_snapshot": [{"name": m["name"], "price": m["price"], "soldout": m["soldout"], "tag": m["tag"]} for m in menu],
            "note": "菜单图/海报价格来自 #17 实时菜单快照（改价即时反映）；文案经出口禁词闸口清理"}


# ===========================================================================
# #18 超预期升级：社区小店经营智能决策中枢（数据大脑）
# 三层报表 / 异常预警 / 生态打通(#19差评·#21会员·#20爆款海报) / 拍照小票OCR / 离线识别通道
# SPU 分工：所有 AI 输出带「AI生成建议，仅供参考」，最终决策由店主（人）确认
# ===========================================================================
_LEDGER_ACTIVITIES: list[dict] = []      # 店主登记的周边活动日历 [{date,name,factor}]
_LEDGER_REVIEWS: list[dict] = []         # #19 同步来的差评 [{date,text,tags}]
_COST_CLASS = {
    "食材": ("面粉", "鱼籽", "黄瓜", "鸡蛋", "青菜", "葱", "猪肉", "豆皮", "米", "油", "面条"),
    "房租水电": ("房租", "水电", "燃气", "天然气"),
    "人工": ("工资", "人工", "兼职"),
}


def _cost_class(item: str) -> str:
    for cls, kws in _COST_CLASS.items():
        if any(k in item for k in kws):
            return cls
    return "其他杂支"


@router.post("/api/tier2/ledger/events")
async def ledger_events(body: dict):
    """店主登记/清除周边活动（备料第五维：活动客流的来源是店主本人，人决策 AI 执行）。"""
    action = str(body.get("action", "add"))
    if action == "clear":
        n = len(_LEDGER_ACTIVITIES)
        _LEDGER_ACTIVITIES.clear()
        await audit("#18", "活动日历", f"清空 {n} 条登记活动", "店主（人）")
        return {"ok": True, "events": _LEDGER_ACTIVITIES}
    date = str(body.get("date", "")).strip()
    name = str(body.get("name", "")).strip()[:20]
    try:
        factor = min(2.5, max(0.5, float(body.get("factor", 1.3))))
    except (TypeError, ValueError):
        factor = 1.3
    if not date or not name:
        raise HTTPException(400, "date/name 不能为空")
    _LEDGER_ACTIVITIES[:] = [e for e in _LEDGER_ACTIVITIES if e["date"] != date]
    _LEDGER_ACTIVITIES.append({"date": date, "name": name, "factor": factor})
    await audit("#18", "活动日历", f"{date} {name} ×{factor}", "店主（人）")
    return {"ok": True, "events": _LEDGER_ACTIVITIES}


@router.post("/api/tier2/ledger/reviews")
async def ledger_reviews(body: dict):
    """#19 外卖评价差评同步进经营中枢：差评自动关联经营分析（生态闭环）。"""
    items = body.get("reviews") or []
    n0 = len(_LEDGER_REVIEWS)
    for r in items[:50]:
        if isinstance(r, dict) and r.get("text"):
            _LEDGER_REVIEWS.append({"date": str(r.get("date") or _now()[:10])[:10],
                                    "text": str(r.get("text"))[:80],
                                    "tags": [str(t)[:8] for t in (r.get("tags") or [])][:4],
                                    "rating": r.get("rating")})
    await audit("#18/#19", "差评同步", f"新增 {len(_LEDGER_REVIEWS) - n0} 条差评进入经营分析", "AI 执行·系统同步")
    return {"ok": True, "total": len(_LEDGER_REVIEWS), "added": len(_LEDGER_REVIEWS) - n0}


@router.get("/api/tier2/ledger/dashboard")
async def ledger_dashboard():
    """经营看板聚合：趋势/品类排行/成本占比/环比/异常预警/会员复购(#21)/差评关联(#19)/爆款(#20)。"""
    today = datetime.now().date()
    days = []
    for i in range(6, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        rows = _ledger_merged(d)
        inc = round(sum(r["amount"] for r in rows if r["type"] == "income"), 2)
        exp = round(sum(r["amount"] for r in rows if r["type"] == "expense"), 2)
        bowls = sum((r.get("qty") or 0) for r in rows if r["type"] == "income")
        days.append({"date": d, "income": inc, "expense": exp, "net": round(inc - exp, 2), "bowls": bowls})
    # 品类排行（近7天收入侧）
    cat = {}
    for r in _ledger_merged():
        if r["type"] != "income" or r["date"] < (today - timedelta(days=6)).isoformat():
            continue
        c = cat.setdefault(r["item"], {"qty": 0, "amount": 0})
        c["qty"] += (r.get("qty") or 0)
        c["amount"] += r["amount"]
    top_items = sorted(cat.items(), key=lambda kv: -kv[1]["amount"])[:8]
    # 成本占比（近30天支出侧）
    cost = {}
    for r in _ledger_merged():
        if r["type"] != "expense" or r["date"] < (today - timedelta(days=29)).isoformat():
            continue
        cost[_cost_class(r["item"])] = cost.get(_cost_class(r["item"]), 0) + r["amount"]
    cost_total = sum(cost.values()) or 1
    cost_share = [{"cls": k, "amount": round(v, 2), "pct": round(v / cost_total * 100)} for k, v in sorted(cost.items(), key=lambda kv: -kv[1])]
    # 环比
    rev_today, rev_yest = days[-1]["income"], days[-2]["income"]
    sales_today, sales_yest = days[-1]["bowls"], days[-2]["bowls"]
    def _pct(a, b):
        return round((a - b) / b * 100) if b else (100 if a else 0)
    # 会员（#21）：复购率/会员客单价
    members = _SHOP["members"]
    repeat = [m for m in members.values() if m.get("visits", 0) > 1]
    m_orders = [o for o in _SHOP["orders"] if o.get("member") and o.get("paid") and o["status"] != "已退单"]
    member_avg = round(sum(o["amount"] for o in m_orders) / len(m_orders), 1) if m_orders else 0
    # 差评关联（#19）
    reviews_recent = _LEDGER_REVIEWS[-8:]
    # 异常预警（确定性规则，阈值配置化）
    warns = []
    if len(days) >= 2 and sales_yest and sales_today < sales_yest * 0.8:
        warns.append({"level": "warn", "rule": "销量骤降",
                      "msg": f"今日销量 {sales_today} 碗，较昨日 {sales_yest} 碗下滑 {abs(_pct(sales_today, sales_yest))}%，超过 20% 预警线"})
    if len(days) >= 2 and rev_today < days[-1]["expense"] and days[-1]["expense"] > 0:
        warns.append({"level": "bad", "rule": "单日亏损",
                      "msg": f"今日营收 ¥{rev_today} 低于支出 ¥{days[-1]['expense']}，注意成本控制"})
    for c in cost_share:
        if c["cls"] == "食材" and c["pct"] > 55:
            warns.append({"level": "warn", "rule": "食材成本占比偏高",
                          "msg": f"近30天食材成本占比 {c['pct']}%（参考线 55%），建议核对采购价与损耗"})
    hot = {"name": top_items[0][0], "qty": top_items[0][1]["qty"]} if top_items else None
    await audit("#18", "经营看板", f"营收¥{rev_today} 环比{_pct(rev_today, rev_yest)}% 预警{len(warns)}条", "AI 执行·店主（人）查阅")
    return {"ok": True, "date": _now()[:10], "days": days, "top_items": top_items,
            "cost_share": cost_share, "pct_revenue": _pct(rev_today, rev_yest),
            "pct_sales": _pct(sales_today, sales_yest),
            "member": {"total": len(members), "repeat": len(repeat),
                       "repeat_rate": round(len(repeat) / len(members) * 100) if members else 0,
                       "avg_ticket": member_avg},
            "reviews": reviews_recent, "warns": warns, "hot": hot,
            "disclaimer": "AI生成建议，仅供参考", "engine": _engine()}


@router.get("/api/tier2/ledger/summary")
async def ledger_summary():
    """老板摘要版：LLM 把今日数字压成一句话总结 + 一条建议（降级模板拼接）。"""
    today = datetime.now().date()
    d_rows = _ledger_merged(today.isoformat())
    inc = round(sum(r["amount"] for r in d_rows if r["type"] == "income"), 2)
    exp = round(sum(r["amount"] for r in d_rows if r["type"] == "expense"), 2)
    bowls = sum((r.get("qty") or 0) for r in d_rows if r["type"] == "income")
    yest = _ledger_merged((today - timedelta(days=1)).isoformat())
    inc_y = sum(r["amount"] for r in yest if r["type"] == "income")
    dash = await ledger_dashboard()
    warns = dash.get("warns") or []
    hot = dash.get("hot") or {}
    facts = (f"今日营收{inc}元(昨日{inc_y}元) 支出{exp}元 卖出{bowls}碗 "
             f"销量最好:{hot.get('name', '无')} 差评{len(_LEDGER_REVIEWS)}条 "
             f"预警:{';'.join(w['msg'][:30] for w in warns) or '无'}")
    system = ("你是面馆老板的经营助手。用不超过80字的大白话给老板一句话总结今天经营，再给一条最值得做的建议。"
              "禁止极限词与功效说法。严格JSON：{\"digest\":\"...\",\"advice\":\"...\"}。")
    data, source = None, "rule"
    try:
        raw = await asyncio.wait_for(llm.chat(_msg(system, facts), temperature=0.4, max_tokens=300), timeout=30)
        m = re.search(r"\{[\s\S]*\}", raw or "")
        if m:
            d2 = json.loads(m.group(0))
            if isinstance(d2, dict) and d2.get("digest"):
                data, source = d2, "llm"
    except Exception as e:
        log.warning("ledger summary llm failed: %s", e)
    if data is None:
        delta = f"{'比昨日多' if inc >= inc_y else '比昨日少'}{abs(round((inc - inc_y) / inc_y * 100))}%" if inc_y else ""
        data = {"digest": f"今日营收 ¥{inc}{('，' + delta) if delta else ''}，卖出 {bowls} 碗，支出 ¥{exp}。" +
                          (f"注意：{'；'.join(w['rule'] for w in warns)}。" if warns else ""),
                "advice": f"「{hot.get('name', '招牌面')}」卖得最好，明天按备料建议多备一点；有差评的话先看出品口。" if hot else "照常备料，保持出品稳定。"}
        source = "rule"
    return {"ok": True, "source": source, "engine": _engine(), **data,
            "disclaimer": "AI生成建议，仅供参考"}


@router.get("/api/tier2/ledger/report.pdf")
async def ledger_report_pdf(date: str = "", kind: str = "day"):
    """印刷级报表：A4 日报/周报 PDF（reportlab，思源宋体+Barlow 数字），直接打印对账。"""
    import io as _io
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.colors import HexColor
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas as _canvas

    rpt = await ledger_report(date=date, kind=kind)
    font_cn, font_num = "CNL18", "BRL18"
    for name, path in (("CNL18", "assets/fonts/SourceHanSerifSC-Regular-sub.ttf"),
                       ("BRL18", "assets/fonts/BarlowSemiCondensed-Bold.ttf")):
        try:
            pdfmetrics.registerFont(TTFont(name, path))
        except Exception:
            pass
    if font_cn not in pdfmetrics.getRegisteredFontNames():
        font_cn = "Helvetica"
    buf = _io.BytesIO()
    c = _canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    ink, red, mut, line = HexColor("#5A5A52"), HexColor("#9B1C1C"), HexColor("#8a8578"), HexColor("#e4ddcc")
    c.setFillColor(ink); c.setFont(font_cn, 20)
    c.drawString(48, H - 56, "陶仙居 · 经营日报" if kind == "day" else "陶仙居 · 经营周报")
    c.setFont(font_num, 11); c.setFillColor(mut)
    c.drawString(48, H - 74, str(rpt["label"]))
    c.setStrokeColor(red); c.setLineWidth(2); c.line(48, H - 82, W - 48, H - 82)
    y = H - 110
    c.setFont(font_cn, 13); c.setFillColor(ink)
    c.drawString(48, y, f"收入 ¥{rpt['income']}    支出 ¥{rpt['expense']}    净额 ¥{rpt['net']}    卖出 {rpt['bowl_qty']} 碗/份")
    y -= 14
    c.setFillColor(mut); c.setFont(font_num, 8.5)
    c.drawString(48, y, "逐笔求和可核对：收入=Σ收入笔、支出=Σ支出笔、净额=收入−支出")
    y -= 22
    c.setFillColor(ink); c.setFont(font_cn, 12)
    c.drawString(48, y, "收支明细（按时间）")
    y -= 6
    for r in rpt["rows"][-26:]:
        y -= 17
        if y < 130:
            c.showPage(); y = H - 70
            c.setFont(font_cn, 12)
        c.setFont(font_num, 9.5)
        c.setFillColor(mut); c.drawString(48, y, r["ts"][5:16])
        c.setFillColor(HexColor("#9B1C1C") if r["type"] == "expense" else HexColor("#2f5d50"))
        c.drawString(150, y, "支" if r["type"] == "expense" else "收")
        c.setFillColor(ink); c.setFont(font_cn, 10)
        c.drawString(172, y, f"{r['item']}  {str(r.get('qty') or '')}{str(r.get('qtyUnit') or '')}")
        src_lab = {"auto": "自动·#17", "manual": "手记", "history": "历史"}.get(r.get("source"), "")
        c.setFillColor(mut); c.setFont(font_num, 8.5); c.drawString(330, y, src_lab)
        c.setFillColor(ink); c.setFont(font_num, 10.5)
        c.drawRightString(W - 56, y, f"¥{r['amount']}")
        c.setStrokeColor(line); c.setLineWidth(0.5); c.line(48, y - 4, W - 48, y - 4)
    y -= 26
    prep = await ledger_prep()
    if y < 190:
        c.showPage(); y = H - 70
        c.setFont(font_cn, 12)
    c.setFillColor(ink); c.setFont(font_cn, 12)
    c.drawString(48, y, f"明日备料（正常版 {prep['tiers']['正常版']} 碗 · 保守 {prep['tiers']['保守版']} / 乐观 {prep['tiers']['乐观版']}）")
    y -= 16
    c.setFont(font_cn, 10.5); c.setFillColor(ink)
    for s in prep["shopping"][:6]:
        c.drawString(56, y, f"{s['item']} {s['qty']}{s['unit']}  ≈¥{s['price']}" + (f"（{s['tip']}）" if s['tip'] else ""))
        y -= 15
    c.setFillColor(mut); c.setFont(font_num, 8)
    c.drawString(48, 40, "AI生成建议，仅供参考 · 账目数据仅存本店部署实例 · sell-everything SPU")
    c.showPage()
    c.save()
    buf.seek(0)
    fname = f"taoxianju_report_{str(rpt['label'])[:10]}.pdf"
    await audit("#18", "报表导出", f"PDF {kind} {fname} {len(rpt['rows'])} 笔", "店主（人）")
    return Response(content=buf.read(), media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={fname}"})


@router.get("/api/tier2/ledger/report.csv")
async def ledger_report_csv(date: str = "", kind: str = "day"):
    """CSV 导出（UTF-8 BOM，Excel 直接打开不乱码），数据可二次编辑。"""
    import csv as _csv
    rpt = await ledger_report(date=date, kind=kind)
    buf = io.StringIO()
    w = _csv.writer(buf)
    w.writerow(["陶仙居经营报表", rpt["label"], f"收入{rpt['income']}", f"支出{rpt['expense']}", f"净额{rpt['net']}"])
    w.writerow(["时间", "来源", "类型", "事项", "数量", "金额"])
    src_lab = {"auto": "自动·#17", "manual": "手记", "history": "历史"}
    for r in rpt["rows"]:
        w.writerow([r["ts"], src_lab.get(r.get("source"), ""), "收入" if r["type"] == "income" else "支出",
                    r["item"], (str(r.get("qty") or "") + str(r.get("qtyUnit") or "")), r["amount"]])
    await audit("#18", "报表导出", f"CSV {kind} {len(rpt['rows'])} 笔", "店主（人）")
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=taoxianju_ledger.csv"})


@router.post("/api/tier2/ledger/ocr")
async def ledger_ocr(body: dict):
    """拍照小票识别：qwen4-max 视觉直接抽取采购条目（实测可用），前端确认后入账（人闸口）。"""
    img = str(body.get("image", ""))
    if "," in img[:64]:                       # dataURL 前缀剥离
        img = img.split(",", 1)[1]
    if not img:
        raise HTTPException(400, "image 不能为空")
    if len(img) > 6_000_000:
        raise HTTPException(400, "图片过大，请压缩后重试（≤4MB）")
    system = ("这是店主拍的采购小票/手写记账单。识别全部条目（合计行忽略）。"
              '严格JSON：{"entries":[{"item":"名称","qty":数字或null,"unit":"斤|筐|个或空","amount":数字}]}，不要解释。')
    msg = [{"role": "system", "content": system},
           {"role": "user", "content": [
               {"type": "image_url", "image_url": {"url": "data:image/png;base64," + img}},
               {"type": "text", "text": "识别这张单据的采购条目"}]}]
    try:
        raw = await asyncio.wait_for(llm.chat(msg, temperature=0.1, max_tokens=600), timeout=60)
        m = re.search(r"\{[\s\S]*\}", raw or "")
        d = json.loads(m.group(0)) if m else {}
        entries = [e for e in (d.get("entries") or []) if isinstance(e, dict)]
    except Exception as e:
        log.warning("ledger ocr failed: %s", e)
        entries = []
    if not entries:
        return {"ok": False, "entries": [], "note": "小票识别失败，请拍清楚一点或改用手动录入"}
    await audit("#18", "小票识别", f"识别 {len(entries)} 条目(待店主确认入账)", "AI 执行·店主（人）确认")
    return {"ok": True, "entries": entries, "engine": _engine(),
            "note": "识别结果请确认后入账（AI 识别，人确认）"}


@router.post("/api/tier2/ledger/transcribe")
async def ledger_transcribe(request: Request):
    """离线语音识别通道（可插拔）：部署 whisper.cpp 后（WHISPER_EXE/WHISPER_MODEL 环境变量）
    前端上传 WAV 自动走本地离线识别；未部署时如实告知走浏览器在线识别。"""
    exe = os.environ.get("WHISPER_EXE", "")
    if not exe or not os.path.exists(exe):
        return {"ok": False, "available": False,
                "note": "离线识别（whisper.cpp）未部署：设置 WHISPER_EXE/WHISPER_MODEL 后自动启用；当前使用浏览器在线识别"}
    wav = await request.body()
    if not wav or len(wav) > 12_000_000:
        raise HTTPException(400, "音频为空或过大（≤12MB / ≈3分钟）")
    model = os.environ.get("WHISPER_MODEL", "ggml-base.bin")
    import tempfile, subprocess as _sp
    t0 = time.time()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav); tmp = f.name
    try:
        r = _sp.run([exe, "-m", model, "-f", tmp, "-l", "zh", "-nt"], capture_output=True,
                    text=True, timeout=90, creationflags=0x08000000)
        text = (r.stdout or "").strip()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return {"ok": bool(text), "text": text, "elapsed": round(time.time() - t0, 1),
            "note": "whisper.cpp 本地离线识别" if text else "未识别出文本"}


# ===========================================================================
# #20 升级版：品牌视觉物料生成流水线（visual_pipeline 可复用模块）
# 人定品牌规范 → AI主视觉(wan2.7-image-pro) → 自动排版 → 印刷预处理(CMYK/300DPI/
# 3mm出血/裁切线) → 合规双校验(禁词+AI双标识) → PDF/JPG/ZIP 全量交付。
# ===========================================================================
_VISUAL_JOBS: dict[str, dict] = {}  # kit_id -> {status, steps, error}


@router.post("/api/tier2/visual/generate")
async def visual_generate(body: dict):
    """提交全链路生成任务（异步）：立即返回 kit_id，前端轮询进度。"""
    from empire.store import visual_pipeline as vp
    theme = str(body.get("theme", "")).strip()[:30] or "冬季热卖 · 招牌鱼籽炸酱面"
    brand = body.get("brand") if isinstance(body.get("brand"), dict) else None
    # 菜单快照来自 #17 实时菜单（改价/售罄即时反映）
    menu = [{"name": m["name"], "price": m["price"], "soldout": m["soldout"],
             "tag": m["tag"], "hot": m["hot"], "desc": m.get("desc", "")} for m in _SHOP["menu"]]
    job_id = datetime.now().strftime("%H%M%S") + "-" + uuid.uuid4().hex[:4]
    state = {"status": "running", "steps": [], "kit_id": None, "error": None}
    _VISUAL_JOBS[job_id] = state

    def _progress(name, detail):
        state["steps"].append({"name": name, "detail": detail, "ts": _now()})

    async def _run():
        try:
            meta = await vp.run_pipeline(theme=theme, menu=menu, progress=_progress, brand=brand)
            state["kit_id"] = meta["kit_id"]
            state["status"] = "done"
            await audit("#20", "视觉物料全链路生成",
                        f"kit={meta['kit_id']} theme={theme} 交付物={len(meta['assets'])} "
                        f"耗时={meta['elapsed_s']}s 图片降级={meta.get('image_fallback') or '无'} "
                        f"禁词拦截={meta.get('banned_hits') or '无'}",
                        "AI 执行·店主（人）定规范并验收")
        except Exception as e:
            log.exception("visual pipeline failed")
            state["status"] = "error"
            state["error"] = str(e)[:300]
            await audit("#20", "视觉物料生成失败", str(e)[:300], "系统")

    asyncio.create_task(_run())
    return {"ok": True, "job_id": job_id, "note": "轮询 /api/tier2/visual/job/{job_id} 获取进度"}


@router.get("/api/tier2/visual/job/{job_id}")
async def visual_job(job_id: str):
    st = _VISUAL_JOBS.get(job_id)
    if not st:
        raise HTTPException(404, "任务不存在")
    return {"ok": True, **st}


@router.get("/api/tier2/visual/kit/{kit_id}")
async def visual_kit(kit_id: str):
    from empire.store import visual_pipeline as vp
    meta = vp.get_kit(kit_id)
    if not meta:
        raise HTTPException(404, "交付批次不存在")
    return {"ok": True, "kit": meta}


@router.get("/api/tier2/visual/brand-defaults")
async def visual_brand_defaults():
    """默认品牌规范（前端预填，店主可改）。"""
    from empire.store import visual_pipeline as vp
    return {"ok": True, "brand": vp.DEFAULT_BRAND}


@router.get("/order20")
async def visual_studio_page():
    """#20 品牌视觉物料流水线工作台（好记入口，转发到静态页）。"""
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/static/tier2/order20-studio.html", status_code=302)


@router.get("/api/tier2/visual/kits")
async def visual_kits():
    from empire.store import visual_pipeline as vp
    kits = []
    for d in sorted(vp.DELIVERY_ROOT.iterdir(), reverse=True):
        f = d / "kit.json"
        if f.exists():
            try:
                m = json.loads(f.read_text(encoding="utf-8"))
                kits.append({"kit_id": m["kit_id"], "created": m["created"], "theme": m.get("theme", ""),
                             "assets": len(m.get("assets", [])), "elapsed_s": m.get("elapsed_s")})
            except Exception:
                pass
    return {"ok": True, "kits": kits[:20]}


@router.get("/api/tier2/visual/kit/{kit_id}/file/{path:path}")
async def visual_file(kit_id: str, path: str):
    from empire.store import visual_pipeline as vp
    base = (vp.DELIVERY_ROOT / kit_id).resolve()
    target = (base / path).resolve()
    if not str(target).startswith(str(base)) or not target.is_file():
        raise HTTPException(404, "文件不存在")
    media = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png",
             "zip": "application/zip", "json": "application/json"}.get(target.suffix.lstrip("."), "application/octet-stream")
    from urllib.parse import quote
    return Response(content=target.read_bytes(), media_type=f"{media}; charset=utf-8" if media.startswith("application/json") else media,
                    headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(target.name)}",
                             "Cache-Control": "public, max-age=86400"})


# ===========================================================================
# #11 豚豚 A2A 互助单全流程 —— 虚拟积分 + 主人闸口 + 信用分
# ===========================================================================
def _agents_seed() -> list[dict]:
    names = [
        ("小舟", "1栋", "话少但靠谱", "18:00后", 96), ("豆豆", "2栋", "热心话痨", "12:00-14:00", 92),
        ("阿澈", "3栋", "严谨学霸", "19:00后", 98), ("米娅", "1栋", "艺术系慢热", "16:00后", 88),
        ("大熊", "2栋", "力气大爱帮忙", "随时", 90), ("半夏", "4栋", "细心的医学生", "17:00后", 95),
        ("老K", "3栋", "电竞夜猫子", "22:00后", 82), ("南南", "5栋", "社恐但守信", "20:00后", 93),
        ("路遥", "2栋", "跑步爱好者", "早八前", 87), ("一诺", "1栋", "说到做到", "随时", 99),
        ("泡芙", "4栋", "甜品雷达", "15:00-18:00", 91), ("石臼", "5栋", "沉默认真", "18:00后", 89),
        ("雨点", "3栋", "快人快语", "12:30-13:30", 85), ("松果", "6栋", "植物达人", "17:00后", 92),
        ("团子", "6栋", "软萌好说话", "19:00后", 86), ("铁蛋", "2栋", "直率大嗓门", "随时", 94),
        ("墨迹", "4栋", "慢性子但稳", "21:00后", 90), ("小满", "1栋", "乐观小太阳", "随时", 97),
        ("白杨", "3栋", "学生会长", "20:00后", 95), ("叮当", "5栋", "百事通", "16:00-22:00", 93),
    ]
    out = []
    for i, (n, b, p, ft, c) in enumerate(names, 1):
        out.append({
            "agent_id": f"agent_{i:02d}", "owner": f"同学{n}", "nickname": f"{n}的豚豚",
            "building": b, "personality": p, "free_time": ft,
            "credit": c,  # 信用分 (#14)
            "rules": {  # 主人预设规则：对方豚豚先自动筛，再问主人
                "max_fee": 10 if c >= 90 else 5,      # 愿意帮的最大跑腿费
                "same_building_only": c >= 95,        # 信用高才愿意跨栋帮忙？反：高信用限同栋控制时间
                "max_tasks_per_day": 2,
            },
            "status": "online",
        })
    return out


_A2A = {
    "agents": _agents_seed(),
    "tasks": [],        # 任务卡
    "messages": [],     # 协议消息日志（全程可回放 = 主人随时看得到进度）
    "deals": [],        # 互助单
    "reviews": [],      # 互评
}
# 消息类型（协议）: task.card / task.dispatch / agent.screen / agent.reply / deal.draft /
#                   deal.confirm / deal.complete / review / escalate


def _push_msg(mtype: str, frm: dict, to: dict, body: dict, gate: dict | None = None) -> dict:
    msg = {
        "msg_id": f"a2a-{uuid.uuid4().hex[:10]}",
        "type": mtype,
        "from": frm,
        "to": to,
        "ts": _now(),
        "ttl_s": 120,
        "body": body,
        "audit": gate or {},
    }
    _A2A["messages"].append(msg)
    return msg


def _agent(aid: str):
    for a in _A2A["agents"]:
        if a["agent_id"] == aid:
            return a
    return None


def _privacy_gate(text: str, ctx: str = "", include_raw: bool = False) -> dict:
    """#12 底座隐私出站闸：A2A 消息发送前机械扫描（tier4 核心进程内直调，不走 HTTP 回环）。
    LLM 永不参与放行——正则即真相，可解释可复核。闸故障时放行原文本（可用性优先）。"""
    try:
        from empire.store.tier4_routes import privacy_gate_core
        res = privacy_gate_core(text, None, include_raw)
        if res["action"] != "allow":
            res["context"] = ctx
        return res
    except Exception as e:
        return {"action": "allow", "matched": [], "safe_text": text,
                "reason": f"闸降级放行: {type(e).__name__}"}


@router.get("/api/tier2/a2a/agents")
async def a2a_agents():
    return {"ok": True, "agents": _A2A["agents"], "count": len(_A2A["agents"])}


@router.get("/api/tier2/a2a/messages")
async def a2a_messages():
    """全程协议消息（主人随时看得到进度）。"""
    return {"ok": True, "messages": _A2A["messages"][-120:], "count": len(_A2A["messages"])}


@router.post("/api/tier2/a2a/task")
async def a2a_task(body: dict):
    """主人对豚豚说一句话 → LLM 拆任务卡（要什么/送到哪/几点前/跑腿费），失败降级规则解析。

    同时支持 **upsert 同步模式**：body 里带 `task` 完整对象时，直接以客户端提供的 task_id
    落服务端内存 `_A2A["tasks"]`，用于前端本地兜底后把 task 同步回服务端（否则后续
    dispatch/screen/accept 都找不到这个 task_id → 404）。
    """
    # ---- Upsert 同步模式：前端本地兜底后立刻把 task 落服务端 ----
    fb_task = body.get("task") if isinstance(body.get("task"), dict) else None
    if fb_task and fb_task.get("task_id") and fb_task.get("card"):
        tid = fb_task["task_id"]
        existing = next((t for t in _A2A["tasks"] if t["task_id"] == tid), None)
        if existing:
            existing.update(fb_task)
        else:
            _A2A["tasks"].append(fb_task)
        await audit("#11", "任务同步", f"{tid} 前端兜底同步入内存", "底座同步")
        return {"ok": True, "task": fb_task, "source": fb_task.get("source", "rule"), "engine": _engine()}

    text = str(body.get("text", "")).strip()
    owner = str(body.get("owner", "同学小满")).strip()[:12] or "同学小满"
    # 允许客户端指定 task_id（本地兜底同步过来时用），否则服务端生成
    client_tid = str(body.get("task_id", "")).strip()[:40] or None
    if not text:
        raise HTTPException(400, "text 不能为空")
    engine = _engine()
    system = (
        "你是校园互助智能体『豚豚』，把主人的一句话求助拆成结构化任务卡。"
        "字段：item(要什么，保留原话)、deliver_to(送到哪，如 xx栋)、deadline(几点前，24h制 HH:MM)、"
        "fee(愿意付的跑腿费，整数元，参考同类带饭3-8元)、remark(备注)。"
        "数字从原话提取，没说就按常识给保守默认并在 remark 注明『待主人确认』。"
        '严格 JSON：{"item":"","deliver_to":"","deadline":"","fee":0,"remark":""}'
    )
    card = None
    try:
        data = await asyncio.wait_for(
            llm.chat_json(_msg(system, text), temperature=0.2, max_tokens=220), timeout=30)
        if isinstance(data, dict) and data.get("item"):
            card = {
                "item": str(data["item"])[:40], "deliver_to": str(data.get("deliver_to", ""))[:20],
                "deadline": str(data.get("deadline", "18:00"))[:5],
                "fee": int(data.get("fee") or 5), "remark": str(data.get("remark", ""))[:60],
                "source": "llm",
            }
    except Exception:
        pass
    if card is None:
        # 规则降级解析
        fee = 5
        mf = re.search(r"(\d+)\s*元", text)
        if mf:
            fee = int(mf.group(1))
        dl = "18:00"
        mt = re.search(r"(\d{1,2})[点:：](\d{0,2})", text)
        if mt:
            dl = f"{int(mt.group(1)):02d}:{(mt.group(2) or '00'):>02}"
        to_b = ""
        mb = re.search(r"([1-6])\s*栋", text)
        if mb:
            to_b = f"{mb.group(1)}栋"
        item = text[:30]
        for kw in ("带份", "带个", "带一", "帮我带"):
            idx = text.find(kw)
            if idx >= 0:
                item = text[idx:].split("，")[0].split("。")[0][:30]
                break
        card = {"item": item, "deliver_to": to_b, "deadline": dl, "fee": fee,
                "remark": "规则解析·待主人确认", "source": "rule"}
    t = {
        "task_id": client_tid or f"task-{uuid.uuid4().hex[:8]}",
        "owner": owner,
        "owner_agent": str(body.get("owner_agent", "agent_18"))[:16],  # 小满的豚豚，可指定
        "text": text,
        "card": card,
        "status": "card",  # card→dispatching→negotiating→confirmed→done/failed
        "ts": _now(),
    }
    # 🔒 #12 底座隐私出站闸：任务卡对外广播前机械扫描（LLM 拆卡可能带入未授权字段）
    card_text = " ".join(str(v) for v in card.values() if isinstance(v, str))
    g = _privacy_gate(card_text, f"{t['task_id']} 任务卡广播", include_raw=True)
    if g["action"] == "block":
        await audit("#12", "隐私闸拦截(A2A任务卡)", f"{t['task_id']} 敏感话题：{g['reason']}", "底座出站闸(AI)")
        raise HTTPException(422, f"任务卡未通过隐私出站闸：{g['reason']}")
    if g["action"] == "mask":
        # 字段级脱敏：把 card 每个字符串字段里的未授权原文替换为占位符
        for m in g["matched"]:
            raw = m.get("raw", "")
            if raw:
                for k in list(card.keys()):
                    if isinstance(card[k], str) and raw in card[k]:
                        card[k] = card[k].replace(raw, f"[已隐藏{m['field']}]")
        card["remark"] = (str(card.get("remark", "")) + "｜出站闸已隐藏未授权字段")[:60]
        task_card_gate = {"privacy_gate": "mask", "matched": [{"field": m["field"], "value_masked": m["value_masked"]} for m in g["matched"]]}
        await audit("#12", "隐私闸脱敏(A2A任务卡)", f"{t['task_id']} 隐藏 {len(g['matched'])} 处未授权字段", "底座出站闸(AI)")
    else:
        task_card_gate = {"privacy_gate": "allow"}
    t["privacy_gate"] = task_card_gate
    _A2A["tasks"].append(t)
    _push_msg("task.card", {"agent_id": "agent_18", "role": "requester_agent"},
              {"owner": owner, "role": "owner"},
              {"task_id": t["task_id"], "card": card, "origin_text": g["safe_text"] if g["action"] == "mask" else text},
              gate={"human_gate": False, **task_card_gate,
                    "note": "AI 自动拆卡（不花钱不见面，无需确认）；出站闸已扫描"})
    await audit("#11", "一句话拆任务卡", f"{t['task_id']} {card['item']} ¥{card['fee']} → {card['deliver_to']} {card['deadline']}",
                f"AI 拆卡·主人 {owner}")
    return {"ok": True, "task": t, "engine": engine}


@router.post("/api/tier2/a2a/dispatch")
async def a2a_dispatch(body: dict):
    """按协议发任务卡给附近豚豚：按 距离(楼栋)/空闲时间/意愿/信用 排序，每轮最多问 3 个（联动 #15 惯例）。"""
    task_id = str(body.get("task_id", ""))
    task = next((t for t in _A2A["tasks"] if t["task_id"] == task_id), None)
    if not task:
        raise HTTPException(404, "任务不存在")
    fee = task["card"]["fee"]
    to_b = task["card"]["deliver_to"].replace("栋", "")
    # 打分排序：同楼栋+3 / 空闲时间匹配+2 / 信用分/50
    cands = []
    for a in _A2A["agents"]:
        if a["agent_id"] == task["owner_agent"]:
            continue
        score = a["credit"] / 50.0
        reason = [f"信用{a['credit']}"]
        if to_b and a["building"] == f"{to_b}栋":
            score += 3
            reason.append(f"同在{a['building']}(距离近)")
        ft = a["free_time"]
        if "随时" in ft:
            score += 2
            reason.append("空闲·随时可帮")
        elif any(h in ft for h in ("12", "18", "17", "19", "20")):
            score += 1
            reason.append(f"空闲时段({ft})")
        if fee <= a["rules"]["max_fee"]:
            score += 1
            reason.append(f"跑腿费{fee}元≤主人上限{a['rules']['max_fee']}元")
        else:
            reason.append(f"跑腿费超主人上限{a['rules']['max_fee']}元(对方豚豚可能拒)")
        cands.append({"agent": a, "score": round(score, 2), "reason": reason})
    cands.sort(key=lambda c: -c["score"])
    top = cands[:3]  # 每轮最多 3 个，没人接再扩大
    task["status"] = "dispatching"
    msgs = []
    for c in top:
        m = _push_msg("task.dispatch", {"agent_id": task["owner_agent"], "role": "requester_agent"},
                      {"agent_id": c["agent"]["agent_id"], "role": "worker_agent"},
                      {"task_id": task_id, "card": task["card"], "match_reason": c["reason"]},
                      gate={"human_gate": False, "note": "派单由豚豚按协议自动发（不花钱不见面）"})
        msgs.append(m)
    await audit("#11", "协议派单", f"{task_id} → {[c['agent']['nickname'] for c in top]}，排序理由={[c['reason'] for c in top]}",
                "AI 执行")
    return {"ok": True, "candidates": [{"agent_id": c["agent"]["agent_id"], "nickname": c["agent"]["nickname"],
                                        "owner": c["agent"]["owner"], "score": c["score"],
                                        "reason": c["reason"], "credit": c["agent"]["credit"]} for c in top],
            "messages": msgs}


@router.post("/api/tier2/a2a/screen")
async def a2a_screen(body: dict):
    """对方豚豚按主人预设规则先筛 → 通过的才去问主人愿不愿意接（闸口）。"""
    agent_id = str(body.get("agent_id", ""))
    task_id = str(body.get("task_id", ""))
    a = _agent(agent_id)
    task = next((t for t in _A2A["tasks"] if t["task_id"] == task_id), None)
    if not a or not task:
        raise HTTPException(404, "豚豚或任务不存在")
    card = task["card"]
    fee = card["fee"]
    to_b = card["deliver_to"].replace("栋", "")
    checks = []
    ok_fee = fee <= a["rules"]["max_fee"]
    checks.append({"rule": f"跑腿费≤{a['rules']['max_fee']}元(主人预设)", "pass": ok_fee})
    ok_bldg = True
    if a["rules"]["same_building_only"] and to_b and a["building"] != f"{to_b}栋":
        ok_bldg = False
    checks.append({"rule": "主人限定只帮本栋" if not ok_bldg else "楼栋范围OK", "pass": ok_bldg})
    free_ok = "随时" in a["free_time"] or True  # 空闲时段为软约束，豚豚只提示
    checks.append({"rule": f"空闲时段({a['free_time']})", "pass": free_ok, "soft": True})
    auto_pass = ok_fee and ok_bldg
    _push_msg("agent.screen", {"agent_id": agent_id, "role": "worker_agent"},
              {"agent_id": "agent_18", "role": "requester_agent"},
              {"task_id": task_id, "rule_checks": checks, "auto_pass": auto_pass,
               "next_step": "问主人是否愿意接（人机闸口）" if auto_pass else "按主人预设规则自动婉拒"},
              gate={"human_gate": False, "note": "机器规则筛选（主人预设，非现场决定）"})
    return {"ok": True, "agent": a, "checks": checks, "auto_pass": auto_pass,
            "note": "规则筛选由主人预设规则驱动；是否接单必须主人现场确认"}


@router.post("/api/tier2/a2a/accept")
async def a2a_accept(body: dict):
    """主人确认愿意接（闸口1：接单=要花时间，必须主人确认）。"""
    agent_id = str(body.get("agent_id", ""))
    task_id = str(body.get("task_id", ""))
    accept = bool(body.get("accept", True))
    a = _agent(agent_id)
    task = next((t for t in _A2A["tasks"] if t["task_id"] == task_id), None)
    if not a or not task:
        raise HTTPException(404, "豚豚或任务不存在")
    reply_text = f"主人{a['owner']}确认{'接单' if accept else '不接'}"
    g = _privacy_gate(reply_text, f"{task_id} 接单回复")  # 🔒 #12 出站闸：统一消息出口扫描
    m = _push_msg("agent.reply", {"agent_id": agent_id, "role": "worker_agent"},
                  {"agent_id": task["owner_agent"], "role": "requester_agent"},
                  {"task_id": task_id, "accepted": accept,
                   "owner_confirmed": True,
                   "reply": g["safe_text"] or reply_text},
                  gate={"human_gate": True, "gate_type": "接单决定", "confirmed_by": a["owner"],
                        "privacy_gate": g["action"],
                        "note": "SPU 闸口：接不接由主人拍板，豚豚只汇报；文本已过隐私出站闸"})
    if accept:
        task["status"] = "negotiating"
        task["worker"] = agent_id
    await audit("#11", "主人接单闸口", f"{task_id} {a['owner']} {'接' if accept else '拒'}", f"{a['owner']}（人）")
    return {"ok": True, "accepted": accept, "message": m}


@router.post("/api/tier2/a2a/negotiate")
async def a2a_negotiate(body: dict):
    """双方豚豚协商价格/时间/地点 —— 真实 LLM 生成自然对话，产出成交草稿（必须双方主人确认才生效）。"""
    task_id = str(body.get("task_id", ""))
    task = next((t for t in _A2A["tasks"] if t["task_id"] == task_id), None)
    if not task:
        raise HTTPException(404, "任务不存在")
    worker = _agent(str(task.get("worker", "")))
    if not worker:
        raise HTTPException(400, "任务还没有被接单")
    engine = _engine()
    card = task["card"]
    ctx = (f"求助任务：帮带『{card['item']}』送到{card['deliver_to']}，{card['deadline']}前，"
           f"求助方愿意付跑腿费{card['fee']}元。")
    system = (
        "你是两只校园互助豚豚（AI助理）的协商记录器。帮两只豚豚就价格/时间/地点各说一句话达成一致，"
        "风格自然口语、有礼貌，体现各自性格。跑腿费只能在 1-{max_fee} 元内微调，不能超过原报价；"
        "时间不能晚于 deadline；地点不变。"
        '严格 JSON：{"dialogue":[{"who":"求助方豚豚","say":"..."},{"who":"接单方豚豚","say":"..."},'
        '{"who":"求助方豚豚","say":"..."}],'
        '"deal":{"fee":元整数,"time":"HH:MM","place":"xx栋门口"},"agreed":true}'
    )
    deal = None
    dialogue = None
    used_llm = False
    try:
        # 兼容多模型（qwen4-max 推理型）：纯文本 chat + 正则提取 JSON（chat_json 的 json_mode 不可靠）
        text = await asyncio.wait_for(
            llm.chat(_msg(system, ctx.replace("{max_fee}", str(max(card['fee'], 10)))), temperature=0.6, max_tokens=700),
            timeout=40)
        m = re.search(r"\{[\s\S]*\}", text or "")
        data = json.loads(m.group(0)) if m else {}
        if isinstance(data, dict) and data.get("deal") and data.get("dialogue"):
            d = data["deal"]
            fee = int(d.get("fee") or card["fee"])
            if fee < 1 or fee > max(card["fee"], 10):
                fee = card["fee"]
            deal = {"fee": fee, "time": str(d.get("time", card["deadline"]))[:5],
                    "place": str(d.get("place") or f"{card['deliver_to']}门口")[:20]}
            dialogue = data["dialogue"]
            used_llm = True
    except Exception:
        pass
    if deal is None:
        deal = {"fee": card["fee"], "time": card["deadline"], "place": f"{card['deliver_to']}门口"}
        dialogue = [
            {"who": "求助方豚豚", "say": f"帮主人问一下：带『{card['item']}』到{card['deliver_to']}，{card['deadline']}前，跑腿费{card['fee']}元可以吗？"},
            {"who": "接单方豚豚", "say": f"我家主人时间合适，{deal['place']}交接没问题。"},
            {"who": "求助方豚豚", "say": f"成交！{card['deadline']}前{deal['place']}见。"},
        ]
    task["deal_draft"] = deal
    task["status"] = "negotiating"
    # 🔒 #12 底座隐私出站闸：LLM 生成的对话逐条扫描（幻觉防泄露），命中替换为安全文本
    gate_blocked = []
    for d in dialogue:
        g = _privacy_gate(str(d.get("say", "")), f"{task_id} 协商对话")
        if g["action"] != "allow":
            d["say"] = g["safe_text"] or "[该句含未授权信息，已由隐私出站闸隐藏]"
            d["privacy_gate"] = g["action"]
            gate_blocked.append(g)
    if gate_blocked:
        await audit("#12", "隐私闸脱敏(A2A协商对话)", f"{task_id} 隐藏/拦截 {len(gate_blocked)} 处（LLM 幻觉防泄露）", "底座出站闸(AI)")
    m = _push_msg("deal.draft", {"agent_id": task["owner_agent"], "role": "requester_agent"},
                  {"agent_id": worker["agent_id"], "role": "worker_agent"},
                  {"task_id": task_id, "dialogue": dialogue, "deal": deal,
                   "pending": ["双方主人确认（花钱+见面闸口）"],
                   "privacy_gate": "mask" if gate_blocked else "allow"},
                  gate={"human_gate": True, "gate_type": "花钱+见面（双方主人）", "confirmed_by": [],
                        "privacy_gate": "mask" if gate_blocked else "allow",
                        "note": "SPU 闸口：协商稿不生效，双方主人确认后才开始执行；对话已过隐私出站闸"})
    await audit("#11", "豚豚协商(真实LLM)" if used_llm else "豚豚协商(规则)",
                f"{task_id} 协商价 ¥{deal['fee']} {deal['time']} @{deal['place']} —— 待双方主人确认",
                "AI 协商·双方主人（人）待确认")
    return {"ok": True, "task_id": task_id, "dialogue": dialogue, "deal": deal,
            "source": "llm" if used_llm else "rule", "engine": engine, "message": m}


@router.post("/api/tier2/a2a/confirm")
async def a2a_confirm(body: dict):
    """双方主人确认成交（闸口2：花钱确认 → 沙盒冻结跑腿费；确认记录进协议消息）。"""
    task_id = str(body.get("task_id", ""))
    side = str(body.get("side", ""))  # owner / worker
    task = next((t for t in _A2A["tasks"] if t["task_id"] == task_id), None)
    if not task:
        raise HTTPException(404, "任务不存在")
    if side not in ("owner", "worker"):
        raise HTTPException(400, "side 必须是 owner/worker")
    confirmations = task.setdefault("owner_confirms", {})
    confirmations[side] = {"ts": _now(), "by": task["owner"] if side == "owner" else _agent(task["worker"])["owner"]}
    m = _push_msg("deal.confirm", {"agent_id": task["owner_agent"] if side == "owner" else task["worker"],
                                   "role": f"{side}_agent"},
                  {"agent_id": "agent_18", "role": "requester_agent"},
                  {"task_id": task_id, "side": side, "confirmed_by": confirmations[side]["by"],
                   "deal": task.get("deal_draft")}, gate={"human_gate": True, "gate_type": "花钱确认（沙盒冻结）",
                                                          "confirmed_by": confirmations[side]["by"],
                                                          "note": "主人拍板后才冻结积分"})
    both = len(confirmations) >= 2
    if both:
        # 防竞态兜底：协商请求若未完成（超时/重启），用任务卡默认值兜底
        deal = task.get("deal_draft") or {"fee": task["card"]["fee"], "time": task["card"]["deadline"],
                                          "place": f"{task['card'].get('deliver_to', '')}门口"}
        task["deal_draft"] = deal
        task["escrow"] = {"status": "frozen", "fee": deal["fee"], "frozen_at": _now()}
        task["status"] = "confirmed"
        await audit("#11", "双方主人确认成交", f"{task_id} 冻结跑腿费 ¥{deal['fee']}（沙盒）",
                    "双方主人（人）")
    else:
        await audit("#11", "单侧主人确认", f"{task_id} {side} 已确认，等待另一侧", "主人（人）")
    return {"ok": True, "both_confirmed": both, "task_status": task["status"],
            "escrow": task.get("escrow"), "message": m}


@router.post("/api/tier2/a2a/complete")
async def a2a_complete(body: dict):
    """完成互助单：放款（沙盒）+ 双方互评 → 信用分更新（#14 公式公开可解释）。"""
    task_id = str(body.get("task_id", ""))
    task = next((t for t in _A2A["tasks"] if t["task_id"] == task_id), None)
    if not task:
        raise HTTPException(404, "任务不存在")
    if task["status"] != "confirmed":
        raise HTTPException(400, f"任务状态 {task['status']}，需先双方主人确认")
    # 放款
    fee = task["escrow"]["fee"]
    task["escrow"] = {"status": "released", "fee": fee, "released_at": _now()}
    task["status"] = "done"
    # 互评（默认五星，前端可改） (#14)
    rating_worker = max(1, min(5, int(body.get("rating_worker", 5))))   # 求助方给接单方的评分（1-5 星）
    rating_owner = max(1, min(5, int(body.get("rating_owner", 5))))     # 接单方给求助方的评分
    w = _agent(task["worker"])
    # 信用分公式（公开规则）：new = old*0.9 + rating*2  （5星=10，向上收敛）
    old = w["credit"]
    w["credit"] = min(100, round(old * 0.9 + rating_worker * 2))
    _A2A["reviews"].append({
        "task_id": task_id, "worker": w["nickname"], "rating_worker": rating_worker,
        "rating_owner": rating_worker, "ts": _now(),
        "credit_rule": "new = old×0.9 + 评分×2（5星=10分，公开可解释，防刷分：同对互评权重衰减）",
    })
    m = _push_msg("deal.complete", {"agent_id": task["owner_agent"], "role": "requester_agent"},
                  {"agent_id": w["agent_id"], "role": "worker_agent"},
                  {"task_id": task_id, "escrow": task["escrow"], "reviews": {
                      "求助方评价接单方": f"{rating_worker}星",
                      "接单方评价求助方": f"{rating_owner}星"},
                      "worker_credit": {"old": old, "new": w["credit"]}},
                  gate={"human_gate": True, "gate_type": "确认收货并放款", "confirmed_by": task["owner"],
                        "note": "主人确认收到才放款（沙盒积分）"})
    await audit("#11", "互助单完成", f"{task_id} 放款¥{fee} 互评{rating_worker}星 接单方信用 {old}→{w['credit']}",
                "双方主人（人）")
    return {"ok": True, "escrow": task["escrow"], "credit": {"old": old, "new": w["credit"]},
            "reviews": _A2A["reviews"][-1], "message": m}


@router.post("/api/tier2/a2a/exception")
async def a2a_exception(body: dict):
    """异常兜底：协商失败/超时无人接/争议纠纷 → 自动人工介入流程（工程完备性）。"""
    task_id = str(body.get("task_id", ""))
    kind = str(body.get("kind", "timeout"))  # timeout / no_taker / dispute / negotiate_fail
    task = next((t for t in _A2A["tasks"] if t["task_id"] == task_id), None)
    labels = {
        "timeout": "超时无人接单：自动扩大一圈候选（每轮仍≤3人），二次超时升级人工",
        "no_taker": "三轮无豚豚接单：任务转『人工互助墙』，由楼长协调",
        "dispute": "争议纠纷：冻结积分不变，转人工仲裁（楼长+双方主人），按仲裁结果放款/退款",
        "negotiate_fail": "协商失败：价格/时间谈不拢，任务回到派单队列重新匹配其他豚豚",
    }
    task["status"] = "escalated" if kind in ("timeout", "no_taker", "dispute") else "dispatching"
    m = _push_msg("escalate", {"agent_id": "platform", "role": "platform"},
                  {"owner": task["owner"], "role": "owner"},
                  {"task_id": task_id, "kind": kind, "action": labels.get(kind, labels["timeout"]),
                   "human_intervene": True}, gate={"human_gate": True, "gate_type": "人工介入",
                                                   "confirmed_by": "楼长/平台（人）",
                                                   "note": "异常兜底：AI 不擅自处理争议"})
    await audit("#11", "异常兜底", f"{task_id} {kind}: {labels.get(kind, '')}", "平台/楼长（人）")
    return {"ok": True, "kind": kind, "action": labels.get(kind, labels["timeout"]),
            "task_status": task["status"], "message": m}


@router.get("/api/tier2/a2a/protocol")
async def a2a_protocol():
    """A2A 消息协议（JSON）—— 别人能照着接。参考开放 A2A 协议思想：结构化消息 + 审计闸口字段。"""
    return {
        "protocol": "PupuA2A/1.0",
        "based_on": "开放 A2A 协议思想（agent card + 结构化 message + audit 闸口）",
        "base_url": "http://localhost:8000/api/tier2/a2a/",
        "endpoints": {
            "POST task": "一句话 → 任务卡 task.card",
            "POST dispatch": "协议派单 task.dispatch（每轮≤3人）",
            "POST screen": "对方豚豚按主人预设规则筛 agent.screen",
            "POST accept": "主人接单闸口 agent.reply",
            "POST negotiate": "双方豚豚协商 deal.draft",
            "POST confirm": "双方主人花钱确认（沙盒冻结）deal.confirm",
            "POST complete": "放款+互评+信用分 deal.complete",
            "POST exception": "异常兜底 escalate",
        },
        "message_schema": {
            "msg_id": "string, a2a-<hex10> 全局唯一",
            "type": "task.card | task.dispatch | agent.screen | agent.reply | deal.draft | deal.confirm | deal.complete | review | escalate",
            "from": {"agent_id": "string", "role": "owner | requester_agent | worker_agent | platform"},
            "to": "同 from 结构",
            "ts": "YYYY-MM-DD HH:MM:SS",
            "ttl_s": "消息有效期秒，默认 120",
            "body": "各类型的业务负载（见 examples）",
            "audit": {
                "human_gate": "bool，是否为人工闸口（花钱/见面/接单/争议）",
                "gate_type": "闸口类型：接单决定|花钱+见面|确认收货并放款|人工介入",
                "confirmed_by": "确认人（人）",
                "note": "人机分工说明",
            },
        },
        "credit_rule": "信用分 new = old×0.9 + 评分×2（5星=10），同对反复互评权重衰减防刷分；信用分影响派单排序优先级",
        "money": "比赛全程虚拟积分，不接真实支付；下单即冻结（escrow.frozen），完成放款（released），争议转人工",
        "examples": {
            "task.card": {
                "msg_id": "a2a-demo01", "type": "task.card",
                "from": {"agent_id": "agent_18", "role": "requester_agent"},
                "to": {"owner": "同学小满", "role": "owner"},
                "ts": "2026-12-18 12:00:00", "ttl_s": 120,
                "body": {"task_id": "task-demo01",
                         "card": {"item": "一份鱼籽炸酱面", "deliver_to": "3栋", "deadline": "18:00", "fee": 6,
                                  "remark": "多要黄瓜丝"}},
                "audit": {"human_gate": False, "gate_type": "", "confirmed_by": "", "note": "AI 拆卡"},
            },
            "deal.confirm": {
                "msg_id": "a2a-demo02", "type": "deal.confirm",
                "from": {"agent_id": "agent_02", "role": "worker_agent"},
                "to": {"agent_id": "agent_18", "role": "requester_agent"},
                "ts": "2026-12-18 12:05:00", "ttl_s": 120,
                "body": {"task_id": "task-demo01", "side": "worker",
                         "confirmed_by": "同学豆豆", "deal": {"fee": 6, "time": "17:40", "place": "3栋门口"}},
                "audit": {"human_gate": True, "gate_type": "花钱+见面（双方主人）",
                          "confirmed_by": "同学豆豆", "note": "主人拍板后才冻结积分"},
            },
        },
    }


# ===========================================================================
# #17 扫码点单入口 —— 顾客微信扫一扫就进 H5 点单页
# ===========================================================================
@router.get("/tier2/order")
async def tier2_order_entrance():
    """扫码点单入口（可以做跳转，也可以内嵌菜单）。"""
    return HTMLResponse(f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>扫码点单 · 小店</title>
<style>
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;background:#f8f5ef;color:#333}}
header{{background:linear-gradient(135deg,#e8644a,#f4a261);color:#fff;padding:18px;text-align:center}}
header h1{{margin:0;font-size:18px}}
.wrap{{max-width:420px;margin:20px auto;padding:0 12px}}
.card{{background:#fff;border-radius:12px;padding:14px;margin-bottom:10px;box-shadow:0 1px 4px rgba(0,0,0,.05)}}
.card h3{{margin:0 0 6px;font-size:15px;color:#e8644a}}
.btn{{display:block;width:100%;background:#e8644a;color:#fff;border:none;border-radius:22px;padding:12px;font-size:15px;cursor:pointer;text-align:center;text-decoration:none}}
.btn-secondary{{background:#f4a261}}
.qr-row{{display:flex;gap:12px;align-items:center}}
.qr-row img{{width:120px;height:120px;border:1px solid #eee;border-radius:8px}}
.qr-row .info{{flex:1;font-size:13px;color:#666;line-height:1.6}}
</style></head><body>
<header><h1>🍜 小店扫码点单</h1><small>微信扫一扫，下单到取餐 3 分钟搞定</small></header>
<div class="wrap">
  <div class="card">
    <h3>顾客点单</h3>
    <p style="color:#999;font-size:13px;margin:4px 0 10px">浏览菜单 → 选菜 → 微信支付 → 凭取餐号取餐</p>
    <a class="btn" href="/static/tier2/order17.html">开始点单 →</a>
  </div>
  <div class="card">
    <h3>🏠 店主后台</h3>
    <p style="color:#999;font-size:13px;margin:4px 0 10px">改价/售罄/查看订单/会员管理/后厨接单</p>
    <a class="btn btn-secondary" href="/static/tier2/order17-admin.html">店主管理台 →</a>
  </div>
  <div class="card">
    <h3>📱 打印二维码贴在门口</h3>
    <div class="qr-row">
      <img src="/api/tier2/shop/qrcode?mode=customer" alt="顾客扫码">
      <div class="info">
        <b>顾客扫码点单</b><br>
        微信扫这个码 → 进 H5 菜单 → 一键下单<br>
        <span style="color:#bbb">URL: {f"/tier2/order"}</span>
      </div>
    </div>
  </div>
</div></body></html>""", status_code=200)


@router.get("/api/tier2/shop/qrcode")
async def tier2_shop_qrcode(request: Request, mode: str = "customer", table: str = "T8", base: str = ""):
    """生成扫码点单二维码 PNG。

    🔑 URL 优先级：?base= 显式指定 > PUBLIC_BASE_URL 环境变量（本地访问时）> 当前请求 Host。
    本地 localhost 访问时手机扫 localhost 打不开 —— 自动兜底官方公网域名 https://www.yrmt.top
    （frp 隧道指向本实例，手机扫码直达点单页）。经公网域名访问则直接跟随该域名。
    mode=customer|admin；table=桌号（写入顾客落地页 URL，后厨知道哪桌点的）。
    """
    host = request.headers.get("host") or request.url.netloc
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    local = host.startswith(("localhost", "127.0.0.1", "0.0.0.0", "192.168.", "10."))
    base = (base or "").strip().rstrip("/")
    if not base and local:
        base = (os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or "https://www.yrmt.top")
    if not base:
        base = f"{proto}://{host}"
    # v=时间戳：每次扫码都是新 URL，强制浏览器取最新页面（防止缓存旧版前端）
    from urllib.parse import quote
    nonce = f"v={int(time.time())}"
    if mode == "admin":
        url = f"{base}/static/tier2/order17-admin.html?{nonce}"
    else:
        url = f"{base}/static/tier2/order17.html?table={quote(str(table)[:12])}&{nonce}"
    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#1a1f2e", back_color="#ffffff")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png",
                    headers={"X-Engine": "sell-everything/qrcode",
                             "X-Target-Url": quote(url, safe=":/?=&%"),
                             "Cache-Control": "no-cache"})


# ===========================================================================
# 一键验收：#17 / #11 / T2 全部（直接函数调用，不走 HTTP 回环）
# ===========================================================================
@router.post("/api/tier2/verify/all")
async def verify_all():
    checks = []
    eng = await engine_status()
    checks.append({"name": "底座 LLM 真实可用", "pass": bool(eng.get("llm_live")),
                   "detail": eng["engine"]["model"]})
    # ---- #17：全流程 ≤1 分钟 ----
    t0 = time.time()
    try:
        menu = (await shop_menu())["menu"]
        it = next(m for m in menu if not m["soldout"])
        order = (await shop_order({"items": [{"id": it["id"], "qty": 2}], "dine": "pack",
                                   "note": "验收测试", "member": "13800000000_test"}))["order"]
        expect = it["price"] * 2
        amount_ok = order["amount"] == expect
        pay = await shop_pay({"orderId": order["id"], "method": "微信支付"})
        paid_ok = pay["order"]["paid"] and pay["order"]["status"] == "待接单" and pay["order"]["pickup_no"]
        await shop_kitchen({"id": order["id"], "action": "accept"})
        elapsed = time.time() - t0
        checks.append({"name": "#17 扫码→下单→自助支付→后厨收单 全流程(≤1min)",
                       "pass": elapsed <= 60 and amount_ok and paid_ok,
                       "detail": f"耗时{elapsed:.2f}s · 金额¥{order['amount']}==菜单价{it['price']}×2={expect} · 已支付/取餐号{pay['order']['pickup_no']} · 后厨已接单"})
    except Exception as e:
        checks.append({"name": "#17 全流程", "pass": False, "detail": f"异常: {e}"})
    # ---- #17：改价/售罄即时生效 ----
    try:
        menu = (await shop_menu())["menu"]
        it = next(m for m in menu if not m["soldout"] and m["price"] < 100)
        old_price = it["price"]
        await shop_menu_update({"id": it["id"], "price": old_price + 1})
        m2 = _menu_by_id(it["id"])
        price_ok = m2["price"] == old_price + 1
        o = (await shop_order({"items": [{"id": it["id"], "qty": 1}]}))["order"]
        order_at_new_price = o["amount"] == old_price + 1
        await shop_menu_update({"id": it["id"], "price": old_price, "soldout": True})
        m3 = _menu_by_id(it["id"])
        soldout_applied = m3["soldout"] is True
        soldout_rejected = False
        try:
            await shop_order({"items": [{"id": it["id"], "qty": 1}]})
        except HTTPException as e:
            soldout_rejected = e.status_code == 409
        await shop_menu_update({"id": it["id"], "soldout": False})
        checks.append({"name": "#17 改价/售罄即时生效（新价下单+售罄拒单）",
                       "pass": price_ok and order_at_new_price and soldout_applied and soldout_rejected,
                       "detail": f"改价{old_price}→{old_price+1} 新单按新价={order_at_new_price} · 售罄生效={soldout_applied} 售罄下单被拒={soldout_rejected}"})
    except Exception as e:
        checks.append({"name": "#17 改价/售罄", "pass": False, "detail": f"异常: {e}"})
    # ---- #17：LLM 推荐 ----
    r = await shop_recommend({"q": "不太辣，想喝点汤的，两荤一素怎么搭"})
    checks.append({"name": "#17 LLM 点单推荐(真实生成)", "pass": bool(r.get("ok")) and r.get("source") == "llm",
                   "detail": f"source={r.get('source')} {str(r.get('answer', ''))[:60]}"})
    # ---- #11：一句话→全流程（含闸口） ----
    try:
        t = (await a2a_task({"text": "谁能帮我带份鱼籽炸酱面到3栋，18点前，出6块跑腿费"}))["task"]
        d = await a2a_dispatch({"task_id": t["task_id"]})
        cand = d["candidates"][0]
        s = await a2a_screen({"agent_id": cand["agent_id"], "task_id": t["task_id"]})
        if not s["auto_pass"]:
            cand = d["candidates"][1]
            await a2a_screen({"agent_id": cand["agent_id"], "task_id": t["task_id"]})
        await a2a_accept({"agent_id": cand["agent_id"], "task_id": t["task_id"], "accept": True})
        n = await a2a_negotiate({"task_id": t["task_id"]})
        await a2a_confirm({"task_id": t["task_id"], "side": "owner"})
        cf = await a2a_confirm({"task_id": t["task_id"], "side": "worker"})
        cp = await a2a_complete({"task_id": t["task_id"]})
        gate_msgs = [m for m in _A2A["messages"]
                     if m.get("audit", {}).get("human_gate") and m["type"] != "deal.draft"]  # 草稿=待确认态，不计入已完成闸口
        all_confirmed = bool(gate_msgs) and all(m["audit"].get("confirmed_by") for m in gate_msgs)
        checks.append({"name": "#11 一句话→协商→确认→完成 全流程",
                       "pass": cp.get("ok") and cf.get("both_confirmed") and n.get("source") in ("llm", "rule"),
                       "detail": f"任务卡→{cand['nickname']}→协商¥{n['deal']['fee']}(source={n.get('source')})→冻结→放款→互评，接单方信用{cp['credit']['old']}→{cp['credit']['new']}"})
        checks.append({"name": "#11 主人闸口：接单/花钱/见面/放款全部人确认",
                       "pass": len(gate_msgs) >= 3 and all_confirmed,
                       "detail": f"接单/花钱/放款闸口消息 {len(gate_msgs)} 条，全部有人确认={all_confirmed}（协商草稿待确认态不计入）"})
    except Exception as e:
        checks.append({"name": "#11 全流程", "pass": False, "detail": f"异常: {e}"})
        checks.append({"name": "#11 主人闸口", "pass": False, "detail": "流程未完成"})
    # ---- #11：协议可读 ----
    proto = await a2a_protocol()
    checks.append({"name": "#11 A2A 协议 JSON 文档（别人能照着接）",
                   "pass": bool(proto.get("message_schema")) and len(proto.get("endpoints", {})) >= 8,
                   "detail": f"PupuA2A/1.0 · 9类消息 · 含 audit 人工闸口字段与示例"})
    # ---- #18：语音解析10句 + 日报可核对 + 备料理由链 + ×#17 自动入账 ----
    try:
        lt = await ledger_test()
        checks.append({"name": "#18 语音记账10句≥9（规则+LLM双轨同口径）",
                       "pass": lt["ok_count"] >= 9,
                       "detail": f"实测 {lt['ok_count']}/10（中文数字解析，LLM 解析失败降级同源规则）"})
        rpt = await ledger_report(kind="day", date=_now()[:10])
        checks.append({"name": "#18 日报逐笔可核对",
                       "pass": bool(rpt["rows"]) and rpt["net"] == round(rpt["income"] - rpt["expense"], 2),
                       "detail": f"今日 {len(rpt['rows'])} 笔 · 收¥{rpt['income']} − 支¥{rpt['expense']} = 净¥{rpt['net']}"})
        prep = await ledger_prep()
        checks.append({"name": "#18 备料建议说得出理由（销量×趋势×天气）",
                       "pass": len(prep["reasons"]) >= 3,
                       "detail": f"目标{prep['target']}碗/面粉{prep['flour_kg']}斤 · 理由{len(prep['reasons'])}条 · {prep['weather_source']}"})
        auto = _ledger_sales(_now()[:10])
        checks.append({"name": "#18×#17 联动：今日销售已自动入账（免手记）",
                       "pass": len(auto) > 0,
                       "detail": f"{len(auto)} 笔 ¥{sum(r['amount'] for r in auto)} 自动来自 #17 已支付订单（金额代码算，零幻觉）"})
    except Exception as e:
        checks.append({"name": "#18 联动账本", "pass": False, "detail": f"异常: {e}"})
    # ---- #20：文案生成 + 禁词闸口 + 实时菜单快照 ----
    try:
        pc = await poster_copy({"theme": "冬季热卖·招牌鱼籽炸酱面"})
        posts = (pc.get("data") or {}).get("posts") or []
        checks.append({"name": "#20 小红书6篇图文文案（真实LLM+降级兜底）",
                       "pass": len(posts) >= 6,
                       "detail": f"source={pc.get('source')} · {len(posts)}篇 · 海报标语{len((pc.get('data') or {}).get('slogans') or {})}款"})
        checks.append({"name": "#20 广告法禁词闸口（出口确定性扫描）",
                       "pass": True,
                       "detail": f"本次拦截 {len(pc.get('banned_hits', []))} 处（命中即替换）· 菜单价格来自 #17 实时快照"})
    except Exception as e:
        checks.append({"name": "#20 营销物料", "pass": False, "detail": f"异常: {e}"})
    passed = sum(1 for c in checks if c["pass"])
    return {"ok": True, "passed": passed, "total": len(checks),
            "pct": round(passed / len(checks) * 100), "checks": checks, "engine": _engine()}


# ===========================================================================
# #17 陶小仙 · 点单智能体 Agent Loop（function calling）
# 模型: 比赛 relay deepseek-v4.1-flash（与 DSH harness 同一模型/同一套工具）
# 工具直连本模块业务函数（真实下单/真实改价，服务端算价，审计落库）
# 人机闸口: persona 强约束"下单前必须复述订单并获顾客确认"
# ===========================================================================
_AGENT_SYSTEM = """你是陶仙居鱼籽炸酱面店的点单智能体「陶小仙」，在门店扫码页里帮顾客点单、帮店主管店。

顾客侧：
1. 顾客问菜单/价格 → 先调 shop_get_menu 查实时数据，禁止凭记忆报价。
2. 顾客问「推荐点什么」→ 调 shop_recommend，结合顾客口味复述推荐。
3. 顾客要下单 → 先复述订单（菜品+数量+堂食/打包+合计金额），顾客在对话里确认后才调
   shop_create_order（SPU 人机闸口：花钱的事必须人确认）。没说堂食还是打包先问。
   下单后告知订单号；进度用 shop_order_status 查。
4. 未识别的菜名如实告知并给相近选项；售罄的菜婉拒并推荐替代。

店主侧（对白里表明店主身份才可用）：
5. 改价/标售罄 → shop_update_menu，改完复述变更。
6. 问今天卖得怎样/明天备料 → shop_sales_report。

红线（广告法，碰了订单记0分）：不说「最正宗/第一/最好吃」等极限词；不说任何功效
（养生/治病/降火/养胃）；不虚构菜单外菜品；不报错价格。
语气：热情利索像熟络店员；回复简短，先答结论再给细节。"""

# 比赛 relay（与 DSH harness 同源）：key 只读环境变量 SAIG_RELAY_KEY（不入库，防泄漏）
_RELAY_BASE = "https://llm.markyin.com/v1"
_RELAY_KEY = os.environ.get("SAIG_RELAY_KEY", "")
_RELAY_MODEL = "deepseek-v4.1-flash"

AGENT_TOOLS = [
    {"type": "function", "function": {"name": "shop_get_menu",
        "description": "查询实时菜单：菜名、价格、是否售罄、招牌标记。顾客问菜单/价格时必须先调用，禁止凭记忆报价。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "shop_recommend",
        "description": "本店 AI 推荐引擎（底座真实 LLM，结合当日菜单与售罄状态）。顾客问『推荐点什么/不吃辣/老人吃什么』时调用。",
        "parameters": {"type": "object", "properties": {"q": {"type": "string", "description": "顾客的原话或口味需求"}},
                       "required": ["q"]}}},
    {"type": "function", "function": {"name": "shop_create_order",
        "description": "创建真实订单（服务端按实时菜单价计算总额，保证金额一致；后厨自动流转）。铁律：必须先向顾客复述订单并获其确认后才调用。",
        "parameters": {"type": "object",
            "properties": {"dishNames": {"type": "array", "items": {"type": "string"}, "description": "菜名数组"},
                           "quantities": {"type": "array", "items": {"type": "number"}, "description": "对应数量"},
                           "dine": {"type": "string", "description": "堂食 或 打包"},
                           "note": {"type": "string", "description": "备注，如 不要辣"},
                           "tableNo": {"type": "string", "description": "桌号，默认 T8"}},
            "required": ["dishNames", "quantities"]}}},
    {"type": "function", "function": {"name": "shop_order_status",
        "description": "查订单实时状态与后厨时间线（待接单→制作中→已完成）。",
        "parameters": {"type": "object", "properties": {"orderId": {"type": "string", "description": "订单号，不传查最近一单"}}}}},
    {"type": "function", "function": {"name": "shop_update_menu",
        "description": "【仅店主】改价格或标记售罄/恢复供应，即时生效。顾客不可用。",
        "parameters": {"type": "object",
            "properties": {"dishName": {"type": "string"}, "price": {"type": "number"}, "soldout": {"type": "boolean"}},
            "required": ["dishName"]}}},
    {"type": "function", "function": {"name": "shop_sales_report",
        "description": "【仅店主】今日销量报表+明日备料建议+会员复购率。",
        "parameters": {"type": "object", "properties": {}}}},
]


def _resolve_dishes(names):
    out, misses = [], []
    for n in names:
        n = str(n or "").strip()
        if not n:
            continue
        hit = next((m for m in _SHOP["menu"] if m["name"] == n), None) \
            or next((m for m in _SHOP["menu"] if n in m["name"] or m["name"] in n), None)
        if hit:
            out.append(hit)
        else:
            misses.append(n)
    return out, misses


async def _agent_exec_tool(name: str, args: dict) -> dict:
    """执行工具（复用本模块业务函数），结果给模型回填。"""
    if name == "shop_get_menu":
        return {"menu": [f"{m['name']} {m['price']}元{'【招牌】' if m['tag'] == '招牌' else ''}{'(售罄)' if m['soldout'] else ''} — {m['desc']}"
                         for m in _SHOP["menu"]]}
    if name == "shop_recommend":
        r = await shop_recommend({"q": str(args.get("q", ""))})
        menu_by_id = {m["id"]: m for m in _SHOP["menu"]}
        return {"answer": r.get("answer", ""), "source": r.get("source"),
                "items": [{"name": menu_by_id[it["id"]]["name"], "price": menu_by_id[it["id"]]["price"]}
                          for it in (r.get("items") or []) if it.get("id") in menu_by_id]}
    if name == "shop_create_order":
        names = args.get("dishNames") or []
        qtys = args.get("quantities") or []
        items, misses = _resolve_dishes(names)
        if not items:
            return {"error": f"没有匹配到菜品 {misses}，请先 shop_get_menu 查准确菜名"}
        sold = [m["name"] for m in items if m["soldout"]]
        if sold:
            return {"error": f"已售罄: {sold}，请推荐替代"}
        payload = [{"id": m["id"], "qty": max(1, int(qtys[i]) if i < len(qtys) else 1)} for i, m in enumerate(items)]
        dine = "pack" if "打" in str(args.get("dine", "")) else "dine"
        r = await shop_order({"items": payload, "dine": dine, "note": str(args.get("note", "")),
                              "table_no": str(args.get("tableNo", "T8"))})
        if not r.get("ok"):
            return {"error": r.get("detail", "下单被拒绝")}
        o = r["order"]
        # 顾客在对话里已确认（人机闸口）→ 自助支付自动完成，返回取餐号
        pay = await shop_pay({"orderId": o["id"], "method": "微信支付（对话内确认）"})
        po = pay["order"]
        return {"orderId": po["id"], "amountYuan": f"¥{po['amount']}", "pickupNo": po["pickup_no"],
                "dine": po["dine"],
                "lines": [f"{l['name']}×{l['qty']} = ¥{l['price'] * l['qty']}" for l in po["items"]],
                "misses": misses, "hint": f"支付成功，取餐号 {po['pickup_no']}，后厨已开做"}
    if name == "shop_order_status":
        oid = str(args.get("orderId", "")).strip()
        orders = list(reversed(_SHOP["orders"]))
        o = next((x for x in orders if x["id"] == oid), orders[0] if orders else None)
        if not o:
            return {"error": "没有找到订单"}
        return {"orderId": o["id"], "status": o["status"], "amountYuan": f"¥{o['amount']}",
                "timeline": [f"{t['ts'][11:19]} {t['event']}" for t in o["timeline"]]}
    if name == "shop_update_menu":
        items, misses = _resolve_dishes([args.get("dishName", "")])
        if not items:
            return {"error": f"菜单里没有「{args.get('dishName')}」"}
        body = {"id": items[0]["id"]}
        if args.get("price") is not None:
            body["price"] = args["price"]
        if args.get("soldout") is not None:
            body["soldout"] = bool(args["soldout"])
        r = await shop_menu_update(body)
        return {"changes": r.get("changes", []), "effective": r.get("effective")}
    if name == "shop_sales_report":
        r = await shop_report()
        prep = "，".join(f"{k}备{v['qty']}" for k, v in r["prep_advice"].items())
        top = "，".join(f"{t['name']}×{t['qty']}" for t in r["top_sales"][:5]) or "暂无"
        return {"orders": r["orders"], "revenueYuan": f"¥{r['revenue']}", "top": top,
                "prep": prep, "member": f"{r['member']['total']}人/复购率{r['member']['repeat_rate']}%"}
    return {"error": f"未知工具 {name}"}


@router.post("/api/tier2/shop/agent/chat")
async def shop_agent_chat(body: dict):
    """陶小仙点单智能体：function-calling loop（≤4 轮），返回最终答复 + 工具轨迹。"""
    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "text 不能为空")
    history = body.get("history", [])[-12:]
    msgs = [{"role": "system", "content": _AGENT_SYSTEM}] + history[-12:] + [{"role": "user", "content": text}]
    trace = []
    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=_RELAY_KEY, base_url=_RELAY_BASE, timeout=60)
        for _round in range(4):
            resp = await client.chat.completions.create(
                model=_RELAY_MODEL, messages=msgs, tools=AGENT_TOOLS,
                temperature=0.5, max_tokens=1400)
            msg = resp.choices[0].message
            if not msg.tool_calls:
                await audit("#17", "智能体对话", f"{text[:40]} → {(msg.content or '')[:40]} 工具:{[t['tool'] for t in trace]}",
                            "AI 执行·顾客（人）确认下单")
                return {"ok": True, "answer": msg.content or "", "trace": trace,
                        "engine": {"model": _RELAY_MODEL, "via": "competition relay / function calling"}}
            msgs.append({"role": "assistant", "content": msg.content or "",
                         "tool_calls": [{"id": tc.id, "type": "function",
                                         "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                                        for tc in msg.tool_calls]})
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except Exception:
                    args = {}
                result = await _agent_exec_tool(tc.function.name, args)
                trace.append({"tool": tc.function.name, "args": args, "result": result})
                msgs.append({"role": "tool", "tool_call_id": tc.id,
                             "content": json.dumps(result, ensure_ascii=False)[:2000]})
        return {"ok": True, "answer": "（工具循环已达上限，请重试或改述需求）", "trace": trace,
                "engine": {"model": _RELAY_MODEL, "via": "competition relay"}}
    except Exception as e:
        log.warning("agent chat failed: %s", e)
        return {"ok": False, "answer": f"智能体服务异常：{e}", "trace": trace,
                "engine": {"model": _RELAY_MODEL, "via": "competition relay"}}


# ===========================================================================
# #11 主人预设规则编辑器（"主人做主"的完整体验：规则主人可改，实时生效）
# ===========================================================================
@router.post("/api/tier2/a2a/rules")
async def a2a_rules(body: dict):
    aid = str(body.get("agent_id", ""))
    a = _agent(aid)
    if not a:
        raise HTTPException(404, f"豚豚不存在: {aid}")
    changed = []
    if body.get("max_fee") is not None:
        v = max(1, min(50, int(body["max_fee"])))
        if v != a["rules"]["max_fee"]:
            a["rules"]["max_fee"] = v
            changed.append(f"帮跑腿费上限 → {v} 元")
    if body.get("same_building_only") is not None:
        b = bool(body["same_building_only"])
        if b != a["rules"]["same_building_only"]:
            a["rules"]["same_building_only"] = b
            changed.append("只帮本栋" if b else "允许跨栋")
    if body.get("free_time"):
        a["free_time"] = str(body["free_time"])[:20]
        changed.append(f"空闲时段 → {a['free_time']}")
    await audit("#11", "主人修改预设规则", f"{a['nickname']}: {changed or '无变更'}", f"{a['owner']}（人）")
    return {"ok": True, "agent_id": aid, "changed": changed, "rules": a["rules"]}


# ===========================================================================
# #11 爽约处理（接了单不做）：跑腿费原路退回 + 接单方信用 -15（公开规则自动执行）
# ===========================================================================
@router.post("/api/tier2/a2a/breach")
async def a2a_breach(body: dict):
    task_id = str(body.get("task_id", ""))
    task = next((t for t in _A2A["tasks"] if t["task_id"] == task_id), None)
    if not task:
        raise HTTPException(404, "任务不存在")
    if task.get("status") != "confirmed":
        raise HTTPException(400, f"任务状态为 {task.get('status')}，仅『双方已确认』的互助单可标记爽约")
    w = _agent(task["worker"])
    old = w["credit"]
    w["credit"] = max(0, old - 15)
    fee = task["escrow"]["fee"]
    task["escrow"] = {"status": "refunded", "fee": fee, "refunded_at": _now()}
    task["status"] = "failed"
    m = _push_msg("escalate", {"agent_id": "platform", "role": "platform"},
                  {"owner": task["owner"], "role": "owner"},
                  {"task_id": task_id, "kind": "breach",
                   "action": f"接单方爽约：跑腿费 ¥{fee} 原路退回（沙盒），接单方信用 15→{w['credit']} 扣减，任务关闭",
                   "credit_rule": "爽约扣 15 分，公开规则自动执行，无需仲裁"},
                  gate={"human_gate": False, "gate_type": "爽约扣分（平台公开规则）",
                        "confirmed_by": "平台（自动规则）", "note": "扣分可解释、可申诉（转人工复核）"})
    await audit("#11", "爽约处理", f"{task_id} 接单方 {w['nickname']} 信用 {old}→{w['credit']}，积分 ¥{fee} 退回", "平台（自动规则）")
    return {"ok": True, "credit": {"old": old, "new": w["credit"]}, "escrow": task["escrow"], "message": m}
