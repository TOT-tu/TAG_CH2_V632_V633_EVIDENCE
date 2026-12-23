#!/usr/bin/env python3
"""V6.9 scene/start identity, geometry, and offline production-chain checks."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import difflib

import numpy as np

from scripts.c4.check_and_reserve_run_identity import reserve
from scripts.e2.make_multistart_plan_preview import BLOCKS, METHODS, build_preview, write_preview
from scripts.e2.multistart_contract import (
    bind_episode_identity,
    make_plan_key,
    resolve_scene_start,
)
from scripts.e2.prepare_multistart_spawn import prepare
from scripts.e2.read_gazebo_entity_pose import evaluate as evaluate_pose
from scripts.e2.scene_roi_reference import (
    evaluate_synthetic_map,
    check_navigation_geometry,
    generate_scene_rois,
)
from scripts.e2.validate_ch2_formal_bookstore import git_head, validate

ROOT = Path(__file__).resolve().parents[2]
EXPLORER = Path("/home/robot/frontier_exploration_ros2")
BENCHMARK = Path("/home/robot/autonomous-exploration-demo-benchmark")
WORLD_PATHS = {
    "bookstore": BENCHMARK / "simulation/worlds/bookstore/bookstore.world",
    "corridor": BENCHMARK / "simulation/worlds/corridor/corridor.world",
}
START_PATHS = {
    "bookstore": ROOT / "scripts/e2/config/bookstore_multistart_starts.json",
    "corridor": ROOT / "scripts/e2/config/corridor_multistart_starts.json",
}
ROI_PATHS = {
    "bookstore": ROOT / "scripts/e2/config/bookstore_roi_definition.json",
    "corridor": ROOT / "scripts/e2/config/corridor_roi_definition.json",
}
SPAWN_SOURCE = (
    BENCHMARK / "simulation/Week-7-8-ROS2-Navigation/"
    "bme_ros2_navigation/launch/spawn_robot.launch.py"
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _temp_git_snapshot(target: Path) -> str:
    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {name for name in names if name == "__pycache__" or name.endswith(".pyc")}

    shutil.copytree(ROOT / "scripts", target / "scripts", ignore=ignore)
    (target / "src").mkdir()
    subprocess.run(["git", "-C", str(target), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(target), "config", "user.email", "offline-test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(target), "config", "user.name", "Offline Test"], check=True)
    subprocess.run(["git", "-C", str(target), "add", "-f", "scripts"], check=True)
    subprocess.run(["git", "-C", str(target), "commit", "-qm", "offline production snapshot"], check=True)
    return subprocess.check_output(["git", "-C", str(target), "rev-parse", "HEAD"], text=True).strip()


def _fake_deployment(root: Path, algorithm_sha: str, explorer_sha: str) -> Path:
    lib = root / "synthetic_deployment/lib"
    explorer_dir = lib / "frontier_exploration_ros2"
    tag_dir = lib / "tag_ch2_path_refinement"
    explorer_dir.mkdir(parents=True)
    tag_dir.mkdir(parents=True)
    explorer_executable = explorer_dir / "frontier_explorer"
    explorer_library = explorer_dir / "libfrontier_exploration_ros2_node.so"
    tag_executable = tag_dir / "tag_ch2_online_decision_node"
    explorer_executable.write_bytes(b"SYNTHETIC OFFLINE PREFLIGHT FIXTURE\n")
    explorer_library.write_bytes(b"SYNTHETIC OFFLINE LIBRARY FIXTURE\n")
    tag_executable.write_bytes(b"SYNTHETIC OFFLINE TAG FIXTURE\n")
    explorer_executable.chmod(0o700)
    tag_executable.chmod(0o700)
    artifacts = []
    for path, role in ((explorer_executable, "explorer"),
                       (explorer_library, "explorer"), (tag_executable, "tag_ch2")):
        artifacts.append({"path": str(path), "sha256": _sha(path.read_bytes()),
                          "process_role": role, "must_be_loaded": False})
    manifest = {
        "schema": "tag_ch2_synthetic_offline_deployment_manifest_v1",
        "algorithm_source_sha": algorithm_sha,
        "explorer_source_sha": explorer_sha,
        "build_configuration": "Debug",
        "expected_explorer_executable": str(explorer_executable),
        "expected_tag_ch2_executable": str(tag_executable),
        "critical_artifacts": artifacts,
        "deployment_kind": "SYNTHETIC_TEST_ONLY_NO_PROCESS_EXECUTION",
    }
    path = root / "synthetic_deployment_manifest.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return path


def _pose_payload(name: str, xyz: list[float], yaw: float) -> dict:
    return {
        "header": {"stamp": {"sec": 1, "nsec": 10}},
        "pose": [{
            "name": name,
            "position": {"x": xyz[0], "y": xyz[1], "z": xyz[2]},
            "orientation": {"x": 0.0, "y": 0.0,
                            "z": math.sin(yaw / 2), "w": math.cos(yaw / 2)},
        }],
    }


def _synthetic_grid(
    mask_shape: tuple[int, int],
    world_origin: tuple[float, float],
    resolution: float,
    rotation: np.ndarray,
    translation: np.ndarray,
) -> tuple[np.ndarray, tuple[float, float]]:
    height, width = mask_shape
    corners = np.array([
        world_origin,
        (world_origin[0] + width * resolution, world_origin[1]),
        (world_origin[0], world_origin[1] + height * resolution),
        (world_origin[0] + width * resolution, world_origin[1] + height * resolution),
    ])
    mapped_corners = corners @ rotation.T + translation
    origin = (math.floor((mapped_corners[:, 0].min() - 1.0) / resolution) * resolution,
              math.floor((mapped_corners[:, 1].min() - 1.0) / resolution) * resolution)
    grid_width = int(math.ceil((mapped_corners[:, 0].max() + 1.0 - origin[0]) / resolution))
    grid_height = int(math.ceil((mapped_corners[:, 1].max() + 1.0 - origin[1]) / resolution))
    y, x = np.indices((grid_height, grid_width), dtype=np.float64)
    map_x = origin[0] + (x + 0.5) * resolution
    map_y = origin[1] + (y + 0.5) * resolution
    mapped = np.column_stack((map_x.ravel(), map_y.ravel()))
    world = (mapped - translation) @ rotation
    values = np.zeros(len(world), dtype=np.int8)
    values[world[:, 0] < -1.0] = -1
    values[(world[:, 0] > 1.0) & (world[:, 1] > 0.5)] = 100
    return values.reshape(grid_height, grid_width), origin


class TestV69MultistartOffline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not EXPLORER.is_dir() or not (EXPLORER / ".git").exists():
            raise unittest.SkipTest("Explorer checkout is not mounted in the isolated Jazzy suite")
        cls._temporary = tempfile.TemporaryDirectory(prefix="v69_offline_chain_")
        cls.temp_root = Path(cls._temporary.name)
        cls.evidence_root = Path(os.environ.get(
            "TAG_CH2_V69_EVIDENCE_ROOT", str(cls.temp_root / "evidence")))
        cls.evidence_root.mkdir(parents=True, exist_ok=True)
        cls.sandbox = cls.temp_root / "algorithm_snapshot"
        cls.algorithm_sha = _temp_git_snapshot(cls.sandbox)
        cls.explorer_sha = git_head(EXPLORER)
        fixture_root = Path(tempfile.mkdtemp(
            prefix="synthetic_chain_fixture_", dir=cls.evidence_root))
        cls.deployment_manifest = _fake_deployment(
            fixture_root, cls.algorithm_sha, cls.explorer_sha)
        env = os.environ.copy()
        env.update({
            "TAG_CH2_ALGORITHM_CHECKOUT": str(cls.sandbox),
            "TAG_CH2_SOURCE_CHECKOUT": str(EXPLORER),
            "PYTHONDONTWRITEBYTECODE": "1",
            "ROS_HOME": str(cls.temp_root / "ros_home"),
        })
        cls.chain_env = env

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def test_a_six_scene_start_identities_and_static_gate_rejections(self):
        expected = {
            "B0": ("bookstore", [1.23, 6.35, 0.11, -3.10]),
            "B1": ("bookstore", [-4.691199323635215, 5.671028977989564, 0.11, -2.653717756491]),
            "B2": ("bookstore", [1.3212591970558576, -6.202719720052776, 0.11, -0.05417250159000009]),
            "C0": ("corridor", [-8.11, 0.31, 0.10, 0.0]),
            "C1": ("corridor", [8.11, -0.31, 0.10, math.pi]),
            "C2": ("corridor", [0.0, 0.0, 0.10, 0.0]),
        }
        identities = []
        for alias, (scene, pose) in expected.items():
            identity = resolve_scene_start(ROOT, scene, alias)
            self.assertEqual(identity["scene_id"], scene)
            self.assertEqual(identity["start_alias"], alias)
            self.assertEqual(identity["start_pose_world"], pose)
            self.assertEqual(len(identity["world_sha256"]), 64)
            self.assertEqual(len(identity["start_config_sha256"]), 64)
            self.assertEqual(len(identity["roi_definition_sha256"]), 64)
            identities.append(identity)
        negatives = []
        with self.assertRaisesRegex(ValueError, "START_SCENE_ALIAS_MISMATCH") as caught:
            resolve_scene_start(ROOT, "corridor", "B0")
        negatives.append({"case": "cross_scene_alias", "reason": str(caught.exception)})
        with self.assertRaisesRegex(ValueError, "START_ALIAS_INVALID") as caught:
            resolve_scene_start(ROOT, "bookstore", "S3")
        negatives.append({"case": "invalid_start", "reason": str(caught.exception)})
        with tempfile.TemporaryDirectory() as td:
            bad_world = Path(td) / "corridor/corridor.world"
            bad_world.parent.mkdir()
            bad_world.write_bytes(WORLD_PATHS["corridor"].read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "WORLD_SHA_MISMATCH") as caught:
                validate(ROOT, EXPLORER, bad_world, "full_plancost_dp",
                         "FULL_PLANCOST_DP_V1", git_head(ROOT), self.explorer_sha, "7001",
                         "C0", scene="corridor")
        negatives.append({"case": "wrong_world_sha", "reason": str(caught.exception)})
        with self.assertRaisesRegex(ValueError, "ALGORITHM_STRATEGY_MISMATCH") as caught:
            validate(ROOT, EXPLORER, WORLD_PATHS["bookstore"], "full_plancost_dp",
                     "FULL_PLANCOST_DA_V1", git_head(ROOT), self.explorer_sha, "7001",
                     "B0", scene="bookstore")
        negatives.append({"case": "wrong_strategy", "reason": str(caught.exception)})
        with tempfile.TemporaryDirectory() as td:
            mutated_repo = Path(td) / "repo"
            shutil.copytree(ROOT / "scripts/e2/config", mutated_repo / "scripts/e2/config")
            starts = mutated_repo / "scripts/e2/config/corridor_multistart_starts.json"
            starts.write_text(starts.read_text() + " ")
            with self.assertRaisesRegex(ValueError, "START_CONFIG_SHA_MISMATCH") as caught:
                resolve_scene_start(mutated_repo, "corridor", "C0")
        negatives.append({"case": "wrong_start_config_sha", "reason": str(caught.exception)})
        evidence = Path(tempfile.mkdtemp(prefix="identity_gate_", dir=self.evidence_root))
        (evidence / "identity_gate_results.json").write_text(json.dumps({
            "identities": identities,
            "negative_cases": negatives,
            "status": "PASS",
        }, indent=2, sort_keys=True) + "\n")

    def test_b_six_spawn_generations_use_temp_launch_copies_and_verify_effective_values(self):
        start_keys = {
            "bookstore": ("world_x_m", "world_y_m", "world_z_m", "world_yaw_rad"),
            "corridor": ("world_x_m", "world_y_m", "world_z_m", "world_yaw_rad"),
        }
        source_launch = BENCHMARK / "launch.sh"
        original_launch = source_launch.read_bytes()
        original_spawn = SPAWN_SOURCE.read_bytes()
        generation_root = Path(tempfile.mkdtemp(
            prefix="spawn_generations_", dir=self.evidence_root))
        for alias in ("B0", "B1", "B2", "C0", "C1", "C2"):
            scene = "bookstore" if alias.startswith("B") else "corridor"
            start_name = f"S{alias[1:]}" if scene == "bookstore" else alias
            root = generation_root / alias
            root.mkdir()
            launch = root / "launch.sh"
            spawn = root / "spawn_robot.launch.py"
            world = root / f"{scene}.world"
            output = root / "spawn_manifest.json"
            before_path = root / "launch.before.sh"
            after_path = root / "launch.after.sh"
            shutil.copyfile(source_launch, launch)
            shutil.copyfile(SPAWN_SOURCE, spawn)
            shutil.copyfile(WORLD_PATHS[scene], world)
            before_path.write_bytes(launch.read_bytes())
            manifest = prepare(start_name, START_PATHS[scene], launch, spawn,
                               world, output, scene)
            launch_after = launch.read_bytes()
            after_path.write_bytes(launch_after)
            self.assertEqual(manifest["scene_id"], scene)
            self.assertEqual(manifest["start_name"], start_name)
            self.assertEqual(manifest["original_launch_sha256"], _sha(original_launch))
            self.assertEqual(manifest["spawn_launch_sha256"], _sha(original_spawn))
            self.assertEqual(manifest["world_sha256"], _sha(world.read_bytes()))
            self.assertEqual(manifest["output_launch_sha256"], _sha(launch_after))
            if alias in ("B0", "C0"):
                self.assertEqual(launch_after, original_launch)
            else:
                self.assertNotEqual(launch_after, original_launch)
            text = launch.read_text()
            header = f'if [[ "${{WORLD}}" == "{scene}" ]]; then'
            self.assertEqual(text.count(header), 1, f"{alias}: missing target spawn block {header!r}")
            body_start = text.index(header) + len(header)
            body_end = text.index("\nfi", body_start)
            body = text[body_start:body_end]
            found = {
                key: float(re.search(rf'{key}="([^"]+)"', body).group(1))
                for key in ("SPAWN_X", "SPAWN_Y", "SPAWN_Z", "SPAWN_YAW")
            }
            configured = json.loads(START_PATHS[scene].read_text())["starts"][start_name]
            self.assertEqual(
                list(found.values()), [configured[key] for key in start_keys[scene]])
            self.assertEqual(manifest["spawn_override_applied"], alias not in ("B0", "C0"))
            (root / "launch.diff").write_text("".join(difflib.unified_diff(
                before_path.read_text().splitlines(keepends=True),
                after_path.read_text().splitlines(keepends=True),
                fromfile="launch.before.sh", tofile="launch.after.sh")))
        negative_root = generation_root / "negative"
        negative_root.mkdir()
        launch = negative_root / "launch.sh"
        spawn = negative_root / "spawn_robot.launch.py"
        world = negative_root / "corridor.world"
        output = negative_root / "manifest.json"
        shutil.copyfile(source_launch, launch)
        shutil.copyfile(SPAWN_SOURCE, spawn)
        shutil.copyfile(WORLD_PATHS["corridor"], world)
        launch.write_text(launch.read_text().replace(
            'if [[ "${WORLD}" == "corridor" ]]; then', 'if [[ "${WORLD}" == "missing" ]]; then'))
        negative_results = []
        with self.assertRaisesRegex(ValueError, "BENCHMARK_SOURCE_IDENTITY_MISMATCH") as caught:
            prepare("C1", START_PATHS["corridor"], launch, spawn, world, output, "corridor")
        negative_results.append({"case": "tampered_spawn_block", "reason": str(caught.exception)})
        with self.assertRaisesRegex(ValueError, "START_SCENE_ALIAS_MISMATCH") as caught:
            prepare("S1", START_PATHS["corridor"], launch, spawn, world, output, "corridor")
        negative_results.append({"case": "cross_scene_start_alias", "reason": str(caught.exception)})
        (negative_root / "negative_results.json").write_text(json.dumps({
            "results": negative_results, "status": "PASS",
        }, indent=2, sort_keys=True) + "\n")

    def test_c_production_pose_evaluator_checks_all_starts_wrong_entity_and_wrapped_yaw(self):
        pose_results = []
        for alias in ("B0", "B1", "B2", "C0", "C1", "C2"):
            scene = "bookstore" if alias.startswith("B") else "corridor"
            start_name = f"S{alias[1:]}" if scene == "bookstore" else alias
            starts = json.loads(START_PATHS[scene].read_text())["starts"]
            start = starts[start_name]
            expected_pose = [start[key] for key in
                             ("world_x_m", "world_y_m", "world_z_m", "world_yaw_rad")]
            result = evaluate_pose(_pose_payload("mogi_bot", expected_pose[:3],
                                                 expected_pose[3]), "mogi_bot", start)
            self.assertEqual(result["status"], "PASS", alias)
            pose_results.append({"alias": alias, "scene": scene, "result": result})
            if alias == "C1":
                wrapped = evaluate_pose(_pose_payload("mogi_bot", expected_pose[:3], -math.pi),
                                        "mogi_bot", start)
                self.assertEqual(wrapped["status"], "PASS")
                self.assertLess(wrapped["yaw_error_rad"], 1e-12)
                pose_results.append({"alias": alias, "case": "yaw_wrapped_across_pi",
                                     "result": wrapped})
        s0 = json.loads(START_PATHS["bookstore"].read_text())["starts"]["S0"]
        wrong_position = _pose_payload("mogi_bot", [s0["world_x_m"] + 0.5,
                                                     s0["world_y_m"], s0["world_z_m"]],
                                       s0["world_yaw_rad"])
        mismatch = evaluate_pose(wrong_position, "mogi_bot", s0)
        self.assertEqual(mismatch["status"], "GAZEBO_START_POSE_MISMATCH")
        pose_results.append({"alias": "B0", "case": "position_mismatch", "result": mismatch})
        with self.assertRaisesRegex(ValueError, "GAZEBO_ENTITY_IDENTITY_NOT_UNIQUE_OR_MISSING") as caught:
            evaluate_pose(_pose_payload("wrong_entity", [1.0, 2.0, 0.1], 0.0),
                          "mogi_bot", s0)
        pose_results.append({"alias": "B0", "case": "wrong_entity",
                             "reason": str(caught.exception)})
        evidence = Path(tempfile.mkdtemp(prefix="pose_evidence_", dir=self.evidence_root))
        (evidence / "pose_validation_results.json").write_text(json.dumps({
            "results": pose_results, "status": "PASS",
        }, indent=2, sort_keys=True) + "\n")

    def test_d_scene_roi_geometry_registration_invariance_and_nonadmission(self):
        roi_evidence = Path(tempfile.mkdtemp(prefix="scene_roi_", dir=self.evidence_root))
        nav = BENCHMARK / "simulation/Week-7-8-ROS2-Navigation/bme_ros2_navigation/config/navigation.yaml"
        bookstore = generate_scene_rois(
            "bookstore", WORLD_PATHS["bookstore"], START_PATHS["bookstore"],
            ROI_PATHS["bookstore"], nav)
        bookstore_mask = bookstore["S0"][0]
        self.assertTrue(np.array_equal(bookstore_mask, bookstore["S1"][0]))
        self.assertTrue(np.array_equal(bookstore_mask, bookstore["S2"][0]))
        for name, (_, _, _, detail) in bookstore.items():
            self.assertEqual(detail["reference_admission"], "REFERENCE_REGION_NOT_VERIFIED")
            np.savez_compressed(roi_evidence / f"bookstore_{name}_roi.npz",
                                mask=bookstore[name][0], occupied=bookstore[name][1],
                                interior=bookstore[name][2])
            (roi_evidence / f"bookstore_{name}_geometry.json").write_text(
                json.dumps(detail, indent=2, sort_keys=True) + "\n")

        corridor = generate_scene_rois(
            "corridor", WORLD_PATHS["corridor"], START_PATHS["corridor"],
            ROI_PATHS["corridor"], nav)["C0"]
        for detail in (corridor[3], bookstore["S0"][3]):
            self.assertEqual(detail["navigation_check"]["navigation_sha256"], _sha(nav.read_bytes()))
        bad = roi_evidence / "wrong_padding.yaml"
        bad.write_text(nav.read_text().replace("footprint_padding: 0.01", "footprint_padding: 0.02", 1))
        with self.assertRaisesRegex(ValueError, "NAVIGATION_GEOMETRY_MISMATCH:local_costmap"):
            check_navigation_geometry(bad, json.loads(ROI_PATHS["corridor"].read_text()))
        mask, occupied, traversable, geometry = corridor
        self.assertGreater(geometry["obstacle_count"], 0)
        self.assertGreater(geometry["selected_component_cells"], 1000)
        self.assertEqual(len(set(geometry["start_components"].values())), 1)
        self.assertEqual(geometry["reference_admission"], "NOT_VERIFIED")
        np.savez_compressed(roi_evidence / "corridor_roi.npz",
                            mask=mask, occupied=occupied, traversable=traversable)
        (roi_evidence / "corridor_geometry.json").write_text(
            json.dumps(geometry, indent=2, sort_keys=True) + "\n")

        rotation_a = np.eye(2)
        translation_a = np.array([0.0, 0.0])
        angle = math.pi / 2
        rotation_b = np.array([[math.cos(angle), -math.sin(angle)],
                               [math.sin(angle), math.cos(angle)]])
        translation_b = np.array([15.0, 15.0])
        rows = []
        for scene, current_mask, detail in (
                ("bookstore", bookstore_mask, bookstore["S0"][3]),
                ("corridor", mask, geometry)):
            world_origin = tuple(detail["origin_world_xy_m"])
            resolution = float(detail["resolution_m"])
            first_grid, first_origin = _synthetic_grid(
                current_mask.shape, world_origin, resolution, rotation_a, translation_a)
            second_grid, second_origin = _synthetic_grid(
                current_mask.shape, world_origin, resolution, rotation_b, translation_b)
            landmarks = [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]
            regions = ["a", "b", "c", "d"]
            map_landmarks_a = (np.array(landmarks) @ rotation_a.T + translation_a).tolist()
            map_landmarks_b = (np.array(landmarks) @ rotation_b.T + translation_b).tolist()
            first = evaluate_synthetic_map(
                scene, ROI_PATHS[scene], detail["world_sha256"], current_mask,
                world_origin, first_grid, first_origin, resolution,
                landmarks, map_landmarks_a, rotation_a.tolist(), translation_a.tolist(), regions)
            second = evaluate_synthetic_map(
                scene, ROI_PATHS[scene], detail["world_sha256"], current_mask,
                world_origin, second_grid, second_origin, resolution,
                landmarks, map_landmarks_b, rotation_b.tolist(), translation_b.tolist(), regions)
            for reason, changed, offset in (
                    ("ROI_RASTER_MISMATCH", np.logical_not(current_mask), translation_a),
                    ("REGISTRATION_NOT_VERIFIED", current_mask, translation_b)):
                rejected = evaluate_synthetic_map(
                    scene, ROI_PATHS[scene], detail["world_sha256"], changed,
                    world_origin, first_grid, first_origin, resolution, landmarks,
                    map_landmarks_a, rotation_a.tolist(), offset.tolist(), regions)
                self.assertEqual(rejected["reason"], reason)
                self.assertIsNone(rejected["coverage"])
            self.assertEqual(first["status"], "SYNTHETIC_ONLY")
            self.assertEqual(second["status"], "SYNTHETIC_ONLY")
            self.assertEqual(first["reference_cells"], second["reference_cells"])
            self.assertEqual(first["counts"], second["counts"])
            self.assertAlmostEqual(first["coverage"], second["coverage"], places=12)
            self.assertEqual(first["formal_reference_admission"], "NOT_VERIFIED")
            rows.append({"scene_id": scene, "identity_map": first,
                         "rotated_map": second, "grid_resolution_m": resolution})
            missing = evaluate_synthetic_map(
                scene, ROI_PATHS[scene], detail["world_sha256"], current_mask,
                world_origin, first_grid, first_origin, resolution,
                landmarks[:3], map_landmarks_a[:3], rotation_a.tolist(),
                translation_a.tolist(), regions[:3])
            self.assertEqual(missing["status"], "NOT_VERIFIED")
            self.assertIsNone(missing["coverage"])
        (roi_evidence / "synthetic_registration_comparison.json").write_text(
            json.dumps(rows, indent=2, sort_keys=True) + "\n")
        wrong_roi = evaluate_synthetic_map(
            "corridor", ROI_PATHS["bookstore"], geometry["world_sha256"], mask,
            tuple(geometry["origin_world_xy_m"]), np.zeros_like(mask), (0.0, 0.0),
            geometry["resolution_m"], [], [], [], [], [])
        self.assertEqual(wrong_roi["status"], "NOT_VERIFIED")
        self.assertIsNone(wrong_roi["coverage"])

    def test_e_plan_preview_has_sixty_ordered_rows_and_preview_only_ids(self):
        rows = build_preview(ROOT, self.evidence_root, seed_start=6901)
        self.assertEqual(len(rows), 60)
        self.assertEqual(len({row["plan_key"] for row in rows}), 60)
        self.assertTrue(all(row["formal_run_id"] is None for row in rows))
        self.assertTrue(all(row["seed_applied_to_simulator"] == "NOT_VERIFIED" for row in rows))
        for block_index, (alias, repetition, sequence) in enumerate(BLOCKS):
            block = rows[block_index * 5:(block_index + 1) * 5]
            self.assertEqual([row["method"] for row in block], list(sequence))
            self.assertEqual({row["start_alias"] for row in block}, {alias})
            self.assertEqual({row["repetition"] for row in block}, {repetition})
            self.assertEqual(len({row["seed"] for row in block}), 1)
            self.assertEqual({row["seed"] for row in block}, {6901 + block_index})
        plan_dir = Path(tempfile.mkdtemp(prefix="plan_preview_", dir=self.evidence_root))
        write_preview(rows, plan_dir / "plan_preview.jsonl", plan_dir / "plan_preview.csv")
        self.assertEqual(len((plan_dir / "plan_preview.jsonl").read_text().splitlines()), 60)

    def test_f_thirty_method_entries_through_formal_e2_e1_offline_preflight(self):
        rows = []
        test_root = Path(tempfile.mkdtemp(prefix="30_method_runs_", dir=self.evidence_root))
        manifest_copy = test_root / "synthetic_deployment_manifest.json"
        manifest_copy.write_bytes(self.deployment_manifest.read_bytes())
        registry = test_root / "temporary_identity_registry.json"
        log_index = []
        for block_index, alias in enumerate(("B0", "B1", "B2", "C0", "C1", "C2")):
            scene = "bookstore" if alias.startswith("B") else "corridor"
            for method, (algorithm_cli, algorithm_id, strategy) in METHODS.items():
                seed = 7100 + block_index
                start = resolve_scene_start(ROOT, scene, alias)
                plan_key = make_plan_key(start, algorithm_id, 1, seed)
                run_id = str(8800000 + block_index * 5 + len(rows) + 1)
                evidence = test_root / alias / method
                log_prefix = test_root / "logs" / f"{alias}_{method}"
                log_prefix.parent.mkdir(parents=True, exist_ok=True)
                command = [
                    "bash", str(self.sandbox / "scripts/e2/run_ch2_formal_bookstore.sh"),
                    "--offline-preflight", "--algorithm", algorithm_cli, "--scene", scene,
                    "--start", alias, "--repetition", "1", "--seed", str(seed),
                    "--plan-key", plan_key, "--candidate-gain-exponent", "0.0",
                    "--run-id", run_id, "--evidence", str(evidence),
                    "--identity-registry", str(registry),
                    "--offline-e1-manifest", str(manifest_copy),
                ]
                proc = subprocess.run(command, cwd=self.sandbox, env=self.chain_env,
                                      capture_output=True, text=True)
                (log_prefix.with_suffix(".stdout.log")).write_text(proc.stdout)
                (log_prefix.with_suffix(".stderr.log")).write_text(proc.stderr)
                log_index.append({"command": command, "returncode": proc.returncode,
                                  "stdout": str(log_prefix.with_suffix(".stdout.log")),
                                  "stderr": str(log_prefix.with_suffix(".stderr.log"))})
                self.assertEqual(proc.returncode, 0,
                                 f"{alias}/{method}: {proc.stdout}\n{proc.stderr}")
                gate = json.loads(Path(str(evidence) + ".static_gate.json").read_text())
                identity = json.loads(Path(str(evidence) + ".identity_manifest.json").read_text())
                request = json.loads((evidence / "episode/episode_request.json").read_text())
                forwarding = json.loads((evidence / "episode/preflight_forwarding_status.json").read_text())
                e1_preflight = json.loads((evidence / "episode/preflight_result.json").read_text())
                reservation = json.loads(Path(str(evidence) + ".identity.json").read_text())
                self.assertEqual(gate["scene_id"], scene)
                self.assertEqual(gate["start_alias"], alias)
                self.assertEqual(gate["start_identity"]["start_pose_world"], start["start_pose_world"])
                self.assertEqual(identity["plan_key"], plan_key)
                self.assertEqual(request["configuration"]["max_candidates"],
                                 12 if method == "O" else 4)
                self.assertEqual(request["configuration"]["planning_horizon"],
                                 8 if method == "O" else 3)
                self.assertEqual(request["configuration"]["query_budget"],
                                 None if method == "O" else 16)
                if method != "O":
                    self.assertEqual(
                        request["configuration"]["candidate_gain_exponent"], 0.0)
                    self.assertEqual(request["configuration"]["dp_budget"], 32)
                    self.assertEqual(request["configuration"]["full_plancost_episode_query_budget"], 450)
                    argv = json.loads((evidence / "episode/runner_invocation_argv.json").read_text())["argv"]
                    for option in ("--max-planner-submissions", "--episode-query-budget"):
                        self.assertEqual(argv.count(option), 1)
                        self.assertEqual(argv[argv.index(option) + 1], "450")
                    self.assertEqual(request["configuration"]["phase1_alpha"], 0.4)
                    self.assertEqual(request["configuration"]["distance_weight"], 1.0)
                    self.assertEqual(request["configuration"]["sensor_range_m"], 0.0)
                    self.assertEqual(request["configuration"]["gain_exponent"], 0.0)
                    self.assertEqual(request["configuration"]["relative_cost_slack"], 0.1)
                    self.assertEqual(request["configuration"]["orientation_weight"], 0.2)
                    self.assertEqual(gate["endgame"], "off")
                else:
                    self.assertNotIn("candidate_gain_exponent", request["configuration"])
                    self.assertEqual(request["configuration"]["mode"], "original_mrtsp")
                self.assertEqual(request["identity_sha256"], identity["identity_sha256"])
                self.assertEqual(request["seed_applied_to_simulator"], "NOT_VERIFIED")
                self.assertEqual(forwarding["status"], "PASS")
                self.assertEqual(forwarding["e1_invoked"], True)
                self.assertEqual(forwarding["identity_binding_status"], "PASS")
                self.assertEqual(e1_preflight["identity_sha256"], identity["identity_sha256"])
                self.assertEqual(e1_preflight["scene_id"], scene)
                self.assertEqual(e1_preflight["start_alias"], alias)
                self.assertEqual(e1_preflight["seed_applied_to_simulator"], "NOT_VERIFIED")
                self.assertEqual(request["real_ros_start_count"], 0)
                self.assertEqual(request["real_action_submission_count"], 0)
                self.assertTrue(forwarding["e1_exit_code"] == 0)
                self.assertTrue((evidence / "episode/identity_manifest.json").is_file())
                offline_result = json.loads((evidence / "offline_preflight_result.json").read_text())
                self.assertEqual(offline_result["status"], "PASS")
                rows.append({
                    "scene_id": scene, "start_alias": alias, "method": method,
                    "algorithm_cli": algorithm_cli, "algorithm_id": algorithm_id,
                    "strategy": strategy, "seed": seed, "plan_key": plan_key,
                    "static_gate_status": gate["status"],
                    "e2_e1_preflight_status": forwarding["status"],
                    "e1_invoked": forwarding["e1_invoked"],
                    "explorer_start_count": 0, "action_submission_count": 0,
                    "seed_applied_to_simulator": "NOT_VERIFIED",
                    "identity_sha256": identity["identity_sha256"],
                    "reservation_status": reservation["status"],
                    "offline_result_status": offline_result["status"],
                    "episode_request": str(evidence / "episode/episode_request.json"),
                })
        self.assertEqual(len(rows), 30)
        self.assertEqual(sum(row["e1_invoked"] for row in rows), 30)
        self.assertEqual(sum(row["explorer_start_count"] for row in rows), 0)
        self.assertEqual(sum(row["action_submission_count"] for row in rows), 0)
        report_path = test_root / "30_method_results.jsonl"
        report_path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
        (test_root / "commands_and_logs.json").write_text(
            json.dumps(log_index, indent=2, sort_keys=True) + "\n")
        (test_root / "offline_chain_environment.json").write_text(json.dumps({
            "status": "SYNTHETIC_E2_E1_PREFLIGHT_ONLY",
            "algorithm_snapshot_sha": self.algorithm_sha,
            "explorer_source_sha": self.explorer_sha,
            "synthetic_manifest_sha256": _sha(manifest_copy.read_bytes()),
            "entries": len(rows),
            "e1_preflight_calls": 30,
            "explorer_start_count": 0,
            "action_submission_count": 0,
            "gazebo_started": False,
            "evidence_scope": "offline synthetic deployment fixture",
        }, indent=2, sort_keys=True) + "\n")

    def test_identity_semantics_survive_redigest(self):
        from scripts.e2.multistart_contract import canonical_sha256, identity_contract_error
        for scene, alias in (("bookstore", "B1"), ("corridor", "C1")):
            start = resolve_scene_start(ROOT, scene, alias)
            algorithm = METHODS["J"][1]
            identity = bind_episode_identity(
                start, algorithm_id=algorithm, strategy=algorithm, repetition=1, seed=6901,
                plan_key=None, episode_id="OFFLINE", run_id=9009032, evidence_path=self.temp_root)
            self.assertIsNone(identity_contract_error(identity))
            for key, value, reason in (
                    ("strategy", METHODS["P"][1], "IDENTITY_STRATEGY_MISMATCH"),
                    ("plan_key", "0"*64, "IDENTITY_PLAN_KEY_MISMATCH"),
                    ("seed", True, "IDENTITY_SEED_OR_REPETITION_INVALID")):
                bad = dict(identity)
                del bad["identity_sha256"]
                bad[key] = value
                bad["identity_sha256"] = canonical_sha256(bad)
                with self.assertRaisesRegex(ValueError, reason):
                    reserve("9009032", "OFFLINE", self.temp_root,
                            self.temp_root / "negative_registry.json", bad)

    def test_metrics_require_complete_request_and_exclude_preflight(self):
        import sys
        sys.path.insert(0, str(ROOT / "scripts/e2"))
        try:
            from scripts.e2.finalize_episode_metrics import (
                finalize_episode, validate_episode_identity_for_metrics)
        finally:
            sys.path.remove(str(ROOT / "scripts/e2"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            start = resolve_scene_start(ROOT, "bookstore", "B0")
            algo = METHODS["P"][1]
            ident = bind_episode_identity(
                start, algorithm_id=algo, strategy=algo, repetition=1, seed=6901,
                plan_key=None, episode_id="OFFLINE", run_id=9009033, evidence_path=root)
            req = {key: ident[key] for key in ("scene_id", "start_name", "start_alias",
                   "algorithm_id", "episode_id", "repetition", "plan_key", "identity_sha256")}
            req.update(scene_sha256=ident["world_sha256"], seed_recorded=6901,
                       status="PREFLIGHT_ONLY")
            check = validate_episode_identity_for_metrics
            self.assertEqual(check(root, req)["reason"], "IDENTITY_MANIFEST_MISSING")
            (root / "identity_manifest.json").write_text(json.dumps(ident))
            self.assertEqual(check(root, req)["status"], "PASS")
            (root / "episode_request.json").write_text(json.dumps(req))
            result = finalize_episode(root, root / "metrics.json")
            self.assertIn("NON_EXECUTION_REQUEST", result["rejection_reasons"])
            self.assertEqual(result["episode_final_admission"], "NOT_GRANTED")
            del req["seed_recorded"]
            self.assertEqual(check(root, req)["mismatched_fields"], ["seed"])

    def test_g_identity_conflicts_and_duplicate_paths_reject_at_target_gate(self):
        start = resolve_scene_start(ROOT, "corridor", "C0")
        algorithm_id = "FULL_PLANCOST_DP_V1"
        seed, repetition, run_id = 7201, 1, 8810001
        plan_key = make_plan_key(start, algorithm_id, repetition, seed)
        negative_root = Path(tempfile.mkdtemp(prefix="identity_negatives_", dir=self.evidence_root))
        identity = bind_episode_identity(
            start, algorithm_id=algorithm_id, strategy=algorithm_id,
            repetition=repetition, seed=seed, plan_key=plan_key,
            episode_id="NEGATIVE_C0_P", run_id=run_id,
            evidence_path=negative_root / "negative_identity")
        registry = negative_root / "identity_registry.json"
        negative_results = []
        reserve(str(run_id), "NEGATIVE_C0_P", negative_root / "negative_identity",
                registry, identity)
        with self.assertRaisesRegex(ValueError, "RUN_ID_ALREADY_USED") as caught:
            reserve(str(run_id), "NEGATIVE_C0_P", negative_root / "negative_identity",
                    registry, identity)
        negative_results.append({"case": "duplicate_run_id", "reason": str(caught.exception)})
        duplicate = bind_episode_identity(
            start, algorithm_id=algorithm_id, strategy=algorithm_id,
            repetition=repetition, seed=seed, plan_key=plan_key,
            episode_id="NEGATIVE_C0_P_DUPLICATE", run_id=run_id + 1,
            evidence_path=negative_root / "negative_identity_duplicate")
        with self.assertRaisesRegex(ValueError, "PLAN_KEY_ALREADY_USED") as caught:
            reserve(str(run_id + 1), "NEGATIVE_C0_P_DUPLICATE",
                    negative_root / "negative_identity_duplicate", registry, duplicate)
        negative_results.append({"case": "duplicate_plan_key", "reason": str(caught.exception)})
        tampered = dict(identity)
        tampered["start_alias"] = "C1"
        with self.assertRaisesRegex(ValueError, "IDENTITY_DIGEST_INVALID") as caught:
            reserve(str(run_id + 2), "NEGATIVE_C0_P",
                    negative_root / "negative_identity_tampered",
                    negative_root / "tampered_registry.json", tampered)
        negative_results.append({"case": "tampered_identity", "reason": str(caught.exception)})
        (negative_root / "identity_negative_results.json").write_text(json.dumps({
            "results": negative_results, "status": "PASS",
        }, indent=2, sort_keys=True) + "\n")

    def test_h_wrapper_rejects_cross_scene_alias_and_duplicate_output_without_docker(self):
        root = Path(tempfile.mkdtemp(prefix="wrapper_negatives_", dir=self.evidence_root))
        stub_dir = root / "stubs"
        stub_dir.mkdir(exist_ok=True)
        docker_log = root / "docker_calls.log"
        docker_stub = stub_dir / "docker"
        docker_stub.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >>\"$DOCKER_LOG\"\nexit 97\n")
        docker_stub.chmod(0o700)
        env = dict(self.chain_env)
        env.update(PATH=f"{stub_dir}:{env['PATH']}", DOCKER_LOG=str(docker_log))
        mixed = subprocess.run([
            "bash", str(self.sandbox / "scripts/e2/run_ch2_formal_bookstore.sh"),
            "--offline-preflight", "--algorithm", "original", "--scene", "corridor",
            "--start", "B0", "--seed", "1", "--run-id", "8820001",
            "--evidence", str(root / "mixed_scene"),
        ], cwd=self.sandbox, env=env, capture_output=True, text=True)
        self.assertNotEqual(mixed.returncode, 0)
        self.assertIn("START_SCENE_ALIAS_MISMATCH", mixed.stderr)
        self.assertFalse(docker_log.exists())
        results = [{
            "case": "cross_scene_alias",
            "returncode": mixed.returncode,
            "reason": "START_SCENE_ALIAS_MISMATCH",
            "docker_called": docker_log.exists(),
        }]
        unauthorized = subprocess.run([
            "bash", str(self.sandbox / "scripts/e2/run_ch2_formal_bookstore.sh"),
            "--preflight", "--algorithm", "original", "--scene", "corridor",
            "--start", "C0", "--seed", "1", "--run-id", "8820003",
            "--deployment", str(root / "nonexistent_deployment"),
            "--evidence", str(root / "unauthorized_corridor"),
        ], cwd=self.sandbox, env=env, capture_output=True, text=True)
        self.assertEqual(unauthorized.returncode, 78)
        self.assertIn("REAL_SCENE_OR_START_NOT_AUTHORIZED_BY_OFFLINE_ONLY_TASK",
                      unauthorized.stderr)
        self.assertFalse(docker_log.exists())
        results.append({
            "case": "unauthorized_real_corridor",
            "returncode": unauthorized.returncode,
            "reason": "REAL_SCENE_OR_START_NOT_AUTHORIZED_BY_OFFLINE_ONLY_TASK",
            "docker_called": docker_log.exists(),
        })
        existing = root / "existing_output"
        existing.mkdir()
        duplicate = subprocess.run([
            "bash", str(self.sandbox / "scripts/e2/run_ch2_formal_bookstore.sh"),
            "--offline-preflight", "--algorithm", "original", "--scene", "bookstore",
            "--start", "S0", "--seed", "1", "--run-id", "8820002",
            "--evidence", str(existing),
        ], cwd=self.sandbox, env=env, capture_output=True, text=True)
        self.assertEqual(duplicate.returncode, 78)
        self.assertIn("EVIDENCE_PATH_ALREADY_EXISTS", duplicate.stderr)
        self.assertFalse(docker_log.exists())
        results.append({
            "case": "duplicate_output_path",
            "returncode": duplicate.returncode,
            "reason": "EVIDENCE_PATH_ALREADY_EXISTS",
            "docker_called": docker_log.exists(),
        })
        (root / "wrapper_negative_results.json").write_text(json.dumps({
            "results": results, "status": "PASS",
        }, indent=2, sort_keys=True) + "\n")
