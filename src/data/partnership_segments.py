"""Reconstruct independently attributed batting stands from delivery participants."""

from collections import Counter
from itertools import groupby

import pandas as pd


PAIR_COLUMNS = ["partnership_segment_id", "pair_evidence_status", "segment_end_reason"]
NON_WICKET_EXITS = {"retired not out", "retired hurt", "retired ill", "not out"}


def present(value):
    if value is None or pd.isna(value):
        return None
    return str(value).strip() or None


def count(value):
    return int(float(value)) if present(value) else None


def score(ball, name):
    value = count(ball.get(f"progress_{name}"))
    if value is None:
        parts = (present(ball.get("progress_score")) or "").split("-")
        if len(parts) == 2 and all(part.isdigit() for part in parts):
            value = int(parts[0 if name == "wickets" else 1])
    return value


def flag(value):
    return str(value).strip().casefold() in ("true", "1", "1.0")


def participants(ball):
    return {
        participant: present(ball.get(f"{role}_short_name"))
        for role in ("striker", "non_striker")
        if (participant := present(ball.get(f"{role}_participant_id")))
    }


def delivery_assignments(rows):
    """The provider gives the batting pair on the event and the score after it."""
    prior = {}
    wickets = 0
    progress_runs = 0
    for ball in rows:
        pair = participants(ball)
        key = frozenset(pair)
        dismissed = present(ball.get("dismissed_participant_id"))
        dismissal = (present(ball.get("dismissal_type")) or "").casefold().replace("-", " ")
        retire = dismissal in NON_WICKET_EXITS
        observed = score(ball, "wickets")
        wicket = observed == wickets + 1 if observed is not None else flag(ball.get("is_wicket")) and not retire
        uncertain = observed is not None and observed not in (wickets, wickets + 1)
        if retire and wicket or observed == wickets and flag(ball.get("is_wicket")) and not retire:
            uncertain = True
        if wicket and dismissed and dismissed not in key:
            # Only a corroborated pre-event pair can replace a post-event pair.
            # The shared survivor and the outgoing batter must be evidenced.
            previous = frozenset(prior)
            if len(key) == len(previous) == 2 and dismissed in previous and len(key & previous) == 1:
                pair = prior
                key = previous
            else:
                uncertain = True
        if len(key) != 2 or uncertain:
            key = None
        runs = count(ball.get("total_runs")) or 0
        after_runs = score(ball, "runs")
        after_runs = progress_runs + runs if after_runs is None else after_runs
        after_wickets = wickets + int(wicket) if observed is None else observed
        yield (wickets, key), (ball, pair, progress_runs, after_runs, after_wickets,
                               "wicket" if wicket else "retirement" if retire and dismissed else None)
        progress_runs, wickets = after_runs, after_wickets
        prior = {} if wicket or retire or not key else pair


def delivery_stands(innings, event_column):
    """Keep each contiguous pair and wicket interval separate, including returns."""
    order = ["over_number", "ball_number"]
    if "ball_time" in innings:
        order.append("ball_time")
    rows = innings.sort_values(order, kind="stable").to_dict("records")
    # Event identity deduplicates snapshots without collapsing different balls at
    # a repeated display number. Contradictory duplicates require source review.
    events = {}
    seen_rows = []
    for row in rows:
        event = present(row.get(event_column))
        if event is None:
            seen_rows.append(row)
        elif event not in events:
            events[event] = row
            seen_rows.append(row)
        else:
            prior = events[event]
            for field in ("striker_participant_id", "non_striker_participant_id", "total_runs",
                          "progress_wickets", "dismissed_participant_id", "is_legal_delivery"):
                if present(prior.get(field)) != present(row.get(field)):
                    raise ValueError("A repeated delivery event contains conflicting partnership evidence")

    # Retirement events can close a pair even if the same two identities are
    # listed on the following event. Keep each period separately identifiable.
    def spans():
        boundary = 0
        for key, row in delivery_assignments(seen_rows):
            yield (*key, boundary), row
            if row[-1]:
                boundary += 1

    groups = [(key, [v for _, v in sequence]) for key, sequence in groupby(spans(), lambda v: v[0])]
    occurrences = Counter()
    for index, ((fallen, pair, _), deliveries) in enumerate(groups):
        wicket_number = fallen + 1
        occurrences[wicket_number] += 1
        ordinal = occurrences[wicket_number]
        id_ = str(wicket_number) if ordinal == 1 else f"{wicket_number}:{ordinal}"
        first, last = deliveries[0], deliveries[-1]
        before = groups[index - 1][0] if index else None
        after = groups[index + 1][0] if index + 1 < len(groups) else None
        gap = pair is None or any(key and key[0] == fallen and key[1] is None for key in (before, after))
        batters = list(first[1].items()) if pair else []
        yield {
            "partnership_number": wicket_number,
            "partnership_segment_id": id_,
            "pair_evidence_status": "unresolved" if gap else "verified",
            "segment_end_reason": last[-1] or ("pair change" if after else "innings end"),
            "batter_1_participant_id": batters[0][0] if batters else None,
            "batter_1_name": batters[0][1] if batters else None,
            "batter_2_participant_id": batters[1][0] if batters else None,
            "batter_2_name": batters[1][1] if batters else None,
            "start_score": f"{fallen}-{first[2]}",
            "end_score": f"{last[4]}-{last[3]}",
            "runs": sum(count(v[0].get("total_runs")) or 0 for v in deliveries),
            "balls": sum(flag(v[0].get("is_legal_delivery")) for v in deliveries),
            "wicket_ending_participant_id": last[0].get("dismissed_participant_id") if last[-1] == "wicket" else None,
            "dismissal_type": last[0].get("dismissal_type") if last[-1] else None,
            "first": first[0],
            "last": last[0],
        }

