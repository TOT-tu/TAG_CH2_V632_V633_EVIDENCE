"""Bound one already admitted Docker attachment. Only the wrapper may stop/remove."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import time

# Capture gets 1950 seconds. Leave time for launch overhead and finalization.
ATTACH_SECONDS = 2100


def supervise(cid, evidence):
    started = time.monotonic()
    interrupted = Path(evidence + ".interrupt")
    reason = "INTERRUPTED"
    rc = 78
    if not interrupted.exists():
        with open(evidence + ".container.log", "xb") as log:
            client = subprocess.Popen(["docker", "start", "-a", cid], stdout=log,
                                      stderr=subprocess.STDOUT, start_new_session=True)
            try:
                while not interrupted.exists():
                    remaining = ATTACH_SECONDS - (time.monotonic() - started)
                    if remaining <= 0:
                        reason = "TIMEOUT"
                        break
                    try:
                        rc = client.wait(timeout=min(remaining, .25))
                        reason = "RETURNED"
                        break
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                # Never forward a signal to the container through the attached CLI.
                if client.poll() is None:
                    client.kill()
                    client.wait(timeout=5)
    with open(evidence + ".attach.json", "x") as stream:
        json.dump(dict(container_id=cid, reason=reason, limit_s=ATTACH_SECONDS,
                       elapsed_s=time.monotonic() - started, client_exit=rc if reason == "RETURNED" else None),
                  stream)
    return rc if rc >= 0 else 128 - rc


if __name__ == "__main__":
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: Path(sys.argv[2] + ".interrupt").touch())
    sys.exit(supervise(*sys.argv[1:]))
