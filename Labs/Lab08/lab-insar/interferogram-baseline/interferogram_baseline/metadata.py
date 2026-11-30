"""ASF metadata normalization retained from the Nepal pipeline (revision 20260908d)."""

from __future__ import annotations

import re
from typing import Any, Mapping


def _properties(product: Any) -> Mapping[str, Any]:
    props = getattr(product, "properties", None)
    if isinstance(props, Mapping):
        return props
    if isinstance(product, Mapping):
        candidate = product.get("properties", product)
        if isinstance(candidate, Mapping):
            return candidate
    return {}


def _first(props: Mapping[str, Any], *names: str, default: Any = "") -> Any:
    for name in names:
        value = props.get(name)
        if value is not None and value != "":
            return value
    return default


def _scene_name(props: Mapping[str, Any]) -> str:
    return str(_first(props, "sceneName", "fileID", "granuleName", "name"))


def _first_url(product: Any, props: Mapping[str, Any]) -> str:
    try:
        urls = product.get_urls()
        if urls:
            return str(urls[0])
    except (AttributeError, TypeError):
        pass
    value = _first(props, "url", "downloadUrl", "browse", default="")
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value)


def _as_int(value: Any) -> int | str:
    try:
        return int(value)
    except (TypeError, ValueError):
        return ""


def _subswath_from_id(full_burst_id: str) -> str:
    match = re.search(r"_(IW[123])$", full_burst_id, re.IGNORECASE)
    return match.group(1).upper() if match else ""


def s1_row(product: Any) -> dict[str, Any]:
    props = _properties(product)
    burst_props = props.get("burst", {})
    if not isinstance(burst_props, Mapping):
        burst_props = {}
    burst_id = str(
        _first(
            props,
            "fullBurstID",
            "fullBurstId",
            "full_burst_id",
            default=_first(burst_props, "fullBurstID", "fullBurstId", "full_burst_id"),
        )
    )
    return {
        "scene_name": _scene_name(props),
        "start_time": _first(props, "startTime", "start_time"),
        "stop_time": _first(props, "stopTime", "stop_time"),
        "platform": _first(props, "platform", "platformName"),
        "relative_orbit": _as_int(_first(props, "pathNumber", "relativeOrbit", "relative_orbit")),
        "flight_direction": str(_first(props, "flightDirection", "flight_direction")).upper(),
        "full_burst_id": burst_id,
        "subswath": _subswath_from_id(burst_id) or str(_first(props, "beamSwath", "subswath")).upper(),
        "polarization": _first(props, "polarization", "polarizationName"),
        "size_bytes": _as_int(_first(props, "bytes", "size", "fileSize")),
        "url": _first_url(product, props),
    }
