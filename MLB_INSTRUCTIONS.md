# MLB totals model and backtest

The pipeline downloads the 2026 regular-season schedule and completed game data
from the official MLB Stats API, derives pre-game features, and evaluates totals
against closing odds in `data/historical_odds_2026.csv`. Odds are not published
by the MLB Stats API and must be supplied separately. Missing closing totals use
an explicitly flagged 8.5-run synthetic benchmark so the workflow can still
produce a complete output.

## Model

For each matchup, the raw total combines home/away starting-lineup runs per PA
with the opposing starter's and bullpen's run-prevention rates. The baseline
estimate is adjusted by the venue's static run factor, temperature relative to
72°F, and wind in/out. Averages are calculated only from games with dates
strictly earlier than the scheduled game date:

* Starter FIP proxy: `(13*HR + 3*(BB+HBP) - 2*K)/IP + 3.10`, alongside WHIP,
  K/9, BB/9, last-five-start and season-to-date rates. April samples below 25
  innings are regressed toward league-average FIP.
* Starting-lineup offense uses the actual confirmed nine batters' mean wOBA
  and runs per PA, blending trailing 14-day rates (60%) and season-to-date
  rates (40%). Early-season player rates regress toward the league prior.
* Bullpen quality uses trailing 30-day FIP and ERA; fatigue is pitches thrown
  by relievers in the previous three days (and previous two days for a
  guardrail).
* Weather is neutral under a closed roof. Open-air wind is classified as out,
  in, or crosswind from the reported direction; temperature and wind factors
  are bounded to avoid extreme extrapolation.

These are transparent proxy estimates, not a trained or validated probability
model. Ballpark factors are static approximations, and lineup/boxscore fields
may be unavailable for postponed, suspended, or not-yet-final games.

## Market anchoring and tiers

`Anchored_Total = weight * Close_Total + (1 - weight) * Raw_Model_Total`.
The default weight is 0.75; the report also compares market weights 0.70 and
0.80. Edge is anchored total minus close total: positive means Over, negative
means Under.

* **TOP PRIORITY**: absolute edge at least 0.45 runs and no active guardrails.
* **STRONG LEAN**: absolute edge from 0.30 up to (but not including) 0.45.
* **LEAN**: absolute edge from 0.20 up to (but not including) 0.30.
* **PASS**: absolute edge below 0.20. A top-sized edge with any guardrail is
  downgraded to STRONG LEAN.

Guardrails are `EARLY_SEASON_SMALL_SAMPLE` (first 14 days of the regular
season), `HIGH_WIND_OUT` (outward wind at least 15 mph), `BULLPEN_TAXED` (at
least 110 reliever pitches in the previous two days for either team), and
`ANTI_STEAM` (the closing line moved at least 0.5 runs against the pick:
down for Overs, up for Unders). Guardrail flags are retained in the prediction
output and summarized in the report.

## Data sources and outputs

* Official schedule, live game feed/boxscore, and transaction endpoints:
  `https://statsapi.mlb.com/api/v1/` and `/api/v1.1/game/{game_pk}/feed/live`.
* Closing totals and prices: user-provided `data/historical_odds_2026.csv`
  with columns `game_pk,date,away_team,home_team,open_total,close_total,
  over_odds,under_odds`.
* Static ballpark factors: `scripts/build_features.py`; update the constants
  there when using a different published factor set.

Run `python scripts/fetch_2026_mlb_data.py`, then
`python scripts/build_features.py`, then `python scripts/backtest_model.py`.
The manual GitHub Actions workflow runs all steps and writes
`results/backtest_summary.md` and `data/backtest_predictions_2026.csv`.
