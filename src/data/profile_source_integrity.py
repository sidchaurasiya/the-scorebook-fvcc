
"""Scorecard-backed profile rates and labels for recorded contributions."""
from __future__ import annotations

import pandas as pd

UNRECORDED_LABELS = {
    "Season": "Season not recorded",
    "Grade": "Grade not recorded",
    "Opponent": "Opponent not recorded",
    "Ground": "Ground not recorded",
    "H/A": "Home/Away not recorded",
    "Captain": "Captain not recorded",
}
BATTING_INSTANCE = ("match_id", "innings_id", "participant_id", "bat_instance")
STRIKE_RATE_COUNTERS = (
    "sr_runs", "sr_balls", "sr_innings", "sr_positive_ball_innings", "sr_delivery_innings",
)
SCORECARD_BATTING_COVERAGE = ("scorecard_balls_faced", "scorecard_ball_innings", *STRIKE_RATE_COUNTERS)


BOWLING_RATE_SPECS = {
    "bowl_avg": ("avg_runs_conceded", "avg_wickets", 1),
    "bowl_sr": ("bowl_sr_balls", "bowl_sr_wickets", 1),
    "eco": ("economy_runs_conceded", "economy_balls", 6),
    "extras_pct": ("extras_rate_extras", "extras_rate_balls", 100),
}
BOWLING_RATE_COUNTERS = tuple(
    column for numerator, denominator, _ in BOWLING_RATE_SPECS.values()
    for column in (numerator, denominator)
)


def profile_dimension_labels(labels: pd.Series, dimension: str) -> pd.Series:
    text = labels.astype("string").str.strip()
    missing = text.isna() | text.str.casefold().isin({"", "none", "nan", "<na>"})
    return text.mask(missing, UNRECORDED_LABELS[dimension])


def rate_input(rows: pd.DataFrame, column: str) -> pd.Series:
    values = pd.to_numeric(rows.get(column, pd.Series(index=rows.index, dtype=float)), errors="coerce")
    return values.where(values.ge(0) & values.lt(float("inf")) & values.mod(1).eq(0))


def batting_rate_records(rows: pd.DataFrame) -> pd.DataFrame:
    """Keep exact, matched batting counters separate from the official core totals."""
    runs = rate_input(rows, "runs_scored")
    balls = rate_input(rows, "balls_faced")
    if "sr_confirmed_balls_faced" in rows:
        balls = balls.fillna(rate_input(rows, "sr_confirmed_balls_faced"))
    zero_confirmed = rows.get("sr_verified_zero_balls", pd.Series(False, index=rows.index)).eq(True)
    scorecard = runs.notna() & (balls.gt(0) | (balls.eq(0) & zero_confirmed))

    # Only an independently certified, exact batting instance can supply missing
    # scorecard balls. A delivery flag or an innings-level ball count alone cannot.
    delivery_balls = rate_input(rows, "sr_certified_delivery_balls")
    delivery_runs = rate_input(rows, "sr_certified_delivery_runs")
    delivery = ~scorecard & delivery_balls.gt(0) & delivery_runs.eq(runs)

    if set(BATTING_INSTANCE) <= set(rows):
        keyed = rows.loc[:, list(BATTING_INSTANCE)].copy()
        identity = keyed.notna().all(axis=1) & keyed.astype(str).apply(lambda c: c.str.strip().ne("")).all(axis=1)
        dispute_fields = pd.DataFrame({"runs": runs, "balls": balls, "delivery": delivery_balls,
                                       "zero_confirmed": zero_confirmed, "delivery_runs": delivery_runs})
        for column in dispute_fields:
            keyed[column] = dispute_fields[column]
        duplicate = keyed.duplicated(list(BATTING_INSTANCE), keep=False)
        distinct_versions = keyed.loc[duplicate].drop_duplicates()
        disputed = distinct_versions.loc[distinct_versions.duplicated(list(BATTING_INSTANCE), keep=False)]
        supported = ~pd.MultiIndex.from_frame(keyed[list(BATTING_INSTANCE)]).isin(
            pd.MultiIndex.from_frame(disputed[list(BATTING_INSTANCE)])
        )
        usable = identity & supported & ~keyed.duplicated(list(BATTING_INSTANCE))
        scorecard &= usable
        delivery &= usable
    else:
        scorecard &= False
        delivery &= False

    eligible = scorecard | delivery
    matched_balls = balls.where(scorecard, delivery_balls.where(delivery))
    return pd.DataFrame({
        "sr_runs": runs.where(eligible, 0),
        "sr_balls": matched_balls.fillna(0),
        "sr_innings": eligible.astype(int),
        "sr_positive_ball_innings": matched_balls.gt(0).astype(int),
        "sr_delivery_innings": delivery.astype(int),
    }, index=rows.index)


