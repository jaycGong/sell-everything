"""每日 PDF 报告生成器 — 痛点分析与实时事件分析。

生成一份专业 PDF 报告，包含:
  - 封面（标题 "每日痛点与事件分析报告" + 日期）
  - 汇总统计（信号、痛点、事件、簇、产品总数）
  - 痛点分析（最近 20 条痛点：平台、目标工具、摘要、情感强度、期望方案类型）
  - 事件分析（事件类型分布、模块分布、最近 20 条事件）
  - 平台分布（痛点按平台分组）
  - 饼图（平台分布）+ 柱状图（事件类型分布）

输出: data/reports/daily_report_YYYYMMDD.pdf
"""
from __future__ import annotations

import asyncio
import io
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")  # 非交互式后端，必须在 pyplot 导入前设置
import matplotlib.pyplot as plt
from matplotlib import font_manager

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from sqlalchemy import desc, func, select

from empire.common.db import (
    DemandCluster,
    EventLog,
    PainItem,
    Product,
    RawSignal,
    SessionLocal,
)
from empire.common.event_bus import get_event_bus

log = logging.getLogger("empire.store.pdf_report")

# ----------------------------------------------------------------------
# 路径与常量
# ----------------------------------------------------------------------
# empire/store/pdf_report.py -> 项目根目录上两级
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DB_PATH = Path(r"d:\work\硚口经信局\sell-everything\empire.db")
REPORT_DIR = Path(r"d:\work\硚口经信局\sell-everything\data\reports")
FONT_PATH = "C:/Windows/Fonts/msyh.ttc"

# 颜色
PRIMARY = colors.HexColor("#1a365d")          # 主色 — 深藏青
ACCENT = colors.HexColor("#2b6cb0")           # 强调色 — 蓝
LIGHT_BG = colors.HexColor("#f7fafc")         # 浅背景
TABLE_HEADER_BG = colors.HexColor("#2b6cb0")   # 表头背景
ALT_ROW = colors.HexColor("#edf2f7")           # 交替行
BORDER = colors.HexColor("#cbd5e0")            # 边框
TEXT_DARK = colors.HexColor("#1a202c")         # 正文
MUTED = colors.HexColor("#718096")             # 次要文字

# 图表配色盘
CHART_COLORS = [
    "#2b6cb0", "#3182ce", "#4299e1", "#63b3ed", "#90cdf4",
    "#1a365d", "#2c5282", "#3b6ea5", "#5577a8", "#7a9cc6",
    "#5a9fd4", "#8bb8e0", "#a8caf0", "#c4dbf5", "#e0edfc",
]

# 字体注册状态
_font_registered = False
_mpl_configured = False


# ----------------------------------------------------------------------
# 字体与样式
# ----------------------------------------------------------------------
def _register_pdf_font() -> None:
    """注册中文字体到 reportlab（仅注册一次）。"""
    global _font_registered
    if _font_registered:
        return
    try:
        pdfmetrics.registerFont(TTFont("CJKFont", FONT_PATH))
        _font_registered = True
        log.info("已注册中文字体 CJKFont -> %s", FONT_PATH)
    except Exception as exc:  # noqa: BLE001
        log.warning("注册中文字体失败，将回退到 Helvetica: %s", exc)
        _font_registered = False


def _configure_matplotlib() -> None:
    """配置 matplotlib 以支持中文渲染（仅配置一次）。"""
    global _mpl_configured
    if _mpl_configured:
        return
    # 尝试把微软雅黑加入字体管理器
    try:
        font_manager.fontManager.addfont(FONT_PATH)
    except Exception:  # noqa: BLE001
        pass
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    _mpl_configured = True


def _font_name() -> str:
    """返回可用的字体名。"""
    return "CJKFont" if _font_registered else "Helvetica"


