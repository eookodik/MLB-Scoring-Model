import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import fetch_2026_mlb_data as mlb
import fetch_2026_sbr_odds as sbr
from common import api_session, read_json


def schedule_game(pk, start, away="Athletics", home="New York Yankees"):
    return {"game_pk": pk, "game_date": start, "away_team": away, "home_team": home, "game_status": "Final"}


def espn_game(start, views):
    return {"date": start, "status": {"type": {"completed": True}},
            "competitions": [{"competitors": [
                {"homeAway": "away", "team": {"abbreviation": "ATH"}},
                {"homeAway": "home", "team": {"abbreviation": "NYY"}},
            ], "odds": views}]}


def book(name, total, price=-110):
    return {"provider": {"name": name}, "openOverUnder": total + 0.5,
            "overUnder": total, "overOdds": price, "underOdds": -115}


class FetcherTests(unittest.TestCase):
    def test_espn_sportsbook_priority_and_prices(self):
        row = espn_game("2026-04-01T17:00:00Z", [book("consensus", 9), book("ESPN BET", 8, 105)])
        line = sbr.select_line(row)
        self.assertEqual(line, {"open_total": 8.5, "close_total": 8, "over_odds": 105, "under_odds": -115})
        row["competitions"][0]["odds"][1]["close"] = {"over": {"american": "+120"}, "under": {"american": "-130"}}
        line = sbr.select_line(row)
        self.assertEqual((line["over_odds"], line["under_odds"]), (120, -130))
        self.assertIsNone(sbr.select_line(espn_game("", [book("numberfire", 8)])))

    def test_doubleheaders_match_by_start_time_and_reject_ambiguity(self):
        games = [schedule_game(1, "2026-04-01T13:00:00-04:00"),
                 schedule_game(2, "2026-04-01T19:00:00-04:00")]
        rows = [espn_game("2026-04-01T23:00:00Z", [book("ESPN BET", 9)]),
                espn_game("2026-04-01T17:00:00Z", [book("consensus", 8)])]
        result = {row["game_pk"]: row for row in sbr.match_games(games, rows)}
        self.assertEqual(result[1]["close_total"], 8)
        self.assertEqual(result[2]["close_total"], 9)
        self.assertEqual(result[1]["away_team"], "Athletics")
        games[1]["game_date"] = games[0]["game_date"]
        self.assertEqual(sbr.match_games(games, rows), [])

    def test_espn_cached_date_does_not_request_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "espn_totals_2026" / "2026-04-01.json"
            path.parent.mkdir()
            path.write_text('{"events":[{"test":true}]}')
            with patch.object(sbr, "CACHE", Path(tmp)), patch.object(sbr, "StatsApi", side_effect=AssertionError):
                self.assertEqual(sbr.fetch_date("2026-04-01", True)[1], [{"test": True}])

    def test_espn_caches_complete_slate_but_not_missing_odds(self):
        row = espn_game("2026-04-01T17:00:00Z", [])
        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "CACHE", Path(tmp)), \
             patch.object(sbr._worker, "api", create=True) as api:
            path = Path(tmp) / "espn_totals_2026" / "2026-04-01.json"
            api.get.return_value = {"events": [row]}
            _, rows = sbr.fetch_date("2026-04-01", True)
            self.assertIsNone(read_json(path))
            row["competitions"][0]["odds"] = [book("ESPN BET", 8)]
            _, rows = sbr.fetch_date("2026-04-01", True)
            self.assertEqual(read_json(path)["events"], rows)
            api.get.assert_called_with(sbr.URL, {"dates": "20260401", "limit": 100})

    def test_espn_saves_other_dates_when_one_date_fails(self):
        games = [schedule_game(1, "2026-04-01T17:00:00Z"),
                 schedule_game(2, "2026-04-02T17:00:00Z")]
        row = espn_game("2026-04-01T17:00:00Z", [book("ESPN BET", 8)])

        def fetch(date, cacheable):
            if date == "2026-04-02":
                raise ValueError("unrecognized page")
            return date, [row]

        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "DATA", Path(tmp)), \
             patch.object(sbr, "fetch_date", side_effect=fetch), \
             patch.object(sbr, "START", "2026-04-01"), patch.object(sbr, "END", "2026-04-02"):
            pd.DataFrame(games).to_csv(Path(tmp) / "games_2026.csv", index=False)
            with self.assertRaises(RuntimeError):
                sbr.main()
            odds = pd.read_csv(Path(tmp) / "historical_odds_2026.csv")
            self.assertEqual(odds["game_pk"].tolist(), [1])
            self.assertEqual(odds["close_total"].tolist(), [8])

    def test_espn_fetches_dates_without_scheduled_games(self):
        games = [schedule_game(1, "2026-04-02T17:00:00Z")]
        calls = []

        def fetch(day, cacheable):
            calls.append(day)
            return day, [espn_game("2026-04-02T17:00:00Z", [book("consensus", 8)])] if day == "2026-04-02" else []

        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "DATA", Path(tmp)), \
             patch.object(sbr, "fetch_date", side_effect=fetch), \
             patch.object(sbr, "START", "2026-04-01"), patch.object(sbr, "END", "2026-04-03"):
            pd.DataFrame(games).to_csv(Path(tmp) / "games_2026.csv", index=False)
            sbr.main()
            self.assertEqual(sorted(calls), ["2026-04-01", "2026-04-02", "2026-04-03"])

    def test_processed_game_cache_is_reused_and_invalidated_by_start_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            row = schedule_game(1, "2026-04-01T13:00:00-04:00")
            result_path = cache / "processed_games_2026" / "1.json"
            result_path.parent.mkdir()
            stats = [{"side": side, "role": role, "player_id": player}
                     for side in ("away", "home")
                     for role, player in [("starter", 10)] + [("batter", i) for i in range(1, 10)]]
            result_path.write_text(json.dumps({"version": 2, "game_date": row["game_date"],
                                               "details": {"stats_complete": True, "away_sp_id": 1, "home_sp_id": 2,
                                                           "away_lineup_ids": "1,2,3,4,5,6,7,8,9",
                                                           "home_lineup_ids": "1,2,3,4,5,6,7,8,9"}, "stats": stats}))
            with patch.object(mlb, "CACHE", cache):
                self.assertEqual(mlb.fetch_game(row, False)["game_date"], row["game_date"])
                row["game_date"] = "2026-04-01T14:00:00-04:00"
                with patch.object(mlb._worker, "api", create=True) as api:
                    api.get.return_value = {}
                    result = mlb.fetch_game(row, False)
                self.assertEqual(result["game_date"], row["game_date"])
                self.assertEqual(read_json(result_path)["game_date"], row["game_date"])

    def test_old_cache_is_reprocessed_with_final_boxscore_fallback(self):
        row = schedule_game(1, "2026-04-02T13:00:00-04:00")
        teams = {}
        for side, base in (("away", 100), ("home", 200)):
            players = {f"ID{base + i}": {
                "person": {"id": base + i}, "battingOrder": str(i * 100),
                "stats": {"batting": {"atBats": 4, "hits": 1}},
            } for i in range(1, 10)}
            players[f"ID{base}"] = {"person": {"id": base}, "stats": {
                "pitching": {"gamesStarted": 1, "inningsPitched": "5.0"}}}
            teams[side] = {"players": players}
        feed = {
            "gameData": {"status": {"abstractGameState": "Final"},
                         "teams": {"away": {"id": 110}, "home": {"id": 111}}},
            "liveData": {"boxscore": {"teams": teams}, "plays": {"allPlays": [
                {"about": {"endTime": "2026-04-02T20:00:00Z"}}]}},
        }
        with tempfile.TemporaryDirectory() as tmp, patch.object(mlb, "CACHE", Path(tmp)), \
             patch.object(mlb._worker, "api", create=True) as api, \
             patch.object(mlb, "fetch_snapshot", return_value={}):
            path = Path(tmp) / "processed_games_2026" / "1.json"
            path.parent.mkdir()
            path.write_text(json.dumps({"version": 1, "game_date": row["game_date"], "details": {}, "stats": []}))
            api.get.return_value = feed
            result = mlb.fetch_game(row, False)
            details = result["details"]
            self.assertEqual(details["away_sp_id"], 100)
            self.assertEqual(details["home_lineup_ids"], ",".join(str(i) for i in range(201, 210)))
            self.assertTrue(details["identity_retrospective"])
            self.assertTrue(details["stats_complete"])
            self.assertFalse(details["stats_verified"])
            self.assertEqual(details["completed_at"], "2026-04-02T20:30:00+00:00")
            self.assertEqual(len(result["stats"]), 20)
            self.assertEqual(read_json(path)["version"], 2)

    def test_incremental_checkpoints_after_500_games(self):
        games = [{"game_pk": i, "game_date": "2026-04-01T13:00:00-04:00", "game_status": "Final"}
                 for i in range(1, 502)]
        results = [{"game_date": g["game_date"], "details": {"game_pk": g["game_pk"]}, "stats": []} for g in games]
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mlb, "CACHE", Path(tmp) / "cache"), patch.object(mlb, "DATA", Path(tmp)), \
             patch.object(mlb, "StatsApi") as api, patch.object(mlb, "parse_schedule", return_value=games), \
             patch.object(mlb, "fetch_game", side_effect=results), patch.object(mlb, "fetch_transactions", return_value=[]), \
             patch.object(mlb, "write_checkpoint", wraps=mlb.write_checkpoint) as checkpoint:
            api.return_value.endpoint.return_value = {}
            mlb.fetch_2026()
            self.assertEqual(checkpoint.call_count, 2)
            self.assertEqual(len(pd.read_csv(Path(tmp) / "cache" / "game_details_2026.csv")), 501)

    def test_duplicate_schedule_and_checkpoint_rows_are_not_written(self):
        games = [schedule_game(1, "2026-04-01T13:00:00-04:00"),
                 schedule_game(1, "2026-04-01T14:00:00-04:00")]
        stat = {"game_pk": 1, "game_date": games[-1]["game_date"], "player_id": 10,
                "side": "away", "role": "starter", "IP": "5.0"}
        stats = [dict(stat, IP="1.0"), stat, dict(stat, role="batter"),
                 dict(stat, side="home")]
        result = {"details": {"game_pk": 1, "snapshot_valid": True}, "stats": stats}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(mlb, "CACHE", Path(tmp) / "cache"), patch.object(mlb, "DATA", Path(tmp)), \
             patch.object(mlb, "StatsApi"), patch.object(mlb, "parse_schedule", return_value=games), \
             patch.object(mlb, "fetch_game", return_value=result) as fetch, \
             patch.object(mlb, "fetch_transactions", return_value=[]):
            mlb.fetch_2026()
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(fetch.call_args.args[0]["game_date"], games[-1]["game_date"])
            for path in (Path(tmp) / "games_2026.csv", Path(tmp) / "cache" / "schedule_2026.csv"):
                self.assertEqual(pd.read_csv(path)["game_date"].tolist(), [games[-1]["game_date"]])
            mlb.write_checkpoint([{"details": {"game_pk": 1, "snapshot_valid": False}, "stats": []}, result])
            details = pd.read_csv(Path(tmp) / "cache" / "game_details_2026.csv")
            saved_stats = pd.read_csv(Path(tmp) / "cache" / "player_game_stats_2026.csv")
            self.assertEqual(details["snapshot_valid"].tolist(), [True])
            self.assertEqual(len(saved_stats), 3)
            self.assertEqual(saved_stats[(saved_stats["side"] == "away") &
                                         (saved_stats["role"] == "starter")]["IP"].tolist(), [5.0])

    def test_http_retry_includes_rate_limit_and_server_errors(self):
        retry = api_session().get_adapter("https://").max_retries
        self.assertTrue(retry.is_retry("GET", 429))
        self.assertTrue(retry.is_retry("GET", 503))


if __name__ == "__main__":
    unittest.main()
