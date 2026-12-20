"""Fetch historical SBR totals for completed 2026 regular-season games."""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import re
import threading
import time

import pandas as pd
import requests

from common import CACHE, DATA, StatsApi, read_frame, read_json, write_frame, write_json

START, END = "2026-03-25", "2026-09-27"
COLUMNS = ["game_pk", "date", "away_team", "home_team", "open_total", "close_total", "over_odds", "under_odds"]
PRIORITY = ("fanduel", "draftkings", "betmgm", "consensus", "caesars", "bet365", "betrivers", "fanatics")
ALIASES = {
    "oakland athletics": "athletics",
    "sacramento athletics": "athletics",
    "as": "athletics",
    "la angels": "los angeles angels",
    "la dodgers": "los angeles dodgers",
    "tampa bay devil rays": "tampa bay rays",
}
_worker = threading.local()
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def normalize_name(name: str) -> str:
    name = re.sub(r"[^a-z0-9 ]", "", name.lower().replace("&", " and ").replace("-", " "))
    name = " ".join(name.split())
    return ALIASES.get(name, name)


class NextDataParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.collecting = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__":
            self.collecting = True

    def handle_data(self, data):
        if self.collecting:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.collecting = False


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self.table = None
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table" and self.table is None:
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in ("th", "td") and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None


def parse_tables(html: str) -> list[dict] | None:
    parser = TableParser()
    parser.feed(html)
    games, recognized = {}, False
    for table in parser.tables:
        if not table:
            continue
        headers = [re.sub(r"[^a-z0-9]", "", cell.lower()) for cell in table[0]]
        required = ("awayteam", "hometeam", "sportsbook", "closetotal")
        if not all(name in headers for name in required):
            continue
        recognized = True
        for cells in table[1:]:
            values = dict(zip(headers, cells))
            if not all(values.get(name) for name in required):
                continue
            try:
                close = float(values["closetotal"])
                opening = float(values["opentotal"]) if values.get("opentotal") else None
                over = int(values["overodds"]) if values.get("overodds") else None
                under = int(values["underodds"]) if values.get("underodds") else None
            except ValueError:
                continue
            key = (values["awayteam"], values["hometeam"], values.get("startdate", ""))
            row = games.setdefault(key, {
                "gameView": {"awayTeam": {"fullName": key[0]}, "homeTeam": {"fullName": key[1]},
                             "startDate": key[2]},
                "oddsViews": [],
            })
            row["oddsViews"].append({
                "sportsbook": values["sportsbook"], "openingLine": {"total": opening},
                "currentLine": {"total": close, "overOdds": over, "underOdds": under},
            })
    return list(games.values()) if recognized else None


def parse_sbr(html: str) -> list[dict]:
    parser = NextDataParser()
    parser.feed(html)
    if parser.parts:
        try:
            payload = json.loads("".join(parser.parts))
        except json.JSONDecodeError as exc:
            raise ValueError("Invalid SBR __NEXT_DATA__ JSON.") from exc
        rows = []
        recognized = False

        def visit(value):
            nonlocal recognized
            if isinstance(value, dict):
                if "gameRows" in value and isinstance(value["gameRows"], list):
                    recognized = True
                    rows.extend(row for row in value["gameRows"] if isinstance(row, dict))
                for key, child in value.items():
                    if key != "gameRows":
                        visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)

        visit(payload)
        if rows:
            return rows
        table_rows = parse_tables(html)
        if table_rows:
            return table_rows
        if recognized or table_rows is not None:
            return []
    rows = parse_tables(html)
    if rows is not None:
        return rows
    raise ValueError("SBR response lacks recognizable odds data; it may be blocked or the page format changed.")


def fetch_date(date: str, cacheable: bool) -> tuple[str, list[dict]]:
    path = CACHE / "sbr_totals_2026" / f"{date}.json"
    cached = read_json(path) if cacheable else None
    if cached and cached.get("games"):
        return date, cached["games"]
    if not hasattr(_worker, "api"):
        _worker.api = StatsApi(min_interval=0.25)
    api = _worker.api
    # StatsApi provides retries, timeout and per-worker pacing; SBR returns HTML.
    wait = api.min_interval - (time.monotonic() - api.last_request)
    if wait > 0:
        time.sleep(wait)
    response = api.session.get(
        "https://www.sportsbookreview.com/betting-odds/mlb-baseball/totals/full-game/",
        params={"date": date}, headers=HEADERS, timeout=30,
    )
    api.last_request = time.monotonic()
    response.raise_for_status()
    games = parse_sbr(response.text)
    if not games:
        print(f"Warning: 0 SBR rows for {date}", flush=True)
    if cacheable and games:
        write_json(path, {"games": games})
    return date, games


