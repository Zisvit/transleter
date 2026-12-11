#!/usr/bin/env python3
"""
Transleter — переводчик игр в реальном времени
Работает на KDE Wayland/X11

F12 — вкл/выкл оверлей
Ctrl+Q — выход
"""

import sys
import os
import re
import atexit
import time
import threading
import argparse
import subprocess
import tempfile
import json
import socket
from dataclasses import dataclass

import numpy as np
try:
    import pytesseract
except Exception:  # optional at import time; required for OCR runtime
    pytesseract = None
from PIL import Image, ImageFilter, ImageEnhance, ImageStat, ImageFont

try:
    from deep_translator import GoogleTranslator
except Exception:  # optional at import time; required for translation runtime
    GoogleTranslator = None


def _load_keyboard():
    """pynput's X11 backend needs DISPLAY even at import time; load it on demand."""
    from pynput import keyboard as kb

    return kb


@dataclass
class TextBlock:
    text: str
    bbox: tuple
    confidence: int = 0


# ---------------------------------------------------------------------------
# Screen capture
# ---------------------------------------------------------------------------
_capture_tmp = None


def _group_words_to_lines(words: list[TextBlock]) -> list[list[TextBlock]]:
    if not words:
        return []
    sorted_words = sorted(words, key=lambda w: (w.bbox[1], w.bbox[0]))
    lines: list[list[TextBlock]] = [[sorted_words[0]]]
    for w in sorted_words[1:]:
        prev = lines[-1][-1]
        prev_cy = (prev.bbox[1] + prev.bbox[3]) / 2
        cur_cy = (w.bbox[1] + w.bbox[3]) / 2
        prev_h = prev.bbox[3] - prev.bbox[1]
        if abs(cur_cy - prev_cy) < prev_h * 0.6:
            lines[-1].append(w)
        else:
            lines.append([w])
    return lines


def _calibrate_font_size(word_text: str, target_h: int) -> int:
    """Find DejaVuSans font_size that renders word_text at target_h pixel height."""
    FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    lo, hi = 4, 200
    best = lo
    while lo <= hi:
        mid = (lo + hi) // 2
        try:
            font = ImageFont.truetype(FONT_PATH, mid)
        except Exception:
            break
        bbox = font.getbbox(word_text)
        gh = bbox[3] - bbox[1]
        if gh <= target_h:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _cleanup_capture():
    global _capture_tmp
    if _capture_tmp and os.path.exists(_capture_tmp):
        try:
            os.unlink(_capture_tmp)
        except OSError:
            pass


atexit.register(_cleanup_capture)


class ScreenCapture:
    def __init__(self):
        global _capture_tmp
        fd, _capture_tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        self._path = _capture_tmp
        self._session_type = os.environ.get("XDG_SESSION_TYPE", "wayland")
        self._method = self._detect_method()

    def _detect_method(self) -> str:
        if self._session_type == "x11":
            try:
                import mss
                sct = mss.MSS()
                shot = sct.grab(sct.monitors[1])
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                stat = ImageStat.Stat(img)
                if stat.stddev[0] > 1 or stat.mean[0] > 5:
                    return "mss"
            except Exception:
                pass
        return "spectacle"

    def grab_fullscreen(self) -> Image.Image:
        if self._method == "mss":
            import mss
            sct = mss.MSS()
            shot = sct.grab(sct.monitors[1])
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

        ret = subprocess.run(
            ["spectacle", "--background", "--nonotify",
             "--fullscreen", "-o", self._path],
            timeout=10, capture_output=True
        )
        if ret.returncode != 0:
            stderr = (ret.stderr or b"").decode(errors="ignore").strip()
            raise RuntimeError(f"spectacle capture failed ({ret.returncode}): {stderr}")
        try:
            img = Image.open(self._path)
            img.load()
            return img.copy()
        except Exception as e:
            raise RuntimeError(f"spectacle produced an invalid image: {e}") from e

    def grab_active(self) -> Image.Image | None:
        if self._session_type != "wayland":
            return None
        ret = subprocess.run(
            ["spectacle", "--background", "--nonotify",
             "--activewindow", "-o", self._path],
            timeout=10, capture_output=True
        )
        if ret.returncode != 0:
            return None
        try:
            img = Image.open(self._path)
            img.load()
            return img.copy()
        except Exception:
            return None


