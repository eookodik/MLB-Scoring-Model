# 2026 MLB totals backtest (draft)

Run with Python 3.10+:

```sh
python -m pip install -r requirements.txt
python scripts/fetch_2026_mlb_data.py
python scripts/fetch_2026_sbr_odds.py
python scripts/build_features.py
python scripts/backtest_model.py
```

The outputs are `data/features_2026.csv`, `data/backtest_predictions_2026.csv`
and `results/backtest_summary.md`. CSV is authoritative; parquet is optional.
Unchanged feature inputs reuse the cached feature file.

## Important limitations

This draft is **not the complete requested situational engine**. The cached
box scores do not contain batter-versus-pitcher-hand plate appearances,
Statcast contact, fly balls, catcher assignments, umpire assignments or
verified game-end data for schedule fatigue. Consequently platoon splits,
xwOBA, barrel and hard-hit rates, xFIP, BABIP, HR/FB, catcher and umpire
features, and weather-contact interactions are not implemented. The reported
FIP is not xFIP. The current fetcher also copies batters faced and leverage
from current final feeds; these fields are excluded from verified history.

The supplied odds cache has no capture timestamps and the vast majority of
cached final box scores are not timestamp-verified. Therefore the strict
backtest will currently produce few or no qualifying predictions. Do not
interpret a zero-bet report as evidence of performance. The source of a
timestamp must be independently trustworthy; this script checks chronology,
not the authenticity of supplied timestamps. Schedule start times may have
been revised retrospectively, which also limits historical verification.

## Point-in-time inputs

Features use only previous local-date box scores marked `stats_verified` and
available before midnight New York time on the game date. Same-date games,
including doubleheaders, are excluded from one another. Starter FIP and WHIP,
lineup wOBA, bullpen FIP and pitch workload, starter last-three pitch average,
starter rest, and back-to-back bullpen appearances use those prior rows.
Recent bullpen workload is missing rather than zero if a recent prior game
has incomplete or unverified statistics. Missing values are imputed from the
training window, not the season as a whole.

Only games with a verified pregame snapshot at least 15 minutes before the
scheduled start, non-retrospective identities and weather, complete lineups,
and timestamped opening and closing totals are scored. Provide
`open_captured_at` and `close_captured_at` as timezone-aware ISO timestamps in
`data/historical_odds_2026.csv`, alongside the existing
`game_pk,date,away_team,home_team,open_total,close_total,over_odds,under_odds`
columns. Opening capture must precede closing capture, which must be no later
than scheduled first pitch. The current ESPN fetcher does **not** supply these
timestamps; its historical prices and lines cannot establish a strict
point-in-time backtest.

## Walk-forward scoring

Beginning May 16, models are refit each Monday on an expanding window of
eligible games completed and verified before that week's New York midnight.
At least 100 training games and 20 non-push examples of each outcome are
required. Standardization and imputation use the training window only.
Regularized ridge predicts `actual_total - close_total`; regularized logistic
regression predicts the probability of OVER conditional on no push. The latter
is a model probability, not independently calibrated. Neither model includes
final game outcomes as input features.

After at least 100 prior out-of-sample scores, LEAN, STRONG LEAN and TOP
PRIORITY use the 60th, 75th and 90th percentiles respectively of prior
absolute probability distance from 0.5. Both models must agree on direction.
The thresholds are frozen during each week. They do not guarantee a
100–250-game TOP PRIORITY OVER count, a particular win rate, or profitability.
The report's feature win rates and ROI are exploratory and subject to
multiple-testing and small-sample bias.

`ANTI_STEAM` blocks an OVER when the closing total fell at least 0.5 runs
from the opening total, and blocks an UNDER when it rose at least 0.5.
`HIGH_WIND_IN` blocks OVER at 15 mph or more, and a taxed bullpen blocks UNDER.
`EARLY_SEASON_SMALL_SAMPLE` blocks tiers. Pushes are excluded from win rate
and included in bet counts; ROI uses available American prices and one unit
per priced bet.
