# 2026 MLB totals backtest

Historical odds may not have independently verified pre-game closing timestamps; games without odds are excluded from betting results.
Missing pre-game identities are replaced with league priors and flagged DATA_INCOMPLETE.
Retrospective identities, final-feed weather and unverified prior box scores may introduce look-ahead bias; missing weather, open lines, and bullpen workload limit guardrails and adjustments.
Pushes count as bets but not in win rate. ROI uses only bets with supplied American odds.
This is a descriptive, untrained model; results are not evidence of future profitability.

Games: 2430; missing close: 9; missing adjustments: 0; missing pre-game identities (using priors): 1; retrospective identities: 2198; incomplete prior game history: 2429; missing open: 9; missing weather: 69; retrospective weather: 2196; missing park factor: 0; missing bullpen workload: 70; missing high-leverage history: 69; missing recent starter K-BB%: 0.

## Tier by side

| Tier | Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| TOP PRIORITY | OVER | 100 | 41-53-6 | 43.6% | 100 | -14.94 | -14.9% |
| TOP PRIORITY | UNDER | 43 | 21-20-2 | 51.2% | 43 | -0.40 | -0.9% |
| STRONG LEAN | OVER | 137 | 70-64-3 | 52.2% | 137 | +0.65 | 0.5% |
| STRONG LEAN | UNDER | 97 | 56-35-6 | 61.5% | 97 | +15.93 | 16.4% |
| LEAN | OVER | 89 | 42-44-3 | 48.8% | 89 | -5.47 | -6.1% |
| LEAN | UNDER | 0 | 0-0-0 | n/a | 0 | n/a | n/a |

## All bets by side

| Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| OVER | 326 | 153-161-12 | 48.7% | 326 | -19.76 | -6.1% |
| UNDER | 140 | 77-55-8 | 58.3% | 140 | +15.54 | 11.1% |

## Edge buckets

All final lined games, including passes and blocked plays; buckets use the absolute uncapped delta.

| Edge | Pick | Games | W-L-P | Win rate | Priced games | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| 0.15–0.20 | OVER | 143 | 72-64-7 | 52.9% | 143 | +0.86 | 0.6% |
| 0.15–0.20 | UNDER | 107 | 57-44-6 | 56.4% | 107 | +7.46 | 7.0% |
| 0.20–0.25 | OVER | 122 | 67-52-3 | 56.3% | 122 | +9.18 | 7.5% |
| 0.20–0.25 | UNDER | 96 | 51-39-6 | 56.7% | 96 | +7.28 | 7.6% |
| 0.25–0.30 | OVER | 122 | 58-57-7 | 50.4% | 122 | -3.46 | -2.8% |
| 0.25–0.30 | UNDER | 61 | 33-27-1 | 55.0% | 61 | +4.11 | 6.7% |
| 0.30–0.35 | OVER | 121 | 55-61-5 | 47.4% | 121 | -10.58 | -8.7% |
| 0.30–0.35 | UNDER | 45 | 17-26-2 | 39.5% | 45 | -10.21 | -22.7% |
| 0.35–0.40 | OVER | 129 | 63-60-6 | 51.2% | 129 | -2.62 | -2.0% |
| 0.35–0.40 | UNDER | 42 | 20-18-4 | 52.6% | 42 | +0.28 | 0.7% |
| 0.40+ | OVER | 513 | 257-237-19 | 52.0% | 513 | -3.47 | -0.7% |
| 0.40+ | UNDER | 123 | 60-58-5 | 50.8% | 123 | -3.03 | -2.5% |

## Signal count

All final lined games with absolute uncapped delta at least 0.15, including passes and blocked plays.

| Signals | Pick | Games | W-L-P | Win rate | Priced games | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| 0 | OVER | 80 | 41-36-3 | 53.2% | 80 | +1.88 | 2.4% |
| 0 | UNDER | 76 | 47-28-1 | 62.7% | 76 | +14.28 | 18.8% |
| 1 | OVER | 547 | 271-251-25 | 51.9% | 547 | -5.26 | -1.0% |
| 1 | UNDER | 357 | 168-167-22 | 50.1% | 357 | -12.79 | -3.6% |
| 2+ | OVER | 523 | 260-244-19 | 51.6% | 523 | -6.70 | -1.3% |
| 2+ | UNDER | 41 | 23-17-1 | 57.5% | 41 | +4.40 | 10.7% |

## Direction balance

Candidate counts include all lined games with an absolute delta of at least 0.20, before grading.

| Stage | OVER | UNDER |
| --- | ---: | ---: |
| Before directional blocks | 1007 | 367 |
| After directional blocks | 792 | 263 |

## Guardrails

| Flag | Games with a line and model |
| --- | ---: |
| EARLY_SEASON_SMALL_SAMPLE | 165 |
| HIGH_WIND_OUT | 66 |
| HIGH_WIND_IN | 21 |
| BULLPEN_TAXED | 635 |
| ANTI_STEAM | 541 |
| DATA_INCOMPLETE | 135 |
| OVEREXTENDED | 865 |
| DIRECTIONAL_BLOCK | 680 |

## Forecast error

- Anchored model: MAE 3.470, RMSE 4.436 runs; correlation 0.211 over 2420 games with closing lines.
- Closing line: MAE 3.467 runs over the same games.
