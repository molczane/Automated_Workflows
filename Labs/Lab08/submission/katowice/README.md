# Katowice InSAR · 8–20 December 2019

**Raising the coherence cutoff from 0.35 to 0.55 removed 68,347 usable pixels (34.3%).** Both assessments fell below the required 15% coverage. This pair illustrates how the quality rules affect a displacement profile. It does not establish ground motion across the study area.

![Wrapped phase and coherence along A–B, with a diagnostic displacement profile relative to a local box](katowice.png)

## What changed when the cutoff increased?

The two Sentinel-1B acquisitions cover ascending track 175, IW2, VV, bursts 6 and 7. SNAP used a 10 × 3 coherence window (range × azimuth), followed by Goldstein filtering, SNAPHU unwrapping and terrain correction. Both assessments used the same 4,440,513 study-area pixels.

| Assessment | Minimum coherence | Usable pixels | Coverage | Reference pixels | Decision |
|---|---:|---:|---:|---:|---|
| 1 | 0.35 | 199,058 | 4.48% | 29,104 | Rejected |
| 2 | 0.55 | 130,711 | 2.94% | 17,836 | Rejected |

[Query 1 results](qc.csv) show one processing attempt, `attempt-7aa1864a9de940f3aecd3e4c7182ffe7`. Raising the cutoff changed which pixels contributed to the assessment. Changing the coherence window itself would change the interferogram calculation and require a new processing request.

## Why does the original profile have no usable samples?

The line runs 11.72 km from A (18.500° E, 50.068° N) to B (18.660° E, 50.046° N). Of 300 samples, 231 pass the lower coherence cutoff and 153 pass the higher one. **None belongs to component 13**, which contains the original reference. The line crosses components 7, 10 and 14, with 48 unassigned samples. Each independently unwrapped component has its own arbitrary zero. Plotting them together against the original reference would imply a common zero that the data do not support.

### Local comparison

To isolate the effect of coherence, I centered a 0.01° × 0.01° reference box at the transect midpoint (18.580° E, 50.057° N). Both cutoffs select component 10. The local profile retains **156 samples at 0.35 and 110 at 0.55**. Its coverage of the full study area is still only 8.44% and 5.82%, respectively. This diagnostic leaves the two recorded assessments unchanged.

The gold band marks five adjacent samples at 4.58–4.74 km. Their coherence ranges from 0.367 to 0.504, so all five disappear at 0.55. A nearby trough at 4.82 km (18.5658° E, 50.0589° N) reaches −17.1 mm relative to the local median. Its coherence of 0.552 barely clears the stricter cutoff. Positive values point toward the radar. The small offset of +0.081 mm on shared samples comes from recalculating the reference median.

See the [300 transect samples](transect.csv) for the coordinates, coherence, component and relative line-of-sight values in millimetres. Blank values mark excluded samples.

SNAPHU warned on both runs that the configured 200-pixel tile overlap was small. The isolated minimum and limited component coverage warrant caution. These observations alone cannot determine whether the trough represents physical displacement.

## What did the January pair reuse?

[Query 2 results](stages.csv) show that the 20 December split and orbit stage took 11.28 seconds in the first pair and 0.12 seconds to reuse in the second. Its input remained identical when it switched from secondary to reference. The runner processed the 1 January acquisition separately. The two inputs first meet at Back-Geocoding, so alignment, interferogram formation, filtering, unwrapping and terrain correction ran again for the new pair.

The [notebook](../../Lab08_Katowice_InSAR.ipynb) reproduces the comparison and exports the [course SQL queries](../../lab-insar/queries.sql) from the local catalogue in `work/katowice`. Run it from `Labs/Lab08` with the project Python environment. The [inventory](../../config/insar/katowice_inventory.json) lists all three scene identifiers.
