"""Explicit pipeline states; unavailable data must never become a bet."""

from enum import StrEnum


class PipelineStatus(StrEnum):
    DATA_SOURCE_FAILURE = "DATA_SOURCE_FAILURE"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    NO_BET = "NO_BET"
    MODEL_FAILURE = "MODEL_FAILURE"
    PENDING_VALIDATION = "PENDING_VALIDATION"
    QUALIFIED_BET = "QUALIFIED_BET"


def default_status() -> PipelineStatus:
    """Safe default until evidence supports another state."""
    return PipelineStatus.NO_BET
