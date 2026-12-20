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


def espn_game(start, event_id="1"):
    return {"id": event_id, "date": start, "status": {"type": {"completed": True}},
            "competitions": [{"competitors": [
                {"homeAway": "away", "team": {"abbreviation": "ATH"}},
                {"homeAway": "home", "team": {"abbreviation": "NYY"}},
            ]}]}


def book(name, total, price=-110):
    return {"provider": {"name": name}, "openOverUnder": total + 0.5,
            "overUnder": total, "overOdds": price, "underOdds": -115}


class FetcherTests(unittest.TestCase):
    def test_espn_sportsbook_priority_and_prices(self):
        payload = {"items": [book("consensus", 9), book("DraftKings", 8.5), book("ESPN BET", 8, 105)]}
        payload["items"][2]["openOdds"] = {"overUnder": 7.5}
        line = sbr.select_line(payload)
        self.assertEqual(line, {"open_total": 7.5, "close_total": 8, "over_odds": 105, "under_odds": -115})
        payload["items"][2]["close"] = {"over": {"american": "+120"}, "under": {"american": "-130"}}
        line = sbr.select_line(payload)
        self.assertEqual((line["over_odds"], line["under_odds"]), (120, -130))
        self.assertEqual(sbr.select_line({"items": [book("consensus", 9), book("DraftKings", 8)]})["close_total"], 8)
        self.assertEqual(sbr.select_line({"items": [{"provider": {"name": "other"}, "overUnder": 8}]}),
                         {"open_total": None, "close_total": 8, "over_odds": -110, "under_odds": -110})
        self.assertIsNone(sbr.select_line({"items": [{"overUnder": None}]}))
        with patch("builtins.print") as warning:
            line = sbr.select_line({"items": [{"overUnder": 8, "overOdds": "invalid"}]})
            self.assertIsNone(line["over_odds"])
            self.assertEqual(line["under_odds"], -110)
            warning.assert_called_once()

    def test_doubleheaders_match_by_start_time_and_reject_ambiguity(self):
        games = [schedule_game(1, "2026-04-01T13:00:00-04:00"),
                 schedule_game(2, "2026-04-01T19:00:00-04:00")]
        rows = [espn_game("2026-04-01T23:00:00Z", "2"),
                espn_game("2026-04-01T17:00:00Z", "1")]
        lines = {event_id: sbr.select_line({"items": [book("ESPN BET", value)]})
                 for event_id, value in (("1", 8), ("2", 9))}
        result = {row["game_pk"]: row for row in sbr.match_games(games, rows, lines)}
        self.assertEqual(result[1]["close_total"], 8)
        self.assertEqual(result[2]["close_total"], 9)
        self.assertEqual(result[1]["away_team"], "Athletics")
        games[1]["game_date"] = games[0]["game_date"]
        self.assertEqual(sbr.match_games(games, rows, lines), [])

    def test_espn_cached_date_does_not_request_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "espn_totals_2026" / "2026-04-01.json"
            path.parent.mkdir()
            path.write_text('{"events":[{"test":true}]}')
            with patch.object(sbr, "CACHE", Path(tmp)), patch.object(sbr, "StatsApi", side_effect=AssertionError):
                self.assertEqual(sbr.fetch_date("2026-04-01", True)[1], [{"test": True}])

    def test_espn_caches_complete_slate_without_scoreboard_odds(self):
        row = espn_game("2026-04-01T17:00:00Z")
        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "CACHE", Path(tmp)), \
             patch.object(sbr._worker, "api", create=True) as api:
            path = Path(tmp) / "espn_totals_2026" / "2026-04-01.json"
            api.get.return_value = {"events": [row]}
            _, rows = sbr.fetch_date("2026-04-01", True)
            self.assertEqual(read_json(path)["events"], rows)
            api.get.assert_called_with(sbr.URL, {"dates": "20260401", "limit": 100})

    def test_core_odds_cache_retries_empty_and_paginates(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "CACHE", Path(tmp)), \
             patch.object(sbr._worker, "api", create=True) as api:
            path = Path(tmp) / "espn_core_odds_2026" / "123.json"
            api.get.return_value = {"items": []}
            self.assertEqual(sbr.fetch_odds("123", True)["items"], [])
            self.assertIsNone(read_json(path))
            api.get.side_effect = [{"items": [book("other", 9)], "pageCount": 2},
                                   {"items": [book("DraftKings", 8)]}]
            payload = sbr.fetch_odds("123", True)
            self.assertEqual(sbr.select_line(payload)["close_total"], 8)
            self.assertEqual(read_json(path), payload)
            api.get.side_effect = AssertionError("cache should avoid network")
            self.assertEqual(sbr.fetch_odds("123", True), payload)
            with self.assertRaises(AssertionError):
                sbr.fetch_odds("123", False)

    def test_espn_saves_other_dates_when_one_date_fails(self):
        games = [schedule_game(1, "2026-04-01T17:00:00Z"),
                 schedule_game(2, "2026-04-02T17:00:00Z")]
        row = espn_game("2026-04-01T17:00:00Z")

        def fetch(date, cacheable):
            if date == "2026-04-02":
                raise ValueError("unrecognized page")
            return date, [row]

        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "DATA", Path(tmp)), \
             patch.object(sbr, "fetch_date", side_effect=fetch), \
             patch.object(sbr, "fetch_odds", return_value={"items": [book("ESPN BET", 8)]}), \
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
            return day, [espn_game("2026-04-02T17:00:00Z")] if day == "2026-04-02" else []

        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "DATA", Path(tmp)), \
             patch.object(sbr, "fetch_date", side_effect=fetch), \
             patch.object(sbr, "fetch_odds", return_value={"items": [book("consensus", 8)]}), \
             patch.object(sbr, "START", "2026-04-01"), patch.object(sbr, "END", "2026-04-03"):
            pd.DataFrame(games).to_csv(Path(tmp) / "games_2026.csv", index=False)
            sbr.main()
            self.assertEqual(sorted(calls), ["2026-04-01", "2026-04-02", "2026-04-03"])

    def test_espn_zero_odds_warns_and_preserves_existing_rows(self):
        games = [schedule_game(1, "2026-04-01T17:00:00Z"), schedule_game(2, "2026-04-02T17:00:00Z")]
        def fetch(day, cacheable):
            return day, [espn_game(day + "T17:00:00Z", "1" if day.endswith("01") else "2")]
        def odds(event_id, cacheable):
            return {"items": [] if event_id == "1" else [book("DraftKings", 8)]}

        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "DATA", Path(tmp)), \
             patch.object(sbr, "fetch_date", side_effect=fetch), patch.object(sbr, "fetch_odds", side_effect=odds), \
             patch.object(sbr, "START", "2026-04-01"), patch.object(sbr, "END", "2026-04-02"), \
             patch("builtins.print") as output:
            pd.DataFrame(games).to_csv(Path(tmp) / "games_2026.csv", index=False)
            pd.DataFrame([{"game_pk": 1, "date": "2026-04-01", "away_team": "Athletics",
                           "home_team": "New York Yankees", "close_total": 9}],
                         columns=sbr.COLUMNS).to_csv(Path(tmp) / "historical_odds_2026.csv", index=False)
            sbr.main()
            saved = pd.read_csv(Path(tmp) / "historical_odds_2026.csv")
            self.assertEqual(saved["close_total"].tolist(), [9, 8])
            messages = " ".join(str(call) for call in output.call_args_list)
            self.assertIn("no ESPN odds available for 2026-04-01", messages)
            self.assertIn("Queried 2 games; matched 1 games", messages)

    def test_processed_game_cache_is_reused_and_invalidated_by_start_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            row = schedule_game(1, "2026-04-01T13:00:00-04:00")
            result_path = cache / "processed_games_2026" / "1.json"
            result_path.parent.mkdir()
            stats = [{"side": side, "role": role, "player_id": player}
                     for side in ("away", "home")
                     for role, player in [("starter", 10)] + [("batter", i) for i in range(1, 10)]]
            result_path.write_text(json.dumps({"version": 3, "game_date": row["game_date"],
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
            self.assertEqual(read_json(path)["version"], 3)

    def test_complete_v2_cache_fetches_weather_once(self):
        row = schedule_game(1, "2026-04-01T13:00:00-04:00")
        stats = [{"side": side, "role": role, "player_id": player}
                 for side in ("away", "home")
                 for role, player in [("starter", 10)] + [("batter", i) for i in range(1, 10)]]
        details = {"game_pk": 1, "stats_complete": True, "away_sp_id": 1, "home_sp_id": 2,
                   "away_lineup_ids": "1,2,3,4,5,6,7,8,9", "home_lineup_ids": "1,2,3,4,5,6,7,8,9",
                   "temp": None, "wind": ""}
        feed = {"gameData": {"status": {"abstractGameState": "Final"},
                             "weather": {"temp": "75", "wind": "12 mph, L To R"}},
                "liveData": {"boxscore": {"teams": {}}}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(mlb, "CACHE", Path(tmp)), \
             patch.object(mlb._worker, "api", create=True) as api:
            path = Path(tmp) / "processed_games_2026" / "1.json"
            path.parent.mkdir()
            path.write_text(json.dumps({"version": 2, "game_date": row["game_date"], "details": details, "stats": stats}))
            api.get.return_value = feed
            result = mlb.fetch_game(row, False)
            self.assertEqual(result["details"]["temp"], 75)
            self.assertEqual(result["details"]["weather_source"], "retrospective")
            self.assertEqual(mlb.fetch_game(row, False)["version"], 3)
            api.get.assert_called_once()

    def test_partial_checkpoint_preserves_other_cached_games(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(mlb, "CACHE", Path(tmp)):
            original = [{"details": {"game_pk": game}, "stats": [
                {"game_pk": game, "side": "away", "player_id": game, "role": "starter"}]}
                for game in (1, 2)]
            mlb.write_checkpoint(original)
            updated = [{"details": {"game_pk": 1, "temp": 75}, "stats": [
                {"game_pk": 1, "side": "away", "player_id": 10, "role": "starter"}]}]
            mlb.write_checkpoint(updated, preserve_previous=True)
            details = pd.read_csv(Path(tmp) / "game_details_2026.csv").set_index("game_pk")
            stats = pd.read_csv(Path(tmp) / "player_game_stats_2026.csv")
            self.assertEqual(set(details.index), {1, 2})
            self.assertEqual(details.loc[1, "temp"], 75)
            self.assertEqual(set(stats["player_id"]), {2, 10})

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
