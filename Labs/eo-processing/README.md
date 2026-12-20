# EO Processing

One Python package for small Sentinel‑1 and Sentinel‑2 projects. It records input identities, processing settings, attempts, output files, and quality assessments in SQLite. Each project keeps its data and results in a separate workspace.

| Workflow | Inputs | Products |
| --- | --- | --- |
| Sentinel‑2 optical | Collection 1 Level 2A scenes from Earth Search | MNDWI, NDVI, NDMI, or a custom product, with a validity mask |
| Sentinel‑1 SNAP | Two IW SLC ZIPs, SNAP GPT, and SNAPHU | Wrapped and unwrapped phase, coherence, connected components, and LOS displacement |
| Sentinel‑1 bursts | ASF IW bursts or existing COMPASS HDF5 files, with Dolphin | The same core InSAR outputs and a burst seam mask |

## Install

Use an existing Python 3.11 or later environment with pip, or create the supplied Conda environment first. Python 3.12 is the tested setup.

```bash
python -m pip install -e .
python -m eo_processing doctor
```

If you already installed the dependencies through `environment.yml`, you can install the package with `python -m pip install -e . --no-deps --no-build-isolation`. Run the commands from the repository root. Both `python -m eo_processing` and `eo-process` expose the same interface.

For a fixed Linux CPU environment for Sentinel‑2, use the [container recipe](docs/PORTABILITY.md#optical-container).

## Sentinel‑2 optical

Copy `config/sentinel2_optical.json` for your project. Set the AOI, lookback, number of scenes, product, and QC settings. The AOI must fit in one source UTM tile. Start with a small area to keep the bounded COG reads lightweight. The workflow selects the newest eligible scenes on distinct UTC days, downloads native band subsets, and freezes a manifest. It applies reflectance calibration once, screens native pixels with the scene classification layer, and brings the bands onto a common grid.

```bash
python -m eo_processing prepare --config config/sentinel2_optical.json --workspace work/optical
python -m eo_processing run --manifest work/optical/batch.json
python -m eo_processing assess --manifest work/optical/batch.json
python -m eo_processing report --manifest work/optical/batch.json --out work/optical/report
```

Open `work/optical/report/index.html`. Switch `processing.product` to `ndvi` or `ndmi` and replace the product parameter object with `{"epsilon": 0.000001}`. Use a new workspace for a fresh discovery. Use `search`, `acquire`, `register`, and `plan` when you need to pin exact scene IDs or reuse prepared inputs. See their `--help` for arguments.

A custom optical product exports a `PRODUCT` object with `name`, `version`, `required_bands`, `output_roles`, `primary_role`, `nominal_range`, and `default_parameters`. Its `calculate(bands, valid, parameters, pixel_area_m2)` method returns `eo_processing.products.ProductResult(layers, metrics)`. Bands are calibrated reflectance on the common grid. The result uses NaN for missing or masked pixels. Set `processing.plugin` to the path of your Python file relative to the config and `processing.product` to the declared product name. The package runs the plugin code in your Python process. Use plugins from your own project or a source you trust.

## Sentinel‑1 interferometric pair

Choose `config/sentinel1_snap.json` or `config/sentinel1_bursts.json`. The example references the same two real December 2019 Katowice acquisitions and two neighboring IW2 bursts in both routes. Configure your own AOI and dates using a matching inventory.

### Select the observations

Work with two dates on the same relative orbit, direction and IW subswath, with the same VV or HH polarization. Select one burst or two adjacent bursts present on both dates. Write one record per date and burst in the inventory JSON array. Use the actual full burst ID and exact granule and parent product IDs from the ASF catalog. For SNAP, record the one based burst index inside each parent SLC. The ASF extraction index is zero based. Derive the SNAP index for each date because the burst can occupy different positions within the two parent products. [ASF Vertex](https://search.asf.alaska.edu/)

| Inventory field | Meaning |
| --- | --- |
| `date` | UTC acquisition day in `YYYY-MM-DD` form |
| `burst_id` | Full burst ID in the form `175_374034_IW2`. The prefix identifies the relative orbit |
| `granule` | Exact ASF burst granule ID |
| `parent` | Source Sentinel‑1 IW SLC product ID without `.zip` or `.SAFE` |
| `snap_index` | One based position within the parent subswath. Required for the SNAP route |

Set `sentinel1.direction` and `sentinel1.polarization` in the main config. Extents and reference boxes use `[west, south, east, north]`. Transect endpoints use `[longitude, latitude]`. The runner derives the subswath and relative orbit from the full burst IDs.

### SNAP route

Place the original SLC ZIPs in `data/katowice/slc`, or set `slc_dir` relative to the config. Point `snap.gpt` and `snap.snaphu` at the installed executables if they are outside PATH. Use forward slashes in Windows JSON paths, for example `C:/Program Files/esa-snap/bin/gpt.exe`. The SNAP rectangle is `[x, y, width, height]` in the debursted radar grid. Choose a rectangle relevant to your pair and small enough for the configured SNAPHU tiling. The report AOI is geographic. Adjusting it alone does not change the radar processing rectangle.

```bash
python -m eo_processing prepare --config config/sentinel1_snap.json --workspace work/snap
python -m eo_processing run --manifest work/snap/batch.json
python -m eo_processing assess --manifest work/snap/batch.json
python -m eo_processing report --manifest work/snap/batch.json --out work/snap/report
```

### ASF burst route

Use an environment with Dolphin, GDAL Python bindings, HDF5 and the scientific Python libraries. On Linux or WSL using Conda, install the burst dependencies in the active environment:

```bash
conda install -c conda-forge "dolphin=0.43" gdal h5py scipy asf_search
```

The `bursts` pip extra supplies the Python dependencies if compatible GDAL bindings are already present. For live acquisition, use Earthdata credentials and the compatible sweets, burst2safe, COMPASS and ISCE3 runtime. The adapter uses the sweets geocoding interface at revision `8e51d7c2973dbc181c3ca43b4e9968f65c3dde42`. [sweets source](https://github.com/isce-framework/sweets/tree/8e51d7c2973dbc181c3ca43b4e9968f65c3dde42)

Set `bursts.slc_root` to a folder of existing geocoded COMPASS HDF5 files to start from that step. Paths are relative to the config. Each input keeps its COMPASS filename, for example `t175_374034_iw2_20191208.h5`, and contains the selected complex polarization. The runner uses the current Python interpreter by default. If SAR tools live in a different environment, install the same package there and set `bursts.python` to that interpreter on the same operating system.

```bash
python -m eo_processing prepare --config config/sentinel1_bursts.json --workspace work/bursts
python -m eo_processing run --manifest work/bursts/batch.json
python -m eo_processing assess --manifest work/bursts/batch.json
python -m eo_processing report --manifest work/bursts/batch.json --out work/bursts/report
```

### Refine a completed pair

Use an analysis config to change the report footprint, spatial reference, transect, or QC thresholds using the existing attempt. `config/sentinel1_analysis.json` gives a starting geometry for the southwest Katowice fringes. Check the reference box against the connected component raster and use a stable location in the component you want to measure.

```bash
python -m eo_processing assess --manifest work/snap/batch.json --analysis-config config/sentinel1_analysis.json
python -m eo_processing report --manifest work/snap/batch.json --analysis-config config/sentinel1_analysis.json --out work/snap/report_southwest
```

When comparing routes with `report --compare`, use the same dates, AOI, reference box, transect and coherence threshold. Each route retains its own raster grid.

## Projects and handoff

Keep the editable configs, catalogue, inputs, workspaces and reports in one project directory. Version 1.4 records managed paths relative to that directory. You can move it to another machine and continue from its preserved catalogue. The [portability guide](docs/PORTABILITY.md) covers shared catalogues, large archives, legacy workspaces and the files to keep when leaving a cluster.

Use `status` to inspect the current attempt and logs. A failed attempt can be retried with `run --retry-failed --reason "..."`. Use `reconcile` for an interrupted attempt after confirming that its worker has exited. The [data handoff guide](docs/ML_HANDOFF.md) gives the file roles, validity rules and SQLite joins.

The software tests generate small inputs in temporary directories. To run them, install the development extra and use `python -m pytest -q`. Live processing uses the real scenes selected by the configs.
