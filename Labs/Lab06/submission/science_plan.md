# My scientific product

**Name** Ernest Molczan

## Scientific question

How did the Normalized Difference Moisture Index (NDMI) change between mid-June and mid-August 2025 in the same usable forest area of Puszcza Niepołomicka? Compare the two scenes using the median of the pixel-by-pixel August-minus-June differences on their common valid area. Inspect the spatial pattern to see whether changes are widespread or concentrated near openings and edges.

## Method and required bands

Compute `NDMI = (ρB8A − ρB11) / (ρB8A + ρB11)` from Sentinel-2 Level-2A surface reflectance. B8A (`nir08`) is narrow near-infrared at about 865 nm. B11 (`swir16`) is shortwave infrared at about 1,610 nm, where vegetation reflectance responds to water absorption. Both bands have 20 m native resolution. Use the Scene Classification Layer (`scl`) to screen observations. NDMI is a unitless proxy for vegetation moisture. [USGS NDMI method](https://www.usgs.gov/landsat-missions/normalized-difference-moisture-index) · [Copernicus Sentinel-2 band specifications](https://documentation.v1.dataspace.copernicus.eu/APIs/SentinelHub/UserGuides/Sentinel2BandsComposites.html)

## Area of interest

Use a roughly 4.8 km² box in Puszcza Niepołomicka east of Kraków, labelled `niepolomice_forest`. The WGS84 bbox is `[20.29, 50.01, 20.32, 50.03]` in west, south, east, north order. In ESA WorldCover 2021 v200, 84,756 of the 86,400 pixel centres in the box fall in the tree-cover class (98.10%). This makes the box suitable for a forest-dominated comparison. Use the 2021 map to characterize the AOI and to cross-check the location of openings during interpretation. [Niepołomice Forest District](https://niepolomice.krakow.lasy.gov.pl/historia/-/asset_publisher/kCS6/content/oferta-edukacyjna) · [ESA WorldCover 2021 v200](https://doi.org/10.5281/zenodo.7254221)

## Acquisitions

| Acquisition UTC | Sentinel-2 Collection 1 Level-2A item | Tile cloud cover |
| --- | --- | ---: |
| 15 June 2025, 09:56:59 | [`S2C_T34UDA_20250615T095047_L2A`](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a/items/S2C_T34UDA_20250615T095047_L2A) | 0.000631% |
| 14 August 2025, 09:56:59 | [`S2C_T34UDA_20250814T095058_L2A`](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a/items/S2C_T34UDA_20250814T095058_L2A) | 0.164475% |

The scenes are 60 days apart within the same growing season. Both use Sentinel-2C, tile `34UDA`, and nearly the same UTC acquisition time. Earth Search metadata and the lab's window planner confirmed full AOI coverage for all three assets on the same 20 m grid. Tile cloud cover is a screening hint. Measure usable coverage inside the AOI after processing and report the common area before interpreting the paired comparison.

## Preparation and validity

- Use each reflectance asset's Collection 1 STAC scale and offset after checking them against its COG header during acquisition. The selected metadata lists scale `0.0001` and offset `−0.1` for both reflectance bands on both dates. The shared preparation applies this calibration once. SCL stays categorical.
- Use the shared 20 m UTM zone 34N grid (`EPSG:32634`). Align SCL with nearest-neighbour resampling, apply exclusions before continuous resampling, and keep the lab's minimum valid source fraction of `0.999` per output footprint.
- Exclude SCL classes `[0, 1, 2, 3, 6, 7, 8, 9, 10, 11]`. This applies the default screen and excludes open water for the forest-focused question. Keep valid vegetation and unvegetated land so openings remain visible.
- Compute the index only where both reflectances are finite and nonnegative, their sum exceeds `1e-6`, and the shared mask permits calculation. Write `NaN` for invalid observations. Use 80% minimum usable AOI coverage as the initial per-scene QC policy and report the fraction of the AOI usable on both dates.

## Outputs, metrics and sensitivity

- Publish a unitless `index` raster with a nominal range of `[-1, 1]` and a `low_ndmi` raster. Set the latter to 1 where usable NDMI falls below the cutoff, 0 for other usable observations, and `NaN` for unknown pixels. The runner supplies the `valid_mask` raster.
- Record median NDMI, low-NDMI fraction of usable observations, and observed and low-NDMI areas in m² for each request. For the date comparison, align the saved rasters, intersect their usable masks, and report the median paired NDMI change and the shared observed area in m².
- Vary `low_ndmi_cutoff` from `0.30` to `0.45` for the same August scene and compare the classified areas. These exploratory cutoffs test how sensitive the mapped low-index area is to the cutoff. Expect the NDMI and valid-mask values to stay the same and the low-NDMI area to stay the same or increase. Freeze a new manifest for the changed cutoff and check that it has a distinct request ID.

## Independent check

For each date, select several valid interior pixels with coincident native pixel centres. Read the raw B8A and B11 samples, apply the verified scale and offset by hand, and compare the resulting ratios and cutoff classes with the output rasters. For an arithmetic check, stored values of 5,000 and 3,000 give reflectances of 0.40 and 0.20 and NDMI of about 0.3333. This pixel should switch from class 0 at `0.30` to class 1 at `0.45`. Check that an excluded observation has `NaN` in both product layers and use a controlled input to exercise the near-zero denominator.

## Interpretation limits

Seasonal canopy development, differing illumination, wet soil, mixed pixels along clearings, and residual cloud or shadow can shift NDMI. Treat the two dates as a comparison of spectral conditions and inspect unusually low values against available imagery and SCL. Attributing a change to drought would require additional evidence such as meteorological observations or a longer time series.
