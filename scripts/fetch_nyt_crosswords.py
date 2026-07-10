#!/usr/bin/env python3
"""
NYT Crossword score fetcher
----------------------------
Fetches your personal solve times for the NYT Mini, Daily, or Midi crossword
and saves them to a CSV file with full hint/assist granularity.

Puzzle types:
  mini   — 5x5 daily Mini (default)
  daily  — full daily crossword
  midi   — Midi crossword (launched 2026-02-25)

mini/daily and midi list their puzzles differently, but all three now read
solve stats from the same place:
  * mini/daily — puzzle list at /v3/puzzles.json
  * midi       — puzzle metadata at /v6/puzzle/midi/{date}.json (the list
                 endpoint does not support midi as a publish_type)
  * solve stats for all three — NYT migrated off the old /v6/game/{id}.json
    endpoint (which now returns an empty stub for every puzzle type); actual
    state lives in the games-state service
    (/svc/games/state/crossword_{type}/latests), batch-fetched here.

Output defaults to data/{type}_scores.csv (data/mini_scores.csv, etc.).

Usage:
    # cookie is read from .env (NYT_S_COOKIE) — no --cookie needed
    python scripts/fetch_nyt_crosswords.py --type midi --start 2026-02-25

    # or pass it explicitly
    python scripts/fetch_nyt_crosswords.py --cookie "YOUR_NYT_S_COOKIE" \\
                             --start 2024-01-01 \\
                             --end 2024-06-24 \\
                             --type mini

How to get your NYT-S cookie:
    1. Open https://www.nytimes.com/crosswords/game/midi in your browser
    2. Open Developer Tools (F12) -> Application/Storage -> Cookies
    3. Select https://www.nytimes.com and find the cookie named NYT-S
    4. Copy its value into .env as  NYT_S_COOKIE=<value>
"""

import argparse
import csv
import os
import time
import sys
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
    load_dotenv(os.path.join(ROOT, ".env"))  # read NYT_S_COOKIE from .env if present
except ImportError:
    pass


BASE_URL   = "https://www.nytimes.com/svc/crosswords"
STATE_URL  = "https://www.nytimes.com/svc/games/state"
BATCH_DAYS = 90   # days per puzzle-list request (API cap ~100 results)
STATE_BATCH = 25  # puzzle_ids per game-state request (API rejects ~40+)
RATE_DELAY = 0.3  # seconds between requests
MIDI_LAUNCH = "2026-02-25"  # first NYT Midi puzzle

PUBLISH_TYPE = {
    "mini":  "mini",
    "daily": "daily",
}

GAME_TYPE = {
    "mini":  "crossword_mini",
    "daily": "crossword_daily",
    "midi":  "crossword_midi",
}

FIELDNAMES = [
    "date", "puzzle_id", "puzzle_type",
    "constructor", "title",
    "seconds", "time",
    "percent_filled",
    "solved", "solved_at",
    "opened_at", "first_typed_at",
    "autocheck",
    "cheated",
    "revealed_cells",
    "checked_cells",
    "autochecked_cells",
    "hint_type",
]


def make_headers(cookie: str) -> dict:
    return {
        "Cookie": f"NYT-S={cookie}",
        "Accept": "application/json",
    }


def get_with_retry(url: str, headers: dict, params: dict | None = None,
                   retries: int = 3) -> requests.Response:
    """GET with a few retries on transient network errors."""
    for attempt in range(retries):
        try:
            return requests.get(url, params=params, headers=headers, timeout=30)
        except requests.exceptions.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(1.0 * (attempt + 1))


