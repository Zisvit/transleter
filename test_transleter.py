#!/usr/bin/env python3
"""Тесты для Transleter"""

import os
import sys
import unittest

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HAS_DISPLAY = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
GUI_SKIP = pytest.mark.skipif(
    not HAS_DISPLAY, reason="GUI tests require X11 or Wayland"
)

try:
    import pytesseract  # noqa: F401
    HAS_PYTESSERACT = True
except Exception:
    HAS_PYTESSERACT = False

try:
    from deep_translator import GoogleTranslator  # noqa: F401
    HAS_DEEP_TRANSLATOR = True
except Exception:
    HAS_DEEP_TRANSLATOR = False

try:
    import PyQt5  # noqa: F401
    HAS_PYQT5 = True
except Exception:
    HAS_PYQT5 = False

from PIL import Image, ImageDraw, ImageFont, ImageStat

from transleter import (
    ScreenCapture, OCREngine, TranslatorEngine, TextBlock, parse_args
)


def make_test_image(text: str, size=(600, 80), font_size=28) -> Image.Image:
    img = Image.new("RGB", size, "black")
    draw = ImageDraw.Draw(img)
    for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
        if os.path.exists(p):
            font = ImageFont.truetype(p, font_size)
            break
    else:
        font = ImageFont.load_default()
    draw.text((10, 10), text, fill="white", font=font)
    return img


def make_multi_line_image(lines: list[str], size=(800, 300)) -> Image.Image:
    img = Image.new("RGB", size, "black")
    draw = ImageDraw.Draw(img)
    for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
        if os.path.exists(p):
            font = ImageFont.truetype(p, 24)
            break
    else:
        font = ImageFont.load_default()
    y = 20
    for line in lines:
        draw.text((20, y), line, fill="white", font=font)
        y += 40
    return img


@unittest.skipUnless(HAS_PYTESSERACT, "pytesseract not installed")
class TestOCR(unittest.TestCase):
    def setUp(self):
        self.ocr = OCREngine("eng")

    def test_single_line(self):
        img = make_test_image("Hello World", font_size=32)
        blocks = self.ocr.extract_blocks(img)
        self.assertGreater(len(blocks), 0)
        all_text = " ".join(b.text for b in blocks)
        self.assertIn("Hello", all_text)

    def test_bbox_valid(self):
        img = make_test_image("Test", size=(400, 60), font_size=24)
        blocks = self.ocr.extract_blocks(img)
        self.assertGreater(len(blocks), 0)
        for b in blocks:
            x1, y1, x2, y2 = b.bbox
            self.assertGreater(x2, x1)
            self.assertGreater(y2, y1)

    def test_multi_line(self):
        lines = ["Press Start", "Options", "Quit Game"]
        img = make_multi_line_image(lines, size=(800, 200))
        blocks = self.ocr.extract_blocks(img)
        self.assertGreaterEqual(len(blocks), 2)
        all_text = " ".join(b.text for b in blocks).lower()
        for expected in ["press", "options", "quit"]:
            self.assertIn(expected, all_text)

    def test_empty_image(self):
        img = Image.new("RGB", (400, 100), "black")
        blocks = self.ocr.extract_blocks(img)
        self.assertEqual(len(blocks), 0)


@unittest.skipUnless(HAS_DEEP_TRANSLATOR, "deep_translator not installed")
class TestTranslator(unittest.TestCase):
    def setUp(self):
        self.tr = TranslatorEngine("en", "ru")

    def test_batch_basic(self):
        r = self.tr.translate_batch(["Hello World"])
        self.assertEqual(len(r), 1)
        self.assertGreater(len(r[0]), 0)

    def test_batch_multiple(self):
        r = self.tr.translate_batch(["Press Start", "Game Over", "New Game"])
        self.assertEqual(len(r), 3)
        for t in r:
            self.assertGreater(len(t), 0)
            print(f"  '{t}'")

    def test_empty_batch(self):
        r = self.tr.translate_batch([])
        self.assertEqual(r, [])

    def test_cache(self):
        r1 = self.tr.translate_batch(["Good Morning"])
        r2 = self.tr.translate_batch(["Good Morning"])
        self.assertEqual(r1, r2)
        self.assertEqual(self.tr.stats["cached"], 1)


class TestOfflineTranslator(unittest.TestCase):
    @pytest.mark.skipif(
        not os.environ.get("TRANSLETER_MODEL_TESTS"),
        reason="offline model test; set TRANSLETER_MODEL_TESTS=1 to run",
    )
    def test_batch(self):
        from transleter import OfflineTranslator
        texts = ["Press Start", "Game Over"]
        result = OfflineTranslator.translate_batch(texts)
        self.assertEqual(len(result), 2)
        for t in result:
            self.assertGreater(len(t), 0)
        print(f"  Offline: {texts[0]} -> {result[0]}")


