# 2026 MLB totals walk-forward backtest

Models refit weekly on earlier verified games only, beginning May 16. Logistic P(Over) is conditional on no push; it is not independently probability-calibrated. Ridge predicts runs above the closing total. L2 regularization and feature imputation use training data only.
Tiers use the 60th, 75th and 90th percentiles of absolute probability distance from 0.5 from at least 100 earlier out-of-sample scores; both models must agree on direction. The 90th percentile is a selection rule, not a guarantee of 100–250 plays or profitability.
Inputs require verified pregame identities, weather, and opening and closing odds capture times; verified prior box scores only. Captured times are supplied by the odds provider and are not independently authenticated. Missing or unverifiable data are excluded, not reconstructed from final feeds.
The current implementation does not include platoon, Statcast, xFIP, catcher, umpire or schedule-fatigue data; FIP is not xFIP. These gaps limit the model and this draft is not the requested complete engine.
Pushes count as bets but not in win rate. ROI uses only priced bets, one unit per bet.

Games: 2430; verified pregame inputs: 0; out-of-sample predictions: 0; verified scored results: 0.

## Tier by side

| Tier | Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| TOP PRIORITY | OVER | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| TOP PRIORITY | UNDER | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| STRONG LEAN | OVER | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| STRONG LEAN | UNDER | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| LEAN | OVER | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| LEAN | UNDER | 0 | 0-0-0 | n/a | 0 | n/a | n/a |

## Feature correlation & OVER win-rate table

Exploratory results on all scored games with verified final results, including passes and blocked games. Correlations are point-biserial against an OVER win, excluding pushes; ROI uses available OVER prices. Small samples and multiple comparisons can be misleading.

| Feature or combination | Correlation | Games | W-L-P | Win rate | Priced games | Units | ROI |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| Warm or wind out | n/a | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| Short-leash starter | n/a | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| Taxed bullpen | n/a | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| Warm/wind out + short leash | n/a | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
| Short leash + taxed bullpen | n/a | 0 | 0-0-0 | n/a | 0 | n/a | n/a |
