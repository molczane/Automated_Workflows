"""Native acquisition adapters for the PS/DS baseline's SAR import stages."""

from __future__ import annotations

import multiprocessing
import os
import re
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from xml.etree import ElementTree

import rasterio
from rasterio.windows import Window

from .catalog import selected_catalog
from .cmr import checked_download_search, reliable_burst_search
from .config import Project, iso_day
from .diagnostics import redact
from .inputs import Scene, compass_scene, file_stamp
from .io import atomic_json, digest, inventory, read_json
from .metadata import s1_row
from .rasters import open_complex

RUNCONFIG = re.compile(r"geo_runconfig_(\d{8})_(t\d{3}_\d{6}_iw[123])\.ya?ml", re.I)


def prepare(project: Project) -> Path:
    report, _ = selected_catalog(project)
    path = project.paths()["prepared"]
    atomic_json(path, {"fingerprint": project.source_fingerprint(),
                       "catalog_checksum": report["inventory_checksum"], "dates": project.dates})
    return path


def acquire(project: Project) -> tuple[list[Scene], dict]:
    report, features = selected_catalog(project)
    prepared = read_json(project.paths()["prepared"], {})
    if (prepared.get("fingerprint") != project.source_fingerprint() or
            prepared.get("catalog_checksum") != report["inventory_checksum"]):
        raise ValueError("Run prepare for the current selection and catalog")
    source = {"kind": "catalog", "catalog_checksum": report["inventory_checksum"]}
    return geocode(project, features), source


def _retry(operation, settings: dict, label: str):
    for attempt in range(1, settings["attempts"] + 1):
        try:
            return operation()
        except Exception as exc:
            message = f"{label} ({attempt}/{settings['attempts']}): {redact(str(exc))}"
            if attempt == settings["attempts"]:
                raise RuntimeError(message) from None
            print(message, flush=True)
            time.sleep(min(30, settings["retry_seconds"] * 2 ** (attempt - 1)))


def _archive(path: Path, work: Path) -> None:
    if path.exists():
        root = work / "history" / uuid4().hex
        root.mkdir(parents=True)
        path.rename(root / path.name)


def _validate_complex(path: Path, subdataset: str) -> None:
    with open_complex(path, subdataset) as raster:
        for row in range(0, raster.grid.height, 256):
            for col in range(0, raster.grid.width, 256):
                raster.read(Window(col, row, min(256, raster.grid.width - col),
                                   min(256, raster.grid.height - row)))
    with path.open("rb") as stream:
        os.fsync(stream.fileno())


def _valid_stamp(path: Path, record: dict, source: str) -> bool:
    return record.get("source") == source and path.is_file() and record.get("stamp") == file_stamp(path)


def _check_safe(path: Path) -> None:
    document = ElementTree.parse(path / "manifest.safe")
    measurements = sorted((path / "measurement").glob("*.tif*"))
    annotations = sorted((path / "annotation").glob("*.xml"))
    if not measurements or not annotations:
        raise ValueError(f"{path.name}: missing SAFE measurements or annotations")
    for node in document.iter():
        href = node.attrib.get("href")
        if href and not href.startswith(("https:", "http:")):
            reference = (path / href).resolve()
            if not reference.is_relative_to(path.resolve()) or not reference.is_file():
                raise ValueError(f"{path.name}: missing SAFE manifest reference {href}")
    for xml in path.rglob("*.xml"):
        ElementTree.parse(xml)
    from warnings import catch_warnings, filterwarnings

    with catch_warnings():
        filterwarnings("ignore", category=rasterio.errors.NotGeoreferencedWarning)
        for tif in measurements:
            with rasterio.open(tif) as reader:
                for _, block in reader.block_windows(1):
                    reader.read(1, window=block)


def _sentinel_download(project: Project, stack: dict, day: str, expected: set[str]) -> Path:
    from sweets.download import BurstSearch

    paths = project.paths()
    key = f"{day}_{digest(sorted(expected))[:12]}"
    directory = paths["raw"] / "windows" / key
    receipt = directory / "download.json"
    cached = read_json(receipt, {})
    names = cached.get("safes", [])
    if names and cached.get("stamps") == {n: digest(inventory(directory / n)) for n in names}:
        return directory
    # Keep the original tree if a failed resumption left an invalid download.
    # Move within raw storage even when work is on a different mount.
    _archive(directory, paths["raw"])
    directory.parent.mkdir(parents=True, exist_ok=True)
    search_report = paths["work"] / "downloads" / (key + ".json")

    def download():
        with TemporaryDirectory(prefix=".sentinel-", dir=directory.parent) as pending:
            stage = Path(pending) / "safes"
            search = BurstSearch.model_validate({
                "kind": "safe", "track": stack["track"], "flight_direction": stack["direction"],
                "swaths": stack["swaths"], "polarizations": stack["polarizations"], "all_anns": True,
                "bbox": project.config["aoi"]["bbox"], "out_dir": stage,
                "start": datetime.fromisoformat(day + "T00:00:00+00:00"),
                "end": datetime.fromisoformat(day + "T23:59:59.999999+00:00"),
            })
            with reliable_burst_search(), checked_download_search(search_report, expected):
                files = sorted({Path(path) for path in search.download()})
            if not files:
                raise RuntimeError("Sentinel-1 download produced no SAFEs")
            for path in files:
                if path.parent.resolve() != stage.resolve():
                    raise ValueError("Sentinel-1 download returned a SAFE outside its staging directory")
                _check_safe(path)
            atomic_json(stage / "download.json", {
                "safes": [p.name for p in files], "stamps": {p.name: digest(inventory(p)) for p in files},
            })
            stage.rename(directory)

    _retry(download, project.config["discovery"], f"Sentinel-1 download {day}")
    return directory


