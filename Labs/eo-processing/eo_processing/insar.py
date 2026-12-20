"""Configuration and attempt history for Sentinel-1 interferometric pairs."""
from datetime import date
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import traceback
import uuid

import rasterio

from . import database as db
from .audit import attempt_environment, finish_operation, start_operation
from .bursts.config import burst_id, check_bursts
from .common import canonical, digest, file_hash, now, read_json, write_json
from .insar_backends import (
    BURST_WORKER, GRAPHS, WAVELENGTH_M, artifact_stamp, bursts, products, replace_with_retry, snap, tree_stamps,
)
from .planning import environment
from .paths import absolute_path, load_runtime, manifest_root, path_ref, resolve_ref, runtime_paths
from .runner import event

CONTRACT = "insar-pair-v1"
POLICY = "insar-reference-and-coherence-v1"
TOOLS = {"snap": ("gpt", "snaphu"), "bursts": ("python",)}


def bounding_box(value):
    if not isinstance(value, list) or len(value) != 4 or any(type(x) not in (int, float) for x in value):
        raise ValueError("A bounding box needs four numbers [west, south, east, north]")
    w, s, e, n = value
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError(f"Invalid WGS84 bounds {value}")
    return value


def qc_policy(settings):
    if set(settings) != {"minimum_coherence", "minimum_valid_fraction", "reference_bbox", "transect"}:
        raise ValueError("QC needs minimum_coherence, minimum_valid_fraction, reference_bbox and transect")
    for key in ("minimum_coherence", "minimum_valid_fraction"):
        value = settings[key]
        if type(value) not in (float, int) or not 0 <= value <= 1:
            raise ValueError(f"{key} must be between 0 and 1")
    bounding_box(settings["reference_bbox"])
    line = settings["transect"]
    if (not isinstance(line, list) or len(line) != 2 or line[0] == line[1]
            or any(not isinstance(p, list) or len(p) != 2 or any(type(x) not in (int, float) for x in p)
                   or not (-180 <= p[0] <= 180 and -90 <= p[1] <= 90) for p in line)):
        raise ValueError("transect needs two different WGS84 [longitude, latitude] endpoints")
    return settings


def executable(value, directory):
    candidate = Path(value)
    if candidate.is_absolute() or "/" in value or "\\" in value:
        command = str((directory / candidate).absolute())
    else:
        command = shutil.which(value)
    if not command or not Path(command).is_file():
        raise FileNotFoundError(f"Cannot find executable {value}. Set its path in the config.")
    # Keep the path of a Python shim or virtual environment interpreter.
    return str(Path(command).absolute())


def tool_reference(value, directory, root):
    if value is not None and (absolute_path(value) is not None or "/" in value or "\\" in value):
        return {"file": path_ref(root, executable(value, directory), keep_name=True)}
    return value


def runtime_tools(runtime, backend, config_path):
    overrides = {}
    if config_path is not None:
        config_path = Path(config_path).resolve()
        overrides = read_json(config_path)
        if not isinstance(overrides, dict) or set(overrides) - set(TOOLS[backend]):
            raise ValueError(f"Tool config for {backend} accepts only {', '.join(TOOLS[backend])}")
    parameters = dict(runtime["parameters"])
    for key in TOOLS[backend]:
        value = overrides.get(key, parameters[key])
        if key in overrides:
            if not isinstance(value, str) or not value:
                raise ValueError(f"Tool setting {key} must name an executable")
            parameters[key] = executable(value, config_path.parent)
        elif isinstance(value, dict):
            location = resolve_ref(Path(runtime["project_root"]), value["file"], keep_name=True)
            parameters[key] = executable(str(location), Path.cwd())
        else:
            parameters[key] = executable(value or sys.executable, Path.cwd())
    return parameters


def snap_environment(parameters):
    gpt = Path(parameters["gpt"])
    root = gpt.resolve().parent.parent
    jars = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.jar")
                  if any(s in p.name.lower() for s in ("snap-gpf", "snap-core", "sar-op", "s1tbx", "microwave")))
    help_text = subprocess.run([str(gpt), "GoldsteinPhaseFiltering", "-h"], text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90, check=False)
    if "GoldsteinPhaseFiltering" not in help_text.stdout or not any(
        token in help_text.stdout for token in ("FFTSizeString", "useCoherenceMask", "-Palpha")
    ):
        raise RuntimeError("SNAP GPT could not describe GoldsteinPhaseFiltering. Check the Microwave Toolbox installation.")
    return {"gpt": {"launcher_sha256": file_hash(gpt), "module_jars": jars,
                    "adaptive_goldstein": "useAdaptiveAlpha" in help_text.stdout},
            "snaphu": artifact_stamp(parameters["snaphu"])}


