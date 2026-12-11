# Transleter

Переводчик текста на экране в реальном времени: **скриншот → OCR → перевод → overlay**.

Проект заточен под простой сценарий: сидишь в игре/приложении на английском, жмёшь хоткей — поверх появляется русский перевод.

## Что внутри

- **OCR**: `pytesseract` + Tesseract (`eng` по умолчанию).
- **Перевод**: Google Translate через `deep-translator` (онлайн) с fallback на offline MarianMT (`Helsinki-NLP/opus-mt-en-ru`, `transformers`).
- **Overlay**:
  - X11/XWayland — Qt helper (`overlay_helper.py`) с click-through (XShape)
  - Wayland — нативный layer-shell overlay (`wayland_overlay.py`) для wlroots-совместимых композиторов
- **Удобства**: кэш переводов, детекция изменений кадра, авто-выбор метода скриншота (`mss` или `spectacle`).

## Требования

- Python 3.10+
- Tesseract OCR (`tesseract-ocr`, для русского при необходимости `tesseract-ocr-rus`)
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

Опции:

```bash
python transleter.py --help
python transleter.py --interval 2.0 --ocr-lang eng --src en --dest ru
python transleter.py --offline
```

| Опция | Что делает |
|---|---|
| `-i, --interval` | Интервал обновления (сек) |
| `--ocr-lang` | Язык OCR (tesseract) |
| `--src` / `--dest` | Языки перевода |
| `--offline` | Не использовать онлайн-перевод, только MarianMT |
| `--version` | Версия |

## Управление

- `F12` — вкл/выкл overlay
- `Ctrl+Q` — выход

## Как это работает

1. `ScreenCapture` снимает экран (`mss` или `spectacle`).
2. `OCREngine` нормализует изображение и извлекает текст.
3. `Translator` переводит строки (Google → fallback MarianMT), кеширует результат.
4. Overlay рисует перевод поверх экрана, не перехватывая клики.

## Проверка / тесты

```bash
uv run pytest -q
# или
python -m pytest -q
```

Переменные окружения для дополнительных тестов:

- `TRANSLETER_NETWORK_TESTS=1` — реальные онлайн-переводы
- `TRANSLETER_MODEL_TESTS=1` — offline MarianMT (нужна модель)
- `TRANSLETER_AUDIT=1` + `python test_audit.py` — ручной аудит

## Ограничения

- Качество зависит от Tesseract/OCR и шрифта в игре.
- Онлайн-перевод требует сети; offline режим требует установленную модель/зависимости.
- Wayland overlay работает не во всех композиторах (нужен layer-shell).

## Структура

```text
transleter.py       # основной цикл: capture/OCR/translate/hotkeys
overlay_helper.py   # Qt overlay (X11/XWayland)
wayland_overlay.py  # Wayland layer-shell overlay
test_*.py           # тесты
```
