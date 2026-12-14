"""Spaced-repetition (SM-2) scheduling and deck import/export utilities."""

from __future__ import annotations

import csv
import io
import json
import time
from typing import Any

RATINGS = ("again", "hard", "good", "easy")
RETRY_AGAIN_MS = 5 * 60 * 1000
DAY_MS = 24 * 60 * 60 * 1000


def now_ms() -> int:
    """Return current UTC epoch time in milliseconds."""
    return int(time.time() * 1000)


def normalize_card(raw: dict[str, Any], deck: str | None = None) -> dict[str, Any]:
    """Normalize a raw card dictionary into the canonical schema."""
    due_raw = raw.get("dueAt")
    if due_raw is None:
        due_raw = raw.get("retryAt", 0)
    try:
        due_at = max(0, int(due_raw or 0))
    except (TypeError, ValueError):
        due_at = 0

    try:
        ease = float(raw.get("ease", 2.5) or 2.5)
    except (TypeError, ValueError):
        ease = 2.5
    ease = max(1.3, min(3.5, round(ease, 2)))

    try:
        interval = max(0.0, float(raw.get("interval", 0) or 0))
    except (TypeError, ValueError):
        interval = 0.0

    try:
        reps = max(0, int(raw.get("reps", 0) or 0))
    except (TypeError, ValueError):
        reps = 0

    try:
        mastery = max(0, min(5, int(raw.get("mastery", 0) or 0)))
    except (TypeError, ValueError):
        mastery = 0

    try:
        lapses = max(0, int(raw.get("lapses", 0) or 0))
    except (TypeError, ValueError):
        lapses = 0

    card_deck = str(deck or raw.get("deck") or "vocab").strip() or "vocab"
    created_at = int(raw.get("createdAt") or now_ms())
    updated_at = int(raw.get("updatedAt") or created_at)

    return {
        "id": str(raw.get("id") or ""),
        "deck": card_deck,
        "word": str(raw.get("word") or "").strip(),
        "word2": str(raw.get("word2") or "").strip(),
        "def": str(raw.get("def") or "").strip(),
        "retryAt": due_at,
        "dueAt": due_at,
        "interval": round(interval, 2),
        "ease": ease,
        "reps": reps,
        "mastery": mastery,
        "lapses": lapses,
        "createdAt": created_at,
        "updatedAt": updated_at,
    }


def preview_intervals(card: dict[str, Any]) -> dict[str, str]:
    """Return human-readable next interval labels for each rating button."""
    c = normalize_card(card)
    out: dict[str, str] = {}
    for rating in RATINGS:
        nxt = schedule_review(c, rating, current_ms=0)
        delta = nxt["dueAt"]
        if delta <= 0:
            out[rating] = "Now"
        elif delta < 60 * 60 * 1000:
            mins = max(1, round(delta / (60 * 1000)))
            out[rating] = f"{mins}m"
        elif delta < DAY_MS:
            hrs = max(1, round(delta / (60 * 60 * 1000)))
            out[rating] = f"{hrs}h"
        else:
            days = max(1, round(delta / DAY_MS))
            out[rating] = f"{days}d"
    return out


def schedule_review(
    card: dict[str, Any], rating: str, current_ms: int | None = None
) -> dict[str, Any]:
    """Compute the next SM-2 scheduling state for a card given a rating."""
    if rating not in RATINGS:
        raise ValueError(f"Invalid rating '{rating}'. Expected one of {RATINGS}.")

    ts = now_ms() if current_ms is None else int(current_ms)
    c = normalize_card(card)
    ease = c["ease"]
    interval = c["interval"]
    reps = c["reps"]
    mastery = c["mastery"]
    lapses = c["lapses"]

    if rating == "again":
        reps = 0
        interval = 0.0
        ease = max(1.3, round(ease - 0.2, 2))
        mastery = max(0, mastery - 1)
        lapses += 1
        due_at = ts + RETRY_AGAIN_MS
    elif rating == "hard":
        if reps == 0:
            interval = 0.5  # 12 hours
        else:
            interval = max(1.0, round(interval * 1.2, 2))
        reps += 1
        ease = max(1.3, round(ease - 0.12, 2))
        mastery = min(5, mastery + 1 if mastery < 2 else mastery)
        due_at = ts + int(interval * DAY_MS)
    elif rating == "good":
        if reps == 0:
            interval = 1.0
        elif reps == 1:
            interval = 3.0
        else:
            interval = round(interval * ease, 2)
        reps += 1
        mastery = min(5, mastery + 1)
        due_at = ts + int(interval * DAY_MS)
    else:  # easy
        if reps == 0:
            interval = 3.0
        elif reps == 1:
            interval = 6.0
        else:
            interval = round(interval * ease * 1.3, 2)
        reps += 1
        ease = min(3.5, round(ease + 0.15, 2))
        mastery = min(5, mastery + 2 if mastery < 4 else 5)
        due_at = ts + int(interval * DAY_MS)

    c.update(
        {
            "ease": ease,
            "interval": interval,
            "reps": reps,
            "mastery": mastery,
            "lapses": lapses,
            "dueAt": due_at,
            "retryAt": due_at,
            "updatedAt": ts,
        }
    )
    return c


