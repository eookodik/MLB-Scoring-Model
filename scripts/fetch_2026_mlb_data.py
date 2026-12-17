"""Fetch and cache 2026 MLB regular-season games and official boxscores."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from common import CACHE, DATA, ROOT, StatsApi, read_frame, read_json, write_frame, write_json

NY = ZoneInfo("America/New_York")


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


def _starter_id(team: dict, probable: dict | None) -> int | None:
    if probable and probable.get("id"):
        return probable["id"]
    for player in team.get("players", {}).values():
        pitching = player.get("stats", {}).get("pitching", {})
        if float(pitching.get("gamesStarted", 0) or 0) > 0:
            return player.get("person", {}).get("id")
    return None


def _lineup(team: dict) -> list[int]:
    ordered = []
    for player in team.get("players", {}).values():
        order = player.get("battingOrder")
        person_id = player.get("person", {}).get("id")
        if order and person_id:
            ordered.append((int(order), person_id))
    return [person_id for _, person_id in sorted(ordered)[:9]]


def _weather(game_data: dict) -> dict:
    weather = game_data.get("weather", {})
    venue = game_data.get("venue", {})
    roof = str(venue.get("roofType", "") or "")
    condition = weather.get("condition", "")
    closed = any(word in (roof + " " + condition).lower() for word in ("dome", "closed", "retractable closed"))
    return {
        "temp": weather.get("temp"),
        "wind": weather.get("wind", ""),
        "condition": condition,
        "roof_status": roof,
        "closed_roof": closed,
    }


def parse_live_feed(game_pk: int, payload: dict) -> tuple[dict, list[dict]]:
    game_data = payload.get("gameData", {})
    live = payload.get("liveData", {})
    boxscore = live.get("boxscore", {}).get("teams", {})
    teams = game_data.get("teams", {})
    away_box = boxscore.get("away", {})
    home_box = boxscore.get("home", {})
    info = {
        "game_pk": game_pk,
        **_weather(game_data),
        "away_sp_id": _starter_id(away_box, teams.get("away", {}).get("probablePitcher")),
        "home_sp_id": _starter_id(home_box, teams.get("home", {}).get("probablePitcher")),
        "away_lineup_ids": ",".join(map(str, _lineup(away_box))),
        "home_lineup_ids": ",".join(map(str, _lineup(home_box))),
    }
    stats_rows = []
    for side in ("away", "home"):
        team_box = boxscore.get(side, {})
        team_id = teams.get(side, {}).get("id")
        pitcher_id = info[f"{side}_sp_id"]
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
                            "BB": "baseOnBalls", "HBP": "hitByPitch", "SO": "strikeOuts",
                            "SF": "sacFlies", "R": "runs",
                        }.items()},
                    }
                )
            if pitching:
                stats_rows.append(
                    {
                        "game_pk": game_pk, "team_id": team_id, "side": side,
                        "player_id": player_id, "player_name": person.get("fullName"),
                        "role": "starter" if player_id == pitcher_id else "reliever",
                        "is_starter": player_id == pitcher_id,
                        "IP": _number(pitching.get("inningsPitched")),
                        "ER": _number(pitching.get("earnedRuns")),
                        "R": _number(pitching.get("runs")),
                        "H": _number(pitching.get("hits")),
                        "BB": _number(pitching.get("baseOnBalls")),
                        "SO": _number(pitching.get("strikeOuts")),
                        "HR": _number(pitching.get("homeRuns")),
                        "pitches": _number(pitching.get("numberOfPitches")),
                        "HBP": _number(pitching.get("hitBatsmen")),
                    }
                )
    return info, stats_rows


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def fetch_transactions(api: StatsApi) -> list[dict]:
    payload = api.endpoint(
        "transactions",
        {"startDate": "2026-03-01", "endDate": "2026-10-01", "sportId": 1},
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
                    "team_id": item.get("fromTeam", item.get("toTeam", {})).get("id"),
                    "description": item.get("description", item.get("typeDesc", "")),
                    "il_event": "activation" if "activat" in text else "placement",
                }
            )
    return records


def fetch_2026(refresh_schedule: bool = False) -> None:
    api = StatsApi()
    schedule_stem = CACHE / "schedule_2026"
    games = read_frame(schedule_stem)
    if games.empty or refresh_schedule:
        payload = api.endpoint(
            "schedule",
            {"sportId": 1, "season": 2026, "gameType": "R", "hydrate": "team,venue,linescore"},
        )
        games = pd.DataFrame(parse_schedule(payload))
        write_frame(games, schedule_stem)
    if games.empty:
        print("No 2026 regular-season games are currently available.")
        return

    feeds_dir = CACHE / "live_feed"
    details_rows, stats_rows = [], []
    for row in games.to_dict("records"):
        game_pk = int(row["game_pk"])
        if row.get("game_status") != "Final":
            continue
        feed_path = feeds_dir / f"{game_pk}.json"
        feed = read_json(feed_path)
        if feed is None:
            feed = api.get(f"https://statsapi.mlb.com/api/v1.1/game/{game_pk}/feed/live")
            write_json(feed_path, feed)
        details, player_stats = parse_live_feed(game_pk, feed)
        details_rows.append(details)
        for item in player_stats:
            item["game_date"] = row["game_date"]
            stats_rows.append(item)

    write_frame(pd.DataFrame(details_rows), CACHE / "game_details_2026")
    write_frame(pd.DataFrame(stats_rows), CACHE / "player_game_stats_2026")
    transactions_path = CACHE / "transactions_2026.json"
    transactions = read_json(transactions_path)
    if transactions is None:
        transactions = {"transactions": fetch_transactions(api)}
        write_json(transactions_path, transactions)
    write_frame(pd.DataFrame(transactions["transactions"]), CACHE / "transactions_2026")
    write_frame(games, DATA / "games_2026")
    print(f"Cached {len(games)} schedule rows and {len(details_rows)} completed game feeds.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-schedule", action="store_true", help="refresh the schedule cache")
    arguments = parser.parse_args()
    fetch_2026(refresh_schedule=arguments.refresh_schedule)
