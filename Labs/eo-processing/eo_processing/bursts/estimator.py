"""Local complex cross products and wrapped phase."""

from math import ceil

import numpy as np
from scipy.ndimage import uniform_filter

CONVENTION = "reference * conj(secondary)"
PHASE_NODATA = -9999.0
COHERENCE_NODATA = -9999.0
PHASE_LIMIT = np.nextafter(np.float32(np.pi), np.float32(0))
PHASE_TOLERANCE = 1e-12


def valid_complex(values: np.ndarray) -> np.ndarray:
    return np.isfinite(values) & (values != 0)


def wrap_phase(values):
    return (values + np.pi) % (2 * np.pi) - np.pi


def phase_float32(values: np.ndarray) -> np.ndarray:
    return np.clip(wrap_phase(values), -PHASE_LIMIT, PHASE_LIMIT).astype(np.float32)


def _mean(values: np.ndarray, window: int) -> np.ndarray:
    return uniform_filter(values, size=window, mode="constant", cval=0.0)


def sample_coverage(valid: np.ndarray, window: int, minimum_fraction: float):
    samples = np.rint(_mean(valid.astype(np.float64), window) * window ** 2)
    minimum = max(3 if window > 1 else 1, ceil(minimum_fraction * window ** 2))
    return valid & (samples >= minimum), samples


def local_pair(a: np.ndarray, b: np.ndarray, valid: np.ndarray, samples: np.ndarray, window: int):
    """Return a complex mean and coherence with identical sample support."""
    p = np.where(valid, a, 0).astype(np.complex128)
    q = np.where(valid, b, 0).astype(np.complex128)
    product = p * q.conj()
    cross = _mean(product.real, window) + 1j * _mean(product.imag, window)
    first_power = _mean(p.real ** 2 + p.imag ** 2, window).clip(min=0)
    second_power = _mean(q.real ** 2 + q.imag ** 2, window).clip(min=0)
    normalizer = np.sqrt(first_power * second_power)

    coherence = np.full(normalizer.shape, np.nan, dtype=np.float64)
    np.divide(np.abs(cross), normalizer, out=coherence, where=normalizer > 0)
    average = np.zeros(cross.shape, dtype=np.complex128)
    np.divide(cross * window ** 2, samples, out=average, where=samples > 0)
    return average, coherence.clip(0, 1)
