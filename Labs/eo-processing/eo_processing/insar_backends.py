"""SNAP and ASF burst stages for a Sentinel-1 acquisition pair."""
from datetime import date
import os
from pathlib import Path
import re
import subprocess
from tempfile import mkdtemp
from time import monotonic, sleep

import numpy as np
import rasterio

from .common import digest, file_hash, read_json, write_json
from .runner import event


GRAPHS = Path(__file__).parent / "insar_graphs"
BURST_WORKER = "eo_processing.bursts.worker"
WAVELENGTH_M = 299792458 / 5.405e9
SENSITIVE_QUERY = re.compile(r"(https?://[^\s?'\"<>]+)\?[^\s'\"<>]+")


def call(arguments, log, cwd=None):
    with subprocess.Popen([str(item) for item in arguments], cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace") as process:
        try:
            with Path(log).open("a", encoding="utf-8") as stream:
                stream.write("\n" + subprocess.list2cmdline([str(item) for item in arguments]) + "\n")
                stream.flush()
                for line in process.stdout:
                    stream.write(SENSITIVE_QUERY.sub(r"\1?[redacted]", line))
                    stream.flush()
            if process.wait():
                raise RuntimeError(f"{Path(arguments[0]).name} exited with code {process.returncode}. See {log}")
        except BaseException:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            raise


def artifact_stamp(path):
    path = Path(path)
    return {"size_bytes": path.stat().st_size, "sha256": file_hash(path)}


def tree_stamps(directory):
    return {p.relative_to(directory).as_posix(): artifact_stamp(p)
            for p in sorted(directory.rglob("*")) if p.is_file() and p.name != "checkpoint.json"}


def replace_with_retry(source, destination):
    # Windows can briefly deny a move while a scanner or indexer has a handle open.
    for delay in (0.1, 0.25, 0.5, 1.0, 2.0, 4.0, None):
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            sleep(delay)


def snap_checkpoint(parent, key, expected, execute):
    """Keep SNAP files where GPT wrote them and publish a checksum marker last."""
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent / digest(key)[:24]
    for candidate in (dest, *sorted(parent.glob(f"{dest.name}-*"))):
        try:
            checksums = read_json(candidate / "checkpoint.json")
            if all((candidate / file).is_file() for file in expected) and checksums == tree_stamps(candidate):
                return candidate, "reused"
        except (OSError, ValueError):
            continue
    try:
        dest.mkdir()
    except FileExistsError:
        # Retain incomplete and damaged directories for inspection.
        dest = Path(mkdtemp(dir=parent, prefix=f"{dest.name}-"))
    execute(dest)
    if missing := [file for file in expected if not (dest / file).is_file()]:
        raise RuntimeError(f"{parent.name} did not create {missing}")
    marker = parent / f".{dest.name}.checkpoint.partial"
    write_json(marker, tree_stamps(dest))
    replace_with_retry(marker, dest / "checkpoint.json")
    return dest, "ran"


def band_names(path):
    from xml.etree import ElementTree
    names = [node.text for node in ElementTree.parse(path).iter() if node.tag.split("}")[-1] == "BAND_NAME"]
    return list(dict.fromkeys(names))


def named_band(path, prefix):
    candidates = [name for name in band_names(path) if name and name.lower().startswith(prefix.lower())]
    if len(candidates) != 1:
        raise RuntimeError(f"Expected one {prefix} band in {path.name}. Found {candidates}")
    return candidates[0]


def snap(spec, inputs, output, cache, log):
    settings = spec["parameters"]
    stages = []

    def gpt(graph, log_path, **parameters):
        call([settings["gpt"], GRAPHS / (graph + ".xml"), "-e", "-q", settings["threads"],
              *(f"-P{key}={value}" for key, value in parameters.items())], log_path)

    def checkpoint(name, key, expected, execute, **details):
        started = monotonic()
        dest, state = snap_checkpoint(cache / name, key, expected, execute)
        stage = {"stage": name, "state": state, "seconds": round(monotonic() - started, 3), **details}
        stages.append(stage)
        event(log, **stage)
        return dest

    env = spec["backend_environment"]
    graph_id = spec["processor"]["graphs"]
    geometry = spec["sentinel1"]
    polarization = geometry["polarization"]
    split = {}
    for role in ("reference", "secondary"):
        indices = [row["snap_index"] for row in spec["inventory"] if row["date"] == spec["pair"][role]]
        selection = {"swath": geometry["swath"], "pol": polarization, "first": min(indices), "last": max(indices)}
        key = [env["gpt"], graph_id["split.xml"], spec["inputs"][role]["sha256"], selection]
        split[role] = checkpoint("split_orbit", key, ["split.dim"],
                                 lambda d: gpt("split", log, input=inputs[role], output=d / "split.dim", **selection),
                                 acquisition=spec["pair"][role]) / "split.dim"
    wrapped_graph = "wrapped_single" if len(geometry["burst_ids"]) == 1 else "wrapped"
    wrapped_key = [env["gpt"], graph_id[wrapped_graph + ".xml"], [str(p.parent) for p in split.values()],
                   settings["dem"], settings["coh_range"], settings["coh_azimuth"]]
    wrapped = checkpoint(
        "wrapped", wrapped_key, ["wrapped.dim"], lambda d: gpt(
            wrapped_graph, log, **split, dem=settings["dem"], cohAz=settings["coh_azimuth"],
            cohRg=settings["coh_range"], pol=polarization, output=d / "wrapped.dim",
        ),
    ) / "wrapped.dim"
    region = ",".join(map(str, settings["subset"]))
    filter_graph = "filter_explicit_alpha" if env["gpt"]["adaptive_goldstein"] else "filter"
    fkey = [wrapped_key, graph_id[filter_graph + ".xml"], graph_id["clip.xml"], region, settings["goldstein_alpha"]]

    def filter_clip(d):
        gpt(filter_graph, log, input=wrapped, region=region, alpha=settings["goldstein_alpha"],
            output=d / "filtered.dim")
        gpt("clip", log, input=wrapped, region=region, output=d / "raw_subset.dim")

    filtered = checkpoint("filter_subset", fkey, ["filtered.dim", "raw_subset.dim"], filter_clip)
    phase = filtered / "filtered.dim"
    tile_keys = ("snaphu_tile_rows", "snaphu_tile_cols", "snaphu_overlap", "threads")
    ukey = [fkey, env["snaphu"], graph_id["snaphu_export.xml"], *(settings[k] for k in tile_keys)]

    def unwrap(d):
        gpt("snaphu_export", log, input=phase, folder=d, tileRows=settings["snaphu_tile_rows"],
            tileCols=settings["snaphu_tile_cols"], overlap=settings["snaphu_overlap"], threads=settings["threads"])
        options = list(d.rglob("snaphu.conf"))
        if len(options) != 1:
            raise RuntimeError(f"Expected one snaphu.conf. Found {len(options)}")
        conf = options[0]
        text = conf.read_text(encoding="utf-8")
        width = settings["subset"][2]
        infile = re.search(r"(?mi)^\s*INFILE\s+(\S+)", text)
        choices = [p.name for p in conf.parent.glob("Phase*.img")]
        if not infile and len(choices) != 1:
            raise RuntimeError("SNAPHU export did not identify a single wrapped phase file")
        phase_file = infile[1] if infile else choices[0]
        label = "ComponentLabels"
        call([settings["snaphu"], "-f", conf.name, "-g", label + ".img", phase_file, width],
             log, cwd=conf.parent)
        hdrs = list(conf.parent.glob("Unw*.hdr"))
        if len(hdrs) != 1 or not hdrs[0].with_suffix(".img").is_file():
            raise RuntimeError("Could not find a single SNAPHU output raster and header")
        with rasterio.open(hdrs[0].with_suffix(".img")) as src:
            if (src.width, src.height) != tuple(settings["subset"][2:]):
                raise ValueError("SNAPHU output has unexpected dimensions")
        image = conf.parent / (label + ".img")
        samples = settings["subset"][2] * settings["subset"][3]
        types = {samples: "1", samples * 4: "13"}
        if not image.is_file() or image.stat().st_size not in types:
            raise ValueError("SNAPHU connected component raster has unexpected size")
        image_type = types[image.stat().st_size]
        # SNAPHU writes raw component labels. Supply an ENVI header for SNAP.
        header = "\n".join(("ENVI", f"samples = {width}", f"lines = {settings['subset'][3]}", "bands = 1",
                            "header offset = 0", "file type = ENVI Standard", f"data type = {image_type}",
                            "interleave = bsq", "byte order = 0", f"band names = {{{label}}}", ""))
        image.with_suffix(".hdr").write_text(header, encoding="utf-8")
        # Include components as a second ENVI band for the two product importer.
        write_envi_merge(hdrs[0].with_suffix(".img"), image, conf.parent / "import_envi.img")
        write_json(d / "location.json", {"header": (conf.parent / "import_envi.hdr").relative_to(d).as_posix()})

    unwrapped = checkpoint("snaphu", ukey, ["location.json"], unwrap)
    header = unwrapped / read_json(unwrapped / "location.json")["header"]
    imported = output / "imported.dim"
    started = monotonic()
    gpt("snaphu_import", log, wrapped=phase, unwrapped=header, output=imported)
    sources = {
        "wrapped_phase": (imported, named_band(imported, "Phase_ifg")),
        "unwrapped_phase": (imported, named_band(imported, "Unw_Phase")),
        "coherence": (imported, named_band(imported, "coh")),
        "connected_components": (imported, named_band(imported, "ComponentLabels")),
        "unfiltered_phase": (filtered / "raw_subset.dim", named_band(filtered / "raw_subset.dim", "Phase_ifg")),
    }
    maps = {}
    for role, (source, band) in sources.items():
        path = output / (role + ".tif")
        gpt("terrain", log, input=source, bands=band, dem=settings["dem"], spacing=settings["pixel_spacing_m"],
            output=path)
        maps[role] = str(path)
    stages.append({"stage": "import_and_terrain_correction", "state": "ran",
                   "seconds": round(monotonic() - started, 3)})
    return {"products": maps, "stages": stages, "sources": []}


def write_envi_merge(phase, components, target):
    with rasterio.open(phase) as unw, rasterio.open(components) as labels:
        profile = {"driver": "ENVI", "height": unw.height, "width": unw.width, "count": 2, "dtype": "float32"}
        with rasterio.open(target, "w", **profile, interleave="bsq") as result:
            result.set_band_description(1, "Unw_Phase")
            result.set_band_description(2, "ComponentLabels")
            for _, window in unw.block_windows(1):
                result.write(unw.read(1, window=window), 1, window=window)
                result.write(labels.read(1, window=window).astype("float32"), 2, window=window)


def bursts(spec, inputs, output, cache, log):
    local = [{**row, "path": str(inputs[f"{row['date']}_{row['burst_id']}"])}
             for row in spec["inventory"]] if inputs else []
    worker = output / "worker.json"
    write_json(worker, {"parameters": spec["parameters"], "aoi_bbox": spec["aoi_bbox"], "sentinel1": spec["sentinel1"],
                        "pair": spec["pair"], "inventory": spec["inventory"], "local_inputs": local})
    call([spec["parameters"]["python"], "-m", BURST_WORKER,
          "--spec", worker, "--output", output, "--cache", cache], log)
    return read_json(output / "burst_result.json")


def read_map(path):
    with rasterio.open(path) as src:
        if src.count != 1 or not src.crs:
            raise ValueError(f"Expected one georeferenced band in {path}")
        values = src.read(1, masked=True).astype("float32").filled(np.nan)
        profile = {"driver": "GTiff", "height": src.height, "width": src.width, "count": 1,
                   "crs": src.crs, "transform": src.transform, "compress": "deflate"}
    return values, profile


def products(result, spec, directory):
    """Preserve the original stage files and export a common set of map roles."""
    product_dir = directory / "maps"
    product_dir.mkdir()
    maps = result["products"]
    phase, grid = read_map(maps["wrapped_phase"])
    coherence, cg = read_map(maps["coherence"])
    unwrapped, ug = read_map(maps["unwrapped_phase"])
    components, lg = read_map(maps["connected_components"])
    if not grid == cg == ug == lg:
        raise ValueError("Wrapped phase, coherence, unwrapped phase and component grids differ")
    if np.any(np.isfinite(coherence) & ((coherence < -1e-4) | (coherence > 1.0001))):
        raise ValueError("Coherence values outside [0, 1]")
    finite = np.isfinite(phase) & np.isfinite(coherence)
    if not finite.any() or not (finite & np.isfinite(unwrapped) & (components > 0)).any():
        raise ValueError("No usable phase and connected component coverage")
    wavelength = spec["wavelength_m"]
    los = np.where(finite & (components > 0), -unwrapped * wavelength / (4 * np.pi), np.nan)
    output = {
        "wrapped_phase": (np.where(finite, (phase + np.pi) % (2 * np.pi) - np.pi, np.nan), grid, "rad"),
        "coherence": (np.where(finite, coherence.clip(0, 1), np.nan), grid, "1"),
        "unwrapped_phase": (np.where(components > 0, unwrapped, np.nan), grid, "rad"),
        "connected_components": (np.where(finite, components, np.nan), grid, "1"),
        "los_displacement": (los, grid, "m"),
    }
    for role in ("unfiltered_phase", "seam_mask"):
        if role in maps:
            values, other = read_map(maps[role])
            output[role] = (values, other, "rad" if role.endswith("phase") else "1")
    layers = {}
    for role, (values, profile, units) in output.items():
        path = product_dir / (role + ".tif")
        with rasterio.open(path, "w", **profile, dtype="float32", nodata=np.nan) as dst:
            dst.write(values.astype("float32"), 1)
            dst.set_band_unit(1, units)
            dst.set_band_description(1, role)
            dst.update_tags(backend=spec["backend"], reference=spec["pair"]["reference"],
                            secondary=spec["pair"]["secondary"], los_positive="toward sensor",
                            component_reference="native arbitrary zero per connected component")
        layers[role] = {"filename": path.relative_to(directory).as_posix(), **artifact_stamp(path)}
    duration = (date.fromisoformat(spec["pair"]["secondary"]) - date.fromisoformat(spec["pair"]["reference"])).days
    return {"contract": "insar-pair-v1", "layers": layers, "stages": result["stages"], "baseline_days": duration,
            "source_observations": result["sources"], "acquisition_checkpoint": result.get("acquisition_checkpoint"),
            "flattening_metadata": result.get("flattening_metadata"),
            "valid_fraction": float(finite.mean())}
