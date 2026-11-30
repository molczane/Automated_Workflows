# From a scientific workflow to a machine learning project

Participation is optional. A student can use a question from Automated Workflows as the application for a project in Machine Learning. The first course prepares the data and a scientific baseline, keeps a record of how each result was made, and sets rules for deciding when a product needs review. The second course can compare a learned model with that baseline and test how well it transfers to another place or date.

| Question | Baseline and useful inputs | Possible evaluation |
|---|---|---|
| Did a lake develop an algal bloom? | Use calibrated water pixels, a suitable spectral baseline, and cloud and shoreline screening. Record which parts of the lake could be observed. | Compare predictions with observations or independent bloom records. Hold out complete dates or lakes and inspect false alarms near shore. |
| Where did a landslide change the surface? | Compare aligned before and after images. Use optical change scores or SAR coherence where those measurements suit the event. Preserve the validity of both dates. | Compare with an event inventory or independently mapped polygons. Hold out a whole event or area and inspect confounders such as construction, water, or seasonal changes. |
| Did part of an infrastructure corridor move? | Start with a referenced InSAR product and retain acquisition dates, viewing geometry, and coherence. Choose a simple screening rule for candidate motion. | Compare with survey or other independent measurements when available. Hold out sites or time windows, and state the reference location and line of sight for the estimates. |

The two latter examples can require workflows that join dates or run a separate SAR processing chain. Processing V1 can produce the individual optical rasters. It uses one optical scene and one tile per request.

## What to hand across

1. State the question, unit of prediction, area, dates, and intended decision. For example, if the prediction is a lake date with a possible bloom, record the observed water area for each lake date.
2. Bring the editable configuration, source scene and asset IDs, the grid and mask settings, and the frozen manifest. Record the producing request and attempt for each feature. The manifest records input checksums, science settings, product source and runtime.
3. Bring the actual output rasters and the corresponding validity mask, plus the report or a record of the QC assessment and its policy. A cloud screened pixel is missing evidence. Keep it distinct from a negative label. Verify the output files again at the time you build the training data.
4. Keep labels and their sources in a separate table with the sample ID, location, and observation date. For example, MNDWI candidate water is a rule-based output from the imagery. Independent validation requires labels from another source or a clearly documented interpretation process.
5. Agree on the evaluation split before training. Neighboring pixels and overlapping patches from the same scene share information. Group entire areas, scenes, or events as appropriate, and keep pairs that share an acquisition together when that would otherwise leak information across the split.

## Try the handoff with recent discoveries

After the live MNDWI workflow in the README, `work/demo/report/report.json` gives you the producing attempt, verified file paths, and latest assessment for each batch member. `work/demo/batch.json` gives you its frozen scientific request. They join on `request_id` within this example. The catalogue keeps earlier attempts and assessments for review.

This small Python example inventories the available index and mask files in the report. Run it from the repository root after making the demo report. It carries the QC outcome through so you can decide which records fit your project.

```python
import json
from pathlib import Path

workspace = Path("work/demo")
manifest = json.loads((workspace / "batch.json").read_text(encoding="utf-8"))
report = json.loads((workspace / "report/report.json").read_text(encoding="utf-8"))
spec_by_request = {
    member["request_id"]: member["spec"]
    for member in manifest["frozen"]["members"]
}

for member in report["members"]:
    if member["state"] != "complete":
        continue
    spec = spec_by_request[member["request_id"]]
    result = member["result"]
    scene_id = spec["inputs"]["scl"]["lineage"]["item_id"]
    bbox = spec["grid"]["aoi_bbox"]
    assessment = member["qc"] or {}
    print(scene_id, bbox, result["attempt_id"], assessment.get("outcome", "unassessed"))
    print("  index", result["paths"]["index"])
    print("  mask ", result["paths"]["valid_mask"])
```

Cloudy records may be rejected under the default policy. They are useful examples of a complete execution whose raster may be unsuitable for a specific analysis. If you transfer the files to another machine, preserve their relative organization and use the artifact IDs or receipt checksums to resolve local copies. The reports record the paths on the machine that generated them.

The files let you rehearse the handoff. For a machine learning project, collect suitable labels and enough independent places, dates, or events to support the evaluation.
