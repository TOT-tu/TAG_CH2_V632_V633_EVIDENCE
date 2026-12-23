#!/usr/bin/env python3
"""Pure offline runtime-environment comparison used by the formal wrapper.

The comparison contract is intentionally kept identical to the former inline
PYG0 block in ``run_ch2_formal_bookstore.sh``.  This module does not inspect
Docker itself and never starts or removes a container.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any


HOST_AUTHORITY = "/run/user/1000/gdm/Xauthority"
EXPECTED = {
    "image_id": "sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59",
    "runtime": "runc",
    "network": "bridge",
    "shm_bytes": 1073741824,
    "ROS_LOCALHOST_ONLY": "0",
    "DISPLAY": ":0",
    "XAUTHORITY": "/tmp/c1_xauth",
    "LIBGL_ALWAYS_SOFTWARE": "0",
    "NVIDIA_DRIVER_CAPABILITIES": "all",
    "QT_X11_NO_MITSHM": "1",
}


def _env(record: dict[str, Any]) -> dict[str, str]:
    entries = record["Config"]["Env"]
    if not isinstance(entries, list):
        raise ValueError("Config.Env must be a list")
    result: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, str) or "=" not in entry:
            raise ValueError("Config.Env contains a malformed entry")
        key, value = entry.split("=", 1)
        result[key] = value
    return result


def compare_runtime_environment(record: dict[str, Any], mode: str) -> dict[str, Any]:
    """Build the established comparison JSON from one Docker inspect record."""
    host = record["HostConfig"]
    env = _env(record)
    actual = {
        "image_id": record["Image"],
        "runtime": host["Runtime"],
        "network": host["NetworkMode"],
        "shm_bytes": host["ShmSize"],
        **{key: env.get(key, "NOT_VERIFIED") for key in EXPECTED
           if key not in {"image_id", "runtime", "network", "shm_bytes"}},
    }
    mounts = record["Mounts"]
    if not isinstance(mounts, list):
        raise ValueError("Mounts must be a list")
    auth_readonly = any(
        mount["Destination"] == EXPECTED["XAUTHORITY"] and mount["RW"] is False
        for mount in mounts
    )
    rows = {
        key: {"historical": value, "actual": actual[key], "match": value == actual[key]}
        for key, value in EXPECTED.items()
    }
    value = {
        "schema": "tag_ch2_endgame_runtime_comparison_v1",
        "comparison": rows,
        "xauthority_read_only": auth_readonly,
        "host_display_probe": (
            "PASS" if mode in ("--real-execution-authorized", "--calibration", "--readiness-only")
            else "NOT_APPLICABLE"
        ),
        "ros_domain_id": env.get("ROS_DOMAIN_ID"),
        "historical_ros_domain_id": "223 (75001)",
        "configured_rmw": env.get("RMW_IMPLEMENTATION", "<unset>"),
        "actual_rmw": "NOT_VERIFIED_UNTIL_CAPTURE_DIRECT_QUERY",
        "user_config": record["Config"]["User"],
        "mounts": mounts,
        "expected_differences": [
            "new source/build identities",
            "isolated validation and evidence mounts",
            "new run id",
            "frozen Bookstore start spawn identity",
            "formal comparison Endgame off",
        ],
    }
    value["pass"] = all(row["match"] for row in rows.values()) and auth_readonly
    return value


def check_bindings(value, record, args):
    sources = {
        "/workspace/tag_ch2_ws": (args.repo, False),
        "/workspace/frontier_exploration_ros2": (args.explorer, False),
        "/runtime_source": (args.checkout, False),
        "/validation": (args.deployment, False),
        "/evidence_parent": (args.parent, True),
        "/tmp/.X11-unix": ("/tmp/.X11-unix", True),
        EXPECTED["XAUTHORITY"]: (HOST_AUTHORITY, False),
    }
    checks = {"domain": value["ros_domain_id"] == "223",
              "id": record["Id"] == args.id, "name": record["Name"] == "/" + args.name,
              "created": record["State"]["Status"] == "created" and record["State"]["Running"] is False}
    env = record["Config"]["Env"]
    checks["unique_env"] = len(_env(record)) == len(env)
    mounts = record["Mounts"]
    checks["unique_targets"] = len({m["Destination"] for m in mounts}) == len(mounts)
    for target, (source, rw) in sources.items():
        matches = [m for m in mounts if m["Destination"] == target]
        checks[target] = (len(matches) == 1 and matches[0].get("Type") == "bind"
                          and matches[0].get("Source") == str(pathlib.Path(source).resolve())
                          and matches[0].get("RW") is rw)
    value["binding_checks"] = checks
    value["pass"] = value["pass"] and all(checks.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inspect", required=True, type=pathlib.Path)
    parser.add_argument("--output", required=True, type=pathlib.Path)
    parser.add_argument("--mode", required=True)
    for key in ("repo", "explorer", "checkout", "deployment", "parent", "id", "name"):
        parser.add_argument("--" + key)
    args = parser.parse_args(argv)
    try:
        raw = json.loads(args.inspect.read_text())
        if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], dict):
            raise ValueError("inspect JSON must contain exactly one object")
        result = compare_runtime_environment(raw[0], args.mode)
        if not all((args.repo, args.explorer, args.checkout, args.deployment,
                    args.parent, args.id, args.name)):
            raise ValueError("missing runtime binding")
        check_bindings(result, raw[0], args)
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"RUNTIME_ENVIRONMENT_INPUT_INVALID:{exc}", file=sys.stderr)
        return 78
    if not result["pass"]:
        print("G0_RUNTIME_COMPARISON_FAILED", file=sys.stderr)
        return 78
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
