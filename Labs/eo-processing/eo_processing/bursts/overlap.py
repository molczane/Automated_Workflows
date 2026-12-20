"""Compare the two burst interferograms within their common overlap."""

from dataclasses import dataclass
from math import atan2, hypot
from pathlib import Path

import numpy as np
from rasterio.windows import Window

from .estimator import (
    PHASE_NODATA,
    PHASE_TOLERANCE,
    local_pair,
    phase_float32,
    sample_coverage,
    valid_complex,
    wrap_phase,
)
from .rasters import (
    Grid,
    PlacedBurst,
    expanded,
    intersection,
    output_raster,
    relative_slice,
)


@dataclass
class Circle:
    pixels: int = 0
    real: float = 0.0
    imag: float = 0.0

    def add(self, angles: np.ndarray):
        self.pixels += angles.size
        self.real += float(np.cos(angles).sum())
        self.imag += float(np.sin(angles).sum())

    def metrics(self) -> dict:
        resultant = min(1.0, hypot(self.real, self.imag) / self.pixels) if self.pixels else 0.0
        mean = float(wrap_phase(atan2(self.imag, self.real))) if resultant > PHASE_TOLERANCE else None
        return {"pixels": self.pixels, "mean_rad": mean, "resultant_length": resultant}


def inspect_overlap(path: Path, grid: Grid, bursts: list[str], reference: dict[str, PlacedBurst],
                    secondary: dict[str, PlacedBurst], processing: dict, settings: dict, tags: dict) -> dict:
    result = {"status": "masked", "mask_seam_windows": True, "secondary_rotation_rad": 0.0,
              "reason": "Windows that cross the seam are masked", "raster": None}
    if len(bursts) == 1:
        return {**result, "status": "single_burst", "reason": "Only one burst selected"}
    if set(reference) != set(bursts) or set(secondary) != set(bursts):
        return {**result, "status": "unavailable", "reason": "One of the two bursts is absent on a requested date"}
    a, b = bursts
    sources = (reference[a], secondary[a], reference[b], secondary[b])
    overlap = Window(0, 0, grid.width, grid.height)
    for source in sources:
        overlap = intersection(overlap, source.footprint)
        if overlap is None:
            return {**result, "status": "unavailable", "reason": "No shared footprint in the AOI"}

    width = max(5, processing["window"])
    radius = width // 2
    along_columns = overlap.width * grid.transform.a >= overlap.height * abs(grid.transform.e)
    split = int(overlap.col_off + overlap.width // 2 if along_columns else overlap.row_off + overlap.height // 2)
    all_pixels, fit, heldout = Circle(), Circle(), Circle()
    convention = f"phase({a}) - phase({b})"
    with output_raster(path, grid, "float32", PHASE_NODATA, "Burst overlap phase difference", "rad",
                       {**tags, "difference": convention, "window_pixels": width}) as dst:
        for _, block in dst.block_windows(1):
            output = np.full((int(block.height), int(block.width)), PHASE_NODATA, dtype=np.float32)
            common = intersection(block, overlap)
            if common is not None:
                halo = expanded(common, radius)
                ref_a, sec_a, ref_b, sec_b = (source.read(halo) for source in sources)
                valid = valid_complex(ref_a) & valid_complex(sec_a) & valid_complex(ref_b) & valid_complex(sec_b)
                use, counts = sample_coverage(valid, width, processing["min_valid_fraction"])
                if use.any():
                    pair_a, coh_a = local_pair(ref_a, sec_a, valid, counts, width)
                    pair_b, coh_b = local_pair(ref_b, sec_b, valid, counts, width)
                    floor = settings["min_overlap_coherence"]
                    use &= (coh_a >= floor) & (coh_b >= floor) & (coh_a > PHASE_TOLERANCE) & (coh_b > PHASE_TOLERANCE)
                    center = relative_slice(common, halo)
                    keep = use[center]
                    angle = wrap_phase(np.angle(pair_a[center]) - np.angle(pair_b[center]))
                    region = output[relative_slice(common, block)]
                    region[keep] = phase_float32(angle[keep])

                    all_pixels.add(angle[keep])
                    if along_columns:
                        positions = np.arange(common.col_off, common.col_off + common.width)[None, :]
                    else:
                        positions = np.arange(common.row_off, common.row_off + common.height)[:, None]
                    # Leave a full window between the analysis centers of the two halves.
                    fit.add(angle[keep & (positions < split - radius)])
                    heldout.add(angle[keep & (positions >= split + radius)])
            dst.write(output, 1, window=block)

    first, second = fit.metrics(), heldout.metrics()
    candidate, validation_angle = first["mean_rad"], second["mean_rad"]
    residual = (float(wrap_phase(validation_angle - candidate))
                if candidate is not None and validation_angle is not None else None)
    result.update({"raster": path.name, "convention": convention, "qa_window_pixels": width,
                   "overlap": all_pixels.metrics(), "fit_half": first, "heldout_half": second,
                   "split_axis": "column" if along_columns else "row", "split_pixel": split,
                   "heldout_residual_rad": residual})
    if settings["mode"] != "align":
        return result
    failure = None
    if min(fit.pixels, heldout.pixels) < settings["min_overlap_pixels_per_half"]:
        failure = "Insufficient coherence-qualified pixels in one or both overlap halves"
    elif (candidate is None or residual is None or
          min(first["resultant_length"], second["resultant_length"]) < settings["min_overlap_resultant"]):
        failure = "Overlap phase differences are too dispersed to fit a constant"
    elif abs(residual) > settings["max_heldout_residual_rad"]:
        failure = "A constant fitted on one half did not agree with the held-out half"
    if failure:
        return {**result, "status": "rejected", "reason": failure}

    # A negative rotation of the secondary samples adds the fitted angle to their interferogram.
    return {**result, "status": "aligned", "reason": "Constant offset passed the spatial holdout check",
            "mask_seam_windows": False, "shifted_burst": b,
            "secondary_rotation_rad": -candidate, "interferogram_offset_rad": candidate}
