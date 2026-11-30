"""ASF burst discovery for the two requested UTC dates."""

from __future__ import annotations

import csv
import io
import json
import time
from collections import Counter, defaultdict
from contextlib import nullcontext
from typing import Callable

from .cmr import METADATA_POLICY, reliable_burst_search, select_burst_sources
from .config import Project, burst_id, pair_bursts
from .diagnostics import redact
from .io import atomic_json, atomic_text, digest, read_json
from .metadata import s1_row


def _query(project: Project) -> dict:
    west, south, east, north = project.config["aoi"]["bbox"]
    bbox = f"POLYGON(({west} {south},{east} {south},{east} {north},{west} {north},{west} {south}))"
    stack = project.stack
    args = {"intersectsWith": bbox, "flightDirection": stack["direction"], "relativeOrbit": stack["track"],
            "dataset": "SLC-BURST", "polarization": stack["polarizations"], "beamMode": "IW"}
    if stack["burst_ids"]:
        args["fullBurstID"] = stack["burst_ids"]
    return args


def discover(project: Project, *, refresh: bool = False, search: Callable | None = None) -> dict:
    adapter = nullcontext
    if search is None:
        try:
            from asf_search import search
        except ImportError as exc:
            raise RuntimeError("Install the catalog extra or use the working PS/DS environment") from exc
        adapter = reliable_burst_search
    args = _query(project)
    directory = project.paths()["catalog"]
    query_hash = digest({"query": args, "policy": METADATA_POLICY})
    rows_by_date = {}
    settings = project.config["discovery"]
    stack = project.stack
    for day in project.dates:
        receipt = directory / "days" / query_hash[:16] / f"{day}.json"
        try:
            saved = read_json(receipt, {})
        except (ValueError, OSError):
            saved = {}
        if (not refresh and saved.get("query_hash") == query_hash and isinstance(saved.get("features"), list)
                and saved.get("checksum") == digest(saved["features"])):
            rows_by_date[day] = saved["features"]
            continue
        for attempt in range(1, settings["attempts"] + 1):
            print(f"ASF {day}, attempt {attempt}/{settings['attempts']}", flush=True)
            try:
                with adapter():
                    result = search(**args, start=day + "T00:00:00Z", end=day + "T23:59:59.999999Z")
                    result.raise_if_incomplete()
                    data = result.geojson()
                data = json.loads(data) if isinstance(data, str) else data
                features = data["features"]
                if not isinstance(features, list):
                    raise ValueError("ASF returned invalid GeoJSON")
                break
            except Exception as exc:
                if attempt == settings["attempts"]:
                    raise RuntimeError(f"ASF catalog incomplete for {day}: {redact(str(exc))}") from None
                time.sleep(min(30, settings["retry_seconds"] * 2 ** (attempt - 1)))
        rows_by_date[day] = features
        atomic_json(receipt, {"query_hash": query_hash, "features": features, "checksum": digest(features)})

    grouped = defaultdict(list)
    for day, features in rows_by_date.items():
        for feature in features:
            row = s1_row(feature)
            if (str(row["start_time"])[:10] != day or row["relative_orbit"] != stack["track"] or
                    row["flight_direction"] != stack["direction"] or row["subswath"] not in stack["swaths"] or
                    row["polarization"] not in stack["polarizations"]):
                continue
            identifier = burst_id(row["full_burst_id"])
            if not stack["burst_ids"] or identifier in stack["burst_ids"]:
                grouped[day].append(feature)
    ordered = []
    for day in project.dates:
        candidates = list({digest(f): f for f in grouped[day]}.values())
        if candidates and all("fileID" in f["properties"] and "orbit" in f["properties"] for f in candidates):
            candidates, _ = select_burst_sources(candidates)
        ordered.extend(sorted(candidates, key=lambda f: (s1_row(f)["start_time"], s1_row(f)["scene_name"])))
    rows = [s1_row(f) for f in ordered]
    columns = list(rows[0]) if rows else ["full_burst_id", "start_time", "scene_name"]
    with io.StringIO(newline="") as stream:
        writer = csv.DictWriter(stream, columns)
        writer.writeheader()
        writer.writerows(rows)
        atomic_text(directory / "inventory.csv", stream.getvalue())
    atomic_json(directory / "inventory.geojson", {"type": "FeatureCollection", "features": ordered})
    counts = Counter(str(row["start_time"])[:10] for row in rows)
    report = {"selection": digest(project.selection()), "inventory_checksum": digest(ordered),
              "policy": METADATA_POLICY, "dates": {day: counts[day] for day in project.dates},
              "products": len(rows)}
    atomic_json(directory / "latest.json", report)
    print(f"{len(rows)} catalog burst records. Inspect {directory / 'inventory.csv'}", flush=True)
    return report


def selected_catalog(project: Project) -> tuple[dict, list[dict]]:
    directory = project.paths()["catalog"]
    report = read_json(directory / "latest.json", {})
    if report.get("selection") != digest(project.selection()) or report.get("policy") != METADATA_POLICY:
        raise ValueError("Run catalog for the current dates and Sentinel-1 selection")
    features = read_json(directory / "inventory.geojson", {}).get("features")
    if not isinstance(features, list) or digest(features) != report.get("inventory_checksum"):
        raise ValueError("Catalog inventory changed or is incomplete. Repeat catalog.")
    available = {day: set() for day in project.dates}
    orbits = {day: set() for day in project.dates}
    for feature in features:
        row = s1_row(feature)
        ident, day = burst_id(row["full_burst_id"]), str(row["start_time"])[:10]
        if ident in available[day]:
            raise ValueError(f"Multiple catalog products for {ident} on {day}. Check inventory.csv.")
        available[day].add(ident)
        properties = feature["properties"]
        if properties.get("orbit") is not None and row["platform"]:
            orbits[day].add((row["platform"], properties["orbit"]))
    if any(len(values) > 1 for values in orbits.values()):
        raise ValueError("A requested UTC date contains more than one orbit or platform in the selected bursts")
    pair_bursts(project, available)
    return report, features
