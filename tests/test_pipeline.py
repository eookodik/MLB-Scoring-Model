import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from backtest_model import load_odds, predictions, write_report
from build_features import build_features, innings_outs, weather_adjustment
from fetch_2026_mlb_data import _lineup, _weather, enrich_from_final, parse_live_feed, parse_pregame_feed, parse_stat_snapshot
import backtest_model
import build_features as feature_script
from common import write_frame


class PipelineTests(unittest.TestCase):
    def test_snapshot_cutoff_and_order(self):
        players = {
            f"ID{i}": {"person": {"id": i}, "battingOrder": str(i * 100)}
            for i in range(1, 10)
        }
        players["sub"] = {"person": {"id": 99}, "battingOrder": "101"}
        self.assertEqual(_lineup({"players": players}), list(range(1, 10)))
        self.assertEqual(_lineup({"players": players, "battingOrder": [99] + list(range(2, 10))}),
                         list(range(1, 10)))
        feed = {
            "metaData": {"timeStamp": "20260401_184500"},
            "gameData": {"status": {"abstractGameState": "Preview"}, "probablePitchers": {"away": {"id": 10}}},
            "liveData": {"boxscore": {"teams": {"away": {"players": players}}}},
        }
        cutoff = datetime(2026, 4, 1, 18, 45, tzinfo=timezone.utc)
        info = parse_pregame_feed(1, feed, cutoff)
        self.assertTrue(info["snapshot_valid"])
        self.assertEqual(info["away_sp_id"], 10)
        self.assertEqual(info["away_lineup_ids"], "1,2,3,4,5,6,7,8,9")
        feed["metaData"]["timeStamp"] = "20260401_184501"
        self.assertFalse(parse_pregame_feed(1, feed, cutoff)["snapshot_valid"])
        feed["metaData"]["timeStamp"] = "20260401_184500"
        feed["gameData"]["status"]["abstractGameState"] = "Live"
        self.assertFalse(parse_pregame_feed(1, feed, cutoff)["snapshot_valid"])

    def test_final_snapshot_must_be_after_completion_and_final(self):
        feed = {"metaData": {"timeStamp": "20260402_020000"}, "gameData": {"status": {"abstractGameState": "Final"}}}
        cutoff = datetime(2026, 4, 2, 2, 30, tzinfo=timezone.utc)
        self.assertIsNotNone(parse_stat_snapshot(1, feed, "2026-04-02T01:59:00Z", cutoff)[0])
        self.assertIsNone(parse_stat_snapshot(1, feed, "2026-04-02T02:01:00Z", cutoff)[0])
        feed["gameData"]["status"]["abstractGameState"] = "Live"
        self.assertIsNone(parse_stat_snapshot(1, feed, "2026-04-02T01:59:00Z", cutoff)[0])
        self.assertEqual(innings_outs("5.2"), 17)
        with self.assertRaises(ValueError):
            innings_outs("5.3")

    def test_boxscore_distinguishes_starters_and_relievers(self):
        feed = {
            "gameData": {"teams": {"away": {"id": 110}, "home": {"id": 111}}},
            "liveData": {
                "plays": {"allPlays": [{"about": {"endTime": "2026-04-02T01:00:00Z"}}]},
                "boxscore": {"teams": {"away": {"players": {
                    "ID1": {"person": {"id": 1}, "stats": {"pitching": {"gamesStarted": 1, "inningsPitched": "5.2", "numberOfPitches": 90}}},
                    "ID2": {"person": {"id": 2}, "stats": {"pitching": {"gamesStarted": 0, "inningsPitched": "1.1", "numberOfPitches": 22}}},
                    "ID3": {"person": {"id": 3}, "stats": {"batting": {"atBats": 4, "hits": 2}}},
                }}}},
            },
        }
        completion, rows = parse_live_feed(123, feed)
        self.assertEqual(completion, "2026-04-02T01:00:00Z")
        self.assertEqual([row["role"] for row in rows], ["starter", "reliever", "batter"])
        self.assertEqual(rows[0]["IP"], "5.2")
        self.assertEqual(rows[1]["pitches"], 22)

    def fixtures(self):
        games, details, stats = [], [], []
        for game_id, day in ((1, "01"), (2, "02"), (3, "03")):
            games.append({"game_pk": game_id, "game_date": f"2026-04-{day}T19:00:00-04:00",
                          "away_team": "Away", "home_team": "Home", "away_team_id": 110,
                          "home_team_id": 111, "game_status": "Final", "total_runs": 10})
            # The second game is suspended and does not become final until after game 3.
            completed = f"2026-04-{day}T23:00:00Z" if game_id != 2 else "2026-04-04T23:00:00Z"
            details.append({"game_pk": game_id, "completed_at": completed, "snapshot_valid": True,
                            "game_completed_at": completed, "stats_complete": True, "stats_verified": True,
                            "away_sp_id": 20, "home_sp_id": 21,
                            "away_lineup_ids": ",".join(str(i) for i in range(1, 10)),
                            "home_lineup_ids": ",".join(str(i) for i in range(11, 20)),
                            "temp": 72, "wind": "10 mph, Out To CF", "closed_roof": False})
            for team, starter, hitters in ((110, 20, range(1, 10)), (111, 21, range(11, 20))):
                stats.append({"game_pk": game_id, "game_date": games[-1]["game_date"], "team_id": team,
                              "role": "starter", "player_id": starter, "IP": "5.2", "H": 4,
                              "BB": 1, "HBP": 0, "SO": 5, "HR": 1})
                stats.append({"game_pk": game_id, "game_date": games[-1]["game_date"], "team_id": team,
                              "role": "reliever", "player_id": starter + 100, "IP": "3.1", "H": 2,
                              "BB": 1, "HBP": 0, "SO": 3, "HR": 0, "pitches": 45})
                for hitter in hitters:
                    stats.append({"game_pk": game_id, "game_date": games[-1]["game_date"], "team_id": team,
                                  "role": "batter", "player_id": hitter, "AB": 4, "H": 1,
                                  "2B": 0, "3B": 0, "HR": 0, "BB": 0, "IBB": 0, "HBP": 0, "SF": 0})
        return pd.DataFrame(games), pd.DataFrame(details), pd.DataFrame(stats)

    def test_features_use_only_available_prior_dates(self):
        games, details, stats = self.fixtures()
        features = build_features(games, details, stats).set_index("game_pk")
        self.assertAlmostEqual(features.loc[3, "away_sp_season_ip"], 5 + 2 / 3)
        self.assertEqual(features.loc[3, "away_bullpen_3d_pitches"], 45)
        stats.loc[stats["game_pk"].isin([2, 3]), ["H", "HR"]] = 999
        changed = build_features(games, details, stats).set_index("game_pk")
        self.assertAlmostEqual(features.loc[3, "total_delta"], changed.loc[3, "total_delta"])
        self.assertTrue(features.loc[3, "features_ready"])
        details.loc[details["game_pk"] == 3, "home_lineup_ids"] = "1,2"
        row = build_features(games, details, stats).set_index("game_pk").loc[3]
        self.assertTrue(row["features_ready"])
        self.assertTrue(row["pregame_inputs_missing"])
        self.assertAlmostEqual(row["home_lineup_season_woba"], .312)

    def test_zero_history_and_missing_snapshots_use_priors_without_leakage(self):
        games, details, stats = self.fixtures()
        debut = build_features(games, details, stats).set_index("game_pk").loc[1]
        self.assertFalse(debut["pregame_inputs_missing"])
        self.assertAlmostEqual(debut["away_sp_season_fip"], 4.15)
        self.assertAlmostEqual(debut["away_lineup_season_woba"], .312)
        details.loc[0, "snapshot_valid"] = False
        details.loc[0, "temp"] = 100
        features = build_features(games, details, stats).set_index("game_pk")
        first = features.loc[1]
        self.assertTrue(first["pregame_inputs_missing"])
        self.assertAlmostEqual(first["away_sp_season_fip"], 4.15)
        self.assertAlmostEqual(first["away_sp_season_whip"], 1.28)
        self.assertAlmostEqual(first["away_lineup_14d_woba"], .312)
        self.assertAlmostEqual(first["away_bullpen_30d_fip"], 4.05)
        self.assertEqual(first["weather_factor"], 1.0)
        self.assertTrue(first["weather_missing"])
        odds = pd.DataFrame([{"game_pk": 1, "date": "2026-04-01", "away_team": "Away",
                              "home_team": "Home", "open_total": 8, "close_total": 8,
                              "over_odds": -110, "under_odds": -110}])
        self.assertTrue(predictions(features.reset_index(), odds).loc[0, "DATA_INCOMPLETE"])

    def test_missing_detail_row_still_has_projection(self):
        games, details, stats = self.fixtures()
        row = build_features(games, details.iloc[1:], stats).set_index("game_pk").loc[1]
        self.assertTrue(row["pregame_inputs_missing"])
        self.assertTrue(pd.notna(row["total_delta"]))

    def test_retrospective_identities_and_unverified_prior_stats_are_flagged(self):
        games, details, stats = self.fixtures()
        details.loc[0, "stats_verified"] = False
        details.loc[2, "snapshot_valid"] = False
        details.loc[2, "identity_retrospective"] = True
        row = build_features(games, details, stats).set_index("game_pk").loc[3]
        self.assertFalse(row["pregame_inputs_missing"])
        self.assertTrue(row["identity_retrospective"])
        self.assertTrue(row["history_incomplete"])
        self.assertAlmostEqual(row["away_sp_season_ip"], 5 + 2 / 3)
        self.assertNotEqual(row["away_lineup_season_woba"], .312)
        details.loc[0, "stats_verified"] = True
        features = build_features(games, details, stats)
        odds = pd.DataFrame([{"game_pk": 3, "date": "2026-04-03", "away_team": "Away",
                              "home_team": "Home", "open_total": 8, "close_total": 8,
                              "over_odds": -110, "under_odds": -110}])
        self.assertTrue(predictions(features, odds).set_index("game_pk").loc[3, "DATA_INCOMPLETE"])

    def test_early_season_flag_ends_after_fourteen_days(self):
        games, details, stats = self.fixtures()
        games.loc[2, "game_date"] = "2026-04-15T19:00:00-04:00"
        features = build_features(games, details, stats).set_index("game_pk")
        self.assertTrue(features.loc[1, "early_season_small_sample"])
        self.assertFalse(features.loc[3, "early_season_small_sample"])
        self.assertTrue(pd.notna(features.loc[3, "total_delta"]))

    def test_features_deduplicate_inputs_and_preserve_player_sides_and_roles(self):
        games, details, stats = self.fixtures()
        stats["side"] = stats["team_id"].map({110: "away", 111: "home"})
        extra = stats[(stats["game_pk"] == 1) & (stats["role"] == "reliever")].iloc[0].copy()
        extra["team_id"], extra["side"], extra["pitches"] = 111, "home", 30
        stats = pd.concat([stats, pd.DataFrame([extra])], ignore_index=True)
        expected = build_features(games, details, stats)

        old_game = games.iloc[[0]].copy()
        old_game["total_runs"] = 99
        old_detail = details.iloc[[0]].copy()
        old_detail["completed_at"] = None
        old_stat = stats.iloc[[1]].copy()
        old_stat["pitches"] = 999
        actual = build_features(
            pd.concat([old_game, games], ignore_index=True),
            pd.concat([old_detail, details], ignore_index=True),
            pd.concat([old_stat, stats], ignore_index=True),
        )
        pd.testing.assert_frame_equal(actual, expected)
        self.assertEqual(actual.set_index("game_pk").loc[3, "home_bullpen_3d_pitches"], 75)

    def test_market_tiers_pushes_steam_and_missing_odds(self):
        games, details, stats = self.fixtures()
        features = build_features(games, details, stats)
        features["total_delta"] = 0.30
        features["raw_total_delta"] = 0.30
        features["overextended"] = False
        features["bp_delta"] = 0.10
        features["wx_delta"] = 0.10
        features["high_wind_in"] = False
        features["early_season_small_sample"] = False
        odds = pd.DataFrame([
            {"game_pk": 1, "date": "2026-04-01", "away_team": "Away", "home_team": "Home",
             "open_total": 8.5, "close_total": 8.5, "over_odds": -110, "under_odds": -110},
            {"game_pk": 2, "date": "2026-04-02", "away_team": "Away", "home_team": "Home",
             "open_total": 9.0, "close_total": 8.5, "over_odds": 100, "under_odds": -110},
        ])
        result = predictions(features, odds).set_index("game_pk")
        self.assertEqual(result.loc[1, "tier"], "TOP PRIORITY")
        self.assertEqual(result.loc[1, "outcome"], "WIN")
        self.assertAlmostEqual(result.loc[1, "profit_units"], 100 / 110)
        self.assertEqual(result.loc[2, "tier"], "PASS")
        self.assertTrue(result.loc[2, "ANTI_STEAM"])
        self.assertEqual(result.loc[3, "tier"], "PASS")
        self.assertEqual(result.loc[3, "exclusion_reason"], "MISSING_CLOSE")
        features.loc[0, "total_runs"] = 8
        odds.loc[0, "close_total"] = 8.0
        odds.loc[0, "open_total"] = 8.0
        self.assertEqual(predictions(features, odds).loc[0, "outcome"], "PUSH")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "summary.md"
            write_report(predictions(features, odds), path)
            self.assertIn("| TOP PRIORITY | OVER |", path.read_text())
            self.assertIn("| STRONG LEAN | UNDER |", path.read_text())
            self.assertIn("Anchored model: MAE", path.read_text())
            self.assertIn("| 0.30–0.35 | OVER | 2 | 1-0-1 |", path.read_text())
            self.assertIn("| 2+ | OVER | 2 | 1-0-1 |", path.read_text())

    def test_empty_template_and_invalid_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "odds.csv"
            path.write_text("game_pk,date,away_team,home_team,open_total,close_total,over_odds,under_odds\n")
            odds = load_odds(path)
            games, details, stats = self.fixtures()
            self.assertTrue(predictions(build_features(games, details, stats), odds)["tier"].eq("PASS").all())
            path.write_text("game_pk,date,away_team,home_team,open_total,close_total,over_odds,under_odds\n1,,,,8,8,0,-110\n")
            with self.assertRaises(ValueError):
                load_odds(path)

    def test_file_pipeline_with_template_odds(self):
        games, details, stats = self.fixtures()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, cache = root / "data", root / "data" / "cache"
            write_frame(games, data / "games_2026")
            write_frame(details, cache / "game_details_2026")
            write_frame(stats, cache / "player_game_stats_2026")
            (data / "historical_odds_2026.csv").write_text(
                "game_pk,date,away_team,home_team,open_total,close_total,over_odds,under_odds\n"
                "1,2026-04-01,Away,Home,8.5,8.5,-110,-110\n"
            )
            with patch.object(feature_script, "DATA", data), patch.object(feature_script, "CACHE", cache):
                feature_script.main()
                with patch.object(feature_script, "build_features", side_effect=AssertionError("cache missed")):
                    feature_script.main()
                details.loc[0, "temp"] = 65
                write_frame(details, cache / "game_details_2026")
                with patch.object(feature_script, "build_features", wraps=build_features) as rebuild:
                    feature_script.main()
                    rebuild.assert_called_once()
            with patch.object(backtest_model, "DATA", data), patch.object(backtest_model, "ROOT", root):
                backtest_model.main()
            predictions_file = pd.read_csv(data / "backtest_predictions_2026.csv")
            self.assertEqual(len(predictions_file), 3)
            self.assertEqual(predictions_file["close_total"].notna().sum(), 1)
            self.assertTrue((root / "results" / "backtest_summary.md").exists())

    def test_missing_prior_snapshot_marks_workload_unknown(self):
        games, details, stats = self.fixtures()
        details.loc[0, "completed_at"] = None
        details.loc[0, "stats_complete"] = False
        row = build_features(games, details, stats).set_index("game_pk").loc[3]
        self.assertTrue(row["history_incomplete"])
        self.assertTrue(row["bullpen_workload_missing"])
        self.assertTrue(pd.isna(row["away_bullpen_3d_pitches"]))

    def test_component_baselines_fatigue_and_bounds(self):
        games, details, stats = self.fixtures()
        games["home_team_id"] = 112
        stats.loc[stats["team_id"] == 111, "team_id"] = 112
        details["wind"] = "0 mph"
        baseline = build_features(games, details, stats).set_index("game_pk").loc[1]
        for component in ("sp_delta", "lineup_delta", "bp_delta", "wx_delta", "total_delta"):
            self.assertAlmostEqual(baseline[component], 0)
        stats.loc[(stats["game_pk"] == 1) & (stats["role"] == "reliever"), "pitches"] = 175
        taxed = build_features(games, details, stats).set_index("game_pk").loc[3]
        self.assertTrue(taxed["bullpen_taxed"])
        self.assertAlmostEqual(taxed["bp_delta"], .2)
        stats.loc[(stats["game_pk"] == 1) & (stats["role"] == "reliever"), "pitches"] = 174
        self.assertFalse(build_features(games, details, stats).set_index("game_pk").loc[3, "bullpen_taxed"])
        stats.loc[stats["game_pk"] == 1, "HR"] = 1000
        details.loc[2, ["temp", "wind"]] = [110, "30 mph, Out To CF"]
        extreme = build_features(games, details, stats).set_index("game_pk").loc[3]
        self.assertAlmostEqual(extreme["sp_delta"], .22)
        self.assertAlmostEqual(extreme["lineup_delta"], .14)
        self.assertAlmostEqual(extreme["wx_delta"], .45)
        self.assertAlmostEqual(extreme["total_delta"], .34)
        self.assertTrue(extreme["overextended"])

    def test_wind_direction_and_roof(self):
        outward = weather_adjustment({"temp": 72, "wind": "16 mph, Out To CF"})
        inward = weather_adjustment({"temp": 72, "wind": "16 mph, In From LF"})
        self.assertGreater(outward[0], 1)
        self.assertLess(inward[0], 1)
        self.assertTrue(outward[2])
        self.assertFalse(inward[2])
        self.assertFalse(weather_adjustment({"temp": 72, "wind": "Calm"})[3])
        self.assertFalse(weather_adjustment({"temp": 72, "wind": "10 mph, L To R"})[3])
        self.assertTrue(weather_adjustment({"temp": 72, "wind": "16 mph"})[3])
        self.assertEqual(weather_adjustment({"closed_roof": True, "temp": 90, "wind": "16 mph, Out To CF"})[0], 1)

    def test_weather_from_game_data_and_boxscore(self):
        feed = {"gameData": {"weather": {"temp": "71", "wind": "12 mph, Out To CF", "condition": "Sunny"}},
                "liveData": {"boxscore": {"info": [
                    {"label": "Weather", "value": "65 degrees, Cloudy"},
                    {"label": "Wind", "value": "8 mph, In From LF"}]}}}
        weather = _weather(feed)
        self.assertEqual((weather["temp"], weather["wind_speed_mph"], weather["wind_direction"]), (71, 12, "Out To"))
        feed["gameData"]["weather"] = {}
        weather = _weather(feed)
        self.assertEqual((weather["temp"], weather["wind_direction"], weather["condition"]), (65, "In From", "Cloudy"))
        feed["liveData"]["boxscore"]["info"][1]["value"] = "0 mph, In Dome"
        self.assertTrue(_weather(feed)["closed_roof"])
        details = {"game_pk": 1, "temp": None, "wind": "", "closed_roof": False}
        enrich_from_final(details, [], feed)
        self.assertEqual(details["weather_source"], "retrospective")
        self.assertEqual(details["temp"], 65)
        self.assertTrue(details["closed_roof"])

    def test_three_day_workload_and_high_leverage(self):
        games, details, stats = self.fixtures()
        games.loc[1, "game_date"] = "2026-04-04T19:00:00-04:00"
        games.loc[2, "game_date"] = "2026-04-05T19:00:00-04:00"
        details.loc[0, ["completed_at", "game_completed_at"]] = "2026-04-02T23:00:00Z"
        stats.loc[stats["game_pk"] == 1, "game_date"] = "2026-04-02T19:00:00-04:00"
        details.loc[1, ["completed_at", "game_completed_at"]] = "2026-04-04T23:00:00Z"
        stats.loc[stats["game_pk"] == 2, "game_date"] = "2026-04-04T19:00:00-04:00"
        stats.loc[stats["game_pk"] == 3, "game_date"] = "2026-04-05T19:00:00-04:00"
        stats["high_leverage"] = False
        relievers = (stats["game_pk"].isin([1, 2])) & (stats["role"] == "reliever")
        stats.loc[relievers, ["pitches", "high_leverage"]] = [100, True]
        # Add each reliever's appearance on April 3, giving back-to-back high-leverage days.
        extra = stats[(stats["game_pk"] == 1) & (stats["role"] == "reliever")].copy()
        extra["game_pk"] = 4
        extra["game_date"] = "2026-04-03T19:00:00-04:00"
        games = pd.concat([games, pd.DataFrame([{**games.iloc[0].to_dict(), "game_pk": 4,
                                                 "game_date": "2026-04-03T19:00:00-04:00"}])], ignore_index=True)
        details = pd.concat([details, pd.DataFrame([{**details.iloc[0].to_dict(), "game_pk": 4,
                                                     "completed_at": "2026-04-03T23:00:00Z",
                                                     "game_completed_at": "2026-04-03T23:00:00Z"}])], ignore_index=True)
        stats = pd.concat([stats, extra], ignore_index=True)
        row = build_features(games, details, stats).set_index("game_pk").loc[3]
        self.assertEqual(row["away_bullpen_2d_pitches"], 200)
        self.assertEqual(row["away_bullpen_3d_pitches"], 300)
        self.assertEqual(row["away_bullpen_back_to_back_high_leverage"], 1)
        self.assertAlmostEqual(row["bp_delta"], .28)
        stats.loc[(stats["game_pk"] == 4) & (stats["role"] == "reliever"), "pitches"] = 25
        row = build_features(games, details, stats).set_index("game_pk").loc[3]
        self.assertEqual(row["away_bullpen_2d_pitches"], 125)
        self.assertEqual(row["away_bullpen_3d_pitches"], 225)
        self.assertTrue(row["bullpen_taxed"])
        self.assertAlmostEqual(row["bp_delta"], .28)

    def test_top_confirmation_and_overextension(self):
        games, details, stats = self.fixtures()
        features = build_features(games, details, stats).iloc[[0]].copy()
        features["early_season_small_sample"] = False
        features["total_delta"] = .3
        features["raw_total_delta"] = .3
        features["overextended"] = False
        features["bp_delta"], features["wx_delta"], features["recent_sp_delta"] = .051, .05, 0
        odds = pd.DataFrame([{"game_pk": 1, "date": "2026-04-01", "away_team": "Away",
                              "home_team": "Home", "open_total": 8, "close_total": 8,
                              "over_odds": -110, "under_odds": -110}])
        self.assertEqual(predictions(features, odds).iloc[0]["tier"], "TOP PRIORITY")
        features["wx_delta"] = .051
        self.assertEqual(predictions(features, odds).iloc[0]["tier"], "TOP PRIORITY")
        features["weather_missing"] = True
        self.assertEqual(predictions(features, odds).iloc[0]["tier"], "PASS")
        features["weather_missing"] = False
        features["early_season_small_sample"] = True
        self.assertEqual(predictions(features, odds).iloc[0]["tier"], "PASS")
        features["early_season_small_sample"] = False
        features["high_wind_in"] = True
        self.assertEqual(predictions(features, odds).iloc[0]["tier"], "PASS")
        features["high_wind_in"] = False
        features["overextended"], features["total_delta"], features["raw_total_delta"] = True, .42, .5
        row = predictions(features, odds).iloc[0]
        self.assertEqual(row["tier"], "PASS")
        self.assertTrue(row["OVEREXTENDED"])
        features["overextended"], features["total_delta"], features["raw_total_delta"] = False, -.3, -.3
        features["bp_delta"], features["wx_delta"], features["recent_sp_delta"] = 0, -.1, -.1
        self.assertEqual(predictions(features, odds).iloc[0]["tier"], "TOP PRIORITY")
        features["bullpen_taxed"] = True
        self.assertEqual(predictions(features, odds).iloc[0]["tier"], "PASS")

    def test_recent_starter_form_uses_only_prior_starts(self):
        games, details, stats = self.fixtures()
        template_game, template_detail = games.iloc[0].to_dict(), details.iloc[0].to_dict()
        template_stats = stats[stats["game_pk"] == 1].copy()
        game_rows, detail_rows, stat_frames = [], [], []
        for day in range(1, 9):
            date = f"2026-04-{day:02d}"
            game_rows.append({**template_game, "game_pk": day, "game_date": date + "T19:00:00-04:00"})
            detail_rows.append({**template_detail, "game_pk": day, "completed_at": date + "T23:00:00Z",
                                "game_completed_at": date + "T23:00:00Z"})
            sample = template_stats.copy()
            sample["game_pk"], sample["game_date"] = day, date + "T19:00:00-04:00"
            sample["batters_faced"] = 22
            if 5 <= day <= 7:
                sample.loc[sample["role"] == "starter", ["HR", "H", "BB", "SO"]] = [3, 10, 4, 1]
            stat_frames.append(sample)
        games, details, stats = pd.DataFrame(game_rows), pd.DataFrame(detail_rows), pd.concat(stat_frames)
        original = build_features(games, details, stats).set_index("game_pk").loc[8]
        self.assertGreater(original["recent_sp_delta"], 0)
        self.assertLess(original["away_sp_last5_kbb"], original["away_sp_season_kbb"])
        stats.loc[stats["game_pk"] == 8, "HR"] = 100
        changed = build_features(games, details, stats).set_index("game_pk").loc[8]
        self.assertEqual(original["recent_sp_delta"], changed["recent_sp_delta"])

    def test_league_baseline_uses_only_available_prior_statistics(self):
        games, details, stats = self.fixtures()
        extra = stats[(stats["game_pk"] == 1) & (stats["role"] == "batter")].iloc[0].copy()
        extra["team_id"], extra["player_id"] = 999, 999
        stats = pd.concat([stats, pd.DataFrame([extra])], ignore_index=True)
        original = build_features(games, details, stats).set_index("game_pk")
        stats.loc[stats["player_id"] == 999, ["H", "HR"]] = 4
        changed = build_features(games, details, stats).set_index("game_pk")
        self.assertAlmostEqual(original.loc[1, "lineup_delta"], changed.loc[1, "lineup_delta"])
        self.assertLess(changed.loc[3, "lineup_delta"], original.loc[3, "lineup_delta"])
        self.assertEqual(original.loc[3, "away_lineup_14d_woba"], changed.loc[3, "away_lineup_14d_woba"])

    def test_directional_blocks_and_tier_boundaries(self):
        games, details, stats = self.fixtures()
        features = build_features(games, details, stats).iloc[[0]].copy()
        features["early_season_small_sample"] = False
        features["history_incomplete"] = True
        features["weather_missing"] = False
        features["bullpen_workload_missing"] = False
        features["identity_retrospective"] = True
        features["bp_delta"] = .1
        features["wx_delta"] = .1
        features["recent_sp_delta"] = 0
        features["high_wind_in"] = False
        features["overextended"] = False
        odds = pd.DataFrame([{"game_pk": 1, "date": "2026-04-01", "away_team": "Away",
                              "home_team": "Home", "open_total": 8, "close_total": 8,
                              "over_odds": -110, "under_odds": -110}])
        for delta, tier in ((.149, "PASS"), (.15, "LEAN"), (.199, "LEAN"),
                            (.20, "STRONG LEAN"), (.239, "STRONG LEAN"), (.24, "TOP PRIORITY"),
                            (.30, "TOP PRIORITY"), (.301, "STRONG LEAN"), (.34, "STRONG LEAN"),
                            (.341, "PASS"), (-.149, "PASS"), (-.15, "STRONG LEAN"),
                            (-.239, "STRONG LEAN"), (-.24, "TOP PRIORITY"), (-.30, "TOP PRIORITY"),
                            (-.301, "PASS")):
            features["total_delta"] = delta
            row = predictions(features, odds).iloc[0]
            self.assertEqual(row["tier"], tier)
            self.assertAlmostEqual(row["anchored_total"], 8 + delta)
            self.assertFalse(row["DATA_INCOMPLETE"])
        for delta, open_line, blocked in ((.3, 8.5, True), (.3, 7.5, False),
                                          (-.3, 7.5, True), (-.3, 8.5, False)):
            features["total_delta"] = delta
            odds["open_total"] = open_line
            row = predictions(features, odds).iloc[0]
            self.assertEqual(row["ANTI_STEAM"], blocked)
            self.assertEqual(row["tier"], "PASS" if blocked else "TOP PRIORITY")
        odds["open_total"] = 8
        features["bullpen_taxed"] = True
        for delta, blocked in ((-.3, True), (.3, False)):
            features["total_delta"] = delta
            row = predictions(features, odds).iloc[0]
            self.assertEqual(row["directional_block"], blocked)
            self.assertEqual(row["tier"], "PASS" if blocked else "TOP PRIORITY")


if __name__ == "__main__":
    unittest.main()
