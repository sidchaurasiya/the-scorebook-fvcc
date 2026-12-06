from collections import Counter
import json

import pandas as pd
import pytest

from src.config.club_config import get_data_root
from src.data.fvcc_appearance_evidence import disjoint_appearance_delta


def test_reviewed_fvcc_aliases_count_each_match_once():
    root = get_data_root('fvcc')
    evidence = json.loads((root / 'source/verified_disjoint_appearances.json').read_text())
    scope = evidence[0]
    counts = Counter(row['raw_player_id'] for row in scope['fixtures'])
    rows = pd.DataFrame([
        {**{key: scope[key] for key in ('canonical_player_id', 'season_id', 'team_id', 'grade_id')},
         'raw_player_id': raw_id, 'matches': count}
        for raw_id, count in counts.items()
    ])
    assert disjoint_appearance_delta([rows, rows, rows], evidence) == 1
    assert disjoint_appearance_delta([rows.iloc[:1]], evidence) == 0
    assert disjoint_appearance_delta([rows.assign(team_id='another-club')], evidence) == 0
    opposing_grade = rows.iloc[:1].assign(grade_id='separate-grade')
    assert disjoint_appearance_delta([rows, opposing_grade], evidence) == 0

    duplicate_fixture = {**scope, 'fixtures': [*scope['fixtures'], scope['fixtures'][0]]}
    with pytest.raises(ValueError, match='fixtures must be distinct'):
        disjoint_appearance_delta([rows], [duplicate_fixture])
