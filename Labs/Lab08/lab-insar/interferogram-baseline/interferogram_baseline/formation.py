"""Form the interferogram from the two completed mosaics."""

from contextlib import ExitStack
from pathlib import Path

import numpy as np
from rasterio.windows import Window
from scipy.ndimage import maximum_filter

from .estimator import (
    COHERENCE_NODATA,
    PHASE_NODATA,
    PHASE_TOLERANCE,
    local_pair,
    phase_float32,
    sample_coverage,
    valid_complex,
)
from .rasters import (
    INVALID,
    Grid,
    expanded,
    intersection,
    open_complex,
    output_raster,
    read_on_grid,
    relative_slice,
)


def form(directory: Path, grid: Grid, owners: np.ndarray, processing: dict, mask_seam: bool, tags: dict) -> dict:
    width = processing["window"]
    radius = width // 2
    extent = Window(0, 0, grid.width, grid.height)
    counts = {"phase_pixels": 0, "coherence_pixels": 0, "seam_window_pixels": 0}
    with ExitStack() as files:
        reference = files.enter_context(open_complex(directory / "reference_cslc.tif"))
        secondary = files.enter_context(open_complex(directory / "secondary_cslc.tif"))
        outputs = [
            ("interferogram.tif", "complex64", np.nan, "Complex interferogram", None),
            ("wrapped_phase.tif", "float32", PHASE_NODATA, "Wrapped interferometric phase", "rad"),
            ("seam_mask.tif", "uint8", 255, "Window intersects both burst ownership regions", None),
        ]
        if width > 1:
            outputs.append(("coherence.tif", "float32", COHERENCE_NODATA, "Local interferometric coherence", "1"))
        metadata = {**tags, "window_pixels": width, "masked_seam_windows": int(mask_seam)}
        writers = [files.enter_context(output_raster(directory / name, grid, dtype, fill, desc, unit, metadata))
                   for name, dtype, fill, desc, unit in outputs]
        for _, block in writers[0].block_windows(1):
            halo = expanded(block, radius)
            left = read_on_grid(reference, (0, 0), halo)
            right = read_on_grid(secondary, (0, 0), halo)
            labels = np.zeros(left.shape, dtype=np.uint8)
            chip = intersection(halo, extent)
            labels[relative_slice(chip, halo)] = owners[chip.toslices()]

            center = relative_slice(block, halo)
            in_first = maximum_filter(labels == 1, size=width, mode="constant", cval=0)[center]
            in_second = maximum_filter(labels == 2, size=width, mode="constant", cval=0)[center]
            inside = labels[center] > 0
            seam = in_first & in_second & inside
            seam_layer = np.where(inside, seam, 255).astype(np.uint8)
            counts["seam_window_pixels"] += int(seam.sum())

            valid = valid_complex(left) & valid_complex(right)
            support, samples = sample_coverage(valid, width, processing["min_valid_fraction"])
            keep = support[center]
            if mask_seam:
                keep &= ~seam
            shape = inside.shape
            interferogram = np.full(shape, INVALID, dtype=np.complex64)
            phases = np.full(shape, PHASE_NODATA, dtype=np.float32)
            quality = np.full(shape, COHERENCE_NODATA, dtype=np.float32)
            if keep.any():
                cross, coherence = local_pair(left, right, valid, samples, width)
                cross, coherence = cross[center], coherence[center]
                usable = keep & np.isfinite(coherence)
                # The complex mean may be exactly zero with good sample coverage.
                phase_valid = usable & (coherence > PHASE_TOLERANCE)
                observed = cross[phase_valid]
                limit = np.finfo(np.float32).max
                if np.any((np.abs(observed.real) > limit) | (np.abs(observed.imag) > limit)):
                    raise ValueError("Interferogram magnitudes exceed complex64; scale the complex inputs")
                interferogram[phase_valid] = observed.astype(np.complex64)
                phases[phase_valid] = phase_float32(np.angle(observed))
                counts["phase_pixels"] += int(phase_valid.sum())
                if width > 1:
                    quality[usable] = coherence[usable]
                    counts["coherence_pixels"] += int(usable.sum())
            for writer, array in zip(writers, (interferogram, phases, seam_layer, quality), strict=False):
                writer.write(array, 1, window=block)
    return counts
