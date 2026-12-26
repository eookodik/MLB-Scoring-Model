"""Evaluate market-anchored totals against historical odds."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from common import DATA, ROOT, read_frame

ODDS_COLUMNS = ["game_pk", "date", "away_team", "home_team", "open_total", "close_total", "over_odds", "under_odds"]
FLAGS = ("EARLY_SEASON_SMALL_SAMPLE", "HIGH_WIND_OUT", "HIGH_WIND_IN", "BULLPEN_TAXED",
         "ANTI_STEAM", "DATA_INCOMPLETE", "OVEREXTENDED")

MODEL_FEATURES = [
    "close_total", "open_total", "park_factor", "weather_temp_f", "weather_wind_mph",
    "weather_wind_out", "away_lineup_14d_woba", "home_lineup_14d_woba",
    "away_lineup_season_woba", "home_lineup_season_woba",
    *[f"{side}_{feature}" for side in ("away", "home") for feature in (
        "sp_season_fip", "sp_season_whip", "sp_last3_fip", "sp_last3_pitches",
        "sp_days_rest", "bullpen_21d_fip", "bullpen_2d_pitches",
        "bullpen_3d_pitches", "bullpen_back_to_back",
    )],
]


def _truth(frame: pd.DataFrame, name: str, default: bool = False) -> pd.Series:
    if name not in frame:
        return pd.Series(default, index=frame.index)
    values = frame[name].astype("object").where(frame[name].notna(), default)
    return values.astype(str).str.lower().isin(("true", "1"))


def _timestamps(values: pd.Series) -> pd.Series:
    text = values.astype("string")
    zoned = text.str.contains(r"(?:Z|[+-]\d{2}:\d{2})$", case=False, na=False)
    return pd.to_datetime(text.where(zoned), utc=True, errors="coerce")


def _fit_predict(train: pd.DataFrame, target: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Fit standardized ridge and L2-logistic models using training-only imputation."""
    x = train.reindex(columns=MODEL_FEATURES).apply(pd.to_numeric, errors="coerce")
    test = target.reindex(columns=MODEL_FEATURES).apply(pd.to_numeric, errors="coerce")
    x = x.replace([np.inf, -np.inf], np.nan)
    test = test.replace([np.inf, -np.inf], np.nan)
    means = x.mean().fillna(0)
    x, test = x.fillna(means), test.fillna(means)
    scales = x.std(ddof=0).replace(0, 1).fillna(1)
    x = np.column_stack((np.ones(len(x)), ((x - means) / scales).to_numpy()))
    test = np.column_stack((np.ones(len(test)), ((test - means) / scales).to_numpy()))
    penalty = np.eye(x.shape[1]) * 50.0
    penalty[0, 0] = 0
    residual = (train["total_runs"] - train["close_total"]).to_numpy(dtype=float)
    ridge = np.linalg.solve(x.T @ x + penalty, x.T @ residual)
    nonpush = (train["total_runs"] != train["close_total"]).to_numpy()
    design = x[nonpush]
    outcome = (train.loc[nonpush, "total_runs"] > train.loc[nonpush, "close_total"]).to_numpy(dtype=float)
    coefficients = np.zeros(x.shape[1])
    for _ in range(50):
        linear = np.clip(design @ coefficients, -30, 30)
        prob = 1 / (1 + np.exp(-linear))
        weights = prob * (1 - prob)
        gradient = design.T @ (prob - outcome) + penalty @ coefficients
        hessian = design.T @ (weights[:, None] * design) + penalty
        step = np.linalg.solve(hessian, gradient)
        coefficients -= step
        if np.max(np.abs(step)) < 1e-8:
            break
    else:
        raise RuntimeError("Logistic model failed to converge.")
    probability = 1 / (1 + np.exp(-np.clip(test @ coefficients, -30, 30)))
    return test @ ridge, probability


