import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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

    def test_sbr_html_table_fallback_and_empty_table(self):
        headers = "<tr><th>Away team</th><th>Home team</th><th>Sportsbook</th><th>Open total</th>" \
                  "<th>Close total</th><th>Over odds</th><th>Under odds</th></tr>"
        rows = "<tr><td>Oakland Athletics</td><td>New York Yankees</td><td>FanDuel</td>" \
               "<td>8.5</td><td>8</td><td>+105</td><td>-115</td></tr>"
        parsed = sbr.parse_sbr(f"<table>{headers}{rows}</table>")
        matches = sbr.match_games([schedule_game(1, "2026-04-01T17:00:00Z")], parsed)
        self.assertEqual(matches[0]["open_total"], 8.5)
        self.assertEqual(matches[0]["close_total"], 8)
        self.assertEqual(matches[0]["over_odds"], 105)
        self.assertEqual(matches[0]["under_odds"], -115)
        self.assertEqual(sbr.parse_sbr(f"<table>{headers}</table>"), [])

    def test_sbr_empty_date_is_warned_and_not_cached_with_browser_headers(self):
        payload = {"props": {"pageProps": {"oddsTables": [{"oddsTableModel": {"gameRows": []}}]}}}
        response = SimpleNamespace(text='<script id="__NEXT_DATA__">' + json.dumps(payload) + "</script>",
                                   raise_for_status=lambda: None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "CACHE", Path(tmp)), \
             patch.object(sbr._worker, "api", create=True) as api, patch("builtins.print") as output:
            api.min_interval, api.last_request = 0, 0
            api.session.get.return_value = response
            self.assertEqual(sbr.fetch_date("2026-03-25", True), ("2026-03-25", []))
            output.assert_called_with("Warning: 0 SBR rows for 2026-03-25", flush=True)
            self.assertIsNone(read_json(Path(tmp) / "sbr_totals_2026" / "2026-03-25.json"))
            self.assertEqual(api.session.get.call_args.kwargs["headers"], sbr.HEADERS)
            self.assertEqual(api.session.get.call_args.kwargs["params"], {"date": "2026-03-25"})

    def test_sbr_retries_empty_cache_and_reads_nested_rows(self):
        row = sbr_game("2026-04-01T17:00:00Z", [])
        row["odds"] = {"totals": [book("FanDuel", 8)]}
        payload = {"props": {"pageProps": {"dehydratedState": {"queries": [
            {"state": {"data": {"oddsTableModel": {"gameRows": [row]}}}}
        ]}}}}
        response = SimpleNamespace(text='<script id="__NEXT_DATA__">' + json.dumps(payload) + "</script>",
                                   raise_for_status=lambda: None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "CACHE", Path(tmp)), \
             patch.object(sbr._worker, "api", create=True) as api:
            path = Path(tmp) / "sbr_totals_2026" / "2026-04-01.json"
            path.parent.mkdir()
            path.write_text('{"games":[]}')
            api.min_interval, api.last_request = 0, 0
            api.session.get.return_value = response
            _, rows = sbr.fetch_date("2026-04-01", True)
            self.assertEqual(sbr.select_line(rows[0])["close_total"], 8)
            self.assertEqual(read_json(path)["games"], [row])

    def test_sbr_saves_other_dates_when_one_date_fails(self):
        games = [schedule_game(1, "2026-04-01T17:00:00Z"),
                 schedule_game(2, "2026-04-02T17:00:00Z")]
        row = sbr_game("2026-04-01T17:00:00Z", [book("fanduel", 8)])

        def fetch(date, cacheable):
            if date == "2026-04-02":
                raise ValueError("unrecognized page")
            return date, [row]

        with tempfile.TemporaryDirectory() as tmp, patch.object(sbr, "DATA", Path(tmp)), \
             patch.object(sbr, "fetch_date", side_effect=fetch):
            pd.DataFrame(games).to_csv(Path(tmp) / "games_2026.csv", index=False)
            with self.assertRaises(RuntimeError):
                sbr.main()
            odds = pd.read_csv(Path(tmp) / "historical_odds_2026.csv")
            self.assertEqual(odds["game_pk"].tolist(), [1])
            self.assertEqual(odds["close_total"].tolist(), [8])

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
