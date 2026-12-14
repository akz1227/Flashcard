# Flashcards — Spaced Repetition Studio

A modern flashcard web application combining a self-contained frontend ([index (1).html](file:///C:/Users/iwant/Documents/Antigravity/index%20%281%29.html)) with an optional zero-dependency Python + SQLite backend ([app.py](file:///C:/Users/iwant/Documents/Antigravity/app.py), [srs.py](file:///C:/Users/iwant/Documents/Antigravity/srs.py)).

## Design Inspiration (GitHub UI/UX References)
- **[`h16nning/skola`](https://github.com/h16nning/skola)**: Tactile index-card aesthetics, Light/Dark/System themes, and clean spaced-repetition rating buttons (`Again`, `Hard`, `Good`, `Easy`) displaying computed intervals.
- **[`sim-ps/Flashcard-App`](https://github.com/sim-ps/Flashcard-App)**: Mastery stats summary strip (`Total`, `Mastered`, `Learning`, `Due Now`), status filters (`All`, `Due`, `Mastered`), per-card mastery indicators, and "Hide mastered" study toggle.
- **[`byigitt/flashy`](https://github.com/byigitt/flashy)**: Crisp surface hierarchy, Lucide-style SVG icons, and toast notifications with Undo on deletion.

## Running the App

### Option 1: Python + SQLite Server (Recommended)
Uses Python 3 standard library (`http.server`, `sqlite3`, `csv`, `json`) — no `pip install` required:

```bash
python app.py
```

Then open `http://127.0.0.1:8080` in your browser. Any existing `localStorage` cards are automatically migrated into `flashcards.db` on first load when the database is empty.

### Option 2: Standalone HTML File
Open `index (1).html` directly in any browser — it falls back seamlessly to `localStorage` (`fc.cards`, `fc.grammar`, `fc.mode`, `fc.theme`).

## Running Tests

```bash
python -m unittest discover -s tests -v
```
