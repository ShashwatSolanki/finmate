"""Shared text helpers for specialist-agent prompts."""

from __future__ import annotations

_OBSERVATION_MARKERS = (
    "\n\n[Verified specialist observations]",
    "\n\nPrior verified specialist observations.",
    "\\n\\n[Verified specialist observations]",
    "\\n\\nPrior verified specialist observations.",
)


def strip_specialist_observations(message: str) -> str:
    """Return only the user's original request, excluding appended agent context.

    Auto mode normally appends observations with real newlines. Some integrations
    and fixtures pass prompt text with escaped ``\\n`` sequences instead, so both
    forms are recognized here to keep intent and amount parsing isolated from
    specialist metadata.
    """
    text = message or ""
    split_at = min(
        (index for marker in _OBSERVATION_MARKERS if (index := text.find(marker)) >= 0),
        default=-1,
    )
    if split_at >= 0:
        return text[:split_at].strip()
    return text.strip()
