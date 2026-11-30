"""Configuration and cache paths for one Sentinel-1 acquisition pair."""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from .io import atomic_text, digest

LOCK_DIR = ".interferogram"
SETTINGS = {
    "processing": {"slc_posting": [10, 5], "window": 5, "min_valid_fraction": 0.75},
    "stitch": {"mode": "mask", "min_overlap_coherence": 0.35, "min_overlap_pixels_per_half": 100,
               "min_overlap_resultant": 0.8, "max_heldout_residual_rad": 0.35},
    "resources": {"n_workers": 1, "threads_per_worker": 4, "compass_gpu": False},
    "discovery": {"attempts": 3, "retry_seconds": 3},
    "quality": {"minimum_free_gb": 5},
}
BURST = re.compile(r"(\d{3})_(\d{6})_(IW[123])")


def iso_day(value, label):
    try:
        day = date.fromisoformat(str(value))
        if str(value) == day.isoformat():
            return day.isoformat()
    except ValueError:
        pass
    raise ValueError(f"{label} needs a UTC date in YYYY-MM-DD form")


def burst_id(value: str) -> str:
    value = value.strip().upper().removeprefix("T").replace("-", "_")
    if not BURST.fullmatch(value):
        raise ValueError(f"Invalid burst ID {value!r}, expected for example 029_060443_IW3")
    return value


def check_bursts(values, track: int, swath: str) -> list[str]:
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValueError("sentinel1.burst_ids must be a list of full burst IDs")
    ids = sorted(burst_id(v) for v in values)
    if len(ids) != len(set(ids)) or len(ids) > 2:
        raise ValueError("Choose one burst or two distinct adjacent bursts from catalog/inventory.csv")
    prefix, suffix = f"{track:03d}_", "_" + swath
    if any(not (ident.startswith(prefix) and ident.endswith(suffix)) for ident in ids):
        raise ValueError(f"Burst IDs must match relative orbit {track} and swath {swath}")
    if len(ids) == 2 and int(ids[1][4:10]) - int(ids[0][4:10]) != 1:
        raise ValueError("Choose two consecutive burst IDs in the same subswath")
    return ids


def pair_bursts(project: Project, available: dict[str, set[str]]) -> list[str]:
    settings = project.config["sentinel1"]
    seen = set().union(*available.values())
    chosen = settings["burst_ids"] or check_bursts(sorted(seen), settings["track"], settings["swath"])
    if missing := set(chosen) - seen:
        raise ValueError(f"Selected burst(s) missing on both dates: {', '.join(sorted(missing))}")
    reference, secondary = project.dates
    for day in project.dates:
        if not set(chosen) & available[day]:
            raise ValueError(f"No selected burst on {day}")
    if not (set(chosen) & available[reference] & available[secondary]):
        raise ValueError("The two dates have no selected burst in common")
    return chosen


