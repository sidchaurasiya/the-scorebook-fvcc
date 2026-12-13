
"""Build a disjoint historical FVCC scorecard restoration from reviewed official receipts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data.dismissal_status import batting_innings_mask, not_out_mask
from src.data.match_centre_parser import MatchCentrePayloads, parse_payloads
from src.utils.player_identity import is_private_or_anonymised_player
from scripts import build_club_app_facing_scorecards as display
from scripts import build_season_overview_detail_exports as seasons


CLUB = "fvcc"
OFFICIAL_CLUB = "7b78f08d-87d8-eb11-a7ad-2818780da0cc"

def read_receipt(source: Path, match_id: str) -> dict:
    stem = source / f"match={match_id}__scorecard"
    document = json.loads(stem.with_suffix(".json").read_bytes())
    body = stem.with_suffix(".body").read_bytes()
    payload = document["payload"]
    address = document["request"]["url"].split("?", 1)[0]
    if (
        payload.get("id") != match_id or
        hashlib.sha256(body).hexdigest() != document["request"]["body_sha256"]
        or json.loads(body) != payload
        or address != f"https://grassrootsapiproxy.cricket.com.au/scores/matches/{match_id}"
    ):
        raise ValueError(f"Unverified official scorecard receipt for {match_id}")
    return document


def captain_label(team: dict, accepted: dict, private: set[str]) -> str:
    choices = [
        row for row in team.get("players", [])
        if "Captain" in (row.get("roles") or [])
    ]
    if len(choices) != 1:
        return ""
    player = choices[0]
    player_id = player.get("participantId")
    name = player.get("name", "")
    if player_id in private or name.casefold() in private or is_private_or_anonymised_player(name):
        return ""
    return accepted.get(player_id, ("", ""))[1]


def accepted_source_ids(processed: Path) -> dict:
    frames = [
        pd.read_csv(processed / f"all_seasons_{kind}.csv", usecols=["player_id", "canonical_player_id", "canonical_player_name"])
        for kind in ("batting", "bowling", "fielding")
    ]
    merged = pd.concat(frames, ignore_index=True).dropna().drop_duplicates()
    result = {}
    for source, group in merged.groupby("player_id"):
        candidates = set(zip(group.canonical_player_id, group.canonical_player_name, strict=True))
        ids = {x[0] for x in candidates}
        names = set(group.canonical_player_name)
        if len(ids) == 1 and len(names) == 1 and not is_private_or_anonymised_player(next(iter(names))):
            result[source] = next(iter(candidates))
    return result


def anonymise_unapproved(frame: pd.DataFrame, accepted: dict, private: set[str]) -> pd.DataFrame:
    output = frame.copy()
    approved = (
        output["participant_id"].isin(accepted) & ~output["participant_id"].isin(private)
        & ~output["player_name"].fillna("").str.casefold().isin(private)
        & ~output["player_name"].map(is_private_or_anonymised_player)
    )
    # Respect exact binding. Names from an unapproved raw roster never enter a public projection.
    output.loc[approved, "player_name"] = output.loc[approved, "participant_id"].map(lambda key: accepted[key][1])
    output.loc[~approved, "player_name"] = "Private player"
    # Keep one distinct row for each anonymous performance. The club scorecard
    # exporter removes this temporary empty identifier and assigns a local row key.
    output.loc[~approved, "participant_id"] = "00000000-0000-0000-0000-000000000000"
    if "dismissal_text" in output:
        # Official commentary can contain opposing players' protected names.
        # The game-law dismissal category preserves the underlying outcome.
        output["dismissal_text"] = output["dismissal_type"]
    return output


def put_disjoint(path: Path, current: pd.DataFrame) -> None:
    if current.empty:
        return
    old = pd.read_csv(path, low_memory=False)
    foreign = set(current.columns) - set(old.columns)
    if foreign:
        raise ValueError(f"Unreviewed schema change in {path.name}: {sorted(foreign)}")
    if set(old["match_id"]) & set(current["match_id"]):
        raise ValueError(f"Official fixture rows already exist in {path.name}")
    # Preserve exact bytes of prior rows rather than reserializing their types.
    with path.open("ab") as stream:
        if path.stat().st_size and not path.read_bytes().endswith(b"\n"):
            stream.write(b"\n")
        stream.write(current.reindex(columns=old.columns).to_csv(index=False, header=False).encode())


def historical_frames(base: Path, source: Path, fixtures: list[str], protected: set[str]):
    from src.data.match_centre_fetcher import is_played_final_scorecard

    processed = base / "clubs" / CLUB / "data" / "processed"
    teams = pd.read_csv(processed / "teams.csv", low_memory=False)
    approved = accepted_source_ids(processed)
    metadata, packets = {}, []
    for match_id in fixtures:
        document = read_receipt(source, match_id)
        scorecard = document["payload"]
        if not is_played_final_scorecard(scorecard):
            raise ValueError(f"Historical correction requires a final scorecard with recorded play: {match_id}")
        own = [t for t in scorecard["teams"] if (t.get("owningOrganisation") or {}).get("id") == OFFICIAL_CLUB]
        if len(own) != 1:
            raise ValueError(f"Review match with ambiguous FVCC team scope: {match_id}")
        team_id = own[0]["id"]
        grade_id = scorecard["grade"]["id"]
        team_rows = teams.loc[teams["team_id"].eq(team_id) & teams["grade_id"].eq(grade_id)]
        identity = team_rows[["season_id", "season"]].drop_duplicates().to_dict("records")
        if len(identity) != 1:
            raise ValueError(f"No unique established season and grade for {match_id}")
        if identity[0]["season"] == "Summer 2026/27":
            raise ValueError(f"Current-season fixture is outside this historical task: {match_id}")
        if scorecard.get("status") not in {"ABANDONED","NO_RESULT","WASHED_OUT"}:
            raise ValueError(f"Historical correction is scoped to abandoned/no-result play: {match_id}")
        metadata[match_id] = {
            **identity[0], "source_team_ids": team_id,
            "club_captain_name": captain_label(own[0], approved, protected),
        }
        packets.append(MatchCentrePayloads(
            manifest={"fetched_at": document["request"]["fetched_at"]},
            scorecard=scorecard, balls={}, officials={},
        ))
    raw = parse_payloads(packets)
    for column in ("season_id", "season", "source_team_ids", "club_captain_name"):
        raw["all_matches"][column] = raw["all_matches"]["match_id"].map(lambda key: metadata[key][column])
    frames = {k:raw[f] for k,f in {
        "matches":"all_matches", "innings":"all_match_innings", "batting":"all_scorecard_batting",
        "bowling":"all_scorecard_bowling", "fielding":"all_scorecard_fielding", "balls":"all_ball_by_ball",
    }.items()}
    ids = {x["source_team_ids"] for x in metadata.values()}
    return raw, frames, teams, ids, approved


def persist(base: Path, target: Path, source: Path, fixtures: list[str], protected_keys: set[str]) -> None:
    if target.exists():
        raise FileExistsError(target)
    raw, frames, teams, ids, approved = historical_frames(base, source, fixtures, protected_keys)
    processed = base / "clubs" / CLUB / "data" / "processed"
    target.mkdir(parents=True)
    protected = target / "private"
    protected.mkdir(mode=0o700)
    for key, frame in raw.items():
        p = protected / f"{key}.csv"
        frame.to_csv(p, index=False)

    serving = target / "serving"
    serving.mkdir()
    season = serving / "season_overview"
    season.mkdir()
    exports = [
        "all_seasons_matches.csv", "all_seasons_scorecard_batting.csv", "all_seasons_scorecard_bowling.csv",
        "all_seasons_scorecard_fielding.csv", "season_overview/season_by_round_scorecards.csv",
    ]
    for path in exports:
        shutil.copyfile(processed / path, serving / path)
    safe = {**frames}
    for kind in ("batting", "bowling", "fielding"):
        safe[kind] = anonymise_unapproved(frames[kind], approved, protected_keys)
    put_disjoint(serving / exports[0], display.build_match_rows(safe["matches"], safe["innings"], teams))
    for kind, path, build in zip(
        ("batting", "bowling", "fielding"), exports[1:4],
        (display.build_batting_rows, display.build_bowling_rows, display.build_fielding_rows), strict=True,
    ):
        put_disjoint(serving / path, build(safe[kind], safe["matches"], ids, club_id=CLUB))
    rounds = seasons.build_season_by_round(safe, club_id=CLUB)
    if set(rounds["match_id"]) != set(fixtures) or rounds["match_id"].duplicated().any():
        raise ValueError("Round output does not contain the exact selected historical scope")
    put_disjoint(serving / exports[4], rounds)
    # Keep an independently reconcilable restricted contribution view next to the parsed frames.
    for kind in ("batting", "bowling", "fielding"):
        subset = frames[kind].loc[frames[kind]["team_id"].isin(ids)].copy()
        if kind == "batting":
            subset = subset.loc[batting_innings_mask(subset)].copy()
            subset["not_out"] = not_out_mask(subset)
        subset["canonical_player_id"] = subset["participant_id"].map(lambda value: approved.get(value, ("", ""))[0])
        subset["canonical_player_name"] = subset["participant_id"].map(lambda value: approved.get(value, ("", ""))[1])
        subset.to_csv(protected / f"fvcc_{kind}_contributions.csv", index=False)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--target", type=Path, required=True)
    p.add_argument("--fixture", action="append", required=True)
    p.add_argument("--protected-identities", type=Path, required=True)
    a = p.parse_args()
    if len(set(a.fixture)) != len(a.fixture):
        raise ValueError("Each historical fixture may be selected only once")
    os.umask(0o077)
    private = set(json.loads(a.protected_identities.read_bytes()))
    private |= {str(x).casefold() for x in private}
    persist(ROOT, a.target, a.source, a.fixture, private)


if __name__ == "__main__":
    main()
