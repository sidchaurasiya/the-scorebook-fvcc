
"""Regression checks against the seven source-backed FVCC backfill entries."""
from pathlib import Path

import pandas as pd

FVCC = Path(__file__).resolve().parents[1] / "clubs/fvcc/data/processed"
ABANDONED_BATTING = {
    "24826972-be49-4b1a-9e8d-3cddd03244eb": 93,
    "6fe066eb-767e-4017-a6e2-dabf56e58f7d": 12,
    "b290ade7-1910-408e-95cb-39f8ea3b30b4": 97,
    "5375b0c1-bd93-4619-b327-ab9e4624c49e": 26,
    "e44127a4-7489-4b63-bd43-221b7a2e1750": 112,
}
BOWLED_ONLY = {
    "4c849607-6ae3-4c36-9ad9-c54481fefbc7": 9,
    "9a841c2d-727e-4eee-8e4e-be053eb09bef": 3,
}


def test_played_abandoned_fixtures_keep_official_performance_and_one_listing():
    batting = pd.read_csv(FVCC / "all_seasons_scorecard_batting.csv",low_memory=False)
    bowling = pd.read_csv(FVCC / "all_seasons_scorecard_bowling.csv",low_memory=False)
    round_rows = pd.read_csv(FVCC / "season_overview/season_by_round_scorecards.csv",low_memory=False)
    fixtures = set(ABANDONED_BATTING) | set(BOWLED_ONLY)
    subset = round_rows.loc[round_rows.match_id.isin(fixtures)]
    assert set(subset.match_id) == fixtures and subset.match_id.is_unique
    sums = batting.loc[batting.match_id.isin(fixtures)].groupby("match_id").runs.sum().to_dict()
    assert {k:v for k,v in sums.items() if v} == ABANDONED_BATTING
    assert bowling.loc[bowling.match_id.isin(BOWLED_ONLY)].groupby("match_id").wickets.sum().to_dict() == BOWLED_ONLY
    assert not subset.season.eq("Summer 2026/27").any()
