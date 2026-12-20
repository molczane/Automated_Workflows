"""Check two independently produced Lab 09 MNDWI workspaces."""
import argparse
import json
from pathlib import Path

import numpy as np
import rasterio

from eo_processing.common import file_hash, read_json


ROLES = ("index", "valid_mask", "water")
INDEX_TOLERANCE = 1e-6


def load_case(workspace):
    member, = read_json(workspace / "batch.json")["frozen"]["members"]
    report_dir = workspace / "report"
    report = read_json(report_dir / "report.json")
    row, = report["members"]
    if report.get("path_base") != "report_directory":
        raise ValueError(f"Generate a report with EO Processing v1.4 in {workspace}")
    if row["request_id"] != member["request_id"] or row["state"] != "complete" or row["qc"] is None:
        raise ValueError(f"Run, assess and report the same completed batch in {workspace}")
    science = {key: value for key, value in member["spec"].items() if key != "environment"}
    result = row["result"]
    if set(result["paths"]) != set(ROLES):
        raise ValueError(f"Expected MNDWI index, validity and water rasters in {workspace}")
    rasters = {}
    for role in ROLES:
        path = report_dir / result["paths"][role]
        receipt = result["receipt"]["layers"][role]
        if file_hash(path) != receipt["sha256"]:
            raise ValueError(f"Raster checksum differs from the producing receipt: {path}")
        with rasterio.open(path) as src:
            if src.tags().get("ROLE") != role or src.tags().get("ATTEMPT_ID") != result["attempt_id"]:
                raise ValueError(f"Raster tags differ from the report: {path}")
            rasters[role] = (src.shape, str(src.crs), tuple(src.transform), src.dtypes[0], src.nodata, src.read(1))
    return science, result["attempt_id"], row["qc"], result["receipt"]["metrics"], rasters


def compare(native, container):
    science_a, attempt_a, qc_a, metrics_a, a = load_case(native)
    science_b, attempt_b, qc_b, metrics_b, b = load_case(container)
    if science_a != science_b:
        raise ValueError("The workspaces use different inputs, grids or science settings")
    if attempt_a == attempt_b:
        raise ValueError("Start two independent runs. Both reports reference the same producing attempt.")
    if json.loads(qc_a["policy_json"]) != json.loads(qc_b["policy_json"]):
        raise ValueError("Assess both runs with the same QC policy")

    layers = {}
    for role in ROLES:
        first, second = a[role], b[role]
        if first[:4] != second[:4] or not all(v is not None and np.isnan(v) for v in (first[4], second[4])):
            raise ValueError(f"{role} differs in grid, data type or NoData definition")
        values_a, values_b = first[-1], second[-1]
        nodata_differences = int(np.count_nonzero(np.isnan(values_a) != np.isnan(values_b)))
        common = np.isfinite(values_a) & np.isfinite(values_b)
        difference = np.abs(values_a[common].astype("float64") - values_b[common])
        tolerance = INDEX_TOLERANCE if role == "index" else 0.0
        layers[role] = {
            "nodata_differences": nodata_differences,
            "common_finite_pixels": int(common.sum()),
            "absolute_tolerance": tolerance,
            "maximum_absolute_difference": float(difference.max()) if difference.size else None,
            "pixels_over_tolerance": int(np.count_nonzero(difference > tolerance)),
        }
    valid_counts = [int(np.count_nonzero(rasters["valid_mask"][-1] == 1)) for rasters in (a, b)]
    valid_metric_ok = valid_counts == [metrics_a["valid_pixels"], metrics_b["valid_pixels"]]
    qc_matches = qc_a["outcome"] == qc_b["outcome"]
    passed = (all(valid_counts) and valid_counts[0] == valid_counts[1] and valid_metric_ok
              and layers["index"]["common_finite_pixels"] == valid_counts[0]
              and qc_matches
              and all(layer["nodata_differences"] == layer["pixels_over_tolerance"] == 0
                      for layer in layers.values()))
    return {
        "agreement": bool(passed),
        "attempt_ids": [attempt_a, attempt_b],
        "grid": {"shape": a["index"][0], "crs": a["index"][1], "affine": a["index"][2][:6]},
        "valid_pixels": valid_counts,
        "candidate_water_pixels": [metrics["product_metrics"]["candidate_water_pixels"] for metrics in (metrics_a, metrics_b)],
        "qc_outcomes": [qc_a["outcome"], qc_b["outcome"]],
        "layers": layers,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("container", type=Path)
    args = parser.parse_args()
    result = compare(args.native, args.container)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["agreement"] else 1)
