"""Read native complex imagery on its original map grid."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from math import ceil, floor, isclose
from pathlib import Path

import h5py
import numpy as np
import rasterio
from affine import Affine
from rasterio.crs import CRS
from rasterio.warp import transform_bounds
from rasterio.windows import Window

INVALID = complex(float("nan"), float("nan"))
PIXEL_TOLERANCE = 1e-5


def snap(value: float) -> float:
    nearest = round(value)
    return nearest if isclose(value, nearest, abs_tol=PIXEL_TOLERANCE, rel_tol=0) else value


@dataclass(frozen=True)
class Grid:
    crs: CRS
    transform: Affine
    width: int
    height: int

    def __post_init__(self):
        t = self.transform
        if (not self.crs or not np.isfinite(tuple(t)).all() or t.b or t.d or
                t.a <= 0 or t.e >= 0 or self.width < 1 or self.height < 1):
            raise ValueError("Complex imagery must have a north up georeferenced grid")

    def cover(self, bbox, pad: int = 0) -> Window:
        west, south, east, north = transform_bounds("EPSG:4326", self.crs, *bbox, densify_pts=41)
        left, top = ~self.transform * (west, north)
        right, bottom = ~self.transform * (east, south)
        if not np.isfinite([left, top, right, bottom]).all() or left >= right or top >= bottom:
            raise ValueError("The AOI could not be represented as a rectangle in the input CRS")
        col, row = floor(snap(left)) - pad, floor(snap(top)) - pad
        return Window(col, row, ceil(snap(right)) + pad - col, ceil(snap(bottom)) + pad - row)

    def crop(self, window: Window) -> Grid:
        t = self.transform * Affine.translation(window.col_off, window.row_off)
        return Grid(self.crs, t, int(window.width), int(window.height))

    def offset_on(self, target: Grid) -> tuple[int, int]:
        a, b = self.transform, target.transform
        if (self.crs != target.crs or
                abs(a.a / b.a - 1) * self.width > PIXEL_TOLERANCE or
                abs(a.e / b.e - 1) * self.height > PIXEL_TOLERANCE):
            raise ValueError("CRS or pixel spacing differs")
        col, row = snap((a.c - b.c) / b.a), snap((a.f - b.f) / b.e)
        if col != int(col) or row != int(row):
            raise ValueError("Origins differ by a fraction of a pixel")
        return int(col), int(row)

    def metadata(self) -> dict:
        return {"crs": self.crs.to_string(), "transform": list(self.transform)[:6],
                "width": self.width, "height": self.height}


def intersection(left: Window, right: Window) -> Window | None:
    col, row = max(left.col_off, right.col_off), max(left.row_off, right.row_off)
    end_col = min(left.col_off + left.width, right.col_off + right.width)
    end_row = min(left.row_off + left.height, right.row_off + right.height)
    if col >= end_col or row >= end_row:
        return None
    return Window(col, row, end_col - col, end_row - row)


def h5_grid(dataset: h5py.Dataset) -> Grid:
    group = dataset.parent
    x_name, y_name, dx_name, dy_name = "x_coordinates", "y_coordinates", "x_spacing", "y_spacing"
    if dataset.ndim != 2:
        raise ValueError(f"{dataset.name} needs two raster dimensions")
    height, width = dataset.shape
    x, y = group[x_name][:], group[y_name][:]
    if x.shape != (width,) or y.shape != (height,) or min(width, height) < 1:
        raise ValueError(f"{dataset.name} has inconsistent raster coordinates")
    dx = float(group[dx_name][()]) if dx_name in group else float(x[1] - x[0]) if width > 1 else None
    dy = float(group[dy_name][()]) if dy_name in group else float(y[1] - y[0]) if height > 1 else None
    if dx is None or dy is None:
        raise ValueError(f"{dataset.name} lacks pixel spacing")
    for coords, step in ((x, dx), (y, dy)):
        if (not np.isfinite(coords).all() or
                not np.allclose(coords, coords[0] + step * np.arange(coords.size),
                                rtol=0, atol=abs(step) * PIXEL_TOLERANCE)):
            raise ValueError(f"{dataset.name} lacks uniformly spaced coordinates")
    transform = Affine(dx, 0, x[0] - dx / 2, 0, dy, y[0] - dy / 2)
    return Grid(CRS.from_epsg(int(group["projection"][()])), transform, width, height)


class NativeComplexRaster:
    def __init__(self, dataset: h5py.Dataset):
        dtype = dataset.dtype
        if dtype.kind != "c" and not (
            dtype.names == ("r", "i") and all(dtype[field].kind == "f" for field in dtype.names)
        ):
            raise ValueError(f"{dataset.name} must contain complex samples, found {dtype}")
        self.dataset = dataset
        self.grid = h5_grid(dataset)
        self.fill = dataset.attrs.get("_FillValue", dataset.attrs.get("missing_value"))
        if self.fill is None and dataset.id.get_create_plist().fill_value_defined() == h5py.h5d.FILL_VALUE_USER_DEFINED:
            self.fill = dataset.fillvalue

    def read(self, window: Window) -> np.ndarray:
        row, col = window.toslices()
        pixels = self.dataset[row, col]
        if pixels.dtype.kind != "c":
            converted = np.empty(pixels.shape, dtype=np.complex64)
            converted.real, converted.imag = pixels["r"], pixels["i"]
            pixels = converted
        else:
            pixels = pixels.astype(np.complex64, copy=False)
        if self.fill is not None and np.asarray(self.fill).size == 1:
            fill = np.asarray(self.fill).reshape(()).item()
            if isinstance(fill, tuple) and len(fill) == 2:
                fill = complex(*fill)
            pixels[pixels == fill] = INVALID
        return pixels


class TiffComplexRaster:
    def __init__(self, dataset):
        if dataset.count != 1 or not dataset.dtypes[0].startswith("complex"):
            raise ValueError("Expected a single band complex GeoTIFF")
        self.dataset = dataset
        self.grid = Grid(dataset.crs, dataset.transform, dataset.width, dataset.height)

    def read(self, window: Window) -> np.ndarray:
        values = self.dataset.read(1, window=window, masked=True).astype(np.complex64)
        return values.filled(INVALID)


@contextmanager
def open_complex(path: Path, subdataset: str = ""):
    if path.suffix.lower() in (".h5", ".hdf5"):
        if not subdataset:
            raise ValueError(f"{path}: specify the HDF5 subdataset")
        with h5py.File(path, "r") as container:
            if subdataset not in container:
                raise ValueError(f"{path}: missing complex subdataset {subdataset}")
            yield NativeComplexRaster(container[subdataset])
    elif path.suffix.lower() in (".tif", ".tiff") and not subdataset:
        with rasterio.open(path) as dataset:
            yield TiffComplexRaster(dataset)
    else:
        raise ValueError(f"{path}: expected a complex GeoTIFF or a COMPASS HDF5")


def read_on_grid(raster, offset: tuple[int, int], window: Window) -> np.ndarray:
    col, row = offset
    chip = intersection(window, Window(col, row, raster.grid.width, raster.grid.height))
    pixels = np.full((int(window.height), int(window.width)), INVALID, dtype=np.complex64)
    if chip is not None:
        source = Window(chip.col_off - col, chip.row_off - row, chip.width, chip.height)
        local = Window(chip.col_off - window.col_off, chip.row_off - window.row_off, chip.width, chip.height)
        dest_rows, dest_cols = local.toslices()
        pixels[dest_rows, dest_cols] = raster.read(source)
    return pixels


@dataclass(frozen=True)
class PlacedBurst:
    raster: NativeComplexRaster | TiffComplexRaster
    offset: tuple[int, int]

    @property
    def footprint(self) -> Window:
        return Window(*self.offset, self.raster.grid.width, self.raster.grid.height)

    def read(self, window: Window) -> np.ndarray:
        return read_on_grid(self.raster, self.offset, window)


def blocks(window: Window, size: int = 256):
    first_col, first_row = int(window.col_off), int(window.row_off)
    end_col, end_row = int(window.col_off + window.width), int(window.row_off + window.height)
    for row in range(first_row, end_row, size):
        for col in range(first_col, end_col, size):
            yield Window(col, row, min(size, end_col - col), min(size, end_row - row))


def expanded(window: Window, radius: int) -> Window:
    return Window(window.col_off - radius, window.row_off - radius,
                  window.width + 2 * radius, window.height + 2 * radius)


def relative_slice(inner: Window, outer: Window):
    return Window(inner.col_off - outer.col_off, inner.row_off - outer.row_off,
                  inner.width, inner.height).toslices()


def output_raster(path: Path, grid: Grid, dtype: str, nodata, description: str, units=None, tags=None):
    dataset = rasterio.open(
        path, "w", driver="GTiff", width=grid.width, height=grid.height, count=1,
        dtype=dtype, crs=grid.crs, transform=grid.transform, nodata=nodata,
        tiled=True, blockxsize=256, blockysize=256, compress="deflate", BIGTIFF="IF_SAFER",
    )
    try:
        dataset.set_band_description(1, description)
        if units is not None:
            dataset.set_band_unit(1, units)
        if tags:
            dataset.update_tags(**tags)
    except Exception:
        dataset.close()
        raise
    return dataset
