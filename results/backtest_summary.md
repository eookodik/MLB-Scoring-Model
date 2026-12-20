# 2026 MLB totals backtest

Historical odds may not have independently verified pre-game closing timestamps; games without odds are excluded from betting results.
Missing pre-game identities are replaced with league priors and flagged DATA_INCOMPLETE.
Retrospective identities, final-feed weather and unverified prior box scores may introduce look-ahead bias; missing weather, open lines, and bullpen workload limit guardrails and adjustments.
Pushes count as bets but not in win rate. ROI uses only bets with supplied American odds.
This is a descriptive, untrained model; results are not evidence of future profitability.

Games: 2430; missing close: 9; missing adjustments: 0; missing pre-game identities (using priors): 1; retrospective identities: 2198; incomplete prior game history: 2429; missing open: 9; missing weather: 2201; retrospective weather: 0; missing park factor: 0; missing bullpen workload: 70; missing high-leverage history: 2430; missing recent starter K-BB%: 2172.

## Tier by side

| Tier | Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| TOP PRIORITY | OVER | 11 | 7-4-0 | 63.6% | 11 | +2.21 | 20.1% |
| TOP PRIORITY | UNDER | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| STRONG LEAN | OVER | 214 | 101-101-12 | 50.0% | 214 | -7.77 | -3.6% |
| STRONG LEAN | UNDER | 20 | 7-11-2 | 38.9% | 20 | -4.55 | -22.7% |
| LEAN | OVER | 365 | 170-180-15 | 48.6% | 365 | -24.27 | -6.6% |
| LEAN | UNDER | 135 | 72-51-12 | 58.5% | 135 | +14.81 | 11.0% |

## All bets by side

| Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| OVER | 590 | 278-285-27 | 49.4% | 590 | -29.82 | -5.1% |
| UNDER | 155 | 79-62-14 | 56.0% | 155 | +10.27 | 6.6% |

## Edge buckets

All final lined games, including passes and blocked plays; buckets use the absolute uncapped delta.

| Edge | Pick | Games | W-L-P | Win rate | Priced games | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| 0.15–0.20 | OVER | 202 | 105-90-7 | 53.8% | 202 | +5.91 | 2.9% |
| 0.15–0.20 | UNDER | 101 | 53-42-6 | 55.8% | 101 | +5.23 | 5.2% |
| 0.20–0.25 | OVER | 172 | 83-78-11 | 51.6% | 172 | -2.74 | -1.6% |
| 0.20–0.25 | UNDER | 82 | 41-38-3 | 51.9% | 82 | +0.00 | 0.0% |
| 0.25–0.30 | OVER | 152 | 79-68-5 | 53.7% | 152 | +4.26 | 2.8% |
| 0.25–0.30 | UNDER | 43 | 24-15-4 | 61.5% | 43 | +6.95 | 16.2% |
| 0.30–0.35 | OVER | 114 | 56-54-4 | 50.9% | 114 | -3.04 | -2.7% |
| 0.30–0.35 | UNDER | 24 | 13-10-1 | 56.5% | 24 | +1.62 | 6.8% |
| 0.35–0.40 | OVER | 92 | 49-39-4 | 55.7% | 92 | +5.85 | 6.4% |
| 0.35–0.40 | UNDER | 13 | 6-6-1 | 50.0% | 13 | -0.42 | -3.2% |
| 0.40+ | OVER | 151 | 60-82-9 | 42.3% | 151 | -27.80 | -18.4% |
| 0.40+ | UNDER | 14 | 7-6-1 | 53.8% | 14 | +0.17 | 1.2% |

## Signal count

All final lined games with absolute uncapped delta at least 0.15, including passes and blocked plays.

| Signals | Pick | Games | W-L-P | Win rate | Priced games | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| 0 | OVER | 220 | 115-93-12 | 55.3% | 220 | +11.78 | 5.4% |
| 0 | UNDER | 205 | 108-84-13 | 56.2% | 205 | +14.02 | 6.8% |
| 1 | OVER | 475 | 229-227-19 | 50.2% | 475 | -18.07 | -3.8% |
| 1 | UNDER | 65 | 32-30-3 | 51.6% | 65 | -1.04 | -1.6% |
| 2+ | OVER | 188 | 88-91-9 | 49.2% | 188 | -11.26 | -6.0% |
| 2+ | UNDER | 7 | 4-3-0 | 57.1% | 7 | +0.59 | 8.4% |

## Direction balance

Candidate counts include all lined games with an absolute delta of at least 0.20, before grading.

| Stage | OVER | UNDER |
| --- | ---: | ---: |
| Before directional blocks | 681 | 176 |
| After directional blocks | 493 | 123 |

## Guardrails

| Flag | Games with a line and model |
| --- | ---: |
| EARLY_SEASON_SMALL_SAMPLE | 165 |
| HIGH_WIND_OUT | 1 |
| HIGH_WIND_IN | 1 |
| BULLPEN_TAXED | 1133 |
| ANTI_STEAM | 621 |
| DATA_INCOMPLETE | 2197 |
| OVEREXTENDED | 135 |
| DIRECTIONAL_BLOCK | 814 |

## Forecast error

- Anchored model: MAE 3.473, RMSE 4.440 runs; correlation 0.207 over 2420 games with closing lines.
- Closing line: MAE 3.467 runs over the same games.
