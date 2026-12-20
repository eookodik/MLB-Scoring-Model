# 2026 MLB totals backtest

Install Python 3.10+ and run:

```sh
python -m pip install -r requirements.txt
python scripts/fetch_2026_mlb_data.py
python scripts/fetch_2026_sbr_odds.py
python scripts/build_features.py
python scripts/backtest_model.py
```

The fetcher refreshes the regular-season schedule and IL transactions each run.
It caches compact processed game results under `data/cache/processed_games_2026/`,
with aggregate checkpoints every 500 completed games; use
`--refresh-schedule` to refresh game feeds too. It writes the schedule/results
to `data/games_2026.csv`, pre-game details to
`data/cache/game_details_2026.csv`, batting and pitching box scores to
`data/cache/player_game_stats_2026.csv`, and IL events to
`data/cache/transactions_2026.csv`. CSV is authoritative; parquet is optional.
API/network errors are fatal. Unchanged feature inputs reuse cached features.
No odds are provided by MLB.

## Historical inputs and point-in-time limitations

For each completed game, the fetcher requests a historical live-feed snapshot
15 minutes before its scheduled start. It uses only snapshots with a verifiable
timestamp at or before that cutoff and pre-game status. Actual starting
pitchers and nine-man batting orders are taken from the final box score when
available; otherwise verified pre-game identities are used. Identities not
confirmed by the pre-game snapshot are flagged `identity_retrospective`:
using them can introduce look-ahead bias. Missing identities are flagged
`DATA_INCOMPLETE` and
use league-average priors. Weather is from the pre-game snapshot, not the
final box score. Historical snapshots depend on MLB retaining them and their
availability is not guaranteed. The schedule's current game time may itself
have been revised after the original announcement.

Box scores are taken from a separately timestamp-verified final snapshot
requested 30 minutes after the last recorded play when available. Otherwise,
the current final box score is used with an estimated availability time of
30 minutes after completion; it may include later corrections and is flagged
`stats_verified=False`. Games are used only when their availability time is
before midnight New York time on the target date. Games on the same local date
are excluded, including doubleheaders, as are suspended games completed later.
An unverified or incomplete prior box score flags subsequent games as
`history_incomplete`; the results are not a strictly
point-in-time backtest. The fetcher automatically reprocesses old cache entries
and reports games missing actual identities or complete statistics.

`data/features_2026.csv` contains the following:

* Starter last-five-start and season FIP and WHIP, each regressed by 25 innings
  to 4.15 FIP and 1.28 WHIP. FIP uses `(13 HR + 3 (BB + HBP) - 2 K)/IP + 3.10`;
  baseball innings are converted to outs.
* Starting lineup order-weighted 14-day and season wOBA, with 40 prior plate
  appearances at .312 for each player/window. Weights decrease from 1.15 for
  the leadoff hitter to 0.91 for the ninth hitter. The model blends 60% recent
  and 40% season. wOBA uses fixed approximate weights in `build_features.py`.
* Bullpen 30-day FIP with a 30-inning 4.05 FIP prior, plus 3-day and 2-day
  reliever pitch counts. Unknown pitch counts remain missing.
* Static approximate team park factors, and bounded temperature and explicitly
  reported in/out wind adjustments; closed roofs are neutral. Unknown weather
  or park factors use neutral values and are flagged.

The adjustment layer is an untrained heuristic, not a validated probability
model. It adds four run deltas to the closing line:

* `sp_delta`: sum `4.5 * 0.55 * (starter FIP - prior league starter FIP) /
  4.15` across opposing starters, using 60% last-five and 40% season FIP;
  clamp to ±0.55.
* `lineup_delta`: sum `4.5 * (lineup wOBA - prior league wOBA) / .312`
  for both lineups; clamp to ±0.35. IL data is not added on top of lineup identities.
* `bp_delta`: add 0.20 for each bullpen with at least 150 pitches in the
  previous two calendar days, capped at 0.40. Unknown workloads add zero and
  are separately flagged, not treated as known untaxed bullpens.
