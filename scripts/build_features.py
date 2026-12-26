"""Build prior-date features using snapshots and flagged retrospective box scores."""

from __future__ import annotations

import math
import re
import hashlib
from pathlib import Path
import pandas as pd

from common import CACHE, DATA, read_frame, read_json, write_frame, write_json

LEAGUE_FIP = 4.15
LEAGUE_WHIP = 1.28
LEAGUE_WOBA = 0.312
BULLPEN_FIP = 4.05
FIP_CONSTANT = 3.10
# Approximate run factors keyed by home team ID; neutral when unknown.
PARK_FACTORS = {
    108: 0.99, 109: 1.02, 110: 0.99, 111: 1.04, 112: 1.00,
    113: 1.04, 114: 0.98, 115: 1.15, 116: 0.98, 117: 0.99,
    118: 0.98, 119: 1.00, 120: 1.00, 121: 0.98, 133: 1.00,
    134: 0.97, 135: 0.96, 136: 0.96, 137: 0.97, 138: 1.00,
    139: 0.98, 140: 1.00, 141: 1.01, 142: 1.00, 143: 1.02,
    144: 1.00, 145: 1.02, 146: 0.97, 147: 1.02, 158: 1.00,
}
ORDER_WEIGHTS = [1.15, 1.12, 1.09, 1.06, 1.03, 1.00, 0.97, 0.94, 0.91]
BULLPEN_TAXED_2D_PITCHES = 175
BULLPEN_TAXED_3D_PITCHES = 225
OVEREXTENDED_OVER_LIMIT = 0.34
OVEREXTENDED_UNDER_LIMIT = 0.30


def innings_outs(value) -> int:
    text = str(value)
    if text in ("", "nan", "None"):
        return 0
    parts = text.split(".")
    if len(parts) > 2 or not parts[0].isdigit() or (len(parts) == 2 and parts[1] not in ("0", "1", "2")):
        raise ValueError(f"Invalid baseball innings: {value}")
    return int(parts[0]) * 3 + (int(parts[1]) if len(parts) == 2 else 0)


def total(frame: pd.DataFrame, column: str) -> float:
    if column not in frame:
        return 0.0
    return float(pd.to_numeric(frame[column], errors="coerce").fillna(0).sum())


def pitching(frame: pd.DataFrame, prior_innings: float = 0, prior_fip: float = LEAGUE_FIP) -> tuple[float, float, float]:
    innings = sum(innings_outs(value) for value in frame.get("IP", [])) / 3
    denominator = innings + prior_innings
    if not denominator:
        return prior_fip, LEAGUE_WHIP, 0.0
    numerator = 13 * total(frame, "HR") + 3 * (total(frame, "BB") + total(frame, "HBP")) - 2 * total(frame, "SO")
    fip = (numerator + (prior_fip - FIP_CONSTANT) * prior_innings) / denominator + FIP_CONSTANT
    whip = (total(frame, "BB") + total(frame, "H") + LEAGUE_WHIP * prior_innings) / denominator
    return fip, whip, innings


def woba(frame: pd.DataFrame, prior_pa: float = 40) -> float:
    ab, hits = total(frame, "AB"), total(frame, "H")
    doubles, triples, homers = (total(frame, name) for name in ("2B", "3B", "HR"))
    walks, ibb, hbp, sf = (total(frame, name) for name in ("BB", "IBB", "HBP", "SF"))
    singles = hits - doubles - triples - homers
    numerator = 0.69 * (walks - ibb) + 0.72 * hbp + 0.89 * singles + 1.27 * doubles + 1.62 * triples + 2.10 * homers
    denominator = ab + walks - ibb + hbp + sf
    return (numerator + LEAGUE_WOBA * prior_pa) / (denominator + prior_pa)


