# Transleter

Переводчик текста на экране в реальном времени (EN→RU). Делает скриншот, распознаёт текст (OCR), переводит и показывает перевод поверх экрана через overlay.

## Возможности

- OCR через `pytesseract` (Tesseract)
- Перевод онлайн через Google Translate (`deep-translator`) с fallback на offline MarianMT (`transformers`)
- Overlay поверх игр/приложений:
  - X11/XWayland: отдельный Qt helper с click-through через XShape
  - Wayland: нативный layer-shell overlay (wlroots-совместимые композиторы)
- Горячие клавиши: `F12` — вкл/выкл overlay, `Ctrl+Q` — выход
- Кэш переводов и простая детекция изменений кадра

## Требования

- Python 3.10+
- Системный Tesseract OCR (`tesseract-ocr`)
- Для X11 overlay: PyQt5 + X11 (`libX11`, `libXext`)
- Для Wayland overlay: композитор с поддержкой `wlr-layer-shell`

## Установка

```bash
uv sync
```

Или через pip:

```bash
pip install -e .
```

## Запуск

```bash
uv run transleter
# или
python transleter.py
```

Полезные опции:

```bash
python transleter.py --help
python transleter.py --interval 2.0 --src en --dest ru
python transleter.py --offline
```

## Тесты

```bash
uv run pytest -q
```

GUI/сетевые тесты пропускаются автоматически, если нет дисплея или переменных окружения:

- `TRANSLETER_NETWORK_TESTS=1` — тесты с реальным онлайн-переводом
- `TRANSLETER_MODEL_TESTS=1` — тест offline MarianMT (требует модель)
- `TRANSLETER_AUDIT=1` + запуск `python test_audit.py` — ручной аудит

## Структура

- `transleter.py` — основной цикл: захват экрана, OCR, перевод, IPC с overlay
- `overlay_helper.py` — X11/Qt overlay helper
- `wayland_overlay.py` — Wayland layer-shell overlay helper
- `test_*.py` — тесты
