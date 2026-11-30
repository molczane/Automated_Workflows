# Katowice lab setup and pilot

The [student handout](../LAB_INSAR.md) uses the course CLI and the same SQLite schema as the optical labs. Open `overview.xml` in SNAP Graph Builder for the classroom walkthrough. The separate executable graphs under `eo_processing/insar_graphs/` let the runner preserve outputs prior to unwrapping.

## Stage the real inputs

For SNAP, use the original archives from the manual lab. The inventory lists their exact names. Add the 1 January archive only if you want to run the second pair. Search the product IDs in [ASF Vertex](https://search.asf.alaska.edu/) or the [Copernicus Browser](https://browser.dataspace.copernicus.eu/) to retrieve missing archives. Use the Sentinel‑1 microwave toolbox and a working SNAPHU executable. Check the executable paths in both SNAP configs. Use the same SNAP build and DEM as last week for the closest reproduction. Preload precise orbits and the DEM by piloting the workflow on the teaching machine. Use a fast local disk for the workspace and archives. Keep the two SNAP executables in the same operating system as the course shell.

```bash
gpt -h Interferogram
snaphu -h
```

For live bursts, use the working PS/DS Linux or WSL environment. The bundled source came from `interferogram-baseline` v0.1.0, which uses the acquisition adapter from the PS/DS v0.1.11 line. Its `sweets` adapter targets commit `8e51d7c2973dbc181c3ca43b4e9968f65c3dde42`. Use the compatible sweets, COMPASS, ISCE3, and burst2safe versions from your existing environment. Configure Earthdata credentials in that environment. Set the interpreter in both burst configs or run the course CLI directly there. Verify that the Dolphin and sweets imports work before downloading the pair.

```bash
python -m pip install -e lab-insar/interferogram-baseline --no-deps --no-build-isolation
python -c "from dolphin.unwrap import unwrap_snaphu_py; from sweets._geocode_slcs import create_config_files; import isce3"
```

For prepared bursts, a CPU environment using `environment-cached.yml` suffices. No ASF login is needed in this mode once the files are available.

```bash
conda env create -f lab-insar/environment-cached.yml
```

Install both editable packages from the project directory once you are in that environment.

```bash
python -m pip install -e . -e lab-insar/interferogram-baseline --no-deps --no-build-isolation
```

After a successful authenticated run, open its `receipt.json` and find `acquisition_checkpoint` and `source_observations`. Copy the four HDF5 files listed in `source_observations` to `data/katowice/gslcs/` with their original names. Add the 1 January files for the second pair. The cached preset finds these files recursively and checks their burst and date. The receipt includes SHA256 hashes to verify the copied files.

## Pilot before distributing

1. Compare automated SNAP against the manual December processing. Check the actual region selected by `[8958,50,8293,2751]`, coherence, fringe locations, and SNAPHU import. The XML uses the tutorial’s fixed Goldstein exponent and no multilooking. SNAP module defaults can vary by version, so record the build. Back geocoding also preserves deramp and demodulation phase for ESD. Terrain correction samples by nearest neighbor to preserve wrapped angles and component labels. Run both data routes using the same pair and AOI. The selected AOI, reference box, and transect are starting coordinates for the pilot. Move the reference box if real coherence or the reported component leaves too few reference pixels. Check that the transect crosses the feature of interest in both reports.
2. Run the ASF workflow and save the two burst geocoded inputs per date. The coherence estimator is a local complex window, and `effective_looks` is an explicit SNAPHU setting. The default of 9 for the 5 × 5 window is a starting assumption. Evaluate it and the seam on the actual scene. Verify COMPASS topographic flattening in the runconfig and HDF5.
3. Prepare and run the January preset in the same workspace. Verify that the December intermediate appears as reused and that the product still contains the new date. Keep a static copy of each December report for students using the other route. For a comparison generated on the same machine, assess both with the same threshold and read the saved manifest paths printed by `prepare`.

```bash
python -m eo_processing report --manifest work/snap/batch.json --compare work/bursts/batch.json --out work/katowice_comparison
```

The side by side maps retain their native grids and show the same geographic extent and transect. The CSV samples both routes at the same geographic points. Each backend references its own measured median over the specified reference area and retains the component containing those pixels. Labels from different unwrapping runs have independent numbering. Inspect gaps and footprint differences before drawing conclusions. A reported fraction uses AOI pixels present on the output grid as its denominator.

Use an SSD and measure elapsed time and disk use on a representative lab machine. For an approximately 90 minute session, spend 10 minutes on the graph, 25 minutes on the prepared December run, 25 minutes on the maps and SQL, and use the remaining time for the second pair or its prepared records. Reuse local inputs so the whole class does not have to start large downloads at once.

## Recovery and setup checks

`status` lists the attempt and log. The log includes the command and detailed SNAP or COMPASS output. Failed retries get a new attempt. A killed parent may leave a running row. Check that the processing program stopped, then record that finding with `reconcile`. The SNAP runner verifies the cached intermediate files before it skips their stages.

```bash
python -m eo_processing status --manifest work/katowice/batch.json
python -m eo_processing run --manifest work/katowice/batch.json --retry-failed --reason "Corrected the executable path and checked the stage log"
```

If changing an executable path or its version, prepare again first. If the configured stage failed, correct the cause and retry the manifest for that request. Product variants and QC changes remain visible as distinct requests or assessments in SQLite. The final HTML links point to products in your local workspace. To share a static report, include `index.html`, `maps.png`, `transect.png`, and `transect.csv` together.

## Verification status

The packaged catalog inventory matches NASA CMR records for all six bursts across the three dates. The bundled search adapter returned the four expected rows for each pair. The cached route was exercised through the CLI, Dolphin 0.43, and SNAPHU on small controlled COMPASS format inputs. That test verified raster publication, retry and reuse behavior, QC reassessment, SQLite integrity, and comparison report generation. SNAP graph wiring, unwrapping handoffs, and reuse of the shared date were tested with stand-ins for the executable programs. Finish the real data pilot before class. The original Sentinel‑1 archives, generated COMPASS products, and real reference plots are external inputs and are not bundled here.

[ESA command line InSAR guide](https://step.esa.int/docs/tutorials/command_line_inSAR_processing.pdf) · [Dolphin unwrapping API](https://dolphin-insar.readthedocs.io/en/latest/reference/dolphin/unwrap/) · [sweets](https://github.com/isce-framework/sweets)
