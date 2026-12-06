"""Post-processing values shared by the API, AI providers and native client."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

POST_FX_LIMITS = {
    "bloom": 1.0,
    "cel_bands": 100.0,
    "cel_edge": 100.0,
    "aberration": 100.0,
    "vignette": 100.0,
}


def normalize_post_fx(
    values: Any, current: Mapping[str, float] | None = None, *, strict: bool = True,
) -> dict[str, float]:
    """Fill missing keys from current state and clamp finite numeric values."""
    result = {key: (current or {}).get(key, 0.0) for key in POST_FX_LIMITS}
    if values is None:
        return result
    if not isinstance(values, Mapping):
        if strict:
            raise ValueError("post_fx 必须是对象")
        return result
    for key, limit in POST_FX_LIMITS.items():
        if key not in values:
            continue
        value = values[key]
        if type(value) not in (int, float) or (isinstance(value, float) and not math.isfinite(value)):
            if strict:
                raise ValueError(f"post_fx.{key} 必须是有限数字")
            continue
        result[key] = float(min(limit, max(0.0, value)))
    return result
