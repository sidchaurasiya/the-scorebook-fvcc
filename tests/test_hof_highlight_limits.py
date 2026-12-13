import re

import pandas as pd
import pytest

from src.ui import layout


@pytest.mark.parametrize("available", [3, 5, 6, 9, 12])
def test_premiership_card_keeps_ten_records_and_focuses_only_long_lists(monkeypatch, available):
    monkeypatch.setattr(layout, "premiership_win_row_html", lambda row: f'<div>winner-{row.season_sort_key:02d}</div>')
    monkeypatch.setattr(layout, "player_premiership_row_html", lambda rank, row: f'<div>placement-{row.position:02d}</div>')
    rows = pd.DataFrame({"season_sort_key": range(1, available + 1), "position": range(1, available + 1)})
    wins = layout.premiership_wins_card_html(rows)
    players = layout.player_premiership_leaders_card_html(rows)
    limit = min(available, 10)
    assert re.findall(r"winner-(\d+)", wins) == [f"{i:02d}" for i in range(available, available - limit, -1)]
    assert re.findall(r"placement-(\d+)", players) == [f"{i:02d}" for i in range(1, limit + 1)]
    for card in (wins, players):
        assert card.index("premiership-card-title") < card.index("hof-highlight-viewport")
        assert ('data-hof-visible-rows="5"' in card) == (available > 5)
        assert ('tabindex="0" role="region"' in card) == (available > 5)


def test_premiership_result_and_link_are_in_one_action_block(monkeypatch):
    monkeypatch.setattr(layout, "season_overview_link_html", lambda season: f'<a href="?page=season-overview">{season}</a>')
    monkeypatch.setattr(layout, "scorecard_url_link_html", lambda *args, **kw: '<a href="/scorecard">View scorecard ↗</a>')
    row = pd.Series({"season": "Summer 2024/25", "grade_name": "Jack Kelly Shield",
                     "fvcc_team_name": "Home XI", "opponent_team_name": "Away XI",
                     "result_margin_display": "Won by 7 runs", "captain_name": "Example Captain"})
    card = layout.premiership_win_row_html(row)
    assert re.search(r'premiership-meta.*Summer 2024/25.*</a></span><span class="premiership-grade"> - Jack Kelly Shield', card)
    assert card.count("Jack Kelly Shield") == 1
    assert card.index("premiership-title") < card.index("Captain: Example Captain") < card.index("premiership-sideblock")
    assert re.search(r'premiership-sideblock.*Won by 7 runs.*🏆.*premiership-link.*View scorecard ↗', card)


def test_fastest_and_iconic_cards_keep_last_scrollable_record(monkeypatch):
    written = []
    monkeypatch.setattr(layout.st, "markdown", lambda html, **kwargs: written.append(html))
    monkeypatch.setattr(layout, "add_missing_canonical_player_ids", lambda rows: rows)
    monkeypatch.setattr(layout, "milestone_record_row_html", lambda i, r, col, suffix: f'<div>fast-{r.balls:02d}</div>')
    monkeypatch.setattr(layout, "player_profile_link_html", lambda id, label, **kw: str(label))
    rows = pd.DataFrame({"balls": list(range(30, 18, -1)), "final_runs": 50,
                         "canonical_player_name": [f"Name{i:02d}" for i in range(12)],
                         "match_date": "2026-10-01", "bowlingBestInnings": "4/20"})
    layout.render_ranked_record_card("Fastest 50s", rows, "balls", "balls", "empty")
    assert re.findall(r"fast-(\d+)", written[-1]) == [f"{i:02d}" for i in range(19, 29)]
    assert 'data-hof-visible-rows="5"' in written[-1]
    layout.render_performance_card("Best Bowling Innings", rows, "bowling")
    assert written[-1].count('class="performance-row"') == 10
    assert "Name09" in written[-1] and "Name10" not in written[-1]


def test_leader_card_filters_and_sorts_before_limiting(monkeypatch):
    written = []
    monkeypatch.setattr(layout.st, "markdown", lambda html, **kwargs: written.append(html))
    monkeypatch.setattr(layout, "eligible_career_rows", lambda rows: rows)
    monkeypatch.setattr(layout, "player_profile_link_html", lambda id, label, **kw: str(label))
    rows = pd.DataFrame({"Player": [f"Name{i:02d}" for i in range(13)],
                         "Runs": [*range(1, 12), 0, 10], "Bat Avg": [*range(1, 13), 25]})
    layout.render_hof_leader_card("Most Runs", rows, "Runs", "runs", "batting")
    assert re.findall(r"Name\d+", written[-1]) == ["Name10", "Name12", "Name09", "Name08", "Name07",
                                                     "Name06", "Name05", "Name04", "Name03", "Name02"]
    assert 'data-hof-visible-rows="5"' in written[-1]


def test_partnerships_immediately_precede_hat_tricks(monkeypatch, tmp_path):
    calls = []
    file = tmp_path / "records"
    file.touch()
    for attr in ("HALL_OF_FAME_HAT_TRICKS_PATH", "HALL_OF_FAME_PARTNERSHIP_RECORDS_PATH"):
        monkeypatch.setattr(layout, attr, file)
    for fn in ("render_premiership_records", "render_hall_of_fame_leaders", "render_match_winning_performances",
               "render_fastest_batting_milestone_records", "render_verified_partnership_records",
               "render_hat_trick_records", "render_record_holders", "render_best_ever_seasons"):
        monkeypatch.setattr(layout, fn, lambda *args, name=fn: calls.append(name))
    monkeypatch.setattr(layout, "get_active_club_id", lambda: "fvcc")
    layout.render_hof_highlights({"all_time": pd.DataFrame(), "active_players": set()}, None)
    assert calls == ["render_premiership_records", "render_hall_of_fame_leaders", "render_match_winning_performances",
                     "render_fastest_batting_milestone_records", "render_verified_partnership_records",
                     "render_hat_trick_records", "render_record_holders", "render_best_ever_seasons"]

