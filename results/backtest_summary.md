# 2026 MLB totals backtest

Historical odds may not have independently verified pre-game closing timestamps; games without odds are excluded from betting results.
Missing pre-game identities are replaced with league priors and flagged DATA_INCOMPLETE.
Retrospective identities and unverified prior box scores may introduce look-ahead bias; missing weather, open lines, and bullpen workload limit guardrails and adjustments.
Pushes count as bets but not in win rate. ROI uses only bets with supplied American odds.
This is a descriptive, untrained model; results are not evidence of future profitability.

Games: 2430; missing close: 9; missing adjustments: 0; missing pre-game identities (using priors): 1; retrospective identities: 2198; incomplete prior game history: 2429; missing open: 9; missing weather: 2201; missing park factor: 0; missing bullpen workload: 69.

## Tier by side

| Tier | Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| TOP PRIORITY | OVER | 487 | 224-238-25 | 48.5% | 487 | -32.42 | -6.7% |
| TOP PRIORITY | UNDER | 312 | 137-155-20 | 46.9% | 312 | -29.48 | -9.4% |
| STRONG LEAN | OVER | 128 | 63-63-2 | 50.0% | 128 | -4.61 | -3.6% |
| STRONG LEAN | UNDER | 109 | 56-45-8 | 55.4% | 109 | +6.87 | 6.3% |
| LEAN | OVER | 104 | 56-46-2 | 54.9% | 104 | +5.40 | 5.2% |
| LEAN | UNDER | 70 | 32-35-3 | 47.8% | 70 | -5.57 | -8.0% |

## All bets by side

| Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| OVER | 719 | 343-347-29 | 49.7% | 719 | -31.64 | -4.4% |
| UNDER | 491 | 225-235-31 | 48.9% | 491 | -28.18 | -5.7% |

## Direction balance

Candidate counts include all lined games with an absolute delta of at least 0.20, before grading.

| Stage | OVER | UNDER |
| --- | ---: | ---: |
| Before directional blocks | 997 | 746 |
| After directional blocks | 719 | 491 |

## Guardrails

| Flag | Games with a line and model |
| --- | ---: |
| EARLY_SEASON_SMALL_SAMPLE | 165 |
| HIGH_WIND_OUT | 1 |
| BULLPEN_TAXED | 679 |
| ANTI_STEAM | 625 |
| DATA_INCOMPLETE | 1 |
| DIRECTIONAL_BLOCK | 770 |

## Forecast error

- Anchored model: MAE 3.489, RMSE 4.470 runs; correlation 0.199 over 2420 games with closing lines.
- Closing line: MAE 3.467 runs over the same games.
