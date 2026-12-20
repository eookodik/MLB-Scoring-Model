# 2026 MLB totals backtest

Historical odds may not have independently verified pre-game closing timestamps; games without odds are excluded from betting results.
Missing pre-game identities are replaced with league priors and flagged DATA_INCOMPLETE.
Retrospective identities and unverified final box scores are flagged DATA_INCOMPLETE; they may introduce look-ahead bias.
Pushes count as bets but not in win rate. ROI uses only bets with supplied American odds.
This is a descriptive, untrained model; results are not evidence of future profitability.

Games: 2430; missing close: 9; missing projections: 0; missing pre-game identities (using priors): 1; retrospective identities: 2198; incomplete prior game history: 2429.

## Sensitivity

| Market weight | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| 0.70 | 1464 | 690-702-72 | 49.6% | 1464 | -79.44 | -5.4% |
| 0.75 | 1275 | 614-602-59 | 50.5% | 1275 | -48.97 | -3.8% |
| 0.80 | 996 | 494-458-44 | 51.9% | 996 | -12.87 | -1.3% |

## Default weight by tier

| Tier | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| TOP PRIORITY | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| STRONG LEAN | 729 | 368-331-30 | 52.6% | 729 | -0.34 | -0.0% |
| LEAN | 546 | 246-271-29 | 47.6% | 546 | -48.63 | -8.9% |
| PASS | 0 | 0-0-0 | n/a | 0 | n/a | n/a |

## Default weight by pick

| Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| OVER | 1190 | 573-561-56 | 50.5% | 1190 | -44.49 | -3.7% |
| UNDER | 85 | 41-41-3 | 50.0% | 85 | -4.48 | -5.3% |

## Guardrails

| Flag | Games with a line and model |
| --- | ---: |
| EARLY_SEASON_SMALL_SAMPLE | 165 |
| HIGH_WIND_OUT | 1 |
| BULLPEN_TAXED | 1402 |
| ANTI_STEAM | 850 |
| DATA_INCOMPLETE | 2421 |

## Forecast error

- Raw model: MAE 3.574, RMSE 4.482 runs; correlation 0.131 over 2429 games, regardless of odds availability.
- Market weight 0.70: MAE 3.473 runs over 2420 games.
- Market weight 0.75: MAE 3.471 runs over 2420 games.
- Market weight 0.80: MAE 3.470 runs over 2420 games.
