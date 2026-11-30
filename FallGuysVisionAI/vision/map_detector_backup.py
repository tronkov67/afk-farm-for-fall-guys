from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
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


# ============================================================
# PATHS
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MAPS_FILE = PROJECT_ROOT / "data" / "maps.json"
DEFAULT_STATE_FILE = PROJECT_ROOT / "state" / "match_state.json"


# ============================================================
# OCR CONFIGURATION
# ============================================================

DEFAULT_LANG = "rus+eng"
DEFAULT_INTERVAL = 0.45
DEFAULT_THRESHOLD = 72

# Tesseract PSM modes
PSM_MAP = 6
PSM_STATUS = 11

# A little history is needed to avoid switching states because
# of one bad OCR frame.
STATE_CONFIRM_FRAMES = 2

# Countdown disappears briefly between OCR frames.
COUNTDOWN_MEMORY_SECONDS = 4.0


# ============================================================
# TEXT HELPERS
# ============================================================

def normalize_text(value: str) -> str:
    """Normalize OCR text for matching."""
    value = unicodedata.normalize("NFKC", value or "")
    value = value.upper().replace("Р В Р С“", "Р В РІР‚Сћ")
    value = re.sub(r"[^A-ZР В РЎвЂ™-Р В Р вЂЎ0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def compact_text(value: str) -> str:
    return normalize_text(value).replace(" ", "")


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ============================================================
# MAP DATABASE
# ============================================================

def load_database(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Р В РЎСљР В Р’Вµ Р В Р вЂ¦Р В Р’В°Р В РІвЂћвЂ“Р В РўвЂР В Р’ВµР В Р вЂ¦ Р РЋРІР‚С›Р В Р’В°Р В РІвЂћвЂ“Р В Р’В» Р В Р’В±Р В Р’В°Р В Р’В·Р РЋРІР‚в„– Р В РЎвЂќР В Р’В°Р РЋР вЂљР РЋРІР‚С™: {path}")

    with path.open("r", encoding="utf-8") as file:
        raw = json.load(file)

    if isinstance(raw, dict):
        maps = raw.get("maps", [])
    elif isinstance(raw, list):
        maps = raw
    else:
        raise ValueError("maps.json Р В РўвЂР В РЎвЂўР В Р’В»Р В Р’В¶Р В Р’ВµР В Р вЂ¦ Р РЋР С“Р В РЎвЂўР В РўвЂР В Р’ВµР РЋР вЂљР В Р’В¶Р В Р’В°Р РЋРІР‚С™Р РЋР Р‰ Р В РЎВР В Р’В°Р РЋР С“Р РЋР С“Р В РЎвЂР В Р вЂ  Р В РЎвЂќР В Р’В°Р РЋР вЂљР РЋРІР‚С™ Р В РЎвЂР В Р’В»Р В РЎвЂ Р В РЎвЂўР В Р’В±Р РЋР вЂ°Р В Р’ВµР В РЎвЂќР РЋРІР‚С™ Р РЋР С“ Р В РЎвЂ”Р В РЎвЂўР В Р’В»Р В Р’ВµР В РЎВ maps")

    result: list[dict[str, Any]] = []

    for item in maps:
        if not isinstance(item, dict):
            continue

        map_id = str(item.get("id", "")).strip()
        name = str(item.get("name", "")).strip()

        if not map_id or not name:
            continue

        aliases = item.get("aliases", [])
        if not isinstance(aliases, list):
            aliases = []

        all_names = [name] + [str(alias) for alias in aliases if alias]

        result.append({
            "id": map_id,
            "name": name,
            "category": str(item.get("category", "UNKNOWN")),
            "aliases": all_names,
        })

    if not result:
        raise ValueError("Р В РІР‚в„ў maps.json Р В Р вЂ¦Р В Р’Вµ Р В Р вЂ¦Р В Р’В°Р В РІвЂћвЂ“Р В РўвЂР В Р’ВµР В Р вЂ¦Р В РЎвЂў Р В Р вЂ¦Р В РЎвЂ Р В РЎвЂўР В РўвЂР В Р вЂ¦Р В РЎвЂўР В РІвЂћвЂ“ Р В РЎвЂќР В РЎвЂўР РЋР вЂљР РЋР вЂљР В Р’ВµР В РЎвЂќР РЋРІР‚С™Р В Р вЂ¦Р В РЎвЂўР В РІвЂћвЂ“ Р В РЎвЂќР В Р’В°Р РЋР вЂљР РЋРІР‚С™Р РЋРІР‚в„–")

    return result


def build_map_index(
    maps: list[dict[str, Any]]
) -> tuple[list[str], list[tuple[str, str, str]]]:
    choices: list[str] = []
    metadata: list[tuple[str, str, str]] = []

    for item in maps:
        for alias in item["aliases"]:
            normalized = normalize_text(alias)

            if not normalized:
                continue

            choices.append(normalized)
            metadata.append((
                item["id"],
                item["name"],
                item["category"],
            ))

    return choices, metadata


def match_map(
    text: str,
    choices: list[str],
    metadata: list[tuple[str, str, str]],
    threshold: int,
) -> dict[str, Any]:
    normalized = normalize_text(text)

    empty = {
        "status": "unknown",
        "map_id": None,
        "map_name": None,
        "category": None,
        "match_score": 0.0,
        "matched_alias": None,
    }

    if not normalized:
        return empty

    match = process.extractOne(
        normalized,
        choices,
        scorer=fuzz.WRatio,
    )

    if not match:
        return empty

    alias, score, index = match
    map_id, map_name, category = metadata[index]

    # Additional partial matching helps with OCR that misses
    # one or two characters in the map title.
    partial_score = fuzz.partial_ratio(normalized, alias)
    final_score = max(float(score), float(partial_score))

    if final_score < threshold:
        return {
            **empty,
            "match_score": round(final_score, 1),
            "matched_alias": alias,
        }

    return {
        "status": "matched",
        "map_id": map_id,
        "map_name": map_name,
        "category": category,
        "match_score": round(final_score, 1),
        "matched_alias": alias,
    }


# ============================================================
# SCREEN CAPTURE
# ============================================================

def capture_screen() -> np.ndarray:
    if mss is None:
        raise RuntimeError(
            "Р В РЎСљР В Р’Вµ Р РЋРЎвЂњР РЋР С“Р РЋРІР‚С™Р В Р’В°Р В Р вЂ¦Р В РЎвЂўР В Р вЂ Р В Р’В»Р В Р’ВµР В Р вЂ¦ mss. Р В РІР‚в„ўР РЋРІР‚в„–Р В РЎвЂ”Р В РЎвЂўР В Р’В»Р В Р вЂ¦Р В РЎвЂ: "
            "python -m pip install mss"
        )

    with mss.mss() as screen:
        monitor = screen.monitors[1]
        shot = screen.grab(monitor)

        image = np.array(shot)
        return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)


# ============================================================
# IMAGE PREPARATION AND OCR
# ============================================================

def prepare_variants(image: np.ndarray) -> list[np.ndarray]:
    if image is None or image.size == 0:
        return []

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    height, width = gray.shape[:2]
    scale = 1.6 if width < 1000 else 1.25

    gray = cv2.resize(
        gray,
        None,
        fx=scale,
        fy=scale,
        interpolation=cv2.INTER_CUBIC,
    )

    clahe = cv2.createCLAHE(
        clipLimit=2.0,
        tileGridSize=(8, 8),
    )
    enhanced = clahe.apply(gray)

    _, otsu = cv2.threshold(
        enhanced,
        0,
        255,
        cv2.THRESH_BINARY + cv2.THRESH_OTSU,
    )

    adaptive = cv2.adaptiveThreshold(
        enhanced,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )

    return [enhanced, otsu, adaptive]


def ocr_image(
    image: np.ndarray,
    lang: str,
    psm: int,
) -> tuple[str, float]:
    variants = prepare_variants(image)

    if not variants:
        return "", 0.0

    best_text = ""
    best_confidence = 0.0

    config = f"--oem 3 --psm {psm}"

    for variant in variants:
        try:
            data = pytesseract.image_to_data(
                variant,
                lang=lang,
                config=config,
                output_type=pytesseract.Output.DICT,
            )

            words: list[str] = []
            confidences: list[float] = []

            for index, word in enumerate(data.get("text", [])):
                word = str(word).strip()

                if not word:
                    continue

                words.append(word)

                confidence = safe_float(
                    data.get("conf", [])[index],
                    -1.0,
                )

                if confidence >= 0:
                    confidences.append(confidence)

            text = " ".join(words).strip()
            confidence = (
                sum(confidences) / len(confidences)
                if confidences else 0.0
            )

            if len(text) > len(best_text) or confidence > best_confidence:
                best_text = text
                best_confidence = confidence

        except pytesseract.TesseractError:
            continue

    return best_text, round(best_confidence, 1)


def crop_region(
    image: np.ndarray,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> np.ndarray:
    height, width = image.shape[:2]

    left = max(0, min(width, int(width * x1)))
    top = max(0, min(height, int(height * y1)))
    right = max(left + 1, min(width, int(width * x2)))
    bottom = max(top + 1, min(height, int(height * y2)))

    return image[top:bottom, left:right]


# ============================================================
# GAME STATE DETECTION
# ============================================================
class GameStateDetector:
    def __init__(self) -> None:
        self.last_candidate = "unknown"
        self.candidate_frames = 0
        self.confirmed_state = "unknown"

        self.last_countdown_seen = 0.0
        self.last_countdown_value = None
        self.countdown_completed = False

        self.last_map_id = None
        self.last_map_name = None
        self.last_map_category = None
        self.last_map_score = 0.0

    @staticmethod
    def contains_any(text: str, phrases: tuple[str, ...]) -> bool:
        normalized = normalize_text(text)
        compact = compact_text(text)

        for phrase in phrases:
            phrase_normalized = normalize_text(phrase)

            if not phrase_normalized:
                continue

            if phrase_normalized in normalized:
                return True

            if compact_text(phrase) in compact:
                return True

        return False
    def detect_countdown(self, text: str):
        normalized = normalize_text(text)

        patterns = (
            r"(?<!\d)3\s*[.:]?\s*2\s*[.:]?\s*1(?!\d)",
            r"(?<!\d)3\s+2\s+1(?!\d)",
            r"(?:STARTING IN|START IN)\s+([321])",
        )

        for pattern in patterns:
            match = re.search(pattern, normalized)

            if match:
                value = int(match.group(1)) if match.lastindex else 3
                self.last_countdown_seen = time.time()
                self.last_countdown_value = value
                self.countdown_completed = False
                return value

        return None

    def classify(
        self,
        full_text: str,
        center_text: str,
        bottom_text: str,
        queue_text: str,
        map_id: str | None,
    ):
        combined = " ".join((
            full_text,
            center_text,
            bottom_text,
            queue_text,
        ))

        # REWARDS
        if self.contains_any(combined, (
            "Р В РІР‚вЂќР В РЎвЂ™Р В РЎСљР В РЎвЂєР В РІР‚в„ўР В РЎвЂє",
            "Р В Р’ВР В РІР‚СљР В Р’В Р В РЎвЂ™Р В РЎС›Р В Р’В¬ Р В Р Р‹Р В РЎСљР В РЎвЂєР В РІР‚в„ўР В РЎвЂ™",
            "Р В РЎСџР В РЎвЂєР В РІР‚в„ўР В РЎС›Р В РЎвЂєР В Р’В Р В Р’ВР В РЎС›Р В Р’В¬",
            "PLAY AGAIN",
        )):
            return "rewards", {
                "reason": "replay_button_detected",
                "action": "press_enter",
            }

        # QUALIFIED
        if self.contains_any(combined, (
            "Р В Р в‚¬Р В Р’В Р В РЎвЂєР В РІР‚в„ўР В РІР‚СћР В РЎСљР В Р’В¬ Р В РЎСџР В Р’В Р В РЎвЂєР В РІвЂћСћР В РІР‚СњР В РІР‚СћР В РЎСљ",
            "Р В Р’В Р В РЎвЂ™Р В Р в‚¬Р В РЎСљР В РІР‚Сњ Р В РЎСџР В Р’В Р В РЎвЂєР В РІвЂћСћР В РІР‚СњР В РІР‚СћР В РЎСљ",
            "Р В РІР‚в„ўР В Р’В« Р В РЎСџР В Р’В Р В РЎвЂєР В Р РѓР В РІР‚С”Р В Р’В",
            "Р В РЎв„ўР В РІР‚в„ўР В РЎвЂ™Р В РІР‚С”Р В Р’ВР В Р’В¤Р В Р’ВР В Р’В¦Р В Р’ВР В Р’В Р В РЎвЂєР В РІР‚в„ўР В РЎвЂ™Р В РІР‚С”Р В Р’ВР В Р Р‹Р В Р’В¬",
            "QUALIFIED",
            "ROUND OVER",
        )):
            return "qualified", {
                "reason": "qualified_text_detected",
                "action": "wait_next_round",
            }

        # ELIMINATED
        if self.contains_any(combined, (
            "Р В РІР‚в„ўР В Р’В« Р В РІР‚в„ўР В Р’В«Р В РІР‚ВР В Р’В«Р В РІР‚С”Р В Р’В",
            "Р В РІР‚в„ўР В Р’В«Р В РІР‚ВР В Р’В«Р В РІР‚в„ўР В РЎвЂ™Р В РЎСљР В Р’ВР В РІР‚Сћ",
            "ELIMINATED",
            "YOU ARE OUT",
        )):
            return "eliminated", {
                "reason": "elimination_text_detected",
                "action": "wait_spectator_or_results",
            }

        # SPECTATOR
        if self.contains_any(combined, (
            "Р В РЎСџР В РЎвЂєР В РІР‚вЂњР В РЎвЂ™Р В РІР‚С”Р В РЎвЂєР В РІР‚в„ўР В РЎвЂ™Р В РЎС›Р В Р’В¬Р В Р Р‹Р В Р вЂЎ Р В РЎСљР В РЎвЂ™ Р В Р’ВР В РІР‚СљР В Р’В Р В РЎвЂєР В РЎв„ўР В РЎвЂ™",
            "REPORT PLAYER",
            "Р В РЎСљР В РЎвЂ™Р В РІР‚ВР В РІР‚С”Р В Р’В®Р В РІР‚СњР В РІР‚СћР В РЎСљР В Р’ВР В РІР‚Сћ",
            "Р В РЎСљР В РЎвЂ™Р В РІР‚ВР В РІР‚С”Р В Р’В®Р В РІР‚СњР В РЎвЂ™Р В РЎС›Р В РІР‚СћР В РІР‚С”Р В Р’В¬",
            "SPECTATING",
        )):
            return "spectator", {
                "reason": "spectator_ui_detected",
                "action": "wait_for_rewards",
            }

        # QUEUE
        queue_detected = self.contains_any(queue_text, (
            "Р В РЎвЂєР В РІР‚вЂњР В Р’ВР В РІР‚СњР В РЎвЂ™Р В РЎСљР В Р’ВР В РІР‚Сћ Р В Р’ВР В РІР‚СљР В Р’В Р В РЎвЂєР В РЎв„ўР В РЎвЂєР В РІР‚в„ў",
            "Р В Р’ВР В РІР‚СљР В Р’В Р В РЎвЂ™ Р В РЎСљР В РЎвЂ™Р В Р’В§Р В РЎСљР В РІР‚СћР В РЎС›Р В Р Р‹Р В Р вЂЎ",
            "WAITING FOR PLAYERS",
            "STARTING IN",
        ))

        player_counter_detected = bool(
            re.search(r"\b\d{1,2}\s*/\s*32\b", queue_text)
        )

        if queue_detected or player_counter_detected:
            self.countdown_completed = False
            self.last_countdown_seen = 0.0
            self.last_countdown_value = None

            return "queue", {
                "reason": "queue_detected",
                "action": "wait",
            }

        # COUNTDOWN
        countdown = self.detect_countdown(center_text)

        if countdown is not None:
            self.countdown_completed = False
            return "countdown", {
                "reason": "countdown_detected",
                "countdown": countdown,
                "action": "wait_for_start",
            }

        if (
            self.last_countdown_seen > 0
            and time.time() - self.last_countdown_seen
            > COUNTDOWN_MEMORY_SECONDS
        ):
            self.countdown_completed = True

        if (
            self.last_countdown_seen > 0
            and time.time() - self.last_countdown_seen
            <= COUNTDOWN_MEMORY_SECONDS
        ):
            return "countdown", {
                "reason": "countdown_recently_seen",
                "countdown": self.last_countdown_value,
                "action": "wait_for_start",
            }

        # COUNTDOWN
        countdown = self.detect_countdown(center_text)
                if (
            self.last_countdown_seen > 0
            and time.time() - self.last_countdown_seen
            > COUNTDOWN_MEMORY_SECONDS
        ):
            self.countdown_completed = True

        if countdown is not None:
            self.countdown_completed = False

            return "countdown", {
                "reason": "countdown_detected",
                "countdown": countdown,
                "action": "wait_for_zero",
            }

        if (
            self.last_countdown_seen > 0
            and time.time() - self.last_countdown_seen
            <= COUNTDOWN_MEMORY_SECONDS
        ):
            return "countdown", {
                "reason": "countdown_recently_seen",
                "countdown": self.last_countdown_value,
                "action": "wait_for_start",
            }

        # COUNTDOWN FINISHED
        if (
            map_id
            and self.last_countdown_seen > 0
            and time.time() - self.last_countdown_seen
            > COUNTDOWN_MEMORY_SECONDS
        ):
            self.countdown_completed = True

        if map_id and self.countdown_completed:
            return "active", {
                "reason": "countdown_completed",
                "action": "run_map_route",
            }

        # LOBBY
        if self.contains_any(combined, (
            "Р В РІР‚в„ўР В Р’В«Р В РІР‚ВР В РІР‚СћР В Р’В Р В Р’ВР В РЎС›Р В РІР‚Сћ Р В Р’В Р В РІР‚СћР В РІР‚вЂњР В Р’ВР В РЎС™",
            "Р В Р’ВР В РІР‚СљР В Р’В Р В РЎвЂ™Р В РЎС›Р В Р’В¬",
            "PLAY",
            "SHOW SELECTOR",
        )):
            return "lobby", {
                "reason": "lobby_text_detected",
                "action": "start_match",
            }

        return "unknown", {
            "reason": "insufficient_visual_evidence",
            "action": "none",
        }

    def stabilize(self, candidate: str) -> str:
        immediate = {
            "rewards",
            "qualified",
            "eliminated",
            "spectator",
            "countdown",
        }

        if candidate in immediate:
            self.last_candidate = candidate
            self.candidate_frames = STATE_CONFIRM_FRAMES
            self.confirmed_state = candidate
            return candidate

        if candidate == self.last_candidate:
            self.candidate_frames += 1
        else:
            self.last_candidate = candidate
            self.candidate_frames = 1

        if self.candidate_frames >= STATE_CONFIRM_FRAMES:
            self.confirmed_state = candidate

        return self.confirmed_state

# ============================================================
# FRAME ANALYSIS
# ============================================================

def analyze_frame(
    frame: np.ndarray,
    maps: list[dict[str, Any]],
    map_choices: list[str],
    map_metadata: list[tuple[str, str, str]],
    state_detector: GameStateDetector,
    lang: str,
    threshold: int,
) -> dict[str, Any]:
    height, width = frame.shape[:2]

    # Map title: upper-left area.
    map_region = crop_region(
        frame,
        0.00, 0.00,
        0.48, 0.22,
    )

    # Main status / countdown: central area.
    center_region = crop_region(
        frame,
        0.20, 0.20,
        0.80, 0.78,
    )

    # Bottom-right area: spectator and result buttons.
    bottom_region = crop_region(
        frame,
        0.62, 0.72,
        1.00, 1.00,
    )

    # Queue counter and waiting message.
    queue_region = crop_region(
        frame,
        0.36, 0.66,
        0.66, 0.98,
    )

    map_text, map_confidence = ocr_image(
        map_region,
        lang,
        PSM_MAP,
    )

    center_text, center_confidence = ocr_image(
        center_region,
        lang,
        PSM_STATUS,
    )

    bottom_text, bottom_confidence = ocr_image(
        bottom_region,
        lang,
        PSM_STATUS,
    )

    queue_text, queue_confidence = ocr_image(
        queue_region,
        lang,
        PSM_STATUS,
    )

    full_text = " ".join((
        center_text,
        bottom_text,
        queue_text,
    ))

    map_result = match_map(
        map_text,
        map_choices,
        map_metadata,
        threshold,
    )

    if map_result["status"] == "matched":
        state_detector.last_map_id = map_result["map_id"]
        state_detector.last_map_name = map_result["map_name"]
        state_detector.last_map_category = map_result["category"]
        state_detector.last_map_score = map_result["match_score"]

    # Keep the last confirmed map briefly if the title disappears
    # during the countdown or gameplay.
    effective_map_id = (
        map_result["map_id"]
        if map_result["status"] == "matched"
        else state_detector.last_map_id
    )

    candidate_state, state_details = state_detector.classify(
        full_text=full_text,
        center_text=center_text,
        bottom_text=bottom_text,
        queue_text=queue_text,
        map_id=effective_map_id,
    )

    confirmed_state = state_detector.stabilize(candidate_state)

    if map_result["status"] == "matched":
        output_map = map_result
    elif state_detector.last_map_id:
        output_map = {
            "status": "cached",
            "map_id": state_detector.last_map_id,
            "map_name": state_detector.last_map_name,
            "category": state_detector.last_map_category,
            "match_score": state_detector.last_map_score,
            "matched_alias": None,
        }
    else:
        output_map = map_result

    return {
        "status": confirmed_state,
        "state_candidate": candidate_state,
        "state_details": state_details,

        "map": output_map,
        "map_id": output_map.get("map_id"),
        "map_name": output_map.get("map_name"),
        "category": output_map.get("category"),
        "match_score": output_map.get("match_score", 0.0),

        "countdown": state_details.get("countdown"),

        "screen": {
            "width": width,
            "height": height,
        },

        "ocr": {
            "map_text": map_text,
            "map_confidence": map_confidence,
            "center_text": center_text,
            "center_confidence": center_confidence,
            "bottom_text": bottom_text,
            "bottom_confidence": bottom_confidence,
            "queue_text": queue_text,
            "queue_confidence": queue_confidence,
        },

        "updated_at": time.time(),
        "updated_at_iso": utc_timestamp(),
    }


# ============================================================
# STATE FILE
# ============================================================

def write_state_file(
    path: Path,
    state: dict[str, Any],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    temporary_path = path.with_suffix(path.suffix + ".tmp")

    with temporary_path.open("w", encoding="utf-8") as file:
        json.dump(
            state,
            file,
            ensure_ascii=False,
            indent=2,
        )

    temporary_path.replace(path)


# ============================================================
# LIVE MODE
# ============================================================

def run_live(args: argparse.Namespace) -> int:
    if mss is None:
        print(
            "ERROR: mss Р В Р вЂ¦Р В Р’Вµ Р РЋРЎвЂњР РЋР С“Р РЋРІР‚С™Р В Р’В°Р В Р вЂ¦Р В РЎвЂўР В Р вЂ Р В Р’В»Р В Р’ВµР В Р вЂ¦. "
            "Р В РІР‚в„ўР РЋРІР‚в„–Р В РЎвЂ”Р В РЎвЂўР В Р’В»Р В Р вЂ¦Р В РЎвЂ: python -m pip install mss",
            file=sys.stderr,
        )
        return 2

    maps = load_database(args.maps)
    map_choices, map_metadata = build_map_index(maps)

    print(f"[VISION] Р В РІР‚вЂќР В Р’В°Р В РЎвЂ“Р РЋР вЂљР РЋРЎвЂњР В Р’В¶Р В Р’ВµР В Р вЂ¦Р В РЎвЂў Р В РЎвЂќР В Р’В°Р РЋР вЂљР РЋРІР‚С™: {len(maps)}")
    print(f"[VISION] Р В Р вЂЎР В Р’В·Р РЋРІР‚в„–Р В РЎвЂќ OCR: {args.lang}")
    print(f"[VISION] Р В РЎСџР В РЎвЂўР РЋР вЂљР В РЎвЂўР В РЎвЂ“ Р РЋР вЂљР В Р’В°Р РЋР С“Р В РЎвЂ”Р В РЎвЂўР В Р’В·Р В Р вЂ¦Р В Р’В°Р В Р вЂ Р В Р’В°Р В Р вЂ¦Р В РЎвЂР РЋР РЏ: {args.threshold}")
    print(f"[VISION] Р В Р’В¤Р В Р’В°Р В РІвЂћвЂ“Р В Р’В» Р РЋР С“Р В РЎвЂўР РЋР С“Р РЋРІР‚С™Р В РЎвЂўР РЋР РЏР В Р вЂ¦Р В РЎвЂР РЋР РЏ: {args.state_file}")
    print("[VISION] Р В РЎС™Р В РЎвЂўР В Р вЂ¦Р В РЎвЂР РЋРІР‚С™Р В РЎвЂўР РЋР вЂљР В РЎвЂР В Р вЂ¦Р В РЎвЂ“ Р В Р’В·Р В Р’В°Р В РЎвЂ”Р РЋРЎвЂњР РЋРІР‚В°Р В Р’ВµР В Р вЂ¦. Ctrl+C Р В РўвЂР В Р’В»Р РЋР РЏ Р В РЎвЂўР РЋР С“Р РЋРІР‚С™Р В Р’В°Р В Р вЂ¦Р В РЎвЂўР В Р вЂ Р В РЎвЂќР В РЎвЂ.")

    detector = GameStateDetector()

    try:
        while True:
            started = time.time()

            frame = capture_screen()

            state = analyze_frame(
                frame=frame,
                maps=maps,
                map_choices=map_choices,
                map_metadata=map_metadata,
                state_detector=detector,
                lang=args.lang,
                threshold=args.threshold,
            )

            state["pid"] = None
            state["process"] = "FallGuysVisionAI"

            write_state_file(args.state_file, state)

            print(json.dumps(
                {
                    "status": state["status"],
                    "map_id": state["map_id"],
                    "map_name": state["map_name"],
                    "score": state["match_score"],
                    "countdown": state["countdown"],
                    "reason": state["state_details"]["reason"],
                },
                ensure_ascii=False,
            ), flush=True)

            elapsed = time.time() - started
            time.sleep(max(0.05, args.interval - elapsed))

    except KeyboardInterrupt:
        print("\n[VISION] Р В РЎС™Р В РЎвЂўР В Р вЂ¦Р В РЎвЂР РЋРІР‚С™Р В РЎвЂўР РЋР вЂљР В РЎвЂР В Р вЂ¦Р В РЎвЂ“ Р В РЎвЂўР РЋР С“Р РЋРІР‚С™Р В Р’В°Р В Р вЂ¦Р В РЎвЂўР В Р вЂ Р В Р’В»Р В Р’ВµР В Р вЂ¦.")
        return 0


# ============================================================
# IMAGE TEST MODE
# ============================================================

def run_image(args: argparse.Namespace) -> int:
    image_path = Path(args.image)

    if not image_path.exists():
        print(f"ERROR: Р В РЎвЂР В Р’В·Р В РЎвЂўР В Р’В±Р РЋР вЂљР В Р’В°Р В Р’В¶Р В Р’ВµР В Р вЂ¦Р В РЎвЂР В Р’Вµ Р В Р вЂ¦Р В Р’Вµ Р В Р вЂ¦Р В Р’В°Р В РІвЂћвЂ“Р В РўвЂР В Р’ВµР В Р вЂ¦Р В РЎвЂў: {image_path}")
        return 2

    frame = cv2.imread(str(image_path))

    if frame is None:
        print(f"ERROR: Р В Р вЂ¦Р В Р’Вµ Р РЋРЎвЂњР В РўвЂР В Р’В°Р В Р’В»Р В РЎвЂўР РЋР С“Р РЋР Р‰ Р В РЎвЂўР РЋРІР‚С™Р В РЎвЂќР РЋР вЂљР РЋРІР‚в„–Р РЋРІР‚С™Р РЋР Р‰ Р В РЎвЂР В Р’В·Р В РЎвЂўР В Р’В±Р РЋР вЂљР В Р’В°Р В Р’В¶Р В Р’ВµР В Р вЂ¦Р В РЎвЂР В Р’Вµ: {image_path}")
        return 2

    maps = load_database(args.maps)
    map_choices, map_metadata = build_map_index(maps)

    detector = GameStateDetector()

    state = analyze_frame(
        frame=frame,
        maps=maps,
        map_choices=map_choices,
        map_metadata=map_metadata,
        state_detector=detector,
        lang=args.lang,
        threshold=args.threshold,
    )

    print(json.dumps(
        state,
        ensure_ascii=False,
        indent=2,
    ))

    return 0


# ============================================================
# ARGUMENTS
# ============================================================

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fall Guys Vision AI map and match-state detector"
    )

    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--image",
        help="Р В РЎСџР РЋРЎвЂњР РЋРІР‚С™Р РЋР Р‰ Р В РЎвЂќ Р В РЎвЂР В Р’В·Р В РЎвЂўР В Р’В±Р РЋР вЂљР В Р’В°Р В Р’В¶Р В Р’ВµР В Р вЂ¦Р В РЎвЂР РЋР вЂ№ Р В РўвЂР В Р’В»Р РЋР РЏ Р В РЎвЂўР В РўвЂР В РЎвЂР В Р вЂ¦Р В РЎвЂўР РЋРІР‚РЋР В Р вЂ¦Р В РЎвЂўР В РЎвЂ“Р В РЎвЂў Р РЋРІР‚С™Р В Р’ВµР РЋР С“Р РЋРІР‚С™Р В Р’В°",
    )
    mode.add_argument(
        "--live",
        action="store_true",
        help="Р В РІР‚вЂќР В Р’В°Р В РЎвЂ”Р РЋРЎвЂњР РЋР С“Р РЋРІР‚С™Р В РЎвЂР РЋРІР‚С™Р РЋР Р‰ Р В РЎвЂ”Р В РЎвЂўР РЋР С“Р РЋРІР‚С™Р В РЎвЂўР РЋР РЏР В Р вЂ¦Р В Р вЂ¦Р В РЎвЂўР В Р’Вµ Р РЋР вЂљР В Р’В°Р РЋР С“Р В РЎвЂ”Р В РЎвЂўР В Р’В·Р В Р вЂ¦Р В Р’В°Р В Р вЂ Р В Р’В°Р В Р вЂ¦Р В РЎвЂР В Р’Вµ Р РЋР РЉР В РЎвЂќР РЋР вЂљР В Р’В°Р В Р вЂ¦Р В Р’В°",
    )

    parser.add_argument(
        "--maps",
        type=Path,
        default=MAPS_FILE,
        help="Р В РЎСџР РЋРЎвЂњР РЋРІР‚С™Р РЋР Р‰ Р В РЎвЂќ maps.json",
    )

    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help="Р В Р’В¤Р В Р’В°Р В РІвЂћвЂ“Р В Р’В» JSON Р В РўвЂР В Р’В»Р РЋР РЏ Р В РЎвЂ”Р В Р’ВµР РЋР вЂљР В Р’ВµР В РўвЂР В Р’В°Р РЋРІР‚РЋР В РЎвЂ Р РЋР С“Р В РЎвЂўР РЋР С“Р РЋРІР‚С™Р В РЎвЂўР РЋР РЏР В Р вЂ¦Р В РЎвЂР РЋР РЏ Р В Р вЂ  AHK",
    )

    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL,
        help="Р В Р’ВР В Р вЂ¦Р РЋРІР‚С™Р В Р’ВµР РЋР вЂљР В Р вЂ Р В Р’В°Р В Р’В» Р РЋР вЂљР В Р’В°Р РЋР С“Р В РЎвЂ”Р В РЎвЂўР В Р’В·Р В Р вЂ¦Р В Р’В°Р В Р вЂ Р В Р’В°Р В Р вЂ¦Р В РЎвЂР РЋР РЏ Р В Р вЂ  Р РЋР С“Р В Р’ВµР В РЎвЂќР РЋРЎвЂњР В Р вЂ¦Р В РўвЂР В Р’В°Р РЋРІР‚В¦",
    )

    parser.add_argument(
        "--lang",
        default=DEFAULT_LANG,
        help="Р В Р вЂЎР В Р’В·Р РЋРІР‚в„–Р В РЎвЂќР В РЎвЂ Tesseract, Р В Р вЂ¦Р В Р’В°Р В РЎвЂ”Р РЋР вЂљР В РЎвЂР В РЎВР В Р’ВµР РЋР вЂљ rus+eng",
    )

    parser.add_argument(
        "--tesseract",
        default=None,
        help="Р В РЎСџР В РЎвЂўР В Р’В»Р В Р вЂ¦Р РЋРІР‚в„–Р В РІвЂћвЂ“ Р В РЎвЂ”Р РЋРЎвЂњР РЋРІР‚С™Р РЋР Р‰ Р В РЎвЂќ tesseract.exe",
    )

    parser.add_argument(
        "--threshold",
        type=int,
        default=DEFAULT_THRESHOLD,
        help="Р В РЎС™Р В РЎвЂР В Р вЂ¦Р В РЎвЂР В РЎВР В Р’В°Р В Р’В»Р РЋР Р‰Р В Р вЂ¦Р РЋРІР‚в„–Р В РІвЂћвЂ“ score Р РЋР С“Р В РЎвЂўР В Р вЂ Р В РЎвЂ”Р В Р’В°Р В РўвЂР В Р’ВµР В Р вЂ¦Р В РЎвЂР РЋР РЏ Р В РЎвЂќР В Р’В°Р РЋР вЂљР РЋРІР‚С™Р РЋРІР‚в„–",
    )

    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.tesseract:
        pytesseract.pytesseract.tesseract_cmd = args.tesseract

    try:
        if args.live:
            return run_live(args)

        return run_image(args)

    except FileNotFoundError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    except json.JSONDecodeError as error:
        print(f"ERROR: Р В РЎвЂўР РЋРІвЂљВ¬Р В РЎвЂР В Р’В±Р В РЎвЂќР В Р’В° JSON: {error}", file=sys.stderr)
        return 2

    except pytesseract.TesseractNotFoundError:
        print(
            "ERROR: Tesseract Р В Р вЂ¦Р В Р’Вµ Р В Р вЂ¦Р В Р’В°Р В РІвЂћвЂ“Р В РўвЂР В Р’ВµР В Р вЂ¦. "
            "Р В Р в‚¬Р В РЎвЂќР В Р’В°Р В Р’В¶Р В РЎвЂ Р В РЎвЂ”Р РЋРЎвЂњР РЋРІР‚С™Р РЋР Р‰ Р РЋРІР‚РЋР В Р’ВµР РЋР вЂљР В Р’ВµР В Р’В· --tesseract.",
            file=sys.stderr,
        )
        return 2

    except Exception as error:
        print(
            f"ERROR: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
