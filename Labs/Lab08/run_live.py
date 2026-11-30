"""Compatibility entry point for the earlier one-command live demo."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from eo_processing import qc, reporting, runner
from eo_processing.common import write_json
from eo_processing.workflow import prepare_live


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--bbox", nargs=4, type=float, default=[19.91, 50.04, 19.94, 50.06])
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--scenes", type=int, default=2)
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        config = Path(directory) / "live.json"
        write_json(config, {
            "schema_version": 1,
            "discovery": {"bbox": args.bbox, "lookback_days": args.days, "scene_count": args.scenes},
            "processing": {"product": "mndwi"},
            "qc": {},
        })
        prepared = prepare_live(config, args.workspace)
    print(f"Downloaded {prepared['network_bytes']:,} bytes from source assets.")
    result = runner.run(prepared["manifest"])
    qc.assess(prepared["manifest"])
    report = reporting.report(prepared["manifest"], args.workspace / "report")
    print(f"Report: {report['html']}")
    if not result["complete"]:
        raise SystemExit("Some requests did not complete. See the report for attempt errors.")


if __name__ == "__main__":
    main()
