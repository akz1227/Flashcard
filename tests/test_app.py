"""Unit and HTTP integration tests for the Flashcards Python backend."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import app
import srs


class SrsTests(unittest.TestCase):
    def test_normalize_legacy_card(self) -> None:
        c = srs.normalize_card({"id": "abc", "word": "go", "word2": "went", "def": "past", "retryAt": 12345}, deck="grammar")
        self.assertEqual(c["deck"], "grammar")
        self.assertEqual(c["dueAt"], 12345)
        self.assertEqual(c["retryAt"], 12345)
        self.assertEqual(c["ease"], 2.5)
        self.assertEqual(c["mastery"], 0)

    def test_schedule_progression_and_again(self) -> None:
        base = srs.normalize_card({"id": "1", "word": "lucid", "def": "clear"})
        c1 = srs.schedule_review(base, "good", current_ms=1_000_000)
        self.assertEqual(c1["reps"], 1)
        self.assertEqual(c1["interval"], 1.0)
        self.assertEqual(c1["mastery"], 1)

        c2 = srs.schedule_review(c1, "good", current_ms=2_000_000)
        self.assertEqual(c2["reps"], 2)
        self.assertEqual(c2["interval"], 3.0)
        self.assertEqual(c2["mastery"], 2)

        c3 = srs.schedule_review(c2, "easy", current_ms=3_000_000)
        self.assertEqual(c3["reps"], 3)
        self.assertGreater(c3["interval"], 6.0)
        self.assertEqual(c3["mastery"], 4)

        reset = srs.schedule_review(c3, "again", current_ms=4_000_000)
        self.assertEqual(reset["reps"], 0)
        self.assertEqual(reset["lapses"], 1)
        self.assertEqual(reset["dueAt"], 4_000_000 + srs.RETRY_AGAIN_MS)

    def test_import_export_csv_and_json(self) -> None:
        csv_text = "word,def\nephemeral,short-lived\npragmatic,practical\n"
        parsed = srs.parse_import_payload(csv_text, default_deck="vocab")
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["word"], "ephemeral")

        tsv_grammar = "go\twent\tpast tense\nbuy\tbought\tpast tense\n"
        g_parsed = srs.parse_import_payload(tsv_grammar, default_deck="grammar")
        self.assertEqual(len(g_parsed), 2)
        self.assertEqual(g_parsed[0]["word2"], "went")

        csv_out = srs.export_cards_csv(parsed)
        self.assertIn("vocab,ephemeral,,short-lived", csv_out)
        roundtrip = srs.parse_import_payload(csv_out)
        self.assertEqual(len(roundtrip), 2)
        self.assertEqual(roundtrip[1]["word"], "pragmatic")


class ServerApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        self.server, self.store = app.create_server(
            host="127.0.0.1",
            port=0,
            db_path=self.db_path,
            html_path=ROOT_DIR / "index (1).html",
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.store.close()
        self.tmp.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict | None = None) -> tuple[int, str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8")
        except HTTPError as err:
            try:
                return err.code, err.read().decode("utf-8")
            finally:
                err.close()

    def test_html_and_health(self) -> None:
        status, html = self._req("/")
        self.assertEqual(status, 200)
        self.assertIn("<title>Flashcards", html)

        status, raw = self._req("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["engine"], "python-sqlite")

    def test_crud_review_import_export(self) -> None:
        # Create
        status, raw = self._req(
            "/api/cards",
            method="POST",
            body={"deck": "vocab", "word": "candid", "def": "truthful and straightforward"},
        )
        self.assertEqual(status, 201)
        card = json.loads(raw)["card"]
        cid = card["id"]

        # Update
        status, raw = self._req(
            f"/api/cards/{cid}",
            method="PUT",
            body={"def": "honest and direct"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["card"]["def"], "honest and direct")

        # Review
        status, raw = self._req(f"/api/cards/{cid}/review", method="POST", body={"rating": "good"})
        self.assertEqual(status, 200)
        reviewed = json.loads(raw)["card"]
        self.assertEqual(reviewed["reps"], 1)
        self.assertEqual(reviewed["mastery"], 1)

        # Invalid rating -> 400
        status, _ = self._req(f"/api/cards/{cid}/review", method="POST", body={"rating": "bad_value"})
        self.assertEqual(status, 400)

        # Import + dedup
        status, raw = self._req(
            "/api/import",
            method="POST",
            body={"deck": "vocab", "content": "candid,honest and direct\nserene,calm and peaceful"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["imported"], 1)

        # Stats
        status, raw = self._req("/api/stats")
        self.assertEqual(status, 200)
        stats = json.loads(raw)
        self.assertEqual(stats["vocab"]["total"], 2)

        # Export CSV
        status, csv_text = self._req("/api/export?deck=vocab&format=csv")
        self.assertEqual(status, 200)
        self.assertIn("serene", csv_text)

        # Delete
        status, _ = self._req(f"/api/cards/{cid}", method="DELETE")
        self.assertEqual(status, 200)
        status, _ = self._req(f"/api/cards/{cid}", method="DELETE")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
