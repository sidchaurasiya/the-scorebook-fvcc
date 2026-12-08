"""Keep reused masked Hawks source identifiers generic and unlinked.

The fingerprints represent the existing Hawks protection decisions for
reused and registered PlayCricket participant keys. Numeric scorecard and
partnership evidence is retained.
"""

from __future__ import annotations

import csv
import hashlib
import re
from pathlib import Path
from typing import Iterable, Mapping

import pandas as pd


HAWKS_CLUB_ID = "glen-waverley-hawks"
PRIVATE_PLAYER_LABEL = "Private player"
HAWKS_SCOPED_PLACEHOLDER_MATCH_IDS = frozenset(
    {
        "53cac8a4-b211-4414-b4c2-23c6383a65cf",
        "59c0c453-e1b3-463a-9709-7b123af37593",
        "74fb0105-e36c-4bb2-97d5-33bb32c64160",
    }
)
_INVALID_NIL_UUID_PLACEHOLDER_PATTERN = re.compile(
    r"^00000000-0000-0000-0000-0000000000[0-9]{2}$", re.IGNORECASE
)
MASKED_HAWKS_PARTICIPANT_ID_SHA256 = frozenset(
    {
        "7ac1b8d7010bb6cd3a3e84e7f90136b880bbc899e428ece49333372911ab9052",
        "90d5b0a26955772ebda61cd86cef90ec4f0a4efd29b8a7099df640bc94a8cc0a",
    }
)

# Registered participants can also have historical derived export keys.
REGISTERED_HAWKS_PARTICIPANT_ID_SHA256 = frozenset({
    "c67f2fc391b678929fa47eccbc9e5838712c50f95307f40e7edaf8a3677d5b7e",
    "f7705c84b4167610664d6ea08c43d5a862127ee05659415d2c1e7d807b503e6b",
    "e0f9dff0dc486956fc9a34b81a48adc538ee1fbaabb96a38d7657390bb4389ae",
})
PROTECTED_HAWKS_PARTICIPANT_ID_SHA256 = (
    MASKED_HAWKS_PARTICIPANT_ID_SHA256 | REGISTERED_HAWKS_PARTICIPANT_ID_SHA256
)
_UUID_EXPORT_KEY = re.compile(r"^(?:raw_)?([a-f0-9]{8}(?:[-_][a-f0-9]{4}){3}[-_][a-f0-9]{12})$", re.IGNORECASE)
# Full, verified Hawks labels used by legacy exports without participant IDs.
# Initials and surname abbreviations can refer to unrelated players.
REGISTERED_HAWKS_FULL_LABEL_SHA256 = frozenset({
    "4a8005f05ddccbc743213171938189e01109e2d202724a09e767628975f640c7",
})
_FULL_LABEL_PARTS = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)
PUBLIC_REFERENCE_COLUMNS = ("best_batter", "best_bowler", "dismissal", "dismissal_text", "breakdown_label")
_IDENTITY_AUDIT_ID_COLUMNS = frozenset({
    "source_ids", "seasons_by_source_id", "canonical_player_ids_after",
})
_UUID_IN_AUDIT = re.compile(r"(?<!\w)" + _UUID_EXPORT_KEY.pattern[1:-1] + r"(?!\w)", re.IGNORECASE)


ID_COLUMNS = frozenset(
    {
        "player_id",
        "participant_id",
        "raw_player_id",
        "source_participant_id",
        "striker_participant_id",
        "bowler_participant_id",
        "batter_participant_id",
        "fielder_participant_id",
        "dismissed_player_participant_id",
        "participant_1_id",
        "participant_2_id",
        "player_1_id",
        "player_2_id",
        "canonical_player_id",
        "player_key",
        "player_1_canonical_id",
        "player_2_canonical_id",
    }
)
NAME_COLUMNS = frozenset(
    {
        "player_name",
        "Player",
        "player",
        "short_name",
        "raw_player_name",
        "canonical_player_name",
        "display_player_name",
        "player_1_name",
        "player_2_name",
        "striker_name",
        "batter_name",
        "bowler_name",
        "fielder_name",
    }
)
GENERIC_LABELS = frozenset(
    {
        "private player",
        "anonymous player",
        "anonymised player",
        "anonymized player",
        "masked player",
        "unknown",
        "unknown player",
        "name withheld",
        "withheld",
    }
)


