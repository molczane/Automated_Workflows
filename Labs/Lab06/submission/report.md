# Lab 06 investigation

**Name** Ernest Molczan

Package version `1.0.0`

## Common exercise

### Reference batch

The batch expected six requests. It applied the same MNDWI settings to two Kraków AOIs (river and east) for each of three Sentinel-2 acquisitions on 4, 5, and 10 June 2025. The first run created six successful attempts and 18 rasters. The repeat used the same frozen manifest, verified all six sets of outputs, and created the predicted zero new attempts. The catalogue retained the same six attempt IDs and output records.

At the original minimum usable coverage of 50%, four requests passed scientific QC. Both 4 June requests were rejected, at 47.60% for river and 48.54% for east. [Frozen manifest](evidence/demo/batch.json) · [First run](evidence/demo/first-run.json) · [Repeat run](evidence/demo/repeat-run.json) · [HTML report](evidence/demo/report/index.html) · [Report JSON](evidence/demo/report/report.json)

### How one request runs

For the 5 June river request, the planner resolves one registered input per role for the specified scene and AOI. It freezes the input records, product version, parameters, preparation settings, target grid, and runtime fingerprint. A hash of that specification identifies the request. [planning.py](../eo_processing/planning.py)

Preparation converts stored values to reflectance using each band's scale and offset. It aligns the categorical scene classification layer (SCL) with nearest-neighbor resampling, masks excluded native pixels before averaging reflectance to the 20 m grid, and intersects the valid coverage of all required bands. The MNDWI product calculates `(green - SWIR1) / (green + SWIR1)` from B03 and B11, using `epsilon = 0.000001` to exclude near-zero denominators. The water layer uses 1 when the index exceeds the threshold, 0 for other observed pixels, and `NaN` for unknown pixels. Each candidate water pixel contributes 400 m². [preparation.py](../eo_processing/preparation.py) · [products.py](../eo_processing/products.py)

The runner creates the attempt, calls `product.calculate`, and validates and publishes `index.tif`, `water.tif`, and `valid_mask.tif` with a receipt. The catalogue links requests, attempts, and outputs and resolves recorded artifact locations by checking file size and SHA-256. On repeat, the runner verifies the complete output set and reuses the producing attempt. QC evaluates recorded metrics against a policy and appends a separate assessment. [runner.py](../eo_processing/runner.py) · [database.py](../eo_processing/database.py) · [qc.py](../eo_processing/qc.py)

A three-band extension declares all three spectral roles in `required_bands` and uses them in its calculation. Acquire and register all three bands plus SCL for each scene and AOI. The planner resolves every declared role, preparation aligns and intersects those inputs, and the runner passes them by role to the extension through the existing interface.

### River coverage and cloud screening

| Date and settings | Raw coverage | Usable coverage | Observed area (m²) | Candidate water (m²) | QC at report generation |
| --- | ---: | ---: | ---: | ---: | --- |
| 4 June, SCL screened, threshold 0.0 | 100.00% | 47.60% | 2,270,800 | 130,000 | Rejected |
| 5 June, SCL screened, threshold 0.0 | 100.00% | 99.40% | 4,741,600 | 231,200 | Accepted |
| 4 June, `nodata_only`, threshold 0.0 | 100.00% | 100.00% | 4,770,400 | 233,600 | Review |
| 5 June, SCL screened, threshold 0.15 | 100.00% | 99.40% | 4,741,600 | 181,600 | Unassessed |

The screened results cover different parts of the river AOI. Summing over each date's own usable pixels gives 101,200 m² more candidate water on 5 June. On the 5,671 grid cells usable on both dates, the tally was 129,600 m² on 4 June and 133,200 m² on 5 June, a difference of 3,600 m². To interpret a change in water extent, compare the co-registered rasters on their common valid area with the same mask and threshold, then check the differing pixels for residual clouds, shadows, mixed shoreline pixels, and agreement with an independent reference.

