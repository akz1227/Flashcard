"""Local Python + SQLite server and REST API for the Flashcards application."""

from __future__ import annotations

import argparse
import json
import secrets
import sqlite3
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import srs

ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_HTML = ROOT_DIR / "index (1).html"
DEFAULT_DB = ROOT_DIR / "flashcards.db"


class FlashcardStore:
    """Thread-safe SQLite repository for flashcard decks and SRS metadata."""

    def __init__(self, db_path: str | Path = DEFAULT_DB) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cards (
                    id TEXT PRIMARY KEY,
                    deck TEXT NOT NULL,
                    word TEXT NOT NULL DEFAULT '',
                    word2 TEXT NOT NULL DEFAULT '',
                    def TEXT NOT NULL,
                    due_at INTEGER NOT NULL DEFAULT 0,
                    interval REAL NOT NULL DEFAULT 0,
                    ease REAL NOT NULL DEFAULT 2.5,
                    reps INTEGER NOT NULL DEFAULT 0,
                    mastery INTEGER NOT NULL DEFAULT 0,
                    lapses INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_cards_deck ON cards(deck, created_at)"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> dict[str, Any]:
        return srs.normalize_card(
            {
                "id": row["id"],
                "deck": row["deck"],
                "word": row["word"],
                "word2": row["word2"],
                "def": row["def"],
                "dueAt": row["due_at"],
                "retryAt": row["due_at"],
                "interval": row["interval"],
                "ease": row["ease"],
                "reps": row["reps"],
                "mastery": row["mastery"],
                "lapses": row["lapses"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            },
            deck=row["deck"],
        )

    @staticmethod
    def _gen_id() -> str:
        return f"{int(time.time() * 1000):x}{secrets.token_hex(3)}"

    def list_cards(self, deck: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if deck and deck != "all":
                rows = self._conn.execute(
                    "SELECT * FROM cards WHERE deck = ? ORDER BY created_at ASC",
                    (deck,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM cards ORDER BY created_at ASC"
                ).fetchall()
            return [self._row_to_card(r) for r in rows]

    def get_card(self, card_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM cards WHERE id = ?", (card_id,)
            ).fetchone()
            return self._row_to_card(row) if row else None

    def create_card(self, payload: dict[str, Any]) -> dict[str, Any]:
        card = srs.normalize_card(payload)
        if not (card["word"] or card["word2"]) or not card["def"]:
            raise ValueError("Card must include front text and definition.")
        if not card["id"]:
            card["id"] = self._gen_id()
        now = srs.now_ms()
        card["createdAt"] = int(payload.get("createdAt") or now)
        card["updatedAt"] = now

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO cards (
                    id, deck, word, word2, def, due_at, interval, ease,
                    reps, mastery, lapses, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    card["id"],
                    card["deck"],
                    card["word"],
                    card["word2"],
                    card["def"],
                    card["dueAt"],
                    card["interval"],
                    card["ease"],
                    card["reps"],
                    card["mastery"],
                    card["lapses"],
                    card["createdAt"],
                    card["updatedAt"],
                ),
            )
            self._conn.commit()
        return card

    def update_card(self, card_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_card(card_id)
        if not existing:
            return None
        merged = {**existing, **payload, "id": card_id, "updatedAt": srs.now_ms()}
        card = srs.normalize_card(merged, deck=merged.get("deck") or existing["deck"])
        if not (card["word"] or card["word2"]) or not card["def"]:
            raise ValueError("Card must include front text and definition.")

        with self._lock:
            self._conn.execute(
                """
                UPDATE cards SET
                    deck = ?, word = ?, word2 = ?, def = ?,
                    due_at = ?, interval = ?, ease = ?, reps = ?,
                    mastery = ?, lapses = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    card["deck"],
                    card["word"],
                    card["word2"],
                    card["def"],
                    card["dueAt"],
                    card["interval"],
                    card["ease"],
                    card["reps"],
                    card["mastery"],
                    card["lapses"],
                    card["updatedAt"],
                    card_id,
                ),
            )
            self._conn.commit()
        return card

    def review_card(self, card_id: str, rating: str) -> dict[str, Any] | None:
        existing = self.get_card(card_id)
        if not existing:
            return None
        updated = srs.schedule_review(existing, rating)
        with self._lock:
            self._conn.execute(
                """
                UPDATE cards SET
                    due_at = ?, interval = ?, ease = ?, reps = ?,
                    mastery = ?, lapses = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    updated["dueAt"],
                    updated["interval"],
                    updated["ease"],
                    updated["reps"],
                    updated["mastery"],
                    updated["lapses"],
                    updated["updatedAt"],
                    card_id,
                ),
            )
            self._conn.commit()
        return updated

    def delete_card(self, card_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM cards WHERE id = ?", (card_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def import_cards(
        self, items: list[dict[str, Any]], default_deck: str = "vocab"
    ) -> list[dict[str, Any]]:
        existing = self.list_cards()
        seen_signatures = {
            (c["deck"], c["word"].lower(), c["word2"].lower(), c["def"].lower())
            for c in existing
        }
        seen_ids = {c["id"] for c in existing}
        inserted: list[dict[str, Any]] = []

        for raw in items:
            norm = srs.normalize_card(raw, deck=raw.get("deck") or default_deck)
            if not (norm["word"] or norm["word2"]) or not norm["def"]:
                continue
            sig = (
                norm["deck"],
                norm["word"].lower(),
                norm["word2"].lower(),
                norm["def"].lower(),
            )
            if sig in seen_signatures:
                continue
            if not norm["id"] or norm["id"] in seen_ids:
                norm["id"] = self._gen_id()
            seen_signatures.add(sig)
            seen_ids.add(norm["id"])
            created = self.create_card(norm)
            inserted.append(created)
        return inserted


def make_handler(store: FlashcardStore, html_path: Path) -> type[BaseHTTPRequestHandler]:
    """Build a request handler class bound to a store and HTML entrypoint."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "FlashcardsPython/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep server stdout clean during test runs unless debugging
            pass

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_text(
            self,
            status: int,
            text: str,
            content_type: str = "text/plain; charset=utf-8",
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object.")
            return data

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path in ("/", "/index.html", "/index%20(1).html"):
                if not html_path.exists():
                    self._send_text(HTTPStatus.NOT_FOUND, "HTML file not found.")
                    return
                self._send_text(
                    HTTPStatus.OK,
                    html_path.read_text(encoding="utf-8"),
                    "text/html; charset=utf-8",
                )
                return

            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "engine": "python-sqlite", "version": "1.0"},
                )
                return

            if path == "/api/cards":
                deck = qs.get("deck", ["all"])[0]
                cards = store.list_cards(deck)
                self._send_json(
                    HTTPStatus.OK,
                    {"cards": cards, "stats": srs.compute_stats(cards)},
                )
                return

            if path == "/api/stats":
                vocab = store.list_cards("vocab")
                grammar = store.list_cards("grammar")
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "vocab": srs.compute_stats(vocab),
                        "grammar": srs.compute_stats(grammar),
                        "all": srs.compute_stats(vocab + grammar),
                    },
                )
                return

            if path == "/api/export":
                deck = qs.get("deck", ["all"])[0]
                fmt = qs.get("format", ["json"])[0].lower()
                cards = store.list_cards(deck)
                if fmt == "csv":
                    csv_data = srs.export_cards_csv(cards)
                    self._send_text(
                        HTTPStatus.OK,
                        csv_data,
                        "text/csv; charset=utf-8",
                        {
                            "Content-Disposition": f'attachment; filename="flashcards-{deck}.csv"'
                        },
                    )
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {"exportedAt": srs.now_ms(), "deck": deck, "cards": cards},
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if path == "/api/cards":
                try:
                    card = store.create_card(body)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                stats = srs.compute_stats(store.list_cards(card["deck"]))
                self._send_json(HTTPStatus.CREATED, {"card": card, "stats": stats})
                return

            if path.startswith("/api/cards/") and path.endswith("/review"):
                card_id = path[len("/api/cards/") : -len("/review")].strip("/")
                rating = str(body.get("rating") or "").lower()
                try:
                    updated = store.review_card(card_id, rating)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                if not updated:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Card not found."})
                    return
                stats = srs.compute_stats(store.list_cards(updated["deck"]))
                self._send_json(HTTPStatus.OK, {"card": updated, "stats": stats})
                return

            if path == "/api/import":
                default_deck = str(body.get("deck") or "vocab")
                try:
                    if isinstance(body.get("cards"), list):
                        items = body["cards"]
                    else:
                        items = srs.parse_import_payload(
                            str(body.get("content") or ""), default_deck=default_deck
                        )
                    inserted = store.import_cards(items, default_deck=default_deck)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {"imported": len(inserted), "cards": inserted},
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if not path.startswith("/api/cards/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
                return
            card_id = path[len("/api/cards/") :].strip("/")
            try:
                body = self._read_json_body()
                updated = store.update_card(card_id, body)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if not updated:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Card not found."})
                return
            stats = srs.compute_stats(store.list_cards(updated["deck"]))
            self._send_json(HTTPStatus.OK, {"card": updated, "stats": stats})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if not path.startswith("/api/cards/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
                return
            card_id = path[len("/api/cards/") :].strip("/")
            existing = store.get_card(card_id)
            if not existing or not store.delete_card(card_id):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Card not found."})
                return
            stats = srs.compute_stats(store.list_cards(existing["deck"]))
            self._send_json(HTTPStatus.OK, {"deleted": card_id, "stats": stats})

    return Handler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    db_path: str | Path = DEFAULT_DB,
    html_path: str | Path = DEFAULT_HTML,
) -> tuple[ThreadingHTTPServer, FlashcardStore]:
    """Instantiate the HTTP server and SQLite store."""
    store = FlashcardStore(db_path)
    handler = make_handler(store, Path(html_path))
    server = ThreadingHTTPServer((host, port), handler)
    return server, store


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Flashcards Python server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Bind port (default: 8080)")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="Path to SQLite database")
    args = parser.parse_args()

    server, store = create_server(host=args.host, port=args.port, db_path=args.db)
    print(f"Flashcards server running at http://{args.host}:{args.port} (DB: {args.db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()
        store.close()


if __name__ == "__main__":
    main()
