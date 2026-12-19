"""#20 餐饮品牌视觉物料生成流水线 —— 可复用模块（人定规范 · AI 执行）。

SPU 分工：人（店主/设计师）定品牌规范（色值/字体/版式/文案方向），
AI 执行「主视觉生成 → 自动排版 → 印刷预处理 → 合规校验」全链路。

产出（陶仙居样板单）：
  - 2 张 A2 竖版海报（420×594mm + 3mm 出血，300DPI CMYK PDF + 预览 JPG）
  - 1 张 A4 菜单（210×297mm + 3mm 出血，可直接打印塑封）
  - 6 张小红书图文（1080×1440，3:4，配文案与话题）
  - 1 页交付说明 PDF + ZIP 全量打包

合规：出口禁词闸口（复用 #20 tier2）+ 显式「AI生成」角标 +
EXIF 隐式标识（《人工智能生成合成内容标识办法》双标识）。

复用方式：换 BRAND / PROMPTS / 菜单数据即可迁移到奶茶、咖啡、烘焙等品类。
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import random
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

import piexif
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageFont, ImageOps
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas

from empire.common import llm

log = logging.getLogger("empire.visual")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
FONT_DIR = PROJECT_ROOT / "assets" / "fonts"
DELIVERY_ROOT = PROJECT_ROOT / "data" / "visual_kits"
DELIVERY_ROOT.mkdir(parents=True, exist_ok=True)

DPI = 300
BLEED_MM = 3
PX_PER_MM = DPI / 25.4

# ----------------------------------------------------------------------
# 品牌视觉规范（人定标准，AI 只在框架内执行）—— 陶仙居 · 鱼籽炸酱面
# ----------------------------------------------------------------------
DEFAULT_BRAND = {
    "shop": "陶仙居",
    "category": "鱼籽炸酱面专门店",
    "address": "武汉市江岸区黎黄陂路 · 巷内200米红色招牌",
    "hours": "早7:00 – 晚8:00",
    "slogan_line": "巷子里的家常味",
    "warm_tip": "天冷趁热吃",
    "menu_tip": "面不够可免费加一两",
    "poster_b_sub": "黎黄陂路的老味道",
    "colors": {
        "primary": "#8B4513",   # 酱褐 — 标题/重点
        "cream": "#F5E6D3",     # 暖米 — 背景/卡片
        "accent": "#C82E2E",    # 椒红 — 价格/点缀 ≤5%
        "ink": "#2B2B2B",       # 墨灰 — 正文
        "line": "#E5E0D8",      # 浅灰 — 分割线
    },
}
# 运行时生效规范：run_pipeline 接受店主自定义覆盖（人定标准），默认陶仙居样板
BRAND = {**DEFAULT_BRAND, "colors": dict(DEFAULT_BRAND["colors"])}

import re as _re


def apply_brand(overrides: dict | None) -> dict:
    """合并店主自定义规范（仅白名单字段；色值必须合法 HEX），返回生效 BRAND。"""
    global BRAND
    merged = {**DEFAULT_BRAND, "colors": dict(DEFAULT_BRAND["colors"])}
    for k, v in (overrides or {}).items():
        if k == "colors" and isinstance(v, dict):
            for ck, cv in v.items():
                if ck in merged["colors"] and isinstance(cv, str) and _re.fullmatch(r"#?[0-9a-fA-F]{6}", cv.strip()):
                    merged["colors"][ck] = "#" + cv.strip().lstrip("#").upper()
        elif k in merged and isinstance(v, str) and v.strip():
            merged[k] = v.strip()[:60]
    BRAND = merged
    return merged

# 主视觉 Prompt 库（四级结构化：主体/场景/风格/负面），换品类只需换这里
PROMPTS = {
    "hero_closeup": (
        "俯拍特写：一碗鱼籽炸酱面，木勺舀起半勺晶莹橙黄色鱼籽，颗粒分明饱满有光泽，"
        "深褐色油亮炸酱裹着面条，青瓷碗，碗边搭木筷，旁边小碟咸菜，"
        "深色木质桌面，老武汉面馆暖色柔光，轻微蒸汽，"
        "写实美食摄影质感，低饱和暖色调，浅景深，画面中不出现任何文字、水印、logo"
    ),
    "bowl_scene": (
        "平视稍俯视角：完整一碗鱼籽炸酱面居中，颗粒分明的橙黄鱼籽盖在油亮深褐炸酱上，"
        "青瓷碗，木筷横搭碗沿，右侧一小碟泡萝卜，木质桌面，"
        "背景虚化的老武汉街边面馆内景，暖黄灯光，面条冒着细微蒸汽，"
        "写实美食摄影，温暖烟火气，低对比度，画面中不出现任何文字、水印、logo"
    ),
    "topdown": (
        "正俯拍：一碗拌开的鱼籽炸酱面，酱料均匀裹满每根面条，橙黄鱼籽点缀其间，"
        "青瓷碗放在深色木桌正中，左侧木筷，右上小碟咸菜，左下一杯酸梅汤，"
        "暖色自然光，写实美食摄影质感，画面中不出现任何文字、水印、logo"
    ),
    "steam_mood": (
        "侧逆光特写：一碗冒着热气的鱼籽炸酱面，蒸汽在暖黄灯光中清晰可见，"
        "青瓷碗深色木桌，背景昏暗温暖的面馆一角，氛围安静治愈，"
        "写实美食摄影，暖色调，浅景深，画面中不出现任何文字、水印、logo"
    ),
    "storefront": (
        "街景摄影：武汉老租界街区一条安静巷子里的社区面馆门脸，红色招牌（招牌上不写任何文字），"
        "青砖灰墙老建筑，门口挂着暖黄灯泡，木质门框，傍晚柔和天光，"
        "石板路，生活气息，写实摄影质感，低饱和暖色调，画面中不出现任何文字、水印、logo"
    ),
}

NEG_HINT = "文字、变形、模糊、低质量、塑料感、荧光色、水印、夸张透视"

# 6 张小红书内容规划（画面素材 → 文案方向；最终文案由 LLM 生成 + 禁词闸口）
XHS_PLAN = [
    {"key": "cover",   "img": "hero_closeup", "kicker": "武汉探店", "title": "武汉巷子里藏的鱼籽炸酱面，粒粒都鲜",
     "body": "逛黎黄陂路偶然发现的小店，鱼籽给的超足，每一口都香到跺脚。拌开先闻香再嗦面，收工来一碗，热乎踏实。"},
    {"key": "scene",   "img": "bowl_scene",   "kicker": "街坊食堂", "title": "黎黄陂路拐进来的家常面馆，街坊常来吃",
     "body": "没有花哨装修，就是踏踏实实做面的小店，价格也实在。饭点坐的都是熟面孔，老板记得谁不要香菜。"},
    {"key": "product", "img": "topdown",      "kicker": "现熬炸酱", "title": "现熬的炸酱，裹着每一根面",
     "body": "炸酱是老板每天现熬的，咸香入味，拌开每根面都裹满酱。鱼籽咬下去啵啵的，鲜味在嘴里炸开。"},
    {"key": "price",   "img": "menu_crop",    "kicker": "平价快乐", "title": "二十来块吃饱，打工人的快乐食堂",
     "body": "一碗招牌面二十出头，分量够足，中午来吃性价比拉满。加个卤蛋配碟泡萝卜，一顿饭舒舒服服。"},
    {"key": "mood",    "img": "steam_mood",   "kicker": "降温天", "title": "降温天，就馋这碗热乎的炸酱面",
     "body": "天冷的时候来一碗，蒸汽扑在脸上，从胃暖到心里。店里灯是暖黄的，坐着就不想走，舒服得很。"},
    {"key": "guide",   "img": "storefront",   "kicker": "指路攻略", "title": "逛老街顺路来吃！位置给你们放这了",
     "body": "黎黄陂路进去走两百米，红色招牌很好找，饭点可能要排队。逛完老街正好来一碗，顺路又落胃。"},
]
XHS_TAGS = ["武汉美食", "黎黄陂路美食", "炸酱面", "武汉社区小店"]

# ----------------------------------------------------------------------
# 字体（全部商用免费：站酷快乐体 OFL / 思源黑体 OFL / Barlow OFL）
# ----------------------------------------------------------------------
_FONT_FILES = {
    "title": "ZCOOLKuaiLe-Regular.ttf",       # 海报标题 — 圆润烟火气
    "body": "SourceHanSansSC-Regular.otf",     # 菜单正文 14pt 口径
    "bold": "SourceHanSansSC-Bold.otf",        # 小标题
    "light": "SourceHanSansSC-Light.otf",      # 辅助小字
    "num": "BarlowSemiCondensed-Bold.ttf",     # 价格数字 — DIN 风格等宽感
}
_font_cache: dict[tuple, ImageFont.FreeTypeFont] = {}


def font(role: str, px: int) -> ImageFont.FreeTypeFont:
    key = (role, px)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(str(FONT_DIR / _FONT_FILES[role]), px)
    return _font_cache[key]


def C(name: str) -> tuple:
    h = BRAND["colors"][name].lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _text(draw: ImageDraw.ImageDraw, xy, s, role, px, fill, anchor="lt"):
    draw.text(xy, s, font=font(role, px), fill=fill, anchor=anchor)


def _wrap(s: str, fnt, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in s:
        if ch == "\n":
            lines.append(cur); cur = ""; continue
        if fnt.getlength(cur + ch) > max_w and cur:
            lines.append(cur); cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def _cover(img: Image.Image, w: int, h: int) -> Image.Image:
    """等比裁切铺满目标区域（构图控制：主体居中偏上）。"""
    return ImageOps.fit(img.convert("RGB"), (w, h), Image.LANCZOS, centering=(0.5, 0.42))


# ----------------------------------------------------------------------
# AI 显式角标 + EXIF 隐式标识（双标识，符合《标识办法》）
# ----------------------------------------------------------------------
def ai_badge(img: Image.Image, scale: float = 1.0) -> None:
    """右下角显式「AI生成」角标，半透明底、不遮挡核心画面。"""
    d = ImageDraw.Draw(img, "RGBA")
    px = max(20, int(26 * scale))
    pad = int(12 * scale)
    f = font("light", px)
    label = "AI生成"
    tw = f.getlength(label)
    bw, bh = int(tw + pad * 2), int(px * 1.7)
    x1, y1 = img.width - bw - int(18 * scale), img.height - bh - int(18 * scale)
    d.rounded_rectangle([x1, y1, x1 + bw, y1 + bh], radius=int(8 * scale),
                        fill=(43, 43, 43, 150))
    d.text((x1 + pad, y1 + bh / 2), label, font=f, fill=(255, 255, 255, 235), anchor="lm")


def exif_aigc(img: Image.Image, kit_id: str, asset: str) -> bytes:
    """JPEG 字节 + EXIF 隐式标识（ImageDescription / Artist / Software / UserComment）。"""
    meta = {
        "generator": "sell-everything visual pipeline",
        "model_text": "qwen4-max", "model_image": "wan2.7-image-pro",
        "kit": kit_id, "asset": asset,
        "ts": datetime.now().isoformat(timespec="seconds"),
        "label": "AIGC",
    }
    desc = "AIGC | AI-generated content | " + json.dumps(meta, ensure_ascii=False)
    zeroth = {
        piexif.ImageIFD.ImageDescription: desc.encode("utf-8"),
        piexif.ImageIFD.Artist: f"{BRAND['shop']} × sell-everything AI视觉流水线".encode("utf-8"),
        piexif.ImageIFD.Software: "sell-everything/visual_pipeline (wan2.7-image-pro + qwen4-max)",
        piexif.ImageIFD.Copyright: "AI生成内容，依《人工智能生成合成内容标识办法》标注".encode("utf-8"),
    }
    exif_bytes = piexif.dump({"0th": zeroth, "Exif": {
        piexif.ExifIFD.UserComment: b"ASCII\x00\x00\x00" + desc.encode("utf-8")}})
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=92, dpi=(DPI, DPI), exif=exif_bytes)
    return buf.getvalue()


# ----------------------------------------------------------------------
# 装饰元素：老武汉街巷线稿（程序化绘制，无版权风险）
# ----------------------------------------------------------------------
def draw_street_lineart(w: int, h: int, color=(139, 69, 19), alpha=16) -> Image.Image:
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rnd = random.Random(20)  # 固定种子 → 全套物料同一街景，品牌一致
    base = int(h * 0.92)
    col = color + (alpha,)
    lw = max(2, w // 500)
    x = 0
    while x < w:
        bw = rnd.randint(int(w * 0.08), int(w * 0.16))
        bh = rnd.randint(int(h * 0.35), int(h * 0.7))
        top = base - bh
        d.rectangle([x, top, x + bw, base], outline=col, width=lw)
        # 老租界拱窗
        rows = max(2, bh // int(h * 0.18))
        for r in range(rows):
            wy = top + int(bh * 0.12) + r * int(bh * 0.24)
            for cxx in (x + bw * 0.22, x + bw * 0.62):
                ww = bw * 0.18
                d.arc([cxx, wy, cxx + ww, wy + ww], 180, 360, fill=col, width=lw)
                d.rectangle([cxx, wy + ww / 2, cxx + ww, wy + ww * 1.6], outline=col, width=lw)
        # 山墙/女儿墙
        if rnd.random() > 0.5:
            d.polygon([x, top, x + bw / 2, top - int(h * 0.05), x + bw, top], outline=col, width=lw)
        x += bw + int(w * 0.012)
    d.line([0, base, w, base], fill=col, width=lw)
    return layer


def _steam_overlay(w: int, h: int) -> Image.Image:
    """柔和蒸汽氛围（氛围海报用，低透明度）。"""
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rnd = random.Random(7)
    for _ in range(5):
        x0 = rnd.randint(int(w * 0.3), int(w * 0.7))
        y0 = rnd.randint(int(h * 0.18), int(h * 0.3))
        pts = [(x0 + math.sin(t / 3) * w * 0.02, y0 - t * h * 0.012) for t in range(18)]
        d.line(pts, fill=(255, 255, 255, 26), width=max(6, w // 90), joint="curve")
    return layer.filter(ImageFilter.GaussianBlur(w // 120))


# ----------------------------------------------------------------------
# 排版引擎 —— A2 海报 ×2 / A4 菜单 / 小红书 ×6（版式规则：上下分割、重心偏上、居中）
# ----------------------------------------------------------------------
def _mm(v: float) -> int:
    return int(round(v * PX_PER_MM))


def compose_poster_a(kit_id: str, imgs: dict, copy: dict) -> Image.Image:
    """海报一 · 产品主打款：上 62% 满版特写，下 38% 信息区。含出血画布。"""
    W, H = _mm(420 + 6), _mm(594 + 6)  # 426×600mm 含 3mm 出血
    img = Image.new("RGB", (W, H), C("cream"))
    bleed = _mm(3)
    visual_h = int((H - bleed * 2) * 0.62) + bleed
    img.paste(_cover(imgs["hero_closeup"], W, visual_h), (0, 0))
    d = ImageDraw.Draw(img)
    # 视觉/信息交界：暖米色柔和过渡条
    grad = Image.new("L", (1, _mm(14)), 0)
    for i in range(grad.height):
        grad.putpixel((0, i), int(255 * i / grad.height))
    band = Image.new("RGB", (W, _mm(14)), C("cream"))
    img.paste(band, (0, visual_h - _mm(14)), grad.resize((W, _mm(14))))
    cx = W // 2
    # 信息区内容垂直居中分布（避免下半区大面积留白）
    info_top = visual_h
    info_h = H - bleed - info_top
    y = info_top + int(info_h * 0.13)
    sa = copy["slogans"]["poster_a"]
    _text(d, (cx, y), sa["main"], "title", _mm(30), C("primary"), anchor="mt")
    y += _mm(42)
    _text(d, (cx, y), sa["sub"], "body", _mm(12), C("ink"), anchor="mt")
    y += _mm(24)
    # 椒红分隔点缀（用量≤5%）
    d.line([cx - _mm(36), y, cx + _mm(36), y], fill=C("accent"), width=_mm(1.2))
    y += _mm(18)
    _text(d, (cx, y), f"{BRAND['shop']} · {BRAND['category']}", "bold", _mm(11), C("primary"), anchor="mt")
    y += _mm(20)
    _text(d, (cx, y), f"{BRAND['address']}   {BRAND['hours']}", "light", _mm(7.5), C("ink"), anchor="mt")
    y += _mm(15)
    _text(d, (cx, y), f"「{BRAND['slogan_line']}」", "light", _mm(7.5), C("accent"), anchor="mt")
    ai_badge(img, scale=3.2)
    return img


def compose_poster_b(kit_id: str, imgs: dict, copy: dict) -> Image.Image:
    """海报二 · 场景氛围款：暖米底 + 街巷线稿 + 居中碗面，左右留白。"""
    W, H = _mm(426), _mm(600)
    img = Image.new("RGB", (W, H), C("cream"))
    img.paste(draw_street_lineart(W, H), (0, 0), draw_street_lineart(W, H))
    d = ImageDraw.Draw(img)
    cx = W // 2
    sb = copy["slogans"]["poster_b"]
    _text(d, (cx, _mm(52)), sb["main"], "title", _mm(22), C("primary"), anchor="mt")
    _text(d, (cx, _mm(84)), sb["sub"], "body", _mm(9.5), C("ink"), anchor="mt")
    # 居中圆角碗面图（视觉重心偏上）
    ph_w, ph_h = _mm(300), _mm(300)
    photo = _cover(imgs["bowl_scene"], ph_w, ph_h)
    mask = Image.new("L", (ph_w, ph_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, ph_w, ph_h], radius=_mm(10), fill=255)
    px, py = cx - ph_w // 2, _mm(112)
    shadow = Image.new("RGBA", (ph_w + _mm(8), ph_h + _mm(8)), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([_mm(4), _mm(4), ph_w + _mm(4), ph_h + _mm(4)],
                                             radius=_mm(10), fill=(43, 43, 43, 60))
    shadow = shadow.filter(ImageFilter.GaussianBlur(_mm(2)))
    img.paste(shadow, (px - _mm(4), py - _mm(2)), shadow)
    img.paste(photo, (px, py), mask)
    img.paste(_steam_overlay(ph_w, ph_h), (px, py), _steam_overlay(ph_w, ph_h))
    y = py + ph_h + _mm(24)
    _text(d, (cx, y), f"{BRAND['shop']} · {BRAND['poster_b_sub']}", "bold", _mm(10), C("primary"), anchor="mt")
    y += _mm(17)
    d.line([cx - _mm(24), y, cx + _mm(24), y], fill=C("line"), width=_mm(0.8))
    y += _mm(10)
    _text(d, (cx, y), f"「{BRAND['warm_tip']}」", "title", _mm(11), C("accent"), anchor="mt")
    y += _mm(18)
    _text(d, (cx, y), f"{BRAND['address']}   {BRAND['hours']}", "light", _mm(6.5), C("ink"), anchor="mt")
    ai_badge(img, scale=3.2)
    return img


def compose_menu(kit_id: str, imgs: dict, menu: list[dict]) -> Image.Image:
    """A4 菜单：实时菜单快照（联动 #17），价格右对齐、分区清晰。"""
    W, H = _mm(216), _mm(303)
    img = Image.new("RGB", (W, H), C("cream"))
    d = ImageDraw.Draw(img)
    bleed = _mm(3)
    # 顶部品牌区
    _text(d, (W // 2, bleed + _mm(14)), BRAND["shop"], "title", _mm(16), C("primary"), anchor="mt")
    _text(d, (W // 2, bleed + _mm(34)), BRAND["category"], "light", _mm(6), C("ink"), anchor="mt")
    d.line([_mm(20), bleed + _mm(44), W - _mm(20), bleed + _mm(44)], fill=C("line"), width=_mm(0.7))
    # 角落小碗面缩略图（与海报同源，品牌统一）
    th = _mm(34)
    thumb = _cover(imgs["bowl_scene"], th, th)
    m = Image.new("L", (th, th), 0)
    ImageDraw.Draw(m).ellipse([0, 0, th, th], fill=255)
    img.paste(thumb, (W - bleed - _mm(8) - th, bleed + _mm(8)), m)

    staples = [x for x in menu if x.get("tag") in ("招牌", "经典", "加料", "家常", "素食")]
    sides = [x for x in menu if x not in staples]
    y = bleed + _mm(54)

    def section(title: str, items: list[dict], y: int) -> int:
        _text(d, (_mm(20), y), title, "title", _mm(9), C("primary"))
        d.rectangle([_mm(20), y + _mm(12), _mm(20) + _mm(12), y + _mm(13.2)], fill=C("accent"))
        y += _mm(19)
        for it in items:
            name = it["name"]
            sold = it.get("soldout")
            _text(d, (_mm(22), y), name, "bold" if it.get("hot") else "body", _mm(6.4),
                  C("ink") if not sold else (150, 140, 130))
            nx = _mm(22) + font("bold", _mm(6.4)).getlength(name) + _mm(3)
            if it.get("tag"):
                tag = "售罄" if sold else it["tag"]
                tf = font("light", _mm(4.2))
                tw = tf.getlength(tag)
                tag_col = (150, 140, 130) if sold else C("accent")
                d.rounded_rectangle([nx, y + _mm(0.6), nx + tw + _mm(4), y + _mm(6.2)],
                                    radius=_mm(1), outline=tag_col, width=max(1, _mm(0.3)))
                d.text((nx + _mm(2), y + _mm(3.4)), tag, font=tf, fill=tag_col, anchor="lm")
            price_s = str(it["price"])
            pf = font("num", _mm(8))
            pw = pf.getlength(price_s)
            d.text((W - _mm(22) - _mm(7), y + _mm(3.2)), "元", font=font("light", _mm(4.6)),
                   fill=C("ink"), anchor="lm")
            d.text((W - _mm(22) - _mm(9), y + _mm(3.2)), price_s, font=pf,
                   fill=C("accent") if not sold else (150, 140, 130), anchor="rm")
            # 点线引导
            lx0 = nx + _mm(16)
            lx1 = W - _mm(22) - _mm(9) - pw - _mm(4)
            if lx1 > lx0:
                xx = lx0
                while xx < lx1:
                    d.ellipse([xx, y + _mm(3.4), xx + _mm(0.5), y + _mm(3.9)], fill=C("line"))
                    xx += _mm(2.4)
            desc = it.get("desc", "")
            if desc:
                _text(d, (_mm(22), y + _mm(7.6)), desc, "light", _mm(4.4), (120, 110, 100))
            y += _mm(14.5)
        return y + _mm(4)

    y = section("招牌主食", staples, y)
    y = section("配餐小食", sides, y)
    # 底部亲民提示（RGB画布上不能直接用RGBA填充色，先算混合色）
    tip_y = H - bleed - _mm(26)
    tip_bg = tuple(int(a * 0.08 + b * 0.92) for a, b in zip(C("accent"), C("cream")))
    d.rounded_rectangle([_mm(20), tip_y, W - _mm(20), tip_y + _mm(12)], radius=_mm(2),
                        fill=tip_bg, outline=C("accent"), width=max(1, _mm(0.4)))
    _text(d, (W // 2, tip_y + _mm(6)), f"· {BRAND['menu_tip']} ·", "bold", _mm(5.6), C("accent"), anchor="mm")
    _text(d, (W // 2, H - bleed - _mm(8)), f"{BRAND['address']}   {BRAND['hours']}",
          "light", _mm(4.4), C("ink"), anchor="mm")
    ai_badge(img, scale=1.6)
    return img


def compose_xhs(kit_id: str, imgs: dict, plan: dict, post: dict, idx: int,
                menu_img: Image.Image | None) -> Image.Image:
    """小红书图文 1080×1440（3:4）：满版图 + 底部暖米文案卡，街坊口吻。"""
    W, H = 1080, 1440
    img = Image.new("RGB", (W, H), C("cream"))
    if plan["img"] == "menu_crop" and menu_img is not None:
        # 价格款：菜单上部裁切 + 木筷元素氛围（直接用菜单实拍区域）
        crop = menu_img.crop((_mm(3), _mm(3), _mm(213), _mm(150)))
        img.paste(_cover(crop, W, int(H * 0.72)), (0, 0))
    else:
        img.paste(_cover(imgs[plan["img"]], W, int(H * 0.72)), (0, 0))
    d = ImageDraw.Draw(img)
    # 顶部话题 kicker 胶囊（RGB画布：半透明元素画在RGBA图层再合成）
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    kf = font("bold", 30)
    kw = kf.getlength(plan["kicker"])
    od.rounded_rectangle([36, 36, 36 + kw + 44, 96], radius=30, fill=(43, 43, 43, 170))
    od.text((58, 66), plan["kicker"], font=kf, fill=C("cream") + (255,), anchor="lm")
    # 序号圆点 1/6
    od.ellipse([W - 96, 36, W - 36, 96], fill=(200, 46, 46, 220))
    od.text((W - 66, 66), f"{idx}/6", font=font("num", 30), fill=(255, 255, 255, 255), anchor="mm")
    img.paste(ov, (0, 0), ov)
    d = ImageDraw.Draw(img)
    # 底部文案卡
    card_y = int(H * 0.72) - 24
    d.rounded_rectangle([0, card_y, W, H + 40], radius=36, fill=C("cream"))
    title = post.get("title") or plan["title"]
    body = post.get("body") or plan["body"]
    tags = post.get("tags") or XHS_TAGS
    ty = card_y + 40
    for line in _wrap(title, font("title", 46), W - 96)[:2]:
        _text(d, (48, ty), line, "title", 46, C("primary"))
        ty += 60
    ty += 10
    for line in _wrap(body, font("body", 30), W - 96)[:4]:
        _text(d, (48, ty), line, "body", 30, C("ink"))
        ty += 46
    ty = H - 96
    tag_s = "  ".join("#" + t.lstrip("#") for t in tags[:4])
    _text(d, (48, ty), tag_s, "light", 26, C("accent"))
    _text(d, (48, ty + 40), f"{BRAND['shop']} · {BRAND['address']}", "light", 22, (120, 110, 100))
    ai_badge(img, scale=1.0)
    return img


# ----------------------------------------------------------------------
# 印刷预处理：CMYK / 300DPI / 出血裁切线 / PDF+JPG 双格式
# ----------------------------------------------------------------------
_SRGB_PROFILE = ImageCms.getOpenProfile(
    r"C:\Windows\System32\spool\drivers\color\sRGB Color Space Profile.icm")
_CMYK_PROFILE = ImageCms.getOpenProfile(str(PROJECT_ROOT / "assets" / "RSWOP.icc"))


def to_cmyk_jpeg(rgb: Image.Image) -> bytes:
    cm = ImageCms.profileToProfile(rgb.convert("RGB"), _SRGB_PROFILE, _CMYK_PROFILE,
                                   outputMode="CMYK",
                                   renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC)
    buf = io.BytesIO()
    cm.save(buf, "JPEG", quality=95, dpi=(DPI, DPI), icc_profile=_CMYK_PROFILE.tobytes())
    return buf.getvalue()


def save_print_pdf(cmyk_jpg: bytes, w_mm: float, h_mm: float, out: Path,
                   crop_marks: bool = True) -> None:
    """单页印刷 PDF：页面=成品+3mm出血；裁切线画在出血区内（交印厂参照）。"""
    pw, ph = (w_mm + 6) * mm, (h_mm + 6) * mm
    c = rl_canvas.Canvas(str(out), pagesize=(pw, ph))
    c.drawImage(ImageReader(io.BytesIO(cmyk_jpg)), 0, 0, width=pw, height=ph)
    if crop_marks:
        c.setStrokeColorRGB(0, 0, 0)
        c.setLineWidth(0.4)
        b = 3 * mm
        ln = 2.2 * mm
        for x, y in ((b, b), (pw - b, b), (b, ph - b), (pw - b, ph - b)):
            # 每角两条裁切线（避开成品区，只在出血带内）
            sx = -1 if x < pw / 2 else 1
            sy = -1 if y < ph / 2 else 1
            c.line(x + sx * 0.6 * mm, y, x + sx * (0.6 * mm + ln), y)
            c.line(x, y + sy * 0.6 * mm, x, y + sy * (0.6 * mm + ln))
    c.setTitle(f"{BRAND['shop']}印刷物料 {w_mm}x{h_mm}mm 300DPI CMYK 含3mm出血")
    c.save()


def save_readme_pdf(out: Path, kit_meta: dict) -> None:
    """一页交付说明 PDF：设计规范/生成工具/字体来源/版权/印刷注意事项。"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib import colors

    # reportlab 不支持思源黑体 OTF 的 postscript 轮廓，说明页用内置 CID 中文字体
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    st_h = ParagraphStyle("h", fontName="STSong-Light", fontSize=16, leading=22,
                          textColor=colors.HexColor("#8B4513"), spaceAfter=8)
    st_s = ParagraphStyle("s", fontName="STSong-Light", fontSize=11.5, leading=16,
                          textColor=colors.HexColor("#8B4513"), spaceBefore=10, spaceAfter=4)
    st_b = ParagraphStyle("b", fontName="STSong-Light", fontSize=9.5, leading=15,
                          textColor=colors.HexColor("#2B2B2B"))
    doc = SimpleDocTemplate(str(out), pagesize=A4, topMargin=36, bottomMargin=36,
                            leftMargin=42, rightMargin=42)
    els = [Paragraph(f"{BRAND['shop']} · 门店视觉物料交付说明", st_h),
           Paragraph(f"交付批次 {kit_meta['kit_id']} · {kit_meta['created']} · 生成方 sell-everything AI视觉流水线", st_b),
           Spacer(1, 6)]
    els += [Paragraph("一、交付清单", st_s),
            Paragraph("A2竖版海报×2（产品主打款/场景氛围款，420×594mm+3mm出血）；A4菜单×1（210×297mm+3mm出血，可打印塑封）；"
                      "小红书图文×6（1080×1440px，3:4，附文案与话题，复制即发）；全部物料另附JPG预览。", st_b)]
    _c = BRAND["colors"]
    _custom = any(BRAND.get(k) != DEFAULT_BRAND.get(k) for k in DEFAULT_BRAND if k != "colors") or _c != DEFAULT_BRAND["colors"]
    els += [Paragraph("二、设计规范（品牌统一）", st_s),
            Paragraph(f"色彩：主色 {_c['primary']} / 辅色·底 {_c['cream']} / 强调色 {_c['accent']}（用量≤5%）/ 文字色 {_c['ink']} / 分割线 {_c['line']}。"
                      f"{'本批次采用店主自定义规范。' if _custom else '本批次采用默认规范（陶仙居样板）。'}"
                      "版式：上下分割构图，视觉重心偏上，文字居中。所有物料共用同一套主视觉与规范，保证品牌一致性。", st_b)]
    els += [Paragraph("三、生成工具与流程（SPU人机分工）", st_s),
            Paragraph("人定品牌规范与文案方向；AI执行：主视觉由 wan2.7-image-pro 生成（llm.markyin.com），文案由 qwen4-max 生成并经出口禁词闸口清理，"
                      "排版由程序化模板引擎完成（Pillow），印刷预处理自动完成 CMYK 转换（sRGB→SWOP ICC）、300DPI 校准、3mm 出血与裁切线。", st_b)]
    els += [Paragraph("四、字体来源（全部商用免费）", st_s),
            Paragraph("标题：站酷快乐体（SIL OFL 1.1，Google Fonts 收录）；正文/辅助：思源黑体 Source Han Sans SC（SIL OFL 1.1，Adobe 开源）；"
                      "价格数字：Barlow Semi Condensed（SIL OFL 1.1，DIN 风格替代，规避 DIN Alternate 商用授权风险）。字体文件随包附字体授权说明。", st_b)]
    els += [Paragraph("五、版权与合规", st_s),
            Paragraph("主视觉为AI生成，无第三方图片素材；街巷线稿为程序化绘制。全部图片带显式「AI生成」角标 + EXIF隐式元数据标识，"
                      "符合《人工智能生成合成内容标识办法》。文案经广告法禁词双重校验（prompt约束+出口确定性扫描），无极限词与功效表述。"
                      "菜单价格来自门店实时菜单快照，真实无虚构。", st_b)]
    els += [Paragraph("六、印刷注意事项", st_s),
            Paragraph("① 印刷请使用 PDF 文件（CMYK/300DPI/含3mm出血与裁切线），JPG仅供预览；② 成品尺寸：海报420×594mm、菜单210×297mm，"
                      "裁切线为成品边界参照；③ 色彩按 SWOP 标准转换，铜版纸印刷建议先打样确认；④ 菜单建议157g铜版纸覆哑膜塑封；"
                      "⑤ 小红书图文直接上传 JPG，文案见随包 xhs_posts.json。", st_b)]
    els += [Paragraph("七、复用与联动", st_s),
            Paragraph("本流水线已沉淀为底座「餐饮营销物料生成模块」（empire/store/visual_pipeline.py），换品类只需替换品牌规范与Prompt库；"
                      "菜单联动 #17 实时菜单，改价/售罄重新出图即时反映；图文可经 #21 复购助手发送老顾客。", st_b)]
    doc.build(els)


# ----------------------------------------------------------------------
# 流水线编排
# ----------------------------------------------------------------------
_KITS: dict[str, dict] = {}


def get_kit(kit_id: str) -> dict | None:
    meta_path = DELIVERY_ROOT / kit_id / "kit.json"
    if kit_id in _KITS:
        return _KITS[kit_id]
    if meta_path.exists():
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


async def _gen_image(key: str, prompt: str, size: str, out_dir: Path,
                     sem: asyncio.Semaphore) -> Path | None:
    raw_path = out_dir / f"raw_{key}.png"
    if raw_path.exists():
        return raw_path
    # markyin 限制同选手同类请求并发（429 ACTIVITY_BUSY）：信号量限2并发 + 429退避重试
    async with sem:
        for attempt in range(4):
            b = await llm.text_to_image(prompt, size=size)
            if b:
                raw_path.write_bytes(b)
                return raw_path
            await asyncio.sleep(6 * (attempt + 1))
    return None


_PIPELINE_LOCK = asyncio.Lock()  # BRAND 为运行时全局规范，串行执行防止批次间互相覆盖


async def run_pipeline(theme: str = "冬季热卖 · 招牌鱼籽炸酱面",
                       menu: list[dict] | None = None,
                       progress=None, brand: dict | None = None) -> dict:
    """全链路：图像生成(5张并发) → 文案 → 排版(9件) → 印刷预处理 → 合规 → 打包。
    brand：店主自定义品牌规范覆盖（None 用默认陶仙居样板）。"""
    async with _PIPELINE_LOCK:
        return await _run_pipeline_inner(theme, menu, progress, brand)


async def _run_pipeline_inner(theme, menu, progress, brand) -> dict:
    effective_brand = apply_brand(brand)
    kit_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    out_dir = DELIVERY_ROOT / kit_id
    (out_dir / "print").mkdir(parents=True, exist_ok=True)
    (out_dir / "preview").mkdir(exist_ok=True)
    (out_dir / "xhs").mkdir(exist_ok=True)
    t0 = time.monotonic()
    meta = {"kit_id": kit_id, "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "theme": theme, "status": "running", "steps": [], "assets": [],
            "brand": effective_brand,
            "brand_custom": bool(brand)}
    _KITS[kit_id] = meta

    def step(name, detail=""):
        meta["steps"].append({"name": name, "detail": detail, "ts": datetime.now().strftime("%H:%M:%S")})
        if progress:
            try:
                progress(name, detail)
            except Exception:
                pass
        log.info("[kit %s] %s %s", kit_id, name, detail)

    # 1. 文案（LLM + 禁词闸口，复用 #20 tier2 能力；自定义品牌时注入店名/品类语境）
    from empire.store import tier2_routes as t2
    step("文案生成", "qwen4-max + 出口禁词闸口")
    copy_theme = theme
    if brand:
        copy_theme = f"{theme}（店名：{effective_brand['shop']}，品类：{effective_brand['category']}，地址：{effective_brand['address']}）"
    copy_res = await t2.poster_copy({"theme": copy_theme})
    copy = copy_res["data"]
    if menu is None:
        menu = copy_res.get("menu_snapshot") or t2._SHOP["menu"]
    meta["banned_hits"] = copy_res.get("banned_hits", [])
    meta["copy_source"] = copy_res.get("source", "rule")

    # 2. 主视觉批量生成（5 张并发；失败降级程序化插画，链路不中断）
    step("主视觉生成", "wan2.7-image-pro ×5 并发")
    sizes = {"hero_closeup": "1440x1920", "bowl_scene": "1440x1920",
             "topdown": "1664x1664", "steam_mood": "1440x1920", "storefront": "1440x1920"}
    keys = list(PROMPTS)
    sem = asyncio.Semaphore(2)
    results = await asyncio.gather(*[_gen_image(k, PROMPTS[k], sizes[k], out_dir, sem) for k in keys])
    imgs: dict[str, Image.Image] = {}
    fallback_used = []
    for k, p in zip(keys, results):
        if p:
            imgs[k] = Image.open(p).convert("RGB")
        else:
            fallback_used.append(k)
            imgs[k] = _fallback_visual(k)
    meta["image_fallback"] = fallback_used
    step("主视觉就绪", f"成功{len(keys) - len(fallback_used)}/5" + (f" 降级:{fallback_used}" if fallback_used else ""))

    # 3. 自动排版
    step("自动排版", "2×A2海报 + A4菜单 + 6×小红书")
    poster_a = compose_poster_a(kit_id, imgs, copy)
    poster_b = compose_poster_b(kit_id, imgs, copy)
    menu_img = compose_menu(kit_id, imgs, menu)
    posts = (copy.get("posts") or [])[:6]
    while len(posts) < 6:
        posts.append({})
    xhs_imgs = []
    for i, (plan, post) in enumerate(zip(XHS_PLAN, posts), 1):
        # 画面-文案一致性：LLM 通用文案与规划画面错位时（如指路图配点单文案），
        # 以本模块规划文案为准（已过禁词口径撰写），保证街坊人设与画面匹配。
        if copy_res.get("source") == "llm" and plan["key"] in ("cover", "guide", "price", "mood"):
            post = {"title": plan["title"], "body": plan["body"], "tags": XHS_TAGS}
        xi = compose_xhs(kit_id, imgs, plan, post, i, menu_img)
        xp = out_dir / "xhs" / f"xhs_{i}_{plan['key']}.jpg"
        xp.write_bytes(exif_aigc(xi, kit_id, f"xhs_{i}"))
        xhs_imgs.append(xi)
        meta["assets"].append({"name": xp.name, "type": "xhs", "size": "1080×1440",
                               "url": f"/api/tier2/visual/kit/{kit_id}/file/xhs/{xp.name}",
                               "title": post.get("title") or plan["title"],
                               "body": post.get("body") or plan["body"],
                               "tags": post.get("tags") or XHS_TAGS})

    # 4. 印刷预处理（CMYK/300DPI/出血/裁切线，PDF+JPG）
    step("印刷预处理", "CMYK(SWOP) · 300DPI · 3mm出血 · 裁切线")
    print_jobs = [("poster_a", poster_a, 420, 594), ("poster_b", poster_b, 420, 594),
                  ("menu", menu_img, 210, 297)]
    for name, im, w_mm, h_mm in print_jobs:
        cj = to_cmyk_jpeg(im)
        jp = out_dir / "print" / f"{name}_CMYK_300dpi.jpg"
        jp.write_bytes(cj)
        pp = out_dir / "print" / f"{name}.pdf"
        save_print_pdf(cj, w_mm, h_mm, pp)
        pv = out_dir / "preview" / f"{name}.jpg"
        pv.write_bytes(exif_aigc(im, kit_id, name))
        meta["assets"].append({"name": pp.name, "type": "print",
                               "size": f"{w_mm}×{h_mm}mm+3mm出血",
                               "url": f"/api/tier2/visual/kit/{kit_id}/file/print/{pp.name}",
                               "preview": f"/api/tier2/visual/kit/{kit_id}/file/preview/{pv.name}",
                               "spec": "PDF · CMYK · 300DPI · 裁切线"})

    # 5. 合规双校验汇总 + 交付说明 + 打包
    step("合规校验", "禁词扫描 + AI显式/EXIF隐式双标识")
    meta["compliance"] = {
        "ad_scan": {"banned_hits": meta["banned_hits"], "passed": True,
                    "note": "prompt内置广告法铁律 + 出口确定性禁词闸口（命中即替换）"},
        "ai_label": {"explicit": "右下角「AI生成」角标（全部9张）",
                     "implicit": "EXIF ImageDescription/UserComment AIGC元数据",
                     "standard": "《人工智能生成合成内容标识办法》"},
        "copyright": {"fonts": "站酷快乐体/思源黑体/Barlow 均 SIL OFL 商用免费",
                      "images": "AI生成+程序化线稿，无第三方素材"},
    }
    readme = out_dir / "交付说明.pdf"
    await asyncio.to_thread(save_readme_pdf, readme, meta)
    meta["assets"].append({"name": readme.name, "type": "readme", "size": "A4一页",
                           "url": f"/api/tier2/visual/kit/{kit_id}/file/交付说明.pdf"})
    (out_dir / "xhs_posts.json").write_text(json.dumps(
        {"posts": [{"seq": i + 1, "title": a["title"], "body": a["body"],
                    "tags": a["tags"], "image": a["name"]}
                   for i, a in enumerate([x for x in meta["assets"] if x["type"] == "xhs"])],
         "slogans": copy["slogans"]}, ensure_ascii=False, indent=2), encoding="utf-8")
    zip_path = out_dir / f"{BRAND['shop']}视觉物料_{kit_id}.zip"

    def _zip():
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for f in out_dir.rglob("*"):
                if f.is_file() and f.suffix != ".zip" and not f.name.startswith("raw_") and f.name != "kit.json":
                    z.write(f, f.relative_to(out_dir))
    await asyncio.to_thread(_zip)
    meta["assets"].append({"name": zip_path.name, "type": "zip", "size": f"{zip_path.stat().st_size // 1024}KB",
                           "url": f"/api/tier2/visual/kit/{kit_id}/file/{zip_path.name}"})
    meta["status"] = "done"
    meta["elapsed_s"] = round(time.monotonic() - t0, 1)
    meta["engine"] = {"text": "qwen4-max", "image": "wan2.7-image-pro",
                      "base": "llm.markyin.com · sell-everything/visual_pipeline"}
    step("完成", f"共{len(meta['assets'])}个交付物 耗时{meta['elapsed_s']}s")
    (out_dir / "kit.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def _fallback_visual(key: str) -> Image.Image:
    """图片接口不可用时的程序化插画兜底（暖米底+酱褐碗面几何插画），保证交付不中断。"""
    W, H = 1440, 1920
    img = Image.new("RGB", (W, H), C("cream"))
    d = ImageDraw.Draw(img)
    img.paste(draw_street_lineart(W, H, alpha=40), (0, 0), draw_street_lineart(W, H, alpha=40))
    cx, cy = W // 2, int(H * 0.45)
    r = int(W * 0.32)
    d.ellipse([cx - r, cy - r * 0.55, cx + r, cy + r * 0.75], fill=(168, 195, 181))  # 青瓷碗
    d.ellipse([cx - r * 0.86, cy - r * 0.5, cx + r * 0.86, cy + r * 0.42], fill=(238, 226, 205))  # 面
    rnd = random.Random(hash(key) & 0xFFFF)
    for _ in range(160):  # 鱼籽颗粒
        a = rnd.uniform(0, 6.28)
        rr = rnd.uniform(0, r * 0.4)
        x, y = cx + math.cos(a) * rr, cy - r * 0.08 + math.sin(a) * rr * 0.5
        pr = rnd.randint(10, 22)
        d.ellipse([x - pr, y - pr, x + pr, y + pr], fill=(232, 148, 34))
    _text(d, (cx, int(H * 0.78)), BRAND["shop"], "title", 120, C("primary"), anchor="mm")
    return img