def _build_styles() -> dict[str, ParagraphStyle]:
    """构建段落样式集合。"""
    _register_pdf_font()
    font = _font_name()

    base = getSampleStyleSheet()

    styles: dict[str, ParagraphStyle] = {}
    styles["cover_title"] = ParagraphStyle(
        "cover_title", parent=base["Title"], fontName=font, fontSize=30,
        textColor=PRIMARY, alignment=TA_CENTER, leading=42, spaceAfter=10,
    )
    styles["cover_sub"] = ParagraphStyle(
        "cover_sub", fontName=font, fontSize=16, textColor=ACCENT,
        alignment=TA_CENTER, leading=24, spaceAfter=6,
    )
    styles["cover_meta"] = ParagraphStyle(
        "cover_meta", fontName=font, fontSize=11, textColor=MUTED,
        alignment=TA_CENTER, leading=18,
    )
    styles["h1"] = ParagraphStyle(
        "h1", fontName=font, fontSize=18, textColor=PRIMARY,
        alignment=TA_LEFT, leading=26, spaceBefore=18, spaceAfter=10,
        borderPadding=(0, 0, 4, 0),
    )
    styles["h2"] = ParagraphStyle(
        "h2", fontName=font, fontSize=13, textColor=ACCENT,
        alignment=TA_LEFT, leading=20, spaceBefore=12, spaceAfter=6,
    )
    styles["body"] = ParagraphStyle(
        "body", fontName=font, fontSize=10, textColor=TEXT_DARK,
        alignment=TA_LEFT, leading=16, spaceAfter=4,
    )
    styles["cell"] = ParagraphStyle(
        "cell", fontName=font, fontSize=8.5, textColor=TEXT_DARK,
        alignment=TA_LEFT, leading=12,
    )
    styles["cell_center"] = ParagraphStyle(
        "cell_center", fontName=font, fontSize=8.5, textColor=TEXT_DARK,
        alignment=TA_CENTER, leading=12,
    )
    styles["cell_bold"] = ParagraphStyle(
        "cell_bold", fontName=font, fontSize=8.5, textColor=colors.white,
        alignment=TA_CENTER, leading=12,
    )
    styles["stat_label"] = ParagraphStyle(
        "stat_label", fontName=font, fontSize=9, textColor=MUTED,
        alignment=TA_CENTER, leading=12,
    )
    styles["stat_value"] = ParagraphStyle(
        "stat_value", fontName=font, fontSize=22, textColor=PRIMARY,
        alignment=TA_CENTER, leading=28,
    )
    styles["footer"] = ParagraphStyle(
        "footer", fontName=font, fontSize=8, textColor=MUTED,
        alignment=TA_CENTER, leading=12,
    )
    return styles


# ----------------------------------------------------------------------
# 数据采集
# ----------------------------------------------------------------------
async def _fetch_summary_stats(session) -> dict[str, int]:
    """汇总统计：信号、痛点、事件、簇、产品总数。"""
    stats: dict[str, int] = {
        "total_signals": 0,
        "total_pain_items": 0,
        "total_events": 0,
        "total_clusters": 0,
        "total_products": 0,
    }
    try:
        stats["total_signals"] = (
            await session.execute(select(func.count(RawSignal.id)))
        ).scalar() or 0
    except Exception as exc:  # noqa: BLE001
        log.warning("查询信号总数失败: %s", exc)

    try:
        stats["total_pain_items"] = (
            await session.execute(select(func.count(PainItem.id)))
        ).scalar() or 0
    except Exception as exc:  # noqa: BLE001
        log.warning("查询痛点总数失败: %s", exc)

    try:
        stats["total_clusters"] = (
            await session.execute(select(func.count(DemandCluster.id)))
        ).scalar() or 0
    except Exception as exc:  # noqa: BLE001
        log.warning("查询簇总数失败: %s", exc)

    try:
        stats["total_products"] = (
            await session.execute(select(func.count(Product.id)))
        ).scalar() or 0
    except Exception as exc:  # noqa: BLE001
        log.warning("查询产品总数失败: %s", exc)

    # 事件总数 — 优先用 ORM；若失败则回退到 SQLite 原生连接
    try:
        stats["total_events"] = (
            await session.execute(select(func.count(EventLog.id)))
        ).scalar() or 0
    except Exception as exc:  # noqa: BLE001
        log.warning("ORM 查询事件总数失败，回退到原生 SQLite: %s", exc)
        stats["total_events"] = _query_event_count_raw()

    return stats


async def _fetch_top_pain_items(session, limit: int = 20) -> list[PainItem]:
    """获取最近 N 条痛点记录。"""
    try:
        stmt = (
            select(PainItem)
            .order_by(desc(PainItem.created_at))
            .limit(limit)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())
    except Exception as exc:  # noqa: BLE001
        log.warning("查询最近痛点失败: %s", exc)
        return []


async def _fetch_platform_distribution(session) -> list[tuple[str, int]]:
    """痛点按平台分组分布。返回 [(platform, count), ...] 降序。"""
    try:
        stmt = (
            select(PainItem.platform, func.count(PainItem.id))
            .group_by(PainItem.platform)
            .order_by(desc(func.count(PainItem.id)))
        )
        result = await session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()]
    except Exception as exc:  # noqa: BLE001
        log.warning("查询平台分布失败: %s", exc)
        return []


