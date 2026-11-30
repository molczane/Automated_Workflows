"""Assess and plot pair products without repeating SAR processing."""
import csv
from html import escape
import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.plot import plotting_extent
from rasterio.warp import transform, transform_bounds

from . import database as db
from .audit import finish_operation, start_operation
from .common import canonical, now
from .insar import POLICY, load, qc_policy, verified_attempt
from .insar_backends import read_map


def within(box, grid):
    w, s, e, n = box
    x, y = transform("EPSG:4326", grid["crs"], [w, e, e, w, w], [s, s, n, n, s])
    polygon = {"type": "Polygon", "coordinates": [list(zip(x, y))]}
    return geometry_mask([polygon], out_shape=(grid["height"], grid["width"]),
                         transform=grid["transform"], invert=True)


def calculate(paths, spec, policy):
    coherence, grid = read_map(paths["coherence"])
    los, _ = read_map(paths["los_displacement"])
    labels, _ = read_map(paths["connected_components"])
    region = within(spec["aoi_bbox"], grid)
    eligible = region & (coherence >= policy["minimum_coherence"]) & np.isfinite(los) & (labels > 0)
    seam_pixels = 0
    if "seam_mask" in paths:
        seam, _ = read_map(paths["seam_mask"])
        seam_pixels = int(np.count_nonzero(region & (seam > 0)))
        eligible &= seam != 1
    local = within(policy["reference_bbox"], grid) & eligible
    dominant, reference = None, None
    if local.any():
        ids, counts = np.unique(labels[local].astype("int64"), return_counts=True)
        dominant = int(ids[counts.argmax()])
    ref_pixels = 0
    mask = eligible & (labels == dominant) if dominant is not None else np.zeros(eligible.shape, dtype=bool)
    if mask.any():
        ref_values = los[local & mask]
        ref_pixels = ref_values.size
        reference = float(np.median(ref_values))
    pixels = int(mask.sum())
    total = int(region.sum())
    outcome, reason = "accepted", "Coverage meets the recorded rule. Inspect the phase and transect."
    if not pixels:
        outcome, reason = "rejected", "No usable pixels in the reference area and its connected component"
    elif pixels / total < policy["minimum_valid_fraction"]:
        outcome, reason = "rejected", "Coverage below the threshold after applying the coherence mask and reference component"
    elif ref_pixels < 10:
        outcome, reason = "review", "Fewer than ten usable reference pixels"
    metrics = {"aoi_pixels_on_output_grid": total, "valid_pixels": pixels, "valid_fraction": pixels / total if total else 0.0,
               "seam_excluded_pixels": seam_pixels, "reference_pixels": ref_pixels,
               "component": dominant, "reference_m": reference}
    referenced = np.where(mask, los - reference, np.nan) if reference is not None else np.full(los.shape, np.nan)
    return outcome, reason, metrics, referenced, grid


def assess(path, minimum_coherence=None, minimum_valid_fraction=None):
    manifest, member, runtime = load(path)
    overrides = {k: v for k, v in {"minimum_coherence": minimum_coherence,
                                    "minimum_valid_fraction": minimum_valid_fraction}.items() if v is not None}
    policy = qc_policy({**manifest["frozen"]["qc"], **overrides})
    database = runtime["database"]
    with db.writer_lock(database), db.connect(database) as c:
        attempt = verified_attempt(c, member["request_id"])
        if attempt is None:
            raise ValueError("Run the prepared pair successfully before assessing it")
        row, _, paths = attempt
        outcome, reason, metrics, _, _ = calculate(paths, member["spec"], policy)
        op = start_operation(c, manifest, "assess", {"policy_version": POLICY, "policy": policy, "overrides": overrides})
        with c:
            inserted = c.execute(
                "INSERT INTO scientific_qc_assessments "
                "(request_id,attempt_id,assessed_at,policy_version,policy_json,outcome,reason,metrics_json) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (member["request_id"], row["attempt_id"], now(), POLICY, canonical(policy), outcome, reason, canonical(metrics)),
            )
            result = {"assessment_id": inserted.lastrowid, "attempt_id": row["attempt_id"], "outcome": outcome,
                      "reason": reason, "policy": policy, "metrics": metrics, "processing_attempts_started": 0}
            finish_operation(c, op, result)
    return result


