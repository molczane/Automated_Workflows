# Moving an EO Processing project

Keep one directory per research project. The default `prepare` layout puts the catalogue and retained inputs inside its workspace. For several batches in the same project, a catalogue at the project root can serve sibling workspaces. Keep each group’s catalogue with its own data.

| Keep together | What you can do with it |
| --- | --- |
| `catalogue.sqlite`, batch manifests, outputs, receipts, logs and reports | View results, trace the producing attempts, change QC settings and regenerate reports |
| Science configs, custom products and their local modules, exact source revision and installed environment or image | Prepare and run the next batch |
| Retained subsets, item JSON, provenance and any required large input archives | Repeat processing from specific observations |

Keep the project directory structure when changing its location or name. Transfer it while all jobs and database clients are closed. Open the saved report, then use `status`, `report` and `integrity` from the destination to verify the copy. You can inspect a finished attempt with a newer environment because these commands use the recorded specification and output checksums. To execute an optical manifest, use its exact processing environment and code. If those change, use the recorded inputs and config to plan a new batch. Keep the previous batch and catalogue history.

## File references

- New manifests identify their project root relative to the manifest directory. Workspace, catalogue and plugin references use that root. Use `prepare --project-root` when, for example, a plugin sits beside the workspace in your repository.
- SQLite uses the directory containing the catalogue as its default root. If your catalogue is in a subdirectory, set the encompassing root once with `init --project-root`. Managed paths in the location tables and attempt columns are POSIX style paths relative to that root. The `catalogue_path_settings` row records the root relative to the catalogue directory.
- A reference starting with `external:` is a file outside that project tree. Keep access to the same data or run `relink` with a local copy. It checks the file’s size and SHA-256 against its registered artifact before adding the location. For external plugins, keep their source in the project and use a config with the local reference when planning.
- Optical report paths in `report.json` are relative to the report folder. HTML links use the same convention. A link to a file on another drive uses a file URI. The CLI resolves paths for the current machine when you run `status`.

```bash
python -m eo_processing init --database Research/state/catalogue.sqlite --project-root Research
python -m eo_processing relink --database Research/state/catalogue.sqlite --artifact ARTIFACT_ID --file Research/data/recovered.tif
```

For a legacy v1.3 workspace, first copy the complete project. Supply the old project root and the new root, preserving the relative tree underneath them. `adopt` writes a portable runtime block to the copied manifest, records the path mapping in its copied catalogue and saves a SQLite backup beside it. It preserves the frozen specification, IDs, receipts and QC. It lists artifacts that still lack a verified local copy. Repeat for each legacy manifest you want to use, then regenerate any old reports. If the exact runner version has changed, plan a fresh request from the retained input bundle.

```bash
python -m eo_processing adopt --manifest "/new/Research/work/first/batch.json" --old-root "D:/Research" --project-root "/new/Research"
```

## Optical container

The recipe pins the Linux amd64 Python base and Python wheels by digest. From the EO Processing source directory, build the image:

```bash
docker build --platform linux/amd64 --tag eo-processing:1.4.0 .
docker run --rm eo-processing:1.4.0 doctor
```

Use Bash on Linux or WSL for the following example. Mount the research project and use your UID and GID so you own the results. Run `prepare` or `acquire` with network access when acquiring new data. Given a prepared optical batch, the following command computes it offline.

```bash
docker run --rm --network none --user "$(id -u):$(id -g)" --env "EO_PROCESSING_IMAGE_ID=$(docker image inspect --format '{{.Id}}' eo-processing:1.4.0)" --mount "type=bind,source=/absolute/path/Research,target=/project" eo-processing:1.4.0 run --manifest /project/work/first/batch.json
```

Prepare or replan inside the image if the native runner fingerprint differs. Paths and reports remain usable from your native install. Save the image to a file for later use, or keep the source, Dockerfile and locked wheels record for rebuilding it.

```bash
docker save --output eo-processing-1.4.0.tar eo-processing:1.4.0
```

## Sentinel‑1 routes

Use the SNAP or burst runtime from the main README. A copied finished pair can be read and assessed using its published layers and catalogue. For a new execution, provide the local source data and original backend version. Bare tool names in a config are resolved on the destination. For a prepared pair that names specific executable files, use `run --tools-config` with a local JSON file containing any of `gpt` and `snaphu` for SNAP, or `python` for bursts. Paths in that file can be relative to the file. Frozen science settings and backend environment checks still apply.

Keep the SLC ZIPs or the verified COMPASS HDF5 files you need to reproduce the run. Record relevant DEMs and orbit files with the project. Native checkpoint caches are tied to their execution address; after moving, allow space to rebuild intermediates. For the live burst route, keep the HDF5 source observations identified in the receipt if you plan to reprocess without new ASF access. Place them in a retained input directory and configure `bursts.slc_root`. Use your own Earthdata account for future live acquisition.
