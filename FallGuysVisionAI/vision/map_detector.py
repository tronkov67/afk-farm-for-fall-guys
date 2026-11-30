from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytesseract
from rapidfuzz import fuzz, process

try:
    import mss
except ImportError:
    mss = None


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MAPS_FILE = PROJECT_ROOT / "data" / "maps.json"

# Координаты рассчитаны на изображение 1920x1080.
# Название карты встречалось в двух местах:
# 1) верхний левый розовый баннер;
# 2) нижний левый цветной баннер.
TITLE_REGIONS_1080P = [
    (0, 0, 850, 155, "top_left"),
    (0, 720, 430, 880, "bottom_left"),
]

# Плашка категории "ПОЛОСА" на присланных загрузочных экранах.
CATEGORY_REGION_1080P = (1450, 165, 1650, 240)


def normalize_text(value: str) -> str:
    value = value.upper().replace("Ё", "Е")
    value = re.sub(r"[^А-ЯA-Z0-9 ]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def load_database() -> dict[str, Any]:
    with MAPS_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)


def configure_tesseract(custom_path: str | None = None) -> None:
    if custom_path:
        pytesseract.pytesseract.tesseract_cmd = custom_path
        return

    # Стандартный путь установки Tesseract в Windows.
    common = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if common.exists():
        pytesseract.pytesseract.tesseract_cmd = str(common)


def crop_region(image: np.ndarray, region: tuple[int, int, int, int]) -> np.ndarray:
    x1, y1, x2, y2 = region
    h, w = image.shape[:2]
    x1, x2 = max(0, min(w, x1)), max(0, min(w, x2))
    y1, y2 = max(0, min(h, y1)), max(0, min(h, y2))
    return image[y1:y2, x1:x2]


def prepare_for_ocr(crop: np.ndarray) -> np.ndarray:
    if crop.size == 0:
        return crop

    # Увеличение помогает OCR читать крупные игровые заголовки.
    enlarged = cv2.resize(crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(enlarged, cv2.COLOR_BGR2GRAY) if len(enlarged.shape) == 3 else enlarged

    # Сохраняем белый текст на цветной плашке, усиливая контраст.
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    return cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]


def ocr_text(image: np.ndarray, lang: str = "rus+eng") -> tuple[str, float]:
    prepared = prepare_for_ocr(image)
    if prepared.size == 0:
        return "", 0.0

    config = "--oem 3 --psm 6"
    data = pytesseract.image_to_data(
        prepared, lang=lang, config=config, output_type=pytesseract.Output.DICT
    )

    words = []
    confidences = []
    for word, conf in zip(data.get("text", []), data.get("conf", [])):
        word = word.strip()
        try:
            confidence = float(conf)
        except (TypeError, ValueError):
            confidence = -1
        if word and confidence >= 0:
            words.append(word)
            confidences.append(confidence)

    text = " ".join(words)
    mean_conf = sum(confidences) / len(confidences) if confidences else 0.0
    return text, mean_conf


