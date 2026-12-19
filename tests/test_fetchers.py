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


def sbr_game(start, views):
    return {"gameView": {"startDate": start, "awayTeam": {"fullName": "Oakland Athletics"},
                         "homeTeam": {"fullName": "New York Yankees"}}, "oddsViews": views}


def book(name, total, price=-110):
    return {"sportsbook": name, "openingLine": {"total": total + 0.5},
            "currentLine": {"total": total, "overOdds": price, "underOdds": -115}}


class FetcherTests(unittest.TestCase):
    def test_sbr_parser_and_sportsbook_priority(self):
        row = sbr_game("2026-04-01T17:00:00Z", [book("draftkings", 9), book("FanDuel", 8, 105)])
        payload = {"props": {"pageProps": {"oddsTables": [{"oddsTableModel": {"gameRows": [row]}}]}}}
        html = '<script type="application/json" id="__NEXT_DATA__">' + json.dumps(payload) + "</script>"
        parsed = sbr.parse_sbr(html)
        line = sbr.select_line(parsed[0])
        self.assertEqual(line, {"open_total": 8.5, "close_total": 8, "over_odds": 105, "under_odds": -115})
        with self.assertRaises(ValueError):
            sbr.parse_sbr("<html>blocked</html>")

    def test_doubleheaders_match_by_start_time_and_reject_ambiguity(self):
        games = [schedule_game(1, "2026-04-01T13:00:00-04:00"),
                 schedule_game(2, "2026-04-01T19:00:00-04:00")]
        rows = [sbr_game("2026-04-01T23:00:00Z", [book("betmgm", 9)]),
                sbr_game("2026-04-01T17:00:00Z", [book("consensus", 8)])]
        result = {row["game_pk"]: row for row in sbr.match_games(games, rows)}
        self.assertEqual(result[1]["close_total"], 8)
        self.assertEqual(result[2]["close_total"], 9)
        self.assertEqual(result[1]["away_team"], "Athletics")
        games[1]["game_date"] = games[0]["game_date"]
        self.assertEqual(sbr.match_games(games, rows), [])

    def test_sbr_cached_date_does_not_request_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sbr_totals_2026" / "2026-04-01.json"
            path.parent.mkdir()
            path.write_text('{"games":[{"test":true}]}')
            with patch.object(sbr, "CACHE", Path(tmp)), patch.object(sbr, "StatsApi", side_effect=AssertionError):
                self.assertEqual(sbr.fetch_date("2026-04-01", True)[1], [{"test": True}])

    def test_processed_game_cache_is_reused_and_invalidated_by_start_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            row = schedule_game(1, "2026-04-01T13:00:00-04:00")
            result_path = cache / "processed_games_2026" / "1.json"
            result_path.parent.mkdir()
            result_path.write_text(json.dumps({"version": 1, "game_date": row["game_date"], "details": {}, "stats": []}))
            with patch.object(mlb, "CACHE", cache):
                self.assertEqual(mlb.fetch_game(row, False)["game_date"], row["game_date"])
                row["game_date"] = "2026-04-01T14:00:00-04:00"
                with patch.object(mlb._worker, "api", create=True) as api:
                    api.get.return_value = {}
                    result = mlb.fetch_game(row, False)
                self.assertEqual(result["game_date"], row["game_date"])
                self.assertEqual(read_json(result_path)["game_date"], row["game_date"])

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

    def test_http_retry_includes_rate_limit_and_server_errors(self):
        retry = api_session().get_adapter("https://").max_retries
        self.assertTrue(retry.is_retry("GET", 429))
        self.assertTrue(retry.is_retry("GET", 503))


if __name__ == "__main__":
    unittest.main()