def burst_environment(parameters, live):
    invocation = [parameters["python"], "-m", BURST_WORKER, "--versions"]
    if live:
        invocation.append("--live")
    result = subprocess.run(invocation, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45, check=False)
    if result.returncode:
        raise RuntimeError("The burst interpreter could not load the required SAR dependencies. See the burst setup in README.md. "
                           + (result.stderr.strip().splitlines() or ["No details returned"])[-1][:300])
    return json.loads(result.stdout)


def integer(value, key, low=1):
    if type(value) is not int or value < low:
        raise ValueError(f"{key} must be an integer >= {low}")


def parse_config(path):
    conf = read_json(path)
    if not isinstance(conf, dict):
        raise ValueError("An InSAR configuration must be a JSON object")
    backend = conf["backend"]
    if conf["workflow"] != "insar-pair" or backend not in ("snap", "bursts"):
        raise ValueError("Use workflow insar-pair and backend snap or bursts")
    expected = {"workflow", "backend", "pair", "inventory", "aoi_bbox", "qc", backend}
    if backend == "snap":
        expected.add("slc_dir")
    if set(conf) - {"sentinel1"} != expected:
        raise ValueError(f"Unexpected or missing case fields: {sorted((set(conf) - {'sentinel1'}) ^ expected)}")
    pair = conf["pair"]
    days = [pair[role] for role in ("reference", "secondary")]
    if set(pair) != {"reference", "secondary"} or any(date.fromisoformat(d).isoformat() != d for d in days) or days[0] >= days[1]:
        raise ValueError("Provide increasing reference and secondary dates in ISO format")
    inventory = read_json(path.parent / conf["inventory"])
    if not isinstance(inventory, list) or any(not isinstance(row, dict) for row in inventory):
        raise ValueError("Sentinel-1 inventory must be a JSON array of observation records")
    rows = [{**r, "burst_id": burst_id(r["burst_id"])} for r in inventory if r.get("date") in days]
    rows.sort(key=lambda r: (r["date"], r["burst_id"]))
    ids = sorted({r["burst_id"] for r in rows})
    if not ids or len(rows) != 2 * len(ids) or {(r["date"], r["burst_id"]) for r in rows} != {(d, b) for d in days for b in ids}:
        raise ValueError("Select the same burst IDs on both dates, with one record for each date and burst")
    orbit, _, swath = ids[0].split("_")
    track = int(orbit)
    if not 1 <= track <= 175:
        raise ValueError("Sentinel-1 relative orbit must be 1..175")
    check_bursts(ids, track, swath)
    geometry = conf.get("sentinel1")
    if "sentinel1" not in conf and ids == ["175_374034_IW2", "175_374035_IW2"]:
        # The original Katowice configurations implied this geometry.
        geometry = {"direction": "ASCENDING", "polarization": "VV"}
    if not isinstance(geometry, dict) or set(geometry) != {"direction", "polarization"}:
        raise ValueError("Set sentinel1.direction and sentinel1.polarization")
    if geometry["direction"] not in ("ASCENDING", "DESCENDING") or geometry["polarization"] not in ("VV", "HH"):
        raise ValueError("Choose ASCENDING or DESCENDING and VV or HH")
    for day in days:
        group = [r for r in rows if r["date"] == day]
        parent = group[0].get("parent")
        if (not isinstance(parent, str) or not re.fullmatch(r"S1[A-Z]_IW_SLC__[A-Z0-9_]+", parent)
                or any(row.get("parent") != parent for row in group)):
            raise ValueError(f"{day} must identify one Sentinel-1 IW parent SLC product ID")
        for row in group:
            granule = row.get("granule")
            if not isinstance(granule, str) or not granule.strip():
                raise ValueError(f"{day} {row['burst_id']} needs an ASF granule ID")
            pol = re.search(r"_(VV|HH|VH|HV)_", granule)
            if pol and pol[1] != geometry["polarization"]:
                raise ValueError(f"{granule} does not match the configured polarization")
        if backend == "snap":
            indices = [r.get("snap_index") for r in group]
            if any(type(index) is not int or index < 1 for index in indices) or indices != list(
                range(indices[0], indices[0] + len(group))
            ):
                raise ValueError(f"{day} needs consecutive one-based snap_index values in burst ID order")
    conf["sentinel1"] = {**geometry, "track": track, "swath": swath, "burst_ids": ids}
    return conf, rows


