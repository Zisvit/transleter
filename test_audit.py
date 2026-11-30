#!/usr/bin/env python3
"""Тщательный аудит Transleter — размеры, перевод, overlay."""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest

if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    pytest.skip("GUI audit requires X11 or Wayland", allow_module_level=True)

from PIL import Image, ImageDraw, ImageFont
from transleter import (
    OCREngine, TranslatorEngine, OfflineTranslator,
    TextBlock, OverlayWindow
)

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


from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFontMetrics

app = QApplication.instance() or QApplication(sys.argv)
overlay = OverlayWindow()
ocr = OCREngine("eng")

# =====================================================================
print("=" * 70)
print("1. РАЗМЕР ШРИФТА — текст не выходит за границы bbox")
print("   (scale ≤ 1.0 значит текст влезает, >1.0 — выходит)")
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

            ov_font = overlay._find_font_size(text, bw, bh)
            fm = QFontMetrics(ov_font)
            tw = fm.horizontalAdvance(text)
            th = fm.height()

            sx = bw / tw if tw > 0 else 1.0
            sy = bh / th if th > 0 else 1.0
            scale = min(sx, sy)

            # Text fits bbox if scale ≤ 1.0
            check(f"{orig_pt}pt '{text[:18]}' fits bbox {bw}x{bh}",
                  scale <= 1.05,
                  f"scale={scale:.2f} ({'fits' if scale <= 1.0 else 'overflows'})")

# =====================================================================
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
    ov_font = overlay._find_font_size(text, bw, bh)
    fm = QFontMetrics(ov_font)
    tw = fm.horizontalAdvance(text)
    th = fm.height()
    sx = bw / tw if tw > 0 else 1.0
    sy = bh / th if th > 0 else 1.0
    scale = min(sx, sy)
    fill_w = tw * scale / bw
    fill_h = th * scale / bh
    fs = ov_font.pointSizeF()

    check(f"Game UI '{text}' in {bw}x{bh}",
          scale <= 1.05,
          f"size={fs:.1f}pt, scale={scale:.2f}, "
          f"fill={fill_w:.0%}w×{fill_h:.0%}h")

# =====================================================================
print()
print("=" * 70)
print("3. РАЗМЕР ШРИФТА — edge cases")
print("=" * 70)

edge_cases = [
    ("X", 15, 15, "tiny square"),
    ("Hi", 20, 20, "tiny square 2"),
    ("A", 10, 30, "tiny width"),
    ("B", 30, 10, "tiny height"),
    ("VICTORY", 1000, 200, "huge wide"),
    ("DEFEAT", 800, 300, "huge tall"),
    ("CHAMPION", 1200, 400, "huge both"),
]

for text, bw, bh, desc in edge_cases:
    ov_font = overlay._find_font_size(text, bw, bh)
    fm = QFontMetrics(ov_font)
    tw = fm.horizontalAdvance(text)
    th = fm.height()
    sx = bw / tw if tw > 0 else 1.0
    sy = bh / th if th > 0 else 1.0
    scale = min(sx, sy)
    fs = ov_font.pointSizeF()

    check(f"Edge '{desc}' {bw}x{bh}",
          scale <= 1.10,
          f"size={fs:.1f}pt, scale={scale:.2f}")

# =====================================================================
print()
print("=" * 70)
print("4. ПЕРЕВОД — online, сложные предложения")
print("=" * 70)

tr = TranslatorEngine("en", "ru")

complex_texts = [
    ("Press Start", "Простая фраза"),
    ("Game Over", "Два слова"),
    ("Would you like to save your progress?", "Вопрос"),
    ("You have collected all the treasures!", "Восклицание"),
    ("Defeat the dragon to unlock the next area.", "Повелительное"),
    ("The ancient prophecy speaks of a great warrior.",
     "Сложное"),
    ("Your health is low. Find a healing potion.", "2 предложения"),
    ("In the forgotten realm of Eldoria, dark forces conspire to "
     "plunge the world into eternal darkness.", "Литературное"),
    ("Congratulations! You have successfully completed the quest "
     "and earned the title of Grand Master.", "Длинное"),
    ("Warning: This action cannot be undone. All unsaved progress "
     "will be permanently lost.", "Предупреждение"),
    ("The merchant offers you a rare enchanted sword for 500 gold. "
     "Do you accept this deal?", "Диалог"),
    ("To enter the secret dungeon, you must first defeat the three "
     "guardian spirits located in the Temple of Shadows.", "Инструкция"),
    ("Critical Hit! 250% damage dealt!", "Критический"),
    ("Combo x15! +5000 bonus points!", "Комбо"),
    ("Shield active. Damage reduced by 80%.", "Статус"),
    ("Respawn in 3... 2... 1...", "Таймер"),
    ("Achievement Unlocked: Dragon Slayer", "Достижение"),
]

for text, desc in complex_texts:
    results = tr.translate_batch([text])
    check(f"Online: {desc}", len(results[0]) > 0, results[0])

# =====================================================================
print()
print("=" * 70)
print("5. ПЕРЕВОД — offline (MarianMT)")
print("=" * 70)

