"""Fetch ESPN scoreboard totals for 2026 regular-season games."""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
import math
import re
import threading

import pandas as pd
import requests

from common import CACHE, DATA, StatsApi, read_frame, read_json, write_frame, write_json

START, END = "2026-03-25", "2026-09-27"
COLUMNS = ["game_pk", "date", "away_team", "home_team", "open_total", "close_total", "over_odds", "under_odds"]
URL = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/scoreboard"
TEAM_CODES = {
    "ari": "arizona diamondbacks", "atl": "atlanta braves", "bal": "baltimore orioles",
    "bos": "boston red sox", "chc": "chicago cubs", "chw": "chicago white sox",
    "cws": "chicago white sox", "cin": "cincinnati reds", "cle": "cleveland guardians",
    "col": "colorado rockies", "det": "detroit tigers", "hou": "houston astros",
    "kc": "kansas city royals", "kcr": "kansas city royals", "laa": "los angeles angels",
    "lad": "los angeles dodgers", "mia": "miami marlins", "mil": "milwaukee brewers",
    "min": "minnesota twins", "nym": "new york mets", "nyy": "new york yankees",
    "oak": "athletics", "ath": "athletics", "phi": "philadelphia phillies",
    "pit": "pittsburgh pirates", "sd": "san diego padres", "sdp": "san diego padres",
    "sf": "san francisco giants", "sfg": "san francisco giants", "sea": "seattle mariners",
    "stl": "st louis cardinals", "tb": "tampa bay rays", "tbr": "tampa bay rays",
    "tex": "texas rangers", "tor": "toronto blue jays", "wsh": "washington nationals",
}
ALIASES = {
    "oakland athletics": "athletics", "sacramento athletics": "athletics",
    "la angels": "los angeles angels", "la dodgers": "los angeles dodgers",
    "wash": "washington nationals", "cws": "chicago white sox",
}
_worker = threading.local()


def normalize_name(name: str) -> str:
    name = re.sub(r"[^a-z0-9 ]", "", name.lower().replace("&", " and ").replace("-", " "))
    name = " ".join(name.split())
    return TEAM_CODES.get(name, ALIASES.get(name, name))


def fetch_date(day: str, cacheable: bool) -> tuple[str, list[dict]]:
    path = CACHE / "espn_totals_2026" / f"{day}.json"
    payload = read_json(path) if cacheable else None
    if payload is None:
        if not hasattr(_worker, "api"):
            _worker.api = StatsApi(min_interval=0.25)
        payload = _worker.api.get(URL, {"dates": day.replace("-", ""), "limit": 100})
        if not isinstance(payload.get("events"), list):
            raise ValueError(f"ESPN response for {day} lacks an events list")
        # Do not freeze missing odds or an in-progress slate in the cache.
        events = payload["events"]
        if cacheable and events and all(
            (event.get("status", {}).get("type", {}).get("completed") is True
             and select_line(event) is not None) for event in events
        ):
            write_json(path, payload)
    if not isinstance(payload.get("events"), list):
        raise ValueError(f"Invalid cached ESPN response for {day}")
    return day, payload["events"]


def price(value):
    if isinstance(value, dict):
        value = value.get("american")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() and abs(number) >= 100 else None


def total(value):
    if isinstance(value, dict):
        value = value.get("american")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def select_line(event: dict) -> dict | None:
    competitions = event.get("competitions") or []
    if not competitions:
        return None
    candidates = []
    for odds in competitions[0].get("odds") or []:
        name = re.sub(r"[^a-z0-9]", "", str((odds.get("provider") or {}).get("name", "")).lower())
        priority = 0 if name in ("espnbet", "espn") else 1 if "consensus" in name else None
        if priority is not None and total(odds.get("overUnder")) is not None:
            candidates.append((priority, odds))
    if not candidates:
        return None
    odds = min(candidates, key=lambda item: item[0])[1]
    close = odds.get("close") or {}
    opening = odds.get("open") or {}
    return {
        "open_total": total(odds.get("openOverUnder")) or total(opening.get("total")),
        "close_total": total(odds["overUnder"]),
        "over_odds": price(close.get("over")) if close.get("over") is not None else price(odds.get("overOdds")),
        "under_odds": price(close.get("under")) if close.get("under") is not None else price(odds.get("underOdds")),
    }


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp has no timezone: {value}")
    return parsed.astimezone(timezone.utc)


