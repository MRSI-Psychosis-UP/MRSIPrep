"""General utilities."""

from __future__ import annotations

import csv
import re
from pathlib import Path


def format_elapsed_hm(seconds: float) -> str:
    """Elapsed time as hours-minutes (e.g. '2h05m'), falling back to seconds
    for sub-minute durations (e.g. cached reruns)."""
    total = int(seconds)
    if total < 60:
        return f"{total}s"
    minutes, _ = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


def normalize_subject(label: str) -> str:
    label = str(label).strip()
    return label[4:] if label.startswith("sub-") else label


def normalize_session(label: str | None) -> str | None:
    if label is None:
        return None
    label = str(label).strip()
    if not label:
        return None
    if label.startswith("ses-"):
        label = label[4:]
    if label.upper().startswith("T"):
        return f"V{label[1:]}"
    return label


def parse_participant_label_entry(label: str) -> tuple[str, str | None]:
    """Split one ``--participant-label`` entry into ``(subject, session)``.

    Accepts a combined ``sub-XXXX_ses-YYYY`` (or bare ``XXXX_YYYY``) token so a
    specific subject/session pair can be named in one argument instead of
    requiring a separate, order-sensitive ``--session-label`` list -- the
    latter cross-products with *every* named subject, which breaks down once
    more than one subject needs a different, specific session. A plain
    subject label (no ``_ses-``) is returned with ``session=None``, meaning
    "every session this subject has", resolved later by
    :func:`mrsiprep.workflows.participant.collect_recordings`.
    """
    label = str(label).strip()
    match = re.match(r"^(?:sub-)?(.+?)_ses-(.+)$", label)
    if match:
        return normalize_subject(match.group(1)), normalize_session(match.group(2))
    return normalize_subject(label), None


def parse_bids_entities(filename: str | Path) -> dict[str, str | None]:
    base = Path(filename).name
    entities: dict[str, str | None] = {}
    for key in ("sub", "ses", "run", "acq", "space", "res", "met", "desc", "label", "atlas", "scale"):
        match = re.search(rf"{key}-([^_]+)", base)
        entities[key] = match.group(1) if match else None
    return entities


_SUBJECT_COLUMNS = {"participant_id", "subject", "subject_id", "sub", "id"}
_SESSION_COLUMNS = {"session", "session_id", "ses"}
_T1_COLUMNS = {"t1", "t1w", "t1_path", "t1_pattern"}

TABLE_SUFFIXES = (".tsv", ".csv")


def read_t1_table(path: str | Path) -> dict[tuple[str, str | None], str]:
    """A ``--t1`` table: ``{(subject, session or None): path-or-patterns}``.

    Columns: a subject column, an optional session column (a row without a
    session applies to every session of that subject) and a ``t1`` column
    holding a file path or comma-separated filename patterns.
    """
    path = Path(path)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    table: dict[tuple[str, str | None], str] = {}
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        headers = reader.fieldnames or []
        sub_col = next((h for h in headers if h.lower() in _SUBJECT_COLUMNS), None)
        ses_col = next((h for h in headers if h.lower() in _SESSION_COLUMNS), None)
        t1_col = next((h for h in headers if h.lower() in _T1_COLUMNS), None)
        if sub_col is None or t1_col is None:
            raise ValueError(
                f"--t1 table {path} needs a subject column ({', '.join(sorted(_SUBJECT_COLUMNS))}) and a T1w "
                f"column ({', '.join(sorted(_T1_COLUMNS))}); found {', '.join(headers) or 'no header'}."
            )
        for row in reader:
            sub, t1 = str(row.get(sub_col) or "").strip(), str(row.get(t1_col) or "").strip()
            if sub and t1:
                ses = normalize_session(row.get(ses_col)) if ses_col else None
                table[(normalize_subject(sub), ses)] = t1
    return table


def read_participant_pairs(path: str | Path) -> list[tuple[str, str | None]]:
    path = Path(path)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    pairs: list[tuple[str, str | None]] = []
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        headers = reader.fieldnames or []
        sub_col = next((h for h in headers if h.lower() in _SUBJECT_COLUMNS), None)
        ses_col = next((h for h in headers if h.lower() in _SESSION_COLUMNS), None)
        if sub_col is None:
            raise ValueError("Participants file must contain a subject column.")
        for row in reader:
            sub = str(row.get(sub_col, "")).strip()
            ses = str(row.get(ses_col, "")).strip() if ses_col else None
            if not sub:
                continue
            pairs.append((normalize_subject(sub), normalize_session(ses)))
    return list(dict.fromkeys(pairs))
