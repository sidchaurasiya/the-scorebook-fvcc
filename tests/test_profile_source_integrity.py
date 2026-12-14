
import pandas as pd
import pytest

from scripts.build_player_profile_insight_exports import build_batting_breakdown, build_bowling_breakdown, build_fielding_breakdown
from scripts.grdcc_incremental_summaries import merge_summary
from src.data.profile_source_integrity import (
    batting_rate_records, bowling_rate_records, certify_batting_delivery_inputs,
    scorecard_bowling_rates, scorecard_profile_strike_rate,
)
from src.ui.layout import apply_profile_scope_strike_rates, format_bat_sr_display


def identity(**values):
    return {"canonical_player_id": "example", "canonical_player_name": "Example Player",
            "display_player_name": "Example Player", **values}


def batting(match, runs, balls, out, captain=""):
    return identity(match_id=match, innings_id=match+"-1", participant_id="example",
                    bat_instance=1, captain_label=captain, runs_numeric=runs, balls_numeric=balls,
                    runs_scored=runs, balls_faced=balls, out=out,
                    score_display=str(runs)+("" if out else "*"), high_score_sort=runs,
                    high_score_not_out_sort=not out, is_30=30<=runs<50, is_50=50<=runs<100,
                    is_100=runs>=100, is_duck=runs==0 and out, fours_numeric=0, sixes_numeric=0)


def test_missing_captain_keeps_source_performances_with_distinct_scorecard_balls():
    rows=pd.DataFrame([batting("final",147,233,True,"Known"),batting("abandoned",5,0,False)])
    captain=build_batting_breakdown(rows,pd.DataFrame(),"Captain","captain_label")
    assert captain["runs"].sum()==152
    assert captain.loc[captain.breakdown_label.eq("Captain not recorded"),"high_score"].item()=="5*"
    official=rows.assign(season_label="2024/25")
    season=build_batting_breakdown(official,pd.DataFrame(),"Season","season_label")
    assert season["strike_rate"].item() == pytest.approx(147 * 100 / 233)
    assert pd.isna(season["bbb_balls_faced"].item())


def test_unrecorded_ball_count_is_distinct_from_zero():
    rows=pd.DataFrame([batting("final",100,100,True),batting("abandoned",5,pd.NA,False)])
    c=build_batting_breakdown(rows,pd.DataFrame(),"Captain","captain_label")
    assert c["scorecard_balls_faced"].item()==100
    assert c["scorecard_ball_innings"].item()==1
    assert c["strike_rate"].item() == 100


def test_every_discipline_conserves_contributions_without_a_captain_label():
    bowling=pd.DataFrame([identity(match_id="f", balls_numeric=0, runs_against_numeric=2,
                                   wickets_numeric=1,bbi_display="1/2",is_3wi=False,is_5wi=False,
                                   wides_numeric=2,no_balls_numeric=0)])
    breakdown=build_bowling_breakdown(bowling,"Captain","captain_label")
    assert breakdown["wickets"].item()==1
    assert breakdown["breakdown_label"].item()=="Captain not recorded"
    assert pd.isna(breakdown["eco"].item())
    fielding=pd.DataFrame([identity(catches=1,stumpings=1,run_outs_total=0,dismissals_total=2)])
    table=build_fielding_breakdown(fielding,"Captain","captain_label")
    assert table["catches"].item()==1
    assert table["breakdown_label"].item()=="Captain not recorded"


def test_incremental_merge_keeps_independent_denominators():
    keys=["canonical_player_id","dimension","discipline","breakdown_label"]
    def row(runs,balls,with_scope=True):
        out=identity(dimension="Season",discipline="Batting",breakdown_label="2024/25",runs=runs,
                     innings=1,outs=1,strike_rate=70,bbb_runs=20,bbb_balls_faced=30)
        if with_scope:
            out.update(scorecard_balls_faced=balls, scorecard_ball_innings=1, sr_runs=runs if balls else 0,
                       sr_balls=balls, sr_innings=bool(balls), sr_positive_ball_innings=bool(balls),
                       sr_delivery_innings=0)
        return pd.DataFrame([out])
    older=row(147,233)
    extra=row(5,0)
    merged=merge_summary(older,extra,keys,["old"],["new"])
    assert merged["runs"].item()==152
    assert merged["strike_rate"].item() == pytest.approx(147 * 100 / 233)
    old_unavailable=merge_summary(row(147,233,False),extra,keys,["old"],["new"])
    assert pd.isna(scorecard_profile_strike_rate(old_unavailable).item())


