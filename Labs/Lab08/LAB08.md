# Automated InSAR in Katowice

Last time you made an interferogram in SNAP from two Sentinel‑1B images. This time you will run the pair from a configuration, inspect the products, and use SQLite to explain what ran and what was reused.

The December pair is 8 to 20 December 2019, ascending track 175, IW2, VV. SNAP calls the two bursts 6 and 7. The ASF catalog calls them `175_374034_IW2` and `175_374035_IW2`. The exact parent products and granules are in `config/insar/katowice_inventory.json`.

## 1. Choose a route
SNAP route will be best to start with, especially if you're not going the InSAR route in your scientific question. ASF bursts require Windows Subsytem for Linux (WSL). 

| Route | Start with | December config |
| --- | --- | --- |
| SNAP | The two original SLC ZIP files from last week | `config/insar/december_snap.json` |
| ASF bursts | Earthdata access and a working sweets and COMPASS environment | `config/insar/december_bursts.json` |
| ASF bursts, prepared inputs | The four prepared Katowice COMPASS HDF5 files and Dolphin | `config/insar/december_cached.json` |

From the repository directory, install the runner in your existing course environment.

```bash
python -m pip install -e . --no-deps --no-build-isolation
```

For SNAP, put the original ZIP files in `data/katowice/slc/` under their product names. Set `snap.gpt` and `snap.snaphu` to the installed executables if they are outside your PATH. In Windows JSON use forward slashes in paths. Use `gpt.exe` as the executable, including the path if needed. Open `eo_processing/insar_graphs/overview.xml` in SNAP Graph Builder. Find the point where the two inputs first meet. The runner uses smaller graphs so it can preserve intermediate products and resume.

For the burst route, install the bundled pair processor once **in the SAR environment**. For the prepared route, `lab-insar/environment-cached.yml` defines a separate Conda environment if you need one. Use the course shell or set `bursts.python` to the path of the SAR interpreter in the same operating system. In WSL, run the course CLI inside WSL for this route. See the setup notes in [lab-insar/README.md](lab-insar/README.md).

```bash
python -m pip install -e lab-insar/interferogram-baseline --no-deps --no-build-isolation
```

## 2. Run the December pair

Use your route’s config in the first command. Keep the same workspace for the rest of the exercise. If you run both routes, give them separate workspaces.

```bash
python -m eo_processing prepare --config config/insar/december_snap.json --workspace work/katowice
python -m eo_processing run --manifest work/katowice/batch.json
python -m eo_processing assess --manifest work/katowice/batch.json
python -m eo_processing report --manifest work/katowice/batch.json --out work/katowice/report_december
```

Open `work/katowice/report_december/index.html`. Use the same area and transect for the two routes. Locate a fringe or deformation feature and find the underlying coherence. Explain a gap or a change in the profile. On the burst route, check the seam mask under **GeoTIFF outputs and log**. Positive LOS displacement means motion toward the radar. Compare the shape of the signals and where they occur. Each profile uses the pixels that pass the coherence threshold and lie within the same unwrapping component as its reference.

## 3. Change the QC threshold

Predict what will happen to the number of usable pixels and the processing attempt ID. Then run the assessment again.

```bash
python -m eo_processing assess --manifest work/katowice/batch.json --minimum-coherence 0.55
python -m eo_processing report --manifest work/katowice/batch.json --out work/katowice/report_december_qc055
```

Open `work/katowice/catalogue.sqlite` in your SQLite viewer and run Query 1 in [lab-insar/queries.sql](lab-insar/queries.sql). Find both thresholds and the associated attempt IDs. Now predict what would happen if you changed `snap.coh_range` or `bursts.window` in your configuration and prepared a new batch. The processing window changes the interferometric product. The threshold changes which pixels you keep when evaluating it.

## 4. Run the second pair or inspect its run records

The second pair uses 20 December 2019 and 1 January 2020. Choose the matching `january_snap.json`, `january_bursts.json`, or `january_cached.json`. Use the same workspace to make the 20 December intermediate available. `prepare` prints a dated pair’s saved manifest path, which remains available after preparing the next pair.

```bash
python -m eo_processing prepare --config config/insar/january_snap.json --workspace work/katowice
python -m eo_processing run --manifest work/katowice/batch.json
```

Which work could the second pair reuse? Check the stage evidence with Query 2. For SNAP, look for the split and orbit stage for 20 December. For ASF, look at which geocoded burst files it reused. If you started from prepared inputs, the records should show that you supplied the geocoded files.

## What to submit

- One map or comparison figure with the transect, acquisition dates, and units.
- One SQLite query result showing how a run or QC setting was recorded.
- A short explanation of one difference between the routes or between two QC settings. Point to evidence from your maps or run records.

[ESA Katowice TOPS interferometry tutorial](https://step.esa.int/docs/tutorials/S1TBX%20TOPSAR%20Interferometry%20with%20Sentinel-1%20Tutorial_v2.pdf)
