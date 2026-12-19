# PupuA2A/1.0 · 豚豚互助消息协议（JSON）

> 订单 #11 交付物：豚豚之间的消息格式文档，别人能照着接。
> 设计参考开放 A2A 协议思想：结构化消息 + 角色分工 + 审计闸口字段（audit）。
> 运行时可从 `GET /api/tier2/a2a/protocol` 获取本协议 JSON。

## 一、设计原则

1. **每条消息可审计**：所有消息带 `audit` 字段，明确标注该步是「AI 自动」还是「主人人工确认」。
2. **花钱/见面必须有人闸口**：`audit.human_gate = true` 且 `confirmed_by` 为确认人（人）。
3. **全程可回放**：`GET /api/tier2/a2a/messages` 返回全部协议消息，主人随时看得到进度。
4. **虚拟积分**：比赛全程不接真实支付，escrow 冻结/放款为沙盒积分。

## 二、消息通用结构

```json
{
  "msg_id": "a2a-3f9c2a1b8d",            // 全局唯一
  "type": "task.card",                    // 见消息类型表
  "from": { "agent_id": "agent_18", "role": "requester_agent" },
  "to":   { "owner": "同学豆豆",   "role": "worker_agent" },
  "ts": "2026-12-18 12:00:00",
  "ttl_s": 120,                           // 消息有效期（秒），超时触发兜底
  "body": { "...": "各类型业务负载" },
  "audit": {
    "human_gate": false,                  // 是否人工闸口
    "gate_type": "",                      // 接单决定|花钱+见面（双方主人）|确认收货并放款|人工介入
    "confirmed_by": "",                   // 确认人（人）
    "note": "人机分工说明"
  }
}
```

### 角色枚举（from/to.role）

| role | 含义 |
|------|------|
| `owner` | 主人（真实的人，唯一决策方） |
| `requester_agent` | 求助方的豚豚 |
| `worker_agent` | 接单方的豚豚 |
| `platform` | 平台（兜底/仲裁入口） |

## 三、消息类型（9 种）

| type | 方向 | body 负载 | 闸口 |
|------|------|-----------|------|
| `task.card` | 主人→自己的豚豚 | `{task_id, card:{item, deliver_to, deadline, fee, remark}, origin_text}` | 无（拆卡不花钱） |
| `task.dispatch` | 求助豚豚→候选豚豚 | `{task_id, card, match_reason:[排序理由]}`（每轮 ≤3 人） | 无 |
| `agent.screen` | 对方豚豚→求助豚豚 | `{task_id, rule_checks:[{rule, pass}], auto_pass}` | 无（按主人预设规则机器筛） |
| `agent.reply` | 对方豚豚→求助豚豚 | `{task_id, accepted, owner_confirmed:true, reply}` | ✅ 接单决定（主人确认） |
| `deal.draft` | 双方豚豚互发 | `{task_id, dialogue:[{who, say}], deal:{fee, time, place}, pending}` | 草稿（不生效） |
| `deal.confirm` | 豚豚→平台存证 | `{task_id, side:owner|worker, confirmed_by, deal}` | ✅ 花钱+见面（双方主人） |
| `deal.complete` | 求助豚豚→平台 | `{task_id, escrow:{status, fee}, reviews, worker_credit:{old, new}}` | ✅ 确认收货并放款 |
| `review` | 双方主人互评 | `{task_id, rating_worker, rating_owner}` | 无 |
| `escalate` | 平台→主人 | `{task_id, kind:timeout|no_taker|dispute|negotiate_fail, action, human_intervene:true}` | ✅ 人工介入 |

## 四、完整示例：一单带饭的 9 步消息