def text_value(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    text = str(value).strip()
    return "" if text.casefold() in {"nan", "none"} else text


def participant_fingerprint(value: object) -> str:
    return hashlib.sha256(text_value(value).encode("utf-8")).hexdigest()


def is_masked_hawks_participant_id(
    value: object,
    *,
    fingerprints: Iterable[str] = PROTECTED_HAWKS_PARTICIPANT_ID_SHA256,
) -> bool:
    text = text_value(value)
    if not text:
        return False
    match = _UUID_EXPORT_KEY.fullmatch(text)
    normalized = match.group(1).casefold().replace("_", "-") if match else text
    return participant_fingerprint(normalized) in fingerprints or (
        normalized != text and participant_fingerprint(text) in fingerprints
    )


def is_match_scoped_hawks_placeholder(value: object, match_id: object) -> bool:
    """Recognize only verified placeholder-shaped rows in the reviewed matches."""
    match_text = text_value(match_id).casefold()
    participant_text = text_value(value)
    return (
        match_text in HAWKS_SCOPED_PLACEHOLDER_MATCH_IDS
        and bool(_INVALID_NIL_UUID_PLACEHOLDER_PATTERN.fullmatch(participant_text))
    )


def is_generic_player_label(value: object) -> bool:
    text = text_value(value)
    return (
        not text
        or text.casefold() in GENERIC_LABELS
        or set(text) <= {"*", "•"}
    )


def normalize_link_label(value: object) -> str:
    return " ".join(text_value(value).casefold().split())


def is_registered_hawks_label(
    value: object, *, fingerprints: Iterable[str] = REGISTERED_HAWKS_FULL_LABEL_SHA256,
) -> bool:
    return participant_fingerprint(normalize_link_label(value)) in fingerprints


def mask_registered_hawks_reference(
    value: object, *, fingerprints: Iterable[str] = REGISTERED_HAWKS_FULL_LABEL_SHA256,
) -> object:
    """Mask a registered full label in a rendered reference, keeping its figures."""
    if not isinstance(value, str):
        return value
    words = list(_FULL_LABEL_PARTS.finditer(value))
    for start, end in reversed(list(zip(words, words[1:]))):
        separator = value[start.end():end.start()]
        if not separator or not all(c.isspace() or c in "_-" for c in separator):
            continue
        label = f"{start.group()} {end.group()}"
        if is_registered_hawks_label(label, fingerprints=fingerprints):
            value = value[:start.start()] + PRIVATE_PLAYER_LABEL + value[end.end():]
    return value


def mask_hawks_identity_audit(frame: pd.DataFrame) -> pd.DataFrame:
    """Redact protected keys inside historical diagnostic lists and label the affected rows."""
    output = frame.copy()
    protected = pd.Series(False, index=output.index)
    def redact(match: re.Match) -> str:
        token = match.group(0)
        return PRIVATE_PLAYER_LABEL if is_masked_hawks_participant_id(token) else token

    for column in _IDENTITY_AUDIT_ID_COLUMNS.intersection(output.columns):
        redacted = output[column].map(lambda value: _UUID_IN_AUDIT.sub(redact, value) if isinstance(value, str) else value)
        protected |= output[column].fillna("").ne(redacted.fillna(""))
        output[column] = redacted
    if "display_name" in output:
        output.loc[protected, "display_name"] = PRIVATE_PLAYER_LABEL
    return output


def scorecard_link_key(match_id: object, name: object) -> tuple[str, str] | None:
    match_text = text_value(match_id)
    name_text = normalize_link_label(name)
    if not match_text or not name_text:
        return None
    return match_text, hashlib.sha256(name_text.encode("utf-8")).hexdigest()


def collect_ambiguous_scorecard_link_keys(
    rows: Iterable[Mapping[str, object]] | pd.DataFrame,
    *,
    fingerprints: Iterable[str] = PROTECTED_HAWKS_PARTICIPANT_ID_SHA256,
) -> set[tuple[str, str]]:
    records = rows.to_dict("records") if isinstance(rows, pd.DataFrame) else rows
    keys: set[tuple[str, str]] = set()
    for row in records:
        participant_id = next(
            (text_value(row.get(column)) for column in ("participant_id", "player_id", "raw_player_id")
             if text_value(row.get(column))),
            "",
        )
        if not (
            is_masked_hawks_participant_id(participant_id, fingerprints=fingerprints)
            or is_match_scoped_hawks_placeholder(participant_id, row.get("match_id"))
        ):
            continue
        label = next(
            (text_value(row.get(column)) for column in ("player_name", "raw_player_name", "canonical_player_name")
             if text_value(row.get(column))),
            "",
        )
        if is_generic_player_label(label):
            continue
        key = scorecard_link_key(row.get("match_id"), label)
        if key:
            keys.add(key)
    return keys


def mask_hawks_participant_rows(
    frame: pd.DataFrame,
    *,
    id_columns: Iterable[str] | None = None,
    name_columns: Iterable[str] | None = None,
    fingerprints: Iterable[str] = PROTECTED_HAWKS_PARTICIPANT_ID_SHA256,
) -> tuple[pd.DataFrame, int]:
    """Mask governed Hawks placeholder rows, keeping scorecard statistics."""
    output = frame.copy()
    ids = [column for column in (id_columns or ID_COLUMNS) if column in output.columns]
    names = [column for column in (name_columns or NAME_COLUMNS) if column in output.columns]
    if output.empty or not (ids or names):
        return output, 0
    masked = masked_hawks_participant_mask(output, id_columns=ids, fingerprints=fingerprints)
    for column in names:
        masked |= output[column].map(is_registered_hawks_label)
    count = int(masked.sum())
    if not count:
        return output, 0
    for column in names:
        output.loc[masked, column] = PRIVATE_PLAYER_LABEL
    for column in ids:
        output.loc[masked, column] = ""
    if "player_name_key" in output:
        output.loc[masked, "player_name_key"] = ""
    return output, count


def masked_hawks_participant_mask(
    frame: pd.DataFrame,
    *,
    id_columns: Iterable[str] | None = None,
    fingerprints: Iterable[str] = PROTECTED_HAWKS_PARTICIPANT_ID_SHA256,
) -> pd.Series:
    ids = [column for column in (id_columns or ID_COLUMNS) if column in frame.columns]
    masked = pd.Series(False, index=frame.index)
    fingerprint_set = set(fingerprints)
    for column in ids:
        masked |= frame[column].map(
            lambda value: is_masked_hawks_participant_id(value, fingerprints=fingerprint_set)
        )
    if "match_id" in frame and HAWKS_SCOPED_PLACEHOLDER_MATCH_IDS:
        scoped_match = frame["match_id"].map(
            lambda value: text_value(value).casefold() in HAWKS_SCOPED_PLACEHOLDER_MATCH_IDS
        )
        malformed_placeholder = pd.Series(False, index=frame.index)
        for column in ids:
            malformed_placeholder |= frame[column].map(
                lambda value: bool(_INVALID_NIL_UUID_PLACEHOLDER_PATTERN.fullmatch(text_value(value)))
            )
        masked |= scoped_match & malformed_placeholder
    return masked


def mask_hawks_unscoped_match_count_diagnostic(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Clear placeholder IDs only in the named Hawks match-count diagnostic."""
    output = frame.copy()
    ids = [column for column in ID_COLUMNS if column in output.columns]
    names = [column for column in NAME_COLUMNS if column in output.columns]
    if output.empty or not ids:
        return output, 0
    masked = pd.Series(False, index=output.index)
    for column in ids:
        masked |= output[column].map(
            lambda value: bool(_INVALID_NIL_UUID_PLACEHOLDER_PATTERN.fullmatch(text_value(value)))
        )
    count = int(masked.sum())
    if not count:
        return output, 0
    for column in names:
        output.loc[masked, column] = PRIVATE_PLAYER_LABEL
    for column in ids:
        output.loc[masked, column] = ""
    return output, count


def sanitize_hawks_source_frames(
    frames: Mapping[str, pd.DataFrame],
    *,
    club_id: str | None,
    fingerprints: Iterable[str] = PROTECTED_HAWKS_PARTICIPANT_ID_SHA256,
) -> dict[str, pd.DataFrame]:
    """Anonymize reused source tokens in memory before club-specific builders run."""
    copied = {name: frame.copy() for name, frame in frames.items()}
    if str(club_id or "").strip().casefold() != HAWKS_CLUB_ID:
        return copied
    output: dict[str, pd.DataFrame] = {}
    for name, frame in copied.items():
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            output[name] = frame
            continue
        mask = masked_hawks_participant_mask(frame, fingerprints=fingerprints)
        for column in NAME_COLUMNS.intersection(frame.columns):
            mask |= frame[column].map(is_registered_hawks_label)
        sanitized, _ = mask_hawks_participant_rows(frame, fingerprints=fingerprints)
        if mask.any():
            sanitized["_gwhcc_masked_placeholder"] = mask
        output[name] = sanitized
    return output


def exclude_hawks_masked_source_rows(frames: Mapping[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Exclude anonymous source rows from person-level aggregate builders."""
    output: dict[str, pd.DataFrame] = {}
    for name, frame in frames.items():
        if isinstance(frame, pd.DataFrame) and "_gwhcc_masked_placeholder" in frame:
            output[name] = frame.loc[~frame["_gwhcc_masked_placeholder"].fillna(False).astype(bool)].drop(
                columns=["_gwhcc_masked_placeholder"]
            ).copy()
        else:
            output[name] = frame.copy() if isinstance(frame, pd.DataFrame) else frame
    return output


def mask_scorecard_record_links(
    frame: pd.DataFrame,
    link_keys: Iterable[tuple[str, str]],
) -> tuple[pd.DataFrame, int]:
    """Remove inferred profile identity from same-match name-only links."""
    output = frame.copy()
    key_set = set(link_keys)
    if output.empty or not {"match_id", "canonical_player_name"} <= set(output.columns):
        return output, 0
    masked = output["canonical_player_name"].map(is_generic_player_label)
    masked |= output["canonical_player_name"].map(is_registered_hawks_label)
    masked |= output.apply(
        lambda row: scorecard_link_key(row.get("match_id"), row.get("canonical_player_name")) in key_set,
        axis=1,
    )
    changed = pd.Series(False, index=output.index)
    for column in NAME_COLUMNS:
        if column in output:
            changed |= masked & output[column].fillna("").astype(str).ne(PRIVATE_PLAYER_LABEL)
    for column in ID_COLUMNS:
        if column in output:
            changed |= masked & output[column].fillna("").astype(str).str.strip().ne("")
    count = int(changed.sum())
    if not count:
        return output, 0
    for column in NAME_COLUMNS:
        if column in output:
            output.loc[changed, column] = PRIVATE_PLAYER_LABEL
    for column in ID_COLUMNS:
        if column in output:
            output.loc[changed, column] = ""
    return output, count


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _write_csv_rows(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def mask_hawks_partnership_actors(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Clear each protected batter independently and retain the partnership."""
    output = frame.copy()
    changed = pd.Series(False, index=output.index)
    for side in (1, 2):
        key_columns = {f"participant_{side}_id", f"player_{side}_id", f"player_{side}_canonical_id"}
        present = key_columns.intersection(output.columns)
        if not present:
            continue
        masked = masked_hawks_participant_mask(output, id_columns=present)
        name = f"player_{side}_name"
        if name in output:
            masked |= output[name].map(is_registered_hawks_label)
        output.loc[masked, list(present)] = ""
        if name in output:
            output.loc[masked, name] = PRIVATE_PLAYER_LABEL
        changed |= masked
    return output, int(changed.sum())


def sanitize_hawks_processed_tree(processed_dir: str | Path) -> dict[str, int]:
    """Idempotently sanitize public output for governed token and match-scoped rows."""
    processed = Path(processed_dir)
    scorecard_paths = [
        processed / name
        for name in (
            "all_seasons_scorecard_batting.csv",
            "all_seasons_scorecard_bowling.csv",
            "all_seasons_scorecard_fielding.csv",
        )
    ]
    source_rows: list[dict[str, str]] = []
    for path in scorecard_paths:
        if path.exists():
            _, rows = _read_csv_rows(path)
            source_rows.extend(rows)
    link_keys = collect_ambiguous_scorecard_link_keys(source_rows)
    changed: dict[str, int] = {}
    for path in sorted(processed.rglob("*.csv")):
        columns, rows = _read_csv_rows(path)
        if not rows:
            continue
        if path.name in {"partnership_events.csv", "partnership_records.csv"}:
            sanitized, count = mask_hawks_partnership_actors(pd.DataFrame(rows, columns=columns))
            if count:
                _write_csv_rows(path, columns, sanitized.fillna("").to_dict("records"))
                changed[path.relative_to(processed).as_posix()] = count
            continue
        if path.name == "scorecard_record_links.csv":
            frame = pd.DataFrame(rows, columns=columns)
            sanitized, count = mask_scorecard_record_links(frame, link_keys)
            if count:
                _write_csv_rows(path, columns, sanitized.fillna("").to_dict("records"))
                changed[path.relative_to(processed).as_posix()] = count
            continue
        id_columns = [column for column in columns if column in ID_COLUMNS]
        name_columns = [column for column in columns if column in NAME_COLUMNS]
        frame = pd.DataFrame(rows, columns=columns).fillna("")
        relative = path.relative_to(processed).as_posix()
        if relative == "validation/gwhcc_match_count_policy_player_impact.csv":
            frame, _ = mask_hawks_unscoped_match_count_diagnostic(frame)
        sanitized, _ = mask_hawks_participant_rows(
            frame,
            id_columns=id_columns,
            name_columns=name_columns,
        )
        for column in set(PUBLIC_REFERENCE_COLUMNS).intersection(columns):
            sanitized[column] = sanitized[column].map(mask_registered_hawks_reference)
        if relative in {
            "validation/gwhcc_customer_feedback_identity_audit.csv",
            "validation/gwhcc_duplicate_identity_review.csv",
        }:
            sanitized = mask_hawks_identity_audit(sanitized)
        count = sum(left != right for left, right in zip(
            (tuple(row[column] for column in columns) for row in rows),
            sanitized.itertuples(index=False, name=None),
        ))
        if count:
            _write_csv_rows(path, columns, sanitized.fillna("").to_dict("records"))
            changed[path.relative_to(processed).as_posix()] = count
    return changed
