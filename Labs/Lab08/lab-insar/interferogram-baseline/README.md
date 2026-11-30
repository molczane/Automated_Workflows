# interferogram-baseline

Form one wrapped Sentinel-1 interferogram for two UTC acquisition dates. On each date, the program assembles the complex samples from up to two adjacent bursts in one IW subswath. It writes both complex mosaics before forming the interferogram and records how it handled their overlap.

The acquisition code comes from the PS/DS baseline v0.1.11 snapshot, via the Sentinel-1 catalog and COMPASS adapter in `coherence-baseline`. This package's processing ends at wrapped phase and its quality layers.

## Run the Gdynia example

The example uses track 124 descending, IW2 VV and bursts `124_264944_IW2` and `124_264945_IW2`. The example AOI spans their overlap. Both bursts were verified in the ASF catalog for November 3 and November 9, 2025.

From the extracted package directory, run these in your working PS/DS environment for native download and geocoding.

```bash
python interferogram_pipeline.py init --root /mnt/c/SAR_IFG/gdynia_iw2 --template examples/gdynia_iw2.yaml
python interferogram_pipeline.py catalog --root /mnt/c/SAR_IFG/gdynia_iw2
python interferogram_pipeline.py prepare --root /mnt/c/SAR_IFG/gdynia_iw2
python interferogram_pipeline.py run --root /mnt/c/SAR_IFG/gdynia_iw2
```

