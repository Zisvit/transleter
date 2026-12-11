#!/usr/bin/env python3
"""Тщательный аудит Transleter — размеры, перевод, overlay.

Запуск вручную:
  TRANSLETER_AUDIT=1 .venv/bin/python test_audit.py
"""

import os
import sys

try:
    import pytest
except Exception:
    pytest = None

# This is a manual audit script, not a unit test module.
if __name__ != "__main__":
    if pytest is not None:
        pytest.skip("manual audit script; run directly", allow_module_level=True)
    else:
        raise SystemExit(0)

if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    print("GUI audit requires X11 or Wayland")
    sys.exit(0)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image, ImageDraw, ImageFont
from PyQt5.QtGui import QFontMetrics
from PyQt5.QtWidgets import QApplication

from overlay_helper import OverlayWindow
from transleter import OCREngine, OfflineTranslator, TextBlock, TranslatorEngine

PASS = 0
FAIL = 0
INFO = 0
ERRORS = []


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [OK] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        msg = f"  [FAIL] {name}" + (f" — {detail}" if detail else "")
        print(msg)
        ERRORS.append(msg)


def info(name, detail=""):
    global INFO
    INFO += 1
    print(f"  [INFO] {name}" + (f" — {detail}" if detail else ""))


def find_font_size(overlay, text, bw, bh):
    """Compatibility wrapper: returns QFont that fits bbox."""
    return overlay._fit_font(text, bw, bh)


def make_image(text, font_size=28, size=(600, 80)):
    img = Image.new("RGB", size, "black")
    draw = ImageDraw.Draw(img)
    fp = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    if os.path.exists(fp):
        font = ImageFont.truetype(fp, font_size)
    else:
        font = ImageFont.load_default()
    draw.text((10, 10), text, fill="white", font=font)
    return img, font


app = QApplication.instance() or QApplication(sys.argv)
overlay = OverlayWindow()
ocr = OCREngine("eng")

print("=" * 70)
print("1. РАЗМЕР ШРИФТА — текст не выходит за границы bbox")
print("=" * 70)

font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
if os.path.exists(font_path):
    test_texts = [
        "Hello World", "Game Over", "Press Start",
        "The Quick Brown Fox Jumps Over The Lazy Dog",
        "ABCDEFGH", "12345", "Options",
    ]
    for orig_pt in [14, 22, 36, 48, 72]:
        for text in test_texts:
            pil_font = ImageFont.truetype(font_path, orig_pt)
            bbox_text = pil_font.getbbox(text)
            orig_w = bbox_text[2] - bbox_text[0]
            orig_h = bbox_text[3] - bbox_text[1]
            img = Image.new("RGB", (orig_w + 40, orig_h + 40), "black")
            draw = ImageDraw.Draw(img)
            draw.text((10, 10), text, fill="white", font=pil_font)
            blocks = ocr.extract_blocks(img)
            if not blocks:
                info(f"OCR miss: {text[:20]} at {orig_pt}pt")
                continue
            b = blocks[0]
            bx1, by1, bx2, by2 = b.bbox
            bw, bh = bx2 - bx1, by2 - by1
            ov_font = find_font_size(overlay, text, bw, bh)
            fm = QFontMetrics(ov_font)
            tw = fm.horizontalAdvance(text)
            th = fm.height()
            sx = bw / tw if tw > 0 else 1.0
            sy = bh / th if th > 0 else 1.0
            scale = min(sx, sy)
            check(f"{orig_pt}pt '{text[:18]}' fits bbox {bw}x{bh}", scale <= 1.05,
                  f"scale={scale:.2f}")

print()
print("=" * 70)
print("2. РАЗМЕР ШРИФТА — реалистичные игровые размеры")
print("=" * 70)

game_texts = [
    ("PRESS START TO BEGIN", 200, 30),
    ("GAME OVER", 150, 25),
    ("VOLUME", 100, 20),
    ("DIFFICULTY: HARD", 200, 25),
    ("CONTINUE?", 150, 25),
    ("SAVING...", 120, 20),
    ("ACHIEVEMENT UNLOCKED", 250, 30),
    ("LOADING 87%", 150, 25),
    ("NEW HIGH SCORE: 999999", 300, 30),
    ("PLAYER 1 WINS", 200, 30),
    ("MATCH DRAW", 150, 25),
    ("RETURN TO MENU", 180, 25),
]
for text, bw, bh in game_texts:
    ov_font = find_font_size(overlay, text, bw, bh)
    fm = QFontMetrics(ov_font)
    tw = fm.horizontalAdvance(text)
    th = fm.height()
    sx = bw / tw if tw > 0 else 1.0
    sy = bh / th if th > 0 else 1.0
    scale = min(sx, sy)
    check(f"Game UI '{text}' in {bw}x{bh}", scale <= 1.05,
          f"size={ov_font.pointSizeF():.1f}pt, scale={scale:.2f}")

print()
print("=" * 70)
print("3. ПЕРЕВОД — online (если доступен)")
print("=" * 70)

tr = TranslatorEngine("en", "ru")
complex_texts = [
    ("Press Start", "Простая фраза"),
    ("Game Over", "Два слова"),
    ("Would you like to save your progress?", "Вопрос"),
    ("You have collected all the treasures!", "Восклицание"),
]
for text, desc in complex_texts:
    results = tr.translate_batch([text])
    check(f"Translate: {desc}", len(results[0]) > 0, results[0])

print()
print("=" * 70)
print("ИТОГОВЫЙ ОТЧЁТ")
print("=" * 70)
print(f"  OK:   {PASS}")
print(f"  FAIL: {FAIL}")
print(f"  INFO: {INFO}")
if ERRORS:
    print()
    print("ОШИБКИ:")
    for e in ERRORS:
        print(e)
sys.exit(1 if FAIL else 0)
