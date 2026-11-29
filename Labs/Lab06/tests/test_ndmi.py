from pathlib import Path
import unittest

import numpy as np

from eo_processing.preparation import validate_result
from eo_processing.products import load_product, parameters_for


PLUGIN = Path(__file__).resolve().parents[1] / "extensions" / "ndmi.py"


class NDMITests(unittest.TestCase):
    def setUp(self):
        self.product, _ = load_product("ndmi", PLUGIN)

    def test_hand_calculated_index_and_cutoff_sensitivity(self):
        # DN 5000 and 3000 become 0.40 and 0.20 with scale 0.0001 and offset -0.1.
        # The resulting NDMI is 1/3. Swapping the bands gives -1/3.
        bands = {
            "nir08": np.array([[0.40, 0.20, 0.25]], dtype="float32"),
            "swir16": np.array([[0.20, 0.40, 0.25]], dtype="float32"),
        }
        valid = np.ones((1, 3), dtype=bool)
        baseline = self.product.calculate(bands, valid, parameters_for(self.product, {}), 400)
        higher = self.product.calculate(
            bands, valid, parameters_for(self.product, {"low_ndmi_cutoff": 0.45}), 400
        )

        np.testing.assert_allclose(baseline.layers["index"], [[1 / 3, -1 / 3, 0]])
        np.testing.assert_array_equal(baseline.layers["index"], higher.layers["index"])
        np.testing.assert_array_equal(baseline.layers["low_ndmi"], [[0, 1, 1]])
        np.testing.assert_array_equal(higher.layers["low_ndmi"], [[1, 1, 1]])
        self.assertEqual(baseline.metrics, {
            "median_ndmi": 0.0,
            "low_ndmi_fraction": 2 / 3,
            "observed_area_m2": 1200.0,
            "low_ndmi_area_m2": 800.0,
        })
        self.assertEqual(higher.metrics["low_ndmi_fraction"], 1.0)
        self.assertEqual(higher.metrics["low_ndmi_area_m2"], 1200.0)

    def test_a_pixel_at_the_cutoff_is_observed_but_not_low(self):
        # (0.75 - 0.25) / (0.75 + 0.25) is exactly 0.5.
        bands = {"nir08": np.array([[0.75]]), "swir16": np.array([[0.25]])}
        parameters = parameters_for(self.product, {"low_ndmi_cutoff": 0.5})
        result = self.product.calculate(bands, np.array([[True]]), parameters, 400)
        np.testing.assert_array_equal(result.layers["index"], [[0.5]])
        np.testing.assert_array_equal(result.layers["low_ndmi"], [[0]])

    def test_invalid_pixels_remain_unknown_in_both_layers(self):
        bands = {
            "nir08": np.array([[0.4, -0.1, 0.4, np.nan, np.inf], [0, 4e-7, 1e-6, 2e-6, 0]]),
            "swir16": np.array([[0.2, 0.2, -0.1, 0.2, np.inf], [0, 4e-7, 0, 0, 0.5]]),
        }
        # The first pixel has usable reflectance but was excluded by preparation.
        valid = np.ones((2, 5), dtype=bool)
        valid[0, 0] = False
        expected_valid = np.array([[False] * 5, [False, False, False, True, True]])
        with np.errstate(invalid="raise", divide="raise"):
            result = self.product.calculate(bands, valid, parameters_for(self.product, {}), 400)

        for layer in result.layers.values():
            np.testing.assert_array_equal(np.isfinite(layer), expected_valid)
        np.testing.assert_array_equal(result.layers["index"][expected_valid], [1, -1])
        np.testing.assert_array_equal(result.layers["low_ndmi"][expected_valid], [0, 1])
        np.testing.assert_array_equal(
            validate_result(result, self.product, valid, np.ones_like(valid)), expected_valid
        )
        self.assertEqual(result.metrics["observed_area_m2"], 800.0)
        self.assertEqual(result.metrics["low_ndmi_area_m2"], 400.0)

    def test_all_unknown_pixels_have_no_summary_statistics(self):
        bands = {"nir08": np.array([[0.4]]), "swir16": np.array([[0.2]])}
        result = self.product.calculate(bands, np.array([[False]]), parameters_for(self.product, {}), 400)

        self.assertTrue(all(np.isnan(layer).all() for layer in result.layers.values()))
        self.assertEqual(result.metrics, {
            "median_ndmi": None,
            "low_ndmi_fraction": None,
            "observed_area_m2": 0.0,
            "low_ndmi_area_m2": 0.0,
        })
