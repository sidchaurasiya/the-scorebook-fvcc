"""Check batting pair attribution without changing shared dismissal statistics."""

from pathlib import Path
import os

import pandas as pd
import pytest

from src.data.ball_by_ball_parser import build_partnerships as alternate_partnerships
from src.data.match_centre_parser import build_ball_partnerships


def ball(n, pair, runs=0, *, wickets=0, dismissed=None, dismissal=None, legal=True):
    return {
        "match_id": "fixture", "innings_id": "innings", "batting_team_id": "team",
        "innings_number": 1, "innings_order": 1, "ball_event_id": f"event-{n}",
        "source_ball_event_id": f"event-{n}", "over_number": (n - 1) // 6,
        "ball_number": n, "ball_display_number": n,
        "striker_participant_id": pair[0], "non_striker_participant_id": pair[1],
        "striker_short_name": pair[0], "non_striker_short_name": pair[1],
        "dismissed_participant_id": dismissed, "dismissal_type": dismissal,
        "is_wicket": dismissed is not None, "progress_wickets": wickets,
        "is_legal_delivery": legal, "total_runs": runs,
    }


def results(*events):
    source = pd.DataFrame(events)
    first = build_ball_partnerships(source)
    alternate = alternate_partnerships(source).rename(
        columns={"legal_balls": "balls", "batter_1_short_name": "batter_1_name",
                 "batter_2_short_name": "batter_2_name"}
    )
    columns = ["partnership_number", "partnership_segment_id", "runs", "balls", "pair_evidence_status",
               "batter_1_participant_id", "batter_2_participant_id", "segment_end_reason"]
    pd.testing.assert_frame_equal(first[columns], alternate[columns])
    assert first.runs.sum() == source.drop_duplicates("ball_event_id").total_runs.sum()
    assert first.balls.sum() == source.drop_duplicates("ball_event_id").is_legal_delivery.sum()
    assert first.partnership_segment_id.is_unique
    return first


def test_one_retirement_and_strike_swaps_keep_same_wicket():
    first = results(ball(5, ("a", "b"), 2), ball(7, ("b", "a"), 3),
                    ball(8, ("a", "b"), 4, dismissed="b", dismissal="Retired Hurt"),
                    ball(9, ("a", "c"), 5))
    assert first.runs.tolist() == [9, 5]
    assert first.partnership_number.tolist() == [1, 1]
    assert first.segment_end_reason.tolist() == ["retirement", "innings end"]
    assert first.wicket_ending_participant_id.isna().all()


def test_two_successive_retirements_and_a_return():
    frame = results(ball(1, ("a", "b"), 6), ball(2, ("a", "c"), 1),
                    ball(3, ("d", "c"), 2), ball(4, ("a", "b"), 4))
    assert frame.partnership_number.tolist() == [1, 1, 1, 1]
    assert frame.partnership_segment_id.tolist() == ["1", "1:2", "1:3", "1:4"]
    assert frame.runs.tolist() == [6, 1, 2, 4]


@pytest.mark.parametrize("wicket_pair", [("a", "b"), ("a", "c")])
def test_non_striker_run_out_with_runs_is_attributed_to_outgoing_pair(wicket_pair):
    rows = results(ball(1, ("a", "b"), 2),
                   ball(2, wicket_pair, 1, wickets=1, dismissed="b", dismissal="Run Out"),
                   ball(3, ("a", "c"), 3, wickets=1))
    assert rows.runs.tolist() == [3, 3]
    assert rows.partnership_number.tolist() == [1, 2]
    assert rows.batter_2_participant_id.tolist() == ["b", "c"]


def test_extras_and_repeated_event():
    wide = {**ball(1, ("a", "b"), 2, legal=False), "wides": 2}
    no_ball = {**ball(2, ("a", "b"), 3, legal=False), "no_balls": 1, "runs_bat": 2}
    bye = {**ball(3, ("b", "a"), 1), "byes": 1}
    leg_bye = {**ball(4, ("a", "b"), 2), "leg_byes": 2}
    rows = results(wide, wide, no_ball, bye, leg_bye)
    assert rows.iloc[0].runs == 8 and rows.iloc[0].balls == 2


def test_missing_pair_is_kept_in_source_accounting_but_never_inferred():
    rows = results(ball(1, ("a", "b"), 3), ball(2, ("a", None), 5),
                   ball(3, ("a", "c"), 2))
    assert rows.runs.tolist() == [3, 5, 2]
    assert rows.pair_evidence_status.tolist() == ["unresolved"] * 3
    assert rows.iloc[1].batter_2_participant_id is None


def test_conventional_partnership_is_unchanged():
    rows = results(ball(1, ("a", "b"), 3),
                   ball(2, ("b", "a"), 0, wickets=1, dismissed="b", dismissal="Caught"),
                   ball(3, ("a", "c"), 5, wickets=1))
    assert rows.runs.tolist() == [3, 5]
    assert rows.partnership_segment_id.tolist() == ["1", "2"]


def test_bhan_source_partitions():
    root = os.environ.get("SCOREBOOK_MATCH_CENTRE_ROOT")
    if not root:
        pytest.skip("Owner-private historical delivery archive is required")
    inn = "6bec5629-7268-4f33-8cea-e4755c5623f5"
    match = "6905f946-64a0-4f33-85e0-0d720095fac6"
    folder = Path(root) / "all_available"
    source = pd.read_csv(folder / "all_ball_by_ball.csv", low_memory=False)
    source = source[source.innings_id.eq(inn) & source.match_id.eq(match)]
    assert len(source) == source.ball_event_id.nunique() == 222
    stands = build_ball_partnerships(source)
    assert stands.runs.sum() == 238 and stands.balls.sum() == 210
    interval = stands[stands.partnership_number.eq(2)]
    assert interval.runs.tolist() == [79, 65, 23, 0]
    assert interval.balls.tolist() == [80, 52, 18, 2]
    assert interval.partnership_segment_id.tolist() == ["2", "2:2", "2:3", "2:4"]
    assert all(frozenset(pair) == {"K Bhan", "J Bhan"} for pair in interval.iloc[[0]][
        ["batter_1_name", "batter_2_name"]].itertuples(index=False, name=None))

