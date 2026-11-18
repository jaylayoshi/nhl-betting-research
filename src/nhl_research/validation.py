"""Strict validation helpers for collected source snapshots."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any


class ValidationError(ValueError):
    """Raised when a source snapshot fails an integrity check."""


def parse_utc_timestamp(value: str) -> datetime:
    """Parse ISO-8601 and require timezone information."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValidationError("Timestamp must be valid ISO-8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValidationError("Timestamp must include a timezone.")
    return parsed.astimezone(timezone.utc)


def canonical_json(payload: Any) -> str:
    """Serialize JSON deterministically for reproducible hashing."""
    try:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Payload is not valid finite JSON data.") from exc


def payload_sha256(payload: Any) -> str:
    return sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def validate_snapshot_metadata(*, source: str, source_url: str,
                               retrieved_at: str, event_id: str | None,
                               payload: Any) -> dict[str, str | None]:
    """Validate provenance fields and return normalized metadata."""
    if not source or not source.strip():
        raise ValidationError("Source name is required.")
    if not source_url.startswith(("https://", "http://")):
        raise ValidationError("Source URL must be HTTP(S).")
    retrieved = parse_utc_timestamp(retrieved_at)
    return {
        "source": source.strip(),
        "source_url": source_url,
        "retrieved_at": retrieved.isoformat(),
        "event_id": event_id,
        "payload_sha256": payload_sha256(payload),
    }
