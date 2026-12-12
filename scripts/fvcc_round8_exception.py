"""Validate the explicitly approved, immutable Third XI scorecard exception."""
import hashlib
import json

FIXTURE = "d0972d67-acdd-4ea5-b140-21a587a70e14"
INNINGS = "3df0e19b-3a67-4f5c-98c2-9ca4df3125a5"
SCORECARD = "79ad514592fb622ed7a303b9bc4d534f22a4a13f707ee58cfa1759b6ef5057a6"
DELIVERIES = "860a434dd117edfd95b6dd7f751cc05d4b4a5430877e944ebe0276c85b21dd1e"


def verify_round8_exception(source, selected, quarantined):
    """Require exact official versions and quarantine only verified mismatching input."""
    if FIXTURE not in selected:
        return
    if INNINGS not in quarantined:
        raise ValueError("Third XI Round 8 delivery analytics must stay quarantined")
    payloads = {}
    for kind, expected in (("scorecard", SCORECARD), ("balls", DELIVERIES)):
        stem = source / f"match={FIXTURE}__{kind}"
        body = stem.with_suffix(".body").read_bytes()
        packet = json.loads(stem.with_suffix(".json").read_bytes())
        if hashlib.sha256(body).hexdigest() != expected or json.loads(body) != packet["payload"]:
            raise ValueError("Third XI Round 8 source versions require renewed review")
        if packet["request"]["body_sha256"] != expected:
            raise ValueError("Third XI Round 8 source receipt hash differs from the reviewed body")
        payloads[kind] = packet["payload"]
    card = payloads["scorecard"]
    results = {row["id"]: row for row in card["innings"]}
    events = {row["id"]: row for row in payloads["balls"]["innings"]}
    if card["id"] != FIXTURE or card["status"] != "COMPLETED" or results.keys() != events.keys():
        raise ValueError("Third XI Round 8 exact source scope differs")
    metrics = {"wideBalls": "wides", "noBalls": "noBalls", "byesRuns": "byes",
               "legByesRuns": "legByes", "penalties": "penaltyRuns"}
    for id_, row in results.items():
        balls = events[id_]["balls"]
        total = lambda field: sum(int(b.get(field) or 0) for b in balls)
        legal = sum(not (b.get("wides") or b.get("noBalls")) for b in balls)
        discrepant = id_ == INNINGS
        wides = int(discrepant)
        if (len({b["id"] for b in balls}) != len(balls) or legal != 210
                or row["oversBowled"] != 35 or (row["runsScored"], row["wideBalls"]) !=
                ((187, 8) if discrepant else (192, 7))
                or any(int(row[k]) - total(v) != (wides if k == "wideBalls" else 0)
                       for k, v in metrics.items())
                or row["runsScored"] - total("runsBat") - sum(total(v) for v in metrics.values()) != wides):
            raise ValueError("Third XI Round 8 is outside the one-wide approval")

