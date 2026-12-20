"""Small rasters generated in temporary directories for optical software tests."""
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import Affine, from_origin

from eo_processing import database
from eo_processing.acquisition import COLLECTION, make_plan
from eo_processing.common import file_hash, read_json, write_json
from eo_processing.planning import freeze


@pytest.fixture
def optical_bundle(tmp_path):
    root = tmp_path / "bundle"
    root.mkdir()
    config = read_json(Path(__file__).parents[1] / "config/sentinel2_optical.json")
    areas = {"river": config["discovery"]["bbox"], "east": [19.95, 50.04, 19.98, 50.06]}
    collection = {"complete": True, "collection": COLLECTION, "members": [], "transfers": [],
                  "downloaded_at": "2025-06-06T00:00:00Z"}
    bands = {"red": (10, 1500), "nir": (10, 2450), "green": (10, 2300), "swir16": (20, 1700), "scl": (20, 4)}
    for day in (3, 4, 5):
        item_id = f"S2_TEST_202506{day:02d}"
        item = {"id": item_id, "collection": COLLECTION, "assets": {},
                "properties": {"datetime": f"2025-06-{day:02d}T09:46:37Z", "proj:code": "EPSG:32634"}}
        for band, (posting, _) in bands.items():
            dtype = "uint8" if band == "scl" else "uint16"
            item["assets"][band] = {
                "href": f"https://example.test/{item_id}/{band}.tif",
                "type": "image/tiff; application=geotiff; profile=cloud-optimized",
                "raster:bands": [{"data_type": dtype, "nodata": 0, "scale": 1 if band == "scl" else 0.0001,
                                  "offset": 0 if band == "scl" else -0.1}],
                "proj:transform": list(from_origin(412000, 5555000, posting, posting))[:6],
                "proj:shape": [24000 // posting, 28000 // posting],
            }
        item_file = f"{item_id}.json"
        write_json(root / item_file, item)
        for area, bbox in areas.items():
            member = {"member_id": f"{item_id}-{area}", "item_file": item_file, "aoi_name": area, "bands": {}}
            for band, (_, value) in bands.items():
                plan = make_plan(item, band, bbox)
                path = root / f"{member['member_id']}-{band}.tif"
                height, width = plan["shape"]
                if band == "scl":
                    values = np.full((height, width), 8 if day == 3 else value, dtype=plan["dtype"])
                else:
                    row, col = np.indices((height, width))
                    values = (value + (row + 2 * col) % 31).astype(plan["dtype"])
                with rasterio.open(path, "w", driver="GTiff", height=height, width=width, count=1,
                                   dtype=plan["dtype"], crs=plan["crs"], nodata=plan["nodata"],
                                   transform=Affine(*plan["transform"])) as raster:
                    raster.write(values, 1)
                    raster.scales = (plan["scale"],)
                    raster.offsets = (plan["offset"],)
                member["bands"][band] = {"file": path.name, "plan": plan, "size_bytes": path.stat().st_size,
                                         "sha256": file_hash(path)}
            collection["members"].append(member)
    write_json(root / "manifest.json", collection)
    return root


@pytest.fixture
def workspace(tmp_path, optical_bundle):
    root = tmp_path / "workspace"
    root.mkdir()
    catalogue = root / "catalogue.sqlite"
    database.initialize(catalogue)
    database.register_bundle(catalogue, optical_bundle)
    jobs = []
    for member in read_json(optical_bundle / "manifest.json")["members"]:
        jobs.append({"member_id": member["member_id"] + "-mndwi",
                     "item_id": member["item_file"].removesuffix(".json"),
                     "aoi_bbox": member["bands"]["scl"]["plan"]["aoi_bbox"], "product": "mndwi",
                     "parameters": {"threshold": 0.0}})
    config = root / "batch_config.json"
    write_json(config, {"database": str(catalogue), "workspace": str(root), "max_attempts": 2, "jobs": jobs})
    freeze(config, root / "batch.json")
    return root
