"""Fetch and cache 2026 MLB regular-season games and official boxscores."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import re
import threading
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from common import CACHE, DATA, StatsApi, read_frame, read_json, write_frame, write_json

NY = ZoneInfo("America/New_York")
_worker = threading.local()
STATS_COLUMNS = ["game_pk", "game_date", "team_id", "side", "player_id", "player_name", "role", "is_starter",
                 "PA", "AB", "H", "2B", "3B", "HR", "BB", "IBB", "HBP", "SO", "SF", "R", "IP", "ER", "pitches",
                 "batters_faced", "high_leverage"]


def local_game_date(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
    return parsed.astimezone(NY).isoformat()


def parse_schedule(payload: dict) -> list[dict]:
    games = []
    for day in payload.get("dates", []):
        for game in day.get("games", []):
            away = game.get("teams", {}).get("away", {})
            home = game.get("teams", {}).get("home", {})
            status = game.get("status", {}).get("abstractGameState", "")
            away_score = away.get("score")
            home_score = home.get("score")
            total = (
                int(away_score) + int(home_score)
                if status == "Final" and away_score is not None and home_score is not None
                else None
            )
            innings = game.get("linescore", {}).get("currentInning")
            if innings is None:
                innings = game.get("linescore", {}).get("scheduledInnings")
            games.append(
                {
                    "game_pk": game["gamePk"],
                    "game_date": local_game_date(game["gameDate"]),
                    "away_team": away.get("team", {}).get("name", ""),
                    "home_team": home.get("team", {}).get("name", ""),
                    "away_team_id": away.get("team", {}).get("id"),
                    "home_team_id": home.get("team", {}).get("id"),
                    "venue_id": game.get("venue", {}).get("id"),
                    "away_score": away_score,
                    "home_score": home_score,
                    "total_runs": total,
                    "innings": innings,
                    "extra_innings": bool(innings and int(innings) > 9),
                    "game_status": status,
                }
            )
    return games


def _starter_id(team: dict) -> int | None:
    for player in team.get("players", {}).values():
        pitching = player.get("stats", {}).get("pitching", {})
        if float(pitching.get("gamesStarted", 0) or 0) > 0:
            return player.get("person", {}).get("id")
    pitchers = team.get("pitchers") or []
    if pitchers:
        player = team.get("players", {}).get(f"ID{pitchers[0]}", {})
        if player.get("stats", {}).get("pitching"):
            return pitchers[0]
    return None


def _lineup(team: dict) -> list[int]:
    ordered = []
    for player in team.get("players", {}).values():
        order = player.get("battingOrder")
        person_id = player.get("person", {}).get("id")
        if order and person_id and int(order) % 100 == 0:
            ordered.append((int(order), person_id))
    ordered.sort()
    if [order for order, _ in ordered] == list(range(100, 1000, 100)):
        return [person_id for _, person_id in ordered]
    batting_order = team.get("battingOrder", [])
    if not ordered and len(batting_order) == 9 and len(set(batting_order)) == 9:
        return batting_order
    return []


def _weather(payload: dict) -> dict:
    game_data = payload.get("gameData") or {}
    weather = game_data.get("weather") or {}
    venue = game_data.get("venue") or {}
    info = {str(item.get("label", "")).lower(): str(item.get("value", "") or "")
            for item in (payload.get("liveData", {}).get("boxscore", {}).get("info") or [])}
    box_weather = info.get("weather", "")
    temp_text = str(weather.get("temp") or box_weather)
    match = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:°|degrees?\b)", temp_text, re.I)
    if not match:
        match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*", temp_text)
    temp = float(match.group(1)) if match else None
    wind = str(weather.get("wind") or info.get("wind") or "")
    condition = str(weather.get("condition") or re.sub(
        r"^\s*-?\d+(?:\.\d+)?\s*(?:°|degrees?)[^,]*,\s*", "", box_weather, flags=re.I))
    roof = str(venue.get("roofType") or info.get("roof") or "")
    roof_text = " ".join((roof, condition, wind, box_weather, info.get("roof", ""))).lower()
    closed = bool(re.search(r"\b(?:dome|domed|closed|indoors|indoor)\b", roof_text))
    speed_match = re.search(r"(\d+(?:\.\d+)?)\s*mph\b", wind, re.I)
    direction = next((name for pattern, name in (
        (r"\bout\s+to\b", "Out To"), (r"\bin\s+from\b", "In From"),
        (r"\b(?:left|l)\s+to\s+(?:right|r)\b", "L To R"),
        (r"\b(?:right|r)\s+to\s+(?:left|l)\b", "R To L"),
    ) if re.search(pattern, wind, re.I)), "")
    return {
        "temp": temp,
        "wind": wind,
        "wind_speed_mph": float(speed_match.group(1)) if speed_match else (0.0 if "calm" in wind.lower() else None),
        "wind_direction": direction,
        "condition": condition,
        "roof_status": roof,
        "closed_roof": closed,
    }


def parse_pregame_feed(game_pk: int, payload: dict, cutoff: datetime) -> dict:
    metadata = payload.get("metaData", {})
    stamp = metadata.get("timeStamp")
    try:
        observed = datetime.strptime(stamp, "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        observed = None
    status = payload.get("gameData", {}).get("status", {}).get("abstractGameState")
    valid = observed is not None and observed <= cutoff and status in ("Preview", "Pre-Game")
    game_data = payload.get("gameData", {}) if valid else {}
    teams = game_data.get("teams", {})
    boxscore = payload.get("liveData", {}).get("boxscore", {}).get("teams", {}) if valid else {}
    return {
        "game_pk": game_pk,
        "snapshot_time": observed.isoformat() if observed else None,
        "snapshot_valid": valid,
        **_weather(payload if valid else {}),
        "weather_source": "pregame" if valid else "missing",
        **{
            f"{side}_sp_id": (
                ((game_data.get("probablePitchers") or {}).get(side) or {}).get("id")
                or ((teams.get(side) or {}).get("probablePitcher") or {}).get("id")
            )
            for side in ("away", "home")
        },
        **{
            f"{side}_lineup_ids": ",".join(map(str, _lineup(boxscore.get(side, {}))))
            for side in ("away", "home")
        },
    }


def parse_stat_snapshot(game_pk: int, payload: dict, completion: str, cutoff: datetime) -> tuple[str | None, list[dict]]:
    try:
        observed = datetime.strptime(payload.get("metaData", {}).get("timeStamp"), "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc)
        finished = datetime.fromisoformat(completion.replace("Z", "+00:00"))
    except (TypeError, ValueError, AttributeError):
        return None, []
    status = payload.get("gameData", {}).get("status", {}).get("abstractGameState")
    if not finished <= observed <= cutoff or status != "Final":
        return None, []
    _, stats = parse_live_feed(game_pk, payload)
    return observed.isoformat(), stats


def parse_live_feed(game_pk: int, payload: dict) -> tuple[str | None, list[dict]]:
    game_data = payload.get("gameData", {})
    live = payload.get("liveData", {})
    boxscore = live.get("boxscore", {}).get("teams", {})
    teams = game_data.get("teams", {})
    plays = live.get("plays", {}).get("allPlays", [])
    ends = [play.get("about", {}).get("endTime") for play in plays]
    completion = max((value for value in ends if value), default=None)
    stats_rows = []
    for side in ("away", "home"):
        team_box = boxscore.get(side, {})
        team_id = teams.get(side, {}).get("id")
        pitcher_id = _starter_id(team_box)
        players = team_box.get("players", {})
        for player in players.values():
            person = player.get("person", {})
            player_id = person.get("id")
            batting = player.get("stats", {}).get("batting", {})
            pitching = player.get("stats", {}).get("pitching", {})
            if batting:
                stats_rows.append(
                    {
                        "game_pk": game_pk, "team_id": team_id, "side": side,
                        "player_id": player_id, "player_name": person.get("fullName"),
                        "role": "batter", "is_starter": player_id in _lineup(team_box),
                        **{key: _number(batting.get(source)) for key, source in {
                            "PA": "plateAppearances", "AB": "atBats", "H": "hits",
                            "2B": "doubles", "3B": "triples", "HR": "homeRuns",
                            "BB": "baseOnBalls", "IBB": "intentionalWalks", "HBP": "hitByPitch", "SO": "strikeOuts",
                            "SF": "sacFlies", "R": "runs",
                        }.items()},
                    }
                )
            if pitching:
                stats_rows.append(
                    {
                        "game_pk": game_pk, "team_id": team_id, "side": side,
                        "player_id": player_id, "player_name": person.get("fullName"),
                        "role": "starter" if player_id == pitcher_id else "reliever" if pitcher_id is not None else "unknown_pitcher",
                        "is_starter": player_id == pitcher_id,
                        "IP": str(pitching.get("inningsPitched", "0.0")),
                        "ER": _number(pitching.get("earnedRuns")),
                        "R": _number(pitching.get("runs")),
                        "H": _number(pitching.get("hits")),
                        "BB": _number(pitching.get("baseOnBalls")),
                        "SO": _number(pitching.get("strikeOuts")),
                        "HR": _number(pitching.get("homeRuns")),
                        "pitches": pitching.get("numberOfPitches"),
                        "HBP": _number(pitching.get("hitBatsmen")),
                        "batters_faced": pitching.get("battersFaced"),
                        "high_leverage": (
                            bool(sum(_number(pitching.get(key)) for key in ("saves", "holds", "blownSaves")))
                            if any(key in pitching for key in ("saves", "holds", "blownSaves")) else None
                        ),
                    }
                )
    return completion, stats_rows


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _complete_stats(stats: list[dict]) -> bool:
    return all(
        any(p["role"] == "starter" and p["side"] == side for p in stats)
        and len({p["player_id"] for p in stats if p["role"] == "batter" and p["side"] == side
                 and p.get("player_id") is not None}) >= 9
        for side in ("away", "home")
    )


def _complete_lineup(value) -> bool:
    if not isinstance(value, str):
        return False
    ids = value.split(",")
    return len(ids) == 9 and all(item.isdigit() for item in ids) and len(set(ids)) == 9


def fetch_transactions(api: StatsApi) -> list[dict]:
    payload = api.endpoint(
        "transactions",
        {"startDate": "2026-01-01", "endDate": "2026-12-31", "sportId": 1},
    )
    records = []
    for item in payload.get("transactions", []):
        text = f"{item.get('typeDesc', '')} {item.get('description', '')}".lower()
        if "injured list" in text or "injured list" in str(item.get("typeCode", "")).lower():
            records.append(
                {
                    "transaction_id": item.get("id"),
                    "date": item.get("date"),
                    "player_id": item.get("person", {}).get("id"),
                    "player_name": item.get("person", {}).get("fullName"),
                    "team_id": (item.get("toTeam") or item.get("fromTeam") or {}).get("id"),
                    "description": item.get("description", item.get("typeDesc", "")),
                    "il_event": "activation" if "activat" in text else "placement",
                }
            )
    return records


def fetch_snapshot(api: StatsApi, game_pk: int, cutoff: datetime, path, refresh: bool) -> dict:
    snapshot = None if refresh else read_json(path)
    if snapshot is not None:
        return snapshot
    try:
        snapshot = api.get(
            f"https://statsapi.mlb.com/api/v1.1/game/{game_pk}/feed/live",
            {"timecode": cutoff.strftime("%Y%m%d_%H%M%S")},
        )
    except requests.HTTPError as error:
        if error.response is None or error.response.status_code != 404:
            raise
        print(f"Snapshot unavailable for game {game_pk} at {cutoff.isoformat()}.")
        return {}
    return snapshot


def enrich_from_final(details: dict, stats: list[dict], feed: dict) -> None:
    final_weather = _weather(feed)
    if details.get("temp") is None or not details.get("wind") or (
        final_weather["closed_roof"] and not details.get("closed_roof")
    ):
        for field in ("temp", "wind", "wind_speed_mph", "wind_direction", "condition", "roof_status"):
            if details.get(field) is None or details.get(field) == "":
                details[field] = final_weather[field]
        details["closed_roof"] = details.get("closed_roof", False) or final_weather["closed_roof"]
        details["weather_source"] = "retrospective"
    _, final_stats = parse_live_feed(details["game_pk"], feed)
    final_pitchers = {(row["side"], row["player_id"], row["role"]): row for row in final_stats
                      if row["role"] != "batter"}
    for row in stats:
        final = final_pitchers.get((row["side"], row["player_id"], row["role"]))
        if final:
            for field in ("batters_faced", "high_leverage"):
                row[field] = final.get(field)


def fetch_game(row: dict, refresh: bool) -> dict:
    game_pk = int(row["game_pk"])
    result_path = CACHE / "processed_games_2026" / f"{game_pk}.json"
    cached = None if refresh else read_json(result_path)
    cache_complete = (cached is not None and cached.get("game_date") == row["game_date"]
            and cached["details"].get("stats_complete")
            and _complete_stats(cached.get("stats") or [])
            and all(cached["details"].get(f"{side}_sp_id")
                    and _complete_lineup(cached["details"].get(f"{side}_lineup_ids"))
                    for side in ("away", "home")))
    if cache_complete and cached.get("version") == 3:
        return cached
    if not hasattr(_worker, "api"):
        _worker.api = StatsApi(min_interval=0)
    api = _worker.api
    feed_path = CACHE / "live_feed" / f"{game_pk}.json"
    feed = None if refresh else read_json(feed_path)
    if feed is None or feed.get("gameData", {}).get("status", {}).get("abstractGameState") != "Final":
        feed = api.get(f"https://statsapi.mlb.com/api/v1.1/game/{game_pk}/feed/live")
    if cache_complete:
        if feed.get("gameData", {}).get("status", {}).get("abstractGameState") != "Final":
            raise ValueError(f"Final feed unavailable for cached game {game_pk}.")
        enrich_from_final(cached["details"], cached["stats"], feed)
        cached["version"] = 3
        write_json(result_path, cached)
        return cached
    completion, final_stats = parse_live_feed(game_pk, feed)
    available_at, player_stats = None, []
    stats_verified = False
    if completion:
        stat_cutoff = datetime.fromisoformat(completion.replace("Z", "+00:00")).astimezone(timezone.utc) + timedelta(minutes=30)
        stat_path = CACHE / "stat_snapshot" / f"{game_pk}_{stat_cutoff:%Y%m%d_%H%M%S}.json"
        stat_feed = fetch_snapshot(api, game_pk, stat_cutoff, stat_path, refresh)
        available_at, player_stats = parse_stat_snapshot(game_pk, stat_feed, completion, stat_cutoff)
        stats_verified = available_at is not None and _complete_stats(player_stats)
        if not stats_verified and feed.get("gameData", {}).get("status", {}).get("abstractGameState") == "Final":
            # A current final box score may contain later corrections; its availability
            # at this conservative cutoff cannot be independently verified.
            available_at, player_stats = stat_cutoff.isoformat(), final_stats
    cutoff = datetime.fromisoformat(row["game_date"]).astimezone(timezone.utc) - timedelta(minutes=15)
    snapshot_path = CACHE / "pregame_feed" / f"{game_pk}_{cutoff:%Y%m%d_%H%M%S}.json"
    snapshot = fetch_snapshot(api, game_pk, cutoff, snapshot_path, refresh)
    details = parse_pregame_feed(game_pk, snapshot, cutoff)
    final_teams = feed.get("liveData", {}).get("boxscore", {}).get("teams", {})
    final_status = feed.get("gameData", {}).get("status", {}).get("abstractGameState") == "Final"
    details["identity_retrospective"] = False
    details["actual_identities_complete"] = True
    for side in ("away", "home"):
        team = final_teams.get(side, {}) if final_status else {}
        actual_sp = _starter_id(team)
        actual_lineup = _lineup(team)
        details["actual_identities_complete"] &= actual_sp is not None and len(actual_lineup) == 9
        for field, value in ((f"{side}_sp_id", actual_sp),
                             (f"{side}_lineup_ids", ",".join(map(str, actual_lineup)))):
            if value:
                details["identity_retrospective"] |= details.get(field) != value
                details[field] = value
    details["completed_at"] = available_at
    details["game_completed_at"] = completion
    details["stats_verified"] = stats_verified
    details["stats_complete"] = available_at is not None and _complete_stats(player_stats)
    if final_status:
        enrich_from_final(details, player_stats, feed)
    for item in player_stats:
        item["game_date"] = row["game_date"]
    result = {"version": 3, "game_date": row["game_date"], "details": details, "stats": player_stats}
    write_json(result_path, result)
    return result


def write_checkpoint(results: list[dict], preserve_previous: bool = False) -> None:
    results.sort(key=lambda result: result["details"]["game_pk"])
    details = pd.DataFrame([result["details"] for result in results])
    if not details.empty:
        details = details.drop_duplicates(subset=["game_pk"], keep="last")
    stats = pd.DataFrame([row for result in results for row in result["stats"]], columns=STATS_COLUMNS)
    stats = stats.drop_duplicates(subset=["game_pk", "player_id", "role", "side"], keep="last")
    if preserve_previous:
        previous_details = read_frame(CACHE / "game_details_2026")
        previous_stats = read_frame(CACHE / "player_game_stats_2026")
        updated_ids = set(details["game_pk"])
        if not previous_details.empty:
            details = pd.concat([previous_details[~previous_details["game_pk"].isin(updated_ids)], details], ignore_index=True)
        if not previous_stats.empty:
            stats = pd.concat([previous_stats[~previous_stats["game_pk"].isin(updated_ids)], stats], ignore_index=True)
    write_frame(details, CACHE / "game_details_2026")
    write_frame(stats, CACHE / "player_game_stats_2026")


def fetch_2026(refresh_schedule: bool = False) -> None:
    api = StatsApi()
    schedule_stem = CACHE / "schedule_2026"
    payload = api.endpoint(
        "schedule",
        {"sportId": 1, "season": 2026, "gameType": "R", "hydrate": "team,venue,linescore"},
    )
    games = pd.DataFrame(parse_schedule(payload))
    if not games.empty:
        games = games.drop_duplicates(subset=["game_pk"], keep="last")
    write_frame(games, schedule_stem)
    if games.empty:
        print("No 2026 regular-season games are currently available.")
        return

    write_frame(games, DATA / "games_2026")
    completed = [row for row in games.to_dict("records") if row.get("game_status") == "Final"]
    results = []
    finished = False
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(fetch_game, row, refresh_schedule) for row in completed]
        try:
            for future in as_completed(futures):
                results.append(future.result())
                count = len(results)
                if count % 200 == 0:
                    print(f"Processed {count}/{len(completed)} completed games.", flush=True)
                if count % 500 == 0:
                    write_checkpoint(results, preserve_previous=True)
            finished = True
        finally:
            if results:
                write_checkpoint(results, preserve_previous=not finished)
    transactions_path = CACHE / "transactions_2026.json"
    transactions = {"transactions": fetch_transactions(api)}
    write_json(transactions_path, transactions)
    transaction_columns = ["transaction_id", "date", "player_id", "player_name", "team_id", "description", "il_event"]
    write_frame(pd.DataFrame(transactions["transactions"], columns=transaction_columns), CACHE / "transactions_2026")
    missing_identities = sum(
        not all(result["details"].get(f"{side}_sp_id")
                and _complete_lineup(result["details"].get(f"{side}_lineup_ids"))
                for side in ("away", "home"))
        for result in results
    )
    incomplete_stats = sum(not result["details"].get("stats_complete") for result in results)
    missing_actual = sum(not result["details"].get("actual_identities_complete") for result in results)
    print(f"Cached {len(games)} schedule rows and {len(results)} completed game feeds; "
          f"{missing_identities} games have missing identities, {missing_actual} lack complete actual identities, "
          f"and {incomplete_stats} have incomplete stats.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-schedule", action="store_true", help="also refresh cached game feeds")
    arguments = parser.parse_args()
    fetch_2026(refresh_schedule=arguments.refresh_schedule)
