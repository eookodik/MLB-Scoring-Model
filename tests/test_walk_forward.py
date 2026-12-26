import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from backtest_model import walk_forward_predictions, write_walk_forward_report
import test_pipeline
from build_features import build_features


class WalkForwardTests(unittest.TestCase):
    def rows(self):
        games, details, stats = test_pipeline.PipelineTests().fixtures()
        template = build_features(games, details, stats).iloc[0].to_dict()
        rows, odds = [], []
        for i in range(360):
            date = pd.Timestamp("2026-03-26") + pd.Timedelta(days=i // 3)
            start = date.tz_localize("America/New_York") + pd.Timedelta(hours=13)
            rows.append({**template, "game_pk": i + 1, "game_date": start.isoformat(),
                         "total_runs": 10 if i % 2 else 7, "game_status": "Final",
                         "snapshot_time": (start - pd.Timedelta(minutes=20)).isoformat(),
                         "game_completed_at": (start + pd.Timedelta(hours=2, minutes=50)).isoformat(),
                         "completed_at": (start + pd.Timedelta(hours=3)).isoformat(),
                         "stats_verified": True, "stats_complete": True,
                         "verified_history_only": True, "snapshot_valid": True,
                         "identity_retrospective": False, "weather_retrospective": False,
                         "early_season_small_sample": False,
                         "away_sp_last3_pitches": 75 + i % 25,
                         "weather_temp_f": 65 + i % 20, "weather_wind_mph": 5,
                         "weather_wind_out": i % 3 == 0})
            odds.append({"game_pk": i + 1, "date": date.strftime("%Y-%m-%d"),
                         "away_team": "Away", "home_team": "Home", "open_total": 8.5,
                         "close_total": 8.5, "over_odds": -110, "under_odds": -110,
                         "open_captured_at": (start - pd.Timedelta(hours=3)).isoformat(),
                         "close_captured_at": (start - pd.Timedelta(minutes=1)).isoformat()})
        return pd.DataFrame(rows), pd.DataFrame(odds)

    def test_oos_scores_ignore_current_and_future_outcomes(self):
        features, odds = self.rows()
        original = walk_forward_predictions(features, odds)
        self.assertGreater(original["p_over"].notna().sum(), 100)
        cutoff = pd.Timestamp("2026-06-08")
        changed = features.copy()
        changed.loc[pd.to_datetime(changed["game_date"].str[:10]) >= cutoff, "total_runs"] = 100
        rescored = walk_forward_predictions(changed, odds)
        mask = pd.to_datetime(features["game_date"].str[:10]) <= cutoff
        np.testing.assert_allclose(original.loc[mask, "p_over"], rescored.loc[mask, "p_over"], equal_nan=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.md"
            write_walk_forward_report(original, path)
            self.assertIn("Feature correlation & OVER win-rate table", path.read_text())

    def test_unverified_odds_and_future_snapshot_are_never_scored(self):
        features, odds = self.rows()
        odds.loc[odds["game_pk"] == 250, "close_captured_at"] = None
        features.loc[features["game_pk"] == 251, "snapshot_time"] = "2026-12-01T00:00:00Z"
        result = walk_forward_predictions(features, odds).set_index("game_pk")
        self.assertTrue(pd.isna(result.loc[250, "p_over"]))
        self.assertTrue(pd.isna(result.loc[251, "p_over"]))
        self.assertEqual(result.loc[250, "tier"], "PASS")
        self.assertGreater(result["p_over"].notna().sum(), 100)

    def test_only_verified_box_scores_are_used(self):
        games, details, stats = test_pipeline.PipelineTests().fixtures()
        details.loc[details["game_pk"] == 1, "stats_verified"] = False
        row = build_features(games, details, stats, verified_only=True).set_index("game_pk").loc[3]
        self.assertEqual(row["away_sp_season_ip"], 0)
        self.assertTrue(pd.isna(row["away_bullpen_3d_pitches"]))

    def test_retrospective_identity_and_weather_do_not_enter_features(self):
        games, details, stats = test_pipeline.PipelineTests().fixtures()
        details.loc[details["game_pk"] == 3, "identity_retrospective"] = True
        details.loc[details["game_pk"] == 3, "weather_source"] = "retrospective"
        row = build_features(games, details, stats, verified_only=True).set_index("game_pk").loc[3]
        self.assertTrue(row["pregame_inputs_missing"])
        self.assertEqual(row["away_lineup_season_woba"], .312)
        self.assertTrue(row["weather_missing"])
        self.assertTrue(pd.isna(row["weather_temp_f"]))


if __name__ == "__main__":
    unittest.main()
