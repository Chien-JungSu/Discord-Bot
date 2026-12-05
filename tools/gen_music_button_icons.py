"""產生音樂控制面板按鈕專屬圖示（應用程式表情符號用 PNG）。

用法：
    python tools/gen_music_button_icons.py

輸出至 static/emojis/music/<表情符號名稱>.png，檔名即為上傳後的應用程式表情符號名稱，
命名規則統一為 `music_btn_<動作>`（定義於 utils/music_emojis.py）。
圖示採 4 倍超取樣繪製後縮小，白色圖形搭配深色描邊，
在 Discord 藍、綠、紅、灰各色按鈕與深淺主題下皆清楚可辨。
"""

from __future__ import annotations

import math
import os
import sys

from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from utils.music_emojis import ICON_DIR, emoji_name  # noqa: E402

SIZE = 128          # 輸出尺寸（Discord 表情符號建議 128×128）
SS = 4              # 超取樣倍率
S = SIZE * SS       # 實際繪製畫布邊長
FILL = (255, 255, 255, 255)
STROKE = (15, 23, 42, 200)
STROKE_W = 7 * SS // 2  # 描邊寬度（超取樣後）


def _u(v: float) -> int:
    """將 0~1 的相對座標換算為畫布像素。"""
    return int(round(v * S))


def _pts(points):
    return [(_u(x), _u(y)) for x, y in points]


def _arc_points(cx, cy, r, start_deg, end_deg, steps=64):
    pts = []
    for i in range(steps + 1):
        a = math.radians(start_deg + (end_deg - start_deg) * i / steps)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _thick_polyline(draw, pts, width):
    """以線段加圓端點繪製粗線（避免 PIL 粗線轉角缺口）。"""
    w = _u(width)
    px = _pts(pts)
    draw.line(px, fill=255, width=w, joint="curve")
    for x, y in (px[0], px[-1]):
        draw.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=255)


def _arrow_head(draw, tip, direction_deg, length=0.16, spread=0.14):
    a = math.radians(direction_deg)
    tx, ty = tip
    bx, by = tx - length * math.cos(a), ty - length * math.sin(a)
    nx, ny = -math.sin(a), math.cos(a)
    draw.polygon(_pts([(tx, ty), (bx + nx * spread, by + ny * spread), (bx - nx * spread, by - ny * spread)]), fill=255)


def _rounded_tri(draw, pts):
    draw.polygon(_pts(pts), fill=255)


# ---------- 各圖示的形狀繪製（在單色遮罩上作畫） ----------

def g_play(d):
    _rounded_tri(d, [(0.32, 0.20), (0.32, 0.80), (0.82, 0.50)])


def g_pause(d):
    d.rounded_rectangle([_u(0.26), _u(0.20), _u(0.43), _u(0.80)], radius=_u(0.04), fill=255)
    d.rounded_rectangle([_u(0.57), _u(0.20), _u(0.74), _u(0.80)], radius=_u(0.04), fill=255)


def g_rewind(d):
    _rounded_tri(d, [(0.50, 0.24), (0.50, 0.76), (0.12, 0.50)])
    _rounded_tri(d, [(0.88, 0.24), (0.88, 0.76), (0.50, 0.50)])


def g_forward(d):
    _rounded_tri(d, [(0.12, 0.24), (0.12, 0.76), (0.50, 0.50)])
    _rounded_tri(d, [(0.50, 0.24), (0.50, 0.76), (0.88, 0.50)])


def g_skip(d):
    _rounded_tri(d, [(0.20, 0.22), (0.20, 0.78), (0.64, 0.50)])
    d.rounded_rectangle([_u(0.66), _u(0.22), _u(0.80), _u(0.78)], radius=_u(0.03), fill=255)


def g_stop(d):
    d.rounded_rectangle([_u(0.24), _u(0.24), _u(0.76), _u(0.76)], radius=_u(0.08), fill=255)


def _speaker(d):
    d.rounded_rectangle([_u(0.10), _u(0.38), _u(0.28), _u(0.62)], radius=_u(0.03), fill=255)
    d.polygon(_pts([(0.24, 0.38), (0.50, 0.18), (0.50, 0.82), (0.24, 0.62)]), fill=255)


