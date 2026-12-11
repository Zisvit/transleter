# Transleter

> Real-time EN→RU перевод текста с экрана: OCR + overlay поверх игр и приложений (X11/Wayland).

Transleter делает скриншот экрана, распознаёт текст через Tesseract OCR, переводит его и показывает результат поверх окна через отдельный overlay.

## Возможности

- **OCR** через `pytesseract` (Tesseract)
- **Перевод EN→RU**: онлайн Google Translate (`deep-translator`) + fallback на offline MarianMT (`transformers`)
- **Overlay поверх приложений**
  - X11/XWayland: отдельный Qt helper с click-through через XShape
  - Wayland: нативный layer-shell overlay (wlroots-совместимые композиторы)
- **Горячие клавиши**: `F12` — вкл/выкл overlay, `Ctrl+Q` — выход
- **Кэш переводов** и простая детекция изменений кадра

## Требования

- Python 3.10+
- Системный Tesseract OCR (`tesseract-ocr`)
- Для X11 overlay: PyQt5 + X11 (`libX11`, `libXext`)
- Для Wayland overlay: композитор с поддержкой `wlr-layer-shell`

## Установка

```bash
uv sync
# или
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
- `TRANSLETER_AUDIT=1` + `python test_audit.py` — ручной аудит

## Структура

```text
.
├── transleter.py        # основной цикл: захват экрана, OCR, перевод, IPC с overlay
├── overlay_helper.py    # X11/Qt overlay helper
├── wayland_overlay.py   # Wayland layer-shell overlay helper
├── test_*.py            # тесты
└── pyproject.toml
```

## Как это работает

1. Захват экрана (`mss` / `spectacle` fallback).
2. OCR извлекает текст.
3. Текст переводится (онлайн или offline).
4. Перевод отправляется в overlay-процесс для отображения поверх экрана.
