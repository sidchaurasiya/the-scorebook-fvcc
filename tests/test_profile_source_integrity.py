
import pandas as pd
import pytest

from scripts.build_player_profile_insight_exports import build_batting_breakdown, build_bowling_breakdown, build_fielding_breakdown
from scripts.grdcc_incremental_summaries import merge_summary
from src.data.profile_source_integrity import scorecard_profile_strike_rate
from src.ui.layout import same_scope_grade_strike_rate


def identity(**values):
    return {"canonical_player_id": "example", "canonical_player_name": "Example Player",
            "display_player_name": "Example Player", **values}


def batting(match, runs, balls, out, captain=""):
    return identity(match_id=match, innings_id=match+"-1", participant_id="example",
                    captain_label=captain, runs_numeric=runs, balls_numeric=balls, out=out,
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
    assert season["strike_rate"].item()==pytest.approx(65.236)
    assert pd.isna(season["bbb_balls_faced"].item())


def test_unrecorded_ball_count_is_distinct_from_zero():
    rows=pd.DataFrame([batting("final",100,100,True),batting("abandoned",5,pd.NA,False)])
    c=build_batting_breakdown(rows,pd.DataFrame(),"Captain","captain_label")
    assert c["scorecard_balls_faced"].item()==100
    assert c["scorecard_ball_innings"].item()==1
    assert pd.isna(c["strike_rate"].item())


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
            out.update(scorecard_balls_faced=balls,scorecard_ball_innings=1)
        return pd.DataFrame([out])
    older=row(147,233)
    extra=row(5,0)
    merged=merge_summary(older,extra,keys,["old"],["new"])
    assert merged["runs"].item()==152
    assert merged["strike_rate"].item()==pytest.approx(65.236)
    old_unavailable=merge_summary(row(147,233,False),extra,keys,["old"],["new"])
    assert pd.isna(scorecard_profile_strike_rate(old_unavailable).item())


def test_published_fallback_stays_with_matching_season_counters():
    detail=pd.DataFrame([{"breakdown_label":"2024/25","runs":152,"innings":11,"outs":8}])
    admitted=pd.DataFrame([{"Season":"2024/25","Runs":152,"Innings":11,"Outs":8,"Bat SR":65.24}])
    assert same_scope_grade_strike_rate(detail,admitted,"Season").item()==65.24
    assert pd.isna(same_scope_grade_strike_rate(detail.assign(runs=147),admitted,"Season").item())