def certify_batting_delivery_inputs(
    batting: pd.DataFrame, innings: pd.DataFrame, deliveries: pd.DataFrame,
) -> pd.DataFrame:
    """Supplement only when unique events and the scorecard innings reconcile."""
    innings_key = ["match_id", "innings_id"]
    required = set(innings_key) | {
        "ball_event_id", "is_legal_delivery", "total_runs", "striker_participant_id",
        "non_striker_participant_id", "runs_bat", "wides", "striker_balls_faced", "progress_wickets",
    }
    if (
        not set(BATTING_INSTANCE) <= set(batting)
        or not set(innings_key + ["overs_bowled", "runs_scored", "wickets_fallen"]) <= set(innings)
        or not required <= set(deliveries)
    ):
        return batting

    player_key = [*innings_key, "participant_id"]
    needs_balls = rate_input(batting, "balls_faced").fillna(0).eq(0)
    unique_instance = ~batting.duplicated(player_key, keep=False)
    targets = batting.loc[needs_balls & unique_instance, player_key + ["runs_scored", "balls_faced"]]
    if targets.empty:
        return batting

    output = batting.copy()
    source = deliveries.merge(targets[innings_key].drop_duplicates(), on=innings_key)
    source["_legal"] = source["is_legal_delivery"].astype(str).str.strip().str.casefold().map(
        {"true": 1, "false": 0, "1": 1, "0": 0, "1.0": 1, "0.0": 0}
    )
    source["_runs"] = rate_input(source, "total_runs")
    source["_wicket_progress"] = rate_input(source, "progress_wickets")
    source["_valid"] = (
        source["ball_event_id"].notna() & source["ball_event_id"].astype(str).str.strip().ne("")
        & ~source.duplicated(innings_key + ["ball_event_id"], keep=False)
        & source["_runs"].notna() & source["_legal"].notna()
        & source["striker_participant_id"].notna()
        & source["striker_participant_id"].astype(str).str.strip().ne("")
    )
    totals = source.groupby(innings_key).agg(
        valid=("_valid", "all"), legal=("_legal", "sum"), runs=("_runs", "sum"),
        wickets=("_wicket_progress", "max"),
    )
    official = innings.drop_duplicates(innings_key, keep=False).set_index(innings_key)
    official_balls = scorecard_legal_balls(official["overs_bowled"])
    complete = totals.loc[
        totals["valid"] & totals["legal"].gt(0)
        & totals["legal"].eq(official_balls.reindex(totals.index))
        & totals["runs"].eq(rate_input(official, "runs_scored").reindex(totals.index))
        & totals["wickets"].eq(rate_input(official, "wickets_fallen").reindex(totals.index))
    ].reset_index()[innings_key]
    source = source.merge(complete, on=innings_key)
    if source.empty:
        return output
    on_strike = {(str(a), str(b), str(c)) for a, b, c in
                 source[[*innings_key, "striker_participant_id"]].itertuples(index=False, name=None)}
    off_strike = {(str(a), str(b), str(c)) for a, b, c in
                  source[[*innings_key, "non_striker_participant_id"]].itertuples(index=False, name=None)}
    zero_keys = off_strike - on_strike
    exact_keys = pd.MultiIndex.from_frame(output[player_key].astype(str))
    certified_zero = rate_input(output, "runs_scored").eq(0) & needs_balls & unique_instance & exact_keys.isin(zero_keys)
    output["sr_verified_zero_balls"] = certified_zero
    # Non-striker-only cases also certify a source blank as an exact zero.
    output["sr_confirmed_balls_faced"] = rate_input(output, "balls_faced").mask(certified_zero, 0)
    source["_faced"] = rate_input(source, "wides").eq(0).astype(int)
    source["_bat_runs"] = rate_input(source, "runs_bat")
    source["_recorded_faced"] = rate_input(source, "striker_balls_faced")
    source["_valid_batter"] = source["_bat_runs"].notna() & rate_input(source, "wides").notna()
    strike_rows = source.rename(columns={"striker_participant_id": "participant_id"})
    evidence = strike_rows.groupby(player_key, as_index=False).agg(
        sr_certified_delivery_runs=("_bat_runs", "sum"),
        sr_certified_delivery_balls=("_faced", "sum"),
        reported_balls=("_recorded_faced", "max"),
        valid_batter=("_valid_batter", "all"),
    )
    valid = evidence["valid_batter"] & evidence["reported_balls"].eq(evidence["sr_certified_delivery_balls"])
    evidence = evidence.loc[valid].drop(columns=["reported_balls", "valid_batter"]).set_index(player_key)
    for field in ["sr_certified_delivery_runs", "sr_certified_delivery_balls"]:
        output[field] = evidence[field].reindex(pd.MultiIndex.from_frame(output[player_key])).to_numpy()
        output[field] = output[field].where(unique_instance)
    return output