def fetch_puzzle_ids(
    cookie: str, start: datetime, end: datetime, puzzle_type: str
) -> list[dict]:
    """
    Mini and Daily: use v3/puzzles.json (paginated list).
    Midi: iterate dates via /v6/puzzle/midi/{date}.json — the list
    endpoint does not support midi as a publish_type.
    """
    if puzzle_type == "midi":
        return _fetch_midi_by_date(cookie, start, end)

    puzzles = []
    current = start
    while current <= end:
        batch_end = min(current + timedelta(days=BATCH_DAYS - 1), end)
        params = {
            "publish_type": PUBLISH_TYPE[puzzle_type],
            "sort_order": "asc",
            "sort_by": "print_date",
            "date_start": current.strftime("%Y-%m-%d"),
            "date_end":   batch_end.strftime("%Y-%m-%d"),
        }
        resp = get_with_retry(
            f"{BASE_URL}/v3/puzzles.json",
            headers=make_headers(cookie),
            params=params,
        )
        if resp.status_code == 401:
            print("\nError: NYT-S cookie is invalid or expired.")
            sys.exit(1)
        resp.raise_for_status()
        batch = resp.json().get("results", [])
        puzzles.extend(batch)
        print(f"  Found {len(batch)} puzzles ({current.date()} -> {batch_end.date()})")
        current = batch_end + timedelta(days=1)

    return puzzles


def _fetch_midi_by_date(
    cookie: str, start: datetime, end: datetime
) -> list[dict]:
    """
    Midi puzzle metadata comes from /v6/puzzle/midi/{date}.json, which
    returns the puzzle itself (id, constructors, title) but NOT your solve
    stats. We check every date in the range; 404 means no puzzle that day.
    Your solve times are fetched separately/batched via fetch_midi_states().
    """
    # Midi did not exist before its launch date; skip the wasted 404s.
    launch = datetime.strptime(MIDI_LAUNCH, "%Y-%m-%d")
    if start < launch:
        print(f"  Midi launched {MIDI_LAUNCH}; starting from there.")
        start = launch
    if end < launch:
        return []

    puzzles = []
    current = start
    total   = (end - start).days + 1

    print(f"  Checking {total} dates for Midi puzzles (one request per day)...")

    while current <= end:
        date_str = current.strftime("%Y-%m-%d")
        sys.stdout.write(f"\r  Checking {date_str}...")
        sys.stdout.flush()

        resp = get_with_retry(
            f"{BASE_URL}/v6/puzzle/midi/{date_str}.json",
            headers=make_headers(cookie),
        )
        if resp.status_code == 401:
            print("\nError: NYT-S cookie is invalid or expired.")
            sys.exit(1)
        elif resp.status_code in (403, 404):
            current += timedelta(days=1)
            time.sleep(RATE_DELAY)
            continue

        resp.raise_for_status()
        data = resp.json()
        constructors = data.get("constructors") or []
        author = ", ".join(c for c in constructors if c) if constructors else ""

        puzzles.append({
            "puzzle_id":  data.get("id", 0),
            "print_date": data.get("publicationDate") or date_str,
            "author":     author,
            "title":      data.get("title", ""),
        })

        current += timedelta(days=1)
        time.sleep(RATE_DELAY)

    print(f"\r  Found {len(puzzles)} Midi puzzles.                          ")
    return puzzles


def _iso_to_epoch(iso: str) -> str:
    """Convert an ISO-8601 timestamp (with offset) to a Unix-epoch string."""
    if not iso:
        return ""
    try:
        return str(int(datetime.fromisoformat(iso).timestamp()))
    except ValueError:
        return ""