def g_vol_down(d):
    _speaker(d)
    d.rounded_rectangle([_u(0.60), _u(0.45), _u(0.92), _u(0.55)], radius=_u(0.03), fill=255)


def g_vol_up(d):
    _speaker(d)
    d.rounded_rectangle([_u(0.60), _u(0.45), _u(0.92), _u(0.55)], radius=_u(0.03), fill=255)
    d.rounded_rectangle([_u(0.71), _u(0.34), _u(0.81), _u(0.66)], radius=_u(0.03), fill=255)


def _loop(d):
    # 上半弧：由左往右（箭頭朝右），下半弧：由右往左（箭頭朝左）
    top = [(0.22, 0.50), (0.22, 0.40), (0.30, 0.30), (0.62, 0.30)]
    bot = [(0.78, 0.50), (0.78, 0.60), (0.70, 0.70), (0.38, 0.70)]
    _thick_polyline(d, top, 0.09)
    _thick_polyline(d, bot, 0.09)
    _arrow_head(d, (0.82, 0.30), 0, length=0.20, spread=0.13)
    _arrow_head(d, (0.18, 0.70), 180, length=0.20, spread=0.13)


def g_loop(d):
    _loop(d)


def g_loop_one(d):
    _loop(d)
    # 中央「1」
    d.rounded_rectangle([_u(0.455), _u(0.38), _u(0.545), _u(0.62)], radius=_u(0.02), fill=255)
    d.polygon(_pts([(0.455, 0.38), (0.545, 0.38), (0.455, 0.47), (0.40, 0.45)]), fill=255)


def g_shuffle(d):
    _thick_polyline(d, [(0.12, 0.30), (0.30, 0.30), (0.62, 0.70), (0.74, 0.70)], 0.085)
    _thick_polyline(d, [(0.12, 0.70), (0.30, 0.70), (0.62, 0.30), (0.74, 0.30)], 0.085)
    _arrow_head(d, (0.92, 0.30), 0, length=0.20, spread=0.13)
    _arrow_head(d, (0.92, 0.70), 0, length=0.20, spread=0.13)


def g_switch_node(d):
    # 上：往右箭頭；下：往左箭頭（⇄）
    _thick_polyline(d, [(0.14, 0.34), (0.70, 0.34)], 0.09)
    _arrow_head(d, (0.88, 0.34), 0, length=0.22, spread=0.15)
    _thick_polyline(d, [(0.30, 0.66), (0.86, 0.66)], 0.09)
    _arrow_head(d, (0.12, 0.66), 180, length=0.22, spread=0.15)


GLYPHS = {
    "play": g_play,
    "pause": g_pause,
    "rewind": g_rewind,
    "forward": g_forward,
    "skip": g_skip,
    "stop": g_stop,
    "vol_down": g_vol_down,
    "vol_up": g_vol_up,
    "loop": g_loop,
    "loop_one": g_loop_one,
    "shuffle": g_shuffle,
    "switch_node": g_switch_node,
}


def render(glyph_fn) -> Image.Image:
    mask = Image.new("L", (S, S), 0)
    glyph_fn(ImageDraw.Draw(mask))

    # 深色描邊：將遮罩外擴後作為底層
    outline = mask.filter(ImageFilter.MaxFilter(STROKE_W * 2 + 1))
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(Image.new("RGBA", (S, S), STROKE), (0, 0), outline)
    img.paste(Image.new("RGBA", (S, S), FILL), (0, 0), mask)
    return img.resize((SIZE, SIZE), Image.LANCZOS)


def main() -> None:
    os.makedirs(ICON_DIR, exist_ok=True)
    for key, fn in GLYPHS.items():
        path = os.path.join(ICON_DIR, f"{emoji_name(key)}.png")
        render(fn).save(path, optimize=True)
        print(f"✅ {path}（{os.path.getsize(path)} bytes）")


if __name__ == "__main__":
    main()
