"""Reconcile FVCC aliases with an exact and reviewed match partition."""

from collections import Counter
from functools import lru_cache
import json
from pathlib import Path

import pandas as pd

from src.config.club_config import get_data_root


@lru_cache(maxsize=4)
def _read_evidence(path: Path, modified_ns: int) -> list[dict]:
    return json.loads(path.read_text())


def fvcc_disjoint_appearance_delta(frames: list[pd.DataFrame]) -> int:
    path = get_data_root('fvcc') / 'source' / 'verified_disjoint_appearances.json'
    if not path.is_file():
        return 0
    return disjoint_appearance_delta(frames, _read_evidence(path, path.stat().st_mtime_ns))


def disjoint_appearance_delta(frames: list[pd.DataFrame], evidence: list[dict]) -> int:
    keys = ['canonical_player_id', 'season_id', 'team_id', 'grade_id']
    columns = [*keys, 'raw_player_id', 'matches']
    known = [frame[columns] for frame in frames if set(columns) <= set(frame.columns)]
    if not known:
        return 0
    observed = pd.concat(known, ignore_index=True).drop_duplicates()
    observed['matches'] = pd.to_numeric(observed['matches'], errors='coerce')
    delta = 0
    applied = set()
    for group in evidence:
        scope = tuple(group[key] for key in keys)
        scope_prefix = scope[:-1]
        if scope_prefix in applied:
            raise ValueError('Duplicate reviewed FVCC appearance scope')
        applied.add(scope_prefix)
        team_season = observed[observed[keys[:-1]].eq(pd.Series(dict(zip(keys[:-1], scope_prefix)))).all(axis=1)]
        if not team_season['grade_id'].eq(scope[-1]).all():
            continue
        same = team_season
        fixture_ids = [fixture['match_id'] for fixture in group['fixtures']]
        counts = Counter(fixture['raw_player_id'] for fixture in group['fixtures'])
        if not counts or len(set(fixture_ids)) != len(fixture_ids):
            raise ValueError('Reviewed FVCC fixtures must be distinct')
        if same.raw_player_id.duplicated().any() or dict(zip(same.raw_player_id, same.matches)) != counts:
            continue
        # The ordinary Profile rule takes the largest count for the team and
        # season. Replace that rule only when the site's exact fixture evidence
        # accounts for every raw identity in this scoped group.
        delta += len(fixture_ids) - max(counts.values())
    return delta
