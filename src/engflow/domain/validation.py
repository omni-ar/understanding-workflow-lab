"""Shape checks for untrusted input, applied before any lookup."""

from __future__ import annotations

import re

from engflow.errors import InvalidInputError

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,127}")
MAX_TEXT = 500
MAX_QUANTITY = 1_000_000


def identifier(value: str, what: str) -> str:
    if not _ID.fullmatch(value):
        raise InvalidInputError(f"{what} is not a valid identifier")
    return value


def idempotency_key(value: str) -> str:
    if not _KEY.fullmatch(value):
        raise InvalidInputError("idempotency key must be 8-128 letters, digits or ._:-")
    return value


def text(value: str, what: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > MAX_TEXT or not cleaned.isprintable():
        raise InvalidInputError(f"{what} must be 1-{MAX_TEXT} printable characters")
    return cleaned


def quantity(value: int) -> int:
    if not 1 <= value <= MAX_QUANTITY:
        raise InvalidInputError(f"quantity must be between 1 and {MAX_QUANTITY}")
    return value
