"""Set up and process one stitched Sentinel-1 interferogram."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import yaml

from . import __version__
from .config import LOCK_DIR, Project, from_psds, save_project
from .diagnostics import redact
from .io import project_lock


def resolved(value: str) -> Path:
    return Path(value).expanduser().resolve()


def init(args) -> Path:
    path = args.root / "project.yaml"
    with project_lock(args.root / LOCK_DIR / "project.lock"):
        if path.exists():
            raise ValueError(f"{path} already exists. Edit it or choose a new project root.")
        if args.stack and not args.from_psds:
            raise ValueError("--stack is used with --from-psds")
        if args.from_psds:
            document = from_psds(yaml.safe_load(args.from_psds.read_text(encoding="utf-8")),
                                 args.stack, args.swath, args.burst_id)
        elif args.template:
            document = yaml.safe_load(args.template.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise ValueError("Template must be a project settings mapping")
        else:
            document = {"schema_version": 1, "project": {"name": args.root.name},
                        "aoi": {"bbox": None}, "sentinel1": {}}
        if args.name:
            document["project"]["name"] = args.name
        if args.bbox:
            document["aoi"] = {"bbox": args.bbox}
        pair = document.setdefault("pair", {})
        for key in ("reference", "secondary"):
            if value := getattr(args, key):
                pair[key] = value
        if not {"reference", "secondary"} <= set(pair):
            raise ValueError("Supply both --reference and --secondary as UTC dates")
        s1 = document.setdefault("sentinel1", {})
        for key in ("track", "direction", "swath", "polarization"):
            value = getattr(args, key)
            if value is not None:
                s1[key] = value
        if args.burst_id:
            s1["burst_ids"] = args.burst_id
        if args.seam_mode:
            document.setdefault("stitch", {})["mode"] = args.seam_mode
        return save_project(args.root, document)


def _run(args, project: Project) -> int:
    from .inputs import discover_local, read_csv
    from .native import acquire
    from .product import build

    free = shutil.disk_usage(project.root).free / (1024 ** 3)
    minimum = project.config["quality"]["minimum_free_gb"]
    if free < minimum:
        raise RuntimeError(f"{free:.1f} GiB free in {project.root}. Project minimum is {minimum} GiB.")
    if args.slc_root:
        scenes = discover_local(args.slc_root, project)
        source = {"kind": "local_compass", "directory": str(args.slc_root)}
    elif args.inputs:
        scenes = read_csv(args.inputs, project)
        source = {"kind": "input_csv", "path": str(args.inputs)}
    else:
        scenes, source = acquire(project)
    _, ready = build(project, scenes, source, force=args.force)
    return int(not ready)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="interferogram-baseline", description="Form one Sentinel-1 interferogram")
    result.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = result.add_subparsers(dest="command", required=True)
    item = commands.add_parser("init", help="Create a two date project")
    item.add_argument("--root", type=resolved, required=True)
    source = item.add_mutually_exclusive_group()
    source.add_argument("--template", type=resolved)
    source.add_argument("--from-psds", type=resolved, help="Import settings from a PS/DS project.yaml")
    item.add_argument("--stack", help="Sentinel-1 stack name in the imported PS/DS project")
    item.add_argument("--name")
    item.add_argument("--reference", help="Reference UTC date (YYYY-MM-DD)")
    item.add_argument("--secondary", help="Secondary UTC date (YYYY-MM-DD)")
    item.add_argument("--bbox", type=float, nargs=4, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    item.add_argument("--track", type=int)
    item.add_argument("--direction", type=str.upper, choices=("ASCENDING", "DESCENDING"))
    item.add_argument("--swath", type=str.upper, choices=("IW1", "IW2", "IW3"))
    item.add_argument("--polarization", type=str.upper, choices=("VV", "HH"))
    item.add_argument("--burst-id", action="append", help="Full burst ID. Repeat to select an adjacent burst.")
    item.add_argument("--seam-mode", choices=("mask", "align"))
    for command, help_text in (
        ("catalog", "Find Sentinel-1 bursts on the two specified UTC dates"),
        ("prepare", "Validate and pin the burst selection for download"),
        ("run", "Stitch the two complex acquisitions and form an interferogram"),
    ):
        item = commands.add_parser(command, help=help_text)
        item.add_argument("--root", type=resolved, required=True)
        if command == "catalog":
            item.add_argument("--refresh", action="store_true")
        if command == "run":
            source = item.add_mutually_exclusive_group()
            source.add_argument("--slc-root", type=resolved, help="Existing COMPASS gslcs directory")
            source.add_argument("--inputs", type=resolved, help="CSV of aligned complex input rasters")
            item.add_argument("--force", action="store_true", help="Recompute this pair")
    return result


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "init":
            print(f"Project: {init(args)}")
            return 0
        project = Project.load(args.root)
        with project_lock(project.paths()["lock"]):
            if args.command == "catalog":
                from .catalog import discover
                discover(project, refresh=args.refresh)
            elif args.command == "prepare":
                from .native import prepare
                print(f"Prepared: {prepare(project)}")
            else:
                return _run(args, project)
        return 0
    except (ValueError, OSError, RuntimeError, KeyError, ImportError, yaml.YAMLError) as exc:
        print(f"interferogram-baseline: {redact(str(exc))}", file=sys.stderr)
        return 1