On 4 June, `nodata_only` kept the missing and defective SCL exclusions and allowed cloud and shadow classes into the calculation. Candidate water increased by 103,600 m² for the same scene and AOI. Finite reflectance can describe clouds or shadows, so the coverage increase measures how many cells could be calculated. Scientific QC flagged the unscreened output for review. Changing the mask changed the frozen preparation settings and created request `request-8f5d5568f95338c30b724dea34081a3d7671320c7c582e25bd15f7bf39fed427` with one new attempt. [Cloud diagnostic manifest](evidence/demo/nodata_batch.json) · [Cloud diagnostic report](evidence/demo/nodata_report/index.html) · [Report JSON](evidence/demo/nodata_report/report.json)

### Water threshold experiment

For 5 June, increasing the threshold from 0.0 to 0.15 reduced candidate water from 578 to 454 pixels, a reduction of 49,600 m² (21.5%). The index raster values and usable mask were identical. The higher threshold excludes pixels whose MNDWI is greater than 0.0 and at most 0.15.

The original request was `request-c33fcdbdc013244e6ca1346d5ee5c87e748fe44b8bf9502fb51494e95005cef6`. Freezing the changed parameter produced `request-953f6b656a20c47e1af4b6112824cc354425f686e7bef4e1b92ccb6b01c52c78` with one new attempt. To choose a threshold for this AOI, label representative water, land, shadow, and mixed pixels against near-date reference imagery, test thresholds on a subset, and measure missed water and false detections on held-out pixels or scenes. [Threshold manifest](evidence/demo/threshold015_batch.json) · [Threshold report](evidence/demo/threshold015_report/index.html) · [Report JSON](evidence/demo/threshold015_report/report.json)

### Catalogue and QC investigation

- **Successful attempts rejected by QC.** At 50% minimum usable coverage, the latest assessment query returned the two 4 June reference attempts. After reassessment at 99.5%, it returned all six reference attempts because their observed usable coverage was below 99.5%. All six still had execution status `succeeded`.
- **Named outputs.** The output query returned 24 records across eight producing attempts. For example, the original 5 June river request produced three independently registered roles, `index`, `valid_mask`, and `water`.
- **Assessment history.** The 5 June river attempt `attempt-c98e73167ffb4139a1fdd6a0e5d9d529` retained assessment 3 (`accepted` at 50%) and gained assessment 10 (`rejected` at 99.5%). Both recorded 99.396% observed usable coverage. Across the reference batch, assessments 1–6 were retained and assessments 8–13 were appended. Assessment 7 belongs to the cloud diagnostic. Total catalogue assessments rose from seven to 13 and processing attempts stayed at eight, with all attempt and output rows unchanged.
- **Settings comparison.** The added SQL query returned eight MNDWI requests and grouped comparable results by scene and AOI. It showed the coverage and area increase for the 4 June river mask experiment and the smaller classified area at identical coverage for the 5 June river threshold experiment.

The minimum coverage rule evaluates metrics already recorded by the producing attempt. The cloud mask is part of the scientific request because it changes which input observations enter the calculation. [Investigation SQL](../queries.sql) · [Before-and-after query results and run evidence](evidence/demo/common_exercise_evidence.json)

Codex helped run the common exercise and draft this write-up. The results were checked against SQLite rows, the frozen manifests and receipts, and pixel counts from the saved rasters.

## My scientific product

### Question and provenance

How did NDMI change in the same usable forest area of Puszcza Niepołomicka between 15 June and 14 August 2025? The extension `ndmi` version `1.0.0` calculates the index from calibrated B8A (`nir08`) and B11 (`swir16`). Preparation uses SCL and a 20 m grid. The input bundle includes B8A, B11, and SCL for `S2C_T34UDA_20250615T095047_L2A` and `S2C_T34UDA_20250814T095058_L2A`. The local subsets are in `work/personal/inputs/`. The submitted input manifest records their source COG URLs, pixel windows, calibration and SHA-256 checksums. The acquisition config retrieves the same public inputs for a fresh workspace. [Science plan](science_plan.md) · [Extension](../extensions/ndmi.py) · [Input manifest](evidence/personal/inputs/manifest.json)

### Reproduce the runs

From `Labs/Lab06` with the course environment active, run the following commands in a fresh working directory structure. The submitted frozen manifests preserve the runtime paths and fingerprints of the original run.

