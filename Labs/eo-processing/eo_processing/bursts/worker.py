"""Run the ASF burst backend in the configured Python environment."""
import argparse
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
from time import monotonic

import numpy as np
import rasterio

from .. import __version__
from ..common import file_hash
from .catalog import discover, selected_catalog
from .config import Project, validate
from .inputs import Scene, file_stamp
from .io import atomic_json
from .native import _cslc_path, geocode
from .product import build


def environment(live=False):
    # Probe the runtime before freezing a request, including binary imports.
    from dolphin.unwrap import unwrap_snaphu_py

    if not callable(unwrap_snaphu_py):
        raise ImportError("Dolphin does not provide unwrap_snaphu_py")
    if live:
        import asf_search
        import isce3
        from sweets._geocode_slcs import create_config_files, run_geocode

        if not (asf_search and isce3 and callable(create_config_files) and callable(run_geocode)):
            raise ImportError("ASF Search, ISCE3 and the compatible sweets geocoder are required")
    versions = {"eo-processing": __version__}
    for name in ("dolphin", "snaphu", "sweets", "asf-search", "burst2safe", "s1reader", "compass",
                 "isce3", "rasterio", "numpy", "scipy", "h5py", "GDAL"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
    folder = Path(__file__).parent
    versions["worker_code_sha256"] = {p.name: file_hash(p) for p in sorted(folder.glob("*.py"))}
    return versions


def run(spec_path, output, cache):
    from dolphin.unwrap import unwrap_snaphu_py

    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    settings = spec["parameters"]
    rows = spec["inventory"]
    geometry = spec["sentinel1"]
    conf = {
        "schema_version": 1,
        "project": {"name": "Sentinel-1 pair"},
        "aoi": {"bbox": spec["aoi_bbox"]},
        "pair": spec["pair"],
        "sentinel1": geometry,
        "processing": {"window": settings["window"], "min_valid_fraction": settings["minimum_window_fraction"],
                       "slc_posting": settings["posting_m"]},
        "resources": {"n_workers": settings["workers"], "threads_per_worker": settings["threads"]},
        "stitch": {"mode": "mask"},
    }
    project = Project(cache, validate(conf))
    stages = []

    def note(stage, start, state="ran", **details):
        stages.append({"stage": stage, "state": state, "seconds": round(monotonic() - start, 3), **details})
        atomic_json(output / "burst_stages.json", stages)

    start = monotonic()
    local = spec["local_inputs"]
    if local:
        subdataset = f"/data/{geometry['polarization']}"
        scenes = [Scene(row["burst_id"], row["date"], Path(row["path"]), subdataset) for row in local]
        note("geocoded_inputs", start, "supplied")
        source = {"kind": "supplied COMPASS checkpoint"}
    else:
        discover(project)
        report, features = selected_catalog(project)
        sources = {f["properties"]["fileID"] for f in features}
        pinned = {row["granule"] for row in rows}
        if sources != pinned:
            raise ValueError(f"ASF inventory differs from the pinned parent products. Missing {sorted(pinned - sources)}. "
                             f"Unexpected {sorted(sources - pinned)}.")
        note("catalog", start)
        start = monotonic()
        gslcs = project.paths()["work"] / "gslcs"
        paths = [_cslc_path(gslcs, (row["date"].replace("-", ""), "t" + row["burst_id"].lower())) for row in rows]
        before = {p: file_stamp(p) for p in paths if p.is_file()}
        scenes = geocode(project, features)
        reused = [s.path.name for s in scenes if s.path in before and file_stamp(s.path) == before[s.path]]
        produced = [s.path.name for s in scenes if s.path.name not in reused]
        note("download_and_geocode", start, "reused" if not produced else "partial reuse" if reused else "ran",
             reused=reused, produced=produced)
        source = {"kind": "ASF burst extraction and COMPASS", "catalog_checksum": report["inventory_checksum"]}
    if {(s.date, s.burst) for s in scenes} != {(r["date"], r["burst_id"]) for r in rows}:
        raise ValueError("The observations do not cover every selected date and burst")

    start = monotonic()
    result, ready = build(project, scenes, source)
    if not ready:
        raise RuntimeError("No interferometric pixels passed coverage and seam checks")
    report = json.loads(result.read_text(encoding="utf-8"))
    flattening = {str(r["identification"].get("topographic_flattening", "")).casefold()
                  for r in report["inputs"]}
    if any(value in ("false", "0", "no") for value in flattening):
        raise ValueError("COMPASS inputs must have topographic flattening enabled")
    note("interferogram", start)

    start = monotonic()
    folder = result.parent
    mask = output / "unwrap_mask.tif"
    with rasterio.open(folder / "coherence.tif") as src, rasterio.open(folder / "wrapped_phase.tif") as phase:
        profile = src.profile
        valid = np.isfinite(src.read(1, masked=True).filled(np.nan))
        valid &= np.isfinite(phase.read(1, masked=True).filled(np.nan))
        profile.update(dtype="uint8", nodata=None)
        with rasterio.open(mask, "w", **profile) as dst:
            dst.write(valid.astype("uint8"), 1)
    unwrapped, components = unwrap_snaphu_py(
        folder / "interferogram.tif", folder / "coherence.tif", output / "unwrapped_phase.tif",
        nlooks=settings["effective_looks"], mask_file=mask, init_method="mcf", cost="defo",
        zero_where_masked=True, unw_nodata=np.nan, ccl_nodata=0,
    )
    note("dolphin_unwrap", start)
    atomic_json(output / "burst_result.json", {
        "products": {**{role: str(folder / (role + ".tif"))
                         for role in ("wrapped_phase", "coherence", "seam_mask")},
                     "unwrapped_phase": str(unwrapped), "connected_components": str(components)},
        "acquisition_checkpoint": str(project.paths()["work"] / "gslcs") if not local else None,
        "sources": [{"path": str(s.path), "subdataset": s.subdataset, "burst_id": s.burst, "date": s.date}
                    for s in scenes],
        "pair_report": str(result), "stages": stages, "environment": environment(live=not local),
        "flattening_metadata": sorted(flattening),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--versions", action="store_true")
    parser.add_argument("--live", action="store_true", help="Check the download and geocoding dependencies")
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    if args.versions:
        print(json.dumps(environment(live=args.live)))
    elif args.spec and args.output and args.cache:
        run(args.spec, args.output, args.cache)
    else:
        parser.error("Provide --versions or all of --spec, --output and --cache")


if __name__ == "__main__":
    main()