def match_games(schedule: list[dict], events: list[dict]) -> list[dict]:
    schedule_groups, odds_groups = defaultdict(list), defaultdict(list)
    for game in schedule:
        schedule_groups[(normalize_name(game["away_team"]), normalize_name(game["home_team"]))].append(game)
    for event in events:
        competitions = event.get("competitions") or []
        if not competitions:
            continue
        teams = {c.get("homeAway"): c.get("team") or {} for c in competitions[0].get("competitors", [])}
        if not all(side in teams for side in ("away", "home")):
            continue
        key = tuple(normalize_name(teams[side].get("abbreviation") or teams[side].get("displayName", ""))
                    for side in ("away", "home"))
        odds_groups[key].append(event)
    matched = []
    for key, games in schedule_groups.items():
        candidates = odds_groups.get(key, [])
        if len(games) == len(candidates) == 1:
            pairs = [(games[0], candidates[0])]
        else:
            possible = []
            for game in games:
                for event in candidates:
                    if event.get("date") and abs(timestamp(game["game_date"]) - timestamp(event["date"])) <= timedelta(minutes=90):
                        possible.append((game, event))
            pairs = [(game, event) for game, event in possible
                     if sum(g is game for g, _ in possible) == 1
                     and sum(e is event for _, e in possible) == 1]
        for game, event in pairs:
            line = select_line(event)
            if game["game_status"] == "Final" and line:
                matched.append({
                    "game_pk": int(game["game_pk"]), "date": game["game_date"][:10],
                    "away_team": game["away_team"], "home_team": game["home_team"], **line,
                })
    return matched


def main() -> None:
    games = read_frame(DATA / "games_2026")
    if games.empty:
        raise ValueError("No schedule found; run fetch_2026_mlb_data.py first.")
    games["date"] = games["game_date"].astype(str).str[:10]
    games = games[games["date"].between(START, END)]
    groups = {day: group.to_dict("records") for day, group in games.groupby("date")}
    days = pd.date_range(START, END).strftime("%Y-%m-%d").tolist()
    path = DATA / "historical_odds_2026.csv"
    existing = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=COLUMNS)
    found, failed, fetched = [], [], 0
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            executor.submit(fetch_date, day, day < date.today().isoformat()
                            and all(g["game_status"] == "Final" for g in groups.get(day, []))): day
            for day in days
        }
        for future in as_completed(futures):
            day = futures[future]
            try:
                _, events = future.result()
                found.extend(match_games(groups.get(day, []), events))
                fetched += 1
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                print(f"Warning: ESPN fetch or matching failed for {day}: {exc}", flush=True)
                failed.append(day)
    updates = pd.DataFrame(found, columns=COLUMNS)
    merged = pd.concat([existing[~existing["game_pk"].isin(updates["game_pk"])], updates], ignore_index=True)
    write_frame(merged.sort_values(["date", "game_pk"])[COLUMNS], path.with_suffix(""))
    final_ids = set(games.loc[games["game_status"].eq("Final"), "game_pk"].astype(int))
    covered = merged[merged["game_pk"].isin(final_ids) & merged["close_total"].notna()]
    print(f"Fetched {fetched} of {len(days)} dates; matched {len(covered)} of {len(final_ids)} final games with closing totals.", flush=True)
    if failed:
        raise RuntimeError(f"ESPN fetch failed for {len(failed)} date(s).")
    if final_ids and covered.empty:
        raise RuntimeError("No closing totals matched; ESPN may not provide historical odds.")


if __name__ == "__main__":
    main()
