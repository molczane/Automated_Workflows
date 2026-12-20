"""Check configurable observation geometry and the SNAP graph inputs."""
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pytest
from affine import Affine

from eo_processing.common import read_json, write_json
from eo_processing.insar import parse_config
from eo_processing.insar_backends import GRAPHS
from eo_processing.insar_report import SampleStatus, transect


def pair_config(tmp_path, size):
    config = read_json(Path(__file__).parents[1] / "config/sentinel1_snap.json")
    config["inventory"] = "inventory.json"
    config["sentinel1"] = {"direction": "DESCENDING", "polarization": "HH"}
    inventory = []
    for day, first in zip(config["pair"].values(), (3, 4)):
        for offset in range(size):
            number = 60443 + offset
            inventory.append({"date": day, "burst_id": f"029_{number:06d}_IW3",
                              "parent": "S1A_IW_SLC__" + day.replace("-", ""),
                              "granule": f"S1_{number:06d}_IW3_{day.replace('-', '')}T104300_HH_AAAA-BURST",
                              "snap_index": first + offset})
    write_json(tmp_path / "inventory.json", inventory)
    path = tmp_path / "pair.json"
    write_json(path, config)
    return path, inventory


@pytest.mark.parametrize("size", (1, 2))
def test_matched_bursts_with_different_indices_on_each_day(tmp_path, size):
    path, inventory = pair_config(tmp_path, size)
    config, rows = parse_config(path)
    assert config["sentinel1"] == {"direction": "DESCENDING", "polarization": "HH",
                                  "track": 29, "swath": "IW3",
                                  "burst_ids": [r["burst_id"] for r in inventory[:size]]}
    assert [row["snap_index"] for row in rows] == [row["snap_index"] for row in inventory]
    inventory.pop()
    write_json(tmp_path / "inventory.json", inventory)
    with pytest.raises(ValueError, match="same burst IDs"):
        parse_config(path)


def test_snap_graph_uses_configured_geometry():
    split = ElementTree.parse(GRAPHS / "split.xml")
    parameters = split.find("./node[@id='Split']/parameters")
    assert parameters.findtext("subswath") == "${swath}"
    assert parameters.findtext("selectedPolarisations") == "${pol}"
    assert parameters.findtext("firstBurstIndex") == "${first}"
    assert parameters.findtext("lastBurstIndex") == "${last}"
    assert ElementTree.parse(GRAPHS / "wrapped.xml").find("./node[@id='ESD']") is not None
    assert ElementTree.parse(GRAPHS / "wrapped_single.xml").find("./node[@id='ESD']") is None


def test_transect_distance_outside_poland():
    grid = {"crs": "EPSG:4326", "transform": Affine(0.2, 0, 120, 0, -0.2, -32)}
    values = np.zeros((10, 10))
    endpoints = [[121, -32.5], [121, -33.5]]
    reasons = np.full(values.shape, SampleStatus.VALID, dtype="uint8")
    _, _, _, _, distance, _, _ = transect(grid, values, endpoints, reasons)
    assert distance[-1] == pytest.approx(110.9, abs=0.1)