def build_name_index(database: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    index = []
    for item in database.get("maps", []):
        for candidate in [item["name"], *item.get("aliases", [])]:
            index.append((normalize_text(candidate), item))
    return index


def match_map(ocr_value: str, index: list[tuple[str, dict[str, Any]]]) -> tuple[dict[str, Any] | None, float]:
    normalized = normalize_text(ocr_value)
    if not normalized:
        return None, 0.0

    choices = [candidate for candidate, _ in index]
    result = process.extractOne(normalized, choices, scorer=fuzz.token_set_ratio)
    if not result:
        return None, 0.0

    _, score, idx = result
    return index[idx][1], float(score)


def detect_category(image: np.ndarray, database: dict[str, Any], lang: str) -> dict[str, Any] | None:
    x1, y1, x2, y2 = CATEGORY_REGION_1080P
    h, w = image.shape[:2]
    sx, sy = w / 1920.0, h / 1080.0
    region = (round(x1*sx), round(y1*sy), round(x2*sx), round(y2*sy))
    text, confidence = ocr_text(crop_region(image, region), lang=lang)
    normalized = normalize_text(text)

    for item in database.get("maps", []):
        for alias in item.get("category_aliases", []):
            if normalize_text(alias) in normalized:
                return {
                    "category": item.get("category"),
                    "category_ru": item.get("category_ru"),
                    "ocr_text": text,
                    "ocr_confidence": round(confidence, 1)
                }

    # Общие категории, даже если карта ещё не внесена в базу.
    categories = {
        "ПОЛОСА": ("COURSE", "Полоса"),
        "ВЫЖИВАНИЕ": ("SURVIVAL", "Выживание"),
        "НА ОЧКИ": ("POINTS", "На очки"),
        "ЛОГИКА": ("LOGIC", "Логика"),
        "ФИНАЛ": ("FINAL", "Финал"),
        "КОМАНДА": ("TEAM", "Команда")
    }
    for alias, (code, ru) in categories.items():
        if normalize_text(alias) in normalized:
            return {
                "category": code,
                "category_ru": ru,
                "ocr_text": text,
                "ocr_confidence": round(confidence, 1)
            }
    return None


def detect_map(image: np.ndarray, lang: str = "rus+eng", threshold: float = 72.0) -> dict[str, Any]:
    if image is None or image.size == 0:
        raise ValueError("Получено пустое изображение.")

    height, width = image.shape[:2]
    if (width, height) != (1920, 1080):
        # Координаты регионов масштабируются относительно 1920x1080.
        sx, sy = width / 1920.0, height / 1080.0
    else:
        sx = sy = 1.0

    database = load_database()
    index = build_name_index(database)

    region_results = []
    best_map = None
    best_score = 0.0
    best_text = ""
    best_region = None
    best_ocr_confidence = 0.0

    for x1, y1, x2, y2, region_name in TITLE_REGIONS_1080P:
        scaled = (round(x1*sx), round(y1*sy), round(x2*sx), round(y2*sy))
        text, ocr_conf = ocr_text(crop_region(image, scaled), lang=lang)
        candidate, score = match_map(text, index)
        region_results.append({
            "region": region_name,
            "ocr_text": text,
            "ocr_confidence": round(ocr_conf, 1),
            "match_score": round(score, 1),
        })
        if score > best_score:
            best_map, best_score = candidate, score
            best_text, best_region = text, region_name
            best_ocr_confidence = ocr_conf

    category = detect_category(image, database, lang)

    matched = best_map is not None and best_score >= threshold
    return {
        "status": "matched" if matched else "unknown",
        "map_id": best_map["id"] if matched else None,
        "map_name": best_map["name"] if matched else None,
        "category": (category or {}).get("category") or (best_map or {}).get("category"),
        "category_ru": (category or {}).get("category_ru") or (best_map or {}).get("category_ru"),
        "match_score": round(best_score, 1),
        "ocr_confidence": round(best_ocr_confidence, 1),
        "title_region": best_region,
        "title_ocr": best_text,
        "category_ocr": category,
        "resolution": f"{width}x{height}",
        "regions_checked": region_results,
        "note": None if matched else "Карта не найдена в базе или OCR не смог уверенно прочитать название."
    }


def capture_screen() -> np.ndarray:
    if mss is None:
        raise RuntimeError("Не установлен mss. Выполните: pip install mss")
    with mss.mss() as sct:
        monitor = sct.monitors[1]  # основной монитор
        shot = np.array(sct.grab(monitor))
        return cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)


def main() -> int:
    parser = argparse.ArgumentParser(description="Fall Guys Vision AI — Map Detection")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", help="Путь к скриншоту для проверки")
    source.add_argument("--live", action="store_true", help="Проверять основной экран каждые N секунд")
    parser.add_argument("--interval", type=float, default=1.0, help="Интервал live-захвата в секундах")
    parser.add_argument("--lang", default="rus+eng", help="Языки Tesseract, например rus+eng")
    parser.add_argument("--tesseract", default=None, help="Путь к tesseract.exe")
    parser.add_argument("--threshold", type=float, default=72.0, help="Порог совпадения названия 0–100")
    args = parser.parse_args()

    configure_tesseract(args.tesseract)

    if args.image:
        image = cv2.imread(args.image)
        if image is None:
            print(json.dumps({"error": f"Не удалось открыть изображение: {args.image}"}, ensure_ascii=False))
            return 2
        result = detect_map(image, lang=args.lang, threshold=args.threshold)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "matched" else 1

    print("Live Map Detection запущен. Для остановки нажмите Ctrl+C.")
    try:
        while True:
            frame = capture_screen()
            result = detect_map(frame, lang=args.lang, threshold=args.threshold)
            print(json.dumps(result, ensure_ascii=False))
            time.sleep(max(0.2, args.interval))
    except KeyboardInterrupt:
        print("\nОстановлено.")
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
