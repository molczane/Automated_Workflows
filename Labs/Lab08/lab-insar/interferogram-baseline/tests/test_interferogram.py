from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import h5py
import numpy as np
import rasterio
import yaml
from rasterio.transform import from_origin

from interferogram_baseline.catalog import discover, selected_catalog
from interferogram_baseline.cli import main
from interferogram_baseline.config import Project, save_project
from interferogram_baseline.estimator import local_pair, sample_coverage
from interferogram_baseline.inputs import file_stamp
from interferogram_baseline.io import atomic_json, digest

FIRST = "124_264944_IW2"
SECOND = "124_264945_IW2"
REF = "2025-11-03"
SEC = "2025-11-09"
WEST, NORTH, STEP = 18.0, 54.6, 0.001
FIRST_PHASE, SECOND_PHASE = 0.35, -0.85


def config(height, width, *, mode="mask", window=5):
    return {"schema_version": 1, "project": {"name": "Test pair"},
            "aoi": {"bbox": [WEST, NORTH - height * STEP, WEST + width * STEP, NORTH]},
            "pair": {"reference": REF, "secondary": SEC},
            "sentinel1": {"track": 124, "direction": "DESCENDING", "swath": "IW2",
                          "polarization": "VV", "burst_ids": [FIRST, SECOND]},
            "quality": {"minimum_free_gb": 0}, "discovery": {"attempts": 1},
            "processing": {"window": window}, "stitch": {"mode": mode}}


def make_tiff(path, values, off):
    rows, cols = values.shape
    transform = from_origin(WEST + off * STEP, NORTH, STEP, STEP)
    with rasterio.open(path, "w", driver="GTiff", count=1, width=cols, height=rows,
                       dtype="complex64", crs="EPSG:4326", transform=transform) as writer:
        writer.write(values.astype("complex64"), 1)


def make_compass(path, values, off, ident, day):
    rows, cols = values.shape
    path.parent.mkdir(parents=True)
    with h5py.File(path, "w") as f:
        g = f.create_group("data")
        g["VV"] = values.astype("complex64")
        g["x_coordinates"] = WEST + (off + np.arange(cols) + 0.5) * STEP
        g["y_coordinates"] = NORTH - (np.arange(rows) + 0.5) * STEP
        g["x_spacing"], g["y_spacing"], g["projection"] = STEP, -STEP, 4326
        identity = f.create_group("identification")
        identity["burst_id"] = "t" + ident.lower()
        identity["track_number"] = 124
        identity["zero_doppler_start_time"] = day + " 05:10:00.000000"
        identity["orbit_pass_direction"] = "descending"
        identity["absolute_orbit_number"] = 30000 if day == REF else 30200
        identity["mission_id"] = "S1A"
        parameters = f.create_group("metadata/processing_information/parameters")
        parameters["topographic_flattening_applied"] = True


class InterferogramTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.root = self.directory / "project"
        self.rasters = self.directory / "rasters"
        self.rasters.mkdir()

    def cli(self, expected, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = main(list(map(str, args)))
        self.assertEqual(result, expected, stderr.getvalue() + stdout.getvalue())
        return stdout.getvalue(), stderr.getvalue()

    def make_pair(self, *, mode="mask", height=60, width=80, off=30, size_a=52,
                  secondary_phase=SECOND_PHASE, omit_second=False):
        save_project(self.root, config(height, width, mode=mode))
        rng = np.random.default_rng(4100)
        ref_a = np.exp(1j * rng.uniform(-np.pi, np.pi, size=(height, size_a)))
        ref_b = np.exp(1j * rng.uniform(-np.pi, np.pi, size=(height, width-off)))
        paths = [
            (FIRST, REF, "ref_a.tif", ref_a, 0),
            (SECOND, REF, "ref_b.tif", ref_b, off),
            (FIRST, SEC, "sec_a.tif", ref_a * np.exp(-1j * FIRST_PHASE), 0),
        ]
        if not omit_second:
            paths.append((SECOND, SEC, "sec_b.tif", ref_b * np.exp(-1j * secondary_phase), off))
        for _, _, name, array, x in paths:
            make_tiff(self.rasters / name, array, x)
        table = self.rasters / "inputs.csv"
        with table.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["burst_id", "date", "path"])
            writer.writerows((burst, day, file) for burst, day, file, _, _ in paths)
        return ("run", "--root", self.root, "--inputs", table)

    def report(self):
        directory = self.root / "products" / f"{REF}_{SEC}"
        current = json.loads((directory / "latest.json").read_text(encoding="utf-8"))
        report = directory / current["report"]
        return report.parent, json.loads(report.read_text(encoding="utf-8"))

    def read(self, directory, name):
        with rasterio.open(directory / name) as dataset:
            return dataset.read(1, masked=True)

    def test_masked_pair_uses_one_seam_at_tile_boundaries(self):
        args = self.make_pair(height=300, width=300, off=242, size_a=270)
        self.cli(0, *args)
        directory, report = self.report()
        self.assertEqual(report["temporal_baseline_days"], 6)
        self.assertEqual(report["overlap"]["status"], "masked")
        owners = self.read(directory, "burst_source.tif")
        seam = self.read(directory, "seam_mask.tif")
        phase = self.read(directory, "wrapped_phase.tif")
        coherence = self.read(directory, "coherence.tif")
        overlap = self.read(directory, "overlap_phase_difference.tif")
        for row in (150, 255, 256):
            self.assertEqual(owners[row, 250], 1)
            self.assertEqual(owners[row, 262], 2)
            self.assertEqual(seam[row, 255], 1)
            self.assertEqual(seam[row, 256], 1)
            self.assertTrue(phase.mask[row, 255:257].all())
            self.assertAlmostEqual(phase[row, 250], FIRST_PHASE, places=6)
            self.assertAlmostEqual(phase[row, 262], SECOND_PHASE, places=6)
            self.assertAlmostEqual(coherence[row, 262], 1, places=6)
            self.assertAlmostEqual(overlap[row, 256], FIRST_PHASE - SECOND_PHASE, places=6)
        with rasterio.open(directory / "wrapped_phase.tif") as raster:
            self.assertEqual(raster.units, ("rad",))
            self.assertEqual(raster.tags()["phase_convention"], "reference * conj(secondary)")
        stamp = (directory / "interferogram.tif").stat().st_mtime_ns
        stdout, _ = self.cli(0, *args)
        self.assertIn("Reusing", stdout)
        self.assertEqual((directory / "interferogram.tif").stat().st_mtime_ns, stamp)

    def test_experimental_alignment_rotates_secondary_before_formation(self):
        args = self.make_pair(mode="align")
        self.cli(0, *args)
        directory, report = self.report()
        qa = report["overlap"]
        self.assertEqual(qa["status"], "aligned")
        self.assertEqual(qa["shifted_burst"], SECOND)
        self.assertAlmostEqual(qa["secondary_rotation_rad"], SECOND_PHASE - FIRST_PHASE, places=6)
        self.assertAlmostEqual(qa["heldout_residual_rad"], 0, places=6)
        phase = self.read(directory, "wrapped_phase.tif")
        seam = self.read(directory, "seam_mask.tif")
        raw_secondary = self.read(self.rasters, "sec_b.tif")
        written = self.read(directory, "secondary_cslc.tif")
        np.testing.assert_allclose(written[30, 55], raw_secondary[30, 25] * np.exp(1j * qa["secondary_rotation_rad"]),
                                   atol=1e-6)
        self.assertEqual(seam[30, 41], 1)
        self.assertFalse(phase.mask[30, 41])
        self.assertAlmostEqual(phase[30, 41], FIRST_PHASE, places=6)
        self.assertAlmostEqual(phase[30, 55], FIRST_PHASE, places=6)

    def test_different_phase_in_holdout_rejects_alignment(self):
        phase_b = np.where(np.arange(60)[:, None] < 30, SECOND_PHASE, SECOND_PHASE + 1.1)
        args = self.make_pair(mode="align", secondary_phase=phase_b)
        self.cli(0, *args)
        directory, report = self.report()
        qa = report["overlap"]
        self.assertEqual(qa["status"], "rejected")
        self.assertEqual(qa["secondary_rotation_rad"], 0)
        self.assertAlmostEqual(abs(qa["heldout_residual_rad"]), 1.1, delta=0.05)
        self.assertTrue(self.read(directory, "wrapped_phase.tif").mask[30, 41])

    def test_holdout_checks_angle_across_the_wrap_boundary(self):
        phase_b = np.where(np.arange(60)[:, None] < 30, FIRST_PHASE - np.pi + 0.05, FIRST_PHASE - np.pi - 0.05)
        args = self.make_pair(mode="align", secondary_phase=phase_b)
        self.cli(0, *args)
        _, report = self.report()
        qa = report["overlap"]
        self.assertEqual(qa["status"], "aligned")
        self.assertAlmostEqual(qa["interferogram_offset_rad"], np.pi - 0.05, places=6)
        self.assertAlmostEqual(qa["heldout_residual_rad"], 0.1, places=6)

    def test_missing_owner_remains_nodata_even_in_overlap(self):
        self.cli(0, *self.make_pair(mode="align", omit_second=True))
        directory, report = self.report()
        self.assertEqual(report["overlap"]["status"], "unavailable")
        self.assertEqual(report["missing_bursts"], {REF: [], SEC: [SECOND]})
        self.assertEqual(self.read(directory, "burst_source.tif")[30, 46], 2)
        self.assertTrue(self.read(directory, "secondary_cslc.tif").mask[30, 46])
        self.assertTrue(self.read(directory, "wrapped_phase.tif").mask[30, 46])
        self.assertAlmostEqual(self.read(directory, "wrapped_phase.tif")[30, 30], FIRST_PHASE, places=6)

    def test_subpixel_mismatch_fails_without_publishing(self):
        args = self.make_pair()
        make_tiff(self.rasters / "sec_b.tif", np.ones((60, 50), dtype=np.complex64), 30.5)
        _, stderr = self.cli(1, *args)
        self.assertIn("fraction of a pixel", stderr)
        self.assertFalse(list(self.root.glob("products/*/latest.json")))

    def test_failed_rebuild_preserves_completed_product(self):
        args = self.make_pair()
        self.cli(0, *args)
        directory, _ = self.report()
        previous = (directory / "report.json").read_bytes()
        with patch("interferogram_baseline.product.form", side_effect=OSError("interrupted write")):
            self.cli(1, *args, "--force")
        self.assertEqual((directory / "report.json").read_bytes(), previous)

    def test_native_hdf5_reuse_and_unaveraged_product(self):
        save_project(self.root, config(60, 80, window=1))
        for burst, width, x, phase in ((FIRST, 52, 0, FIRST_PHASE), (SECOND, 50, 30, SECOND_PHASE)):
            name = "t" + burst.lower()
            for day in (REF, SEC):
                stamp = day.replace("-", "")
                destination = self.rasters / name / stamp / f"{name}_{stamp}.h5"
                angle = 0 if day == REF else -phase
                values = np.full((60, width), 2 * np.exp(1j * angle))
                make_compass(destination, values, x, burst, day)
        self.cli(0, "run", "--root", self.root, "--slc-root", self.rasters)
        directory, report = self.report()
        self.assertNotIn("coherence.tif", report["files"])
        complex_ifg = self.read(directory, "interferogram.tif")
        np.testing.assert_allclose(complex_ifg[30, 20], 4 * np.exp(1j * FIRST_PHASE), atol=1e-6)

    def test_two_exact_catalog_days_and_cached_discovery(self):
        save_project(self.root, config(60, 80))
        project = Project.load(self.root)
        calls = []

        class Result:
            def __init__(self, day):
                self.day = day

            def raise_if_incomplete(self):
                return None

            def geojson(self):
                properties = {"pathNumber": 124, "flightDirection": "DESCENDING", "polarization": "VV",
                              "startTime": self.day + "T05:10:00Z"}
                return {"features": [{"properties": {**properties, "sceneName": burst, "fullBurstID": burst}}
                                     for burst in (FIRST, SECOND)]}

        def search(**query):
            calls.append((query["start"][:10], query["end"][:10]))
            return Result(query["start"][:10])

        with redirect_stdout(io.StringIO()):
            discover(project, search=search)
            discover(project, search=search)
        self.assertEqual(calls, [(REF, REF), (SEC, SEC)])
        report, features = selected_catalog(project)
        self.assertEqual(report["products"], 4)
        self.assertEqual(len(features), 4)

        self.cli(0, "prepare", "--root", self.root)
        for feature in features:
            row = feature["properties"]
            ident, day = row["fullBurstID"], row["startTime"][:10]
            compact, named = day.replace("-", ""), "t" + ident.lower()
            destination = project.paths()["work"] / "gslcs" / named / compact / f"{named}_{compact}.h5"
            width, column = (52, 0) if ident == FIRST else (50, 30)
            make_compass(destination, np.ones((60, width), dtype=np.complex64), column, ident, day)
            atomic_json(destination.with_suffix(".download.json"),
                        {"source": digest(feature), "stamp": file_stamp(destination)})
        self.cli(0, "run", "--root", self.root)
        _, result = self.report()
        self.assertEqual(result["source"]["kind"], "catalog")
        self.assertEqual(len(result["inputs"]), 4)

    def test_legacy_project_import_selects_one_swath(self):
        raw = {
            "schema_version": 1, "project": {"name": "Original project"},
            "aoi": {"bbox": [18.43, 54.51, 18.60, 54.63]},
            "stacks": [{"name": "s1_descending", "sensor": "sentinel1", "direction": "DESCENDING",
                        "track": 124, "swaths": ["IW1", "IW2", "IW3"], "polarizations": ["VV"]}],
            "processing": {"slc_posting": [10, 5], "dolphin": {"run_timeseries": True}},
        }
        path = self.directory / "psds.yaml"
        original = yaml.safe_dump(raw)
        path.write_text(original, encoding="utf-8")
        self.cli(0, "init", "--root", self.root, "--from-psds", path, "--stack", "s1_descending",
                 "--burst-id", FIRST, "--burst-id", SECOND, "--reference", REF, "--secondary", SEC)
        settings = Project.load(self.root).config
        self.assertEqual(settings["sentinel1"]["swath"], "IW2")
        self.assertEqual(settings["sentinel1"]["burst_ids"], [FIRST, SECOND])
        self.assertNotIn("dolphin", settings["processing"])
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_local_amplitude_and_coherence_use_shared_samples(self):
        x = np.ones((3, 3), dtype=np.complex64) * (2 + 1j)
        y = np.ones((3, 3), dtype=np.complex64) * (3 - 4j)
        mask = np.ones((3, 3), dtype=bool)
        mask[0, 0] = False
        support, samples = sample_coverage(mask, 3, 0.8)
        cross, coherence = local_pair(x, y, mask, samples, 3)
        self.assertTrue(support[1, 1])
        self.assertAlmostEqual(cross[1, 1], (2 + 1j) * (3 + 4j))
        self.assertAlmostEqual(coherence[1, 1], 1)


if __name__ == "__main__":
    unittest.main()
