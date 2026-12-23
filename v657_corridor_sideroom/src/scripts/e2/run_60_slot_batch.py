"""Read-only schedule audit and isolated rehearsal. No real launch authority."""
import argparse
import csv
import json
from pathlib import Path

from scripts.c4.check_and_reserve_run_identity import DEFAULT_REGISTRY, _historical_run_ids, _load
from scripts.e2.make_multistart_plan_preview import BLOCKS, METHODS
from scripts.e2.multistart_contract import make_plan_key, resolve_scene_start

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "docs/chapter2/第二章60局实验槽位_未冻结.csv"
FIELDS = ("slot block order scene alias start_name repetition method cli algorithm_id strategy "
          "interface status seed plan_key run_id evidence start_delivery outcome coverage_percent "
          "explore_s explore_m return_status cleanup remote_verified anomaly resume").split()


def audit(plan, registry=DEFAULT_REGISTRY):
    with plan.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != FIELDS:
            raise ValueError("INVALID_HEADER")
        rows = list(reader)
    if len(rows) != 60:
        raise ValueError("EXPECTED_60_SLOTS")
    populated = any(row.get("seed") for row in rows)
    if populated and not registry.is_file():
        raise ValueError("MISSING_REGISTRY")
    entries = _load(registry)["reservations"] if populated else []
    ids = set(_historical_run_ids()) if populated else set()
    ids.update(str(e.get("run_id")) for e in entries)
    keys = {e.get("plan_key") for e in entries}
    paths = {Path(e["output"]).resolve() for e in entries if e.get("output")}
    seeds = {}
    result = []
    for i, row in enumerate(rows):
        block, order = divmod(i, 5)
        alias, rep, sequence = BLOCKS[block]
        method = sequence[order]
        cli, algorithm, strategy = METHODS[method]
        scene = "bookstore" if alias.startswith("B") else "corridor"
        start = resolve_scene_start(ROOT, scene, alias)
        interface = "S0_S1_GATE_ONLY" if alias in ("B0", "B1") else "ENGINEERING_PILOT_ONLY"
        expected = [str(i+1), str(block+1), str(order+1), scene, alias, start["start_name"],
                    str(rep), method, cli, algorithm, strategy, interface, "NOT_RUN"]
        if (None in row or None in row.values() or list(row.values())[:13] != expected
                or any(row[k] for k in FIELDS[17:])):
            raise ValueError(f"SLOT_CONTRACT_OR_PROGRESS {i+1}")
        seed, key, rid, evidence = (row[k] for k in FIELDS[13:17])
        if any((seed, key, rid, evidence)):
            if not all((seed, key, rid, evidence)):
                raise ValueError(f"PARTIAL_IDENTITY {i+1}")
            if not seed.isascii() or not seed.isdecimal() or int(seed) >= 2**32:
                raise ValueError(f"INVALID_SEED {i+1}")
            if seeds.setdefault(block, int(seed)) != int(seed) or len(set(seeds.values())) != len(seeds):
                raise ValueError(f"BLOCK_SEED_CONFLICT {i+1}")
            if key != make_plan_key(start, algorithm, rep, int(seed)) or key in keys:
                raise ValueError(f"PLAN_KEY_CONFLICT {i+1}")
            if (not rid.isascii() or not rid.isdecimal() or rid.startswith("0")
                    or rid in ids or rid in {"75001", "76002", "77002", "78002"}):
                raise ValueError(f"RUN_ID_CONFLICT {i+1}")
            path = Path(evidence).resolve()
            if (not Path(evidence).is_absolute() or path in paths or path.exists()
                    or any(path.parent == other.parent and (
                        path.name.startswith(other.name + ".") or other.name.startswith(path.name + "."))
                           for other in paths)
                    or Path(evidence).is_symlink() or any(
                        p.name.startswith(path.name + ".") for p in path.parent.iterdir())):
                raise ValueError(f"EVIDENCE_CONFLICT {i+1}")
            keys.add(key)
            ids.add(rid)
            paths.add(path)
        result.append(dict(slot=i+1, block=block+1, start=alias, method=method,
                           cli=cli, interface=interface, identity="CHECKED" if key else "UNSET",
                           executable=False))
    if seeds and any(r["identity"] == "UNSET" for r in result):
        raise ValueError("MIXED_PLAN")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--rehearse", choices=("init", "advance", "status", "review", "reconcile"))
    parser.add_argument("--state", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--fault")
    parser.add_argument("--through", type=int)
    parser.add_argument("--plan", type=Path, default=PLAN)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--slots", nargs="+", type=int, choices=range(1, 61))
    group.add_argument("--blocks", nargs="+", type=int, choices=range(1, 13))
    args = parser.parse_args()
    try:
        if args.rehearse:
            from scripts.e2.slot_rehearsal import dispatch
            if (not args.state or args.plan != PLAN or args.slots or args.blocks or
                    (args.rehearse=="review") != (args.through is not None) or
                    (args.limit is not None and args.rehearse!="advance")):
                parser.error("INVALID_REHEARSAL_ARGUMENTS")
            status = dispatch(args.state, args.rehearse, 5 if args.limit is None else args.limit,
                              args.fault, args.through)
            print(json.dumps(status))
            if status["state"] == "HOLD":
                raise SystemExit(78)
            return
        if any(v is not None for v in (args.state,args.through,args.limit,args.fault)):
            parser.error("DRY_RUN_ONLY")
        rows = audit(args.plan)
    except (OSError, ValueError, csv.Error, KeyError, TypeError) as exc:
        parser.error(str(exc))
    for row in rows:
        if ((not args.slots or row["slot"] in args.slots)
                and (not args.blocks or row["block"] in args.blocks)):
            print(json.dumps(row))


if __name__ == "__main__":
    main()