async def _fetch_event_type_distribution(session, limit: int = 12) -> list[tuple[str, int]]:
    """事件类型分布（按 short_type 分组）。返回 [(short_type, count), ...] 降序。"""
    try:
        stmt = (
            select(EventLog.short_type, func.count(EventLog.id))
            .group_by(EventLog.short_type)
            .order_by(desc(func.count(EventLog.id)))
            .limit(limit)
        )
        result = await session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()]
    except Exception as exc:  # noqa: BLE001
        log.warning("ORM 查询事件类型分布失败，回退到原生 SQLite: %s", exc)
        return _query_event_distribution_raw("short_type", limit)


async def _fetch_event_module_distribution(session) -> list[tuple[str, int]]:
    """事件模块分布（按 module 分组）。返回 [(module, count), ...] 降序。"""
    try:
        stmt = (
            select(EventLog.module, func.count(EventLog.id))
            .group_by(EventLog.module)
            .order_by(desc(func.count(EventLog.id)))
        )
        result = await session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()]
    except Exception as exc:  # noqa: BLE001
        log.warning("ORM 查询模块分布失败，回退到原生 SQLite: %s", exc)
        return _query_event_distribution_raw("module", 100)


async def _fetch_recent_events(session, limit: int = 20) -> list[EventLog]:
    """获取最近 N 条事件记录。"""
    try:
        stmt = (
            select(EventLog)
            .order_by(desc(EventLog.created_at))
            .limit(limit)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())
    except Exception as exc:  # noqa: BLE001
        log.warning("ORM 查询最近事件失败，回退到原生 SQLite: %s", exc)
        return _query_recent_events_raw(limit)


def _get_live_event_stats() -> dict[str, Any]:
    """从事件总线获取实时流量统计（内存指标）。"""
    try:
        bus = get_event_bus()
        return bus.get_traffic_stats()
    except Exception as exc:  # noqa: BLE001
        log.warning("获取事件总线实时统计失败: %s", exc)
        return {}


