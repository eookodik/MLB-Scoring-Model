"""Evaluate market-anchored totals against historical odds."""

from __future__ import annotations

import math

import pandas as pd

from common import DATA, ROOT, read_frame

WEIGHTS = (0.70, 0.75, 0.80)
ODDS_COLUMNS = ["game_pk", "date", "away_team", "home_team", "open_total", "close_total", "over_odds", "under_odds"]
FLAGS = ("EARLY_SEASON_SMALL_SAMPLE", "HIGH_WIND_OUT", "BULLPEN_TAXED", "ANTI_STEAM", "DATA_INCOMPLETE")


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


def predictions(features: pd.DataFrame, odds: pd.DataFrame, weight: float) -> pd.DataFrame:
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
    games["anchored_total"] = weight * games["close_total"] + (1 - weight) * games["raw_model_total"]
    games["edge"] = (games["anchored_total"] - games["close_total"]).round(10)
    games["pick"] = games["edge"].map(lambda x: "OVER" if x > 0 else "UNDER" if x < 0 else "")
    steam = ((games["pick"] == "OVER") & ((games["close_total"] - games["open_total"]) <= -0.5)) | (
        (games["pick"] == "UNDER") & ((games["close_total"] - games["open_total"]) >= 0.5)
    )
    guardrails = pd.DataFrame({
        "EARLY_SEASON_SMALL_SAMPLE": games["early_season_small_sample"].fillna(False).astype(bool),
        "HIGH_WIND_OUT": games["high_wind_out"].fillna(False).astype(bool),
        "BULLPEN_TAXED": games["bullpen_taxed"].fillna(False).astype(bool),
        "ANTI_STEAM": steam,
        "DATA_INCOMPLETE": (
            games["weather_missing"].fillna(True).astype(bool)
            | games["bullpen_workload_missing"].fillna(True).astype(bool)
            | games["park_factor_missing"].fillna(True).astype(bool)
            | games["history_incomplete"].fillna(True).astype(bool)
            | games.get("pregame_inputs_missing", pd.Series(False, index=games.index)).fillna(True).astype(bool)
            | games.get("identity_retrospective", pd.Series(False, index=games.index)).fillna(True).astype(bool)
            | games["open_total"].isna()
        ),
    })
    for name in FLAGS:
        games[name] = guardrails[name]
    games["guardrails"] = guardrails.apply(lambda row: "|".join(row.index[row]), axis=1)
    edge = games["edge"].abs()
    games["tier"] = "PASS"
    games.loc[edge >= 0.20, "tier"] = "LEAN"
    games.loc[edge >= 0.30, "tier"] = "STRONG LEAN"
    games.loc[(edge >= 0.45) & ~guardrails.any(axis=1), "tier"] = "TOP PRIORITY"
    available = games["close_total"].notna() & games["raw_model_total"].notna()
    games.loc[~available, "pick"] = ""
    games["exclusion_reason"] = ""
    games.loc[games["close_total"].isna(), "exclusion_reason"] = "MISSING_CLOSE"
    games.loc[games["raw_model_total"].isna(), "exclusion_reason"] = "MISSING_PREGAME_INPUTS"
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


def write_report(models: dict[float, pd.DataFrame], path) -> None:
    primary = models[0.75]
    lines = [
        "# 2026 MLB totals backtest", "",
        "Historical odds may not have independently verified pre-game closing timestamps; games without odds are excluded from betting results.",
        "Missing pre-game identities are replaced with league priors and flagged DATA_INCOMPLETE.",
        "Retrospective identities and unverified final box scores are flagged DATA_INCOMPLETE; they may introduce look-ahead bias.",
        "Pushes count as bets but not in win rate. ROI uses only bets with supplied American odds.",
        "This is a descriptive, untrained model; results are not evidence of future profitability.", "",
        f"Games: {len(primary)}; missing close: {primary['close_total'].isna().sum()}; "
        f"missing projections: {primary['raw_model_total'].isna().sum()}; "
        f"missing pre-game identities (using priors): "
        f"{primary.get('pregame_inputs_missing', pd.Series(False, index=primary.index)).fillna(True).sum()}; "
        f"retrospective identities: {primary.get('identity_retrospective', pd.Series(False, index=primary.index)).fillna(True).sum()}; "
        f"incomplete prior game history: {primary['history_incomplete'].fillna(True).sum()}.", "",
        "## Sensitivity", "", "| Market weight | Bets | W-L-P | Win rate | Priced bets | Units | ROI |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for weight, frame in models.items():
        lines.append(f"| {weight:.2f} | {score(frame)} |")
    lines += ["", "## Default weight by tier", "", "| Tier | Bets | W-L-P | Win rate | Priced bets | Units | ROI |", "| --- | ---: | --- | ---: | ---: | ---: | ---: |"]
    for tier in ("TOP PRIORITY", "STRONG LEAN", "LEAN", "PASS"):
        lines.append(f"| {tier} | {score(primary[primary['tier'] == tier])} |")
    lines += ["", "## Default weight by pick", "", "| Pick | Bets | W-L-P | Win rate | Priced bets | Units | ROI |", "| --- | ---: | --- | ---: | ---: | ---: | ---: |"]
    for pick in ("OVER", "UNDER"):
        lines.append(f"| {pick} | {score(primary[primary['pick'] == pick])} |")
    lines += ["", "## Guardrails", "", "| Flag | Games with a line and model |", "| --- | ---: |"]
    eligible = primary["close_total"].notna() & primary["raw_model_total"].notna()
    for flag in FLAGS:
        lines.append(f"| {flag} | {int((primary[flag] & eligible).sum())} |")
    lines += ["", "## Forecast error", ""]
    valid = primary["raw_model_total"].notna() & primary["total_runs"].notna() & primary["game_status"].eq("Final")
    raw = primary.loc[valid, "raw_model_total"]
    actual = primary.loc[valid, "total_runs"]
    if valid.any():
        error = raw - actual
        correlation = raw.corr(actual) if len(raw) >= 2 and raw.nunique() > 1 and actual.nunique() > 1 else math.nan
        correlation_text = f"{correlation:.3f}" if math.isfinite(correlation) else "n/a"
        lines.append(
            f"- Raw model: MAE {error.abs().mean():.3f}, RMSE {(error.pow(2).mean() ** 0.5):.3f} runs; "
            f"correlation {correlation_text} over {valid.sum()} games, regardless of odds availability."
        )
    else:
        lines.append("- Raw model: no evaluable games.")
    for weight, frame in models.items():
        valid = frame["anchored_total"].notna() & frame["total_runs"].notna() & frame["game_status"].eq("Final")
        mae = (frame.loc[valid, "anchored_total"] - frame.loc[valid, "total_runs"]).abs().mean()
        lines.append(f"- Market weight {weight:.2f}: MAE {mae:.3f} runs over {valid.sum()} games." if valid.any() else f"- Market weight {weight:.2f}: no evaluable games.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    features = read_frame(DATA / "features_2026")
    if features.empty:
        raise ValueError("No feature rows found; run build_features.py first.")
    odds = load_odds(DATA / "historical_odds_2026.csv")
    models = {weight: predictions(features, odds, weight) for weight in WEIGHTS}
    models[0.75].to_csv(DATA / "backtest_predictions_2026.csv", index=False)
    write_report(models, ROOT / "results" / "backtest_summary.md")
    print(f"Wrote {len(features)} predictions and results/backtest_summary.md.")


if __name__ == "__main__":
    main()