The catalog queries the two dates individually. You can set `sentinel1.burst_ids: []` to discover candidate bursts in the configured track and subswath. If the AOI returns more than two candidates, choose the adjacent pair from `catalog/inventory.csv`, then repeat catalog and prepare. A successful catalog can be reused, and `catalog --refresh` queries ASF again. The native run uses Earthdata authentication, `sweets`, `burst2safe`, and COMPASS from the PS/DS environment. [Upstream sweets revision](https://github.com/isce-framework/sweets/tree/8e51d7c2973dbc181c3ca43b4e9968f65c3dde42)

## Reuse already geocoded bursts

Use the pair dates, full burst IDs, and AOI in the new `project.yaml`. Point `--slc-root` at an existing PS/DS `gslcs` directory with the COMPASS HDF5 files. The local route reads only the two configured dates and works directly after init.

```bash
python interferogram_pipeline.py run --root /mnt/c/SAR_IFG/gdynia_iw2 --slc-root /path/to/existing/gslcs
```

Use `init --from-psds /path/to/psds/project.yaml --stack s1_descending` to import the track, direction, AOI, and compatible geocoding settings. Supply `--reference YYYY-MM-DD --secondary YYYY-MM-DD`. Repeat `--burst-id` to pin the two full burst IDs or use `--swath IW2` to choose one subswath for discovery. Add `--bbox WEST SOUTH EAST NORTH` if the new study area should differ from the PS/DS project.

For rasters with other filenames, pass `run --inputs acquisitions.csv`. Use aligned single band complex GeoTIFFs or COMPASS format HDF5s. Each path is relative to the CSV or absolute. For HDF5, use an optional `subdataset` column to specify the complex layer. The default is `/data/VV` or `/data/HH`, according to the configured polarization.

```csv
burst_id,date,path,subdataset
124_264944_IW2,2025-11-03,reference_944.tif,
124_264945_IW2,2025-11-03,reference_945.tif,
124_264944_IW2,2025-11-09,secondary_944.tif,
124_264945_IW2,2025-11-09,secondary_945.tif,
```

In a fresh Python environment, `python -m pip install -e .` installs the local processing dependencies. `python -m pip install -e '.[catalog]'` also installs ASF search support. The installed `interferogram-baseline` command and `python -m interferogram_baseline` accept the same arguments as the script.

## Burst overlap and phase

All inputs must share a CRS, pixel spacing, and pixel lattice. Integer pixel offsets are supported. For each burst, the program derives its footprint from the reference acquisition or from the secondary when the reference burst is missing. It assigns each overlap pixel to the burst where it is farther from the footprint edge. Ties use the lower full burst ID. The same ownership map applies to both dates. Pixels with missing samples in their assigned burst are marked as nodata.

The interferogram uses `reference * conj(secondary)`. The default is a 5 × 5 moving window at the original grid spacing. The complex output averages the products over pixels valid on both dates. Local coherence uses the same samples, and the center sample must be valid. With the default support of 75%, a 5 × 5 window needs at least 19 pixels. `processing.window: 1` gives the direct complex product per pixel, with no local coherence layer. Wrapped phase is stored in radians in [−π, π). [NASA OPERA cross multiplication workflow](https://d2pn8kiwq2w21t.cloudfront.net/documents/11_-_Jupyter_Notebook_Demos_for_RTC_and_CSLC_products.pdf)

The default `stitch.mode: mask` masks output windows that cross the seam. The individual complex mosaics retain their samples at the boundary. The overlap diagnostic reports `wrap(phase of first burst − phase of second burst)` using only pixels shared by all four burst images and passing both coherence checks. Its window is at least 5 × 5, even when the output uses `processing.window: 1`.

`stitch.mode: align` tries a constant phase offset before the secondary mosaic is written. One spatial half of the overlap estimates the offset and the other checks it. The halves are separated by a gap so their diagnostic windows use different samples. The default requires 100 qualified pixels and a circular resultant length of 0.8 in each half. The absolute wrapped residual on the held out half must be at most 0.35 radians. When the check passes, the program rotates the second burst in the secondary date and includes windows at the seam. When it fails, those windows stay masked. Both decisions are recorded in the report.

```yaml
stitch:
  mode: align
  min_overlap_coherence: 0.35
  min_overlap_pixels_per_half: 100
  min_overlap_resultant: 0.8
  max_heldout_residual_rad: 0.35
```

The constant offset is a preliminary seam adjustment. The overlap difference can include real along track motion, and spatial phase ramps can survive a constant adjustment. TOPS azimuth refinement using enhanced spectral diversity is a separate geocoding and coregistration task. Review the raw overlap difference and the held out result before using an adjusted interferogram for quantitative interpretation. [DLR study of Sentinel-1 burst overlap phase](https://elib.dlr.de/130309/1/YaPrPiJa_S1_Overlaps_IGARSS2019.pdf)

## Products

The run prints the product path under `products/<reference>_<secondary>/<run-id>/`.

| File | Contents |
| --- | --- |
| `wrapped_phase.tif` | Wrapped interferometric phase in radians |
| `interferogram.tif` | Complex interferogram with phase and amplitude |
| `reference_cslc.tif`, `secondary_cslc.tif` | The two stitched complex inputs |
| `coherence.tif` | Local coherence when the output window is larger than one pixel |
| `burst_source.tif` | Common burst ownership map with IDs in the raster tags |
| `seam_mask.tif` | 1 where the configured output window crosses the burst boundary, 0 elsewhere inside the footprint |
| `overlap_phase_difference.tif` | Raw wrapped phase difference between the burst interferograms, where all four inputs overlap |
| `report.json` | Acquisition dates, source files, grid, missing bursts, phase convention, overlap results, and applied rotation |

Rerunning the same inputs and settings reuses a completed product. An interrupted run leaves the previous completed product available. To compare the default masked result with the experimental adjustment, change `stitch.mode` and repeat run. The two settings produce separate result folders.

## Verification

```bash
python -m unittest discover -s tests -v
```

Local tests exercise the seam at raster tile boundaries, known phase offsets, rejection when the two overlap halves disagree, missing bursts, COMPASS HDF5 fixtures, grid checks, and interrupted writes. The Gdynia example was checked against live ASF metadata. Authenticated downloads, live COMPASS geocoding, and field validation of the overlap adjustment require a run with real acquisitions.
