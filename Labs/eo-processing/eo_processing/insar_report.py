"""Assess and plot pair products without repeating SAR processing."""
import csv
from enum import IntEnum
from html import escape
import json
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Geod
from rasterio.features import geometry_mask
from rasterio.plot import plotting_extent
from rasterio.warp import transform, transform_bounds

from . import database as db
from .audit import finish_operation, start_operation
from .common import canonical, now, read_json
from .insar import POLICY, bounding_box, load, qc_policy, verified_attempt
from .insar_backends import read_map
from .paths import report_href


WGS84 = Geod(ellps="WGS84")


class SampleStatus(IntEnum):
    VALID = 0
    OUTSIDE_RASTER = 1
    OUTSIDE_AOI = 2
    NO_UNWRAPPED_LOS = 3
    NO_COHERENCE = 4
    BELOW_COHERENCE_THRESHOLD = 5
    BURST_SEAM = 6
    NO_REFERENCE_COMPONENT = 7
    DIFFERENT_COMPONENT = 8


def within(box, grid):
    w, s, e, n = box
    x, y = transform("EPSG:4326", grid["crs"], [w, e, e, w, w], [s, s, n, n, s])
    polygon = {"type": "Polygon", "coordinates": [list(zip(x, y))]}
    return geometry_mask([polygon], out_shape=(grid["height"], grid["width"]),
                         transform=grid["transform"], invert=True)


def calculate(paths, spec, policy, *, include_sample_status=False):
    coherence, grid = read_map(paths["coherence"])
    los, _ = read_map(paths["los_displacement"])
    labels, _ = read_map(paths["connected_components"])
    region = within(spec["aoi_bbox"], grid)
    has_los = np.isfinite(los) & (labels > 0)
    eligible = region & (coherence >= policy["minimum_coherence"]) & has_los
    seam = None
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
    sample_status = None
    if include_sample_status:
        sample_status = np.full(region.shape, SampleStatus.OUTSIDE_AOI, dtype="uint8")
        sample_status[region] = SampleStatus.NO_UNWRAPPED_LOS
        sample_status[region & has_los] = SampleStatus.BELOW_COHERENCE_THRESHOLD
        sample_status[region & has_los & np.isnan(coherence)] = SampleStatus.NO_COHERENCE
        if seam is not None:
            sample_status[region & (seam == 1)] = SampleStatus.BURST_SEAM
        sample_status[eligible] = (SampleStatus.NO_REFERENCE_COMPONENT if dominant is None
                                   else SampleStatus.DIFFERENT_COMPONENT)
        sample_status[mask] = SampleStatus.VALID
    return outcome, reason, metrics, referenced, grid, sample_status


def analysis_settings(manifest, member, config_path, overrides=None):
    spec = member["spec"]
    defaults = manifest["frozen"]["qc"]
    overrides = overrides or {}
    if config_path is None:
        return spec, qc_policy({**defaults, **overrides})

    config = read_json(config_path)
    if not isinstance(config, dict) or not {"aoi_bbox", "reference_bbox", "transect"} <= config.keys():
        raise ValueError("An InSAR analysis config needs aoi_bbox, reference_bbox and transect")
    aoi = bounding_box(config.pop("aoi_bbox"))
    policy = qc_policy({**defaults, **config, **overrides})
    w, s, e, n = aoi
    original_w, original_s, original_e, original_n = spec["aoi_bbox"]
    if not (original_w <= w < e <= original_e and original_s <= s < n <= original_n):
        raise ValueError("The analysis AOI must fit inside the original processing AOI")
    rw, rs, re, rn = policy["reference_bbox"]
    if not (w <= rw < re <= e and s <= rs < rn <= n):
        raise ValueError("The reference box must fit inside the analysis AOI")
    if not all(w <= lon <= e and s <= lat <= n for lon, lat in policy["transect"]):
        raise ValueError("The transect endpoints must lie inside the analysis AOI")
    return {**spec, "aoi_bbox": aoi}, {**policy, "analysis_aoi_bbox": aoi}