def runtime_config(path, conf, rows):
    backend = conf["backend"]
    settings = dict(conf[backend])
    inputs = {}
    if backend == "snap":
        expected = {"gpt", "snaphu", "dem", "coh_range", "coh_azimuth", "goldstein_alpha", "subset",
                    "pixel_spacing_m", "threads", "snaphu_tile_rows", "snaphu_tile_cols", "snaphu_overlap"}
        if set(settings) != expected:
            raise ValueError(f"Unexpected or missing SNAP fields: {sorted(set(settings) ^ expected)}")
        for key in ("coh_range", "coh_azimuth", "threads", "snaphu_tile_rows", "snaphu_tile_cols"):
            integer(settings[key], key)
        integer(settings["snaphu_overlap"], "snaphu_overlap", 0)
        if len(settings["subset"]) != 4:
            raise ValueError("SNAP subset needs x, y, width and height")
        for index, value in enumerate(settings["subset"]):
            integer(value, "subset value", int(index >= 2))
        if not 0 < settings["goldstein_alpha"] <= 1 or not 0 < settings["pixel_spacing_m"] <= 100:
            raise ValueError("Check Goldstein alpha and map pixel spacing")
        for role, day in conf["pair"].items():
            parent = next(row["parent"] for row in rows if row["date"] == day)
            inputs[role] = (path.parent / conf["slc_dir"] / (parent + ".zip")).resolve()
    else:
        expected = {"window", "minimum_window_fraction", "effective_looks", "workers", "threads", "posting_m"}
        if set(settings) - {"slc_root", "python"} != expected:
            raise ValueError(f"Unexpected or missing burst fields: {sorted((set(settings) - {'slc_root', 'python'}) ^ expected)}")
        for key in ("window", "workers", "threads"):
            integer(settings[key], key)
        if settings["window"] < 3 or settings["window"] % 2 == 0:
            raise ValueError("Use an odd coherence window of at least three pixels")
        if (not 0 < settings["minimum_window_fraction"] <= 1
                or not 1 <= settings["effective_looks"] <= settings["window"] ** 2):
            raise ValueError("Check window support and effective looks")
        if len(settings["posting_m"]) != 2:
            raise ValueError("posting_m needs [y, x] spacing")
        for value in settings["posting_m"]:
            integer(value, "posting")
        cached = settings.pop("slc_root", None)
        if cached:
            root = (path.parent / cached).resolve()
            found = list(root.rglob("*.h5"))
            for row in rows:
                day, burst = row["date"], row["burst_id"]
                name = f"t{burst.lower()}_{day.replace('-', '')}.h5"
                matches = [p.resolve() for p in found if p.name.lower() == name and
                           not set(p.relative_to(root).parts[:-1]) & {"scratch", "history", "quarantine"}]
                if len(matches) != 1:
                    raise FileNotFoundError(f"Expected exactly one {name} under {root}. Found {len(matches)}")
                inputs[f"{day}_{burst}"] = matches[0]
        settings.setdefault("python", sys.executable)
    for key in TOOLS[backend]:
        settings[key] = executable(settings[key], path.parent)
    for role, local in inputs.items():
        if not local.is_file():
            raise FileNotFoundError(f"{role} input is missing: {local}")
    return settings, inputs


def register_artifact(c, artifact, role, lineage, raster=None):
    artifact_id = "insar-" + digest([role, artifact["sha256"], lineage])
    c.execute("INSERT OR IGNORE INTO processing_artifacts VALUES (?,NULL,?,?,?,?,?)",
              (artifact_id, artifact["sha256"], artifact["size_bytes"], canonical(raster or {}), canonical(lineage), now()))
    db.place_artifact(c, artifact_id, artifact["path"], replace=True)
    return artifact_id


