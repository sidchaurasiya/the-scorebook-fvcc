"""Use official scorecards for figures and a separate gate for delivery analytics."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
import re

FINAL_SCORECARD_STATUSES = frozenset({"COMPLETED", "ABANDONED", "NO_RESULT"})
DELIVERY_RUN_FIELDS = ("runsBat", "wides", "noBalls", "byes", "legByes", "penaltyRuns")


def integer(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return int(number) if number.is_finite() and number == number.to_integral_value() else None


def legal_balls(overs):
    match = re.fullmatch(r"([0-9]+)(?:\.([0-5]))?", str(overs).strip())
    if match is None:
        return None
    return int(match[1]) * 6 + int(match[2] or 0)


def is_final_scorecard(status):
    return str(status or "").strip().upper() in FINAL_SCORECARD_STATUSES


def scorecard_records_play(scorecard):
    """Recognize official play even if the result was abandoned."""
    for innings in scorecard.get("innings") or []:
        if any((n or 0) > 0 for n in (
            integer(innings.get("runsScored")), integer(innings.get("numberOfWicketsFallen")),
            legal_balls(innings.get("oversBowled")),
        )):
            return True
        for table, fields in (
            ("batting", ("runsScored", "ballsFaced")),
            ("bowling", ("runsConceded", "wicketsTaken")),
            ("fielding", ("totalCatches", "catches", "wicketKeeperCatches", "stumpings", "runOuts",
                          "assistedRunOuts", "unassistedRunOuts")),
        ):
            if any((integer(row.get(field)) or 0) > 0 for row in innings.get(table) or [] for field in fields):
                return True
        if any((legal_balls(row.get("oversBowled")) or 0) > 0 for row in innings.get("bowling") or []):
            return True
    return False


def innings_delivery_coverage(card, feed):
    """Compare a single innings without amending either provider experience."""
    balls = feed.get("balls") or []
    ids = [str(row.get("id") or "").strip() for row in balls]
    expected_balls = legal_balls(card.get("oversBowled"))
    expected_runs = integer(card.get("runsScored"))
    expected_wickets = integer(card.get("numberOfWicketsFallen"))
    runs = [integer(row.get(field)) for row in balls for field in DELIVERY_RUN_FIELDS]
    extras = [(integer(row.get("wides")), integer(row.get("noBalls"))) for row in balls]
    standings = [integer(row.get("progressWickets")) for row in balls]
    actual_balls = (sum(wide == 0 and no_ball == 0 for wide, no_ball in extras)
                    if all(None not in pair for pair in extras) else None)
    actual_runs = sum(runs) if None not in runs else None
    actual_wickets = max(standings, default=0) if None not in standings else None

    reasons = []
    if not balls:
        reasons.append("delivery_events_unavailable")
    if any(not event for event in ids) or len(set(ids)) != len(ids):
        reasons.append("delivery_event_id_missing_or_repeated")
    if feed and card.get("battingTeamId") != feed.get("battingTeamId"):
        reasons.append("delivery_batting_team_disagrees")
    for actual, expected, metric in (
        (actual_balls, expected_balls, "legal_balls"),
        (actual_runs, expected_runs, "runs"),
        (actual_wickets, expected_wickets, "wickets"),
    ):
        if actual is None or expected is None or actual != expected:
            reasons.append(f"delivery_{metric}_unavailable_or_disagree")

    return {
        "innings_id": str(card["id"]),
        "delivery_analytics": "held" if reasons else "available",
        "reasons": reasons,
        "delivery_event_count": len(ids),
        "delivery_distinct_event_count": len(set(ids) - {""}),
        "scorecard_legal_balls": expected_balls, "delivery_legal_balls": actual_balls,
        "scorecard_runs": expected_runs, "delivery_runs": actual_runs,
        "scorecard_wickets": expected_wickets, "delivery_wickets": actual_wickets,
    }


def project_delivery_analytics(scorecard, delivery):
    """Project only corroborated innings. The calling receipt store keeps the original feed."""
    official = scorecard.get("innings") or []
    official_ids = [i.get("id") for i in official]
    if not all(official_ids) or len(set(official_ids)) != len(official_ids):
        raise ValueError("Missing or duplicate official scorecard innings identity")
    feed = delivery.get("innings") or []
    ids = Counter(i.get("id") for i in feed)
    by_id = {i["id"]: i for i in feed if i.get("id") and ids[i["id"]] == 1}
    available = []
    coverage = []
    for innings in official:
        mid = innings["id"]
        row = innings_delivery_coverage(innings, by_id.get(mid, {}))
        if ids[mid] > 1:
            row["reasons"].append("delivery_innings_id_repeated")
        if not row["reasons"]:
            available.append(mid)
        row["fixture_id"] = scorecard["id"]
        coverage.append(row)
    for iid in sorted(set(ids) - set(official_ids), key=str):
        coverage.append({"fixture_id": scorecard["id"], "innings_id": iid,
                         "delivery_analytics": "held", "reasons": ["delivery_innings_not_found_on_scorecard"]})

    projected = {**delivery, "innings": [v for v in feed if v.get("id") in available]}
    return projected, coverage


def validate_delivery_analytics_projection(frames, coverage):
    """A sealed scorecard intake cannot reintroduce a held or unlisted innings."""
    allowed = {(str(row["fixture_id"]), str(row["innings_id"])) for row in coverage
               if row["delivery_analytics"] == "available"}
    for name in ("balls", "overs", "partnerships"):
        frame = frames.get(name)
        if frame is None or frame.empty:
            continue
        if not {"match_id", "innings_id"} <= set(frame):
            raise ValueError(f"Cannot verify delivery analytics keys for {name}")
        keys = set(zip(frame["match_id"].astype(str), frame["innings_id"].astype(str)))
        if keys - allowed:
            raise ValueError(f"Unproven delivery innings reintroduced in {name}")
