"""Small deterministic fixtures for C3-2.2-C1 offline/Jazzy interface tests."""
from __future__ import annotations

import copy
from pathlib import Path

from c1_problem_reader import c1, read_c1_problem
import reference_context


def derived_controlled_context(problem_dir: Path, source_context: Path,
                               output: Path, probe: Path) -> Path:
    problem = read_c1_problem(problem_dir)
    reference_context.validate_context(source_context, problem.directory, controlled=True)
    runtime = copy.deepcopy(c1.strict_json(Path(source_context) / "planner_runtime_configuration.json"))
    runtime["implementation"]["binaries"][Path(probe).name] = c1.sha(Path(probe).read_bytes())
    runtime["implementation_identity"] = reference_context.identity(runtime["implementation"])
    cost = c1.strict_json(Path(source_context) / "controlled_costmap_identity.json")
    raw = (Path(source_context) / "controlled_costmap.bin").read_bytes()
    baseline = c1.strict_json(Path(source_context) / "baseline_validation.json")
    target, report = reference_context.publish_context(
        output, problem, cost["metadata"], raw, runtime, baseline, controlled=True)
    if report["status"] != "PASS":
        raise RuntimeError("derived controlled Context is not valid")
    return target
