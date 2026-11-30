# Lab 06 · Instructor copy

The student package supplies the completed processing Version 1. Use the identical core with everyone. The main assignment is a scientific extension and AOI selection. Refactoring is demonstrated through a short module tour and one traced request, rather than assigned as independent reorganization.

That choice keeps software support manageable after the earlier database and batch work. Each person can add a distinct scientific product in `extensions/`; the class can still receive one common update to the runner, acquisition or storage code. They learn how a module boundary works by using and explaining it. A later exercise can refactor a poorly structured personal processor once they have concrete evidence of what makes it difficult to maintain.

## Session shape

The handout allocates about 110 minutes to the common workflow, module tour, masking/threshold comparisons, SQL investigation and personal science plan. Reserve the remaining time for setup or discussion. The extension and new AOI acquisition are the take-home portion. The optional notebook is a four-code-cell viewer and can be omitted entirely.

Keep the workload focused: no new schema design assignment, no distributed queue, no parallel workers, and no full atmospheric correction exercise. The supplied example has several meaningful scientific stages without needing a more complicated index formula.

## Expected common results

The six requests are three dates times two AOIs. Every request has full raw coverage for the supplied MNDWI bands. Under the default strict SCL policy, the cloudy 4 June scene has about 48% useful coverage in both AOIs; the other two dates have about 99%. With the 0.5 acceptance threshold, two requests are rejected and four accepted by the automatic rules. Execution succeeds in all six.

The exact measured counts and areas are in `REFERENCE_RESULTS.json`. Candidate water area is not a validated hydrologic measurement. Changing observed coverage can change the mapped area with no actual change in water extent. Require this distinction in their interpretation.

The first full run creates six attempts and eighteen output links. Repeating the same manifest starts zero new attempts. Changing the threshold to 0.15 creates a new request for the chosen scene/AOI, with its own `index`, `water`, and `valid_mask` artifacts. The index may be numerically identical to another request's index, but product provenance still belongs to the producing request/attempt.

Calling `assess` twice creates twelve assessment rows for the six attempts, preserving both policy applications. It creates no new processing attempts. A stricter threshold of 0.995 rejects all six supplied MNDWI requests; the exact useful fractions are below 0.995. The earlier succeeded execution states remain unchanged.

The nodata-only diagnostic uses the cloudy river acquisition. It has much more finite coverage, but its automatic QC requires review because cloud screening was disabled. Compare the actual mask/index/classification maps before discussing the numbers.

## Scientific points worth discussing

Water is a target class for MNDWI, not a universal nuisance mask. Restricting its input to pixels already classified as water would bias the water detection task. Similarly, restricting a vegetation change product to SCL vegetation can hide a land cover transition.

Snow products must retain SCL class 11. The default policy excludes it because the supplied water workflow treats snow as a confounder. Let people justify their own domain restrictions and mask choices.

B03 has a native 10 m grid; B11 and SCL use 20 m. Preparation applies scale/offset exactly once, aligns SCL categorically to native bands, masks native observations before resampling continuous reflectance, and uses a 20 m common grid for MNDWI. The 0.999 valid-source rule avoids calling partially screened averages fully observed. This is deliberately conservative and explicitly recorded.

The new green/SWIR/SCL capture includes a native context margin. The preserved Lab 05 red/NIR fixtures have tighter crops. A product combining those recipes can lose a small amount of edge coverage. This is expected and recorded; do not force percentages to match across products.

Original C1 scale/offset information is kept in the subset file and database metadata. Legacy ambiguous offset flags are not used. The NDVI compatibility regression checks the same real raw observations against the earlier arithmetic with a native 10 m grid and nodata-only policy; it is a regression check, not an endorsement of unscreened NDVI.

## Personal product

Use [the NDMI reference](../extensions/ndmi_reference.py) as one worked instructor extension. The students may choose another product. The important criteria are a defensible source, suitable AOI/dates, correct band preparation, a useful metric, independent verification and an explanation of limitations. NDVI and the supplied MNDWI alone do not meet the new-product assignment.

Run the reference extension from the repository root using [the README commands](../README.md#run-the-worked-extension). The supplied configuration points to the extension and uses `product: "ndmi"`. It requires `nir`, `swir16`, and the common `scl`. It can use the included inputs to exercise the product interface before personal acquisition.

The product contract is single-scene raster processing, numeric parameters, common-grid float outputs with NaN nodata, and JSON-compatible metrics. If a proposal needs a multi-date input graph, use a meaningful per-scene component now and retain the larger proposal for a later orchestration lab. Do not make a separate framework fork for one ambitious product in this lab.

Allow LLM assistance, but ask them to explain one function and one diagnostic query. Treat unreviewed scientific assumptions, silently substituted scenes and unknown pixels counted as real classes as more serious than cosmetic coding style.

## Schema and migration

No product-specific tables are introduced. Existing named inputs and outputs handle new bands and products. The narrow acquisition `assets.asset_key` CHECK constraint is broadened. Independent scientific assessments and a migration ledger are added.

The migration route makes a copy, retains the historical rows, and does not rewrite earlier file locations. An actual Lab 05 reference catalogue was migrated and compared row-for-row against its source. A migrated catalogue is not a portable imagery bundle; earlier paths may still point to its original workspace.

All Version 1 mutations use the local OS writer lock. The package stays serial. Older direct Lab 04 worker commands bypassed that coordinator lock; stop them before migration or common-catalogue work. Windows-specific locking code is included, but validation was executed on Linux.

## Recovery and marking

The optional abrupt-exit drill uses real imagery in a new workspace, exits with code 87 before publication, and leaves one unresolved attempt. Other unfinished requests are blocked by the catalogue's unresolved execution. Reconciliation records a reason, preserves the interrupted row and permits recovery within the remaining budget.

Shared behavior tests check real input integrity, reuse, all required outputs, QC history, request identity, input absence, native NDVI regression, independent MNDWI pixel arithmetic, an all-masked real scene, and extension source revisions. See [the validation record](../VALIDATION.md) for the executed checks.

Suggested marking is in the student handout. Require saved configurations and provenance rather than screenshots alone. A plausible map without reproducible inputs or an explained equation should not receive full implementation credit.

The next lab uses an interactive SNAP InSAR example to expose the SAR processing stages. Later labs can automate and package a workflow, then use QC and run evidence in the web interface. Personal projects will start from a scientific question and may span sensors, dates or several processing steps. See [the cross-course handoff](../docs/ML_HANDOFF.md) for how a project could continue in the machine learning course.

## Windows correction

The 16 November file flush correction and clearer CLI error summaries are included. See [Windows file flush correction](../docs/WINDOWS_HISTORY.md) for the original incident and recovery guidance.