def select_line(row: dict) -> dict | None:
    books = {}
    views = row.get("oddsViews") or (row.get("odds") or {}).get("totals") or []
    for view in views:
        if not view:
            continue
        book = re.sub(r"[^a-z0-9]", "", str(view.get("sportsbook", "")).lower())
        current = view.get("currentLine") or {}
        if book in PRIORITY and current.get("total") is not None:
            books.setdefault(book, view)
    for book in PRIORITY:
        if book in books:
            opening = books[book].get("openingLine") or {}
            closing = books[book]["currentLine"]
            return {
                "open_total": opening.get("total"),
                "close_total": closing["total"],
                "over_odds": closing.get("overOdds"),
                "under_odds": closing.get("underOdds"),
            }
    return None


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp has no timezone: {value}")
    return parsed.astimezone(timezone.utc)


def match_games(schedule: list[dict], rows: list[dict]) -> list[dict]:
    schedule_groups, odds_groups = defaultdict(list), defaultdict(list)
    for game in schedule:
        key = (normalize_name(game["away_team"]), normalize_name(game["home_team"]))
        schedule_groups[key].append(game)
    for row in rows:
        view = row.get("gameView") or {}
        key = (normalize_name((view.get("awayTeam") or {}).get("fullName", "")),
               normalize_name((view.get("homeTeam") or {}).get("fullName", "")))
        odds_groups[key].append(row)
    matched = []
    for key, games in schedule_groups.items():
        candidates = odds_groups.get(key, [])
        pairs = []
        if len(games) == len(candidates) == 1:
            pairs = [(games[0], candidates[0])]
        elif candidates:
            # Only unambiguous start-time matches are safe for doubleheaders.
            possible = []
            for game in games:
                for row in candidates:
                    start = (row.get("gameView") or {}).get("startDate")
                    if start:
                        difference = abs(timestamp(game["game_date"]) - timestamp(start))
                        if difference <= timedelta(minutes=90):
                            possible.append((game, row))
            pairs = [(game, row) for game, row in possible
                     if sum(g is game for g, _ in possible) == 1
                     and sum(r is row for _, r in possible) == 1]
        for game, row in pairs:
            line = select_line(row)
            if game["game_status"] == "Final" and line:
                matched.append({
                    "game_pk": int(game["game_pk"]), "date": game["game_date"][:10],
                    "away_team": game["away_team"], "home_team": game["home_team"], **line,
                })
            elif game["game_status"] == "Final":
                print(f"No prioritized SBR total for game {game['game_pk']}.", flush=True)
        if sum(game["game_status"] == "Final" for game, _ in pairs) < sum(
            game["game_status"] == "Final" for game in games
        ):
            print(f"Unmatched or ambiguous SBR matchup: {key}", flush=True)
    return matched


def main() -> None:
    games = read_frame(DATA / "games_2026")
    if games.empty:
        raise ValueError("No schedule found; run fetch_2026_mlb_data.py first.")
    games["date"] = games["game_date"].astype(str).str[:10]
    games = games[games["date"].between(START, END)]
    groups = {date: group.to_dict("records") for date, group in games.groupby("date")
              if group["game_status"].eq("Final").any()}
    path = DATA / "historical_odds_2026.csv"
    existing = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=COLUMNS)
    found, failed = [], []
    matched_dates = set()
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {executor.submit(fetch_date, date, all(g["game_status"] == "Final" for g in group)): date
                   for date, group in groups.items()}
        for future in as_completed(futures):
            try:
                date, rows = future.result()
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                date = futures[future]
                print(f"Warning: SBR fetch failed for {date}: {exc}", flush=True)
                failed.append(date)
                continue
            matches = match_games(groups[date], rows)
            found.extend(matches)
            if matches:
                matched_dates.add(date)
    updates = pd.DataFrame(found, columns=COLUMNS)
    merged = pd.concat([existing[~existing["game_pk"].isin(updates["game_pk"])], updates], ignore_index=True)
    write_frame(merged.sort_values(["date", "game_pk"])[COLUMNS], path.with_suffix(""))
    final_ids = {int(game["game_pk"]) for group in groups.values() for game in group if game["game_status"] == "Final"}
    covered = merged[merged["game_pk"].isin(final_ids) & merged["close_total"].notna()]
    print(
        f"Saved {path}: {len(covered)} of {len(final_ids)} final games matched across "
        f"{covered['date'].nunique()} of {len(groups)} dates; "
        f"{len(found)} games on {len(matched_dates)} dates matched from SBR this run.",
        flush=True,
    )
    if failed:
        raise RuntimeError(f"SBR fetch failed for {len(failed)} date(s).")
    if final_ids and covered.empty:
        raise RuntimeError("No closing totals matched; check SBR access and response format.")


if __name__ == "__main__":
    main()
