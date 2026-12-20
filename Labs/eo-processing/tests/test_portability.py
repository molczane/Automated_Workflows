"""Location tests. The Lab 09 data and comparison use a real Sentinel-2 scene."""
import json
from pathlib import Path, PureWindowsPath
import shutil
import sys
from urllib.parse import unquote

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_bounds

from eo_processing import database as db, insar, insar_report, planning
from eo_processing.common import file_hash, read_json, write_json
from eo_processing.portability import adopt
from eo_processing.qc import assess
from eo_processing.reporting import report, status
from eo_processing.runner import run

CONFIGS = Path(__file__).resolve().parents[1] / "config"


def project(root, bundle):
    shutil.copytree(bundle, root / "inputs")
    catalogue = root / "state" / "catalogue.sqlite"
    db.initialize(catalogue, root)
    db.register_bundle(catalogue, root / "inputs")
    (root / "plugin.py").write_text(
        "from eo_processing.products import MNDWI\n"
        "class River(MNDWI):\n    name = 'river'\n"
        "PRODUCT = River()\n", encoding="utf-8")
    config = root / "batch_config.json"
    write_json(config, {
        "database": "state/catalogue.sqlite", "workspace": "work/reference", "max_attempts": 2,
        "jobs": [{"member_id": "river", "item_id": "S2_TEST_20250605",
                  "aoi_bbox": [19.91, 50.04, 19.94, 50.06], "product": "river", "plugin": "plugin.py"}],
    })
    manifest = root / "work" / "reference" / "batch.json"
    planning.freeze(config, manifest)
    return manifest


def test_prepared_project_moves_and_shares_history(tmp_path, optical_bundle, monkeypatch):
    old = tmp_path / "original"
    moved = tmp_path / "Moved project #1"
    manifest = project(old, optical_bundle).relative_to(old)
    frozen = read_json(old / manifest)
    assert frozen["runtime"]["plugins"]["river"] == "plugin.py"
    assert frozen["runtime"]["database"] == "state/catalogue.sqlite"
    old.rename(moved)
    monkeypatch.chdir(tmp_path)
    assert read_json(moved / manifest) == frozen
    monkeypatch.setenv("EO_PROCESSING_IMAGE_ID", "sha256:test")
    first = run(moved / manifest)["launched_attempts"][0]
    assess(moved / manifest)
    directory = moved / "work" / "report with spaces"
    report(moved / manifest, directory)
    data = read_json(directory / "report.json")
    assert data["path_base"] == "report_directory"
    evidence = data["members"][0]["result"]
    index = directory / evidence["paths"]["index"]
    assert file_hash(index) == evidence["receipt"]["layers"]["index"]["sha256"]
    html = (directory / "index.html").read_text(encoding="utf-8")
    assert evidence["paths"]["index"] in unquote(html)
    assert "file://" not in html
    copy = tmp_path / "Another location"
    moved.rename(copy)
    assert status(copy / manifest)["members"][0]["result"]["attempt_id"] == first
    assert (copy / directory.relative_to(moved) / evidence["paths"]["index"]).is_file()
    config = read_json(copy / "batch_config.json")
    config["jobs"][0]["parameters"] = {"threshold": 0.2}
    config["workspace"] = "work/new"
    write_json(copy / "batch_config.json", config)
    next_manifest = copy / "work" / "new" / "batch.json"
    planning.freeze(copy / "batch_config.json", next_manifest)
    assert len(run(next_manifest)["launched_attempts"]) == 1
    with db.connect(copy / "state" / "catalogue.sqlite", readonly=True) as connection:
        attempts = connection.execute("SELECT * FROM processing_attempts ORDER BY started_at").fetchall()
        assert len(attempts) == 2
        assert attempts[0]["attempt_id"] == first
        assert attempts[0]["log_path"].startswith("work/reference/logs/")
        assert json.loads(attempts[0]["environment_json"])["container_image"] == "sha256:test"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert not old.exists() and not moved.exists()


def test_moved_project_refuses_corrupt_and_missing_input(tmp_path, optical_bundle, monkeypatch):
    old = tmp_path / "old"
    manifest = project(old, optical_bundle).relative_to(old)
    copied = tmp_path / "copy"
    shutil.copytree(old, copied)
    member = read_json(copied / manifest)["frozen"]["members"][0]
    artifact_id = member["spec"]["inputs"]["green"]["artifact_id"]
    catalogue = copied / "state" / "catalogue.sqlite"
    with db.connect(catalogue, readonly=True) as c:
        managed = db.location(c, artifact_id)
    clean = old / managed.relative_to(copied)
    managed.write_bytes(b"corrupt")
    assert status(copied / manifest)["members"][0]["state"] == "blocked"
    with pytest.raises(ValueError, match="Size or SHA-256"):
        db.relink(catalogue, artifact_id, managed)
    managed.unlink()
    assert status(copied / manifest)["members"][0]["state"] == "blocked"
    alternative = copied / "separate" / clean.name
    alternative.parent.mkdir()
    shutil.copyfile(clean, alternative)
    db.relink(catalogue, artifact_id, alternative)
    assert status(copied / manifest)["members"][0]["state"] == "ready"
    before = planning.environment()
    monkeypatch.setattr(planning, "environment", lambda: {**before, "system": "another system"})
    with pytest.raises(ValueError, match="processing runtime changed"):
        run(copied / manifest)