def compute_stats(cards: list[dict[str, Any]], current_ms: int | None = None) -> dict[str, int]:
    """Compute deck summary statistics for UI display."""
    ts = now_ms() if current_ms is None else int(current_ms)
    total = len(cards)
    mastered = 0
    learning = 0
    new_count = 0
    due = 0

    for raw in cards:
        c = normalize_card(raw)
        if c["mastery"] >= 4:
            mastered += 1
        elif c["reps"] > 0 or c["lapses"] > 0:
            learning += 1
        else:
            new_count += 1

        if c["dueAt"] <= ts:
            due += 1

    return {
        "total": total,
        "mastered": mastered,
        "learning": learning,
        "new": new_count,
        "due": due,
    }


def export_cards_csv(cards: list[dict[str, Any]]) -> str:
    """Serialize cards into CSV format."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["deck", "word", "word2", "def", "mastery", "reps", "interval", "ease", "dueAt"])
    for raw in cards:
        c = normalize_card(raw)
        writer.writerow(
            [
                c["deck"],
                c["word"],
                c["word2"],
                c["def"],
                c["mastery"],
                c["reps"],
                c["interval"],
                c["ease"],
                c["dueAt"],
            ]
        )
    return buf.getvalue()


def parse_import_payload(text: str, default_deck: str = "vocab") -> list[dict[str, Any]]:
    """Parse JSON or CSV/TSV flashcard text into normalized card dictionaries."""
    stripped = text.strip()
    if not stripped:
        return []

    if stripped.startswith("[") or stripped.startswith("{"):
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            if "cards" in parsed and isinstance(parsed["cards"], list):
                items = parsed["cards"]
            else:
                items = [parsed]
        elif isinstance(parsed, list):
            items = parsed
        else:
            raise ValueError("JSON import must be an array or object containing 'cards'.")

        results: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            norm = normalize_card(item, deck=item.get("deck") or default_deck)
            if (norm["word"] or norm["word2"]) and norm["def"]:
                results.append(norm)
        return results

    delimiter = "\t" if "\t" in stripped.splitlines()[0] and "," not in stripped.splitlines()[0] else ","
    reader = csv.reader(io.StringIO(stripped), delimiter=delimiter)
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        return []

    header_candidates = [h.strip().lower() for h in rows[0]]
    has_header = any(h in header_candidates for h in ("word", "front", "def", "definition", "back", "before"))

    results = []
    if has_header:
        col_map = {h: idx for idx, h in enumerate(header_candidates)}
        for row in rows[1:]:
            def col(names: tuple[str, ...]) -> str:
                for n in names:
                    if n in col_map and col_map[n] < len(row):
                        return row[col_map[n]].strip()
                return ""

            word = col(("word", "front", "before"))
            word2 = col(("word2", "front2", "after"))
            defn = col(("def", "definition", "back", "explanation", "meaning"))
            deck = col(("deck",)) or default_deck
            if (word or word2) and defn:
                results.append(
                    normalize_card(
                        {
                            "deck": deck,
                            "word": word,
                            "word2": word2,
                            "def": defn,
                            "mastery": col(("mastery",)) or 0,
                            "reps": col(("reps",)) or 0,
                            "interval": col(("interval",)) or 0,
                            "ease": col(("ease",)) or 2.5,
                            "dueAt": col(("dueat", "retryat")) or 0,
                        },
                        deck=deck,
                    )
                )
    else:
        for row in rows:
            if len(row) == 2:
                word, defn = row[0].strip(), row[1].strip()
                word2 = ""
            elif len(row) >= 3:
                word, word2, defn = row[0].strip(), row[1].strip(), row[2].strip()
            else:
                continue
            if (word or word2) and defn:
                results.append(normalize_card({"deck": default_deck, "word": word, "word2": word2, "def": defn}, deck=default_deck))
    return results
