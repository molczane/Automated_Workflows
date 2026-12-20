"""Exercise the installed workflow commands with controlled catalogue responses."""
from collections import Counter
import json
from pathlib import Path
import shutil

import pytest

from eo_processing import acquisition, database
from eo_processing.cli import main
from eo_processing.common import read_json, write_json

ROOT = Path(__file__).resolve().parents[1]


def test_configured_batch_records_science_and_policy(tmp_path, optical_bundle, monkeypatch, capsys):
    config = read_json(ROOT / "config/sentinel2_optical.json")
    config["processing"]["parameters"]["threshold"] = 0.17
    config["processing"]["preparation"]["minimum_input_coverage"] = 0.985
    config["qc"]["minimum_valid_fraction"] = 0.7
    config["qc"]["outside_nominal_fraction_review"] = 0.03
    config_path = tmp_path / "config.json"
    write_json(config_path, config)
    rows = [read_json(file) for file in sorted(optical_bundle.glob("S2*.json"))]
    items = {row["id"]: row for row in rows}
    candidates = [{"id": row["id"], "datetime": row["properties"]["datetime"]} for row in rows]
    expected = [row["id"] for row in sorted(candidates, key=lambda row: row["datetime"], reverse=True)[:2]]
    monkeypatch.setattr(acquisition, "search", lambda *a: {"items": candidates, "limit_reached": False})
    monkeypatch.setattr(acquisition, "get_json", lambda url: items[url.rsplit("/", 1)[-1]])

    def fixture_transport(config_path, destination):
        selection = read_json(config_path)
        assert selection["item_ids"] == expected
        assert selection["bands"] == ["green", "swir16", "scl"]
        receipt = read_json(optical_bundle / "manifest.json")
        receipt["members"] = [
            member for member in receipt["members"]
            if member["item_file"].removesuffix(".json") in expected and member["aoi_name"] == "river"
        ]
        receipt["transfers"] = []
        destination.mkdir()
        bytes_read = 0
        for member in receipt["members"]:
            shutil.copyfile(optical_bundle / member["item_file"], destination / member["item_file"])
            member["bands"] = {band: member["bands"][band] for band in selection["bands"]}
            for entry in member["bands"].values():
                shutil.copyfile(optical_bundle / entry["file"], destination / entry["file"])
                bytes_read += entry["size_bytes"]
        write_json(destination / "manifest.json", receipt)
        return {"bundle": str(destination), "members": 2, "network_bytes": bytes_read}

    monkeypatch.setattr(acquisition, "acquire", fixture_transport)
    workspace = tmp_path / "workspace"
    catalogue = tmp_path / "workspace-catalogue.sqlite"
    database.initialize(catalogue)

    def invoke(*argv):
        main(list(argv))
        return json.loads(capsys.readouterr().out)

    prep = invoke("prepare", "--config", str(config_path), "--workspace", str(workspace), "--database", str(catalogue))
    assert prep["selected"] == expected and prep["network_bytes"] > 0
    args = ["--manifest", prep["manifest"]]
    first_qc = invoke("assess", *args)
    assert first_qc["policy"] == config["qc"]
    assert all(r["assessment"] == "unavailable" for r in first_qc["assessments"])
    first = invoke("run", *args)
    assert first["complete"] and len(first["launched_attempts"]) == 2
    assert invoke("run", *args)["launched_attempts"] == []
    configured = invoke("assess", *args)
    overridden = invoke("assess", *args, "--minimum-valid-fraction", "0.9")
    assert configured["policy"] == config["qc"]
    assert overridden["policy"] == {**config["qc"], "minimum_valid_fraction": 0.9}
    report = invoke("report", *args, "--out", str(workspace / "report"))
    assert Path(report["html"]).is_file() and report["counts"]["complete"] == 2

    with database.connect(catalogue, readonly=True) as db:
        workflow = db.execute("SELECT * FROM live_workflows WHERE workflow_id=?", (prep["workflow_id"],)).fetchone()
        assert json.loads(workflow["config_json"]) == config
        assert workflow["batch_id"] == prep["batch_id"]
        actual = json.loads(workflow["resolved_config_json"])
        assert actual["discovery"]["interval"].endswith("Z")
        assert actual["acquisition"]["maximum_network_bytes_per_asset"] == acquisition.MAX_BYTES_PER_ASSET
        stages = {row["stage"]: json.loads(row["evidence_json"]) for row in db.execute("SELECT * FROM live_workflow_events")}
        assert set(stages) == {"started", "discovery", "selection", "acquisition", "registration", "prepared"}
        assert stages["acquisition"]["network_bytes"] == prep["network_bytes"]
        spec = json.loads(db.execute("SELECT normalized_json FROM processing_requests LIMIT 1").fetchone()[0])
        assert spec["parameters"]["threshold"] == 0.17
        assert spec["preparation"]["minimum_input_coverage"] == 0.985
        operations = db.execute("SELECT * FROM batch_operations").fetchall()
        assert Counter(row["operation"] for row in operations) == {"assess": 3, "run": 2}
        assert all(row["finished_at"] and row["workflow_id"] == prep["workflow_id"] for row in operations)
        rows = db.execute("SELECT policy_json FROM scientific_qc_assessments ORDER BY assessment_id").fetchall()
        assert [json.loads(row[0])["minimum_valid_fraction"] for row in rows] == [0.7, 0.7, 0.9, 0.9]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_discovery_failure_stays_in_catalogue(tmp_path, monkeypatch, capsys):
    workspace = tmp_path / "failed-workspace"

    def timeout(*args):
        raise TimeoutError("catalogue unavailable")

    monkeypatch.setattr(acquisition, "search", timeout)
    with pytest.raises(SystemExit) as error:
        main(["prepare", "--config", str(ROOT / "config/sentinel2_optical.json"), "--workspace", str(workspace)])
    assert error.value.code == 1
    assert "catalogue unavailable" in capsys.readouterr().err
    assert not (workspace / "batch.json").exists()
    assert not (workspace / "inputs").exists()
    with database.connect(workspace / "catalogue.sqlite", readonly=True) as db:
        row = db.execute("SELECT batch_id,config_json FROM live_workflows").fetchone()
        assert row["batch_id"] is None and json.loads(row["config_json"])["discovery"]["scene_count"] == 2
        failure = db.execute("SELECT evidence_json FROM live_workflow_events WHERE stage='failed'").fetchone()
        assert json.loads(failure[0])["during"] == "discovery"
