"""Stage, validate and publish a single pair product."""

from __future__ import annotations

import os
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np

from .. import __version__
from .config import Project
from .estimator import CONVENTION
from .formation import form
from .inputs import Scene, file_stamp, group_pair, identity
from .io import atomic_json, digest, now, read_json
from .mosaic import ownership, write_mosaic, write_source_map
from .overlap import inspect_overlap
from .rasters import PlacedBurst, open_complex

METHOD = "fixed-burst-ownership-v1"
REQUIRED_LAYERS = ("reference_cslc.tif", "secondary_cslc.tif", "burst_source.tif", "seam_mask.tif",
                   "interferogram.tif", "wrapped_phase.tif")
LAYERS = (*REQUIRED_LAYERS, "coherence.tif", "overlap_phase_difference.tif")


def _cached(directory: Path, signature: str, window: int) -> dict | None:
    try:
        report = read_json(directory / "report.json", {})
        if not isinstance(report, dict) or report.get("signature") != signature:
            return None
        files = report.get("files", {})
        expected = set(REQUIRED_LAYERS)
        if window > 1:
            expected.add("coherence.tif")
        if report["overlap"]["raster"]:
            expected.add("overlap_phase_difference.tif")
        if (isinstance(files, dict) and set(files) == expected
                and all(file_stamp(directory / name) == stamp for name, stamp in files.items())):
            return report
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def _verify_sources(snapshots: dict[Scene, dict]) -> None:
    for scene, stamp in snapshots.items():
        if scene.stamp() != stamp:
            raise RuntimeError(f"Input changed during processing: {scene.path}. Repeat the run after the input is stable.")


def build(project: Project, scenes: list[Scene], source: dict, *, force: bool = False) -> tuple[Path, bool]:
    bursts, dates = group_pair(project, scenes)
    reference_day, secondary_day = project.dates
    processing, stitching = project.config["processing"], project.config["stitch"]
    snapshots, evidence = {}, []
    flattening = set()
    for day, slots in dates.items():
        orbit, platform = set(), set()
        for ident, scene in sorted(slots.items()):
            snapshots[scene] = scene.stamp()
            meta = identity(scene, project)
            if "absolute_orbit_number" in meta:
                orbit.add(int(meta["absolute_orbit_number"]))
            if "mission_id" in meta:
                platform.add(str(meta["mission_id"]).upper())
            if "topographic_flattening" in meta:
                flattening.add(str(meta["topographic_flattening"]).lower())
            evidence.append({"date": day, "burst_id": ident, "path": str(scene.path), "dataset": scene.subdataset,
                             "stamp": snapshots[scene], "identification": meta})
        if len(orbit) > 1 or len(platform) > 1:
            raise ValueError(f"{day}: selected bursts do not come from the same satellite pass")
    if len(flattening) > 1:
        raise ValueError("The selected CSLCs disagree on whether topographic flattening was applied")

    parameters = {"method": METHOD, "version": __version__, "selection": project.selection(),
                  "bursts": bursts, "source": source, "inputs": evidence,
                  "processing": processing, "stitch": stitching}
    signature = digest(parameters)
    parent = project.paths()["products"]
    target = parent / signature[:16]
    report = None if force else _cached(target, signature, processing["window"])
    if report is None:
        parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".interferogram-", dir=parent) as tmp:
            stage = Path(tmp) / "product"
            stage.mkdir()
            tags = {"reference_date": reference_day, "secondary_date": secondary_day,
                    "phase_convention": CONVENTION, "method": METHOD}
            with ExitStack() as readers:
                opened = {day: {ident: readers.enter_context(open_complex(scene.path, scene.subdataset))
                                for ident, scene in slots.items()} for day, slots in dates.items()}
                first_burst = next(iter(sorted(opened[reference_day])))
                anchor = opened[reference_day][first_burst].grid
                grid = anchor.crop(anchor.cover(project.config["aoi"]["bbox"]))
                placed = {}
                for day, sources in opened.items():
                    placed[day] = {}
                    for ident, raster in sources.items():
                        try:
                            offset = raster.grid.offset_on(grid)
                        except ValueError as exc:
                            raise ValueError(f"{day} {ident}: {exc}. Use bursts on the same COMPASS grid.") from exc
                        placed[day][ident] = PlacedBurst(raster, offset)
                reference, secondary = placed[reference_day], placed[secondary_day]
                owners = ownership(grid, bursts, reference, secondary)
                if not owners.any():
                    raise ValueError("The selected CSLC footprints do not intersect the AOI")
                write_source_map(stage / "burst_source.tif", grid, owners, bursts, tags)
                qa = inspect_overlap(stage / "overlap_phase_difference.tif", grid, bursts, reference, secondary,
                                     processing, stitching, tags)
                print(f"Burst seam: {qa['status']} ({qa['reason']})", flush=True)
                mosaic_counts = {
                    reference_day: write_mosaic(stage / "reference_cslc.tif", grid, owners, bursts,
                                                reference, reference_day, tags),
                    secondary_day: write_mosaic(stage / "secondary_cslc.tif", grid, owners, bursts,
                                                secondary, secondary_day, tags, qa.get("shifted_burst"),
                                                qa["secondary_rotation_rad"]),
                }
            # Interferometric multiplication reads the two completed complex mosaics.
            counts = form(stage, grid, owners, processing, qa["mask_seam_windows"], tags)
            _verify_sources(snapshots)
            files = {}
            for name in LAYERS:
                path = stage / name
                if path.is_file():
                    with path.open("r+b") as stream:
                        os.fsync(stream.fileno())
                    files[name] = file_stamp(path)
            report = {
                **parameters, **tags, "signature": signature, "completed": now(),
                "status": "ready" if counts["phase_pixels"] else "empty", "grid": grid.metadata(),
                "temporal_baseline_days": (date.fromisoformat(secondary_day) - date.fromisoformat(reference_day)).days,
                "ownership": {str(i): ident for i, ident in enumerate(bursts, 1)},
                "owned_pixels": {ident: int(np.count_nonzero(owners == i)) for i, ident in enumerate(bursts, 1)},
                "mosaic_valid_pixels": mosaic_counts,
                "missing_bursts": {day: sorted(set(bursts) - slots.keys()) for day, slots in dates.items()},
                "overlap": qa, "counts": counts, "files": files,
            }
            atomic_json(stage / "report.json", report)
            if target.exists():
                history = parent / "history"
                history.mkdir(exist_ok=True)
                target.rename(history / f"{target.name}_{uuid4().hex[:12]}")
            stage.rename(target)
    else:
        _verify_sources(snapshots)
        print("Reusing the completed interferogram", flush=True)

    path = target / "report.json"
    atomic_json(parent / "latest.json", {"report": path.relative_to(parent).as_posix(),
                                         "status": report["status"], "signature": signature})
    print(f"Report: {path}", flush=True)
    if report["status"] == "ready":
        print(f"Wrapped phase: {target / 'wrapped_phase.tif'}", flush=True)
    else:
        print("No pixels passed the common coverage and seam tests. See the report.", flush=True)
    return path, report["status"] == "ready"