def test_published_provider_rate_cannot_enter_same_scope_without_its_matched_counters():
    detail = pd.DataFrame([{"dimension": "Season", "breakdown_label": "2024/25", "runs": 152,
                            "innings": 11, "outs": 8}])
    core = pd.DataFrame([{"Season": "2024/25", "Runs": 152, "Innings": 11, "Outs": 8, "Bat SR": 65.24}])
    assert pd.isna(apply_profile_scope_strike_rates(core, detail, "Season")["Bat SR"].item())
    observed = detail.assign(sr_runs=126, sr_balls=233, sr_innings=7,
                             sr_positive_ball_innings=7, sr_delivery_innings=0)
    result = apply_profile_scope_strike_rates(core, observed, "Season")
    assert result["Runs"].item() == 152
    assert format_bat_sr_display(result["Bat SR"].item()) == "54.08"


def test_zero_runs_count_and_unverified_source_zeroes_do_not_mix_scopes():
    rows = pd.DataFrame([batting("positive", 50, 40, True), batting("duck", 0, 10, True),
                         batting("abandoned", 5, 0, False), batting("historical", 100, None, False)])
    ledger = batting_rate_records(rows)
    assert ledger["sr_runs"].sum() == 50 and ledger["sr_balls"].sum() == 50
    assert ledger["sr_innings"].sum() == 2
    assert scorecard_profile_strike_rate(ledger.sum().to_frame().T).item() == 100
    assert pd.isna(scorecard_profile_strike_rate(ledger.iloc[[2]]).item())


def test_duplicate_exact_innings_count_once_and_conflicting_versions_need_resolution():
    official = batting("final", 50, 40, True)
    copies = pd.DataFrame([official, official, batting("historical", 9, 10, True)])
    assert batting_rate_records(copies)["sr_balls"].tolist() == [40, 0, 10]
    copies.loc[1, "balls_faced"] = 37
    assert batting_rate_records(copies)["sr_balls"].tolist() == [0, 0, 10]


def test_scorecard_wins_and_confirmed_non_striker_can_be_a_zero_ball_innings():
    batting_rows = pd.DataFrame([batting("f", 0, 0, False), {
        **batting("f", 1, 1, False), "participant_id": "other",
    }])
    innings = pd.DataFrame([{"match_id": "f", "innings_id": "f-1", "overs_bowled": "0.2", "runs_scored": 1, "wickets_fallen": 0}])
    events = pd.DataFrame([
        {"match_id": "f", "innings_id": "f-1", "ball_event_id": f"event-{i}",
         "is_legal_delivery": True, "total_runs": i, "runs_bat": i, "wides": 0,
         "striker_balls_faced": i+1, "striker_participant_id": "other", "non_striker_participant_id": "example",
         "progress_wickets": 0}
        for i in range(2)
    ])
    observed = batting_rate_records(certify_batting_delivery_inputs(batting_rows, innings, events))
    assert observed["sr_innings"].tolist() == [1, 1]
    assert observed["sr_balls"].tolist() == [0, 1]
    partial = batting_rate_records(certify_batting_delivery_inputs(batting_rows, innings, events.iloc[:1]))
    assert partial["sr_innings"].tolist() == [0, 1]
    supplement = batting_rows.copy()
    supplement.loc[1, "balls_faced"] = pd.NA
    matched = batting_rate_records(certify_batting_delivery_inputs(supplement, innings, events))
    assert matched["sr_balls"].tolist() == [0, 2]
    assert matched["sr_delivery_innings"].tolist() == [0, 1]


def test_bowling_metrics_each_use_their_own_matching_records():
    official = pd.DataFrame([
        {"runs_conceded": 42, "wickets_taken": 3, "overs_bowled": "8.2", "wides": 1, "no_balls": 0},
        {"runs_conceded": 9, "wickets_taken": 1, "overs_bowled": None, "wides": 1, "no_balls": 1},
        {"runs_conceded": 10, "wickets_taken": 1, "overs_bowled": "3.6", "wides": 0, "no_balls": 0},
    ])
    totals = bowling_rate_records(official).sum(min_count=1).to_frame().T
    rates = scorecard_bowling_rates(totals).iloc[0]
    assert rates["bowl_avg"] == pytest.approx(61 / 5)
    assert rates["eco"] == pytest.approx(6 * 42 / 50)
    assert rates["bowl_sr"] == pytest.approx(50 / 3)
    assert rates["extras_pct"] == pytest.approx(100 / 50)
