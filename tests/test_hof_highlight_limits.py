import pandas as pd
from src.ui import layout


def test_premiership_cards_render_only_first_five_sorted_rows(monkeypatch):
    monkeypatch.setattr(layout, 'premiership_win_row_html', lambda r: f'winner-{r.season_sort_key:02d} ')
    monkeypatch.setattr(layout, 'player_premiership_row_html', lambda i, r: f'placement-{r.position:02d} ')
    rows = pd.DataFrame({'season_sort_key': range(1, 9), 'position': range(1, 9)})
    wins = layout.premiership_wins_card_html(rows)
    players = layout.player_premiership_leaders_card_html(rows)
    assert wins.count('winner-') == players.count('placement-') == 5
    assert 'winner-08 ' in wins and 'winner-04 ' in wins and 'winner-03 ' not in wins
    assert 'placement-05 ' in players and 'placement-06 ' not in players
    assert 'scroll' not in wins and 'scroll' not in players


def test_fastest_and_iconic_cards_never_render_extra_rows(monkeypatch):
    written = []
    monkeypatch.setattr(layout.st, 'markdown', lambda html, **kwargs: written.append(html))
    monkeypatch.setattr(layout, 'add_missing_canonical_player_ids', lambda rows: rows)
    monkeypatch.setattr(layout, 'milestone_record_row_html', lambda i, r, col, suffix: f'fast-{r.balls:02d} ')
    monkeypatch.setattr(layout, 'player_profile_link_html', lambda id, label, **kw: str(label))
    rows = pd.DataFrame({'balls': [35, 21, 26, 23, 24, 25, 34], 'final_runs': 50,
                         'canonical_player_name': ['Name'+str(i) for i in range(7)], 'match_date': '2026-10-01',
                         'bowlingBestInnings': '4/20'})
    layout.render_ranked_record_card('Fastest 50s', rows, 'balls', 'balls', 'empty')
    assert written[-1].count('fast-') == 5 and 'fast-26 ' in written[-1] and 'fast-34 ' not in written[-1]
    assert 'scroll' not in written[-1]
    layout.render_performance_card('Best Bowling Innings', rows, 'bowling')
    assert written[-1].count('class="performance-row"') == 5 and 'Name5' not in written[-1]


def test_partnerships_immediately_precede_hat_tricks(monkeypatch, tmp_path):
    calls = []
    file = tmp_path / 'records'
    file.touch()
    for attr in ('HALL_OF_FAME_HAT_TRICKS_PATH','HALL_OF_FAME_PARTNERSHIP_RECORDS_PATH'):
        monkeypatch.setattr(layout, attr, file)
    for fn in ('render_premiership_records','render_hall_of_fame_leaders','render_match_winning_performances',
               'render_fastest_batting_milestone_records','render_verified_partnership_records',
               'render_hat_trick_records','render_record_holders','render_best_ever_seasons'):
        monkeypatch.setattr(layout, fn, lambda *args, name=fn: calls.append(name))
    monkeypatch.setattr(layout,'get_active_club_id',lambda:'fvcc')
    layout.render_hof_highlights({'all_time':pd.DataFrame(),'active_players':set()},None)
    assert calls == ['render_premiership_records','render_hall_of_fame_leaders','render_match_winning_performances',
                     'render_fastest_batting_milestone_records','render_verified_partnership_records',
                     'render_hat_trick_records','render_record_holders','render_best_ever_seasons']

