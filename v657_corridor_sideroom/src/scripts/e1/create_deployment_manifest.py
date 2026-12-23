#!/usr/bin/env python3
import argparse
import hashlib
import json
from pathlib import Path


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


parser = argparse.ArgumentParser()
parser.add_argument("--algorithm-sha", required=True)
parser.add_argument("--explorer-sha", required=True)
parser.add_argument("--explorer-executable", required=True, type=Path)
parser.add_argument("--tag-ch2-executable", required=True, type=Path)
parser.add_argument("--explorer-library", action="append", default=[], type=Path)
parser.add_argument("--tag-ch2-library", action="append", default=[], type=Path)
parser.add_argument("--install-root", type=Path)
parser.add_argument("--runtime-install-root", type=Path)
parser.add_argument("--output", required=True, type=Path)
args = parser.parse_args()
if not args.explorer_library:
    raise SystemExit("at least one Explorer node library is required")
if bool(args.install_root) != bool(args.runtime_install_root):
    raise SystemExit("--install-root and --runtime-install-root must be provided together")
artifacts = [args.explorer_executable, args.tag_ch2_executable]
artifacts += args.explorer_library + args.tag_ch2_library
if any(not path.is_file() for path in artifacts):
    raise SystemExit("all deployment artifacts must exist")

# The executable and node library are different deployment roles.  Do not use
# ELF type alone here (PIE executables are also ET_DYN); use install layout and
# executable permission as the production role contract.
if args.explorer_executable.resolve() in {p.resolve() for p in args.explorer_library}:
    raise SystemExit("MANIFEST_ROLE_MISMATCH: Explorer executable equals library")
if len({p.resolve() for p in artifacts}) != len(artifacts):
    raise SystemExit("MANIFEST_DUPLICATE_ARTIFACT")
if not args.explorer_executable.name == "frontier_explorer":
    raise SystemExit("MANIFEST_ROLE_MISMATCH: expected frontier_explorer executable")
if args.explorer_executable.parent.name != "frontier_exploration_ros2":
    raise SystemExit("MANIFEST_ROLE_MISMATCH: Explorer executable is outside launch install layout")
if not args.explorer_executable.stat().st_mode & 0o111:
    raise SystemExit("MANIFEST_ROLE_MISMATCH: Explorer executable is not executable")
if args.explorer_executable.suffix in {".so", ".dylib", ".dll"}:
    raise SystemExit("MANIFEST_ROLE_MISMATCH: Explorer executable points to a library")


def runtime_path(path: Path) -> str:
    if args.install_root is None:
        return str(path)
    try:
        relative = path.resolve().relative_to(args.install_root.resolve())
    except ValueError as error:
        raise SystemExit(f"artifact is outside install root: {path}") from error
    return str(args.runtime_install_root / relative)


payload = {
    "schema": "tag_ch2_e1_deployment_manifest_v1",
    "algorithm_source_sha": args.algorithm_sha,
    "explorer_source_sha": args.explorer_sha,
    "build_configuration": "Debug",
    "expected_explorer_executable": runtime_path(args.explorer_executable),
    "expected_tag_ch2_executable": runtime_path(args.tag_ch2_executable),
    "critical_artifacts": [
        {
            "path": runtime_path(path),
            "sha256": digest(path),
            "process_role": "explorer" if path == args.explorer_executable or path in args.explorer_library else "tag_ch2",
            "must_be_loaded": True,
            "required_revision": (
                args.explorer_sha if path in args.explorer_library
                else args.algorithm_sha if path == args.tag_ch2_executable or path in args.tag_ch2_library
                else None
            ),
        }
        for path in artifacts
    ],
}
args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
