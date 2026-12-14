#!/usr/bin/env python3
"""Build deploy-safe Player Profile insight summaries.

This reads local processed match-centre scopes and writes compact tracked CSVs
for the production Player Profile page. It does not fetch data and does not
write raw/full match-centre outputs.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import build_season_overview_detail_exports as season_exports  # noqa: E402
from scripts.club_refresh_utils import add_club_args, print_club_header, print_outputs, print_paths, resolve_club_id  # noqa: E402
from src.config.club_config import get_player_profile_dir, get_processed_match_centre_dir, get_raw_match_centre_dir  # noqa: E402
from src.data.name_normalization import normalize_opponent_club_name, normalize_ground_name as shared_normalize_ground_name  # noqa: E402
from src.data.dismissal_status import (  # noqa: E402
    batting_innings_mask,
    is_batting_innings_values,
    is_not_out_values,
    not_out_mask,
)
from src.data.scorecard_validation import filter_plausible_bowling_figures  # noqa: E402
from src.data.profile_source_integrity import (  # noqa: E402
    BOWLING_RATE_COUNTERS,
    STRIKE_RATE_COUNTERS,
    bowling_rate_records,
    scorecard_bowling_rates,
    batting_rate_records,
    certify_batting_delivery_inputs,
    profile_dimension_labels,
    scorecard_profile_strike_rate,
    verify_profile_dimension_conservation,
)
from src.ui import layout  # noqa: E402


OUTPUT_DIR = ROOT / "data" / "processed" / "player_profile"
OUTPUT_FILENAMES = [
    "performance_breakdown_by_dimension.csv",
    "batting_position_summary.csv",
    "bowling_phase_summary.csv",
    "dismissal_fingerprint_summary.csv",
    "recent_form_batting.csv",
    "recent_form_bowling.csv",
]

DIMENSION_ORDER = ["Season", "Grade", "Opponent", "Ground", "H/A", "Captain"]
POSITION_GROUP_ORDER = {
    "Opener": 1,
    "No. 3": 3,
    "No. 4": 4,
    "No. 5": 5,
    "No. 6": 6,
    "No. 7": 7,
    "No. 8": 8,
    "No. 9": 9,
    "Tail": 10,
}
DISMISSAL_ORDER = {"Caught": 1, "Bowled": 2, "LBW": 3, "Run out": 4, "Stumped": 5, "Other": 6}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build deploy-safe Player Profile insight summaries.")
    add_club_args(parser)
    parser.add_argument(
        "--performance-breakdown-only",
        action="store_true",
        help="Rebuild only the Career Breakdown export.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    club_id = resolve_club_id(args.club)
    output_dir = OUTPUT_DIR if args.legacy_output else get_player_profile_dir(club_id=club_id)
    output_filenames = ["performance_breakdown_by_dimension.csv"] if args.performance_breakdown_only else OUTPUT_FILENAMES
    output_paths = [output_dir / filename for filename in output_filenames]

    print_club_header("Player Profile deploy-safe insight export builder", club_id)
    print_paths("Inputs", [get_processed_match_centre_dir(club_id=club_id)])
    print_outputs("Outputs", output_paths)
    if args.dry_run:
        print("Dry run complete. No files were written.")
        return 0

    # The generic cache has no provenance for the governed Captain and historical
    # partitions. Replacing these CSVs from it can invent or discard records.
    if club_id in {"georges-river-district", "glen-waverley-hawks"}:
        parser_message = (
            f"{club_id}: generic profile export is unsafe for governed breakdowns. "
            "Use the club-specific frozen-source rebuild or a verified disjoint increment."
        )
        raise SystemExit(parser_message)

    output_dir.mkdir(parents=True, exist_ok=True)
    frames = load_player_profile_scopes(club_id=club_id)
    if frames["matches"].empty:
        print("No match-centre processed scopes found. No Player Profile insight exports built.")
        return 1

    from src.data.gwhcc_masked_privacy import (
        exclude_hawks_masked_source_rows,
        sanitize_hawks_source_frames,
    )

    frames = sanitize_hawks_source_frames(frames, club_id=club_id)
    frames = exclude_hawks_masked_source_rows(frames)

    batting = prepare_batting(frames, club_id=club_id)
    bowling = prepare_bowling(frames, club_id=club_id)
    fielding = prepare_fielding(frames, club_id=club_id)
    balls = prepare_ball_rows(frames, club_id=club_id)

    outputs = {"performance_breakdown_by_dimension.csv": build_performance_breakdown(batting, bowling, fielding, balls)}
    if not args.performance_breakdown_only:
        outputs.update(
            {
                "batting_position_summary.csv": build_batting_position_summary(batting),
                "bowling_phase_summary.csv": build_bowling_phase_summary(bowling, balls),
                "dismissal_fingerprint_summary.csv": build_dismissal_fingerprint_summary(batting),
                "recent_form_batting.csv": build_recent_form_batting(batting),
                "recent_form_bowling.csv": build_recent_form_bowling(bowling),
            }
        )
    for filename, frame in outputs.items():
        frame.to_csv(output_dir / filename, index=False)

    print("Player Profile deploy-safe insight exports rebuilt")
    for filename, frame in outputs.items():
        print(f"- {output_dir / filename}: {len(frame):,} rows")
    return 0


def load_player_profile_scopes(club_id: str | None = None) -> dict[str, pd.DataFrame]:
    frames = season_exports.load_match_centre_scopes(club_id=club_id)
    frames["matches"] = add_scorecard_captain_context(frames.get("matches", pd.DataFrame()), club_id=club_id)
    fielding_parts = []
    for scope_order, scope in enumerate(season_exports.available_scopes(club_id=club_id)):
        fielding = season_exports.read_csv(scope / "all_scorecard_fielding.csv")
        if fielding.empty:
            continue
        fielding = fielding.copy()
        fielding["_scope_order"] = scope_order
        fielding["_source_scope"] = scope.name
        fielding_parts.append(fielding)
    frames["fielding"] = (
        season_exports.dedupe_scope_frame("fielding", pd.concat(fielding_parts, ignore_index=True, sort=False))
        if fielding_parts
        else pd.DataFrame()
    )
    return frames


def add_scorecard_captain_context(matches: pd.DataFrame, club_id: str | None = None) -> pd.DataFrame:
    """Attach the club-side captain from cached scorecard team roles when available."""
    if matches.empty:
        return matches
    output = matches.copy()
    captain_lookup = cached_scorecard_captain_lookup(club_id=club_id)
    if captain_lookup.empty:
        return output
    club_team_ids = set(season_exports.team_context(club_id=club_id)["team_id"].astype(str))
    for column in ["match_id", "home_team_id", "away_team_id", "source_team_ids"]:
        if column not in output:
            output[column] = ""
    output["match_id"] = output["match_id"].astype(str)
    output["_club_captain_team_id"] = output.apply(lambda row: club_match_team_id(row, club_team_ids), axis=1)
    output = output.merge(
        captain_lookup,
        left_on=["match_id", "_club_captain_team_id"],
        right_on=["match_id", "team_id"],
        how="left",
    )
    existing = output.get("club_captain_name", pd.Series("", index=output.index, dtype="object")).fillna("").astype(str)
    from_lookup = output.get("captain_name_from_scorecard", pd.Series("", index=output.index, dtype="object")).fillna("").astype(str)
    output["club_captain_name"] = existing.where(existing.str.strip().ne(""), from_lookup)
    return output.drop(columns=["_club_captain_team_id", "team_id", "captain_name_from_scorecard"], errors="ignore")


def club_match_team_id(row: pd.Series, club_team_ids: set[str]) -> str:
    home_team_id = str(row.get("home_team_id") or "").strip()
    away_team_id = str(row.get("away_team_id") or "").strip()
    if home_team_id in club_team_ids:
        return home_team_id
    if away_team_id in club_team_ids:
        return away_team_id
    for team_id in str(row.get("source_team_ids") or "").split("|"):
        team_id = team_id.strip()
        if team_id in club_team_ids:
            return team_id
    return ""


def cached_scorecard_captain_lookup(club_id: str | None = None) -> pd.DataFrame:
    rows: list[dict[str, str]] = []
    raw_root = get_raw_match_centre_dir(club_id=club_id)
    if not raw_root.exists():
        return pd.DataFrame(columns=["match_id", "team_id", "captain_name_from_scorecard"])
    for path in sorted(raw_root.glob("**/match=*__scorecard.json")):
        match_id = scorecard_match_id_from_path(path)
        if not match_id:
            continue
        payload = read_scorecard_payload(path)
        if not payload:
            continue
        for team in payload.get("teams", []) or []:
            team_id = str(team.get("id") or "").strip()
            if not team_id:
                continue
            captain_name = scorecard_team_captain_name(team)
            if captain_name:
                rows.append(
                    {
                        "match_id": match_id,
                        "team_id": team_id,
                        "captain_name_from_scorecard": layout.display_player_name(captain_name),
                    }
                )
    if not rows:
        return pd.DataFrame(columns=["match_id", "team_id", "captain_name_from_scorecard"])
    lookup = pd.DataFrame(rows).drop_duplicates()
    # Conflicting cached versions do not establish a captain. Preserve a
    # separately approved match label where available.
    return lookup.loc[~lookup.duplicated(["match_id", "team_id"], keep=False)]


def scorecard_match_id_from_path(path: Path) -> str:
    name = path.name
    if not name.startswith("match=") or "__scorecard" not in name:
        return ""
    return name.split("__", 1)[0].replace("match=", "", 1)


def read_scorecard_payload(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    payload = raw.get("payload") if isinstance(raw, dict) else {}
    return payload if isinstance(payload, dict) else {}


def scorecard_team_captain_name(team: dict) -> str:
    for player in team.get("players", []) or []:
        roles = [str(role).strip().casefold() for role in (player.get("roles") or [])]
        if "captain" in roles:
            return re.sub(r"\s+", " ", str(player.get("name") or "")).strip()
    return ""


def prepare_batting(frames: dict[str, pd.DataFrame], club_id: str | None = None) -> pd.DataFrame:
    rows = season_exports.prepare_scorecard_rows(frames["batting"], frames["matches"], club_id=club_id)
    if rows.empty:
        return rows
    rows = certify_batting_delivery_inputs(
        rows, frames.get("innings", pd.DataFrame()), frames.get("balls", pd.DataFrame()),
    )
    rows = rows.join(batting_rate_records(rows))
    rows = layout.scorecard_dedupe(rows, ["match_id", "innings_id", "participant_id", "bat_instance"])
    rows = add_match_dimensions(rows, frames["matches"], club_id=club_id)
    rows = ensure_display_player_name(rows)
    rows = rows[batting_innings_mask(rows)].copy()
    if rows.empty:
        return rows
    rows["runs_numeric"] = pd.to_numeric(rows.get("runs_scored"), errors="coerce").fillna(0)
    rows["balls_numeric"] = pd.to_numeric(rows.get("balls_faced"), errors="coerce")
    rows["fours_numeric"] = pd.to_numeric(rows.get("fours_scored"), errors="coerce").fillna(0)
    rows["sixes_numeric"] = pd.to_numeric(rows.get("sixes_scored"), errors="coerce").fillna(0)
    rows["not_out"] = not_out_mask(rows)
    rows["out"] = ~rows["not_out"]
    rows["is_30"] = rows["runs_numeric"].between(30, 49, inclusive="both")
    rows["is_50"] = rows["runs_numeric"].between(50, 99, inclusive="both")
    rows["is_100"] = rows["runs_numeric"].ge(100)
    rows["is_duck"] = rows["runs_numeric"].eq(0) & rows["out"]
    rows["score_display"] = rows.apply(lambda row: f"{int(row['runs_numeric'])}{'*' if row['not_out'] else ''}", axis=1)
    rows["high_score_sort"] = rows["runs_numeric"]
    rows["high_score_not_out_sort"] = rows["not_out"].astype(int)
    rows["position_group"] = rows.get("bat_order", pd.Series(index=rows.index, dtype="object")).map(position_group)
    rows["position_order"] = rows["position_group"].map(POSITION_GROUP_ORDER).fillna(99).astype(int)
    return rows


def prepare_bowling(frames: dict[str, pd.DataFrame], club_id: str | None = None) -> pd.DataFrame:
    rows = season_exports.prepare_scorecard_rows(frames["bowling"], frames["matches"], club_id=club_id)
    if rows.empty:
        return rows
    rows = layout.scorecard_dedupe(rows, ["match_id", "innings_id", "participant_id"])
    rows = add_match_dimensions(rows, frames["matches"], club_id=club_id)
    rows = ensure_display_player_name(rows)
    rows["wickets_numeric"] = pd.to_numeric(rows.get("wickets_taken"), errors="coerce").fillna(0)
    rows["runs_against_numeric"] = pd.to_numeric(rows.get("runs_conceded"), errors="coerce").fillna(0)
    rows["wides_numeric"] = pd.to_numeric(rows.get("wides"), errors="coerce").fillna(0)
    rows["no_balls_numeric"] = pd.to_numeric(rows.get("no_balls"), errors="coerce").fillna(0)
    rows = filter_plausible_bowling_figures(rows, wickets_column="wickets_numeric", runs_column="runs_against_numeric")
    rows["balls_numeric"] = rows.get("overs_bowled", pd.Series(index=rows.index, dtype="object")).map(layout.cricket_overs_to_balls)
    recorded = rows[["wickets_numeric", "runs_against_numeric", "wides_numeric", "no_balls_numeric"]].gt(0).any(axis=1)
    rows = rows.loc[rows["balls_numeric"].gt(0) | recorded].copy()
    rows = rows.join(bowling_rate_records(rows))
    rows["is_3wi"] = rows["wickets_numeric"].isin([3, 4])
    rows["is_5wi"] = rows["wickets_numeric"].ge(5)
    rows["bbi_display"] = rows.apply(lambda row: f"{int(row['wickets_numeric'])}/{int(row['runs_against_numeric'])}", axis=1)
    return rows


def prepare_fielding(frames: dict[str, pd.DataFrame], club_id: str | None = None) -> pd.DataFrame:
    frame = frames.get("fielding", pd.DataFrame())
    if frame.empty:
        return pd.DataFrame()
    rows = season_exports.prepare_scorecard_rows(frame, frames["matches"], club_id=club_id)
    rows = add_match_dimensions(rows, frames["matches"], club_id=club_id)
    rows = ensure_display_player_name(rows)
    for column in ["catches", "stumpings", "run_outs", "assisted_run_outs"]:
        if column not in rows:
            rows[column] = 0
        rows[column] = pd.to_numeric(rows[column], errors="coerce").fillna(0)
    # PlayCricket records assisted credits inside the run-outs total.
    rows["run_outs_total"] = rows["run_outs"]
    rows["dismissals_total"] = rows["catches"] + rows["stumpings"] + rows["run_outs_total"]
    return rows


def prepare_ball_rows(frames: dict[str, pd.DataFrame], club_id: str | None = None) -> pd.DataFrame:
    balls = frames.get("balls", pd.DataFrame()).copy()
    if balls.empty:
        return balls
    matches = match_dimension_context(frames["matches"], club_id=club_id)
    balls["match_id"] = balls["match_id"].astype(str)
    balls = balls.merge(matches, on="match_id", how="left", suffixes=("", "_match"))
    balls["is_legal"] = balls.get("is_legal_delivery", pd.Series(index=balls.index, dtype="object")).map(layout.parse_bool)
    balls["total_runs_numeric"] = pd.to_numeric(balls.get("total_runs"), errors="coerce").fillna(0)
    balls["runs_bat_numeric"] = pd.to_numeric(balls.get("runs_bat"), errors="coerce").fillna(0)
    balls["over_number_numeric"] = pd.to_numeric(balls.get("over_number"), errors="coerce").fillna(0).astype(int) + 1
    balls["bowler_key"] = balls.get("bowler_participant_id", pd.Series(index=balls.index, dtype="object")).astype(str)
    return balls


def ensure_display_player_name(rows: pd.DataFrame) -> pd.DataFrame:
    if rows.empty:
        return rows
    output = rows.copy()
    if "canonical_player_id" not in output:
        output["canonical_player_id"] = ""
    if "canonical_player_name" not in output:
        output["canonical_player_name"] = output.get("player_name", pd.Series(index=output.index, dtype="object"))
    if "display_player_name" not in output:
        output["display_player_name"] = output["canonical_player_name"]
    return output


def match_dimension_context(matches: pd.DataFrame, club_id: str | None = None) -> pd.DataFrame:
    context = season_exports.match_context(matches, club_id=club_id)
    if context.empty:
        return pd.DataFrame(columns=["match_id", "opponent_label", "ground_label", "home_away_label", "captain_label", "match_type"])
    raw = matches.copy()
    raw["match_id"] = raw["match_id"].astype(str)
    for column in ["home_team_id", "away_team_id", "home_team_name", "away_team_name", "venue_name", "match_type"]:
        if column not in raw:
            raw[column] = ""
    club_team_ids = set(season_exports.team_context(club_id=club_id)["team_id"].astype(str))
    club_is_home = raw["home_team_id"].astype(str).isin(club_team_ids)
    club_is_away = raw["away_team_id"].astype(str).isin(club_team_ids)
    known_side = club_is_home ^ club_is_away
    raw["opponent_label"] = raw["away_team_name"].where(club_is_home, raw["home_team_name"]).where(known_side).map(normalize_opponent_name)
    raw["ground_label"] = raw["venue_name"].map(normalize_ground_name)
    raw["home_away_label"] = club_is_home.map({True: "Home", False: "Away"}).where(known_side)
    raw["captain_label"] = raw.apply(lambda row: match_captain_label(row, club_is_home.loc[row.name]), axis=1).where(known_side)
    return raw[["match_id", "opponent_label", "ground_label", "home_away_label", "captain_label", "match_type"]].drop_duplicates("match_id")


def match_captain_label(row: pd.Series, club_is_home: bool) -> str:
    """Return a club-side captain only when the match export supplies one."""
    candidate_columns = [
        "club_captain_name",
        "fvcc_captain_name",
        "captain_name",
        "home_captain_name" if club_is_home else "away_captain_name",
    ]
    for column in candidate_columns:
        if column not in row:
            continue
        value = row.get(column)
        if pd.isna(value):
            continue
        text = re.sub(r"\s+", " ", str(value)).strip()
        if text:
            return layout.display_player_name(text)
    return ""


def add_match_dimensions(rows: pd.DataFrame, matches: pd.DataFrame, club_id: str | None = None) -> pd.DataFrame:
    output = rows.copy()
    output["match_id"] = output["match_id"].astype(str)
    context = match_dimension_context(matches, club_id=club_id)
    if not context.empty:
        output = output.merge(context, on="match_id", how="left", suffixes=("", "_dimension"))
    output["season_label"] = output.get("season", pd.Series(index=output.index, dtype="object")).fillna("").astype(str).replace("", "Unknown season")
    output["grade_label"] = output.apply(lambda row: layout.clean_profile_grade_label(row.get("grade_name", "")) or "Unknown grade", axis=1)
    output["opponent_label"] = output.get("opponent_label", pd.Series(index=output.index, dtype="object")).fillna("Unknown opponent")
    output["ground_label"] = output.get("ground_label", pd.Series(index=output.index, dtype="object")).fillna("Unknown ground")
    output["home_away_label"] = output.get("home_away_label", pd.Series(index=output.index, dtype="object")).fillna("")
    output["captain_label"] = output.get("captain_label", pd.Series(index=output.index, dtype="object")).fillna("")
    return output


def build_performance_breakdown(
    batting: pd.DataFrame,
    bowling: pd.DataFrame,
    fielding: pd.DataFrame,
    balls: pd.DataFrame,
    *,
    include_source_as_recorded: bool = False,
) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for dimension, column in [
        ("Season", "season_label"),
        ("Grade", "grade_label"),
        ("Opponent", "opponent_label"),
        ("Ground", "ground_label"),
        ("H/A", "home_away_label"),
        ("Captain", "captain_label"),
    ]:
        frames.append(build_batting_breakdown(
            batting, balls, dimension, column,
            include_source_as_recorded=include_source_as_recorded,
        ))
        frames.append(build_bowling_breakdown(bowling, dimension, column))
        frames.append(build_fielding_breakdown(fielding, dimension, column))
    frames = [frame for frame in frames if not frame.empty]
    output = pd.concat(frames, ignore_index=True, sort=False) if frames else pd.DataFrame()
    verify_profile_dimension_conservation(output)
    return output


def build_batting_breakdown(
    batting: pd.DataFrame,
    balls: pd.DataFrame,
    dimension: str,
    column: str,
    *,
    include_source_as_recorded: bool = False,
) -> pd.DataFrame:
    if batting.empty:
        return pd.DataFrame()
    labels = batting.get(column, pd.Series(pd.NA, index=batting.index))
    rows = batting.assign(**{column: profile_dimension_labels(labels, dimension)})
    if not set(STRIKE_RATE_COUNTERS) <= set(rows):
        rows = rows.join(batting_rate_records(rows))
    if rows.empty:
        return pd.DataFrame()
    grouped = rows.groupby(player_dimension_columns(column), dropna=False, as_index=False).agg(
        innings=("innings_id", "count"),
        runs=("runs_numeric", "sum"),
        scorecard_balls_faced=("balls_numeric", lambda values: values.sum(min_count=1)),
        scorecard_ball_innings=("balls_numeric", "count"),
        **{name: (name, "sum") for name in STRIKE_RATE_COUNTERS},
        outs=("out", "sum"),
        high_score=("score_display", best_high_score_from_labels),
        high_score_sort=("high_score_sort", "max"),
        high_score_not_out_sort=("high_score_not_out_sort", "max"),
        thirties=("is_30", "sum"),
        fifties=("is_50", "sum"),
        hundreds=("is_100", "sum"),
        ducks=("is_duck", "sum"),
        fours=("fours_numeric", "sum"),
        sixes=("sixes_numeric", "sum"),
    )
    grouped["bat_avg"] = grouped.apply(lambda row: divide_or_none(row["runs"], row["outs"]), axis=1)
    bbb = build_dimension_bbb_batting(
        rows, balls, column,
        include_source_as_recorded=include_source_as_recorded,
    )
    grouped = grouped.merge(bbb, on=player_dimension_columns(column), how="left")
    grouped["strike_rate"] = scorecard_profile_strike_rate(grouped)
    return common_dimension_output(grouped, dimension, column, "Batting")


def build_dimension_bbb_batting(
    batting: pd.DataFrame,
    balls: pd.DataFrame,
    column: str,
    *,
    include_source_as_recorded: bool = False,
) -> pd.DataFrame:
    if batting.empty or balls.empty:
        return pd.DataFrame(columns=player_dimension_columns(column) + ["bbb_runs", "bbb_balls_faced", "bbb_dismissals", "bbb_batting_innings", "bbb_matches"])
    if include_source_as_recorded:
        from src.data.gwhcc_incremental import source_as_recorded_bbb_innings

        source_innings = source_as_recorded_bbb_innings(
            batting,
            balls,
            player_dimension_columns(column),
            runs_column="runs_numeric",
            balls_column="balls_numeric",
            dismissed_column="out",
        )
        if source_innings.empty:
            return pd.DataFrame(columns=player_dimension_columns(column) + ["bbb_runs", "bbb_balls_faced", "bbb_dismissals", "bbb_batting_innings", "bbb_matches"])
        return source_innings.groupby(player_dimension_columns(column), dropna=False, as_index=False).agg(
            bbb_runs=("bbb_runs", "sum"),
            bbb_balls_faced=("bbb_balls_faced", "sum"),
            bbb_dismissals=("bbb_dismissals", "sum"),
            bbb_batting_innings=("bbb_batting_innings", "sum"),
            bbb_matches=("bbb_matches", "sum"),
        )
    keys = batting[
        player_dimension_columns(column)
        + ["match_id", "innings_id", "participant_id", "runs_numeric", "balls_numeric", "out"]
    ].drop_duplicates()
    ball_source = balls.drop(columns=["season_label", "grade_label", "opponent_label", "ground_label", "home_away_label", "captain_label"], errors="ignore")
    source = ball_source.merge(
        keys,
        left_on=["match_id", "innings_id", "striker_participant_id"],
        right_on=["match_id", "innings_id", "participant_id"],
        how="inner",
    )
    if source.empty:
        return pd.DataFrame(columns=player_dimension_columns(column) + ["bbb_runs", "bbb_balls_faced", "bbb_dismissals", "bbb_batting_innings", "bbb_matches"])
    source["wides"] = pd.to_numeric(source.get("wides"), errors="coerce").fillna(0)
    source["source_batter_runs"] = pd.to_numeric(source.get("striker_runs_scored"), errors="coerce")
    source["source_batter_balls"] = pd.to_numeric(source.get("striker_balls_faced"), errors="coerce")
    source["ball_faced"] = source["wides"].eq(0).astype(int)
    innings = source.groupby(
        player_dimension_columns(column) + ["match_id", "innings_id"],
        dropna=False,
        as_index=False,
    ).agg(
        bbb_runs=("runs_bat_numeric", "sum"),
        bbb_balls_faced=("ball_faced", "sum"),
        source_batter_runs=("source_batter_runs", "max"),
        source_batter_balls=("source_batter_balls", "max"),
        scorecard_runs=("runs_numeric", "max"),
        scorecard_balls=("balls_numeric", "max"),
        dismissed=("out", "max"),
    )
    has_ball_audit = innings["source_batter_runs"].notna() & innings["source_batter_balls"].notna()
    ball_audit_matches = (
        innings["source_batter_balls"].gt(0)
        & innings["bbb_runs"].eq(innings["source_batter_runs"])
        & innings["bbb_balls_faced"].eq(innings["source_batter_balls"])
    )
    # Some verified ball-by-ball exports omit the per-ball striker innings totals.
    # In that case, use the scorecard innings as a completeness check only; the
    # returned strike-rate numerator and denominator remain BBB runs and BBB balls.
    scorecard_audit_matches = (
        innings["scorecard_balls"].gt(0)
        & innings["bbb_runs"].eq(innings["scorecard_runs"])
        & innings["bbb_balls_faced"].eq(innings["scorecard_balls"])
    )
    source_as_recorded_matches = has_ball_audit & ball_audit_matches
    if include_source_as_recorded:
        accepted = innings["bbb_balls_faced"].gt(0) & (source_as_recorded_matches | scorecard_audit_matches)
    else:
        accepted = innings["bbb_balls_faced"].gt(0) & (
            source_as_recorded_matches | (~has_ball_audit & scorecard_audit_matches)
        )
    innings = innings[accepted].copy()
    if innings.empty:
        return pd.DataFrame(columns=player_dimension_columns(column) + ["bbb_runs", "bbb_balls_faced", "bbb_dismissals", "bbb_batting_innings", "bbb_matches"])
    return innings.groupby(player_dimension_columns(column), dropna=False, as_index=False).agg(
        bbb_runs=("bbb_runs", "sum"),
        bbb_balls_faced=("bbb_balls_faced", "sum"),
        bbb_dismissals=("dismissed", "sum"),
        bbb_batting_innings=("innings_id", "nunique"),
        bbb_matches=("match_id", "nunique"),
    )


def sum_known_bowling_balls(values: pd.Series) -> float:
    return values.sum(min_count=len(values))


def build_bowling_breakdown(bowling: pd.DataFrame, dimension: str, column: str) -> pd.DataFrame:
    if bowling.empty:
        return pd.DataFrame()
    labels = bowling.get(column, pd.Series(pd.NA, index=bowling.index))
    rows = bowling.assign(**{column: profile_dimension_labels(labels, dimension)})
    if rows.empty:
        return pd.DataFrame()
    if not set(BOWLING_RATE_COUNTERS) <= set(rows):
        rows = rows.join(bowling_rate_records(rows))
    grouped = rows.groupby(player_dimension_columns(column), dropna=False, as_index=False).agg(
        matches=("match_id", "nunique"),
        **{name: (name, "sum") for name in BOWLING_RATE_COUNTERS},
        balls_bowled=("balls_numeric", sum_known_bowling_balls),
        runs_against=("runs_against_numeric", "sum"),
        wickets=("wickets_numeric", "sum"),
        bbi=("bbi_display", best_bbi_from_labels),
        three_wicket_innings=("is_3wi", "sum"),
        five_wicket_innings=("is_5wi", "sum"),
        wides=("wides_numeric", "sum"),
        no_balls=("no_balls_numeric", "sum"),
    )
    grouped = grouped.join(scorecard_bowling_rates(grouped))
    return common_dimension_output(grouped, dimension, column, "Bowling")


def build_fielding_breakdown(fielding: pd.DataFrame, dimension: str, column: str) -> pd.DataFrame:
    if fielding.empty:
        return pd.DataFrame()
    labels = fielding.get(column, pd.Series(pd.NA, index=fielding.index))
    rows = fielding.assign(**{column: profile_dimension_labels(labels, dimension)})
    if rows.empty:
        return pd.DataFrame()
    grouped = rows.groupby(player_dimension_columns(column), dropna=False, as_index=False).agg(
        catches=("catches", "sum"),
        stumpings=("stumpings", "sum"),
        run_outs=("run_outs_total", "sum"),
        dismissals=("dismissals_total", "sum"),
    )
    return common_dimension_output(grouped, dimension, column, "Fielding")


def common_dimension_output(grouped: pd.DataFrame, dimension: str, column: str, discipline: str) -> pd.DataFrame:
    output = grouped.copy()
    output["dimension"] = dimension
    output["dimension_order"] = DIMENSION_ORDER.index(dimension)
    output["discipline"] = discipline
    output = output.rename(columns={column: "breakdown_label"})
    if "canonical_player_id" not in output:
        output["canonical_player_id"] = ""
    if "canonical_player_name" not in output:
        output["canonical_player_name"] = ""
    if "display_player_name" not in output:
        output["display_player_name"] = output["canonical_player_name"]
    return output


def build_batting_position_summary(batting: pd.DataFrame) -> pd.DataFrame:
    if batting.empty:
        return pd.DataFrame()
    rows = batting[batting["position_group"].notna()].copy()
    if rows.empty:
        return pd.DataFrame()
    grouped = rows.groupby(["canonical_player_id", "canonical_player_name", "display_player_name", "position_group", "position_order"], dropna=False, as_index=False).agg(
        innings=("innings_id", "count"),
        runs=("runs_numeric", "sum"),
        outs=("out", "sum"),
    )
    grouped["average"] = grouped.apply(lambda row: divide_or_none(row["runs"], row["outs"]), axis=1)
    return grouped.sort_values(["canonical_player_name", "position_order"])


def build_bowling_phase_summary(bowling: pd.DataFrame, balls: pd.DataFrame) -> pd.DataFrame:
    if bowling.empty or balls.empty:
        return pd.DataFrame()
    lookup = bowling[["match_id", "innings_id", "participant_id", "canonical_player_id", "canonical_player_name", "display_player_name"]].drop_duplicates()
    source = balls.merge(
        lookup,
        left_on=["match_id", "innings_id", "bowler_participant_id"],
        right_on=["match_id", "innings_id", "participant_id"],
        how="inner",
    )
    source = source[source["is_legal"]].copy()
    if "ball_event_id" in source:
        source = source.drop_duplicates("ball_event_id")
    if source.empty:
        return pd.DataFrame()
    source["wicket_credit"] = source.apply(is_bowler_wicket_ball, axis=1)
    source["dot_ball"] = source["total_runs_numeric"].eq(0)
    source["boundary_ball"] = source["runs_bat_numeric"].isin([4, 6])
    source["phase_model"] = source.get("match_type", pd.Series(index=source.index, dtype="object")).map(phase_model_from_match_type)
    source = source[source["phase_model"].notna()].copy()
    if source.empty:
        return pd.DataFrame()
    frames = []
    for model in ["T20", "One Day", "Two Day"]:
        model_rows = source[source["phase_model"].eq(model)].copy()
        if model_rows.empty:
            continue
        model_rows["phase"] = model_rows["over_number_numeric"].map(lambda over: phase_for_model(over, model))
        model_rows["phase_order"] = model_rows["phase"].map({"Opening": 1, "Middle": 2, "Death": 3, "New Ball": 1, "Older Ball": 2})
        frames.append(model_rows)
    if not frames:
        return pd.DataFrame()
    output = pd.concat(frames, ignore_index=True)
    grouped = output.groupby(["canonical_player_id", "canonical_player_name", "display_player_name", "phase_model", "phase", "phase_order"], dropna=False, as_index=False).agg(
        legal_balls=("is_legal", "sum"),
        wickets=("wicket_credit", "sum"),
        runs_conceded=("total_runs_numeric", "sum"),
        dot_balls=("dot_ball", "sum"),
        boundary_balls=("boundary_ball", "sum"),
        match_count=("match_id", "nunique"),
    )
    grouped["overs"] = grouped["legal_balls"].map(layout.format_balls_as_overs)
    grouped["avg"] = grouped.apply(lambda row: divide_or_none(row["runs_conceded"], row["wickets"]), axis=1)
    grouped["eco"] = grouped.apply(lambda row: divide_or_none(row["runs_conceded"] * 6, row["legal_balls"]), axis=1)
    grouped["sr"] = grouped.apply(lambda row: divide_or_none(row["legal_balls"], row["wickets"]), axis=1)
    grouped["dot_ball_pct"] = grouped.apply(lambda row: divide_or_none(row["dot_balls"] * 100, row["legal_balls"]), axis=1)
    grouped["boundary_rate"] = grouped.apply(lambda row: divide_or_none(row["boundary_balls"] * 100, row["legal_balls"]), axis=1)
    return grouped.sort_values(["canonical_player_name", "phase_model", "phase_order"])


def build_dismissal_fingerprint_summary(batting: pd.DataFrame) -> pd.DataFrame:
    if batting.empty:
        return pd.DataFrame()
    rows = batting[batting["out"]].copy()
    if rows.empty:
        return pd.DataFrame()
    rows["dismissal_bucket"] = rows.apply(dismissal_bucket, axis=1)
    player = rows.groupby(["canonical_player_id", "canonical_player_name", "display_player_name", "dismissal_bucket"], dropna=False, as_index=False).size().rename(columns={"size": "count"})
    player["scope"] = "player"
    club = rows.groupby("dismissal_bucket", dropna=False, as_index=False).size().rename(columns={"size": "count"})
    club["canonical_player_id"] = "__club__"
    club["canonical_player_name"] = "Club average"
    club["display_player_name"] = "Club average"
    club["scope"] = "club"
    output = pd.concat([player, club], ignore_index=True, sort=False)
    output["total_dismissals"] = output.groupby(["scope", "canonical_player_id"], dropna=False)["count"].transform("sum")
    output["pct"] = output.apply(lambda row: divide_or_none(row["count"] * 100, row["total_dismissals"]), axis=1)
    output["dismissal_order"] = output["dismissal_bucket"].map(DISMISSAL_ORDER).fillna(99).astype(int)
    return output.sort_values(["scope", "canonical_player_name", "dismissal_order"])


def build_recent_form_batting(batting: pd.DataFrame) -> pd.DataFrame:
    if batting.empty:
        return pd.DataFrame()
    rows = batting.copy()
    rows["match_date"] = pd.to_datetime(rows.get("first_match_day"), errors="coerce", utc=True)
    rows["order_sort"] = pd.to_numeric(rows.get("bat_order"), errors="coerce").fillna(99)
    rows["display_value"] = rows.apply(recent_batting_display, axis=1)
    rows["chip_classes"] = rows.apply(recent_batting_chip_classes, axis=1)
    return recent_form_output(rows, "batting")


def build_recent_form_bowling(bowling: pd.DataFrame) -> pd.DataFrame:
    if bowling.empty:
        return pd.DataFrame()
    rows = bowling.copy()
    rows = rows[rows["wickets_numeric"].gt(0) | rows["runs_against_numeric"].gt(0)].copy()
    if rows.empty:
        return pd.DataFrame()
    rows["match_date"] = pd.to_datetime(rows.get("first_match_day"), errors="coerce", utc=True)
    rows["order_sort"] = pd.to_numeric(rows.get("bowl_order"), errors="coerce").fillna(99)
    rows["display_value"] = rows.apply(lambda row: f"{int(row['wickets_numeric'])}/{int(row['runs_against_numeric'])}", axis=1)
    rows["chip_classes"] = rows.apply(recent_bowling_chip_classes, axis=1)
    return recent_form_output(rows, "bowling")


def recent_form_output(rows: pd.DataFrame, discipline: str) -> pd.DataFrame:
    columns = [
        "canonical_player_id",
        "canonical_player_name",
        "display_player_name",
        "match_id",
        "match_date",
        "order_sort",
        "display_value",
        "chip_classes",
    ]
    output = rows[[column for column in columns if column in rows]].copy()
    for column in columns:
        if column not in output:
            output[column] = ""
    output["discipline"] = discipline
    return output.sort_values(["canonical_player_name", "match_date", "order_sort"], ascending=[True, False, True])


def recent_batting_display(row: pd.Series) -> str:
    score = f"{int(row['runs_numeric'])}{'*' if row.get('not_out') else ''}"
    balls = pd.to_numeric(row.get("balls_numeric"), errors="coerce")
    if pd.notna(balls) and float(balls) > 0:
        score += f"({int(balls)})"
    return score


def recent_batting_chip_classes(row: pd.Series) -> str:
    classes = []
    if row.get("runs_numeric", 0) >= 50:
        classes.append("hot")
    if row.get("not_out"):
        classes.append("notout")
    if row.get("runs_numeric", 0) == 0:
        classes.append("quiet")
    return " ".join(classes)


def recent_bowling_chip_classes(row: pd.Series) -> str:
    classes = []
    if row.get("wickets_numeric", 0) >= 3:
        classes.append("hot")
    if row.get("wickets_numeric", 0) == 0:
        classes.append("quiet")
    return " ".join(classes)


def player_dimension_columns(column: str) -> list[str]:
    return ["canonical_player_id", "canonical_player_name", "display_player_name", column]


def position_group(value: object) -> str | None:
    number = pd.to_numeric(value, errors="coerce")
    if pd.isna(number):
        return None
    position = int(number)
    if position <= 0:
        return None
    if position <= 2:
        return "Opener"
    if 3 <= position <= 9:
        return f"No. {position}"
    return "Tail"


def normalize_opponent_name(value: object) -> str:
    return normalize_opponent_club_name(value)


def normalize_ground_name(value: object) -> str:
    return shared_normalize_ground_name(value)


def phase_model_from_match_type(value: object) -> str | None:
    text = clean_text(value).casefold()
    if not text:
        return None
    if "t20" in text or "twenty20" in text or "twenty 20" in text:
        return "T20"
    if "one day" in text or "limited" in text or "odi" in text:
        return "One Day"
    if "two day" in text or "2 day" in text or "two-day" in text:
        return "Two Day"
    return None


def clean_text(value: object, fallback: str = "") -> str:
    if pd.isna(value):
        return fallback
    text = str(value).strip()
    return text if text else fallback


def is_not_out(row: pd.Series) -> bool:
    return is_not_out_values(row.get("dismissal_type"), row.get("dismissal_text"))


def is_batting_innings(row: pd.Series) -> bool:
    return is_batting_innings_values(row.get("dismissal_type"), row.get("dismissal_text"))


def dismissal_bucket(row: pd.Series) -> str:
    text = f"{row.get('dismissal_type', '')} {row.get('dismissal_text', '')}".casefold()
    if "caught" in text or re.search(r"\bc\b", text):
        return "Caught"
    if "bowled" in text:
        return "Bowled"
    if "lbw" in text:
        return "LBW"
    if "run out" in text:
        return "Run out"
    if "stump" in text:
        return "Stumped"
    return "Other"


def is_bowler_wicket_ball(row: pd.Series) -> bool:
    if not layout.parse_bool(row.get("is_wicket")):
        return False
    text = f"{row.get('dismissal_type', '')}".casefold()
    return not any(term in text for term in ["run out", "retired", "obstruct", "timed out"])


def phase_for_model(over: int, model: str) -> str:
    if model == "T20":
        if over <= 6:
            return "Opening"
        if over <= 16:
            return "Middle"
        return "Death"
    if model == "One Day":
        if over <= 10:
            return "Opening"
        if over <= 30:
            return "Middle"
        return "Death"
    return "New Ball" if over <= 15 else "Older Ball"


def best_high_score_from_labels(values: pd.Series) -> str:
    return layout.best_high_score_from_display_values(values)


def best_bbi_from_labels(values: pd.Series) -> str:
    return layout.best_bbi_from_display_values(values)


def divide_or_none(numerator: float, denominator: float) -> float | None:
    return None if not denominator else numerator / denominator


if __name__ == "__main__":
    raise SystemExit(main())