# ---------------------------------------------------------------------------
# OCR — word level
# ---------------------------------------------------------------------------
class OCREngine:
    def __init__(self, lang="eng"):
        self.lang = lang

    def extract_blocks(self, image: Image.Image) -> list[TextBlock]:
        processed = image
        w, h = image.size
        sx, sy = 1.0, 1.0
        if h < 600:
            sx, sy = 0.5, 0.5
            processed = image.resize((w * 2, h * 2), Image.LANCZOS)
        processed = ImageEnhance.Contrast(processed).enhance(2.0)
        processed = processed.filter(ImageFilter.SHARPEN)

        words: list[TextBlock] = []
        seen: set[tuple] = set()

        for psm in ["--psm 6", "--psm 3"]:
            try:
                data = pytesseract.image_to_data(
                    processed, lang=self.lang,
                    output_type=pytesseract.Output.DICT,
                    config=psm
                )
            except Exception:
                continue

            for i in range(len(data["text"])):
                text = data["text"][i].strip()
                conf = int(data["conf"][i])
                if not text or conf < 10:
                    continue

                x1 = int(data["left"][i] * sx)
                y1 = int(data["top"][i] * sy)
                x2 = int((data["left"][i] + data["width"][i]) * sx)
                y2 = int((data["top"][i] + data["height"][i]) * sy)
                if (y2 - y1) < 8 or (x2 - x1) < 5:
                    continue

                key = (x1 // 10, y1 // 10)
                if key in seen:
                    continue
                seen.add(key)
                words.append(TextBlock(text=text, bbox=(x1, y1, x2, y2),
                                       confidence=conf))

        return words


# ---------------------------------------------------------------------------
# Translator
# ---------------------------------------------------------------------------
def _check_internet() -> bool:
    import urllib.request
    try:
        urllib.request.urlopen("https://www.google.com", timeout=3)
        return True
    except Exception:
        return False


class OfflineTranslator:
    _model = None
    _tokenizer = None
    _lock = threading.Lock()

    @classmethod
    def _ensure_loaded(cls, src: str, dest: str):
        if cls._model is not None:
            return
        with cls._lock:
            if cls._model is not None:
                return
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            from transformers import MarianMTModel, MarianTokenizer
            model_name = f"Helsinki-NLP/opus-mt-{src}-{dest}"
            cls._tokenizer = MarianTokenizer.from_pretrained(model_name)
            cls._model = MarianMTModel.from_pretrained(model_name)

    @classmethod
    def translate(cls, text: str, src: str = "en", dest: str = "ru") -> str:
        cls._ensure_loaded(src, dest)
        inputs = cls._tokenizer(text, return_tensors="pt",
                                padding=True, truncation=True, max_length=512)
        translated = cls._model.generate(**inputs)
        return cls._tokenizer.batch_decode(
            translated, skip_special_tokens=True
        )[0]

    @classmethod
    def translate_batch(cls, texts: list[str],
                        src: str = "en", dest: str = "ru") -> list[str]:
        cls._ensure_loaded(src, dest)
        inputs = cls._tokenizer(texts, return_tensors="pt",
                                padding=True, truncation=True, max_length=512)
        translated = cls._model.generate(**inputs)
        return cls._tokenizer.batch_decode(
            translated, skip_special_tokens=True
        )


class TranslatorEngine:
    def __init__(self, src="en", dest="ru", offline=False):
        self._src = src
        self._dest = dest
        self._cache: dict[str, str] = {}
        self._lock = threading.Lock()
        self._online = False if offline else _check_internet()
        self._mode = "online" if self._online else "offline"
        self.stats = {"translated": 0, "cached": 0, "errors": 0}

        if self._online:
            self._translator = GoogleTranslator(source=src, target=dest)
        else:
            self._translator = None
            if not offline:
                print("  Переводчик: offline (MarianMT)")

    def _translate_online(self, texts: list[str]) -> list[str]:
        try:
            sep = "\n\u200B\n"
            joined = sep.join(texts)
            result = self._translator.translate(joined)
            if not result:
                return [""] * len(texts)
            parts = result.split("\n\u200B\n")
            if len(parts) == len(texts):
                return [r or "" for r in parts]
            results = self._translator.translate_batch(texts)
            return [r or "" for r in results]
        except Exception:
            out = []
            for t in texts:
                try:
                    r = self._translator.translate(t)
                    out.append(r or "")
                except Exception:
                    out.append("[ERR]")
            return out

    def _translate_offline(self, texts: list[str]) -> list[str]:
        return OfflineTranslator.translate_batch(texts, self._src, self._dest)

    def translate_batch(self, texts: list[str]) -> list[str]:
        if not texts:
            return []

        to_translate = []
        to_translate_idx = []
        results = [""] * len(texts)

        with self._lock:
            for i, t in enumerate(texts):
                key = t.strip().lower()
                if key in self._cache:
                    results[i] = self._cache[key]
                    self.stats["cached"] += 1
                else:
                    to_translate.append(t)
                    to_translate_idx.append(i)

        if not to_translate:
            return results

        if self._online:
            for attempt in range(3):
                try:
                    lines = self._translate_online(to_translate)
                    with self._lock:
                        for i, orig_idx in enumerate(to_translate_idx):
                            t = lines[i] if i < len(lines) else "[ERR]"
                            results[orig_idx] = t
                            self._cache[to_translate[i].strip().lower()] = t
                            self.stats["translated"] += 1
                    return results
                except Exception:
                    if attempt < 2:
                        time.sleep(0.5)
                        try:
                            self._translator = GoogleTranslator(
                                source=self._src, target=self._dest
                            )
                        except Exception:
                            pass

            print("  [!] Интернет недоступен → переключение на offline")
            self._online = False
            self._mode = "offline"
            self._translator = None

        try:
            translations = self._translate_offline(to_translate)
            with self._lock:
                for i, orig_idx in enumerate(to_translate_idx):
                    t = translations[i] if i < len(translations) else "[ERR]"
                    results[orig_idx] = t
                    self._cache[to_translate[i].strip().lower()] = t
                    self.stats["translated"] += 1
        except Exception as e:
            with self._lock:
                for orig_idx in to_translate_idx:
                    results[orig_idx] = "[ERR]"
                self.stats["errors"] += 1
            print(f"  [!] Offline ошибка: {e}", file=sys.stderr)

        return results


# ---------------------------------------------------------------------------
# Overlay helper IPC
# ---------------------------------------------------------------------------
class OverlayHelper:
    def __init__(self):
        self._sock_path = tempfile.mktemp(suffix=".sock")
        self._proc = None
        self._visible = False

    def start(self):
        session_type = os.environ.get("XDG_SESSION_TYPE", "wayland")
        helper_name = "wayland_overlay.py" if session_type == "wayland" else "overlay_helper.py"
        helper = os.path.join(os.path.dirname(os.path.abspath(__file__)), helper_name)
        if not os.path.exists(helper):
            raise FileNotFoundError(f"overlay helper not found: {helper}")
        self._proc = subprocess.Popen(
            [sys.executable, helper, self._sock_path],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        for _ in range(50):
            if os.path.exists(self._sock_path):
                time.sleep(0.1)
                if self._can_connect():
                    break
            time.sleep(0.1)

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _can_connect(self) -> bool:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(self._sock_path)
            return True
        except Exception:
            return False
        finally:
            try:
                s.close()
            except Exception:
                pass

    def _send(self, msg: dict):
        if not self._alive():
            print("  [overlay] helper died, restarting...", file=sys.stderr)
            self.start()
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(2)
            s.connect(self._sock_path)
            data = json.dumps(msg).encode()
            s.sendall(data)
            s.close()
        except (BrokenPipeError, OSError) as e:
            print(f"  [overlay] send error: {e}", file=sys.stderr)
            try:
                s.close()
            except Exception:
                pass

    def toggle(self):
        self._visible = not self._visible
        if self._visible:
            self._send({"cmd": "show", "items": []})
        else:
            self._send({"cmd": "hide"})

    def show(self):
        self._visible = True
        self._send({"cmd": "show", "items": []})

    def hide(self):
        self._visible = False
        self._send({"cmd": "hide"})

    def push_items(self, items: list):
        payload = []
        for tb, tr, fs in items:
            payload.append({"bbox": list(tb.bbox), "text": tr, "font_size": fs})
        self._send({"cmd": "show", "items": payload})

    def status(self, text: str):
        self._send({"cmd": "status", "text": text})

    def quit(self):
        self._send({"cmd": "quit"})
        if self._proc:
            self._proc.terminate()


# ---------------------------------------------------------------------------
# Frame differencing — only OCR changed regions
# ---------------------------------------------------------------------------
class FrameDiff:
    def __init__(self, threshold: int = 30, scale: float = 0.25,
                 min_region: int = 100, pad: int = 40):
        self._prev: np.ndarray | None = None
        self._threshold = threshold
        self._scale = scale
        self._min_region = min_region
        self._pad = pad

    def _to_gray(self, img: Image.Image) -> np.ndarray:
        small = img.resize(
            (int(img.width * self._scale), int(img.height * self._scale)),
            Image.BILINEAR,
        )
        return np.array(small.convert("L"))

    def detect_changed_bbox(self, img: Image.Image) -> tuple[int, int, int, int] | None:
        gray = self._to_gray(img)
        if self._prev is None:
            self._prev = gray
            return None
        diff = np.abs(gray.astype(np.int16) - self._prev.astype(np.int16))
        mask = diff > self._threshold
        self._prev = gray
        if not mask.any():
            return None
        ys, xs = np.where(mask)
        s = self._scale
        x1 = max(0, int(xs.min() / s) - self._pad)
        y1 = max(0, int(ys.min() / s) - self._pad)
        x2 = int(xs.max() / s) + self._pad
        y2 = int(ys.max() / s) + self._pad
        if (x2 - x1) < self._min_region or (y2 - y1) < self._min_region:
            return None
        return (x1, y1, min(x2, img.width), min(y2, img.height))

    def reset(self):
        self._prev = None


# ---------------------------------------------------------------------------
# Main app
# ---------------------------------------------------------------------------
class TransleterApp:
    def __init__(self, args):
        self.interval = args.interval
        self.running = False

        self.capture = ScreenCapture()
        self.ocr = OCREngine(args.ocr_lang)
        self.translator = TranslatorEngine(args.src, args.dest, offline=args.offline)

        try:
            pytesseract.get_tesseract_version()
        except Exception as e:
            print(f"  [!] Tesseract OCR не найден: {e}", file=sys.stderr)
            print("      Установите пакет tesseract-ocr для работы распознавания.", file=sys.stderr)

        if args.offline:
            print("  Режим: offline (принудительно)")

        self._overlay = OverlayHelper()
        self._first_frame_done = threading.Event()
        self._frame_diff = FrameDiff()
        self._prev_items: list[tuple[TextBlock, str]] = []
        self._prev_items_ttl = 0
        self._full_ocr_counter = 0

    def _ocr_region(self, image: Image.Image,
                    bbox: tuple[int, int, int, int] | None) -> list[TextBlock]:
        if bbox:
            x1, y1, x2, y2 = bbox
            crop = image.crop((x1, y1, x2, y2))
            words = self.ocr.extract_blocks(crop)
            for w in words:
                ox1, oy1, ox2, oy2 = w.bbox
                w.bbox = (ox1 + x1, oy1 + y1, ox2 + x1, oy2 + y1)
            return words
        return self.ocr.extract_blocks(image)

    def _process_frame(self):
        try:
            t0 = time.time()
            image = self.capture.grab_fullscreen()
            h_img = image.height
            t1 = time.time()

            self._full_ocr_counter += 1
            force_full = self._full_ocr_counter % 10 == 1

            if force_full:
                self._frame_diff.reset()
                changed_bbox = None
            else:
                changed_bbox = self._frame_diff.detect_changed_bbox(image)

            if changed_bbox is None and self._prev_items and not force_full:
                self._overlay.push_items(self._prev_items)
                t3 = time.time()
                s = self.translator.stats
                print(f"  [кеш] {len(self._prev_items)} строк | "
                      f"{t3-t0:.1f}s | Всего: {s['translated']} переводов")
                return

            words = self._ocr_region(image, changed_bbox)

            words = [w for w in words
                     if 50 < w.bbox[1] < h_img - 50
                     and abs(w.bbox[3] - w.bbox[1]) < h_img // 2]

            t2 = time.time()

            if not words:
                if self._prev_items and self._prev_items_ttl > 0:
                    self._prev_items_ttl -= 1
                    self._overlay.push_items(self._prev_items)
                    print(f"  [ttl] {len(self._prev_items)} строк | "
                          f"{t2-t0:.1f}s | ttl={self._prev_items_ttl}")
                    return
                self._prev_items = []
                self._overlay.push_items([])
                return

            self._prev_items_ttl = 3

            lines = _group_words_to_lines(words)
            items: list[tuple[TextBlock, str]] = []
            to_translate = []
            line_of_item = []

            for line_idx, line_words in enumerate(lines):
                x1 = min(w.bbox[0] for w in line_words)
                y1 = min(w.bbox[1] for w in line_words)
                x2 = max(w.bbox[2] for w in line_words)
                y2 = max(w.bbox[3] for w in line_words)
                line_text = " ".join(w.text for w in line_words)
                line_block = TextBlock(text=line_text, bbox=(x1, y1, x2, y2))
                if re.search(r'[a-zA-Z]{2,}', line_text):
                    line_of_item.append(line_idx)
                    to_translate.append(len(items))
                    items.append((line_block, "", 0))

            if to_translate:
                texts = [items[i][0].text for i in to_translate]
                translations = self.translator.translate_batch(texts)
                for item_idx, line_idx, tr in zip(to_translate, line_of_item, translations):
                    words_in_line = lines[line_idx]
                    raw_h = sorted(
                        [w.bbox[3] - w.bbox[1] for w in words_in_line]
                    )[len(words_in_line) // 2]
                    fs = max(8, min(16, raw_h))
                    items[item_idx] = (items[item_idx][0], tr, fs)

            t3 = time.time()

            if changed_bbox is not None:
                new_items = []
                for ni, nt, fs in items:
                    overlap = False
                    for pi, _, _ in self._prev_items:
                        if (ni.bbox[1] < pi.bbox[3] and ni.bbox[3] > pi.bbox[1] and
                                ni.bbox[0] < pi.bbox[2] and ni.bbox[2] > pi.bbox[0]):
                            overlap = True
                            break
                    if not overlap:
                        new_items.append((ni, nt, fs))
                items = new_items + self._prev_items

            self._prev_items = items
            self._overlay.push_items(items)

            s = self.translator.stats
            region = "full" if changed_bbox is None else "region"
            self._overlay.status(
                f"{self.translator._mode} | {len(items)} lines | "
                f"{t3-t0:.1f}s"
            )
            print(f"  {len(words)} слов [{region}] | OCR {t2-t1:.1f}s | "
                  f"Перевод {t3-t2:.1f}s | {t3-t0:.1f}s | "
                  f"Всего: {s['translated']} переводов")

        except Exception as e:
            import traceback
            print(f"[error] {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)

    def _worker(self):
        while self.running:
            if self._overlay._visible:
                self._process_frame()
                self._first_frame_done.set()
                time.sleep(self.interval)
            else:
                time.sleep(0.1)

    def start(self):
        self.running = True

        self._overlay.start()

        kb = _load_keyboard()

        self._ctrl_pressed = False

        def on_press(key):
            if key == kb.Key.f12:
                self._overlay.toggle()
                state = "ВКЛ" if self._overlay._visible else "ВЫКЛ"
                print(f"  Оверлей: {state}")
            elif key in (kb.Key.ctrl_l, kb.Key.ctrl_r):
                self._ctrl_pressed = True
            elif hasattr(key, 'char') and key.char == 'q' and self._ctrl_pressed:
                self._overlay.quit()
                os._exit(0)

        def on_release(key):
            if key in (kb.Key.ctrl_l, kb.Key.ctrl_r):
                self._ctrl_pressed = False

        self._hotkey_listener = kb.Listener(
            on_press=on_press, on_release=on_release
        )
        self._hotkey_listener.daemon = True
        self._hotkey_listener.start()

        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

        print("Transleter запущен")
        print(f"  Захват: {self.capture._method} ({self.capture._session_type})")
        print(f"  Перевод: {self.translator._mode}")
        print(f"  Интервал: {self.interval}с")
        print("  F12 — вкл/выкл | Ctrl+Q — выход")
        session_type = os.environ.get("XDG_SESSION_TYPE", "wayland")
        if session_type == "wayland":
            print("  Click-through: wl_region (native Wayland)")
        else:
            print("  Click-through: SHAPE (XWayland)")

        try:
            self._thread.join()
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self):
        self.running = False
        self._overlay.quit()
        try:
            self._hotkey_listener.stop()
        except Exception:
            pass


__version__ = "0.1.0"


def parse_args():
    p = argparse.ArgumentParser(description="Transleter — переводчик игр")
    p.add_argument("-i", "--interval", type=float, default=3.0,
                   help="Интервал обновления (сек)")
    p.add_argument("--ocr-lang", default="eng", help="Язык OCR")
    p.add_argument("--src", default="en", help="Исходный язык")
    p.add_argument("--dest", default="ru", help="Целевой язык")
    p.add_argument("--offline", action="store_true",
                   help="Принудительно offline (MarianMT)")
    p.add_argument("--version", action="version", version=f"transleter {__version__}")
    return p.parse_args()


def main():
    args = parse_args()
    app = TransleterApp(args)
    app.start()


if __name__ == "__main__":
    main()
