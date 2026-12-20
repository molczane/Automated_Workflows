"""Turn a live discovery configuration into a registered and frozen batch."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid

from . import acquisition, database as db, planning, qc
from .audit import record_workflow_event
from .common import canonical, now, read_json, write_json
from .paths import manifest_root, relative_path
from .products import load_product, parameters_for


def fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) <= set(required) | set(optional):
        raise ValueError(f"Expected fields {', '.join(required)}; optional: {', '.join(optional)}")
    return value


def bounded_int(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer between {low} and {high}")
    return value


def resolve_config(config_path):
    requested = read_json(config_path)
    fields(requested, ("schema_version", "discovery", "processing", "qc"))
    if type(requested["schema_version"]) is not int or requested["schema_version"] != 1:
        raise ValueError("Expected workflow schema_version 1")
    search = fields(requested["discovery"], ("bbox", "lookback_days", "scene_count"), ("max_items",))
    bbox = acquisition.check_bbox(search["bbox"])
    days = bounded_int(search["lookback_days"], 1, 3650, "lookback_days")
    count = bounded_int(search["scene_count"], 1, acquisition.MAX_ITEMS_PER_ACQUISITION, "scene_count")
    limit = bounded_int(search.get("max_items", 100), count, 100, "max_items")
    end = datetime.now(timezone.utc).replace(microsecond=0)
    start = end - timedelta(days=days)
    interval = f"{start:%Y-%m-%dT%H:%M:%SZ}/{end:%Y-%m-%dT%H:%M:%SZ}"

    processing = fields(requested["processing"], ("product",), ("plugin", "parameters", "preparation", "max_attempts"))
    plugin = processing.get("plugin")
    plugin_path = str((config_path.parent / plugin).resolve()) if plugin else None
    product, description = load_product(processing["product"], plugin_path)
    bands = [*product.required_bands, "scl"]
    if not set(bands) <= acquisition.SUPPORTED:
        raise ValueError("Product needs a band unavailable in this acquisition workflow")
    policy = qc.policy_for(requested["qc"])
    resolved = {
        "schema_version": 1,
        "discovery": {"bbox": bbox, "lookback_days": days, "interval": interval,
                      "scene_count": count, "max_items": limit, "endpoint": acquisition.ENDPOINT,
                      "collection": acquisition.COLLECTION, "selection": "newest eligible per UTC date"},
        "acquisition": {"bands": bands, **acquisition.acquisition_limits()},
        "processing": {"product": description, "plugin": plugin_path,
                       "parameters": parameters_for(product, processing.get("parameters", {})),
                       "preparation": planning.preparation_settings(processing.get("preparation", {})),
                       "max_attempts": bounded_int(processing.get("max_attempts", 2), 1, 5, "max_attempts")},
        "qc": policy,
    }
    return requested, resolved


def select_scenes(discovery, settings, bands):
    selected, skipped, dates = [], {}, set()

    def acquired(candidate):
        return datetime.fromisoformat(candidate["datetime"]).astimezone(timezone.utc)

    for candidate in sorted(discovery["items"], key=lambda row: (acquired(row), row["id"]), reverse=True):
        day = acquired(candidate).date()
        if day in dates:
            continue
        item_id = candidate["id"]
        item = acquisition.get_json(f"{acquisition.ENDPOINT}/collections/{acquisition.COLLECTION}/items/{item_id}")
        try:
            for band in bands:
                acquisition.make_plan(item, band, settings["bbox"])
        except (ValueError, KeyError) as exc:
            skipped[item_id] = str(exc)
            continue
        selected.append(item_id)
        dates.add(day)
        if len(selected) == settings["scene_count"]:
            break
    return {"selected": selected, "ineligible": skipped}


def prepare_live(config_path, workspace, database=None, *, project_root=None):
    config_path = Path(config_path).resolve()
    root = Path(workspace).resolve()
    requested, resolved = resolve_config(config_path)
    catalogue = (root / "catalogue.sqlite") if database is None else Path(database).resolve()
    if database is not None and not catalogue.is_file():
        raise FileNotFoundError("Initialize the shared catalogue before passing --database")
    if project_root is not None:
        manifest_root(root / "batch.json", root, catalogue.parent, project_root)
    root.mkdir(parents=True, exist_ok=False)
    if database is None:
        db.initialize(catalogue, project_root)
    workflow_id = uuid.uuid4().hex

    def record(stage, evidence):
        with db.writer_lock(catalogue), db.connect(catalogue) as c, c:
            record_workflow_event(c, workflow_id, stage, evidence)

    with db.writer_lock(catalogue), db.connect(catalogue) as c:
        db.ensure_workflow_schema(c)
        with c:
            db.ensure_path_settings(c, project_root)
            resolved["paths"] = {"config": db.store_path(c, config_path), "workspace": db.store_path(c, root),
                                 "database": db.store_path(c, catalogue)}
            saved_settings = {**resolved, "processing": dict(resolved["processing"])}
            if plugin := resolved["processing"]["plugin"]:
                saved_settings["processing"]["plugin"] = db.store_path(c, plugin)
            c.execute("INSERT INTO live_workflows VALUES (?,?,NULL,?,?)",
                      (workflow_id, now(), canonical(requested), canonical(saved_settings)))
            record_workflow_event(c, workflow_id, "started", {})
    stage = "discovery"
    try:
        query = resolved["discovery"]
        discovery = acquisition.search(query["bbox"], query["interval"], query["max_items"])
        record("discovery", discovery)
        write_json(root / "discovery.json", {"query": query, **discovery})
        if discovery["limit_reached"]:
            raise ValueError("Search reached max_items. Shorten the lookback or increase max_items to establish recency.")
        stage = "selection"
        bands = resolved["acquisition"]["bands"]
        selection = select_scenes(discovery, query, bands)
        record("selection", selection)
        write_json(root / "selection.json", selection)
        if len(selection["selected"]) != query["scene_count"]:
            raise ValueError("Too few eligible dates. Review the discovery and selection files, then try a different AOI or lookback.")
        stage = "acquisition"
        config = root / "acquisition.json"
        write_json(config, {"aois": {"study_area": query["bbox"]}, "item_ids": selection["selected"], "bands": bands})
        bundle = root / "inputs"
        transfer = acquisition.acquire(config, bundle)
        record("acquisition", {**transfer, "input_manifest": read_json(bundle / "manifest.json")})
        stage = "registration"
        record("registration", db.register_bundle(catalogue, bundle))
        stage = "planning"
        science = resolved["processing"]
        jobs = [
            {"member_id": f"{item}-{science['product']['name']}", "item_id": item, "aoi_bbox": query["bbox"],
             "product": science["product"]["name"], "parameters": science["parameters"],
             "preparation": science["preparation"], **({"plugin": science["plugin"]} if science["plugin"] else {})}
            for item in selection["selected"]
        ]
        batch_config = root / "batch_config.json"
        # The editable batch config uses paths relative to its own location.
        for job in jobs:
            if "plugin" in job:
                job["plugin"] = relative_path(job["plugin"], root)
        write_json(batch_config, {"database": relative_path(catalogue, root), "workspace": ".", "jobs": jobs,
                                  "max_attempts": science["max_attempts"]})
        result = planning.freeze(batch_config, root / "batch.json", workflow_id=workflow_id,
                                 expected_product=science["product"], project_root=project_root,
                                 original_config=config_path.read_bytes().decode("utf-8-sig"))
    except (Exception, KeyboardInterrupt) as exc:
        failure = {"during": stage, "error_type": type(exc).__name__, "message": str(exc)}
        partial = root / "inputs" / "manifest.json"
        if stage == "acquisition" and partial.is_file():
            try:
                failure["input_manifest"] = read_json(partial)
            except (OSError, ValueError):
                pass
        record("failed", failure)
        raise
    return {**result, "workflow_id": workflow_id, "selected": selection["selected"],
            "network_bytes": transfer["network_bytes"]}