* `wx_delta`: `9 * (park_factor * weather_factor - 1)`, clamped to ±0.45.
  Weather is neutral under a closed roof; unavailable temperature or wind
  contributes neutrally. Unknown park factors default to neutral.

The sum is clamped to ±1.10. League averages use only available prior-date
statistics: starter FIP has a 1,000-inning 4.15 prior, and league wOBA blends
60% 14-day and 40% season rates, each with a 1,000-PA .312 prior. The neutral
baseline is league-average pitchers and lineups, untaxed bullpens, and neutral
park and weather. These run scales are fixed approximations, not fitted to
the evaluation results.

## Odds and evaluation

The ESPN odds fetcher (kept at `scripts/fetch_2026_sbr_odds.py` for
workflow compatibility) writes `data/historical_odds_2026.csv` using its header:
`game_pk,date,away_team,home_team,open_total,close_total,over_odds,under_odds`.
It fetches scoreboard events for March 25 through September 27 and retrieves
each event's odds from ESPN's Core API with up to ten workers. Completed
scoreboards and completed games with usable odds are cached. It prefers ESPN
BET, DraftKings, then consensus, falling back to other providers with totals.
Prices come from the selected provider and default to -110 when omitted; invalid
prices are left blank with a warning.
Doubleheaders are matched only when start times identify the games unambiguously.
Unmatched games are excluded and previously supplied rows are retained.
Events with missing odds are retried on later runs. The fetcher prints the
number of games queried and matched and warns when a slate has no odds. If a
request fails, successfully matched games are saved before the fetcher reports
the failure. ESPN's `overUnder` is treated
as the closing line, but the API does not provide an independently
verified pre-first-pitch timestamp here; historical odds coverage and API
availability are not guaranteed.
Use MLB game IDs, scheduled local date (`YYYY-MM-DD`), exact schedule team
names, totals in runs, and American prices (e.g. `-110`, `+105`). IDs must be
unique. Date, team names, open and prices may be blank, but close must be
present to evaluate a game. No synthetic lines are substituted. Closing lines
must have been captured before first pitch; the pipeline cannot verify their
timestamps. Extra innings count toward results; pushes are excluded from win
rate and included in bet counts. ROI uses only priced bets, one unit staked
per bet; ESPN prices omitted by the API are assumed to be -110.

The forecast is `close_total + total_delta`; positive deltas indicate Over.
Unblocked absolute deltas of at least 0.40, 0.28 to below 0.40, and 0.20 to
below 0.28 are TOP PRIORITY, STRONG LEAN, and LEAN respectively. Smaller
deltas and directionally blocked plays are PASS. The report separates every
tier by side and counts priced bets for ROI.

* `ANTI_STEAM` blocks an Over if close moved down at least 0.5 runs, or an
  Under if close moved up at least 0.5. Missing opens cannot be checked.
* `BULLPEN_TAXED` flags either bullpen at 150 pitches and blocks Unders.
* `DATA_INCOMPLETE` flags missing starter or nine unique lineup IDs;
  league priors are used for missing identities.
* `EARLY_SEASON_SMALL_SAMPLE` and `HIGH_WIND_OUT` are informational flags.
  Missing weather, workload, prior history and retrospective identities remain
  visible separately; they do not activate `DATA_INCOMPLETE` or directional
  blocks. Missing workloads can hide fatigue.

The output is `data/backtest_predictions_2026.csv` and
`results/backtest_summary.md`. Anchored model MAE, RMSE and correlation are
reported for final games with closing lines, alongside closing-line MAE. Missing
close or adjustment is PASS and excluded from betting results. The `workflow_dispatch` GitHub Actions workflow runs the pipeline
on `main`, uploads these outputs as an artifact, and commits the data cache and
report to `main` (including completed cache entries if a later step fails).
The workflow requires permission to push to `main`; branch protection may block
it. Initial and cached runtimes depend on network, rate limits, data availability,
and runner performance. The report can legitimately contain zero evaluated bets.