def _cslc_path(gslcs: Path, key: tuple[str, str]) -> Path:
    day, burst = key
    return gslcs / burst / day / f"{burst}_{day}.h5"


def geocode(project: Project, features: list[dict]) -> list[Scene]:
    stack = project.stack
    paths = project.paths()
    work = paths["work"]
    gslcs = work / "gslcs"
    expected = {}
    for feature in features:
        row = s1_row(feature)
        day = iso_day(str(row["start_time"])[:10], "Sentinel-1 acquisition")
        burst = "t" + row["full_burst_id"].lower()
        if not re.fullmatch(r"t\d{3}_\d{6}_iw[123]", burst):
            raise ValueError(f"{row['scene_name']}: catalog lacks a valid burst ID")
        key = day.replace("-", ""), burst
        if key in expected:
            raise ValueError(f"Multiple catalog sources for {burst} on {day}")
        granule = feature["properties"].get("fileID") or row["scene_name"]
        expected[key] = (granule, digest(feature))

    def pending(key):
        path = _cslc_path(gslcs, key)
        proof = read_json(path.with_suffix(".download.json"), {})
        return not _valid_stamp(path, proof, expected[key][1])

    if any(pending(key) for key in expected):
        try:
            from sweets._burst_db import get_burst_db
            from sweets._geocode_slcs import create_config_files, run_geocode
            from sweets._netrc import setup_nasa_netrc
            from sweets._orbit import download_orbits
            from sweets.dem import create_dem
        except ImportError as exc:
            raise RuntimeError("Sentinel-1 acquisition requires the working PS/DS environment with sweets and COMPASS") from exc

        setup_nasa_netrc()
        work.mkdir(parents=True, exist_ok=True)
        gslcs.mkdir(parents=True, exist_ok=True)
        logs = work / "logs"
        logs.mkdir(exist_ok=True)
        orbit_dir = project.root / "ancillary" / "orbits" / stack["name"]
        orbit_dir.mkdir(parents=True, exist_ok=True)
        west, south, east, north = project.config["aoi"]["bbox"]
        dem_bounds = (max(-180, west - 1), max(-90, south - 1), min(180, east + 1), min(90, north + 1))
        dem = work / "dem.tif"
        if not dem.is_file():
            temporary_dem = work / ".dem.part.tif"
            temporary_dem.unlink(missing_ok=True)
            create_dem(temporary_dem, dem_bounds)
            with rasterio.open(temporary_dem) as reader:
                if not reader.crs:
                    raise ValueError("Downloaded DEM lacks a CRS")
                for _, block in reader.block_windows(1):
                    reader.read(1, window=block)
            os.replace(temporary_dem, dem)
        burst_db = get_burst_db()
        y_posting, x_posting = project.config["processing"]["slc_posting"]
        resources = project.config["resources"]
        for date in project.dates:
            group = [k for k in expected if k[0] == date.replace("-", "")]
            todo = {k for k in group if pending(k)}
            if not todo:
                continue
            directory = _sentinel_download(project, stack, date, {expected[key][0] for key in group})
            download_orbits(directory, orbit_dir)
            _archive(gslcs / "runconfigs", work)
            configs = create_config_files(
                slc_dir=directory, burst_db_file=burst_db, dem_file=dem, orbit_dir=orbit_dir,
                bbox=project.config["aoi"]["bbox"], y_posting=y_posting, x_posting=x_posting,
                pol_type="co-pol", out_dir=gslcs, overwrite=False, using_zipped=False,
                gpu_enabled=resources["compass_gpu"],
            )
            selected = {}
            for path in configs:
                match = RUNCONFIG.fullmatch(path.name)
                if not match:
                    raise ValueError(f"Unrecognized COMPASS runconfig: {path.name}")
                key = match[1], match[2].lower()
                if key in todo:
                    if key in selected:
                        raise ValueError(f"Multiple COMPASS runconfigs for {key[1]} on {key[0]}")
                    selected[key] = path
            if missing := todo - selected.keys():
                raise RuntimeError(f"COMPASS did not produce runconfigs for {sorted(missing)}")
            for day, burst in selected:
                _archive(gslcs / burst / day, work)
                _archive(gslcs / "scratch" / burst / day, work)
            print(f"{stack['name']}: geocoding {len(selected)} Sentinel-1 burst(s) for {date}", flush=True)
            prior_threads = os.environ.get("OMP_NUM_THREADS")
            os.environ["OMP_NUM_THREADS"] = str(resources["threads_per_worker"])
            try:
                with ProcessPoolExecutor(max_workers=resources["n_workers"],
                                         mp_context=multiprocessing.get_context("spawn")) as pool:
                    futures = {pool.submit(run_geocode, cfg, log_dir=logs): key for key, cfg in selected.items()}
                    for job in as_completed(futures):
                        key = futures[job]
                        output = _cslc_path(gslcs, key)
                        if Path(job.result()).resolve() != output.resolve():
                            raise RuntimeError(f"Unexpected COMPASS output for {key}: {job.result()}")
                        _validate_complex(output, f"/data/{stack['polarizations'][0]}")
                        atomic_json(output.with_suffix(".download.json"),
                                    {"source": expected[key][1], "stamp": file_stamp(output)})
            finally:
                if prior_threads is None:
                    os.environ.pop("OMP_NUM_THREADS", None)
                else:
                    os.environ["OMP_NUM_THREADS"] = prior_threads
    scenes = []
    for key in sorted(expected):
        path = _cslc_path(gslcs, key)
        scene = compass_scene(path, project)
        if scene is None:
            raise RuntimeError(f"COMPASS product does not match the selected bursts and dates: {path}")
        scenes.append(scene)
    return scenes