for text, desc in complex_texts:
    results = OfflineTranslator.translate_batch([text])
    check(f"Offline: {desc}", len(results[0]) > 0, results[0])

# =====================================================================
print()
print("=" * 70)
print("6. КАЧЕСТВО ПЕРЕВОДА — сравнение online vs offline")
print("=" * 70)

compare_texts = [
    "Press Start",
    "Game Over",
    "New Game",
    "Options",
    "Settings",
    "Are you sure you want to quit?",
    "Your score has been saved.",
    "Select your character",
    "The quest has been completed!",
    "Insufficient mana. Wait for cooldown.",
    "Boss battle incoming!",
    "Collect all 5 keys to unlock the door.",
    "Warning: Boss approaching from the east.",
    "Use arrow keys to move and space to attack.",
    "You have been poisoned. Find an antidote.",
]

online_results = tr.translate_batch(compare_texts)
offline_results = OfflineTranslator.translate_batch(compare_texts)

print(f"  {'Вход':<45} {'Online':<30} {'Offline':<30}")
print("  " + "-" * 105)
for orig, on, off in zip(compare_texts, online_results, offline_results):
    print(f"  {orig:<45} {on:<30} {off:<30}")

# Quality check: offline should produce non-empty, reasonable translations
for orig, off in zip(compare_texts, offline_results):
    check(f"Offline quality: '{orig[:30]}'",
          len(off) > 3 and off != orig,
          off)

# =====================================================================
print()
print("=" * 70)
print("7. E2E — полный пайплайн")
print("=" * 70)

e2e_tests = [
    ("Game Over", 28, (500, 80)),
    ("Press Start", 22, (400, 60)),
    ("OPTIONS", 36, (300, 70)),
    ("The Quick Brown Fox", 18, (400, 50)),
    ("HP 100/100", 16, (250, 40)),
]

for text, pt, size in e2e_tests:
    img, _ = make_image(text, font_size=pt, size=size)
    blocks = ocr.extract_blocks(img)
    if not blocks:
        info(f"E2E: OCR failed for '{text}' at {pt}pt")
        continue

    b = blocks[0]
    bw, bh = b.bbox[2] - b.bbox[0], b.bbox[3] - b.bbox[1]

    translations = tr.translate_batch([b.text])
    t_text = translations[0]

    ov_font = overlay._find_font_size(t_text, bw, bh)
    fm = QFontMetrics(ov_font)
    tw = fm.horizontalAdvance(t_text)
    th = fm.height()

    sx = bw / tw if tw > 0 else 1.0
    sy = bh / th if th > 0 else 1.0
    scale = min(sx, sy)

    check(f"E2E '{text}' → '{t_text}'",
          scale <= 1.10 and len(t_text) > 0,
          f"bbox={bw}x{bh}, scale={scale:.2f}")

# =====================================================================
print()
print("=" * 70)
print("8. E2E — перевод и подгонка размера")
print("   Проверяем что после перевода English→Russian,")
print("   текст всё ещё влезает в bbox оригинала")
print("=" * 70)

e2e_size_tests = [
    "Game Over",
    "Press Start",
    "Options",
    "New Game",
    "Settings",
    "Player 1 Wins",
    "Return to Menu",
    "Continue?",
    "Volume",
    "Loading 87%",
]

for text in e2e_size_tests:
    # Create image with English text
    pil_font = ImageFont.truetype(font_path, 28) if os.path.exists(font_path) else ImageFont.load_default()
    bb = pil_font.getbbox(text)
    tw_en = bb[2] - bb[0]
    th_en = bb[3] - bb[1]

    img = Image.new("RGB", (tw_en + 40, th_en + 40), "black")
    draw = ImageDraw.Draw(img)
    draw.text((10, 10), text, fill="white", font=pil_font)

    blocks = ocr.extract_blocks(img)
    if not blocks:
        info(f"E2E size: OCR failed for '{text}'")
        continue

    b = blocks[0]
    bw, bh = b.bbox[2] - b.bbox[0], b.bbox[3] - b.bbox[1]

    # Translate
    translations = tr.translate_batch([b.text])
    t_text = translations[0]

    # Find overlay font for translated text
    ov_font = overlay._find_font_size(t_text, bw, bh)
    fm = QFontMetrics(ov_font)
    tw_ru = fm.horizontalAdvance(t_text)
    th_ru = fm.height()

    # After QPainter scale, text fills bbox
    sx = bw / tw_ru if tw_ru > 0 else 1.0
    sy = bh / th_ru if th_ru > 0 else 1.0
    scale = min(sx, sy)
    rendered_w = tw_ru * scale
    rendered_h = th_ru * scale
    area_fill = (rendered_w * rendered_h) / (bw * bh) if (bw * bh) > 0 else 0

    check(f"'{text}' → '{t_text}'",
          scale <= 1.10,
          f"EN bbox={bw}x{bh}, RU rendered={rendered_w:.0f}x{rendered_h:.0f}, "
          f"area={area_fill:.0%}")

# =====================================================================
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
print("=" * 70)
