# nyt-games-tracker

Track your personal NYT Games solve history — Mini, Midi, Daily crossword,
Wordle, Connections, and Strands — as plain CSV files, kept up to date
automatically via a scheduled GitHub Action.

No official NYT stats API gives you this level of detail (hint usage,
autocheck, exact solve time down to the second, revealed/checked cell
counts). This scrapes it from the same undocumented endpoints the NYT Games
web app itself uses.

## What you get

- `data/mini_scores.csv`, `data/midi_scores.csv`, `data/daily_scores.csv` —
  one row per solve: date, puzzle id, constructor, title, solve time,
  percent filled, solved/not, hint usage (revealed/checked/autocheck cell
  counts), and a derived `hint_type` (`clean` / `autocheck` / `checked` /
  `revealed`).
- `data/nyt_games.csv` — one row per date: whether you finished Wordle,
  Connections, and Strands that day (binary; these games don't expose a
  solve-time stat).

## Setup

1. **Fork this repo.**
2. **Get your NYT-S cookie:**
   - Open [nytimes.com/crosswords/game/mini](https://www.nytimes.com/crosswords/game/mini)
     in your browser while logged in.
   - Open DevTools (F12) → Application/Storage → Cookies → `https://www.nytimes.com`.
   - Copy the value of the cookie named `NYT-S`.
3. **Add it as a repo secret:** Settings → Secrets and variables → Actions →
   New repository secret → name it `NYT_S_COOKIE`.
4. **Enable Actions** on your fork (Actions tab → "I understand my workflows,
   go ahead and enable them").

That's it — the `NYT games` workflow runs 6×/day and commits any new solves
back to `data/`. You can also trigger it manually from the Actions tab.

### Running locally

```bash
pip install -r requirements.txt
cp .env.example .env   # then fill in NYT_S_COOKIE

python scripts/fetch_nyt_crosswords.py --type mini  --start 2025-01-01
python scripts/fetch_nyt_crosswords.py --type midi  --start 2025-01-01
python scripts/fetch_nyt_crosswords.py --type daily --start 2025-01-01
python scripts/fetch_nyt_games.py --start 2025-01-01
```

Both scripts are resumable — re-running only fetches puzzles not already in
the CSV, so daily runs are cheap.

## Notes on reliability

NYT has changed the backend that stores solve state at least once (in July
2026, Mini/Daily/Midi solve stats moved off `/v6/game/{id}.json` onto a
newer games-state service). The frustrating part: the old endpoint doesn't
error when this happens — it returns `200` with an empty body, identical in
shape to "you haven't played this puzzle." There's no way to tell "NYT moved
the API" apart from "you didn't solve it" from a single response.

To catch this class of failure instead of silently losing weeks of data:
`fetch_nyt_crosswords.py` warns loudly (and fails the Action, gated to a
once-daily email so it doesn't spam) if a run comes back with zero new
solves despite 10+ days of established history. It's a heuristic, not proof
— but a false alarm costs you one email, while silent data loss costs you
your history.

This same heuristic is deliberately **not** applied to Wordle/Connections/
Strands: those games don't have anywhere near a 100%-completion habit for
most people, so "finished nothing this week" is normal, not suspicious.

## Disclaimer

This project uses undocumented NYT REST APIs (the same ones the official
NYT Games web app calls) and is not affiliated with or endorsed by The New
York Times Company. These endpoints can change or break without notice —
this project has no ability to prevent that, only to detect it sooner.
Use at your own risk, and don't hammer NYT's servers (the scripts already
rate-limit themselves; please keep it that way in any fork).

## License

MIT — see [LICENSE](LICENSE).