def assess(path, minimum_coherence=None, minimum_valid_fraction=None, *, analysis_config=None):
    manifest, member, runtime = load(path)
    overrides = {k: v for k, v in {"minimum_coherence": minimum_coherence,
                                    "minimum_valid_fraction": minimum_valid_fraction}.items() if v is not None}
    spec, policy = analysis_settings(manifest, member, analysis_config, overrides)
    database = runtime["database"]
    with db.writer_lock(database), db.connect(database) as c:
        attempt = verified_attempt(c, member["request_id"])
        if attempt is None:
            raise ValueError("Run the prepared pair successfully before assessing it")
        row, _, paths = attempt
        outcome, reason, metrics, _, _, _ = calculate(paths, spec, policy)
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
        rows = [{**dict(r), "log_path": db.attempt_log(c, r)} for r in c.execute("SELECT attempt_id,status,stage,started_at,finished_at,log_path,error_message "
                                          "FROM processing_attempts WHERE request_id=? ORDER BY started_at",
                                          (member["request_id"],))]
    return {"request_id": member["request_id"], "backend": member["spec"]["backend"],
            "pair": member["spec"]["pair"], "attempts": rows}


def assessed(path, analysis_config=None):
    manifest, member, runtime = load(path)
    spec, planned = analysis_settings(manifest, member, analysis_config)
    with db.connect(runtime["database"], readonly=True) as c:
        evidence = verified_attempt(c, member["request_id"])
        if evidence is None:
            raise ValueError("A report needs verified output files")
        row, receipt, paths = evidence
        history = list(c.execute("SELECT policy_json,outcome,reason FROM scientific_qc_assessments "
                                 "WHERE attempt_id=? ORDER BY assessment_id DESC", (row["attempt_id"],)))
    geometry_fields = ("analysis_aoi_bbox", "reference_bbox", "transect")
    for entry in history:
        policy = json.loads(entry["policy_json"])
        if all(policy.get(key) == planned.get(key) for key in geometry_fields):
            return spec, row, receipt, paths, policy
    raise ValueError("Run assess before report for this AOI reference and transect")


def transect(dist_grid, values, endpoints, sample_status):
    lons, lats = np.linspace(*endpoints, num=300).T
    x, y = transform("EPSG:4326", dist_grid["crs"], lons.tolist(), lats.tolist())
    _, _, segment_metres = WGS84.inv(lons[:-1], lats[:-1], lons[1:], lats[1:])
    distance = np.r_[0, segment_metres.cumsum()] / 1000
    rows, cols = rasterio.transform.rowcol(dist_grid["transform"], x, y)
    rows, cols = np.asarray(rows), np.asarray(cols)
    inside = (rows >= 0) & (rows < values.shape[0]) & (cols >= 0) & (cols < values.shape[1])
    sampled = np.full(distance.shape, np.nan)
    sampled[inside] = 1000 * values[rows[inside], cols[inside]]
    status = np.full(distance.shape, SampleStatus.OUTSIDE_RASTER, dtype="uint8")
    status[inside] = sample_status[rows[inside], cols[inside]]
    return np.asarray(x), np.asarray(y), lons, lats, distance, sampled, status


