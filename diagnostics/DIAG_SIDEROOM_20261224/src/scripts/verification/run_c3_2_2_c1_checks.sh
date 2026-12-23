#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
  echo "Usage: bash scripts/verification/run_c3_2_2_c1_checks.sh C1_PROBLEM C2_CONTEXT [RESULT_JSON]" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROBLEM="$(realpath "$1")"
CONTEXT="$(realpath "$2")"
RESULT="${3:-}"
IMAGE="autonomous-exploration-benchmark:jazzy-harmonic"
EXPECTED_IMAGE_ID="sha256:8a4fb7bc31bc7ea81893e34e5d979acd02bf8f220ed95f17c56500242c2a1e59"
ACTUAL_IMAGE_ID="$(docker image inspect --format '{{.Id}}' "$IMAGE")"
if [[ "$ACTUAL_IMAGE_ID" != "$EXPECTED_IMAGE_ID" ]]; then
  echo "JAZZY_IMAGE_ID_MISMATCH: $ACTUAL_IMAGE_ID" >&2
  exit 1
fi

python3 -m py_compile \
  "$ROOT/scripts/c2/controlled_execution_observation.py" \
  "$ROOT/scripts/c2/planner_environment.py" \
  "$ROOT/scripts/c3/c3_batch_coordinator.py" \
  "$ROOT/scripts/c3/c3_evidence_qualification.py" \
  "$ROOT/scripts/c3/c3_real_controlled_runner.py" \
  "$ROOT/scripts/c3/c3_execution_proof.py" \
  "$ROOT/scripts/c3/tests/c3_c1_test_support.py" \
  "$ROOT/scripts/c3/tests/test_c3_real_controlled_runner.py" \
  "$ROOT/scripts/c3/tests/test_c3_relation_limits.py" \
  "$ROOT/scripts/c3/tests/test_c3_execution_proof.py"

GIT_SHA="$(git -C "$ROOT" rev-parse HEAD)"
python3 "$ROOT/scripts/c3/tests/test_c3_relation_limits.py" \
  --problem "$PROBLEM" --context "$CONTEXT"
python3 "$ROOT/scripts/c3/tests/test_c3_execution_proof.py" \
  --problem "$PROBLEM" --context "$CONTEXT"
bash "$ROOT/scripts/verification/run_c3_2_2_b_checks.sh" "$PROBLEM" "$CONTEXT"

docker run --rm \
  -e TAG_CH2_IMAGE_ID="$EXPECTED_IMAGE_ID" \
  -v "$ROOT:/workspace:ro" \
  -v "$PROBLEM:/inputs/problem:ro" \
  -v "$CONTEXT:/inputs/context:ro" \
  "$IMAGE" \
  bash -lc 'source /opt/ros/jazzy/setup.bash && python3 \
    /workspace/scripts/c3/tests/test_c3_real_controlled_runner.py \
    --problem /inputs/problem --context /inputs/context'

if [[ -n "$RESULT" ]]; then
  RESULT="$(realpath -m "$RESULT")"
  TAG_CH2_C1_RESULT="$RESULT" TAG_CH2_C1_GIT_SHA="$GIT_SHA" \
  TAG_CH2_C1_IMAGE_ID="$ACTUAL_IMAGE_ID" TAG_CH2_C1_PROBLEM="$PROBLEM" \
  TAG_CH2_C1_CONTEXT="$CONTEXT" TAG_CH2_C1_ROOT="$ROOT" python3 - <<'PY'
import hashlib, json, os
from pathlib import Path

problem = json.loads((Path(os.environ["TAG_CH2_C1_PROBLEM"]) / "problem_manifest.json").read_text())
context = json.loads((Path(os.environ["TAG_CH2_C1_CONTEXT"]) / "context_manifest.json").read_text())
root = Path(os.environ["TAG_CH2_C1_ROOT"])
sources = [
    "scripts/c2/controlled_execution_observation.py",
    "scripts/c2/planner_environment.py",
    "scripts/c3/c3_batch_coordinator.py",
    "scripts/c3/c3_evidence_qualification.py",
    "scripts/c3/c3_real_controlled_runner.py",
    "scripts/c3/c3_execution_proof.py",
    "scripts/c3/tests/c3_c1_test_support.py",
    "scripts/c3/tests/test_c3_real_controlled_runner.py",
    "scripts/c3/tests/test_c3_relation_limits.py",
    "scripts/c3/tests/test_c3_execution_proof.py",
    "scripts/verification/run_c3_2_2_c1_checks.sh",
]
result = {
    "task_id": "TAG_CH2-C3-2-2-C1",
    "status": "PASS",
    "evidence_type": "STRUCTURED_TEST_RESULT",
    "test_command": "bash scripts/verification/run_c3_2_2_c1_checks.sh <C1_PROBLEM> <C2_CONTEXT> <RESULT_JSON>",
    "test_exit_code": 0,
    "source_head_at_test": os.environ["TAG_CH2_C1_GIT_SHA"],
    "working_tree_sources_tested": True,
    "source_file_sha256": {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                           for name in sources},
    "jazzy_image_id": os.environ["TAG_CH2_C1_IMAGE_ID"],
    "ros_distro": "jazzy",
    "problem_id": problem["problem_id"],
    "reference_context_id": context["reference_context_id"],
    "results": {**{f"T{i}": "PASS" for i in range(1, 9)},
                "C3_2_2_B_T1_T8": "PASS",
                "C3_2_2_A_CONTRACT": "PASS",
                "PYTHON_COMPILE": "PASS",
                "JAZZY_INTERFACE": "PASS"},
    "real_action_submitted": False,
    "real_ros_verified": False,
    "l3_granted": False,
}
path = Path(os.environ["TAG_CH2_C1_RESULT"])
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
PY
fi

echo '{"status":"PASS","qualification":"C3_2_2_C1_REAL_INTERFACE_READY","real_action_submitted":false,"real_ros_verified":false}'
