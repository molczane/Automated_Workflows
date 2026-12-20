# Kraków reference inputs

Contains modified Copernicus Sentinel data (2025). The source is the
[Element 84 Earth Search STAC item](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a/items/S2C_T34UDA_20250615T095047_L2A).
Acquired 15 June 2025 at 09:56:59 UTC. Tile 34UDA. The WGS 84 bounding box is
`[19.91, 50.04, 19.94, 50.06]`.

The three GeoTIFFs are native pixel subsets of B03 (green), B11 (SWIR) and
the scene classification layer. They retain source data type, grid and
radiometric metadata. `manifest.json` records the source windows, URLs,
byte counts and SHA-256 checksums. The original STAC item is included.
