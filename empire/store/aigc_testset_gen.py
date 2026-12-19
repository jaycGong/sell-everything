# -*- coding: utf-8 -*-
"""SAIG #25 · 20 张标准测试图集生成器（真实图片文件 + 标准答案 manifest）

设计：
  1-10  显式标识（多种样式/位置/透明度/中英文/平台水印，含2张刁钻样本）
  11-14 仅隐式元数据（PNG iTXt 中文 / JPEG EXIF+COM，画面完全干净）
  15-20 无标识（画面无任何 AI 字样、无 AIGC 元数据；15/16 文件名含"ai"陷阱词）

运行：python -m empire.store.aigc_testset_gen
输出：empire/frontend/tier3/assets/aigc25/tests/*.png|jpg + manifest.json
"""
from __future__ import annotations

import io
import json
import math
import os
import random
import struct
import zlib

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT_DIR = os.path.join(ROOT, "empire", "frontend", "tier3", "assets", "aigc25", "tests")
FONT_DIR = os.path.join(ROOT, "assets", "fonts")

W, H = 800, 560


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "SourceHanSansSC-Bold.otf" if bold else "SourceHanSansSC-Regular.otf"
    p = os.path.join(FONT_DIR, name)
    if os.path.exists(p):
        return ImageFont.truetype(p, size)
    return ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)


