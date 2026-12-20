"""Build both complex mosaics using one burst ownership map."""

from pathlib import Path

import numpy as np
from rasterio.windows import Window
from scipy.ndimage import binary_fill_holes, distance_transform_edt

from .estimator import valid_complex
from .rasters import (
    INVALID,
    Grid,
    PlacedBurst,
    blocks,
    intersection,
    output_raster,
    relative_slice,
)


def ownership(grid: Grid, bursts: list[str], reference: dict[str, PlacedBurst],
              secondary: dict[str, PlacedBurst]) -> np.ndarray:
    shape = (grid.height, grid.width)
    source_ids = np.zeros(shape, dtype=np.uint8)
    best = np.zeros(shape, dtype=np.float64)
    extent = Window(0, 0, grid.width, grid.height)
    for number, ident in enumerate(bursts, 1):
        burst = reference.get(ident) or secondary[ident]
        footprint = burst.footprint
        hit = intersection(extent, footprint)
        if hit is None:
            continue
        # Compute distance on the native burst, including areas outside the AOI.
        width, height = int(footprint.width), int(footprint.height)
        support = np.zeros((height, width), dtype=bool)
        for window in blocks(Window(0, 0, width, height), 512):
            support[window.toslices()] = valid_complex(burst.raster.read(window))
        coverage = binary_fill_holes(support)
        spacing = (abs(grid.transform.e), grid.transform.a)
        distance = distance_transform_edt(np.pad(coverage, 1), sampling=spacing)[1:-1, 1:-1]
        chip = distance[relative_slice(hit, footprint)]
        target = hit.toslices()
        replace = chip > best[target]
        best[target][replace] = chip[replace]
        source_ids[target][replace] = number
    return source_ids


def write_source_map(path: Path, grid: Grid, owners: np.ndarray, bursts: list[str], tags: dict) -> None:
    labels = {f"burst_{number}": ident for number, ident in enumerate(bursts, 1)}
    with output_raster(path, grid, "uint8", 0, "Burst ownership for both dates", tags={**tags, **labels}) as dst:
        for _, window in dst.block_windows(1):
            dst.write(owners[window.toslices()], 1, window=window)


def write_mosaic(path: Path, grid: Grid, owners: np.ndarray, bursts: list[str], sources: dict[str, PlacedBurst],
                 date: str, tags: dict, shifted_burst: str | None = None, rotation_rad: float = 0.0) -> dict:
    counts = dict.fromkeys(bursts, 0)
    rotation = np.complex64(np.exp(1j * rotation_rad))
    metadata = {**tags, "acquisition_date": date, "source_map": "burst_source.tif",
                "phase_rotation_rad": rotation_rad}
    if shifted_burst:
        metadata["phase_rotated_burst"] = shifted_burst
    with output_raster(path, grid, "complex64", np.nan, "Stitched geocoded complex samples", tags=metadata) as dst:
        for _, window in dst.block_windows(1):
            labels = owners[window.toslices()]
            output = np.full(labels.shape, INVALID, dtype=np.complex64)
            for number, ident in enumerate(bursts, 1):
                if ident not in sources or not (labels == number).any():
                    continue
                pixels = sources[ident].read(window)
                keep = (labels == number) & valid_complex(pixels)
                selected = pixels[keep]
                if ident == shifted_burst:
                    selected = selected * rotation
                    if not np.isfinite(selected).all():
                        raise ValueError("Rotated samples exceed the complex64 range")
                output[keep] = selected
                counts[ident] += int(keep.sum())
            dst.write(output, 1, window=window)
    return counts