def scorecard_profile_strike_rate(rows: pd.DataFrame) -> pd.Series:
    """Calculate only from eligible runs and their matching balls."""
    runs = rate_input(rows, "sr_runs")
    balls = rate_input(rows, "sr_balls")
    eligible = rate_input(rows, "sr_innings")
    return runs.mul(100).div(balls.where(balls.gt(0) & eligible.gt(0)))


def scorecard_legal_balls(overs: pd.Series) -> pd.Series:
    notation = overs.astype(str).str.strip().str.extract(r"^(\d+)(?:\.([0-5]))?$")
    completed = pd.to_numeric(notation[0], errors="coerce")
    remainder = pd.to_numeric(notation[1], errors="coerce").fillna(0)
    return completed.mul(6).add(remainder)


def bowling_rate_records(rows: pd.DataFrame) -> pd.DataFrame:
    """Construct matching pairs independently for each bowling rate."""
    runs = rate_input(rows, "runs_conceded")
    wickets = rate_input(rows, "wickets_taken")
    balls = scorecard_legal_balls(rows["overs_bowled"]) if "overs_bowled" in rows else rate_input(rows, "balls_numeric")
    extras = rate_input(rows, "wides") + rate_input(rows, "no_balls")
    output = pd.DataFrame(index=rows.index)
    for metric, inputs in {
        "bowl_avg": (runs, wickets), "bowl_sr": (balls, wickets),
        "eco": (runs, balls), "extras_pct": (extras, balls),
    }.items():
        numerator, denominator, _ = BOWLING_RATE_SPECS[metric]
        n, d = inputs
        matched = n.notna() & d.notna()
        output[numerator] = n.where(matched)
        output[denominator] = d.where(matched)
    return output


def scorecard_bowling_rates(rows: pd.DataFrame) -> pd.DataFrame:
    values = pd.DataFrame(index=rows.index)
    for metric, (numerator, denominator, factor) in BOWLING_RATE_SPECS.items():
        n, d = (rate_input(rows, key) for key in (numerator, denominator))
        values[metric] = n.mul(factor).div(d.where(d.gt(0)))
    return values


def strike_rate_totals(rows: pd.DataFrame) -> dict[str, float]:
    if not set(STRIKE_RATE_COUNTERS) <= set(rows):
        return {}
    return {name: float(rate_input(rows, name).sum()) for name in STRIKE_RATE_COUNTERS}


def strike_rate_coverage(positive_ball_innings) -> str:
    if pd.isna(positive_ball_innings) or positive_ball_innings < 1:
        return ""
    count = int(positive_ball_innings)
    return f"Based on {count:,} innings with balls recorded"


def provider_appearance_delta(frames: list[pd.DataFrame]) -> int | None:
    """Apply official source counts once per exact season and team.

    Scope rows without the two separate counters use the existing grade
    authority. Conflicting discipline counters require reconciliation.
    """
    terms = []
    keys = ["season", "team_id"]
    names = ["matches", "provider_appearance_count"]
    for frame in frames:
        if { *keys, *names } <= set(frame):
            rows = frame[keys + names].copy()
            for name in names:
                rows[name] = pd.to_numeric(rows[name], errors="coerce")
            terms.append(rows.loc[rows["provider_appearance_count"].notna()])
    if not terms:
        return None
    all_terms = pd.concat(terms, ignore_index=True)
    if all_terms.empty:
        return None
    if all_terms["matches"].isna().any():
        return None
    grouped = all_terms.groupby(keys, dropna=False)[names]
    if grouped.nunique().gt(1).any().any():
        return None
    counted = grouped.first()
    return int(counted["provider_appearance_count"].sub(counted["matches"]).sum())


ADDITIVE_PROFILE_STATS = {
    "Batting": ("innings", "runs", "outs", "fours", "sixes"),
    "Bowling": ("balls_bowled", "runs_against", "wickets", "wides", "no_balls"),
    "Fielding": ("catches", "stumpings", "run_outs", "dismissals"),
}


def verify_profile_dimension_conservation(rows: pd.DataFrame) -> None:
    """Every fresh dimension must cover the complete same player ledger."""
    if rows.empty:
        return
    for discipline, metrics in ADDITIVE_PROFILE_STATS.items():
        selected = rows.loc[rows["discipline"].eq(discipline)]
        if selected.empty:
            continue
        by_scope = selected.groupby(["dimension", "canonical_player_id"])[list(metrics)].sum(min_count=1)
        expected = by_scope.xs("Season", level="dimension").sort_index()
        for dimension in UNRECORDED_LABELS:
            observed = by_scope.xs(dimension, level="dimension").sort_index()
            try:
                pd.testing.assert_frame_equal(expected, observed, check_dtype=False)
            except AssertionError:
                raise ValueError(f"{discipline} contributions do not conserve the same Season scope under {dimension}") from None
