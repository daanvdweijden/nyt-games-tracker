#!/usr/bin/env python3
"""
NYT non-crossword games — daily finished/not-finished tracker
-------------------------------------------------------------
Records whether you finished Wordle / Connections / Strands each day. (The
crosswords — Mini / Midi — already have full history via fetch_nyt_crosswords.py;
Spelling Bee has no binary "finished" so it's omitted.)

Per game per date it does: puzzle endpoint -> id -> state lookup -> done?
  * Wordle       status == "WIN"
  * Connections  puzzleWon == true
  * Strands      isSolved == true

Output: data/nyt_games.csv  (date, wordle, connections, strands -> True/False)
Resumable: a date+game already True is never re-checked; only the recent
window is (re)scanned each run, so daily runs are cheap and late solves still
get picked up. Use --start to backfill further.

Usage:
    python scripts/fetch_nyt_games.py                 # rolling 14-day window
    python scripts/fetch_nyt_games.py --start 2026-01-01   # deeper backfill
"""

import argparse
import csv
import os
import sys
import time
from datetime import datetime, timedelta

try:
    import requests
except ImportError:
    print("Missing dependency: run  pip install requests")
    sys.exit(1)

ROOT     = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
except ImportError:
    pass

SVC = "https://www.nytimes.com/svc"
RATE_DELAY = 0.2

GAMES = {
    "wordle":      {"svc": "wordle/v2",      "state": "wordleV2",
                    "done": lambda gd: gd.get("status") in ("WIN", "FAIL")},
    "connections": {"svc": "connections/v2", "state": "connections",
                    "done": lambda gd: bool(gd.get("puzzleComplete") or gd.get("puzzleWon"))},
    "strands":     {"svc": "strands/v2",     "state": "strands",
                    "done": lambda gd: bool(gd.get("isSolved"))},
}
FIELDNAMES = ["date"] + list(GAMES)


def get(session, url, cookie):
    for attempt in range(3):
        try:
            return session.get(url, headers={"Cookie": f"NYT-S={cookie}",
                                             "Accept": "application/json",
                                             "User-Agent": "Mozilla/5.0"}, timeout=30)
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(1.0 * (attempt + 1))


def puzzle_id(session, cookie, svc, date):
    resp = get(session, f"{SVC}/{svc}/{date}.json", cookie)
    if resp.status_code == 401:
        print("\nError: NYT-S cookie invalid or expired.")
        sys.exit(1)
    if resp.status_code in (403, 404):
        return None
    try:
        resp.raise_for_status()
        return resp.json().get("id")
    except (requests.RequestException, ValueError):
        return None


def finished(session, cookie, state_key, pid, done_fn):
    resp = get(session, f"{SVC}/games/state/{state_key}/latests?puzzle_ids={pid}", cookie)
    try:
        resp.raise_for_status()
        states = resp.json().get("states", []) or []
    except (requests.RequestException, ValueError):
        return False
    if not states:
        return False
    return bool(done_fn(states[0].get("game_data", {}) or {}))


def load_existing(path):
    rows = {}
    try:
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                rows[r["date"]] = {g: r.get(g) == "True" for g in GAMES}
    except FileNotFoundError:
        pass
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cookie", default=os.getenv("NYT_S_COOKIE"))
    parser.add_argument("--start", default=None,
                        help="Earliest date (YYYY-MM-DD); default 14 days ago")
    parser.add_argument("--end", default=datetime.today().strftime("%Y-%m-%d"))
    parser.add_argument("--output", default=os.path.join(DATA_DIR, "nyt_games.csv"))
    args = parser.parse_args()

    if not args.cookie:
        print("Error: no NYT-S cookie (set NYT_S_COOKIE in .env or pass --cookie).")
        sys.exit(1)

    start = datetime.strptime(
        args.start or (datetime.today() - timedelta(days=14)).strftime("%Y-%m-%d"),
        "%Y-%m-%d")
    end = datetime.strptime(args.end, "%Y-%m-%d")

    rows = load_existing(args.output)
    session = requests.Session()
    checks = 0

    d = start
    while d <= end:
        date = d.strftime("%Y-%m-%d")
        d += timedelta(days=1)
        row = rows.get(date, {g: False for g in GAMES})
        for game, cfg in GAMES.items():
            if row.get(game):           # already finished -> never re-check
                continue
            pid = puzzle_id(session, args.cookie, cfg["svc"], date)
            time.sleep(RATE_DELAY)
            if pid is None:
                continue
            row[game] = finished(session, args.cookie, cfg["state"], pid, cfg["done"])
            checks += 1
            time.sleep(RATE_DELAY)
        rows[date] = row
        done_today = [g for g in GAMES if row.get(g)]
        sys.stdout.write(f"\r  {date}  {', '.join(done_today) or '-'}            ")
        sys.stdout.flush()

    with open(args.output, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        for date in sorted(rows):
            writer.writerow({"date": date, **{g: rows[date].get(g, False) for g in GAMES}})

    total = {g: sum(1 for r in rows.values() if r.get(g)) for g in GAMES}
    print(f"\n\nDone — {len(rows)} dates in {args.output} ({checks} live checks).")
    print("  finished totals: " + ", ".join(f"{g}={total[g]}" for g in GAMES))


if __name__ == "__main__":
    main()
