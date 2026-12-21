"""Evaluate market-anchored totals against historical odds."""

from __future__ import annotations

import math

import pandas as pd

from common import DATA, ROOT, read_frame

ODDS_COLUMNS = ["game_pk", "date", "away_team", "home_team", "open_total", "close_total", "over_odds", "under_odds"]
FLAGS = ("EARLY_SEASON_SMALL_SAMPLE", "HIGH_WIND_OUT", "HIGH_WIND_IN", "BULLPEN_TAXED",
         "ANTI_STEAM", "DATA_INCOMPLETE", "OVEREXTENDED")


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
    model = predictions(features, odds)
    model.to_csv(DATA / "backtest_predictions_2026.csv", index=False)
    write_report(model, ROOT / "results" / "backtest_summary.md")
    print(f"Wrote {len(features)} predictions and results/backtest_summary.md.")


if __name__ == "__main__":
    main()
