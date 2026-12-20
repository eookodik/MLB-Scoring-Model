"""Fetch ESPN Core API totals for 2026 regular-season games."""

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
ODDS_URL = "https://sports.core.api.espn.com/v2/sports/baseball/leagues/mlb/events/{event_id}/competitions/{event_id}/odds"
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
        events = payload["events"]
        if cacheable and events and all(
            event.get("status", {}).get("type", {}).get("completed") is True for event in events
        ):
            write_json(path, payload)
    if not isinstance(payload.get("events"), list):
        raise ValueError(f"Invalid cached ESPN response for {day}")
    return day, payload["events"]


def fetch_odds(event_id: str, cacheable: bool) -> dict:
    path = CACHE / "espn_core_odds_2026" / f"{event_id}.json"
    payload = read_json(path) if cacheable else None
    if payload is None:
        if not hasattr(_worker, "api"):
            _worker.api = StatsApi(min_interval=0.25)
        url = ODDS_URL.format(event_id=event_id)
        payload = _worker.api.get(url, {"limit": 100})
        if not isinstance(payload.get("items"), list):
            raise ValueError(f"ESPN odds response for {event_id} lacks an items list")
        for page in range(2, int(payload.get("pageCount", 1)) + 1):
            response = _worker.api.get(url, {"limit": 100, "page": page})
            if not isinstance(response.get("items"), list):
                raise ValueError(f"ESPN odds response for {event_id}, page {page}, lacks an items list")
            payload["items"].extend(response["items"])
        if cacheable and select_line(payload) is not None:
            write_json(path, payload)
    if not isinstance(payload.get("items"), list):
        raise ValueError(f"Invalid cached ESPN odds response for {event_id}")
    return payload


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


def closing_price(primary, fallback, side: str):
    for value in (primary, fallback):
        if value is not None and price(value) is not None:
            return price(value)
    if primary is not None or fallback is not None:
        print(f"Warning: invalid ESPN {side} price: {primary!r}, {fallback!r}", flush=True)
        return None
    return -110


def select_line(payload: dict) -> dict | None:
    candidates = []
    for odds in payload.get("items") or []:
        name = re.sub(r"[^a-z0-9]", "", str((odds.get("provider") or {}).get("name", "")).lower())
        priority = (0 if name in ("espnbet", "espn") else 1 if "draftkings" in name
                    else 2 if "consensus" in name else 3)
        if total(odds.get("overUnder")) is not None:
            candidates.append((priority, odds))
    if not candidates:
        return None
    odds = min(candidates, key=lambda item: item[0])[1]
    close = odds.get("close") or {}
    opening = odds.get("openOdds") or odds.get("open") or {}
    if not isinstance(opening, dict):
        opening = {}
    return {
        "open_total": (total(opening.get("overUnder")) or total(opening.get("total"))
                       or total(odds.get("openOverUnder"))),
        "close_total": total(odds["overUnder"]),
        "over_odds": closing_price(close.get("over"), odds.get("overOdds"), "over"),
        "under_odds": closing_price(close.get("under"), odds.get("underOdds"), "under"),
    }


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp has no timezone: {value}")
    return parsed.astimezone(timezone.utc)


def match_games(schedule: list[dict], events: list[dict], lines: dict[str, dict]) -> list[dict]:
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
            line = lines.get(str(event.get("id")))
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
    games = games[games["date"].between(START, END)].drop_duplicates("game_pk", keep="last")
    groups = {day: group.to_dict("records") for day, group in games.groupby("date")}
    days = pd.date_range(START, END).strftime("%Y-%m-%d").tolist()
    path = DATA / "historical_odds_2026.csv"
    existing = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=COLUMNS)
    found, failed, events_by_day = [], [], {}
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {
            executor.submit(fetch_date, day, day < date.today().isoformat()
                            and all(g["game_status"] == "Final" for g in groups.get(day, []))): day
            for day in days
        }
        for future in as_completed(futures):
            day = futures[future]
            try:
                _, events = future.result()
                events_by_day[day] = [
                    event for event in events
                    if (event.get("season") or {}).get("type", 2) == 2
                ]
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                print(f"Warning: ESPN fetch or matching failed for {day}: {exc}", flush=True)
                failed.append(day)
        event_ids = {}
        for day, events in events_by_day.items():
            for event in events:
                event_id = str(event.get("id", ""))
                if not event_id.isdigit():
                    print(f"Warning: ESPN event on {day} has no valid ID", flush=True)
                    failed.append(day)
                    continue
                completed = event.get("status", {}).get("type", {}).get("completed") is True
                event_ids[event_id] = event_ids.get(event_id, False) or completed
        futures = {executor.submit(fetch_odds, event_id, completed): event_id
                   for event_id, completed in event_ids.items()}
        lines = {}
        for future in as_completed(futures):
            event_id = futures[future]
            try:
                line = select_line(future.result())
                if line is not None:
                    lines[event_id] = line
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                print(f"Warning: ESPN odds fetch failed for event {event_id}: {exc}", flush=True)
                failed.append(event_id)
    for day, events in events_by_day.items():
        if (events or groups.get(day)) and not any(str(event.get("id")) in lines for event in events):
            print(f"Warning: no ESPN odds available for {day}", flush=True)
        try:
            found.extend(match_games(groups.get(day, []), events, lines))
        except (ValueError, KeyError, TypeError) as exc:
            print(f"Warning: ESPN matching failed for {day}: {exc}", flush=True)
            failed.append(day)
    updates = pd.DataFrame(found, columns=COLUMNS)
    merged = pd.concat([existing[~existing["game_pk"].isin(updates["game_pk"])], updates], ignore_index=True)
    write_frame(merged.sort_values(["date", "game_pk"])[COLUMNS], path.with_suffix(""))
    print(f"Queried {len(event_ids)} games; matched {len(updates)} games with closing totals.", flush=True)
    if failed:
        raise RuntimeError(f"ESPN fetch failed for {len(failed)} date(s) or event(s).")


if __name__ == "__main__":
    main()
