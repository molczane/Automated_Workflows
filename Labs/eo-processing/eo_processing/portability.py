"""Adopt an idle copy of a project created with absolute file paths."""
import os
from pathlib import Path
import uuid

from . import database as db
from .common import canonical, digest, read_json, write_json
from .paths import UNMAPPED, absolute_path, load_runtime, mapped_path, path_ref, runtime_paths


def backup_catalogue(connection, path):
    backup = path.with_name(path.name + ".pre-adopt")
    if not backup.exists():
        staging = backup.with_name(f".{backup.name}.{uuid.uuid4().hex}.partial")
        try:
            with db.connect(staging, create=True) as destination:
                connection.backup(destination)
            os.replace(staging, backup)
        finally:
            staging.unlink(missing_ok=True)
    return backup


def legacy_reference(value, old_root, root, keep_name=False):
    try:
        return path_ref(root, mapped_path(value, old_root, root, keep_name), keep_name)
    except FileNotFoundError:
        return UNMAPPED + value


def adopt(manifest_path, old_root, project_root):
    manifest_path = Path(manifest_path).resolve()
    root = Path(project_root).resolve()
    source = absolute_path(old_root)
    if source is None or ".." in source.parts or not manifest_path.is_relative_to(root):
        raise ValueError("Provide an absolute --old-root and a --project-root enclosing the copied manifest")
    old_root = str(source)
    manifest = read_json(manifest_path)
    frozen = manifest["frozen"]
    if manifest["batch_id"] != "batch-" + digest(frozen) or any(
        member["request_id"] != "request-" + digest(member["spec"]) for member in frozen["members"]
    ):
        raise ValueError("Frozen manifest or request identity changed")
    runtime = manifest["runtime"]
    if "path_version" in runtime:
        load_runtime(manifest_path, runtime)
        return {"status": "already_portable", "manifest": str(manifest_path), "batch_id": manifest["batch_id"]}

    database = mapped_path(runtime["database"], old_root, root)
    workspace = mapped_path(runtime["workspace"], old_root, root)
    if not database.is_file() or not workspace.is_dir():
        raise FileNotFoundError(f"Copy the legacy workspace and its catalogue first. Expected {workspace} and {database}")
    portable = {**runtime, **runtime_paths(manifest_path, root, database, workspace)}
    if "plugins" in runtime:
        portable["plugins"] = {name: legacy_reference(value, old_root, root) for name, value in runtime["plugins"].items()}
    if manifest.get("workflow") == "insar-pair-v1":
        from .insar import TOOLS

        portable["parameters"] = dict(runtime["parameters"])
        for key in TOOLS[frozen["members"][0]["spec"]["backend"]]:
            portable["parameters"][key] = {"file": legacy_reference(runtime["parameters"][key], old_root, root, keep_name=True)}

    staging = manifest_path.with_name(f".{manifest_path.name}.{uuid.uuid4().hex}.partial")
    with db.writer_lock(database), db.connect(database) as c:
        if (c.execute("SELECT 1 FROM processing_attempts WHERE status='running'").fetchone()
                or c.execute("SELECT 1 FROM download_attempts WHERE status='running'").fetchone()):
            raise ValueError("Reconcile running attempts on the source project before taking a copy")
        stored = c.execute("SELECT manifest_json FROM batches WHERE batch_id=?", (manifest["batch_id"],)).fetchone()
        if not stored or stored[0] != canonical(frozen):
            raise ValueError("The destination catalogue does not contain the frozen batch")
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or c.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Destination catalogue integrity check failed")
        backup = backup_catalogue(c, database)
        missing = []
        try:
            with c:
                db.set_path_settings(c, root, old_root)
                for row in c.execute("SELECT artifact_id FROM processing_artifacts ORDER BY artifact_id"):
                    try:
                        db.location(c, row["artifact_id"])
                    except FileNotFoundError as error:
                        missing.append(str(error))
                write_json(staging, {**manifest, "runtime": portable})
            os.replace(staging, manifest_path)
        finally:
            staging.unlink(missing_ok=True)
    unresolved = [ref[len(UNMAPPED):] for ref in portable.get("plugins", {}).values() if ref.startswith(UNMAPPED)]
    return {"status": "adopted", "batch_id": manifest["batch_id"], "manifest": str(manifest_path),
            "database_backup": str(backup), "unverified_artifacts": missing, "unmapped_plugins": unresolved}