def walk_forward_predictions(features: pd.DataFrame, odds: pd.DataFrame) -> pd.DataFrame:
    """Score only verified pregame rows, with models and thresholds frozen each week."""
    games = predictions(features, odds)
    for name in ("open_captured_at", "close_captured_at"):
        if name not in games:
            games[name] = pd.NaT
    start = pd.to_datetime(games["game_date"], utc=True, errors="coerce")
    snapshot = pd.to_datetime(games.get("snapshot_time", pd.Series(pd.NaT, index=games.index)),
                              utc=True, errors="coerce")
    opening = _timestamps(games["open_captured_at"])
    closing = _timestamps(games["close_captured_at"])
    complete = pd.to_datetime(games["completed_at"], utc=True, errors="coerce")
    ended = pd.to_datetime(games["game_completed_at"], utc=True, errors="coerce")
    local_dates = pd.to_datetime(games["game_date"].astype(str).str[:10], errors="coerce")
    safe = (_truth(games, "verified_history_only") & _truth(games, "snapshot_valid")
            & ~_truth(games, "identity_retrospective", True)
            & ~_truth(games, "weather_retrospective", True)
            & ~_truth(games, "pregame_inputs_missing", True)
            & ~_truth(games, "weather_missing", True)
            & start.notna() & snapshot.notna() & (snapshot <= start - pd.Timedelta(minutes=15))
            & opening.notna() & closing.notna()
            & (opening <= closing) & (closing <= start)
            & games["open_total"].notna() & games["close_total"].notna())
    verified_result = (_truth(games, "stats_verified") & _truth(games, "stats_complete")
                       & games["game_status"].eq("Final") & games["total_runs"].notna()
                       & complete.notna() & ended.notna() & (ended >= start) & (complete >= ended))
    games["point_in_time_inputs"] = safe
    games["verified_result"] = verified_result
    games["edge"] = np.nan
    games["p_over"] = np.nan
    games["anchored_total"] = np.nan
    games["model_train_count"] = 0
    games["tier"] = "PASS"
    games["pick"] = ""
    games["outcome"] = ""
    games["profit_units"] = np.nan
    games["exclusion_reason"] = "UNVERIFIED_PREGAME_INPUT"
    prior_scores = []
    week = local_dates - pd.to_timedelta(local_dates.dt.weekday, unit="D")
    for boundary in sorted(week[local_dates >= pd.Timestamp("2026-05-16")].dropna().unique()):
        boundary = pd.Timestamp(boundary)
        cutoff = boundary.tz_localize("America/New_York").tz_convert("UTC")
        training = safe & verified_result & (local_dates < boundary) & (complete < cutoff)
        testing = safe & (week == boundary) & (local_dates >= pd.Timestamp("2026-05-16"))
        if not testing.any():
            continue
        games.loc[testing, "exclusion_reason"] = "INSUFFICIENT_TRAINING"
        train = games.loc[training]
        decisions = train[train["total_runs"] != train["close_total"]]
        classes = (decisions["total_runs"] > decisions["close_total"]).value_counts()
        if len(train) < 100 or len(classes) != 2 or classes.min() < 20:
            continue
        edge, p_over = _fit_predict(train, games.loc[testing])
        indices = games.index[testing]
        games.loc[indices, "edge"] = edge
        games.loc[indices, "p_over"] = p_over
        games.loc[indices, "anchored_total"] = games.loc[indices, "close_total"] + edge
        games.loc[indices, "model_train_count"] = len(train)
        games.loc[indices, "pick"] = np.where((edge > 0) & (p_over > .5), "OVER",
                                               np.where((edge < 0) & (p_over < .5), "UNDER", ""))
        games.loc[indices, "exclusion_reason"] = "CALIBRATION_WARMUP"
        if len(prior_scores) >= 100:
            thresholds = np.quantile(prior_scores, [.60, .75, .90])
            confidence = np.abs(p_over - .5)
            for label, threshold in zip(("LEAN", "STRONG LEAN", "TOP PRIORITY"), thresholds):
                games.loc[indices[confidence >= threshold], "tier"] = label
            games.loc[indices, "exclusion_reason"] = ""
        prior_scores.extend(np.abs(p_over - .5).tolist())
    over = games["pick"].eq("OVER")
    under = games["pick"].eq("UNDER")
    games["ANTI_STEAM"] = (over & ((games["close_total"] - games["open_total"]) <= -.5)) | (
        under & ((games["close_total"] - games["open_total"]) >= .5))
    games["directional_block"] = (games["ANTI_STEAM"] | (over & _truth(games, "high_wind_in"))
                                  | (under & _truth(games, "bullpen_taxed")))
    blocked = games["directional_block"] | _truth(games, "early_season_small_sample") | games["pick"].eq("")
    games.loc[blocked, "tier"] = "PASS"
    games.loc[games["directional_block"] & games["p_over"].notna(), "exclusion_reason"] = "DIRECTIONAL_GUARDRAIL"
    games["DATA_INCOMPLETE"] = ~safe
    games["guardrails"] = games[list(FLAGS)].apply(
        lambda row: "|".join(row.index[row.fillna(False).astype(bool)]), axis=1)
    bet = games["tier"].ne("PASS") & verified_result
    push = games["total_runs"].eq(games["close_total"])
    win = (over & (games["total_runs"] > games["close_total"])) | (
        under & (games["total_runs"] < games["close_total"]))
    games.loc[bet & push, "outcome"] = "PUSH"
    games.loc[bet & ~push & win, "outcome"] = "WIN"
    games.loc[bet & ~push & ~win, "outcome"] = "LOSS"
    price = games["over_odds"].where(over, games["under_odds"])
    payout = price.where(price > 0, -10000 / price) / 100
    games.loc[bet & price.notna() & push, "profit_units"] = 0.0
    games.loc[bet & price.notna() & ~push & win, "profit_units"] = payout
    games.loc[bet & price.notna() & ~push & ~win, "profit_units"] = -1.0
    games.drop(columns=["diagnostic_outcome", "diagnostic_profit_units"], inplace=True)
    return games


