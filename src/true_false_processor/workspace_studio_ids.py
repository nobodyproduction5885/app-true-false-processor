from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Final

STUDIO_ID_MAX_LENGTH: Final = 64
_STUDIO_ID: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_NON_IDENTIFIER_RUN: Final = re.compile(r"[^a-z0-9]+")


def validate_studio_id(value: str) -> str:
    """Return one valid Studio definition ID or raise a fixed safe error."""

    if not isinstance(value, str) or not _STUDIO_ID.fullmatch(value):
        raise ValueError("Studio ID must be a path-free structured identifier")
    return value


def normalize_studio_id_source(value: str, *, fallback: str) -> str:
    """Normalize user-authored semantic text into the existing Studio ID contract.

    This helper generates an identifier only. It does not generate or alter the
    authored title, question text, measure meaning, scoring, rationale, or any
    other product content.
    """

    fallback_id = validate_studio_id(fallback)
    if not isinstance(value, str):
        raise ValueError("Studio ID source must be a string")

    ascii_text = (
        unicodedata.normalize("NFKD", value)
        .encode("ascii", errors="ignore")
        .decode("ascii")
        .casefold()
    )
    candidate = _NON_IDENTIFIER_RUN.sub("_", ascii_text).strip("_-")
    if not candidate:
        candidate = fallback_id

    candidate = candidate[:STUDIO_ID_MAX_LENGTH].rstrip("_-")
    if not candidate:
        candidate = fallback_id
    if not candidate[0].isalnum():
        candidate = f"{fallback_id}_{candidate}"[:STUDIO_ID_MAX_LENGTH].rstrip("_-")

    return validate_studio_id(candidate)


def next_available_studio_id(
    source: str,
    existing_ids: Iterable[str],
    *,
    fallback: str,
) -> str:
    """Return a deterministic non-overwriting ID for the current workspace state."""

    base = normalize_studio_id_source(source, fallback=fallback)
    occupied = set(existing_ids)
    if base not in occupied:
        return base

    counter = 2
    while True:
        suffix = f"_{counter}"
        available_base_length = STUDIO_ID_MAX_LENGTH - len(suffix)
        stem = base[:available_base_length].rstrip("_-") or fallback
        candidate = f"{stem}{suffix}"
        if candidate not in occupied:
            return validate_studio_id(candidate)
        counter += 1
