"""Command line entry point. All example commands fit on a single line."""
import argparse
import json
from pathlib import Path
import sys
from . import __version__
from .common import file_hash, read_json, write_json
from . import database as db
from .planning import environment, freeze
from .runner import run, reconcile


def check_core():
    root=Path(__file__).parent
    path=root/"data"/"core_manifest.json"
    expected=read_json(path)
    changed=[name for name,sha in expected.items() if not (root/name).is_file() or file_hash(root/name)!=sha]
    actual={p.relative_to(root).as_posix() for p in root.rglob("*") if p.suffix in (".py",".sql")}
    changed+=sorted(actual-set(expected))
    return {"version":__version__,"identical_to_release":not changed,"identical_to_class_release":not changed,"changed_files":changed}


def main(argv=None):
    p=argparse.ArgumentParser(description="Sentinel-1 and Sentinel-2 processing")
    p.add_argument("--version",action="version",version=__version__)
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("doctor",help="Show runtime and packaged core verification")
    sub.add_parser("check-core",help="Check core files against the packaged release")
    for name in ("init","inputs","integrity"):
        sp=sub.add_parser(name);sp.add_argument("--database",required=True)
        if name == "init":
            sp.add_argument("--project-root")
    sp=sub.add_parser("migrate");sp.add_argument("--database",required=True);sp.add_argument("--destination",required=True)
    sp=sub.add_parser("prepare",help="Discover and download live inputs, then freeze a configured batch")
    sp.add_argument("--config",required=True);sp.add_argument("--workspace",required=True);sp.add_argument("--database")
    sp.add_argument("--project-root")
    sp=sub.add_parser("register");sp.add_argument("--database",required=True);sp.add_argument("--bundle",required=True)
    sp=sub.add_parser("relink",help="Register a verified destination copy of an artifact")
    sp.add_argument("--database",required=True);sp.add_argument("--artifact",required=True);sp.add_argument("--file",required=True)
    sp=sub.add_parser("adopt",help="Adopt a copied legacy workspace using its previous project root")
    sp.add_argument("--manifest",required=True);sp.add_argument("--old-root",required=True);sp.add_argument("--project-root",required=True)
    sp=sub.add_parser("search");sp.add_argument("--bbox",nargs=4,type=float,required=True);sp.add_argument("--interval",required=True);sp.add_argument("--max-items",type=int,default=20);sp.add_argument("--out",required=True)
    sp=sub.add_parser("acquire");sp.add_argument("--config",required=True);sp.add_argument("--destination",required=True)
    sp=sub.add_parser("plan");sp.add_argument("--config",required=True);sp.add_argument("--out",required=True)
    sp.add_argument("--project-root")
    sp=sub.add_parser("run");sp.add_argument("--manifest",required=True);sp.add_argument("--retry-failed",action="store_true");sp.add_argument("--reason")
    sp.add_argument("--tools-config", help="Local InSAR executable paths in a JSON file")
    sp=sub.add_parser("status");sp.add_argument("--manifest",required=True);sp.add_argument("--out")
    sp=sub.add_parser("assess");sp.add_argument("--manifest",required=True);sp.add_argument("--minimum-valid-fraction",type=float,help="Override the batch QC coverage threshold");sp.add_argument("--minimum-coherence",type=float,help="Override the InSAR coherence threshold")
    sp.add_argument("--analysis-config", help="InSAR AOI, reference box and transect for existing outputs")
    sp=sub.add_parser("report");sp.add_argument("--manifest",required=True);sp.add_argument("--out",required=True);sp.add_argument("--compare",help="Second assessed InSAR manifest for the same pair")
    sp.add_argument("--analysis-config", help="InSAR analysis configuration used for assessment")
    sp=sub.add_parser("reconcile");sp.add_argument("--manifest",required=True);sp.add_argument("--attempt",required=True);sp.add_argument("--reason",required=True)
    args=p.parse_args(argv)
    try:
        command=args.command
        code=0
        if command=="doctor":
            result={"environment":environment(),"core":check_core()}
        elif command=="check-core":
            result=check_core();code=0 if result["identical_to_class_release"] else 2
        elif command=="init":
            result={"database":db.initialize(args.database, args.project_root)}
        elif command=="migrate":
            result=db.migrate_copy(args.database,args.destination)
        elif command=="adopt":
            from .portability import adopt
            result=adopt(args.manifest,args.old_root,args.project_root)
        elif command=="relink":
            result=db.relink(args.database,args.artifact,args.file)
        elif command == "prepare" and read_json(args.config).get("workflow") == "insar-pair":
            from .insar import prepare
            result = prepare(args.config, args.workspace, args.database, project_root=args.project_root)
        elif command in ("run", "status", "assess", "report", "reconcile") and read_json(args.manifest).get("workflow") == "insar-pair-v1":
            from . import insar, insar_report
            if command == "run":
                result = insar.run(args.manifest, retry_failed=args.retry_failed, reason=args.reason, tools_config=args.tools_config)
                code = 0 if result["complete"] else 2
            elif command == "status":
                result = insar_report.status(args.manifest)
                if args.out:
                    write_json(args.out, result)
            elif command == "assess":
                result = insar_report.assess(args.manifest, args.minimum_coherence, args.minimum_valid_fraction,
                                             analysis_config=args.analysis_config)
            elif command == "reconcile":
                result = insar.reconcile(args.manifest, args.attempt, args.reason)
            else:
                result = insar_report.report(args.manifest, args.out, args.compare, analysis_config=args.analysis_config)
        elif command=="prepare":
            from .workflow import prepare_live
            result=prepare_live(args.config,args.workspace,args.database,project_root=args.project_root)
        elif command=="register":
            result=db.register_bundle(args.database,args.bundle)
        elif command=="search":
            from .acquisition import search
            result=search(args.bbox,args.interval,args.max_items)
            write_json(args.out,result)
        elif command=="acquire":
            from .acquisition import acquire
            result=acquire(args.config,args.destination)
        elif command=="plan":
            result=freeze(args.config,args.out,project_root=args.project_root)
        elif command=="run":
            if args.tools_config:
                raise ValueError("--tools-config requires an InSAR manifest")
            result=run(args.manifest,args.retry_failed,args.reason)
            code=0 if result["complete"] else 2
            result={**result,"members":[{**{k:r[k] for k in ("member_id","state","reason","attempts_used")},
                    "last_attempt":r["attempts"][-1] if r["attempts"] else None} for r in result["members"]]}
        elif command=="reconcile":
            result=reconcile(args.manifest,args.attempt,args.reason)
        elif command=="assess":
            if args.analysis_config:
                raise ValueError("--analysis-config requires an InSAR manifest")
            if args.minimum_coherence is not None:
                raise ValueError("--minimum-coherence requires an InSAR manifest")
            from .qc import assess
            result=assess(args.manifest,args.minimum_valid_fraction)
        elif command in ("status","report"):
            if command == "report" and args.analysis_config:
                raise ValueError("--analysis-config requires an InSAR manifest")
            if command == "report" and args.compare:
                raise ValueError("--compare requires an InSAR manifest")
            from .reporting import status,report
            result=status(args.manifest) if command=="status" else report(args.manifest,args.out)
            if command=="status" and args.out:
                write_json(args.out,result)
                result={"saved":str(Path(args.out).resolve()),"counts":result["counts"]}
        elif command=="inputs":
            with db.connect(args.database,readonly=True) as c:
                result=[dict(r) for r in c.execute("SELECT artifact_id,json_extract(lineage_json,'$.item_id') AS item_id,json_extract(lineage_json,'$.asset_key') AS band,json_extract(lineage_json,'$.aoi.bbox') AS bbox FROM processing_artifacts WHERE source_artifact_id IS NOT NULL ORDER BY item_id,band")]
        elif command=="integrity":
            with db.connect(args.database,readonly=True) as c:
                result={"integrity":c.execute("PRAGMA integrity_check").fetchone()[0],"foreign_key_violations":[list(r) for r in c.execute("PRAGMA foreign_key_check")]}
        print(json.dumps(result,indent=2,allow_nan=False))
        return_code=code
    except Exception as exc:
        print(json.dumps({"status":"failed","error_type":type(exc).__name__,"error":str(exc)}),file=sys.stderr)
        return_code=1
    if return_code:
        raise SystemExit(return_code)


if __name__=="__main__":
    main()
