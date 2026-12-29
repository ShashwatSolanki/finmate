"""Shared text helpers for specialist-agent prompts."""

from __future__ import annotations

import re


def answer_prose(text: str) -> str:
    """Remove protocol sections from both the live preview and budget answer."""
    return re.split(r"\{|^\s*(?:\[notes\]|\[tools[^\]]*\]|tools[ _]needed\s*[:=]|"
                    r"additional tools:|tool_name\s*=)", text, maxsplit=1, flags=re.I | re.M)[0].strip()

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