# ----------------------------------------------------------------------
# SQLite 原生查询（ORM 失败时的回退方案）
# ----------------------------------------------------------------------
def _raw_connect() -> sqlite3.Connection | None:
    """建立 SQLite 原生连接。"""
    db_path = str(DB_PATH)
    if not DB_PATH.exists():
        # 尝试项目根目录下
        alt = PROJECT_ROOT / "empire.db"
        if alt.exists():
            db_path = str(alt)
    try:
        conn = sqlite3.connect(db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn
    except Exception as exc:  # noqa: BLE001
        log.error("无法连接 SQLite (%s): %s", db_path, exc)
        return None


def _query_event_count_raw() -> int:
    """原生 SQLite 查询事件总数。"""
    conn = _raw_connect()
    if conn is None:
        return 0
    try:
        row = conn.execute("SELECT COUNT(*) FROM event_logs").fetchone()
        return row[0] if row else 0
    except Exception as exc:  # noqa: BLE001
        log.warning("原生查询事件总数失败: %s", exc)
        return 0
    finally:
        conn.close()


def _query_event_distribution_raw(field: str, limit: int) -> list[tuple[str, int]]:
    """原生 SQLite 查询事件分布（按 field 分组）。"""
    # 白名单校验，防止 SQL 注入
    allowed = {"short_type", "module", "severity", "label", "source"}
    if field not in allowed:
        field = "short_type"
    conn = _raw_connect()
    if conn is None:
        return []
    try:
        rows = conn.execute(
            f"SELECT {field} AS k, COUNT(*) AS c FROM event_logs "
            f"GROUP BY {field} ORDER BY c DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [(r["k"] or "(未知)", r["c"]) for r in rows]
    except Exception as exc:  # noqa: BLE001
        log.warning("原生查询事件分布 (%s) 失败: %s", field, exc)
        return []
    finally:
        conn.close()


def _query_recent_events_raw(limit: int) -> list[Any]:
    """原生 SQLite 查询最近事件。返回 list of sqlite3.Row。"""
    conn = _raw_connect()
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT event_id, event_type, short_type, source, subject, "
            "severity, module, label, data_json, created_at "
            "FROM event_logs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return rows
    except Exception as exc:  # noqa: BLE001
        log.warning("原生查询最近事件失败: %s", exc)
        return []
    finally:
        conn.close()


# ----------------------------------------------------------------------
# 图表生成（matplotlib -> PNG in-memory）
# ----------------------------------------------------------------------
def _make_pie_chart(platform_data: list[tuple[str, int]]) -> io.BytesIO | None:
    """生成平台分布饼图，返回 PNG 字节流。"""
    _configure_matplotlib()
    if not platform_data:
        return None

    labels = [p[0] or "(未知)" for p in platform_data]
    values = [p[1] for p in platform_data]

    fig, ax = plt.subplots(figsize=(6.0, 4.2), dpi=150)
    colors_list = CHART_COLORS[: len(labels)]
    wedges, texts, autotexts = ax.pie(
        values,
        labels=labels,
        autopct=lambda pct: f"{pct:.1f}%" if pct >= 3 else "",
        startangle=90,
        colors=colors_list,
        pctdistance=0.72,
        wedgeprops={"edgecolor": "white", "linewidth": 1.5},
        textprops={"fontsize": 9},
    )
    for at in autotexts:
        at.set_color("white")
        at.set_fontsize(8.5)
        at.set_fontweight("bold")
    ax.set_title("痛点平台分布", fontsize=13, color="#1a365d", fontweight="bold", pad=14)
    ax.axis("equal")

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return buf


def _make_bar_chart(event_data: list[tuple[str, int]]) -> io.BytesIO | None:
    """生成事件类型分布柱状图，返回 PNG 字节流。"""
    _configure_matplotlib()
    if not event_data:
        return None

    labels = [e[0] or "(未知)" for e in event_data]
    values = [e[1] for e in event_data]

    # 标签可能较长，做截断
    short_labels = [lbl if len(lbl) <= 18 else lbl[:17] + "…" for lbl in labels]

    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=150)
    bars = ax.bar(
        range(len(values)),
        values,
        color=CHART_COLORS[0],
        edgecolor="#1a365d",
        linewidth=0.6,
    )
    ax.set_xticks(range(len(values)))
    ax.set_xticklabels(short_labels, rotation=35, ha="right", fontsize=8.5)
    ax.set_ylabel("事件数", fontsize=10, color="#1a365d")
    ax.set_title("事件类型分布 (Top)", fontsize=13, color="#1a365d", fontweight="bold", pad=14)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#cbd5e0")
    ax.spines["bottom"].set_color("#cbd5e0")
    ax.tick_params(colors="#4a5568")
    ax.yaxis.grid(True, linestyle="--", alpha=0.4, color="#cbd5e0")
    ax.set_axisbelow(True)

    # 在柱顶标注数值
    for bar, val in zip(bars, values):
        ax.text(
            bar.get_x() + bar.get_width() / 2, bar.get_height(),
            str(val), ha="center", va="bottom", fontsize=8, color="#2d3748",
        )

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return buf


# ----------------------------------------------------------------------
# PDF 构建（reportlab Platypus）
# ----------------------------------------------------------------------
def _cover_page(styles: dict, report_date: datetime) -> list:
    """构建封面。"""
    story: list = []
    date_str = report_date.strftime("%Y年%m月%d日")
    weekday_cn = "星期" + "一二三四五六日"[report_date.weekday()]

    story.append(Spacer(1, 6 * cm))
    story.append(Paragraph("每日痛点与事件分析报告", styles["cover_title"]))
    story.append(Spacer(1, 0.4 * cm))
    story.append(Paragraph("Daily Pain Points &amp; Event Analysis Report", styles["cover_sub"]))
    story.append(Spacer(1, 3 * cm))

    # 日期信息表
    date_table = Table(
        [[Paragraph(f"<b>报告日期</b>", styles["cover_meta"]),
          Paragraph(date_str, styles["cover_meta"])],
         [Paragraph(f"<b>星期</b>", styles["cover_meta"]),
          Paragraph(weekday_cn, styles["cover_meta"])],
         [Paragraph(f"<b>生成时间</b>", styles["cover_meta"]),
          Paragraph(report_date.strftime("%Y-%m-%d %H:%M:%S"), styles["cover_meta"])]],
        colWidths=[4 * cm, 6 * cm],
    )
    date_table.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), _font_name(), 11),
        ("TEXTCOLOR", (0, 0), (-1, -1), MUTED),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(date_table)
    story.append(Spacer(1, 4 * cm))
    story.append(Paragraph("AI 商业帝国 · 智能分析系统", styles["cover_meta"]))
    story.append(PageBreak())
    return story