@pytest.mark.parametrize("windows", [False, True])
def test_adopt_legacy_copy_preserves_frozen_and_history(tmp_path, optical_bundle, windows):
    original = tmp_path / "original"
    manifest = project(original, optical_bundle)
    producing = run(manifest)["launched_attempts"][0]
    assess(manifest)
    copied = tmp_path / "legacy copy"
    shutil.copytree(original, copied)
    relative = manifest.relative_to(original)
    manifest = copied / relative
    data = read_json(manifest)
    root = PureWindowsPath("C:/Old Research") if windows else original

    def old_path(relative_path):
        return str(root.joinpath(relative_path))

    runtime = data["runtime"]
    data["runtime"] = {"database": old_path(runtime["database"]), "workspace": old_path(runtime["workspace"]),
                       "plugins": {"river": old_path(runtime["plugins"]["river"])},
                       "original_config": runtime["original_config"]}
    write_json(manifest, data)
    catalogue = copied / runtime["database"]
    with db.connect(catalogue) as c, c:
        for table in ("artifact_locations", "processing_artifact_locations"):
            for row in c.execute(f"SELECT location_id,local_path FROM {table}").fetchall():
                c.execute(f"UPDATE {table} SET local_path=? WHERE location_id=?",
                          (old_path(row["local_path"]), row["location_id"]))
        for row in c.execute("SELECT * FROM processing_attempts").fetchall():
            c.execute("UPDATE processing_attempts SET temp_path=?,final_path=?,log_path=? WHERE attempt_id=?",
                      (old_path(row["temp_path"]), old_path(row["final_path"]), old_path(row["log_path"]), row["attempt_id"]))
        c.execute("DROP TABLE catalogue_path_settings")
    with pytest.raises(ValueError, match="Use adopt"):
        status(manifest)
    result = adopt(manifest, str(root), copied)
    assert Path(result["database_backup"]).is_file()
    assert result["unverified_artifacts"] == []
    assert read_json(manifest)["frozen"] == data["frozen"]
    member = status(manifest)["members"][0]
    assert member["result"]["attempt_id"] == producing
    assert member["qc"]["outcome"] == "accepted"
    assert Path(member["attempts"][0]["log_path"]).is_relative_to(copied)
    assert adopt(manifest, str(root), copied)["status"] == "already_portable"


def test_snap_report_after_move_without_tools(tmp_path, monkeypatch):
    root = tmp_path / "sar"
    root.mkdir()
    case = read_json(CONFIGS / "sentinel1_snap.json")
    case["slc_dir"] = "slcs"
    case["snap"].update(gpt=sys.executable, snaphu=sys.executable)
    write_json(root / "pair.json", case)
    inventory = read_json(CONFIGS / case["inventory"])
    write_json(root / case["inventory"], inventory)
    (root / "slcs").mkdir()
    for parent in {row["parent"] for row in inventory}:
        (root / "slcs" / (parent + ".zip")).write_bytes(parent.encode())

    monkeypatch.setattr(insar, "snap_environment", lambda parameters: {"test": 1})

    def backend(spec, inputs, output, cache, log):
        layers = {"wrapped_phase": 0.2, "unwrapped_phase": -0.2, "coherence": 0.8,
                  "connected_components": 1}
        files = {}
        for role, value in layers.items():
            path = output / (role + ".tif")
            with rasterio.open(path, "w", driver="GTiff", width=30, height=30, count=1, dtype="float32",
                               crs="EPSG:4326", transform=from_bounds(*spec["aoi_bbox"], 30, 30)) as raster:
                raster.write(np.full((30, 30), value, dtype="float32"), 1)
            files[role] = str(path)
        return {"products": files, "stages": [{"stage": "test", "state": "ran", "seconds": 0.0}], "sources": []}

    monkeypatch.setattr(insar, "snap", backend)
    insar.prepare(root / "pair.json", root / "work", project_root=root)
    attempt = insar.run(root / "work" / "batch.json")
    assert attempt["complete"]
    moved = tmp_path / "SAR project moved"
    root.rename(moved)
    manifest = moved / "work" / "batch.json"
    assert insar_report.assess(manifest)["attempt_id"] == attempt["attempt_id"]
    output = moved / "report"
    insar_report.report(manifest, output)
    html = (output / "index.html").read_text(encoding="utf-8")
    assert "file://" not in html and "../work/outputs/" in html and "../work/logs/" in html