class TestScreenCapture(unittest.TestCase):
    def setUp(self):
        self.cap = ScreenCapture()

    @GUI_SKIP
    def test_capture(self):
        try:
            img = self.cap.grab_fullscreen()
        except Exception as e:
            self.skipTest(f"screen capture unavailable in this environment: {e}")
        self.assertIsNotNone(img)
        self.assertGreater(img.width, 100)
        stat = ImageStat.Stat(img)
        if stat.mean[0] + stat.mean[1] + stat.mean[2] == 0:
            self.skipTest("screen capture returned a black/empty frame")
        print(f"  Method: {self.cap._method}, Size: {img.size}")


class TestTextBlock(unittest.TestCase):
    def test_creation(self):
        b = TextBlock(text="Hello", bbox=(10, 20, 100, 50))
        self.assertEqual(b.text, "Hello")

    def test_bbox_dims(self):
        b = TextBlock(text="T", bbox=(100, 200, 400, 250))
        self.assertEqual(b.bbox[2] - b.bbox[0], 300)
        self.assertEqual(b.bbox[3] - b.bbox[1], 50)


class TestCLI(unittest.TestCase):
    def test_parse_args_defaults(self):
        old = sys.argv
        try:
            sys.argv = ["transleter.py"]
            args = parse_args()
            self.assertEqual(args.src, "en")
            self.assertEqual(args.dest, "ru")
            self.assertEqual(args.ocr_lang, "eng")
            self.assertFalse(args.offline)
            self.assertEqual(args.interval, 3.0)
        finally:
            sys.argv = old

    def test_parse_args_offline(self):
        old = sys.argv
        try:
            sys.argv = ["transleter.py", "--offline", "--src", "en", "--dest", "de", "-i", "1.5"]
            args = parse_args()
            self.assertTrue(args.offline)
            self.assertEqual(args.src, "en")
            self.assertEqual(args.dest, "de")
            self.assertEqual(args.interval, 1.5)
        finally:
            sys.argv = old


@unittest.skipUnless(HAS_PYQT5, "PyQt5 not installed")
@GUI_SKIP
class TestOverlay(unittest.TestCase):
    def test_creation(self):
        from PyQt5.QtWidgets import QApplication
        from PyQt5.QtCore import Qt
        from overlay_helper import OverlayWindow
        app = QApplication.instance() or QApplication(sys.argv)
        overlay = OverlayWindow()
        self.assertTrue(overlay.windowFlags() & Qt.FramelessWindowHint)
        self.assertTrue(overlay.testAttribute(Qt.WA_TranslucentBackground))
        overlay.close()

    def test_toggle(self):
        from PyQt5.QtWidgets import QApplication
        from overlay_helper import OverlayWindow
        app = QApplication.instance() or QApplication(sys.argv)
        overlay = OverlayWindow()
        self.assertFalse(overlay._visible)
        overlay._on_show([])
        self.assertTrue(overlay._visible)
        overlay._on_hide()
        self.assertFalse(overlay._visible)
        overlay.close()


@unittest.skipUnless(HAS_PYTESSERACT and HAS_DEEP_TRANSLATOR, "OCR/translator deps not installed")
class TestE2E(unittest.TestCase):
    @pytest.mark.skipif(
        not os.environ.get("TRANSLETER_NETWORK_TESTS"),
        reason="network translation; set TRANSLETER_NETWORK_TESTS=1 to run",
    )
    def test_ocr_translate_render(self):
        ocr = OCREngine("eng")
        tr = TranslatorEngine("en", "ru")
        img = make_test_image("Game Over", size=(500, 60), font_size=28)
        blocks = ocr.extract_blocks(img)
        self.assertGreater(len(blocks), 0)
        texts = [b.text for b in blocks]
        translations = tr.translate_batch(texts)
        self.assertEqual(len(translations), len(blocks))
        for t in translations:
            self.assertGreater(len(t), 0)
        print(f"  E2E: '{blocks[0].text}' → '{translations[0]}'")

    @unittest.skipUnless(HAS_PYQT5, "PyQt5 not installed")
    @GUI_SKIP
    def test_font_fit(self):
        """Font size should binary-search to fill bbox exactly"""
        from PyQt5.QtWidgets import QApplication
        from PyQt5.QtGui import QFontMetrics
        from overlay_helper import OverlayWindow
        app = QApplication.instance() or QApplication(sys.argv)
        overlay = OverlayWindow()

        text = "Игра окончена"
        target_w, target_h = 200, 30
        font = overlay._fit_font(text, target_w, target_h)
        fm = QFontMetrics(font)
        self.assertLessEqual(fm.horizontalAdvance(text), target_w)
        self.assertLessEqual(fm.height(), target_h)
        print(f"  Font fit: size={font.pointSizeF():.1f}, "
              f"text_w={fm.horizontalAdvance(text)}, "
              f"target_w={target_w}")
        overlay.close()


if __name__ == "__main__":
    print("=" * 60)
    print("Transleter — Тесты")
    print("=" * 60)
    unittest.main(verbosity=2)