def report(path, output, compare=None, *, analysis_config=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    directory = Path(output).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    cases = [assessed(p, analysis_config) for p in [path, compare] if p]
    if len(cases) == 2:
        first, second = cases
        if (first[0]["pair"] != second[0]["pair"] or first[0]["aoi_bbox"] != second[0]["aoi_bbox"]
                or any(first[4][k] != second[4][k] for k in ("reference_bbox", "transect", "minimum_coherence"))):
            raise ValueError("Compare the same pair, AOI, reference area, transect and coherence threshold")
    fig, axes = plt.subplots(len(cases), 3, squeeze=False, figsize=(13, 4 * len(cases)), layout="constrained")
    profile_fig, profile_ax = plt.subplots(figsize=(10, 3.8), layout="constrained")
    blocks = []
    comparison_csv = []
    sample_counts = []
    for index, (spec, attempt, receipt, paths, policy) in enumerate(cases):
        outcome, reason, metrics, referenced, grid, sample_status = calculate(
            paths, spec, policy, include_sample_status=True,
        )
        title = "SNAP" if spec["backend"] == "snap" else "ASF bursts"
        x, y, lon, lat, km, mm, status = transect(grid, referenced, policy["transect"], sample_status)
        valid = np.isfinite(mm)
        count = int(valid.sum())
        sample_counts.append({"route": title, "valid": count, "total": int(mm.size)})
        if count:
            profile_ax.plot(km, mm, marker=".", markersize=4, lw=1, label=f"{title} ({count}/{mm.size})")
        comparison_csv.append((title, km, lon, lat, mm, status))
        exclusions = ", ".join(
            f"{number} {SampleStatus(code).name.lower().replace('_', ' ')}"
            for code, number in zip(*np.unique(status[~valid], return_counts=True))
        )
        profile_summary = f"{count} of {mm.size} transect samples have referenced LOS values."
        if exclusions:
            profile_summary += f" Excluded samples ({exclusions})."
        for axis, role, cmap, low, high, name in zip(
            axes[index], ("wrapped_phase", "coherence", "los_displacement"),
            ("twilight", "gray", "RdBu"), (-np.pi, 0, -90), (np.pi, 1, 90),
            ("Wrapped phase (rad)", "Coherence", "Relative LOS (mm)"),
        ):
            values, _ = read_map(paths[role]) if role != "los_displacement" else (referenced * 1000, grid)
            image = axis.imshow(values, extent=plotting_extent(values, grid["transform"]),
                                cmap=cmap, vmin=low, vmax=high, interpolation="nearest")
            axis.plot(x, y, color="#e5a52e", lw=1)
            if role == "los_displacement" and count:
                axis.plot(x[valid], y[valid], linestyle="none", marker=".", markersize=3, color="#137c71")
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
        files = "".join(f"<li><a href='{escape(report_href(p, directory))}'>{escape(role)}</a></li>" for role, p in paths.items())
        if attempt["log_path"] and Path(attempt["log_path"]).is_file():
            files += f"<li><a href='{escape(report_href(attempt['log_path'], directory))}'>Attempt log</a></li>"
        blocks.append(f"""<section><h2>{title}</h2><p>{stamps}</p><p>{escape(outcome)}. {escape(reason)}</p>
        <p>Attempt {escape(attempt['attempt_id'])}. Coherence at least {policy['minimum_coherence']:g}.
        Usable AOI fraction {metrics['valid_fraction']:.1%}. Reference pixels {metrics['reference_pixels']}.
        Unwrapping component {escape(str(metrics['component']))}. Excluded seam pixels {metrics['seam_excluded_pixels']}.</p>
        <p>{escape(profile_summary)}</p>
        <table><thead><tr><th>Stage</th><th>State</th><th>Seconds</th></tr></thead><tbody>{stages}</tbody></table>
        {cache_list}<details><summary>GeoTIFF outputs and log</summary><ul>{files}</ul></details></section>""")
    profile_ax.set(xlabel="Distance along the same geographic transect (km)", ylabel="LOS relative to reference (mm)")
    profile_ax.set_xlim(0, max(distances[-1] for _, distances, *_ in comparison_csv))
    profile_ax.grid(alpha=0.22)
    if profile_ax.lines:
        profile_ax.legend()
    else:
        profile_ax.set_yticks([])
        profile_ax.text(0.5, 0.5, "No valid LOS samples along this transect",
                        transform=profile_ax.transAxes, ha="center", va="center")
    fig.savefig(directory / "maps.png", dpi=145)
    profile_fig.savefig(directory / "transect.png", dpi=145)
    plt.close(fig)
    plt.close(profile_fig)
    with (directory / "transect.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("route", "distance_km", "longitude", "latitude", "referenced_los_mm", "sample_status"))
        for title, distances, lons, lats, values, statuses in comparison_csv:
            writer.writerows((title, km, lon, lat, mm if np.isfinite(mm) else "", SampleStatus(status).name.lower())
                             for km, lon, lat, mm, status in zip(distances, lons, lats, values, statuses))
    index_path = directory / "index.html"
    index_path.write_text(
        """<!doctype html><html lang="en"><meta charset="utf-8"><title>Sentinel-1 InSAR</title>
        <style>body{font:16px system-ui;background:#f4f5f1;color:#172824;max-width:1150px;margin:2rem auto;padding:0 1rem}
        img{max-width:100%}th,td{text-align:left;padding:.45rem .8rem;border-bottom:1px solid #c7d2cd}
        section{padding:1rem 0}a{color:#12544c}</style><h1>Sentinel-1 InSAR</h1>
        <p>Positive displacement is toward the sensor. The reference area sets the relative zero.
        Green dots on the LOS map mark valid transect samples. The table of samples gives a reason
        for each missing value in the profile.</p>
        <img src="maps.png" alt="Wrapped phase, coherence and relative LOS maps with transect">
        <img src="transect.png" alt="Relative LOS displacement along the transect">
        <p><a href="transect.csv">Transect samples</a></p>""" + "\n".join(blocks) + "</html>\n",
        encoding="utf-8",
    )
    return {"report": str(index_path.resolve()), "routes": len(cases), "transect_samples": sample_counts}