def status(path):
    _, member, runtime = load(path)
    with db.connect(runtime["database"], readonly=True) as c:
        rows = [dict(r) for r in c.execute("SELECT attempt_id,status,stage,started_at,finished_at,log_path,error_message "
                                          "FROM processing_attempts WHERE request_id=? ORDER BY started_at",
                                          (member["request_id"],))]
    return {"request_id": member["request_id"], "backend": member["spec"]["backend"],
            "pair": member["spec"]["pair"], "attempts": rows}


def assessed(path):
    manifest, member, runtime = load(path)
    with db.connect(runtime["database"], readonly=True) as c:
        evidence = verified_attempt(c, member["request_id"])
        if evidence is None:
            raise ValueError("A report needs verified output files")
        row, receipt, paths = evidence
        history = list(c.execute("SELECT policy_json,outcome,reason FROM scientific_qc_assessments "
                                 "WHERE attempt_id=? ORDER BY assessment_id DESC", (row["attempt_id"],)))
    operations_match = ("minimum_coherence", "minimum_valid_fraction")
    planned = manifest["frozen"]["qc"]
    for entry in history:
        policy = json.loads(entry["policy_json"])
        if all(policy[key] == value for key, value in planned.items() if key not in operations_match):
            return member["spec"], row, receipt, paths, policy
    raise ValueError("Run assess before report for this AOI reference and transect")


def transect(dist_grid, values, endpoints):
    lons, lats = np.linspace(*endpoints, num=300).T
    x, y = transform("EPSG:4326", dist_grid["crs"], lons.tolist(), lats.tolist())
    east, north = transform("EPSG:4326", "EPSG:32634", lons.tolist(), lats.tolist())
    distance = np.r_[0, np.hypot(np.diff(east), np.diff(north)).cumsum()] / 1000
    rows, cols = rasterio.transform.rowcol(dist_grid["transform"], x, y)
    rows, cols = np.asarray(rows), np.asarray(cols)
    valid = (rows >= 0) & (rows < values.shape[0]) & (cols >= 0) & (cols < values.shape[1])
    sampled = np.full(distance.shape, np.nan)
    sampled[valid] = 1000 * values[rows[valid], cols[valid]]
    return x, y, lons, lats, distance, sampled


