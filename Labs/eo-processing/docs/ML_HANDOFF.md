# Data handoff

Use the config and manifest to identify the source acquisitions and processing settings. Use the SQLite catalogue and attempt receipt to verify the actual files. QC reflects the policy under which a product was evaluated. Keep that policy with any features you extract.

| Record | Sentinel‑2 optical | Sentinel‑1 InSAR |
| --- | --- | --- |
| Inputs and settings | `batch.json`, source STAC items in `inputs/`, and registered native band subsets | `batch.json` with the dated pair, parent IDs, burst inventory and processing parameters |
| Output rasters | Directory under `outputs/<attempt_id>/` with `index.tif`, `valid_mask.tif` and optional `water.tif` | Attempt directory under `outputs/`, with GeoTIFFs in `maps/` |
| Provenance | `catalogue.sqlite`, attempt receipt, and `report/report.json` | `catalogue.sqlite` and `outputs/<attempt_id>/receipt.json` |
| Scientific QC | Report JSON carries the selected QC result with producing attempt IDs | SQLite stores the assessment policy, metrics, reference component and reference value. The report adds maps and `transect.csv` |

## Mask and unit conventions

- Optical `index.tif` is unitless. `valid_mask.tif` is 1 for observed, 0 for invalid inside the AOI, and NaN outside. `water.tif` is 1 for candidate water, 0 for other observed pixels, and NaN where the classification is unknown. Record the threshold and identify these derived labels if you use them in training.
- InSAR phase is in radians. Coherence is unitless on `[0, 1]`. Connected component labels are categorical and specific to the processing attempt. A positive label indicates an unwrapping component. The burst route can publish a seam mask for pixels affected by a burst boundary.
- InSAR `maps/los_displacement.tif` is in meters, positive toward the sensor. Its unwrapping offsets can differ among components. The relative LOS panel and transect apply the selected assessment and subtract the reference area median within one component. The transect CSV is in millimeters and records sample status for gaps. Preserve component IDs and reference policy when converting rasters into features.
- GeoTIFF CRS and transform describe the native output grid. Record any resampling before joining sensors or dates. Use nearest neighbor for masks and component labels. Treat cloud, seam, and missing phase pixels as missing data.

## Finding files and assessments

`queries.sql` inventories published output roles and their registered paths, then lists policy and QC history. Join on `request_id` and `attempt_id`. A request is a specification. An attempt is one execution of it. A single attempt can have multiple assessments. Use the policy that matches your area and quality rules. The receipt records file checksums and a path relative to the attempt directory for each output. Retain those identifiers if you copy files to another machine. In v1.4, an optical `report.json` with `path_base: report_directory` resolves its output and log references from the directory containing the report. A file URI indicates a different drive. For SQLite paths and older workspaces, see the [portability guide](PORTABILITY.md).

## Defining samples

Agree on the prediction unit and label source before training. Store independent labels with their observation dates and sources. Hold out whole sites, acquisition groups or events to limit leakage from nearby patches and overlapping pairs. Keep pairs that share an acquisition together if date independence is part of the evaluation. Preserve the physical baseline and QC outcome so the same held out cases can be used to compare methods.
