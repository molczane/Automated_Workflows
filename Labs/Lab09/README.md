# Lab 09 | Take your processing project with you

Can someone run your project after your cluster account closes? Today you will run one Sentinel‑2 scene in your own Python environment and in a Linux container. Then you will move the project, open the original results, and test a new water threshold from the new location.

The scene is from 15 June 2025 over Kraków. The `Krakow/inputs/` folder contains the real green, SWIR and scene classification subsets and a checksum manifest. Both runs use those same pixels, the same 20 m grid and the same cloud mask. The scene is already staged, so you can complete the processing offline.

## Set up your two environments

Use Bash on Linux or WSL for the commands below. Keep the working project on a local filesystem where you have write permission. On WSL, a folder under your Linux home is a good place for the class copy. Unzip the EO Processing v1.4 starter and Lab 09 into separate folders. From the `eo-processing` source directory:

```bash
python -m pip install -e .
python -m eo_processing doctor
```

With the supplied EO Processing image archive, load it with the following command. If you are building the image yourself, use the second command from the source directory. You need internet access for a fresh build.

```bash
docker load --input /path/to/EO_Processing_1_4_0_linux_amd64.tar.gz
docker build --platform linux/amd64 --tag eo-processing:1.4.0 .
```

The image targets Linux on x86‑64. The native Python commands also work without an image. If Docker is unavailable on your machine, use the shared classroom workstation for the second run and keep the full comparison. Leave the source directory and open the extracted `Lab09` directory, which contains this guide and `compare_runs.py`.

```bash
lab09_project="$PWD/Krakow"
lab09_image_id="$(docker image inspect --format '{{.Id}}' eo-processing:1.4.0)"
eo_lab09() { docker run --rm --network none --user "$(id -u):$(id -g)" --env "EO_PROCESSING_IMAGE_ID=$lab09_image_id" --mount "type=bind,source=$lab09_project,target=/project" --mount "type=bind,source=$lab09_project/inputs,target=/project/inputs,readonly" eo-processing:1.4.0 "$@"; }
eo_lab09 doctor
```

Find the Python, Rasterio and GDAL versions in the two `doctor` outputs. The container starts in its own working directory and sees your files under `/project`. Each invocation starts a fresh container. The files it writes under `/project` are still on your host after it exits.

## 1. Produce a native result

Open `Krakow/config/native.json`. Find the item ID, AOI, MNDWI threshold and database. Then create the catalogue, verify the input bundle, freeze the batch and run it.

```bash
python -m eo_processing init --database "$lab09_project/native.sqlite"
python -m eo_processing register --database "$lab09_project/native.sqlite" --bundle "$lab09_project/inputs"
python -m eo_processing plan --config "$lab09_project/config/native.json" --out "$lab09_project/native/batch.json"
python -m eo_processing run --manifest "$lab09_project/native/batch.json"
python -m eo_processing assess --manifest "$lab09_project/native/batch.json"
python -m eo_processing report --manifest "$lab09_project/native/batch.json" --out "$lab09_project/native/report"
```

Open `Krakow/native/report/index.html` in a browser. Find the producing attempt, the usable pixel fraction and the candidate water area. A water classification is only defined where an index observation passed the validity mask.

## 2. Repeat independently in the container

`config/container.json` uses a separate database and workspace. This ensures the container computes its own outputs. The scientific fields match the native run.

```bash
eo_lab09 init --database /project/container.sqlite
eo_lab09 register --database /project/container.sqlite --bundle /project/inputs
eo_lab09 plan --config /project/config/container.json --out /project/container/batch.json
eo_lab09 run --manifest /project/container/batch.json
eo_lab09 assess --manifest /project/container/batch.json
eo_lab09 report --manifest /project/container/batch.json --out /project/container/report
python compare_runs.py "$lab09_project/native" "$lab09_project/container" > comparison.json
cat comparison.json
```

Open the container report from the host. The comparison requires distinct attempts, the same grid and science settings, exact validity and water masks, the same QC outcome, and an absolute index tolerance of 0.000001 on shared valid pixels. Save the comparison output. If there is a discrepancy, locate the first mismatched layer or setting before proceeding. Independent GeoTIFFs carry different attempt tags, so compare pixels for numerical equivalence. Use whole file checksums to verify that a particular output survived a move.

## 3. Move the project

Copy the project to a name containing a space. Temporarily rename the original so a program that still points there will fail. Run these commands after both reports finish and any SQLite viewers are closed. Choose fresh folder names if you already have copies with these names.

```bash
lab09_moved="$PWD/Krakow moved"
cp -a "$lab09_project" "$lab09_moved"
mv "$lab09_project" "${lab09_project}-original"
python -m eo_processing status --manifest "$lab09_moved/container/batch.json"
python -m eo_processing integrity --database "$lab09_moved/container.sqlite"
python -m eo_processing report --manifest "$lab09_moved/container/batch.json" --out "$lab09_moved/container/report_moved"
```

Open the copied `container/report/index.html` before looking at the regenerated report. Follow one raster link and the log link. Check that status names the same container attempt you recorded in step 2. Look at the runtime block in the moved manifest. Identify the root and work out where its catalogue reference leads.

## 4. Continue from the moved copy

Open `Krakow moved/config/threshold.json`. The threshold there is 0.15. Use that value or set a different positive threshold and record it. This config uses the moved native catalogue, the already registered inputs and a new workspace.

```bash
python -m eo_processing plan --config "$lab09_moved/config/threshold.json" --out "$lab09_moved/threshold/batch.json"
python -m eo_processing run --manifest "$lab09_moved/threshold/batch.json"
python -m eo_processing assess --manifest "$lab09_moved/threshold/batch.json"
python -m eo_processing report --manifest "$lab09_moved/threshold/batch.json" --out "$lab09_moved/threshold/report"
```

Compare the two native reports. Record the usable pixel counts and candidate water areas. Explain why the threshold can change the water mask while the MNDWI values and valid observations stay the same. In the moved native catalogue, run the query below and find both producing attempts.

```sql
SELECT a.attempt_id, json_extract(r.normalized_json, '$.parameters.threshold') AS threshold,
       a.status, q.outcome AS qc
FROM processing_attempts AS a
JOIN processing_requests AS r USING (request_id)
LEFT JOIN latest_scientific_qc AS q USING (attempt_id)
ORDER BY a.started_at;
```

## Make your group project transferable

Apply the same check to one result from your group project. List the directory, code version, environment, catalogue, configs, plugin files and data you would take with you. For a large SAR archive, identify which stored layers and reports are sufficient for reading the result, and which source or auxiliary files you need to repeat processing. Test your handoff with a partner opening the copy from another location.

Submit the comparison output, the verified attempt ID from the moved project, the two threshold results with your interpretation, and your group’s transfer list. Keep the original directory until you have verified the moved copy.
