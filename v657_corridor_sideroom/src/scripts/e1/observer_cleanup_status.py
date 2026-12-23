#!/usr/bin/env python3
"""Production G8 Observer cleanup/flush status evaluator."""
import argparse, json, pathlib

def evaluate(process_rc, shutdown_path, ready_path, run_id):
    process_ok = int(process_rc) == 0
    flush_ok = False
    try:
        shutdown=json.loads(pathlib.Path(shutdown_path).read_text())
        ready=json.loads(pathlib.Path(ready_path).read_text())
        flush_ok=(shutdown.get("shutdown_observed") is True and shutdown.get("flush_complete") is True and ready.get("run_id")==run_id and ready.get("episode_id")==run_id)
    except (OSError, ValueError, TypeError):
        flush_ok=False
    return {"cleanup_nav_stall_observer_process":"CONFIRMED" if process_ok else "CLEANUP_UNCONFIRMED","nav_stall_observer_flush":"CONFIRMED" if flush_ok else "CLEANUP_UNCONFIRMED","cleanup_nav_stall_observer":"CONFIRMED" if process_ok and flush_ok else "CLEANUP_UNCONFIRMED"}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--process-exit",type=int,required=True); ap.add_argument("--shutdown",required=True); ap.add_argument("--ready",required=True); ap.add_argument("--run-id",required=True); a=ap.parse_args(); print(json.dumps(evaluate(a.process_exit,a.shutdown,a.ready,a.run_id),sort_keys=True))
if __name__=="__main__": main()
