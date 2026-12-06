"""Recognize explicit requests for spatial effects without touching color parameters."""

from __future__ import annotations

import re

from app.post_fx import POST_FX_LIMITS

_TERMS = {
    "bloom": r"光学晕光|柔光|光晕|晕光|泛光|bloom",
    "cel_bands": r"(?:三渲二|卡通|赛璐珞)色阶|(?:三渲二|动漫|卡通|赛璐珞)(?!色阶|边缘描边|描边)",
    "cel_edge": r"边缘描边|描边|轮廓线|(?:三渲二|动漫|卡通|赛璐珞)(?!色阶|边缘描边|描边)",
    "aberration": r"镜头色散|色散|赛博朋克|故障感|aberration",
    "vignette": r"电影暗角|暗角|压四角|vignette",
}
_DEFAULTS = {"bloom": 0.5, "cel_bands": 60, "cel_edge": 45, "aberration": 40, "vignette": 45}
_CLAUSES = re.compile(r"[，,、。；;！!？?\n]|\s*[+＋]\s*(?=[^\d\s])")
_DISABLE = re.compile(r"关闭|取消|不要|不加|去掉|去除|禁用|归零")
_KEEP = re.compile(r"保留|保持|维持|不变")
_AMOUNT = re.compile(r"^\s*(?:强度|程度|调到|设为|拉到|加到|至|为|[:：=])?\s*([+-]?\d+(?:\.\d+)?)\s*(%|％)?")
_SMALL = re.compile(r"轻微|稍微|一点|少许|略微")
_MORE = re.compile(r"再|更|增强|加重|加一点")
_LESS = re.compile(r"减弱|减少|减轻|调低|降低|弱一点")
_TOON_STYLE = re.compile(r"(?:三渲二|卡通|赛璐珞)(?!色阶|边缘描边|描边)|动漫")
_OPTICAL_STYLE = re.compile(r"赛博朋克")


def requested_effects(intent: str, current: dict[str, float]) -> tuple[dict[str, float], set[str]]:
    """Return offline suggestions and keys explicitly forced to zero."""
    edits: dict[str, float] = {}
    disabled: set[str] = set()
    mentioned: set[str] = set()
    toon_style = False
    optical_style = False
    for clause in _CLAUSES.split(intent.lower()):
        if not _DISABLE.search(clause) and not _KEEP.search(clause):
            toon_style |= bool(_TOON_STYLE.search(clause))
            optical_style |= bool(_OPTICAL_STYLE.search(clause))
        for key, terms in _TERMS.items():
            matches = list(re.finditer(terms, clause))
            if not matches:
                continue
            mentioned.add(key)
            match = matches[-1]
            nearby = clause[max(0, match.start() - 8):match.end() + 10]
            if _DISABLE.search(nearby):
                edits[key] = 0.0
                disabled.add(key)
                continue
            disabled.discard(key)
            maximum = POST_FX_LIMITS[key]
            amount = _AMOUNT.match(clause[match.end():])
            if not amount and _KEEP.search(nearby):
                continue
            generic_edge = key == "cel_edge" and match.group() in ("三渲二", "动漫", "卡通", "赛璐珞")
            if amount and not generic_edge:
                value = float(amount[1])
                if key == "bloom" and (amount[2] or abs(value) > 1):
                    value /= 100.0
                if amount[1].startswith(("+", "-")) and not amount[2]:
                    value += edits.get(key, current[key])
            elif _LESS.search(nearby):
                value = edits.get(key, current[key]) - maximum * 0.15
            elif _MORE.search(nearby) or _SMALL.search(nearby):
                value = edits.get(key, current[key]) + maximum * 0.15
            else:
                value = _DEFAULTS[key]
            edits[key] = min(maximum, max(0.0, value))
    # 风格词只为尚未开启且未单独指定的配套效果提供默认值。
    toon_active = toon_style and any(edits.get(key, 0.0) > 0.0 for key in ("cel_bands", "cel_edge"))
    for enabled, key in ((toon_active, "bloom"), (optical_style, "vignette")):
        if enabled and key not in mentioned and current[key] == 0:
            edits[key] = 0.25 if key == "bloom" else _DEFAULTS[key]
    return edits, disabled