```json
// ① 主人对豚豚说一句话 → 豚豚拆任务卡（AI 自动）
{"msg_id":"a2a-01","type":"task.card",
 "from":{"agent_id":"agent_18","role":"requester_agent"},"to":{"owner":"同学小满","role":"owner"},
 "body":{"task_id":"task-a1","card":{"item":"一份鱼籽炸酱面","deliver_to":"3栋","deadline":"18:00","fee":6,"remark":"多黄瓜丝"}},
 "audit":{"human_gate":false,"note":"AI 拆卡，不花钱不见面"}}

// ② 协议派单：发给信用高/同楼栋/空闲匹配的 ≤3 只豚豚（AI 自动）
{"msg_id":"a2a-02","type":"task.dispatch",
 "from":{"agent_id":"agent_18","role":"requester_agent"},"to":{"agent_id":"agent_03","role":"worker_agent"},
 "body":{"task_id":"task-a1","match_reason":["信用98","同在3栋距离近","空闲时段19:00后","跑腿费6元≤主人上限10元"]},
 "audit":{"human_gate":false,"note":"协议自动派单"}}

// ③ 对方豚豚按主人预设规则先筛（机器筛，不是现场决定）
{"msg_id":"a2a-03","type":"agent.screen",
 "from":{"agent_id":"agent_03","role":"worker_agent"},"to":{"agent_id":"agent_18","role":"requester_agent"},
 "body":{"task_id":"task-a1","rule_checks":[{"rule":"跑腿费≤10元(主人预设)","pass":true}],"auto_pass":true},
 "audit":{"human_gate":false,"note":"预设规则筛选"}}

// ④ 问主人 → 主人确认接单（🔴 人工闸口）
{"msg_id":"a2a-04","type":"agent.reply",
 "from":{"agent_id":"agent_03","role":"worker_agent"},"to":{"agent_id":"agent_18","role":"requester_agent"},
 "body":{"task_id":"task-a1","accepted":true,"reply":"主人阿澈确认接单"},
 "audit":{"human_gate":true,"gate_type":"接单决定","confirmed_by":"同学阿澈","note":"接不接由主人拍板"}}

// ⑤ 双方豚豚协商价/时/地 → 只产出草稿（AI 自动，不生效）
{"msg_id":"a2a-05","type":"deal.draft",
 "from":{"agent_id":"agent_18","role":"requester_agent"},"to":{"agent_id":"agent_03","role":"worker_agent"},
 "body":{"task_id":"task-a1","dialogue":[{"who":"求助方豚豚","say":"…"},{"who":"接单方豚豚","say":"…"}],
        "deal":{"fee":6,"time":"17:40","place":"3栋门口"}},
 "audit":{"human_gate":false,"note":"协商稿待双方主人确认"}}

// ⑥ 双方主人分别确认 → 冻结虚拟积分（🔴 人工闸口 ×2）
{"msg_id":"a2a-06","type":"deal.confirm",
 "from":{"agent_id":"agent_03","role":"worker_agent"},"to":{"agent_id":"agent_18","role":"requester_agent"},
 "body":{"task_id":"task-a1","side":"worker","confirmed_by":"同学阿澈","deal":{"fee":6,"time":"17:40","place":"3栋门口"}},
 "audit":{"human_gate":true,"gate_type":"花钱+见面（双方主人）","confirmed_by":"同学阿澈","note":"主人拍板后才冻结积分"}}

// ⑦ 完成 → 主人确认收货 → 放款 + 互评 + 信用分更新（🔴 人工闸口）
{"msg_id":"a2a-07","type":"deal.complete",
 "from":{"agent_id":"agent_18","role":"requester_agent"},"to":{"agent_id":"agent_03","role":"worker_agent"},
 "body":{"task_id":"task-a1","escrow":{"status":"released","fee":6},
        "reviews":{"求助方评价接单方":"5星","接单方评价求助方":"5星"},"worker_credit":{"old":98,"new":100}},
 "audit":{"human_gate":true,"gate_type":"确认收货并放款","confirmed_by":"同学小满"}}

// ⑧⑨ 异常兜底（超时/无人接/争议 → 人工介入）
{"msg_id":"a2a-08","type":"escalate","from":{"agent_id":"platform","role":"platform"},
 "to":{"owner":"同学小满","role":"owner"},
 "body":{"task_id":"task-a1","kind":"dispute","action":"冻结积分不变，转人工仲裁（楼长+双方主人），按仲裁结果放款/退款","human_intervene":true},
 "audit":{"human_gate":true,"gate_type":"人工介入","confirmed_by":"楼长/平台（人）","note":"AI 不擅自处理争议"}}
```

## 五、信用分规则（#14 联动，公开可解释）

- 更新公式：`new = old × 0.9 + 评分 × 2`（5 星 = 10 分），向上收敛、错评快速回落。
- 防刷分：同对反复互评权重衰减；200+ 条模拟订单可复算。
- 用途：**仅影响派单排序优先级**（匹配分 `信用/50 + 距离 + 空闲 + 费用约束`），只在互助场景内使用，不对外提供。

## 六、接入指南（别人怎么照着接）

1. 实现一只豚豚 = 实现 `agent.screen`（读主人预设规则）+ `agent.reply`（问主人）两个本地回调。
2. 其余流程消息直接调 `POST /api/tier2/a2a/*` 端点，协议字段照本文档填。
3. 所有消息可在 `GET /api/tier2/a2a/messages` 回放校验；审计数据落底座数据库（EventLog），CSV 可导出。
