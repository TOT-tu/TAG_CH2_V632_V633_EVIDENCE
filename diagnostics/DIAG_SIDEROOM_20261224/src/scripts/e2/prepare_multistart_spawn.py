#!/usr/bin/env python3
"""Patch one frozen scene spawn block in a disposable run container."""
import argparse
import hashlib
import json
import math
import os
import pathlib
import stat
import tempfile
if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2.multistart_contract import FROZEN


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare(start_name, config_path, launch_path, spawn_launch_path, world_path, output_path,
            scene="bookstore", *, enable_rviz=True):
    if scene not in FROZEN:
        raise ValueError("SCENE_INVALID")
    config_bytes = config_path.read_bytes()
    cfg = json.loads(config_bytes)
    expected_config_sha = FROZEN[scene]["starts"]
    if sha(config_bytes) != expected_config_sha:
        raise ValueError("START_CONFIG_SHA_MISMATCH")
    if (scene == "bookstore" and start_name not in {"S0", "S1", "S2"}) or (
            scene == "corridor" and start_name not in {"C0", "C1", "C2"}):
        raise ValueError("START_SCENE_ALIAS_MISMATCH")
    start = cfg["starts"][start_name]
    expected = {
        launch_path: cfg["benchmark_launch_sha256"],
        spawn_launch_path: cfg["benchmark_spawn_launch_sha256"],
        world_path: cfg["benchmark_world_sha256"],
    }
    actual = {str(path): sha(path.read_bytes()) for path in expected}
    if any(actual[str(path)] != digest for path, digest in expected.items()):
        raise ValueError("BENCHMARK_SOURCE_IDENTITY_MISMATCH")
    numbers = [start[k] for k in ("world_x_m", "world_y_m", "world_z_m", "world_yaw_rad")]
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > 100
           for v in numbers):
        raise ValueError("invalid frozen spawn coordinates")
    source = launch_path.read_text()
    default_values = {
        "bookstore": ("1.23", "6.35", "0.11", "-3.10"),
        "corridor": ("-8.11", "0.31", "0.10", "0.00"),
    }
    default_x, default_y, default_z, default_yaw = default_values[scene]
    block = (
        f'if [[ "${{WORLD}}" == "{scene}" ]]; then\n'
        f'  SPAWN_X="{default_x}"\n'
        f'  SPAWN_Y="{default_y}"\n'
        f'  SPAWN_Z="{default_z}"\n'
        f'  SPAWN_YAW="{default_yaw}"\n'
        'fi')
    if source.count(block) != 1:
        raise ValueError(f"BENCHMARK_SPAWN_BLOCK_NOT_UNIQUE:{scene}")
    replacement = (f'if [[ "${{WORLD}}" == "{scene}" ]]; then\n'
                   f'  SPAWN_X="{numbers[0]:.17g}"\n'
                   f'  SPAWN_Y="{numbers[1]:.17g}"\n'
                   f'  SPAWN_Z="{numbers[2]:.17g}"\n'
                   f'  SPAWN_YAW="{numbers[3]:.17g}"\n'
                   'fi')
    default_start = "S0" if scene == "bookstore" else "C0"
    modified = source.encode() if start_name == default_start else source.replace(block, replacement).encode()
    if not enable_rviz:
        nav = b"ros2 launch bme_ros2_navigation navigation_with_slam.launch.py"
        if modified.count(nav + b" &\n") != 1:
            raise ValueError("BENCHMARK_NAV_LAUNCH_NOT_UNIQUE")
        modified = modified.replace(nav + b" &\n", nav + b" rviz:=false &\n")
    mode = stat.S_IMODE(launch_path.stat().st_mode)
    with tempfile.NamedTemporaryFile(dir=launch_path.parent, delete=False) as tmp:
        tmp.write(modified)
        tmp_path = pathlib.Path(tmp.name)
    tmp_path.chmod(mode)
    os.replace(tmp_path, launch_path)
    manifest = {
        "schema": "tag_ch2_scene_multistart_spawn_override_v1",
        "scene_id": scene,
        "start_name": start_name,
        "start": start,
        "configuration_sha256": sha(config_bytes),
        "original_launch_sha256": actual[str(launch_path)],
        "patched_launch_sha256": sha(modified),
        "spawn_launch_sha256": actual[str(spawn_launch_path)],
        "world_sha256": actual[str(world_path)],
        "modified_fields": [] if start_name == default_start else ["SPAWN_X", "SPAWN_Y", "SPAWN_Z", "SPAWN_YAW"],
        "spawn_override_applied": start_name != default_start,
        "benchmark_original_immutable": True,
        "output_launch_sha256": sha(modified),
    }
    manifest["rviz_enabled"] = enable_rviz
    if not enable_rviz:
        manifest["modified_fields"].append("rviz")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--disable-rviz", action="store_true")
    parser.add_argument("--start", required=True)
    parser.add_argument("--scene", choices=("bookstore", "corridor"), default="bookstore")
    parser.add_argument("--benchmark-root", type=pathlib.Path, default=pathlib.Path("/opt/benchmark_ws"))
    parser.add_argument("--config", type=pathlib.Path)
    parser.add_argument("--output", required=True, type=pathlib.Path)
    args = parser.parse_args()
    cfg = args.config or pathlib.Path(__file__).parent / "config" / (
        "bookstore_multistart_starts.json" if args.scene == "bookstore"
        else "corridor_multistart_starts.json")
    root = args.benchmark_root
    spawn_candidates = (
        root / "install/bme_ros2_navigation/share/bme_ros2_navigation/launch/spawn_robot.launch.py",
        root / "simulation/Week-7-8-ROS2-Navigation/bme_ros2_navigation/launch/spawn_robot.launch.py",
    )
    spawn_launch = next((path for path in spawn_candidates if path.is_file()), None)
    if spawn_launch is None:
        raise SystemExit("BENCHMARK_SPAWN_LAUNCH_MISSING")
    slot = os.environ.get("TAG_CH2_FORMAL_SLOT") or os.environ.get("TAG_CH2_V641_REFERENCE")
    if slot:
        from scripts.e2.formal_slot import row_for
        from scripts.e2.formal_seed import seeded_launch
        row = row_for(slot)
        if (str(root) != "/opt/benchmark_ws" or not pathlib.Path("/.dockerenv").exists()
                or row["scene_id"] != args.scene or row["start_name"] != args.start
                or str(row["seed"]) != os.environ.get("TAG_CH2_FORMAL_SEED")):
            raise SystemExit("FORMAL_SPAWN_BINDING_FAILED")
        launch = spawn_launch.with_name("world.launch.py")
        patched = seeded_launch(launch.read_bytes(), slot)
        # Replace even if the installed launch file is a symlink.
        with tempfile.NamedTemporaryFile(dir=launch.parent, delete=False) as out:
            out.write(patched)
        os.replace(out.name, launch)
    print(json.dumps(prepare(
        args.start, cfg, root / "launch.sh", spawn_launch,
        root / "simulation/worlds" / args.scene / f"{args.scene}.world",
        args.output, args.scene, enable_rviz=not args.disable_rviz), indent=2))


if __name__ == "__main__":
    main()