def _summary_section(stats: dict, styles: dict) -> list:
    """汇总统计卡片。"""
    story: list = []
    story.append(Paragraph("一、汇总统计", styles["h1"]))
    story.append(Paragraph("以下为本系统当前积累的全量数据概览。", styles["body"]))
    story.append(Spacer(1, 0.3 * cm))

    items = [
        ("原始信号", stats.get("total_signals", 0)),
        ("痛点条目", stats.get("total_pain_items", 0)),
        ("事件日志", stats.get("total_events", 0)),
        ("需求簇", stats.get("total_clusters", 0)),
        ("数字产品", stats.get("total_products", 0)),
    ]

    # 每个统计项一个单元格
    cell_data = []
    row = []
    for label, value in items:
        cell = [
            [Paragraph(str(value), styles["stat_value"])],
            [Paragraph(label, styles["stat_label"])],
        ]
        row.append(cell)
    cell_data.append(row)

    col_width = (17 * cm) / len(items)
    summary_table = Table(cell_data, colWidths=[col_width] * len(items))
    summary_table.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1, ACCENT),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 12),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
    ]))
    story.append(summary_table)
    story.append(Spacer(1, 0.6 * cm))
    return story


def _pain_points_section(pains: list, styles: dict) -> list:
    """痛点分析 — 最近 20 条。"""
    story: list = []
    story.append(Paragraph("二、痛点分析", styles["h1"]))
    story.append(
        Paragraph(f"以下为最近 {len(pains)} 条痛点记录，按创建时间倒序排列。", styles["body"]),
    )
    story.append(Spacer(1, 0.3 * cm))

    if not pains:
        story.append(Paragraph("（暂无痛点数据）", styles["body"]))
        story.append(Spacer(1, 0.4 * cm))
        return story

    # 表头
    header = [
        Paragraph("#", styles["cell_bold"]),
        Paragraph("平台", styles["cell_bold"]),
        Paragraph("目标工具", styles["cell_bold"]),
        Paragraph("痛点摘要", styles["cell_bold"]),
        Paragraph("强度", styles["cell_bold"]),
        Paragraph("期望方案类型", styles["cell_bold"]),
    ]
    rows = [header]
    for idx, p in enumerate(pains, start=1):
        rows.append([
            Paragraph(str(idx), styles["cell_center"]),
            Paragraph(str(p.platform or "-"), styles["cell_center"]),
            Paragraph(str(p.target_tool or "-"), styles["cell"]),
            Paragraph(str(p.pain_summary or "-"), styles["cell"]),
            Paragraph(str(p.sentiment_intensity), styles["cell_center"]),
            Paragraph(str(p.desired_solution_type or "-"), styles["cell_center"]),
        ])

    col_widths = [0.8 * cm, 2.2 * cm, 2.8 * cm, 6.7 * cm, 1.3 * cm, 3.2 * cm]
    tbl = Table(rows, colWidths=col_widths, repeatRows=1)
    style_cmds: list = [
        ("BACKGROUND", (0, 0), (-1, 0), TABLE_HEADER_BG),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONT", (0, 0), (-1, 0), _font_name(), 8.5),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    # 交替行背景
    for i in range(1, len(rows)):
        if i % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), ALT_ROW))
    tbl.setStyle(TableStyle(style_cmds))
    story.append(tbl)
    story.append(Spacer(1, 0.4 * cm))
    return story


def _event_distribution_section(
    type_dist: list, module_dist: list, styles: dict
) -> list:
    """事件类型分布 + 模块分布表格。"""
    story: list = []
    story.append(Paragraph("三、事件分析", styles["h1"]))

    # --- 事件类型分布 ---
    story.append(Paragraph("3.1 事件类型分布", styles["h2"]))
    if type_dist:
        total = sum(c for _, c in type_dist) or 1
        header = [
            Paragraph("事件类型 (short_type)", styles["cell_bold"]),
            Paragraph("数量", styles["cell_bold"]),
            Paragraph("占比", styles["cell_bold"]),
        ]
        rows = [header]
        for tp, cnt in type_dist:
            rows.append([
                Paragraph(str(tp or "(未知)"), styles["cell"]),
                Paragraph(str(cnt), styles["cell_center"]),
                Paragraph(f"{cnt / total * 100:.1f}%", styles["cell_center"]),
            ])
        tbl = Table(rows, colWidths=[9 * cm, 4 * cm, 4 * cm], repeatRows=1)
        style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), TABLE_HEADER_BG),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONT", (0, 0), (-1, 0), _font_name(), 8.5),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
        for i in range(1, len(rows)):
            if i % 2 == 0:
                style_cmds.append(("BACKGROUND", (0, i), (-1, i), ALT_ROW))
        tbl.setStyle(TableStyle(style_cmds))
        story.append(tbl)
    else:
        story.append(Paragraph("（暂无事件数据）", styles["body"]))
    story.append(Spacer(1, 0.4 * cm))

    # --- 模块分布 ---
    story.append(Paragraph("3.2 模块分布", styles["h2"]))
    if module_dist:
        total = sum(c for _, c in module_dist) or 1
        header = [
            Paragraph("模块", styles["cell_bold"]),
            Paragraph("数量", styles["cell_bold"]),
            Paragraph("占比", styles["cell_bold"]),
        ]
        rows = [header]
        for mod, cnt in module_dist:
            rows.append([
                Paragraph(str(mod or "(未知)"), styles["cell_center"]),
                Paragraph(str(cnt), styles["cell_center"]),
                Paragraph(f"{cnt / total * 100:.1f}%", styles["cell_center"]),
            ])
        tbl = Table(rows, colWidths=[9 * cm, 4 * cm, 4 * cm], repeatRows=1)
        style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), TABLE_HEADER_BG),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONT", (0, 0), (-1, 0), _font_name(), 8.5),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
        for i in range(1, len(rows)):
            if i % 2 == 0:
                style_cmds.append(("BACKGROUND", (0, i), (-1, i), ALT_ROW))
        tbl.setStyle(TableStyle(style_cmds))
        story.append(tbl)
    else:
        story.append(Paragraph("（暂无模块数据）", styles["body"]))
    story.append(Spacer(1, 0.4 * cm))
    return story


