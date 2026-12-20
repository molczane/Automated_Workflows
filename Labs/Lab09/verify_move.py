"""Verify the copied Lab 09 results and compare both native water thresholds."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np

from compare_runs import compare, load_case
from eo_processing.common import file_hash, read_json


ATTEMPTS = """
SELECT a.attempt_id, json_extract(r.normalized_json, '$.parameters.threshold') AS threshold,
       a.status, q.outcome AS qc
FROM processing_attempts AS a
JOIN processing_requests AS r USING (request_id)
LEFT JOIN latest_scientific_qc AS q USING (attempt_id)
ORDER BY a.started_at
"""


def catalogue(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError(f"Catalogue integrity failure in {path}")
        return [dict(row) for row in db.execute(ATTEMPTS)]


def verify(root, comparison):
    # Recheck the copied reports, raster tags and checksums against the pre-move comparison.
    native, container = root / "native", root / "container"
    current = compare(native, container)
    current["grid"]["shape"] = list(current["grid"]["shape"])
    current["grid"]["affine"] = list(current["grid"]["affine"])
    if not current["agreement"] or current != read_json(comparison):
        raise ValueError("The moved runs differ from the original comparison")
    runtime = read_json(container / "batch.json")["runtime"]
    db = (container / runtime["project_root"] / runtime["database"]).resolve()
    if db != (root / "container.sqlite").resolve():
        raise ValueError("The moved manifest does not reference its local catalogue")
    attempt = current["attempt_ids"][1]
    rows = catalogue(db)
    if len(rows) != 1 or rows[0]["attempt_id"] != attempt:
        raise ValueError("Could not verify the original container attempt")

    for directory in (container / "report", container / "report_moved"):
        member, = read_json(directory / "report.json")["members"]
        if member["state"] != "complete" or member["result"]["attempt_id"] != attempt:
            raise ValueError("The copied and regenerated reports must reference the original result")
        producer = next(a for a in member["attempts"] if a["attempt_id"] == attempt)
        log = (directory / producer["log_path"]).resolve()
        if not log.is_relative_to(container.resolve()):
            raise ValueError("The log points outside the moved container workspace")
        if json.loads(log.read_text().splitlines()[-1])["attempt_id"] != attempt:
            raise ValueError("The local log does not match the producing attempt")

    sql_rows = catalogue(root / "native.sqlite")
    summaries = []
    for folder in (native, root / "threshold"):
        spec, producing_id, qc, metrics, rasters = load_case(folder)
        threshold = spec["parameters"].pop("threshold")
        index, valid, water = (rasters[role][-1] for role in ("index", "valid_mask", "water"))
        observed = valid == 1
        np.testing.assert_array_equal(np.isfinite(index), observed)
        np.testing.assert_array_equal(np.isfinite(water), observed)
        np.testing.assert_array_equal(water[observed], index[observed] > threshold)
        if folder == native:
            baseline_spec, baseline_threshold = spec, threshold
            original_index, original_valid, original_water = index, valid, water
        else:
            if spec != baseline_spec or threshold <= baseline_threshold:
                raise ValueError("Only the threshold should change, and it should increase")
            np.testing.assert_array_equal(index, original_index)
            np.testing.assert_array_equal(valid, original_valid)
        count = int((water == 1).sum())
        area = count * metrics["pixel_area_m2"]
        product = metrics["product_metrics"]
        if count != product["candidate_water_pixels"] or area != product["candidate_water_area_m2"]:
            raise ValueError("Water metrics disagree with the output raster")
        summaries.append({"attempt_id": producing_id, "threshold": threshold, "qc": qc["outcome"],
                          "usable_pixels": int(observed.sum()), "candidate_pixels": count, "area_m2": area})

    if [(r["attempt_id"], r["threshold"], r["qc"]) for r in sql_rows if r["status"] == "succeeded"] != [
        (r["attempt_id"], r["threshold"], r["qc"]) for r in summaries
    ]:
        raise ValueError("Native catalogue and reported results disagree")
    return {
        "moved_container": {"attempt_id": attempt, "root_from_manifest": runtime["project_root"],
                            "database_from_root": runtime["database"], "log_sha256": file_hash(log)},
        "integrity": "Both catalogues OK, no foreign key violations",
        "native_sql": sql_rows,
        "native_results": summaries,
        "index_and_valid_mask_identical": True,
        "pixels_excluded_by_higher_threshold": int(((original_water == 1) & (water == 0)).sum()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("moved", type=Path)
    parser.add_argument("comparison", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.moved, args.comparison), indent=2))
