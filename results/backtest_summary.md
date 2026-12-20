# 2026 MLB totals backtest

Historical odds may not have independently verified pre-game closing timestamps; missing odds or verified pre-game inputs are excluded.
Pushes count as bets but not in win rate. ROI uses only bets with supplied American odds.
This is a descriptive, untrained model; results are not evidence of future profitability.

Games: 2430; missing close: 2430; missing pre-game inputs: 2197.

## Sensitivity

| Market weight | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| 0.70 | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| 0.75 | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| 0.80 | 0 | 0-0-0 | n/a | 0 | n/a | n/a |

## Default weight by tier

| Tier | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| TOP PRIORITY | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| STRONG LEAN | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| LEAN | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| PASS | 0 | 0-0-0 | n/a | 0 | n/a | n/a |

## Guardrails

| Flag | Games with a line and model |
| --- | ---: |
| EARLY_SEASON_SMALL_SAMPLE | 0 |
| HIGH_WIND_OUT | 0 |
| BULLPEN_TAXED | 0 |
| ANTI_STEAM | 0 |
| DATA_INCOMPLETE | 0 |

## Forecast error

- Market weight 0.70: no evaluable games.
- Market weight 0.75: no evaluable games.
- Market weight 0.80: no evaluable games.