def report(path, output, compare=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=True)
    cases = [assessed(p) for p in [path, compare] if p]
    if len(cases) == 2:
        first, second = cases
        if (first[0]["pair"] != second[0]["pair"] or first[0]["aoi_bbox"] != second[0]["aoi_bbox"]
                or any(first[4][k] != second[4][k] for k in ("reference_bbox", "transect", "minimum_coherence"))):
            raise ValueError("Compare the same pair, AOI, reference area, transect and coherence threshold")
    fig, axes = plt.subplots(len(cases), 3, squeeze=False, figsize=(13, 4 * len(cases)), layout="constrained")
    profile_fig, profile_ax = plt.subplots(figsize=(10, 3.8), layout="constrained")
    blocks = []
    comparison_csv = []
    for index, (spec, attempt, receipt, paths, policy) in enumerate(cases):
        outcome, reason, metrics, referenced, grid = calculate(paths, spec, policy)
        title = "SNAP" if spec["backend"] == "snap" else "ASF bursts"
        x, y, lon, lat, km, mm = transect(grid, referenced, policy["transect"])
        profile_ax.plot(km, mm, label=title)
        comparison_csv.append((title, km, lon, lat, mm))
        for axis, role, cmap, low, high, name in zip(
            axes[index], ("wrapped_phase", "coherence", "los_displacement"),
            ("twilight", "gray", "RdBu"), (-np.pi, 0, -90), (np.pi, 1, 90),
            ("Wrapped phase (rad)", "Coherence", "Relative LOS (mm)"),
        ):
            values, _ = read_map(paths[role]) if role != "los_displacement" else (referenced * 1000, grid)
            image = axis.imshow(values, extent=plotting_extent(values, grid["transform"]),
                                cmap=cmap, vmin=low, vmax=high, interpolation="nearest")
            axis.plot(x, y, color="#e5a52e", lw=1)
            w, s, e, n = transform_bounds("EPSG:4326", grid["crs"], *spec["aoi_bbox"])
            axis.set(xlim=(w, e), ylim=(s, n), title=f"{title} · {name}")
            axis.tick_params(labelbottom=False, labelleft=False, length=0)
            fig.colorbar(image, ax=axis, shrink=0.72)
        stamps = f"{spec['pair']['reference']} to {spec['pair']['secondary']} · {receipt['baseline_days']} days"
        stages = "".join(
            f"<tr><td>{escape(stage['stage'] + (' · ' + stage['acquisition'] if stage.get('acquisition') else ''))}</td><td>{escape(stage['state'])}</td><td>{stage['seconds']:.2f}</td></tr>"
            for stage in receipt["stages"]
        )
        cached = "".join(f"<li>{escape(item)}</li>" for stage in receipt["stages"] for item in stage.get("reused", []))
        cache_list = f"<details><summary>Reused geocoded bursts</summary><ul>{cached}</ul></details>" if cached else ""
        files = "".join(f"<li><a href='{p.as_uri()}'>{escape(role)}</a></li>" for role, p in paths.items())
        blocks.append(f"""<section><h2>{title}</h2><p>{stamps}</p><p>{escape(outcome)}. {escape(reason)}</p>
        <p>Attempt {escape(attempt['attempt_id'])}. Coherence at least {policy['minimum_coherence']:g}.
        Usable AOI fraction {metrics['valid_fraction']:.1%}. Reference pixels {metrics['reference_pixels']}.
        Unwrapping component {escape(str(metrics['component']))}. Excluded seam pixels {metrics['seam_excluded_pixels']}.</p>
        <table><thead><tr><th>Stage</th><th>State</th><th>Seconds</th></tr></thead><tbody>{stages}</tbody></table>
        {cache_list}<details><summary>GeoTIFF outputs and log</summary><ul>{files}
        <li><a href='{Path(attempt['log_path']).as_uri()}'>Attempt log</a></li></ul></details></section>""")
    profile_ax.set(xlabel="Distance along the same geographic transect (km)", ylabel="LOS relative to reference (mm)")
    profile_ax.grid(alpha=0.22)
    profile_ax.legend()
    fig.savefig(directory / "maps.png", dpi=145)
    profile_fig.savefig(directory / "transect.png", dpi=145)
    plt.close(fig)
    plt.close(profile_fig)
    with (directory / "transect.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("route", "distance_km", "longitude", "latitude", "referenced_los_mm"))
        for title, distances, lons, lats, values in comparison_csv:
            writer.writerows((title, km, lon, lat, mm if np.isfinite(mm) else "")
                             for km, lon, lat, mm in zip(distances, lons, lats, values))
    index_path = directory / "index.html"
    index_path.write_text(
        """<!doctype html><html lang="en"><meta charset="utf-8"><title>Katowice InSAR</title>
        <style>body{font:16px system-ui;background:#f4f5f1;color:#172824;max-width:1150px;margin:2rem auto;padding:0 1rem}
        img{max-width:100%}th,td{text-align:left;padding:.45rem .8rem;border-bottom:1px solid #c7d2cd}
        section{padding:1rem 0}a{color:#12544c}</style><h1>Katowice InSAR</h1>
        <p>Positive displacement is toward the sensor. The reference area sets the relative zero.
        Gaps in the transect mark samples excluded by coherence or connected component coverage.</p>
        <img src="maps.png" alt="Wrapped phase, coherence and relative LOS maps with transect">
        <img src="transect.png" alt="Relative LOS displacement along the transect">
        <p><a href="transect.csv">Transect samples</a></p>""" + "\n".join(blocks) + "</html>\n",
        encoding="utf-8",
    )
    return {"report": str(index_path.resolve()), "routes": len(cases)}