def prior_rows(frame: pd.DataFrame, date: str, days: int | None = None) -> pd.DataFrame:
    cutoff = pd.Timestamp(date, tz="America/New_York").tz_convert("UTC")
    mask = (frame["date"] < date) & (frame["completed_at"] < cutoff)
    if days is not None:
        mask &= frame["date"] >= (pd.Timestamp(date) - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    return frame.loc[mask]


def weather_adjustment(info: dict) -> tuple[float, float, bool, bool]:
    closed = str(info.get("closed_roof", "")).lower() in ("true", "1")
    if closed:
        return 1.0, 0.0, False, False
    temp = pd.to_numeric(info.get("temp"), errors="coerce")
    wind = str(info.get("wind") or "")
    match = re.search(r"(\d+(?:\.\d+)?)\s*mph\b", wind, re.I)
    speed = float(match.group(1)) if match else 0.0
    outward = bool(re.search(r"\bout\s+to\b", wind, re.I))
    inward = bool(re.search(r"\bin\s+from\b", wind, re.I))
    calm = bool(re.search(r"\bcalm\b", wind, re.I))
    crosswind = bool(re.search(r"\b(?:left to right|right to left|l to r|r to l)\b", wind, re.I))
    missing = pd.isna(temp) or (not calm and (not match or (speed > 0 and not (outward or inward or crosswind))))
    temperature_factor = 1.0 if pd.isna(temp) else max(0.90, min(1.10, 1 + (temp - 72) * 0.003))
    wind_factor = max(0.90, min(1.10, 1 + speed * 0.003 * (1 if outward else -1 if inward else 0)))
    return temperature_factor * wind_factor, speed, outward, missing


def kbb_rate(frame: pd.DataFrame) -> float | None:
    if "batters_faced" not in frame or frame.empty:
        return None
    faced = pd.to_numeric(frame["batters_faced"], errors="coerce")
    if faced.isna().any() or faced.sum() <= 0:
        return None
    return (total(frame, "SO") - total(frame, "BB")) / faced.sum()


def back_to_back_high_leverage(frame: pd.DataFrame, date: str) -> int | None:
    if "high_leverage" not in frame or frame["high_leverage"].isna().any():
        return None
    high = frame[frame["high_leverage"].astype(str).str.lower().isin(("true", "1"))]
    days = {(pd.Timestamp(date) - pd.Timedelta(days=offset)).strftime("%Y-%m-%d") for offset in (1, 2)}
    return sum(days.issubset(set(group["date"])) for _, group in high.groupby("player_id"))


def lineup_ids(value) -> list[int]:
    if not isinstance(value, str):
        return []
    try:
        ids = [int(item) for item in value.split(",")]
    except ValueError:
        return []
    return ids if len(ids) == 9 and len(set(ids)) == 9 and all(player > 0 for player in ids) else []


def build_features(games: pd.DataFrame, details: pd.DataFrame, stats: pd.DataFrame, verified_only: bool = False) -> pd.DataFrame:
    if games.empty:
        return pd.DataFrame()
    if details.empty:
        raise ValueError("No completed game feeds; fetch data first.")
    for column in ("game_pk", "completed_at", "game_completed_at", "stats_complete", "snapshot_valid"):
        if column not in details:
            raise ValueError(f"Game details missing {column}; refresh cached feeds.")
    games = games.drop_duplicates(subset=["game_pk"], keep="last")
    details = details.drop_duplicates(subset=["game_pk"], keep="last")
    if "stats_verified" not in details:
        details["stats_verified"] = False
    if verified_only:
        verified = details["stats_verified"].fillna(False).astype(str).str.lower().isin(("true", "1"))
        stats = stats[stats["game_pk"].isin(details.loc[verified, "game_pk"])].copy()
        # These fields were copied from the current final feed, even for verified snapshots.
        for column in ("batters_faced", "high_leverage"):
            if column in stats:
                stats[column] = math.nan
    stats_key = ["game_pk", "player_id", "role"]
    if "side" in stats:
        stats_key.append("side")
    stats = stats.drop_duplicates(subset=stats_key, keep="last")
    stats = stats.merge(details[["game_pk", "completed_at"]], on="game_pk", how="left", validate="many_to_one")
    stats["completed_at"] = pd.to_datetime(stats["completed_at"], utc=True, errors="coerce")
    stats["date"] = stats["game_date"].astype(str).str[:10]
    grouped_players = {key: group for key, group in stats.groupby(["role", "player_id"])}
    grouped_bullpens = {key: group for key, group in stats[stats["role"] == "reliever"].groupby("team_id")}
    empty = stats.iloc[0:0]
    history = games.merge(details[["game_pk", "completed_at", "game_completed_at", "stats_complete", "stats_verified"]],
                          on="game_pk", how="left", validate="one_to_one")
    history["date"] = history["game_date"].astype(str).str[:10]
    history["completed_at"] = pd.to_datetime(history["completed_at"], utc=True, errors="coerce")
    history["game_completed_at"] = pd.to_datetime(history["game_completed_at"], utc=True, errors="coerce")
    missing_history = {}
    league_rates = {}
    league_starters = stats[stats["role"] == "starter"]
    league_batters = stats[stats["role"] == "batter"]
    first_date = min(games["game_date"].astype(str).str[:10])
    rows = []
    for game in games.merge(details, on="game_pk", how="left", validate="one_to_one").to_dict("records"):
        date = str(game["game_date"])[:10]
        result = dict(game)
        result["early_season_small_sample"] = (pd.Timestamp(date) - pd.Timestamp(first_date)).days < 14
        valid = str(game.get("snapshot_valid", "")).lower() in ("true", "1")
        retrospective = str(game.get("identity_retrospective", "")).lower() in ("true", "1")
        if verified_only and retrospective:
            valid = False
        result["pregame_inputs_missing"] = False
        result["identity_retrospective"] = retrospective or not valid
        cutoff = pd.Timestamp(date, tz="America/New_York").tz_convert("UTC")
        if date not in missing_history:
            earlier = history[(history["date"] < date) & (history["game_completed_at"].isna() | (history["game_completed_at"] < cutoff))]
            missing_history[date] = bool(
                (earlier["completed_at"].isna() | (earlier["completed_at"] >= cutoff)
                 | ~earlier["stats_complete"].fillna(False).astype(bool)
                 | ~earlier["stats_verified"].fillna(False).astype(bool)).any()
            )
            starters = prior_rows(league_starters, date)
            batters = prior_rows(league_batters, date)
            league_fip, _, _ = pitching(starters, prior_innings=1000)
            league_woba = 0.6 * woba(prior_rows(batters, date, 14), prior_pa=1000) + 0.4 * woba(batters, prior_pa=1000)
            league_rates[date] = league_fip, league_woba
        result["history_incomplete"] = missing_history[date]
        for side in ("away", "home"):
            use_identities = valid or (retrospective and not verified_only)
            sp = pd.to_numeric(game.get(f"{side}_sp_id"), errors="coerce") if use_identities else math.nan
            ids = lineup_ids(game.get(f"{side}_lineup_ids")) if use_identities else []
            result["pregame_inputs_missing"] |= pd.isna(sp) or sp <= 0 or sp % 1 != 0 or len(ids) != 9
            starts = prior_rows(grouped_players.get(("starter", sp), empty), date).sort_values(["date", "game_pk"])
            last3 = starts.tail(3)
            pitches = pd.to_numeric(last3.get("pitches", pd.Series(dtype=float)), errors="coerce")
            result[f"{side}_sp_last3_pitches"] = (
                float(pitches.mean()) if len(pitches) == 3 and pitches.notna().all() else math.nan
            )
            result[f"{side}_sp_short_leash"] = (
                result[f"{side}_sp_last3_pitches"] < 82
                if pd.notna(result[f"{side}_sp_last3_pitches"]) else math.nan
            )
            result[f"{side}_sp_days_rest"] = (
                (pd.Timestamp(date) - pd.Timestamp(starts.iloc[-1]["date"])).days - 1
                if not starts.empty else math.nan
            )
            result[f"{side}_sp_last3_fip"] = pitching(last3, prior_innings=25)[0]
            result[f"{side}_sp_last3_kbb"] = kbb_rate(last3)
            for label, sample in (("season", starts), ("last5", starts.tail(5))):
                fip, whip, innings = pitching(sample, prior_innings=25)
                result.update({f"{side}_sp_{label}_fip": fip, f"{side}_sp_{label}_whip": whip, f"{side}_sp_{label}_ip": innings})
                result[f"{side}_sp_{label}_kbb"] = kbb_rate(sample)
            result[f"{side}_sp_recent_starts"] = min(len(starts), 5)
            rates = []
            for player in ids:
                batting = prior_rows(grouped_players.get(("batter", player), empty), date)
                recent = prior_rows(batting, date, 14)
                rates.append((woba(recent), woba(batting)))
            for index, label in enumerate(("14d", "season")):
                result[f"{side}_lineup_{label}_woba"] = (
                    sum(rate[index] * weight for rate, weight in zip(rates, ORDER_WEIGHTS)) / sum(ORDER_WEIGHTS)
                    if len(rates) == 9 else LEAGUE_WOBA
                )
            bullpen = prior_rows(grouped_bullpens.get(game.get(f"{side}_team_id"), empty), date, 30)
            bp21 = prior_rows(bullpen, date, 21)
            result[f"{side}_bullpen_21d_fip"] = pitching(bp21, prior_innings=30, prior_fip=BULLPEN_FIP)[0]
            result[f"{side}_bullpen_30d_fip"], _, result[f"{side}_bullpen_30d_ip"] = pitching(
                bullpen, prior_innings=30, prior_fip=BULLPEN_FIP
            )
            team_id = game.get(f"{side}_team_id")
            prior = history[(history["date"] < date) & ((history["away_team_id"] == team_id) | (history["home_team_id"] == team_id))]
            prior = prior[prior["game_completed_at"].isna() | (prior["game_completed_at"] < cutoff)]
            incomplete = prior[prior["completed_at"].isna() | (prior["completed_at"] >= cutoff) | ~prior["stats_complete"].fillna(False).astype(bool)]
            if verified_only:
                incomplete = prior[
                    prior["completed_at"].isna() | (prior["completed_at"] >= cutoff)
                    | ~prior["stats_complete"].fillna(False).astype(bool)
                    | ~prior["stats_verified"].fillna(False).astype(bool)
                ]
            result["history_incomplete"] |= not incomplete.empty
            recent = prior_rows(bullpen, date, 3)
            last2 = prior_rows(bullpen, date, 2)
            days = {(pd.Timestamp(date) - pd.Timedelta(days=offset)).strftime("%Y-%m-%d") for offset in (1, 2)}
            result[f"{side}_bullpen_back_to_back"] = sum(
                days.issubset(set(group["date"])) for _, group in last2.groupby("player_id")
            )
            for label, sample in (("3d", recent), ("2d", last2)):
                pitches = pd.to_numeric(sample.get("pitches", pd.Series(dtype=float)), errors="coerce")
                start = (pd.Timestamp(date) - pd.Timedelta(days=int(label[0]))).strftime("%Y-%m-%d")
                missing_games = (incomplete["date"] >= start).any()
                result[f"{side}_bullpen_{label}_pitches"] = float(pitches.sum()) if not pitches.isna().any() and not missing_games else math.nan
            if pd.isna(result[f"{side}_bullpen_2d_pitches"]):
                result[f"{side}_bullpen_back_to_back"] = math.nan
            result[f"{side}_bullpen_back_to_back_high_leverage"] = (
                back_to_back_high_leverage(last2, date)
                if not pd.isna(result[f"{side}_bullpen_2d_pitches"]) else None
            )
        weather_available = (valid and game.get("weather_source") != "retrospective") if verified_only else (
            valid or game.get("weather_source") == "retrospective"
        )
        factor, speed, outward, missing = weather_adjustment(game if weather_available else {})
        result["weather_factor"] = factor
        open_air = weather_available and str(game.get("closed_roof", "")).lower() not in ("true", "1")
        result["weather_temp_f"] = pd.to_numeric(game.get("temp"), errors="coerce") if open_air else math.nan
        result["weather_wind_mph"] = speed if open_air and not missing else math.nan
        result["weather_wind_out"] = outward if open_air and not missing else math.nan
        result["weather_missing"] = missing
        result["high_wind_out"] = outward and speed >= 15
        result["high_wind_in"] = bool(re.search(r"\bin\s+from\b", str(game.get("wind") or ""), re.I)) and speed >= 15
        result["weather_retrospective"] = game.get("weather_source") == "retrospective"
        result["park_factor"] = PARK_FACTORS.get(game["home_team_id"], 1.0)
        result["park_factor_missing"] = game["home_team_id"] not in PARK_FACTORS
        result["bullpen_taxed"] = any(
            result[f"{side}_bullpen_2d_pitches"] >= BULLPEN_TAXED_2D_PITCHES
            or result[f"{side}_bullpen_3d_pitches"] >= BULLPEN_TAXED_3D_PITCHES
            for side in ("away", "home")
        )
        result["bullpen_workload_missing"] = any(
            pd.isna(result[f"{side}_bullpen_{window}_pitches"])
            for side in ("away", "home") for window in ("2d", "3d")
        )
        result["bullpen_high_leverage_missing"] = any(
            result[f"{side}_bullpen_back_to_back_high_leverage"] is None for side in ("away", "home")
        )
        result["recent_kbb_missing"] = any(
            result[f"{side}_sp_recent_starts"] >= 3 and (
                result[f"{side}_sp_last5_kbb"] is None or result[f"{side}_sp_season_kbb"] is None
            )
            for side in ("away", "home")
        )
        result["features_ready"] = True
        sp_delta = lineup_delta = recent_sp_delta = 0.0
        for offense, defense in (("away", "home"), ("home", "away")):
            offense_woba = 0.6 * result[f"{offense}_lineup_14d_woba"] + 0.4 * result[f"{offense}_lineup_season_woba"]
            starter_fip = result[f"{defense}_sp_season_fip"]
            sp_delta += 0.4 * 4.5 * 0.55 * (starter_fip - league_rates[date][0]) / LEAGUE_FIP
            lineup_delta += 0.4 * 4.5 * (offense_woba - league_rates[date][1]) / LEAGUE_WOBA
            if result[f"{defense}_sp_recent_starts"] >= 3:
                recent_sp_delta += 0.10 * (result[f"{defense}_sp_last5_fip"] - starter_fip)
                recent_sp_delta += 0.15 * (result[f"{defense}_sp_last5_whip"] - result[f"{defense}_sp_season_whip"])
                recent_kbb = result[f"{defense}_sp_last5_kbb"]
                season_kbb = result[f"{defense}_sp_season_kbb"]
                if recent_kbb is not None and season_kbb is not None:
                    recent_sp_delta -= 0.5 * (recent_kbb - season_kbb)
        result["sp_delta"] = max(-0.22, min(0.22, sp_delta))
        result["lineup_delta"] = max(-0.14, min(0.14, lineup_delta))
        result["recent_sp_delta"] = max(-0.20, min(0.20, recent_sp_delta))
        result["bp_delta"] = min(0.30, sum(
            0.10 * (
                result[f"{side}_bullpen_2d_pitches"] >= BULLPEN_TAXED_2D_PITCHES
                or result[f"{side}_bullpen_3d_pitches"] >= BULLPEN_TAXED_3D_PITCHES
            )
            + 0.04 * min(2, result[f"{side}_bullpen_back_to_back_high_leverage"] or 0)
            for side in ("away", "home")
        ))
        result["wx_delta"] = max(-0.45, min(0.45, 9.0 * (factor - 1)))
        result["raw_total_delta"] = round(sum(
            result[name] for name in ("sp_delta", "lineup_delta", "bp_delta", "wx_delta", "recent_sp_delta")
        ), 10)
        result["overextended"] = (
            result["raw_total_delta"] > OVEREXTENDED_OVER_LIMIT
            or result["raw_total_delta"] < -OVEREXTENDED_UNDER_LIMIT
        )
        result["total_delta"] = max(
            -OVEREXTENDED_UNDER_LIMIT,
            min(OVEREXTENDED_OVER_LIMIT, result["raw_total_delta"]),
        )
        rows.append(result)
    return pd.DataFrame(rows)


def main() -> None:
    inputs = [DATA / "games_2026.csv", CACHE / "game_details_2026.csv",
              CACHE / "player_game_stats_2026.csv", Path(__file__), Path(__file__).with_name("common.py")]
    output = DATA / "features_2026.csv"
    cache_path = CACHE / "features_2026_metadata.json"

    def digest(path):
        hasher = hashlib.sha256()
        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                hasher.update(chunk)
        return hasher.hexdigest()

    signature = [digest(path) for path in inputs] if all(path.exists() for path in inputs) else None
    metadata = read_json(cache_path)
    if signature is not None and output.exists() and metadata == {"inputs": signature, "output": digest(output)}:
        print("Feature inputs unchanged; using cached features.")
        return
    games = read_frame(DATA / "games_2026")
    details = read_frame(CACHE / "game_details_2026")
    stats = read_frame(CACHE / "player_game_stats_2026")
    if games.empty:
        raise ValueError("No schedule found; run fetch_2026_mlb_data.py first.")
    features = build_features(games, details, stats, verified_only=True)
    features["verified_history_only"] = True
    write_frame(features, DATA / "features_2026")
    if signature is not None:
        write_json(cache_path, {"inputs": signature, "output": digest(output)})
    print(
        f"Built {len(features)} projections; "
        f"{int(features['pregame_inputs_missing'].sum())} use priors for missing pre-game identities."
    )


if __name__ == "__main__":
    main()