def write_walk_forward_report(games: pd.DataFrame, path) -> None:
    scored = games[games["p_over"].notna()].copy()
    evaluated = scored[_truth(scored, "verified_result")].copy()
    lines = [
        "# 2026 MLB totals walk-forward backtest", "",
        "Models refit weekly on earlier verified games only, beginning May 16. "
        "Logistic P(Over) is conditional on no push; it is not independently probability-calibrated. "
        "Ridge predicts runs above the closing total. L2 regularization and feature imputation use training data only.",
        "Tiers use the 60th, 75th and 90th percentiles of absolute probability distance from 0.5 "
        "from at least 100 earlier out-of-sample scores; both models must agree on direction. "
        "The 90th percentile is a selection rule, not a guarantee of 100–250 plays or profitability.",
        "Inputs require verified pregame identities, weather, and opening and closing odds capture times; "
        "verified prior box scores only. Captured times are supplied by the odds provider and are not independently authenticated. "
        "Missing or unverifiable data are excluded, not reconstructed from final feeds.",
        "The current implementation does not include platoon, Statcast, xFIP, catcher, umpire or schedule-fatigue data; "
        "FIP is not xFIP. These gaps limit the model and this draft is not the requested complete engine.",
        "Pushes count as bets but not in win rate. ROI uses only priced bets, one unit per bet.", "",
        f"Games: {len(games)}; verified pregame inputs: {int(games['point_in_time_inputs'].sum())}; "
        f"out-of-sample predictions: {len(scored)}; verified scored results: {len(evaluated)}.", "",
        "## Tier by side", "", "| Tier | Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for tier in ("TOP PRIORITY", "STRONG LEAN", "LEAN"):
        for pick in ("OVER", "UNDER"):
            lines.append(f"| {tier} | {pick} | {score(games[(games['tier'] == tier) & (games['pick'] == pick)])} |")
    lines += ["", "## Feature correlation & OVER win-rate table", "",
              "Exploratory results on all scored games with verified final results, including passes and blocked games. "
              "Correlations are point-biserial against an OVER win, excluding pushes; ROI uses available OVER prices. "
              "Small samples and multiple comparisons can be misleading.", "",
              "| Feature or combination | Correlation | Games | W-L-P | Win rate | Priced games | Units | ROI |",
              "| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |"]
    warm = pd.to_numeric(evaluated.get("weather_temp_f"), errors="coerce") >= 74
    wind = _truth(evaluated, "weather_wind_out")
    short = _truth(evaluated, "away_sp_short_leash") | _truth(evaluated, "home_sp_short_leash")
    taxed = _truth(evaluated, "bullpen_taxed")
    masks = [("Warm or wind out", warm | wind), ("Short-leash starter", short),
             ("Taxed bullpen", taxed), ("Warm/wind out + short leash", (warm | wind) & short),
             ("Short leash + taxed bullpen", short & taxed)]
    over_result = (evaluated["total_runs"] > evaluated["close_total"]).astype(float)
    nonpush = evaluated["total_runs"] != evaluated["close_total"]
    for label, mask in masks:
        corr = mask[nonpush].astype(float).corr(over_result[nonpush])
        corr_text = f"{corr:.3f}" if pd.notna(corr) else "n/a"
        sample = evaluated[mask].copy()
        win = sample["total_runs"] > sample["close_total"]
        push = sample["total_runs"] == sample["close_total"]
        sample["outcome"] = np.where(push, "PUSH", np.where(win, "WIN", "LOSS"))
        price = sample["over_odds"]
        sample["profit_units"] = np.where(price.notna(), np.where(push, 0,
            np.where(win, np.where(price > 0, price / 100, -100 / price), -1)), np.nan)
        lines.append(f"| {label} | {corr_text} | {score(sample)} |")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_odds(path):
    odds = pd.read_csv(path, dtype={"game_pk": "string"})
    missing = set(ODDS_COLUMNS) - set(odds.columns)
    if missing:
        raise ValueError(f"Odds file missing columns: {', '.join(sorted(missing))}")
    if odds["game_pk"].isna().any() or odds["game_pk"].duplicated().any():
        raise ValueError("Odds game_pk values must be present and unique.")
    if not odds["game_pk"].str.fullmatch(r"\d+").all():
        raise ValueError("Odds game_pk must contain integer MLB game IDs.")
    odds["game_pk"] = odds["game_pk"].astype("int64")
    for column in ("open_total", "close_total", "over_odds", "under_odds"):
        original = odds[column]
        odds[column] = pd.to_numeric(original, errors="coerce")
        if (original.notna() & odds[column].isna()).any() or (~odds[column].dropna().map(math.isfinite)).any():
            raise ValueError(f"Invalid numeric value in odds column {column}.")
    for column in ("open_total", "close_total"):
        if (odds[column].dropna() <= 0).any():
            raise ValueError(f"{column} must be positive.")
    for column in ("over_odds", "under_odds"):
        if (odds[column].dropna().abs() < 100).any():
            raise ValueError(f"{column} must be American odds of at least +100 or at most -100.")
    return odds


def predictions(features: pd.DataFrame, odds: pd.DataFrame) -> pd.DataFrame:
    if odds["game_pk"].duplicated().any():
        raise ValueError("Duplicate odds game_pk values.")
    games = features.merge(
        odds.rename(columns={field: f"{field}_odds" for field in ("date", "away_team", "home_team")}),
        on="game_pk", how="left", validate="one_to_one",
    )
    if not set(odds["game_pk"]).issubset(set(features["game_pk"])):
        raise ValueError("Odds include game_pk values absent from the fetched completed games.")
    for field in ("date", "away_team", "home_team"):
        supplied = games[f"{field}_odds"]
        expected = games["game_date"].astype(str).str[:10] if field == "date" else games[field]
        mismatch = supplied.notna() & (supplied.astype(str).str.strip() != expected.astype(str).str.strip())
        if mismatch.any():
            raise ValueError(f"Odds {field} does not match schedule for game_pk {games.loc[mismatch, 'game_pk'].iloc[0]}.")
    games["anchored_total"] = games["close_total"] + games["total_delta"]
    games["edge"] = games["total_delta"].where(games["close_total"].notna()).round(10)
    games["pick"] = games["edge"].map(lambda x: "OVER" if x > 0 else "UNDER" if x < 0 else "")
    steam = ((games["pick"] == "OVER") & ((games["close_total"] - games["open_total"]) <= -0.5)) | (
        (games["pick"] == "UNDER") & ((games["close_total"] - games["open_total"]) >= 0.5)
    )
    guardrails = pd.DataFrame({
        "EARLY_SEASON_SMALL_SAMPLE": games["early_season_small_sample"].fillna(False).astype(bool),
        "HIGH_WIND_OUT": games["high_wind_out"].fillna(False).astype(bool),
        "HIGH_WIND_IN": games["high_wind_in"].fillna(False).astype(bool),
        "BULLPEN_TAXED": games["bullpen_taxed"].fillna(False).astype(bool),
        "ANTI_STEAM": steam,
        "DATA_INCOMPLETE": (games["pregame_inputs_missing"].fillna(True).astype(bool)
                            | games["weather_missing"].fillna(True).astype(bool)
                            | games["bullpen_workload_missing"].fillna(True).astype(bool)
                            | games["open_total"].isna()),
        "OVEREXTENDED": games["overextended"].fillna(False).astype(bool),
    })
    for name in FLAGS:
        games[name] = guardrails[name]
    games["guardrails"] = guardrails.apply(lambda row: "|".join(row.index[row]), axis=1)
    blocked = (guardrails["ANTI_STEAM"] | (games["pick"].eq("UNDER") & guardrails["BULLPEN_TAXED"])
               | (games["pick"].eq("OVER") & guardrails["HIGH_WIND_IN"]))
    games["directional_block"] = blocked
    direction = games["pick"].map({"OVER": 1, "UNDER": -1}).fillna(0)
    games["signal_count"] = sum(
        (games[name] * direction > 0.05).astype(int) for name in ("bp_delta", "wx_delta", "recent_sp_delta")
    )
    tier_blocked = (blocked | guardrails["EARLY_SEASON_SMALL_SAMPLE"]
                    | guardrails["DATA_INCOMPLETE"] | guardrails["OVEREXTENDED"])
    signed_edge = games["edge"]
    games["tier"] = "PASS"
    games.loc[
        ((signed_edge >= 0.24) & (signed_edge <= 0.30)
         | (signed_edge <= -0.24) & (signed_edge >= -0.30))
        & ~tier_blocked, "tier",
    ] = "TOP PRIORITY"
    games.loc[
        ((signed_edge >= 0.20) & (signed_edge < 0.24)
         | (signed_edge > 0.30) & (signed_edge <= 0.34)
         | (signed_edge <= -0.15) & (signed_edge > -0.24))
        & ~tier_blocked, "tier",
    ] = "STRONG LEAN"
    games.loc[(signed_edge >= 0.15) & (signed_edge < 0.20) & ~tier_blocked, "tier"] = "LEAN"
    available = games["close_total"].notna() & games["total_delta"].notna()
    games.loc[~available, "pick"] = ""
    games["exclusion_reason"] = ""
    games.loc[games["close_total"].isna(), "exclusion_reason"] = "MISSING_CLOSE"
    games.loc[games["total_delta"].isna(), "exclusion_reason"] = "MISSING_DELTA"
    games.loc[available & blocked, "exclusion_reason"] = "DIRECTIONAL_GUARDRAIL"
    valid_result = available & games["total_runs"].notna() & games["game_status"].eq("Final")
    games["outcome"] = ""
    push = games["total_runs"] == games["close_total"]
    win = ((games["pick"] == "OVER") & (games["total_runs"] > games["close_total"])) | (
        (games["pick"] == "UNDER") & (games["total_runs"] < games["close_total"])
    )
    bet = valid_result & games["tier"].ne("PASS")
    games.loc[bet & push, "outcome"] = "PUSH"
    games.loc[bet & ~push & win, "outcome"] = "WIN"
    games.loc[bet & ~push & ~win, "outcome"] = "LOSS"
    price = games["over_odds"].where(games["pick"].eq("OVER"), games["under_odds"])
    payout = price.where(price > 0, -10000 / price) / 100
    games["profit_units"] = math.nan
    games.loc[bet & price.notna() & push, "profit_units"] = 0.0
    games.loc[bet & price.notna() & ~push & win, "profit_units"] = payout
    games.loc[bet & price.notna() & ~push & ~win, "profit_units"] = -1.0
    games["diagnostic_outcome"] = ""
    games.loc[valid_result & push, "diagnostic_outcome"] = "PUSH"
    games.loc[valid_result & ~push & win, "diagnostic_outcome"] = "WIN"
    games.loc[valid_result & ~push & ~win, "diagnostic_outcome"] = "LOSS"
    games["diagnostic_profit_units"] = math.nan
    games.loc[valid_result & price.notna() & push, "diagnostic_profit_units"] = 0.0
    games.loc[valid_result & price.notna() & ~push & win, "diagnostic_profit_units"] = payout
    games.loc[valid_result & price.notna() & ~push & ~win, "diagnostic_profit_units"] = -1.0
    return games


def score(frame: pd.DataFrame) -> str:
    outcomes = frame["outcome"].value_counts()
    wins, losses, pushes = (int(outcomes.get(key, 0)) for key in ("WIN", "LOSS", "PUSH"))
    bets = wins + losses + pushes
    win_rate = f"{wins / (wins + losses):.1%}" if wins + losses else "n/a"
    priced = frame["profit_units"].notna().sum()
    units = f"{frame['profit_units'].sum():+.2f}" if priced else "n/a"
    roi = f"{frame['profit_units'].sum() / priced:.1%}" if priced else "n/a"
    return f"{bets} | {wins}-{losses}-{pushes} | {win_rate} | {priced} | {units} | {roi}"


def write_report(primary: pd.DataFrame, path) -> None:
    lines = [
        "# 2026 MLB totals backtest", "",
        "Historical odds may not have independently verified pre-game closing timestamps; games without odds are excluded from betting results.",
        "Missing pre-game identities are replaced with league priors and flagged DATA_INCOMPLETE.",
        "Retrospective identities, final-feed weather and unverified prior box scores may introduce look-ahead bias; missing weather, open lines, and bullpen workload limit guardrails and adjustments.",
        "Pushes count as bets but not in win rate. ROI uses only bets with supplied American odds.",
        "This is a descriptive, untrained model; results are not evidence of future profitability.", "",
        f"Games: {len(primary)}; missing close: {primary['close_total'].isna().sum()}; "
        f"missing adjustments: {primary['total_delta'].isna().sum()}; "
        f"missing pre-game identities (using priors): "
        f"{primary.get('pregame_inputs_missing', pd.Series(False, index=primary.index)).fillna(True).sum()}; "
        f"retrospective identities: {primary.get('identity_retrospective', pd.Series(False, index=primary.index)).fillna(True).sum()}; "
        f"incomplete prior game history: {primary['history_incomplete'].fillna(True).sum()}; "
        f"missing open: {primary['open_total'].isna().sum()}; "
        f"missing weather: {primary['weather_missing'].fillna(True).sum()}; "
        f"retrospective weather: {primary['weather_retrospective'].fillna(False).sum()}; "
        f"missing park factor: {primary['park_factor_missing'].fillna(True).sum()}; "
        f"missing bullpen workload: {primary['bullpen_workload_missing'].fillna(True).sum()}; "
        f"missing high-leverage history: {primary['bullpen_high_leverage_missing'].fillna(True).sum()}; "
        f"missing recent starter K-BB%: {primary['recent_kbb_missing'].fillna(True).sum()}.", "",
        "## Tier by side", "", "| Tier | Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for tier in ("TOP PRIORITY", "STRONG LEAN", "LEAN"):
        for pick in ("OVER", "UNDER"):
            lines.append(f"| {tier} | {pick} | {score(primary[(primary['tier'] == tier) & (primary['pick'] == pick)])} |")
    lines += [
        "", "## All bets by side", "", "| Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for pick in ("OVER", "UNDER"):
        lines.append(f"| {pick} | {score(primary[primary['pick'] == pick])} |")
    diagnostic = primary[primary["pick"].isin(("OVER", "UNDER"))].copy()
    diagnostic["outcome"] = diagnostic["diagnostic_outcome"]
    diagnostic["profit_units"] = diagnostic["diagnostic_profit_units"]
    lines += ["", "## Edge buckets", "",
              "All final lined games, including passes and blocked plays; buckets use the absolute uncapped delta.",
              "", "| Edge | Pick | Games | W-L-P | Win rate | Priced games | Units | ROI |",
              "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |"]
    raw_edge = diagnostic["raw_total_delta"].abs().round(10)
    for low, high, label in ((.15, .20, "0.15–0.20"), (.20, .25, "0.20–0.25"),
                             (.25, .30, "0.25–0.30"), (.30, .35, "0.30–0.35"),
                             (.35, .40, "0.35–0.40"), (.40, math.inf, "0.40+")):
        for pick in ("OVER", "UNDER"):
            lines.append(f"| {label} | {pick} | {score(diagnostic[(raw_edge >= low) & (raw_edge < high) & diagnostic['pick'].eq(pick)])} |")
    lines += ["", "## Signal count", "",
              "All final lined games with absolute uncapped delta at least 0.15, including passes and blocked plays.",
              "", "| Signals | Pick | Games | W-L-P | Win rate | Priced games | Units | ROI |",
              "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |"]
    for label, mask in (("0", diagnostic["signal_count"].eq(0)),
                        ("1", diagnostic["signal_count"].eq(1)),
                        ("2+", diagnostic["signal_count"].ge(2))):
        for pick in ("OVER", "UNDER"):
            lines.append(f"| {label} | {pick} | {score(diagnostic[mask & (raw_edge >= .15) & diagnostic['pick'].eq(pick)])} |")
    candidates = primary[primary["edge"].abs() >= 0.20]
    lines += ["", "## Direction balance", "",
              "Candidate counts include all lined games with an absolute delta of at least 0.20, before grading.",
              "", "| Stage | OVER | UNDER |", "| --- | ---: | ---: |"]
    for label, frame in (("Before directional blocks", candidates),
                         ("After directional blocks", candidates[~candidates["directional_block"]])):
        lines.append(f"| {label} | {frame['pick'].eq('OVER').sum()} | {frame['pick'].eq('UNDER').sum()} |")
    lines += ["", "## Guardrails", "", "| Flag | Games with a line and model |", "| --- | ---: |"]
    eligible = primary["close_total"].notna() & primary["total_delta"].notna()
    for flag in FLAGS:
        lines.append(f"| {flag} | {int((primary[flag] & eligible).sum())} |")
    lines.append(f"| DIRECTIONAL_BLOCK | {int((primary['directional_block'] & eligible).sum())} |")
    lines += ["", "## Forecast error", ""]
    valid = primary["anchored_total"].notna() & primary["total_runs"].notna() & primary["game_status"].eq("Final")
    forecast = primary.loc[valid, "anchored_total"]
    actual = primary.loc[valid, "total_runs"]
    if valid.any():
        error = forecast - actual
        correlation = forecast.corr(actual) if len(forecast) >= 2 and forecast.nunique() > 1 and actual.nunique() > 1 else math.nan
        correlation_text = f"{correlation:.3f}" if math.isfinite(correlation) else "n/a"
        lines.append(
            f"- Anchored model: MAE {error.abs().mean():.3f}, RMSE {(error.pow(2).mean() ** 0.5):.3f} runs; "
            f"correlation {correlation_text} over {valid.sum()} games with closing lines."
        )
        market_mae = (primary.loc[valid, "close_total"] - actual).abs().mean()
        lines.append(f"- Closing line: MAE {market_mae:.3f} runs over the same games.")
    else:
        lines.append("- Anchored model: no evaluable games.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    features = read_frame(DATA / "features_2026")
    if features.empty:
        raise ValueError("No feature rows found; run build_features.py first.")
    odds = load_odds(DATA / "historical_odds_2026.csv")
    model = walk_forward_predictions(features, odds)
    model.to_csv(DATA / "backtest_predictions_2026.csv", index=False)
    write_walk_forward_report(model, ROOT / "results" / "backtest_summary.md")
    print(f"Wrote {len(features)} predictions and results/backtest_summary.md.")


if __name__ == "__main__":
    main()
