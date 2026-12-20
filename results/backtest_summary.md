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
| TOP PRIORITY | OVER | 105 | 49-51-5 | 49.0% | 105 | -5.41 | -5.2% |
| TOP PRIORITY | UNDER | 3 | 2-1-0 | 66.7% | 3 | +0.81 | 27.1% |
| STRONG LEAN | OVER | 176 | 79-92-5 | 46.2% | 176 | -19.57 | -11.1% |
| STRONG LEAN | UNDER | 69 | 31-35-3 | 47.0% | 69 | -5.89 | -8.5% |
| LEAN | OVER | 642 | 315-303-24 | 51.0% | 642 | -14.19 | -2.2% |
| LEAN | UNDER | 142 | 77-59-6 | 56.6% | 142 | +11.27 | 7.9% |

## All bets by side

| Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| OVER | 923 | 443-446-34 | 49.8% | 923 | -39.17 | -4.2% |
| UNDER | 214 | 110-95-9 | 53.7% | 214 | +6.19 | 2.9% |

## Edge buckets

All final lined games, including passes and blocked plays; buckets use the absolute uncapped delta.

| Edge | Pick | Games | W-L-P | Win rate | Priced games | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| 0.15–0.20 | OVER | 149 | 71-70-8 | 50.4% | 149 | -5.37 | -3.6% |
| 0.15–0.20 | UNDER | 89 | 53-33-3 | 61.6% | 89 | +15.22 | 17.1% |
| 0.20–0.25 | OVER | 135 | 69-61-5 | 53.1% | 135 | +1.92 | 1.4% |
| 0.20–0.25 | UNDER | 80 | 42-36-2 | 53.8% | 80 | +2.05 | 2.6% |
| 0.25–0.30 | OVER | 123 | 69-46-8 | 60.0% | 123 | +17.08 | 13.9% |
| 0.25–0.30 | UNDER | 60 | 34-23-3 | 59.6% | 60 | +8.74 | 14.6% |
| 0.30–0.35 | OVER | 116 | 60-52-4 | 53.6% | 116 | +3.25 | 2.8% |
| 0.30–0.35 | UNDER | 45 | 16-26-3 | 38.1% | 45 | -11.11 | -24.7% |
| 0.35–0.40 | OVER | 119 | 54-61-4 | 47.0% | 119 | -11.81 | -9.9% |
| 0.35–0.40 | UNDER | 42 | 23-17-2 | 57.5% | 42 | +4.15 | 9.9% |
| 0.40+ | OVER | 598 | 293-282-23 | 51.0% | 598 | -15.54 | -2.6% |
| 0.40+ | UNDER | 99 | 47-48-4 | 49.5% | 99 | -4.84 | -4.9% |

## Signal count

All final lined games with absolute uncapped delta at least 0.15, including passes and blocked plays.

| Signals | Pick | Games | W-L-P | Win rate | Priced games | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| 0 | OVER | 59 | 25-31-3 | 44.6% | 59 | -7.92 | -13.4% |
| 0 | UNDER | 65 | 43-22-0 | 66.2% | 65 | +16.83 | 25.9% |
| 1 | OVER | 464 | 240-203-21 | 54.2% | 464 | +15.24 | 3.3% |
| 1 | UNDER | 311 | 150-145-16 | 50.8% | 311 | -7.13 | -2.3% |
| 2+ | OVER | 717 | 351-338-28 | 50.9% | 717 | -17.78 | -2.5% |
| 2+ | UNDER | 39 | 22-16-1 | 57.9% | 39 | +4.50 | 11.5% |

## Direction balance

Candidate counts include all lined games with an absolute delta of at least 0.20, before grading.

| Stage | OVER | UNDER |
| --- | ---: | ---: |
| Before directional blocks | 1091 | 326 |
| After directional blocks | 853 | 190 |

## Guardrails

| Flag | Games with a line and model |
| --- | ---: |
| EARLY_SEASON_SMALL_SAMPLE | 165 |
| HIGH_WIND_OUT | 66 |
| HIGH_WIND_IN | 21 |
| BULLPEN_TAXED | 1133 |
| ANTI_STEAM | 543 |
| DATA_INCOMPLETE | 135 |
| OVEREXTENDED | 625 |
| DIRECTIONAL_BLOCK | 783 |

## Forecast error

- Anchored model: MAE 3.470, RMSE 4.434 runs; correlation 0.212 over 2420 games with closing lines.
- Closing line: MAE 3.467 runs over the same games.
