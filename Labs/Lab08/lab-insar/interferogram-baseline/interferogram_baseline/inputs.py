"""Group two Sentinel-1 passes and identify their existing complex samples."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

import h5py
import numpy as np

from .config import Project, burst_id, iso_day, pair_bursts

COMPASS = re.compile(r"(t\d{3}_\d{6}_iw[123])_(\d{4})(\d{2})(\d{2})\.h5", re.I)


def file_stamp(path: Path) -> dict:
    stat = path.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


@dataclass(frozen=True)
class Scene:
    burst: str
    date: str
    path: Path
    subdataset: str

    def stamp(self) -> dict:
        stamps = {"image": file_stamp(self.path)}
        if self.path.suffix.lower() in (".tif", ".tiff"):
            for suffix in (".msk", ".aux.xml"):
                sidecar = self.path.with_name(self.path.name + suffix)
                if sidecar.is_file():
                    stamps[suffix] = file_stamp(sidecar)
        return stamps


def compass_scene(path: Path, project: Project) -> Scene | None:
    match = COMPASS.fullmatch(path.name)
    if not match:
        return None
    ident, day = burst_id(match[1]), "-".join(match.groups()[1:])
    config = project.config["sentinel1"]
    if (day not in project.dates or not ident.startswith(f"{config['track']:03d}_") or
            not ident.endswith("_" + config["swath"]) or
            (config["burst_ids"] and ident not in config["burst_ids"])):
        return None
    return Scene(ident, day, path, f"/data/{config['polarization']}")


def discover_local(directory: Path, project: Project) -> list[Scene]:
    if not directory.is_dir():
        raise ValueError(f"Directory does not exist: {directory}")
    scenes = []
    for path in sorted(directory.rglob("*.h5")):
        if any(part in ("scratch", "history", "quarantine", "runconfigs")
               for part in path.relative_to(directory).parts[:-1]):
            continue
        if scene := compass_scene(path, project):
            scenes.append(scene)
    return scenes


def read_csv(path: Path, project: Project) -> list[Scene]:
    scenes = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not {"burst_id", "date", "path"} <= set(reader.fieldnames or ()):
            raise ValueError("Input CSV needs burst_id,date,path and optional subdataset columns")
        for row in reader:
            if not all((row.get(key) or "").strip() for key in ("burst_id", "date", "path")):
                raise ValueError(f"{path}:{reader.line_num}: burst_id, date, and path are required")
            day = iso_day(row["date"].strip(), f"{path}:{reader.line_num}")
            if day not in project.dates:
                continue
            ident = burst_id(row["burst_id"])
            image = (path.parent / Path(row["path"].strip()).expanduser()).resolve()
            subdataset = (row.get("subdataset") or "").strip()
            if not subdataset and image.suffix.lower() in (".h5", ".hdf5"):
                subdataset = f"/data/{project.config['sentinel1']['polarization']}"
            scenes.append(Scene(ident, day, image, subdataset))
    return scenes


def identity(scene: Scene, project: Project) -> dict:
    filename = COMPASS.fullmatch(scene.path.name)
    if filename and (burst_id(filename[1]), "-".join(filename.groups()[1:])) != (scene.burst, scene.date):
        raise ValueError(f"{scene.path.name} does not match the claimed burst and date")
    if scene.path.suffix.lower() not in (".h5", ".hdf5"):
        return {}
    sentinel = project.config["sentinel1"]
    if scene.subdataset.rsplit("/", 1)[-1].upper() != sentinel["polarization"]:
        raise ValueError(f"{scene.path.name}: subdataset does not match the selected polarization")
    fields = {name: "/identification/" + name for name in (
        "burst_id", "track_number", "mission_id", "absolute_orbit_number",
        "orbit_pass_direction", "zero_doppler_start_time",
    )}
    fields["topographic_flattening"] = "/metadata/processing_information/parameters/topographic_flattening_applied"
    metadata = {}
    with h5py.File(scene.path, "r") as container:
        for key, path in fields.items():
            if path in container:
                item = np.asarray(container[path][()]).item()
                metadata[key] = item.decode().strip() if isinstance(item, bytes) else item
    if "burst_id" in metadata and burst_id(metadata["burst_id"]) != scene.burst:
        raise ValueError(f"{scene.path.name}: HDF5 burst ID disagrees with the selected burst")
    if "track_number" in metadata and int(metadata["track_number"]) != sentinel["track"]:
        raise ValueError(f"{scene.path.name}: HDF5 track number disagrees with the selected track")
    if "orbit_pass_direction" in metadata and metadata["orbit_pass_direction"].upper() != sentinel["direction"]:
        raise ValueError(f"{scene.path.name}: HDF5 direction disagrees with the selected direction")
    if "zero_doppler_start_time" in metadata and metadata["zero_doppler_start_time"][:10] != scene.date:
        raise ValueError(f"{scene.path.name}: HDF5 acquisition date disagrees with the selected date")
    return metadata


def group_pair(project: Project, scenes: list[Scene]) -> tuple[list[str], dict[str, dict[str, Scene]]]:
    config = project.config["sentinel1"]
    by_day = {d: {} for d in project.dates}
    for scene in scenes:
        if not scene.burst.startswith(f"{config['track']:03d}_") or not scene.burst.endswith("_" + config["swath"]):
            raise ValueError(f"{scene.burst} falls outside the selected track or swath")
        if config["burst_ids"] and scene.burst not in config["burst_ids"]:
            continue
        slots = by_day[scene.date]
        if scene.burst in slots:
            raise ValueError(f"More than one file for {scene.burst} on {scene.date}. Choose one with --inputs.")
        slots[scene.burst] = scene
    bursts = pair_bursts(project, {day: set(slots) for day, slots in by_day.items()})
    unique_paths = {scene.path.resolve() for slots in by_day.values() for scene in slots.values()}
    if len(unique_paths) != sum(len(slots) for slots in by_day.values()):
        raise ValueError("A complex raster is listed more than once in the pair")
    return bursts, by_day
