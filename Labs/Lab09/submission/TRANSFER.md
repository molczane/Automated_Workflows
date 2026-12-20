# Forest moisture handoff · Niepołomice

The transfer unit is the whole `Forest handoff/` directory. Extract the ZIP to a new location, retain the directory structure and open `work/personal/batch_portable/index.html` in a browser. The report compares Sentinel-2 scenes from 15 June and 14 August 2025 on a 20 m grid. The median NDMI was 0.3856 in June and 0.3624 in August. A lower value alone cannot establish drought.

## What travels with the result

| Purpose | Files to keep |
| --- | --- |
| Review and verify | `work/personal/catalogue.sqlite`, `batch.json`, `cutoff045_batch.json`, `outputs/`, `logs/`, `batch_portable/` and `cutoff045_batch_portable/` under the same workspace. Each attempt has index, low-NDMI and valid-mask GeoTIFFs. The catalogue holds the receipts and QC history. |
| Repeat the calculation | `work/personal/inputs/` with the checksum manifest, both item JSONs and both scenes’ B8A, B11 and SCL subsets. Keep `config/personal_acquisition.json`, `config/personal_batch.json`, `config/personal_august_cutoff045.json` and `science_plan.md`. |
| Preserve the method | `extensions/ndmi.py` v1.0.0 uses B8A (`nir08`), B11 (`swir16`) and a low-NDMI cutoff of 0.30 or 0.45. Keep the explicit plugin path. The built-in 1.4 NDMI uses a different NIR input and lacks the cutoff layer. |
| Reconstruct the producer | `producer/` contains the Lab 06 core and dependencies from commit `939301b`. EO Processing 1.0.0 ran on macOS ARM64 with Python 3.12.15, NumPy 2.5.4, Rasterio 1.5.2, GDAL 3.12.2 and PROJ 9.8.1. The frozen manifests record the code fingerprints. |
| Read after moving | `reader/` contains EO Processing 1.4.0 from `0395885`, the Dockerfile and pinned Linux wheels list. Use this version for the checks below. |

## How to verify a copy

The original Lab 06 manifests contain absolute paths. I copied the workspace, configs and plugin, then used EO Processing 1.4.0 `adopt` on both **copied** manifests. I supplied the original Lab 06 directory as `--old-root` and the handoff directory as `--project-root`. The two manifests now resolve the project root via `../..` and the catalogue via `work/personal/catalogue.sqlite`. I regenerated the reports with relative links. The original catalogue and manifests remain in Lab 06.

From the extracted directory, use Python 3.12 in a separate environment.

```bash
python -m pip install ./reader
python -m eo_processing integrity --database work/personal/catalogue.sqlite
python -m eo_processing status --manifest work/personal/batch.json
python -m eo_processing status --manifest work/personal/cutoff045_batch.json
```

Expect integrity `ok`, no foreign-key violations and three complete results across the two batches. To repeat processing, register the retained inputs in a fresh catalogue and plan from the configs with the plugin. Preserve the old attempts and record the new environment separately.

## Partner check

Open the August result at cutoff 0.30, follow the index and log links, and match the attempt to `attempt-36678c7152ea437fb8a0fd6cc4feab3e`. Compare it with the August 0.45 report. The low-NDMI area should increase from 547,600 to 4,746,000 m² while the index stays the same. Record the reviewer, date, location and any missing files. Independent partner confirmation is pending.
