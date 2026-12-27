"""Find an existing pre-Transformers 5 cache when no newer override is configured."""

import os
from pathlib import Path


def legacy_cache_dir(model: str) -> str | None:
    legacy = os.environ.get("TRANSFORMERS_CACHE")
    if legacy and not os.environ.get("HF_HUB_CACHE"):
        repo = Path(legacy) / ("models--" + model.replace("/", "--"))
        if (repo / "refs" / "main").is_file():
            return legacy
    return None