def _parse_game_state(state: dict) -> dict | None:
    """Map one entry from the games/state response into our CSV shape."""
    gd = state.get("game_data") or {}

    seconds = gd.get("playTimeSeconds")
    if seconds is None:
        seconds = gd.get("firstSolve")
    if seconds is None:
        return None

    revealed  = len(gd.get("revealed") or [])
    checked   = len(gd.get("checked")  or [])
    autocheck = bool(gd.get("isAutocheckEnabled"))
    used_aid  = bool(gd.get("firstSolveUsedAid"))
    frac      = gd.get("completionFraction") or 0

    # NYT's firstSolveUsedAid flag tracks only whether autocheck was on at
    # your first solve, not manual reveal/check actions (verified against
    # months of history: it never flips True for reveal/check-only solves).
    # Derive "cheated" from the full hint signal instead of trusting it raw.
    hint_type = derive_hint_type(autocheck or used_aid, revealed, checked)

    return {
        "seconds":           seconds,
        "percent_filled":    round(frac * 100),
        "solved":            frac >= 1.0,
        "cheated":           hint_type != "clean",
        "autocheck":         autocheck,
        "solved_at":         _iso_to_epoch(gd.get("firstSolveDate")),
        "opened_at":         "",        # not exposed by the games/state API
        "first_typed_at":    "",        # not exposed by the games/state API
        "revealed_cells":    revealed,
        "checked_cells":     checked,
        "autochecked_cells": 0,         # not distinguished by this API
        "hint_type":         hint_type,
    }


def fetch_states(
    cookie: str, puzzle_ids: list[str], puzzle_type: str
) -> dict[str, dict]:
    """
    Batch-fetch your solve state from the games/state service.
    Returns {puzzle_id (str): parsed_game_dict}. Puzzles you never opened
    simply won't appear in the response.
    """
    states: dict[str, dict] = {}
    game_type = GAME_TYPE[puzzle_type]
    for i in range(0, len(puzzle_ids), STATE_BATCH):
        chunk = puzzle_ids[i:i + STATE_BATCH]
        resp = get_with_retry(
            f"{STATE_URL}/{game_type}/latests",
            headers=make_headers(cookie),
            params={"puzzle_ids": ",".join(chunk)},
        )
        if resp.status_code == 401:
            print("\nError: NYT-S cookie is invalid or expired.")
            sys.exit(1)
        resp.raise_for_status()

        for st in resp.json().get("states", []) or []:
            parsed = _parse_game_state(st)
            if parsed is not None:
                states[str(st.get("puzzle_id"))] = parsed
        time.sleep(RATE_DELAY)

    return states


def derive_hint_type(autocheck: bool, revealed: int, checked: int) -> str:
    if revealed > 0:
        return "revealed"
    if checked > 0:
        return "checked"
    if autocheck:
        return "autocheck"
    return "clean"


