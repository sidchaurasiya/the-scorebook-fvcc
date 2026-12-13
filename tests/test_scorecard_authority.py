
import copy

import pandas as pd
import pytest

from scripts.build_fvcc_incremental_refresh import scored_participation
from src.data.gwhcc_incremental import eligible_match_ids
from src.data.scorecard_authority import project_delivery_analytics, scorecard_records_play, validate_delivery_analytics_projection


def ball(key, runs, wides=0):
    return {"id": key, "runsBat": runs, "wides": wides, "noBalls": 0, "byes": 0, "legByes": 0,
            "penaltyRuns": 0, "progressWickets": 0}


def card_innings(key, team, runs):
    return {"id": key, "battingTeamId": team, "oversBowled": "0.1", "runsScored": runs, "numberOfWicketsFallen": 0}


def test_abandoned_scorecard_keeps_official_figures_when_one_innings_is_held():
    card = {"id": "m1", "status": "ABANDONED", "innings": [
        card_innings("i1", "club", 5), card_innings("i2", "opponent", 2),
    ]}
    feed = {"innings": [
        {"id": "i1", "battingTeamId": "club", "balls": [ball("b1", 3), ball("b2", 0, wides=1)]},
        {"id": "i2", "battingTeamId": "opponent", "balls": [ball("b3", 2)]},
    ]}
    original = copy.deepcopy(feed)
    projection, audit = project_delivery_analytics(card, feed)
    assert scorecard_records_play(card)
    assert card["innings"][0]["runsScored"] == 5
    assert feed == original
    assert [i["id"] for i in projection["innings"]] == ["i2"]
    assert audit[0]["reasons"] == ["delivery_runs_unavailable_or_disagree"]
    assert audit[0]["scorecard_legal_balls"] == audit[0]["delivery_legal_balls"] == 1
    assert audit[1]["delivery_analytics"] == "available"
    validate_delivery_analytics_projection({"balls": pd.DataFrame({"match_id": ["m1"], "innings_id": ["i2"]})}, audit)
    with pytest.raises(ValueError, match="Unproven delivery innings"):
        validate_delivery_analytics_projection({"balls": pd.DataFrame({"match_id": ["m1"], "innings_id": ["i1"]})}, audit)


def test_no_result_with_play_counts_and_empty_batting_placeholders_do_not():
    card = {"id": "retained", "status": "NO_RESULT", "matchSchedule": [{"startDateTime": "2026-12-14T08:00:00+11:00"}],
            "teams": [{"id": "club", "players": [{"participantId": "player", "name": "Player"}]}],
            "innings": [{"id": "i1", "runsScored": 0, "oversBowled": 0,
                         "fielding": [{"participantId": "player", "runOuts": 1}]}]}
    assert scored_participation([card], {"club"}, "2026-12-14T12:00:00+11:00")["player_id"].tolist() == ["player"]
    card["innings"][0].update(fielding=[], batting=[{"participantId": "player", "runsScored": 0, "ballsFaced": 0}])
    assert not scorecard_records_play(card)
    with pytest.raises(ValueError, match="no verified scored participation"):
        scored_participation([card], {"club"}, "2026-12-14T12:00:00+11:00")
    matches = pd.DataFrame({"match_id": ["retained", "live"], "status": ["NO_RESULT", "LIVE"],
                            "first_match_day": ["2026-12-14T08:00:00+11:00"] * 2})
    innings = pd.DataFrame({"match_id": ["retained", "live"], "runs_scored": [3, 3],
                            "wickets_fallen": [0, 0], "overs_bowled": [1, 1]})
    assert eligible_match_ids(matches, innings, "2026-12-14") == {"retained"}


def test_missing_and_duplicate_deliveries_cannot_block_scorecard_play():
    card = {"id": "m1", "status": "COMPLETED", "innings": [card_innings("i1", "club", 1)]}
    for feed in ({}, {"innings": [{"id": "i1", "battingTeamId": "club", "balls": [ball("duplicate", 1), ball("duplicate", 1)]}]}):
        a, audit = project_delivery_analytics(card, feed)
        assert scorecard_records_play(card)
        assert a["innings"] == []
        assert audit[0]["delivery_analytics"] == "held"