def _mapping(value, keys, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    if unknown := set(value) - set(keys):
        raise ValueError(f"Unknown {label} setting(s): {', '.join(sorted(map(str, unknown)))}")
    return value


def _int(value, label, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _number(value, label, minimum, maximum=math.inf):
    if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be finite and between {minimum} and {maximum}")


def validate(raw) -> dict:
    fields = ("schema_version", "project", "aoi", "pair", "sentinel1", *SETTINGS)
    config = copy.deepcopy(_mapping(raw, fields, "project"))
    if type(config.get("schema_version")) is not int or config["schema_version"] != 1:
        raise ValueError("schema_version must be 1")
    project = _mapping(config.get("project", {}), ("name", "description", "notes", "event_date"), "project")
    if not isinstance(project.get("name"), str) or not project["name"].strip():
        raise ValueError("project.name is required")
    bbox = _mapping(config.get("aoi"), ("bbox",), "aoi").get("bbox")
    if (not isinstance(bbox, list) or len(bbox) != 4 or
            any(type(v) not in (int, float) or not math.isfinite(v) for v in bbox)):
        raise ValueError("aoi.bbox needs four coordinates [west, south, east, north]")
    w, s, e, n = bbox
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("aoi.bbox must be ordered WGS84 bounds that do not cross the antimeridian")
    pair = _mapping(config.get("pair"), ("reference", "secondary"), "pair")
    for name in ("reference", "secondary"):
        pair[name] = iso_day(pair.get(name), "pair." + name)
    if pair["reference"] >= pair["secondary"]:
        raise ValueError("The reference date must precede the secondary date")

    sentinel = _mapping(config.get("sentinel1"), ("track", "direction", "swath", "polarization", "burst_ids"), "sentinel1")
    track = _int(sentinel.get("track"), "sentinel1.track")
    if track > 175:
        raise ValueError("Sentinel-1 relative orbit must be 1..175")
    if sentinel.get("direction") not in ("ASCENDING", "DESCENDING"):
        raise ValueError("sentinel1.direction must be ASCENDING or DESCENDING")
    swath = sentinel.get("swath")
    if swath not in ("IW1", "IW2", "IW3"):
        raise ValueError("Choose one Sentinel-1 swath (IW1, IW2 or IW3)")
    if sentinel.setdefault("polarization", "VV") not in ("VV", "HH"):
        raise ValueError("Choose VV or HH polarization")
    sentinel["burst_ids"] = check_bursts(sentinel.get("burst_ids", []), track, swath)

    for section, defaults in SETTINGS.items():
        config[section] = {**defaults, **_mapping(config.get(section, {}), defaults, section)}
    processing, stitching = config["processing"], config["stitch"]
    posting = processing["slc_posting"]
    if not isinstance(posting, list) or len(posting) != 2:
        raise ValueError("processing.slc_posting needs two positive integers [y, x]")
    for value in posting:
        _int(value, "processing.slc_posting")
    if _int(processing["window"], "processing.window") % 2 != 1:
        raise ValueError("processing.window needs an odd pixel width")
    _number(processing["min_valid_fraction"], "processing.min_valid_fraction", 0, 1)
    if processing["min_valid_fraction"] == 0:
        raise ValueError("processing.min_valid_fraction must be positive")
    if stitching["mode"] not in ("mask", "align"):
        raise ValueError("stitch.mode must be mask or align")
    _number(stitching["min_overlap_coherence"], "stitch.min_overlap_coherence", 0, 1)
    _number(stitching["min_overlap_resultant"], "stitch.min_overlap_resultant", 0, 1)
    _number(stitching["max_heldout_residual_rad"], "stitch.max_heldout_residual_rad", 0, math.pi)
    _int(stitching["min_overlap_pixels_per_half"], "stitch.min_overlap_pixels_per_half")
    for name in ("n_workers", "threads_per_worker"):
        _int(config["resources"][name], "resources." + name)
    if type(config["resources"]["compass_gpu"]) is not bool:
        raise ValueError("resources.compass_gpu must be true or false")
    _int(config["discovery"]["attempts"], "discovery.attempts")
    _number(config["discovery"]["retry_seconds"], "discovery.retry_seconds", 0)
    _number(config["quality"]["minimum_free_gb"], "quality.minimum_free_gb", 0)
    return config


@dataclass
class Project:
    root: Path
    config: dict

    @classmethod
    def load(cls, root: Path) -> Project:
        path = root / "project.yaml"
        if not path.is_file():
            raise ValueError(f"Missing {path}. Run init first.")
        return cls(root, validate(yaml.safe_load(path.read_text(encoding="utf-8"))))

    @property
    def dates(self) -> tuple[str, str]:
        pair = self.config["pair"]
        return pair["reference"], pair["secondary"]

    @property
    def stack(self) -> dict:
        s1 = self.config["sentinel1"]
        return {"name": "sentinel1", "track": s1["track"], "direction": s1["direction"],
                "swaths": [s1["swath"]], "polarizations": [s1["polarization"]], "burst_ids": s1["burst_ids"]}

    def selection(self) -> dict:
        return {"bbox": self.config["aoi"]["bbox"], "stack": self.stack, "dates": self.dates}

    def paths(self) -> dict[str, Path]:
        stack = self.stack
        geometry = {key: value for key, value in stack.items() if key != "burst_ids"}
        data = {"aoi": self.config["aoi"], "geometry": geometry}
        raw_id = digest(data)[:16]
        work_id = digest({**data, "slc_posting": self.config["processing"]["slc_posting"]})[:16]
        return {"raw": self.root / "raw" / raw_id, "work": self.root / "work" / work_id,
                "catalog": self.root / "catalog", "prepared": self.root / "catalog" / "prepared.json",
                "lock": self.root / LOCK_DIR / "project.lock",
                "products": self.root / "products" / "_".join(self.dates)}

    def source_fingerprint(self) -> str:
        return digest({"selection": self.selection(), "slc_posting": self.config["processing"]["slc_posting"],
                       "resources": self.config["resources"]})


def save_project(root: Path, document: dict) -> Path:
    path = root / "project.yaml"
    atomic_text(path, yaml.safe_dump(validate(document), sort_keys=False))
    return path


def from_psds(raw, stack_name, swath, requested_ids) -> dict:
    if not isinstance(raw, dict) or not isinstance(raw.get("stacks"), list):
        raise ValueError("Expected a PS/DS project.yaml with a stacks list")
    options = [s for s in raw["stacks"] if s.get("sensor") == "sentinel1" and
               (s["name"] == stack_name if stack_name else s.get("enabled", True))]
    if len(options) != 1:
        raise ValueError("Select a Sentinel-1 stack from the PS/DS project with --stack")
    selected = options[0]
    available = selected.get("swaths", ["IW1", "IW2", "IW3"])
    if swath is None:
        from_ids = {burst_id(v).rsplit("_", 1)[1] for v in requested_ids or selected.get("burst_ids", [])}
        candidates = sorted(from_ids or set(available))
        if len(candidates) != 1:
            raise ValueError("Choose the subswath with --swath or specify both IDs with --burst-id")
        swath = candidates[0]
    ids = (requested_ids if requested_ids else
           [v for v in selected.get("burst_ids", []) if burst_id(v).endswith("_" + swath)])
    # A broad stack often specifies several bursts. Catalog can find the subset inside the new AOI.
    if not requested_ids and len(ids) > 2:
        ids = []
    entry = {"track": selected.get("track"), "direction": selected["direction"], "swath": swath,
             "polarization": selected.get("polarizations", ["VV"])[0], "burst_ids": ids}
    document = {"schema_version": 1, "project": raw["project"], "aoi": raw["aoi"], "sentinel1": entry}
    for section in ("resources", "discovery", "quality", "processing"):
        document[section] = {key: value for key, value in raw.get(section, {}).items() if key in SETTINGS[section]}
    return document