```sh
python -m eo_processing acquire --config config/personal_acquisition.json --destination work/personal/inputs
python -m eo_processing init --database work/personal/catalogue.sqlite
python -m eo_processing register --database work/personal/catalogue.sqlite --bundle work/personal/inputs
python -m eo_processing plan --config config/personal_batch.json --out work/personal/batch.json
python -m eo_processing run --manifest work/personal/batch.json
python -m eo_processing assess --manifest work/personal/batch.json --minimum-valid-fraction 0.8
python -m eo_processing report --manifest work/personal/batch.json --out work/personal/report
python -m eo_processing run --manifest work/personal/batch.json
python -m eo_processing plan --config config/personal_august_cutoff045.json --out work/personal/cutoff045_batch.json
python -m eo_processing run --manifest work/personal/cutoff045_batch.json
python -m eo_processing assess --manifest work/personal/cutoff045_batch.json --minimum-valid-fraction 0.8
python -m eo_processing report --manifest work/personal/cutoff045_batch.json --out work/personal/cutoff045_report
python -m eo_processing check-core
```

[Acquisition config](../config/personal_acquisition.json) · [Baseline config](../config/personal_batch.json) · [August cutoff config](../config/personal_august_cutoff045.json) · [Frozen baseline manifest](evidence/personal/batch.json) · [Frozen cutoff manifest](evidence/personal/cutoff045_batch.json)

### Reuse and cutoff comparison

The original two requests succeeded and passed scientific QC at 80% minimum usable coverage. Rerunning the same manifest verified both sets of outputs, reused the producing attempt IDs and created zero new attempts. The catalogue still contained the same two processing attempts, six output records and two QC assessments. [Repeat run](evidence/personal/repeat-run.json) · [Baseline HTML report](evidence/personal/report/index.html) · [Baseline JSON report](evidence/personal/report/report.json)

For August, changing only `low_ndmi_cutoff` from `0.30` to `0.45` created one distinct request and one successful attempt. The new request also passed scientific QC. The saved index and valid mask matched pixel for pixel, including the locations of unknown pixels.

| August cutoff | Low-NDMI pixels | Low-NDMI area (m²) | Share of observed area |
| ---: | ---: | ---: | ---: |
| 0.30 | 1,369 | 547,600 | 11.46% |
| 0.45 | 11,865 | 4,746,000 | 99.32% |

The higher cutoff added 10,496 pixels (4,198,400 m²) to the low-NDMI class. This large shift on identical observations shows that the mapped low-NDMI area is sensitive to the cutoff. An ecological interpretation of either cutoff would require reference observations. [Catalogue and raster comparison](evidence/personal/cutoff_comparison.json) · [Cutoff HTML report](evidence/personal/cutoff045_report/index.html) · [Cutoff JSON report](evidence/personal/cutoff045_report/report.json)

### Pixel verification and findings

I recalculated nine real pixels using coincident input and output pixel centres. For one June pixel, the B8A and B11 stored values were 4,513 and 2,434. Applying scale `0.0001` and offset `−0.1` gives `0.3513` and `0.1434`. The ratio gives `0.42025470`, compared with `0.42025471` in the output, and the expected class is 0 at cutoff `0.30`. All nine ratios agreed within `3 × 10⁻⁸`. Both product layers held `NaN` at all ten SCL-excluded pixels across the two scenes. Four controlled tests also passed, covering band order, cutoff equality, invalid inputs and empty statistics. [Pixel checks](evidence/personal/report/pixel_verification.json) · [Controlled tests](../tests/test_ndmi.py)

Usable coverage was 99.96% on each date. Median NDMI was 0.3856 in June and 0.3624 in August. On the 11,941 common valid pixels (99.92% of the AOI, or 4,776,400 m²), the median pixel-by-pixel August-minus-June change was −0.0226. The lower August values are consistent with a lower canopy-moisture proxy. Seasonal canopy development, illumination, mixed forest-edge pixels and residual shadows could also affect this difference. Two acquisitions support a comparison of spectral conditions. Establishing a drought effect would require additional observations.

`check-core` confirmed that the shared Python and SQL files match the class release. Codex helped draft the plan, implement the extension and run the checks. I used source metadata, independent arithmetic, raster comparisons and catalogue records to verify the results.

## Optional debugging clinic

Why the file existed even though the real attempt failed:

My file mode correction, and why it preserves existing bytes:

Verification result, and why the main core still matches the release:

Why the original runner correction needed new manifests while this exercise does not:
