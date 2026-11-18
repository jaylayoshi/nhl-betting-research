"""Conservative HTTPS JSON collector; source schemas remain explicit."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import requests


class SourceFetchError(RuntimeError):
    """Raised when an external source cannot be retrieved safely."""


def fetch_json(url: str, *, timeout_seconds: float = 15.0,
               session: requests.Session | None = None
               ) -> tuple[dict[str, Any] | list[Any], str]:
    """Fetch JSON and return payload plus UTC retrieval timestamp.

    Does not guess endpoint schemas, retry forever, or convert missing data
    into zero. Callers must validate source-specific response structure.
    """
    if not url.startswith("https://"):
        raise SourceFetchError("Only HTTPS source URLs are accepted.")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive.")
    client = session or requests.Session()
    try:
        response = client.get(
            url, timeout=timeout_seconds,
            headers={"User-Agent": "nhl-betting-research/0.1 (+research)"})
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise SourceFetchError(f"Source request failed: {exc}") from exc
    if not isinstance(payload, (dict, list)):
        raise SourceFetchError("Expected a JSON object or array.")
    return payload, datetime.now(timezone.utc).isoformat()