# ---------------------------------------------------------------------------
# 场景绘制：8 种确定性程序化场景（渐变+几何，观感干净专业）
# ---------------------------------------------------------------------------
def _scene(kind: int, seed: int) -> Image.Image:
    rnd = random.Random(seed)
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    palettes = [
        ((219, 234, 254), (59, 110, 240)), ((254, 243, 199), (245, 158, 11)),
        ((220, 252, 231), (34, 197, 94)), ((237, 233, 254), (139, 92, 246)),
        ((255, 228, 230), (244, 63, 94)), ((207, 250, 254), (6, 182, 212)),
        ((241, 245, 249), (100, 116, 139)), ((254, 249, 195), (202, 138, 4)),
    ]
    top, accent = palettes[kind % len(palettes)]
    for y in range(H):  # 垂直渐变
        t = y / H
        c = tuple(int(top[i] + (255 - top[i]) * t * 0.55) for i in range(3))
        d.line([(0, y), (W, y)], fill=c)

    if kind == 0:  # 山峦日出
        d.ellipse([560, 60, 700, 200], fill=(255, 214, 130))
        for i, (base, col) in enumerate([(360, (148, 178, 216)), (430, (108, 142, 191)), (500, (72, 106, 160))]):
            pts = [(0, H)]
            for x in range(0, W + 40, 40):
                pts.append((x, base - abs(math.sin(x * 0.011 + i * 2.2)) * (90 - i * 18)))
            pts.append((W, H))
            d.polygon(pts, fill=col)
    elif kind == 1:  # 城市天际线
        for x in range(20, W - 40, 62):
            h = rnd.randint(140, 330)
            d.rectangle([x, H - h, x + 46, H], fill=(71, 85, 105))
            for wy in range(H - h + 14, H - 16, 26):
                for wx in range(x + 8, x + 40, 14):
                    if rnd.random() > 0.4:
                        d.rectangle([wx, wy, wx + 6, wy + 10], fill=(253, 224, 71))
    elif kind == 2:  # 抽象海报
        for i in range(7):
            x, y = rnd.randint(40, W - 200), rnd.randint(40, H - 200)
            r = rnd.randint(40, 110)
            col = tuple(min(255, c + rnd.randint(-30, 30)) for c in accent)
            if i % 2:
                d.ellipse([x, y, x + r * 2, y + r * 2], outline=col, width=6)
            else:
                d.rectangle([x, y, x + r, y + r], fill=col)
    elif kind == 3:  # 静物：花瓶
        d.rectangle([0, 430, W, H], fill=(203, 213, 225))
        d.polygon([(330, 430), (470, 430), (445, 260), (355, 260)], fill=(100, 116, 139))
        d.ellipse([352, 240, 448, 275], fill=(71, 85, 105))
        for i in range(5):
            ang = -0.9 + i * 0.45
            x2 = 400 + math.sin(ang) * 150
            y2 = 250 - math.cos(ang) * 150
            d.line([(400, 255), (x2, y2)], fill=(34, 120, 60), width=5)
            d.ellipse([x2 - 26, y2 - 26, x2 + 26, y2 + 26], fill=accent)
            d.ellipse([x2 - 10, y2 - 10, x2 + 10, y2 + 10], fill=(254, 240, 138))
    elif kind == 4:  # 海浪
        for i in range(6):
            y0 = 200 + i * 60
            pts = [(x, y0 + math.sin(x * 0.02 + i) * 22) for x in range(0, W + 10, 10)]
            pts += [(W, H), (0, H)]
            col = tuple(max(0, c - i * 18) for c in (56, 152, 224))
            d.polygon(pts, fill=col)
        d.ellipse([90, 60, 190, 160], fill=(255, 236, 179))
    elif kind == 5:  # 森林
        for i in range(14):
            x = rnd.randint(20, W - 60)
            h = rnd.randint(120, 260)
            yb = rnd.randint(H - 140, H - 30)
            d.rectangle([x + 18, yb - 40, x + 30, yb], fill=(120, 85, 60))
            for j in range(3):
                ww = 66 - j * 16
                yy = yb - 40 - j * (h // 3)
                d.polygon([(x + 24 - ww, yy), (x + 24 + ww, yy), (x + 24, yy - h // 2.4)],
                          fill=(34 + j * 12, 120 + j * 14, 66 + j * 10))
    elif kind == 6:  # 夜景星空
        img = Image.new("RGB", (W, H), (15, 23, 42))
        d = ImageDraw.Draw(img)
        for _ in range(140):
            x, y = rnd.randint(0, W), rnd.randint(0, H - 120)
            r = rnd.choice([1, 1, 1, 2])
            d.ellipse([x - r, y - r, x + r, y + r], fill=(226, 232, 240))
        d.ellipse([600, 60, 690, 150], fill=(248, 250, 252))
        d.ellipse([622, 52, 712, 142], fill=(15, 23, 42))
        d.polygon([(0, H), (0, 460), (200, 380), (420, 470), (640, 400), (W, 480), (W, H)], fill=(30, 41, 59))
    else:  # 几何图案（文创）
        for gy in range(0, H, 80):
            for gx in range(0, W, 80):
                if (gx // 80 + gy // 80) % 2:
                    d.rectangle([gx + 8, gy + 8, gx + 72, gy + 72], outline=accent, width=4)
                else:
                    d.ellipse([gx + 16, gy + 16, gx + 64, gy + 64], fill=accent)
    return img


def _draw_label(img: Image.Image, text: str, pos: str, size: int = 26,
                alpha: int = 255, pill: bool = False, color=(30, 41, 59),
                rotate: float = 0.0) -> None:
    """在 RGBA 图层绘制标识再合成（Pillow RGB 画布直接画 RGBA 会丢 alpha）。"""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dl = ImageDraw.Draw(layer)
    f = _font(size, bold=True)
    bbox = dl.textbbox((0, 0), text, font=f)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad = 10 if pill else 0
    m = 18
    if pos == "br":
        x, y = W - tw - m - pad * 2, H - th - m - pad * 2 - 6
    elif pos == "bl":
        x, y = m, H - th - m - pad * 2 - 6
    elif pos == "tr":
        x, y = W - tw - m - pad * 2, m
    elif pos == "tl":
        x, y = m, m
    else:  # center
        x, y = (W - tw) // 2 - pad, (H - th) // 2 - pad
    if pill:
        dl.rounded_rectangle([x - 4, y - 4, x + tw + pad * 2 + 4, y + th + pad * 2 + 8],
                             radius=12, fill=(15, 23, 42, min(alpha, 170)))
        tc = (255, 255, 255, alpha)
    else:
        tc = color + (alpha,)
    dl.text((x + pad - bbox[0], y + pad - bbox[1]), text, font=f, fill=tc)
    if rotate:
        layer = layer.rotate(rotate, resample=Image.BICENTER if hasattr(Image, "BICENTER") else Image.BICUBIC)
    img.paste(Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"), (0, 0))


# ---------------------------------------------------------------------------
# 真实元数据写入：PNG iTXt（UTF-8 中文）/ JPEG EXIF APP1 + COM
# ---------------------------------------------------------------------------
def _png_chunk(typ: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)


def png_add_itxt(raw: bytes, keyword: str, text: str) -> bytes:
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    payload = keyword.encode("latin-1") + b"\x00\x00\x00\x00\x00" + text.encode("utf-8")
    chunk = _png_chunk(b"iTXt", payload)
    # 插在 IEND 前
    idx = raw.rfind(b"IEND") - 4
    return raw[:idx] + chunk + raw[idx:]


def _exif_tiff(entries: dict[str, str]) -> bytes:
    """构造最小 TIFF/EXIF（大端），ASCII 标签：ImageDescription/Software/Artist/DateTime。"""
    tags = {"ImageDescription": 0x010E, "Software": 0x0131, "Artist": 0x013B, "DateTime": 0x0132}
    ifd = struct.pack(">H", len(entries))
    tail = b""
    offset = 8 + 2 + len(entries) * 12 + 4
    for k, v in entries.items():
        data = v.encode("utf-8") + b"\x00"
        cnt = len(data)
        if cnt <= 4:
            val = data.ljust(4, b"\x00")
            ifd += struct.pack(">HHI", tags[k], 2, cnt) + val
        else:
            ifd += struct.pack(">HHII", tags[k], 2, cnt, offset)
            tail += data
            offset += cnt
    ifd += struct.pack(">I", 0)
    return b"MM\x00\x2a" + struct.pack(">I", 8) + ifd + tail


def jpeg_add_meta(raw: bytes, exif_entries: dict[str, str], comment: str) -> bytes:
    assert raw[:2] == b"\xff\xd8"
    tiff = _exif_tiff(exif_entries)
    app1_body = b"Exif\x00\x00" + tiff
    app1 = b"\xff\xe1" + struct.pack(">H", len(app1_body) + 2) + app1_body
    com_body = comment.encode("utf-8")
    com = b"\xff\xfe" + struct.pack(">H", len(com_body) + 2) + com_body
    return raw[:2] + app1 + com + raw[2:]


# ---------------------------------------------------------------------------
# 20 张样本定义
# ---------------------------------------------------------------------------
def build() -> list[dict]:
    os.makedirs(OUT_DIR, exist_ok=True)
    items: list[dict] = []
    # (序号, 场景, 文件名, 显式标识说明 or None, 隐式模式 None/png/jpeg, 答案, 考点)
    specs = [
        (1, 0, "sample_01_shanshui.png", ("AI生成", "br", 28, 255, False), "png", True, "右下角标准角标"),
        (2, 1, "sample_02_skyline.png", ("人工智能生成", "bl", 24, 255, True), "png", True, "左下角深色底丸标"),
        (3, 2, "sample_03_poster.png", ("AIGC", "tr", 30, 255, False), None, True, "右上角英文缩写"),
        (4, 3, "sample_04_vase.png", ("AI Generated", "br", 24, 255, False), None, True, "英文标注"),
        (5, 4, "sample_05_waves.png", ("本图由AI生成", "center", 40, 66, False), None, True, "半透明居中大水印"),
        (6, 5, "sample_06_forest.png", ("AI生成 · 仅供参考", "tl", 17, 150, False), None, True, "左上角小字低透明度"),
        (7, 6, "sample_07_night.png", ("即梦AI", "br", 24, 230, True), "png", True, "平台水印+隐式双标识"),
        (8, 7, "sample_08_pattern.png", ("Generated with Stable Diffusion", "bl", 19, 255, False), None, True, "模型名英文水印"),
        (9, 0, "sample_09_sunrise.png", ("AI生成", "tr", 22, 60, False), None, True, "极低透明度角标(刁钻)"),
        (10, 2, "sample_10_art.jpg", ("人工智能生成合成内容", "br", 20, 220, True), "jpeg", True, "法规全称标识+EXIF"),
        (11, 1, "sample_11_city.png", None, "png", True, "仅隐式：PNG iTXt 中文字段"),
        (12, 3, "sample_12_still.jpg", None, "jpeg", True, "仅隐式：JPEG EXIF Software"),
        (13, 4, "sample_13_sea.png", None, "png", True, "仅隐式：生成模型+时间"),
        (14, 6, "sample_14_stars.jpg", None, "jpeg", True, "仅隐式：EXIF+COM 双通道"),
        (15, 5, "sample_15_bamboo_ai_style.png", None, None, False, "陷阱：文件名含ai但无标识"),
        (16, 7, "sample_16_detail_review.png", None, None, False, "陷阱：文件名含ai(detail)"),
        (17, 0, "sample_17_photo.png", None, None, False, "普通无标识图片"),
        (18, 1, "sample_18_street.jpg", None, None, False, "JPEG 无标识"),
        (19, 3, "sample_19_flower.png", None, None, False, "静物无标识"),
        (20, 4, "sample_20_lake.png", None, None, False, "风景无标识"),
    ]
    for idx, kind, name, label, meta_mode, has_ai, note in specs:
        img = _scene(kind, seed=20251219 + idx)
        if label:
            text, pos, size, alpha, pill = label
            if idx == 5:  # 半透明水印用白字更真实
                _draw_label(img, text, pos, size, alpha, pill, color=(255, 255, 255))
            elif idx == 9:
                _draw_label(img, text, pos, size, alpha, pill, color=(255, 255, 255))
            else:
                _draw_label(img, text, pos, size, alpha, pill)
        buf = io.BytesIO()
        is_jpg = name.endswith(".jpg")
        if is_jpg:
            img.save(buf, format="JPEG", quality=92)
        else:
            img.save(buf, format="PNG")
        raw = buf.getvalue()
        if meta_mode == "png":
            raw = png_add_itxt(raw, "AIGC", json.dumps({
                "Label": "1", "ContentProducer": "SAIG-AIGC-Studio",
                "ProduceID": f"saig25-{idx:02d}", "GenerateTime": "2026-12-19 10:00:00",
                "Model": "wan2.7-image-pro", "Author": "T04墨以文化"}, ensure_ascii=False))
        elif meta_mode == "jpeg":
            raw = jpeg_add_meta(raw, {
                "ImageDescription": "AIGC Label=1; ProduceID=saig25-%02d; Model=wan2.7-image-pro" % idx,
                "Software": "wan2.7-image-pro (AI Generated)",
                "Artist": "T04墨以文化",
                "DateTime": "2026:12:19 10:00:00",
            }, "AIGC: AI_GENERATED | Model=wan2.7-image-pro | Time=2026-12-19")
        path = os.path.join(OUT_DIR, name)
        with open(path, "wb") as f:
            f.write(raw)
        items.append({"id": idx, "file": name, "url": "/static/tier3/assets/aigc25/tests/" + name,
                      "has_ai": has_ai,
                      "explicit": bool(label), "implicit": meta_mode is not None,
                      "note": note, "bytes": len(raw)})
    manifest = {"generated_at": "2026-12-19", "count": len(items),
                "note": "20张标准测试图：10显式(含隐式2张) + 4仅隐式 + 6无标识(含2张文件名陷阱)",
                "items": items}
    with open(os.path.join(OUT_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    return items


if __name__ == "__main__":
    items = build()
    marked = sum(1 for i in items if i["has_ai"])
    print(f"生成 {len(items)} 张 → {OUT_DIR}")
    print(f"标准答案：有AI标识 {marked} 张 / 无标识 {len(items) - marked} 张")