def _recent_events_section(events: list, styles: dict) -> list:
    """最近 20 条事件列表。"""
    story: list = []
    story.append(Paragraph("3.3 最近事件记录", styles["h2"]))
    story.append(
        Paragraph(f"以下为最近 {len(events)} 条事件，按时间倒序排列。", styles["body"]),
    )
    story.append(Spacer(1, 0.2 * cm))

    if not events:
        story.append(Paragraph("（暂无事件记录）", styles["body"]))
        story.append(Spacer(1, 0.4 * cm))
        return story

    header = [
        Paragraph("时间", styles["cell_bold"]),
        Paragraph("类型", styles["cell_bold"]),
        Paragraph("模块", styles["cell_bold"]),
        Paragraph("主题 (subject)", styles["cell_bold"]),
    ]
    rows = [header]
    for ev in events:
        # 兼容 ORM 对象与 sqlite3.Row
        created = _get_attr(ev, "created_at")
        short_type = _get_attr(ev, "short_type", _get_attr(ev, "event_type", ""))
        module = _get_attr(ev, "module", "")
        subject = _get_attr(ev, "subject", "")

        ts = _format_dt(created)
        rows.append([
            Paragraph(ts, styles["cell_center"]),
            Paragraph(str(short_type or "-"), styles["cell"]),
            Paragraph(str(module or "-"), styles["cell_center"]),
            Paragraph(str(subject or "-"), styles["cell"]),
        ])

    col_widths = [3.6 * cm, 4.4 * cm, 2.5 * cm, 6.5 * cm]
    tbl = Table(rows, colWidths=col_widths, repeatRows=1)
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), TABLE_HEADER_BG),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONT", (0, 0), (-1, 0), _font_name(), 8.5),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    for i in range(1, len(rows)):
        if i % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), ALT_ROW))
    tbl.setStyle(TableStyle(style_cmds))
    story.append(tbl)
    story.append(Spacer(1, 0.4 * cm))
    return story


def _charts_section(
    platform_data: list, type_data: list, styles: dict
) -> list:
    """图表区 — 平台饼图 + 事件类型柱状图。"""
    story: list = []
    story.append(Paragraph("四、可视化图表", styles["h1"]))
    story.append(Spacer(1, 0.2 * cm))

    # 饼图
    story.append(Paragraph("4.1 痛点平台分布（饼图）", styles["h2"]))
    pie_buf = _make_pie_chart(platform_data)
    if pie_buf:
        img = Image(pie_buf, width=12 * cm, height=8.4 * cm)
        story.append(img)
    else:
        story.append(Paragraph("（无平台数据，无法生成饼图）", styles["body"]))
    story.append(Spacer(1, 0.5 * cm))

    # 柱状图
    story.append(Paragraph("4.2 事件类型分布（柱状图）", styles["h2"]))
    bar_buf = _make_bar_chart(type_data)
    if bar_buf:
        img = Image(bar_buf, width=15 * cm, height=8.4 * cm)
        story.append(img)
    else:
        story.append(Paragraph("（无事件数据，无法生成柱状图）", styles["body"]))
    story.append(Spacer(1, 0.4 * cm))
    return story


