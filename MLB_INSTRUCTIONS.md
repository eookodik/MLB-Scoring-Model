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
`DATA_INCOMPLETE` and use league-average priors. Weather is read from the
verified pre-game feed where available, including boxscore information.
Missing fields are filled from the current final feed and marked
`weather_source=retrospective`; these observations were not necessarily known
before the game and can cause look-ahead bias. Version-2 processed caches are
upgraded by fetching the final feed once per game; an API failure stops the
fetch rather than inventing weather. Historical snapshots depend on MLB retaining them and their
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
  baseball innings are converted to outs. K-BB% is calculated from strikeouts,
  walks and batters faced when the entire sample has batters faced. Recent
  shifts require at least three prior starts; pitch velocity is not available.
* Starting lineup order-weighted 14-day and season wOBA, with 40 prior plate
  appearances at .312 for each player/window. Weights decrease from 1.15 for
  the leadoff hitter to 0.91 for the ninth hitter. The model blends 60% recent
  and 40% season. wOBA uses fixed approximate weights in `build_features.py`.
* Bullpen 30-day FIP with a 30-inning 4.05 FIP prior, 3-day and 2-day reliever
  pitch counts, and relievers with a save, hold or blown save on both preceding
  dates as a proxy for back-to-back high-leverage appearances. This is not a
  leverage-index measure. Unknown pitch counts or leverage history remain missing.
* Static approximate team park factors for reference, plus bounded temperature
  and explicitly reported in/out wind adjustments; closed roofs are neutral.
  Crosswinds have no directional adjustment. Unknown weather is flagged.

The adjustment layer is an untrained heuristic, not a validated probability
model. It adds five run deltas to the closing line:

* `sp_delta`: 40% of the former pitcher scale, using season FIP rather than a
  recent/season blend, clamped to ±0.22.
* `lineup_delta`: 40% of the former lineup scale, clamped to ±0.14.
  IL data is not added on top of lineup identities.
* `bp_delta`: 0.10 per bullpen with at least 145 pitches in two days or 190 in
  three days, plus 0.04 per back-to-back high-leverage reliever (up to two per
  bullpen); cap at 0.30. Unknown inputs contribute zero and are flagged.
* `wx_delta`: `9 * (weather_factor - 1)`, clamped to ±0.45; park factors are
  not added again to the closing line. Closed roofs are neutral.
* `recent_sp_delta`: for each starter with at least three prior starts,
  `0.10 * (recent FIP - season FIP) + 0.15 * (recent WHIP - season WHIP)
  - 0.5 * (recent K-BB% - season K-BB%)`; the K-BB% term is omitted when
  batters faced is unavailable. The combined delta is clamped to ±0.20.

The sum is recorded as `raw_total_delta` and clamped to ±0.42. Above 0.42 in
absolute value it is flagged `OVEREXTENDED`. League averages use only available prior-date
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
TOP PRIORITY requires 0.25–0.38 inclusive, no applicable guardrail, and at
least two of bullpen, weather and recent-starter deltas exceeding 0.05 in the
pick's direction. STRONG LEAN requires 0.22–0.38 inclusive and at least one
such signal. Other unblocked deltas of at least 0.17, including overextended
plays and deltas above 0.38, are LEAN; smaller or directionally blocked plays
are PASS. Edge buckets and signal-count tables grade all final lined games,
including passes and blocked games, using uncapped deltas and supplied prices;
they are diagnostics, not realized betting results.

* `ANTI_STEAM` blocks an Over if close moved down at least 0.5 runs, or an
  Under if close moved up at least 0.5. Missing opens cannot be checked.
* `BULLPEN_TAXED` flags either bullpen at 145 pitches in two days or 190 in
  three and blocks Unders. `HIGH_WIND_IN` blocks Overs at 15 mph or more.
* `DATA_INCOMPLETE` flags missing starter or lineup IDs, weather, bullpen
  workload, or opening line and prevents TOP PRIORITY. Missing high-leverage
  and K-BB% inputs are reported separately and their terms are omitted.
* `EARLY_SEASON_SMALL_SAMPLE` prevents TOP PRIORITY; `HIGH_WIND_OUT` is
  informational. Retrospective weather and identities and unverified prior
  history remain visible but do not prevent TOP PRIORITY, so its historical
  results are not a strictly pregame backtest.

The output is `data/backtest_predictions_2026.csv` and
`results/backtest_summary.md`. Anchored model MAE, RMSE and correlation are
reported for final games with closing lines, alongside closing-line MAE. Missing
close or adjustment is PASS and excluded from betting results. The `workflow_dispatch` GitHub Actions workflow runs the pipeline
on `main`, uploads these outputs as an artifact, and commits the data cache and
report to `main` (including completed cache entries if a later step fails).
The workflow requires permission to push to `main`; branch protection may block
it. Initial and cached runtimes depend on network, rate limits, data availability,
and runner performance. The report can legitimately contain zero evaluated bets.