def format_time(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def load_existing(output: str) -> set[tuple]:
    done = set()
    try:
        with open(output, newline="") as f:
            for row in csv.DictReader(f):
                done.add((row["date"], row.get("puzzle_type", "")))
    except FileNotFoundError:
        pass
    return done


def main():
    parser = argparse.ArgumentParser(
        description="Fetch NYT crossword solve stats with full hint granularity.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--cookie",  default=None,
                        help="Your NYT-S session cookie value "
                             "(falls back to NYT_S_COOKIE in .env)")
    parser.add_argument("--start",   required=True, help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end",     default=datetime.today().strftime("%Y-%m-%d"),
                        help="End date (YYYY-MM-DD), defaults to today")
    parser.add_argument("--type",    default="mini", choices=["mini", "daily", "midi"],
                        dest="puzzle_type",
                        help="Puzzle type to fetch (default: mini)")
    parser.add_argument("--output",  default=None,
                        help="Output CSV (default: data/{type}_scores.csv)")
    args = parser.parse_args()

    if not args.output:
        args.output = os.path.join(DATA_DIR, f"{args.puzzle_type}_scores.csv")

    cookie = args.cookie or os.getenv("NYT_S_COOKIE")
    if not cookie:
        print("Error: no NYT-S cookie. Set NYT_S_COOKIE in .env or pass --cookie.")
        sys.exit(1)

    try:
        start = datetime.strptime(args.start, "%Y-%m-%d")
        end   = datetime.strptime(args.end,   "%Y-%m-%d")
    except ValueError:
        print("Error: dates must be in YYYY-MM-DD format.")
        sys.exit(1)

    if start > end:
        print("Error: start date must be before end date.")
        sys.exit(1)

    print(f"\nFetching {args.puzzle_type} puzzle list ({start.date()} -> {end.date()})...")
    puzzles = fetch_puzzle_ids(cookie, start, end, args.puzzle_type)
    print(f"Total puzzles found: {len(puzzles)}")

    if not puzzles:
        print("No puzzles found for that range.")
        sys.exit(0)

    already_done = load_existing(args.output)
    # Write a header only if the file doesn't already have one on disk.
    file_exists  = os.path.exists(args.output) and os.path.getsize(args.output) > 0

    to_fetch = [
        p for p in puzzles
        if (p["print_date"], args.puzzle_type) not in already_done
    ]

    if already_done:
        print(f"Resuming — {len(already_done)} entries already saved, skipping those.")
    print(f"Fetching game data for {len(to_fetch)} puzzles...\n")

    states: dict[str, dict] = {}
    if to_fetch:
        states = fetch_states(
            cookie, [str(p["puzzle_id"]) for p in to_fetch], args.puzzle_type
        )

    written = 0
    with open(args.output, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()

        for i, puzzle in enumerate(to_fetch, 1):
            puzzle_id  = puzzle["puzzle_id"]
            print_date = puzzle["print_date"]
            sys.stdout.write(f"\r  {i}/{len(to_fetch)}  {print_date}")
            sys.stdout.flush()

            game = states.get(str(puzzle_id))
            if game is None:
                continue

            writer.writerow({
                "date":              print_date,
                "puzzle_id":         puzzle_id,
                "puzzle_type":       args.puzzle_type,
                "constructor":       puzzle.get("author", ""),
                "title":             puzzle.get("title", ""),
                "seconds":           game["seconds"],
                "time":              format_time(game["seconds"]),
                "percent_filled":    game["percent_filled"],
                "solved":            game["solved"],
                "solved_at":         game["solved_at"],
                "opened_at":         game["opened_at"],
                "first_typed_at":    game["first_typed_at"],
                "autocheck":         game["autocheck"],
                "cheated":           game["cheated"],
                "revealed_cells":    game["revealed_cells"],
                "checked_cells":     game["checked_cells"],
                "autochecked_cells": game["autochecked_cells"],
                "hint_type":         game["hint_type"],
            })
            f.flush()
            written += 1

    print(f"\n\nDone — wrote {written} new rows to {args.output}.")

    # Silent-drift guard: a healthy history with zero writes this run is
    # ambiguous by design (NYT returns the same empty shape for "you didn't
    # play" and "the API moved again" — see the 2026-07 Mini/Daily migration
    # off /v6/game/{id}.json). Surface it instead of assuming you had a
    # perfect streak of days off.
    if to_fetch and written == 0 and len(already_done) >= 10:
        print(f"\n::warning::Fetched 0/{len(to_fetch)} {args.puzzle_type} "
              f"solves this run despite {len(already_done)} days of prior "
              "history. This can mean you genuinely skipped every one of "
              "those days, OR that NYT changed the API again. Verify a "
              "recent date manually before assuming a streak break.")
        sys.exit(1)

    with open(args.output, newline="") as f:
        all_rows = [
            r for r in csv.DictReader(f)
            if r.get("puzzle_type", args.puzzle_type) == args.puzzle_type
        ]

    clean = [r for r in all_rows if r["hint_type"] == "clean"]
    if clean:
        times = [int(r["seconds"]) for r in clean]
        print(f"\n--- Summary ({args.puzzle_type}, clean solves only) ---")
        print(f"  Total in file     : {len(all_rows)}")
        print(f"  Clean solves      : {len(clean)}")
        hint_counts = {}
        for r in all_rows:
            ht = r["hint_type"]
            hint_counts[ht] = hint_counts.get(ht, 0) + 1
        for ht, count in sorted(hint_counts.items()):
            print(f"  {ht:<18}: {count}")
        print(f"  Best time         : {format_time(min(times))}")
        print(f"  Average time      : {format_time(int(sum(times) / len(times)))}")
        print(f"  Worst time        : {format_time(max(times))}")


if __name__ == "__main__":
    main()