def _platform_breakdown_section(platform_data: list, styles: dict) -> list:
    """平台分布详情表。"""
    story: list = []
    story.append(Paragraph("五、平台分布明细", styles["h1"]))
    story.append(Paragraph("痛点条目按平台分组统计。", styles["body"]))
    story.append(Spacer(1, 0.2 * cm))

    if not platform_data:
        story.append(Paragraph("（暂无平台分布数据）", styles["body"]))
        story.append(Spacer(1, 0.4 * cm))
        return story

    total = sum(c for _, c in platform_data) or 1
    header = [
        Paragraph("平台", styles["cell_bold"]),
        Paragraph("痛点数", styles["cell_bold"]),
        Paragraph("占比", styles["cell_bold"]),
        Paragraph("可视化占比", styles["cell_bold"]),
    ]
    rows = [header]
    for plat, cnt in platform_data:
        pct = cnt / total * 100
        # 简易进度条文字
        bar_len = int(pct / 100 * 20)
        bar = "█" * bar_len + "░" * (20 - bar_len)
        rows.append([
            Paragraph(str(plat or "(未知)"), styles["cell_center"]),
            Paragraph(str(cnt), styles["cell_center"]),
            Paragraph(f"{pct:.1f}%", styles["cell_center"]),
            Paragraph(f"<font face='{_font_name()}'>{bar}</font>", styles["cell"]),
        ])
    # 合计行
    rows.append([
        Paragraph("<b>合计</b>", styles["cell_center"]),
        Paragraph(f"<b>{total}</b>", styles["cell_center"]),
        Paragraph("<b>100.0%</b>", styles["cell_center"]),
        Paragraph("", styles["cell"]),
    ])

    col_widths = [4 * cm, 3 * cm, 3 * cm, 7 * cm]
    tbl = Table(rows, colWidths=col_widths, repeatRows=1)
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), TABLE_HEADER_BG),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONT", (0, 0), (-1, 0), _font_name(), 8.5),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("BACKGROUND", (0, -1), (-1, -1), LIGHT_BG),  # 合计行
        ("LINEABOVE", (0, -1), (-1, -1), 1, ACCENT),
    ]
    for i in range(1, len(rows) - 1):
        if i % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), ALT_ROW))
    tbl.setStyle(TableStyle(style_cmds))
    story.append(tbl)
    story.append(Spacer(1, 0.4 * cm))
    return story


def _live_stats_section(live_stats: dict, styles: dict) -> list:
    """实时事件总线流量统计（补充）。"""
    story: list = []
    if not live_stats:
        return story

    story.append(Paragraph("六、实时流量统计", styles["h1"]))
    story.append(Paragraph("以下数据来自事件总线内存指标（自上次系统启动起）。", styles["body"]))
    story.append(Spacer(1, 0.2 * cm))

    latency = live_stats.get("latency_ms", {})
    rows = [
        ["指标", "数值"],
        ["总事件数 (本次启动)", str(live_stats.get("total_events", 0))],
        ["总错误数", str(live_stats.get("total_errors", 0))],
        ["错误率", f"{live_stats.get('error_rate', 0)}%"],
        ["事件速率 (每分钟)", str(live_stats.get("events_per_min", 0))],
        ["近5分钟事件数", str(live_stats.get("events_5min", 0))],
        ["近1小时事件数", str(live_stats.get("events_1hour", 0))],
        ["P50 延迟 (ms)", str(latency.get("p50", 0))],
        ["P95 延迟 (ms)", str(latency.get("p95", 0))],
        ["P99 延迟 (ms)", str(latency.get("p99", 0))],
        ["健康评分", f"{live_stats.get('health_score', 0)}/100"],
        ["活跃 SSE 订阅者", str(live_stats.get("active_subscribers", 0))],
    ]
    # 用 Paragraph 包装中文
    para_rows = []
    for i, (k, v) in enumerate(rows):
        if i == 0:
            para_rows.append([
                Paragraph(k, styles["cell_bold"]),
                Paragraph(v, styles["cell_bold"]),
            ])
        else:
            para_rows.append([
                Paragraph(k, styles["cell"]),
                Paragraph(v, styles["cell_center"]),
            ])

    tbl = Table(para_rows, colWidths=[8.5 * cm, 8.5 * cm], repeatRows=1)
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), TABLE_HEADER_BG),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONT", (0, 0), (-1, 0), _font_name(), 8.5),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    for i in range(1, len(para_rows)):
        if i % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), ALT_ROW))
    tbl.setStyle(TableStyle(style_cmds))
    story.append(tbl)
    story.append(Spacer(1, 0.4 * cm))
    return story


# ----------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------
def _get_attr(obj: Any, name: str, default: Any = None) -> Any:
    """从 ORM 对象或 sqlite3.Row 安全取属性。"""
    if obj is None:
        return default
    # sqlite3.Row 支持键访问
    try:
        return obj[name]
    except (KeyError, TypeError, ValueError):
        pass
    return getattr(obj, name, default)


