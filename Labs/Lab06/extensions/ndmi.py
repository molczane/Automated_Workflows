"""Sentinel-2 NDMI from calibrated B8A and B11 surface reflectance.

Method: https://www.usgs.gov/landsat-missions/normalized-difference-moisture-index
"""

import numpy as np

from eo_processing.products import ProductResult, normalized_difference


class NDMI:
    name = "ndmi"
    version = "1.0.0"
    required_bands = ("nir08", "swir16")
    output_roles = ("index", "low_ndmi")
    primary_role = "index"
    nominal_range = (-1.0, 1.0)
    default_parameters = {"epsilon": 1e-6, "low_ndmi_cutoff": 0.30}

    def calculate(self, bands, valid, parameters, pixel_area_m2):
        nir = bands["nir08"]
        swir = bands["swir16"]
        eligible = valid & np.isfinite(nir) & np.isfinite(swir) & (nir >= 0) & (swir >= 0)

        index = np.full(valid.shape, np.nan, dtype="float32")
        index[eligible] = normalized_difference(nir[eligible], swir[eligible], parameters["epsilon"])

        observed = np.isfinite(index)
        observed_values = index[observed]
        below_cutoff = observed_values < parameters["low_ndmi_cutoff"]
        low_ndmi = np.full_like(index, np.nan)
        low_ndmi[observed] = below_cutoff

        observed_count = observed_values.size
        low_count = int(np.count_nonzero(below_cutoff))
        return ProductResult(
            {"index": index, "low_ndmi": low_ndmi},
            {
                "median_ndmi": float(np.median(observed_values)) if observed_count else None,
                "low_ndmi_fraction": low_count / observed_count if observed_count else None,
                "observed_area_m2": float(observed_count * pixel_area_m2),
                "low_ndmi_area_m2": float(low_count * pixel_area_m2),
            },
        )


PRODUCT = NDMI()
