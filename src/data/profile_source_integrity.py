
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
SCORECARD_BATTING_COVERAGE = ("scorecard_balls_faced", "scorecard_ball_innings")


def profile_dimension_labels(labels: pd.Series, dimension: str) -> pd.Series:
    text = labels.astype("string").str.strip()
    missing = text.isna() | text.str.casefold().isin({"", "none", "nan", "<na>"})
    return text.mask(missing, UNRECORDED_LABELS[dimension])


def scorecard_profile_strike_rate(rows: pd.DataFrame) -> pd.Series:
    """Apply the scorecard convention, including literal provider zero balls.

    Missing numeric observations differ from recorded zeroes. A grouped rate
    applies only when the denominator covers every contributing innings.
    """
    if not {"innings", "runs", *SCORECARD_BATTING_COVERAGE} <= set(rows):
        return pd.Series(float("nan"), index=rows.index)
    runs = pd.to_numeric(rows["runs"], errors="coerce")
    innings = pd.to_numeric(rows["innings"], errors="coerce")
    balls = pd.to_numeric(rows["scorecard_balls_faced"], errors="coerce")
    known = pd.to_numeric(rows["scorecard_ball_innings"], errors="coerce")
    return runs.mul(100).div(balls.where(balls.gt(0) & innings.gt(0) & known.eq(innings)))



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