def _format_dt(dt: Any) -> str:
    """格式化日期时间。"""
    if dt is None:
        return "-"
    if isinstance(dt, str):
        return dt[:19].replace("T", " ")
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return str(dt)[:19]


def _page_footer(canvas, doc):
    """每页页脚 — 页码与生成信息。"""
    _register_pdf_font()
    font = _font_name()
    canvas.saveState()
    canvas.setFont(font, 8)
    canvas.setFillColor(MUTED)
    # 左侧 — 报告名
    canvas.drawString(2 * cm, 1 * cm, "每日痛点与事件分析报告")
    # 右侧 — 页码
    page_num = canvas.getPageNumber()
    canvas.drawRightString(A4[0] - 2 * cm, 1 * cm, f"第 {page_num} 页")
    # 顶部分隔线
    canvas.setStrokeColor(BORDER)
    canvas.setLineWidth(0.5)
    canvas.line(2 * cm, 1.3 * cm, A4[0] - 2 * cm, 1.3 * cm)
    canvas.restoreState()


# ----------------------------------------------------------------------
# 主入口
# ----------------------------------------------------------------------
async def generate_daily_report() -> str:
    """生成每日 PDF 报告。返回文件路径。

    流程:
      1. 注册字体 + 配置 matplotlib
      2. 异步采集数据（痛点、事件、平台分布、实时统计）
      3. 构建 PDF 各章节
      4. 保存到 data/reports/daily_report_YYYYMMDD.pdf
    """
    # 准备
    _register_pdf_font()
    _configure_matplotlib()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    report_date = datetime.now(timezone.utc)
    date_tag = report_date.strftime("%Y%m%d")
    filename = f"daily_report_{date_tag}.pdf"
    filepath = REPORT_DIR / filename

    log.info("开始生成每日报告: %s", filepath)

    # --- 数据采集 ---
    async with SessionLocal() as session:
        stats = await _fetch_summary_stats(session)
        pains = await _fetch_top_pain_items(session, limit=20)
        platform_data = await _fetch_platform_distribution(session)
        type_dist = await _fetch_event_type_distribution(session, limit=12)
        module_dist = await _fetch_event_module_distribution(session)
        recent_events = await _fetch_recent_events(session, limit=20)

    live_stats = _get_live_event_stats()

    log.info(
        "数据采集完成: 信号=%d, 痛点=%d, 事件=%d, 平台分布=%d, 事件类型=%d",
        stats.get("total_signals", 0),
        stats.get("total_pain_items", 0),
        stats.get("total_events", 0),
        len(platform_data),
        len(type_dist),
    )

    # --- 构建 PDF ---
    styles = _build_styles()
    story: list = []

    story.extend(_cover_page(styles, report_date))
    story.extend(_summary_section(stats, styles))
    story.extend(_pain_points_section(pains, styles))
    story.extend(_event_distribution_section(type_dist, module_dist, styles))
    story.extend(_recent_events_section(recent_events, styles))
    story.append(PageBreak())
    story.extend(_charts_section(platform_data, type_dist, styles))
    story.extend(_platform_breakdown_section(platform_data, styles))
    story.extend(_live_stats_section(live_stats, styles))

    # 构建 PDF 文档
    doc = SimpleDocTemplate(
        str(filepath),
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        title="每日痛点与事件分析报告",
        author="AI 商业帝国",
    )
    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)

    log.info("每日报告生成完成: %s (%.1f KB)", filepath, filepath.stat().st_size / 1024)
    return str(filepath)


def generate_report_sync() -> str:
    """同步包装器 — 在同步上下文中调用 generate_daily_report。"""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # 已有运行中的事件循环（如 FastAPI），新建独立循环执行
            import threading

            result: list[str | None] = [None]
            error: list[Exception | None] = [None]

            def _run():
                try:
                    new_loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(new_loop)
                    result[0] = new_loop.run_until_complete(generate_daily_report())
                    new_loop.close()
                except Exception as exc:  # noqa: BLE001
                    error[0] = exc

            t = threading.Thread(target=_run, daemon=True)
            t.start()
            t.join()
            if error[0]:
                raise error[0]
            if result[0] is None:
                raise RuntimeError("报告生成失败：未返回文件路径")
            return result[0]
    except RuntimeError:
        # 没有事件循环，直接新建
        pass

    return asyncio.run(generate_daily_report())


# ----------------------------------------------------------------------
# CLI 直接运行
# ----------------------------------------------------------------------
if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    path = generate_report_sync()
    print(f"报告已生成: {path}")