def finalize_manifest(path, value):
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.partial")
    try:
        write_json(temp, value)
        replace_with_retry(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def prepare(config, workspace, database=None, *, project_root=None):
    path = Path(config).resolve()
    workspace = Path(workspace).resolve()
    backend_config, rows = parse_config(path)
    backend = backend_config["backend"]
    aoi = bounding_box(backend_config["aoi_bbox"])
    policy = qc_policy(backend_config["qc"])
    parameters, files = runtime_config(path, backend_config, rows)
    backend_runtime = snap_environment(parameters) if backend == "snap" else burst_environment(parameters, not files)
    recorded = {role: {**artifact_stamp(local), "path": str(local)} for role, local in files.items()}
    for entry in recorded.values():
        if entry["size_bytes"] == 0:
            raise ValueError(f"Empty input: {entry['path']}")
    code = {name: file_hash(Path(__file__).with_name(name)) for name in ("insar.py", "insar_backends.py")}
    graphs = tree_stamps(GRAPHS) if backend == "snap" else {}
    processor = {"code": code, "graphs": graphs}
    science_parameters = {k: v for k, v in parameters.items() if k not in ("gpt", "snaphu", "python")}
    spec = {"stage": CONTRACT, "backend": backend, "parameters": science_parameters, "pair": backend_config["pair"],
            "inventory": rows, "sentinel1": backend_config["sentinel1"], "aoi_bbox": aoi,
            "processor": processor, "backend_environment": backend_runtime,
            "wavelength_m": WAVELENGTH_M}
    database = Path(database).resolve() if database else workspace / "catalogue.sqlite"
    if project_root is not None:
        manifest_root(workspace / "batch.json", workspace, database.parent, project_root)
    workspace.mkdir(parents=True, exist_ok=True)
    if not database.exists():
        try:
            db.initialize(database, project_root if project_root and database.is_relative_to(Path(project_root).resolve()) else None)
        except FileExistsError:
            pass
    with db.writer_lock(database), db.connect(database) as c, c:
        db.ensure_workflow_schema(c)
        db.ensure_path_settings(c, project_root)
        root = manifest_root(workspace / "batch.json", workspace, c.project_root, project_root)
        inputs = {}
        for role, info in recorded.items():
            ident = register_artifact(c, info, role, {"sensor": "Sentinel-1", "role": role})
            inputs[role] = {k: info[k] for k in ("sha256", "size_bytes")} | {"artifact_id": ident}
        spec["inputs"] = inputs
        request = "request-" + digest(spec)
        member = {"member_id": backend, "request_id": request, "spec": spec}
        frozen = {"members": [member], "qc": policy}
        batch_id = "batch-" + digest(frozen)
        c.execute("INSERT OR IGNORE INTO processing_requests VALUES (?,?,?,?,?)",
                  (request, digest(spec), CONTRACT, canonical(spec), now()))
        for role, item in inputs.items():
            c.execute("INSERT OR IGNORE INTO processing_inputs VALUES (?,?,?)", (request, role, item["artifact_id"]))
        c.execute("INSERT OR IGNORE INTO batches VALUES (?,?,?)", (batch_id, canonical(frozen), now()))
        c.execute("INSERT OR IGNORE INTO batch_members VALUES (?,?,?,?,?)",
                  (batch_id, backend, request, request, canonical(spec)))
    runtime = {**runtime_paths(workspace / "batch.json", root, database, workspace),
               "parameters": {**science_parameters, **{
                   key: tool_reference(backend_config[backend].get(key), path.parent, root) for key in TOOLS[backend]
               }}, "original_config": path.read_bytes().decode("utf-8-sig")}
    manifest = {"workflow": CONTRACT, "batch_id": batch_id, "frozen": frozen, "runtime": runtime}
    manifest_path = workspace / f"{backend}-{batch_id[6:18]}.json"
    finalize_manifest(manifest_path, manifest)
    finalize_manifest(workspace / "batch.json", manifest)
    return {"batch": str(workspace / "batch.json"), "saved_manifest": str(manifest_path),
            "database": str(database), "request_id": request, "pair": backend_config["pair"],
            "selected_bursts": [r["granule"] for r in rows]}


def load(path):
    manifest = read_json(path)
    frozen = manifest["frozen"]
    member = frozen["members"][0]
    if (manifest["workflow"] != CONTRACT or manifest["batch_id"] != "batch-" + digest(frozen)
            or member["request_id"] != "request-" + digest(member["spec"])):
        raise ValueError("The manifest differs from the prepared request")
    runtime = manifest["runtime"] = load_runtime(path, manifest["runtime"])
    comparable = {k: v for k, v in runtime["parameters"].items() if k not in ("gpt", "snaphu", "python")}
    if comparable != member["spec"]["parameters"]:
        raise ValueError("The runtime settings differ from the frozen request")
    return manifest, member, runtime


def verified_attempt(c, request_id):
    rows = c.execute("SELECT * FROM processing_attempts WHERE request_id=? AND status='succeeded' "
                     "ORDER BY started_at DESC", (request_id,))
    for row in rows:
        outputs = list(c.execute("SELECT role,artifact_id FROM processing_outputs WHERE attempt_id=?", (row["attempt_id"],)))
        receipt = json.loads(row["receipt_json"])
        if set(receipt["layers"]) != {o["role"] for o in outputs}:
            continue
        try:
            paths = {o["role"]: db.location(c, o["artifact_id"]) for o in outputs}
        except FileNotFoundError:
            continue
        return {**dict(row), "log_path": db.attempt_log(c, row)}, receipt, paths
    return None


def run(path, *, retry_failed=False, reason=None, tools_config=None):
    if retry_failed and not (reason and reason.strip()):
        raise ValueError("An explicit failed retry requires --reason")
    manifest, member, runtime = load(path)
    request = member["request_id"]
    spec = member["spec"]
    backend = spec["backend"]
    database, workspace = runtime["database"], Path(runtime["workspace"])
    with db.writer_lock(database), db.connect(database) as c:
        if (store := c.execute("SELECT manifest_json FROM batches WHERE batch_id=?", (manifest["batch_id"],)).fetchone()) is None or store[0] != canonical(manifest["frozen"]):
            raise ValueError("The database does not contain this frozen batch")
        previous = c.execute("SELECT * FROM processing_attempts WHERE request_id=? ORDER BY started_at DESC LIMIT 1",
                             (request,)).fetchone()
        active = previous and previous["status"] == "running"
        evidence = None if active else verified_attempt(c, request)
        retry_needed = previous and previous["status"] == "failed" and not retry_failed
        if not (active or evidence or retry_needed):
            runtime["parameters"] = runtime_tools(runtime, backend, tools_config)
        operation = start_operation(c, manifest, "run", {"retry_failed": retry_failed, "reason": reason})
        if active:
            result = {"complete": False, "state": "unresolved", "attempt_id": previous["attempt_id"],
                      "log": db.attempt_log(c, previous), "error": "Check the worker and reconcile the interrupted attempt"}
        elif evidence:
            row, receipt, _ = evidence
            result = {"complete": True, "state": "reused", "attempt_id": row["attempt_id"], "stages": receipt["stages"]}
        elif retry_needed:
            result = {"complete": False, "state": "failed", "attempt_id": previous["attempt_id"],
                      "log": db.attempt_log(c, previous), "error": previous["error_message"]}
        else:
            result = execute(c, member, runtime, workspace, reason)
        with c:
            finish_operation(c, operation, result)
            c.execute("INSERT INTO batch_observations(batch_id,member_id,observed_at,state,reason,attempt_id,evidence_json) "
                      "VALUES (?,?,?,?,?,?,?)",
                      (manifest["batch_id"], backend, now(), "complete" if result["complete"] else result["state"],
                       result.get("error", result["state"]), result["attempt_id"], canonical(result)))
        return result


def execute(c, member, runtime, workspace, reason):
    spec = {**member["spec"], "parameters": runtime["parameters"]}
    backend, request = spec["backend"], member["request_id"]
    attempt = "attempt-" + uuid.uuid4().hex
    target = workspace / "outputs" / attempt
    staging = target.with_name("." + attempt + ".partial")
    log = workspace / "logs" / (attempt + ".log")
    staging.mkdir(parents=True, exist_ok=False)
    log.parent.mkdir(parents=True, exist_ok=True)
    with c:
        c.execute("INSERT INTO processing_attempts(attempt_id,request_id,status,stage,started_at,environment_json,"
                  "original_config,resolved_config_json,temp_path,final_path,log_path) VALUES (?,?,'running',?,?,?,?,?,?,?,?)",
                  (attempt, request, "verify_inputs", now(),
                   canonical(attempt_environment({"course": environment(), "backend": spec["backend_environment"]})),
                   runtime["original_config"], canonical(spec),
                   *(db.store_path(c, path) for path in (staging, target, log))))
    try:
        event(log, stage="verify_inputs", retry_reason=reason)
        inputs = {role: db.location(c, record["artifact_id"]) for role, record in spec["inputs"].items()}
        if (backend == "snap" and tree_stamps(GRAPHS) != spec["processor"]["graphs"]) or any(
            file_hash(Path(__file__).with_name(name)) != sha for name, sha in spec["processor"]["code"].items()
        ):
            raise RuntimeError("The processing code changed. Prepare the batch again.")
        actual_env = snap_environment(spec["parameters"]) if backend == "snap" else burst_environment(spec["parameters"], not inputs)
        if actual_env != spec["backend_environment"]:
            raise RuntimeError("The backend environment changed. Prepare the batch again.")
        with c:
            c.execute("UPDATE processing_attempts SET stage=? WHERE attempt_id=?", (backend, attempt))
        # Native intermediate files can include absolute paths to one another.
        work = workspace / "cache" / backend / digest(str(workspace))[:16]
        worker = {"snap": snap, "bursts": bursts}[backend]
        native = worker(spec, inputs, staging, work, log)
        receipt = products(native, spec, staging)
        for role, info in spec["inputs"].items():
            if artifact_stamp(inputs[role]) != {k: info[k] for k in ("sha256", "size_bytes")}:
                raise ValueError(f"{role} changed during processing")
        for row in receipt["source_observations"]:
            row.update(artifact_stamp(row["path"]))
            row["path"] = db.store_path(c, row["path"])
        receipt["source_path_base"] = "catalogue_project_root"
        receipt.update(request_id=request, attempt_id=attempt)
        write_json(staging / "receipt.json", receipt)
        replace_with_retry(staging, target)
        with c:
            # Native ASF requests bind planned granules to the actual geocoded inputs in the receipt.
            for role, item in receipt["layers"].items():
                path = target / item["filename"]
                with rasterio.open(path) as src:
                    raster = {"crs": str(src.crs), "transform": list(src.transform)[:6], "shape": list(src.shape)}
                artifact_id = register_artifact(c, {**item, "path": str(path)}, role, {"attempt_id": attempt}, raster)
                c.execute("INSERT INTO processing_outputs VALUES (?,?,?)", (attempt, role, artifact_id))
            c.execute("UPDATE processing_attempts SET status='succeeded',stage='complete',finished_at=?,receipt_json=? "
                      "WHERE attempt_id=?", (now(), canonical(receipt), attempt))
        return {"complete": True, "state": "complete", "attempt_id": attempt, "stages": receipt["stages"],
                "outputs": str(target / "maps"), "receipt": str(target / "receipt.json")}
    except BaseException as error:
        status = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
        event(log, stage=status, exception=traceback.format_exc())
        with c:
            c.execute("UPDATE processing_attempts SET status=?,finished_at=?,error_code=?,error_message=? "
                      "WHERE attempt_id=? AND status='running'",
                      (status, now(), type(error).__name__, str(error)[:1200], attempt))
        if isinstance(error, KeyboardInterrupt):
            raise
        return {"complete": False, "state": "failed", "attempt_id": attempt, "log": str(log), "error": str(error)}


def reconcile(path, attempt_id, reason):
    if not reason.strip():
        raise ValueError("Record how you checked whether the worker stopped")
    _, member, runtime = load(path)
    database = runtime["database"]
    with db.writer_lock(database), db.connect(database) as c, c:
        row = c.execute("SELECT * FROM processing_attempts WHERE attempt_id=? AND request_id=? AND status='running'",
                        (attempt_id, member["request_id"])).fetchone()
        if not row:
            raise ValueError("Choose a running attempt from this batch")
        c.execute("UPDATE processing_attempts SET status='interrupted',finished_at=?,"
                  "error_code='explicit_reconciliation',error_message=? WHERE attempt_id=?",
                  (now(), reason, attempt_id))
        event(db.resolve_path(c, row["log_path"]), stage="reconciled", reason=reason)
    return {"attempt_id": attempt_id, "status": "interrupted", "reason": reason}
