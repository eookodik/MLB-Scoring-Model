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

## Point-in-time inputs

For each completed game, the fetcher requests a historical live-feed snapshot
15 minutes before its scheduled start. It uses only snapshots with a verifiable
timestamp at or before that cutoff and pre-game status; starting pitchers are
the then-probable pitchers and lineups must contain all nine ordered starters.
Weather is from that snapshot, not the final box score. Missing snapshots,
pitchers, or lineups use league-average priors and are flagged as incomplete,
rather than filling in actual post-game values. Historical snapshots depend on MLB retaining them and their
availability is not guaranteed. The schedule's current game time may itself
have been revised after the original announcement.

Box scores are taken from a separately timestamp-verified final snapshot
requested 30 minutes after the last recorded play. A historical game is used
only when that snapshot exists and was available before midnight New York time
on the target game date. Games on the same local date are excluded, including
doubleheaders. This also prevents a suspended game's later completion from
leaking into earlier games. Missing or late final snapshots reduce history.
These safeguards do not establish that MLB never retroactively changed its
historical snapshots.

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

For each offense, the raw estimate is 4.5 runs multiplied by its blended lineup
wOBA divided by .312 and by the opponent's weighted FIP divided by 4.15.
Opponent FIP is 55% starter (itself 60% last five and 40% season) and 45%
bullpen. Add both offenses and apply park and weather factors. This is a
transparent heuristic, not a trained or validated probability model. IL data
is saved for research but is not used as a model input.

## Odds and evaluation

The SBR scraper writes `data/historical_odds_2026.csv` using its header:
`game_pk,date,away_team,home_team,open_total,close_total,over_odds,under_odds`.
It caches completed-date responses and uses the first available total from
FanDuel, DraftKings, BetMGM, consensus, Caesars, bet365, BetRivers, then
Fanatics; prices are from that same book.
Doubleheaders are matched only when start times identify the games unambiguously.
Unmatched games are excluded and previously supplied rows are retained.
Empty SBR dates are not cached, and previously cached empty responses are retried.
The scraper prints the number of dates and games matched in the output, and
fails if no closing totals are available. If another date fails,
successfully matched dates are saved before the scraper reports the failure;
the workflow continues with the available odds. The HTML table fallback requires
explicit away team, home team, sportsbook, and close total column headers.
The scraper uses SBR's historical `currentLine` as the closing line; SBR does
not expose an independently verified pre-first-pitch timestamp here, and site
availability, coverage, and response format can change.
Use MLB game IDs, scheduled local date (`YYYY-MM-DD`), exact schedule team
names, totals in runs, and American prices (e.g. `-110`, `+105`). IDs must be
unique. Date, team names, open and prices may be blank, but close must be
present to evaluate a game. No synthetic lines are substituted. Closing lines
must have been captured before first pitch; the pipeline cannot verify their
timestamps. Extra innings count toward results; pushes are excluded from win
rate and included in bet counts. ROI uses only priced bets, one unit staked
per bet; no assumed price is inserted.

The default forecast is `0.75 * close_total + 0.25 * raw_model_total`; the
report also evaluates market weights 0.70 and 0.80. Edge is forecast minus
close, with positive values indicating Over. Absolute edges of at least 0.45,
0.30, and 0.20 are respectively TOP PRIORITY, STRONG LEAN, and LEAN; smaller
edges are PASS. Any guardrail downgrades a TOP PRIORITY to STRONG LEAN:

* `EARLY_SEASON_SMALL_SAMPLE`: first 14 days of the schedule.
* `HIGH_WIND_OUT`: outward wind at least 15 mph.
* `BULLPEN_TAXED`: either bullpen threw at least 110 pitches in the previous
  two calendar days.
* `ANTI_STEAM`: close moved at least 0.5 runs down for an Over or up for an Under.
* `DATA_INCOMPLETE`: unknown pre-game identities, weather, park factor, bullpen workload, open, or
  any missing prior league-game stat snapshot (players can change teams).

The output is `data/backtest_predictions_2026.csv` and
`results/backtest_summary.md`. Raw model MAE, RMSE and correlation are reported
for all final games with projections, irrespective of closing odds. Missing close
or model inputs are PASS and excluded from betting results. The `workflow_dispatch` GitHub Actions workflow runs the pipeline
on `main`, uploads these outputs as an artifact, and commits the data cache and
report to `main` (including completed cache entries if a later step fails).
The workflow requires permission to push to `main`; branch protection may block
it. Initial and cached runtimes depend on network, rate limits, data availability,
and runner performance. The report can legitimately contain zero evaluated bets.
