#!/usr/bin/env python3
"""Atomic, output-directory-independent reference-query authorization ledger."""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, tempfile, time
from pathlib import Path

def _digest(record: dict) -> str:
    payload = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()

def acquire(path: Path, record: dict, *, require_existing: bool = False) -> dict:
    path = Path(path).resolve()
    if require_existing and (not path.is_file() or path.is_symlink()):
        raise RuntimeError("AUTHORIZATION_LEDGER_MISSING")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with lock_path.open("a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        existing = []
        if path.exists():
            value = json.loads(path.read_text())
            if not isinstance(value, dict) or not isinstance(value.get("records"), list):
                raise RuntimeError("AUTHORIZATION_LEDGER_INVALID")
            existing = value["records"]
        # A formal authorization is consumed by semantic Problem identity.  A
        # caller must not regain permission by changing task/output/batch data.
        identity = {k: record[k] for k in ("problem_id", "problem_manifest_sha256")}
        if any(all(item.get(k) == v for k, v in identity.items()) for item in existing):
            raise RuntimeError("AUTHORIZATION_ALREADY_CONSUMED")
        committed = dict(record, state="CONSUMED", consumed_at_unix_s=time.time())
        committed["record_sha256"] = _digest(committed)
        output = {"schema": "tag_ch2_reference_authorization_ledger_v1", "records": existing + [committed]}
        fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(output, stream, indent=2, sort_keys=True); stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY); os.fsync(directory); os.close(directory)
        finally:
            if os.path.exists(temporary): os.unlink(temporary)
    return committed

def main() -> int:
    parser = argparse.ArgumentParser(); parser.add_argument("--ledger", type=Path, required=True); parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--require-existing", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(acquire(args.ledger, json.loads(args.record.read_text()),
                                 require_existing=args.require_existing), sort_keys=True)); return 0
    except Exception as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}, sort_keys=True)); return 1

if __name__ == "__main__": raise SystemExit(main())
