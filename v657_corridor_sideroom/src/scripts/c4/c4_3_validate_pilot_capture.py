#!/usr/bin/env python3
"""Offline validator for immutable C4-3 capture/selection records."""
from __future__ import annotations
import argparse,csv,hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path[:0]=[str(ROOT/"scripts/c4")]
import c4_3_pilot_capture as capture
import c4_3_selection_protocol as selection
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--protocol",type=Path,required=True);ap.add_argument("--configuration",type=Path,required=True);ap.add_argument("--records",type=Path,required=True);ap.add_argument("--output",type=Path,required=True);a=ap.parse_args()
    p=selection.validate_protocol(a.protocol); c=capture.load_config(a.configuration); raw=json.loads(a.records.read_text()); records=capture.build_records(p,raw)
    statuses={r["selection_status"] for r in records}; result={"schema":"tag_ch2_c4_pilot_capture_validation_v1","status":"PASS","evidence_type":"SYNTHETIC_TEST","selection_protocol_id":p["selection_protocol_id"],"capture_configuration_id":c["capture_configuration_id"],"record_count":len(records),"selected_count":sum(r["selection_status"]=="SELECTED_PRE_QUERY" for r in records),"statuses":sorted(statuses),"records_sha256":hashlib.sha256(a.records.read_bytes()).hexdigest()}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,indent=2,sort_keys=True)+"\n");print(json.dumps(result,sort_keys=True));return 0
if __name__=="__main__":
    try:raise SystemExit(main())
    except Exception as e: print(json.dumps({"status":"FAIL","error":str(e)},sort_keys=True),file=sys.stderr);raise SystemExit(1)
