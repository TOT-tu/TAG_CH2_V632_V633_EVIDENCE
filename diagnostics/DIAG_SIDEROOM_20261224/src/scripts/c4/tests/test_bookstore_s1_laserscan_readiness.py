#!/usr/bin/env python3
"""Production LaserScan readiness evidence tests for the S1 recovery task."""
from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/c3"))

from run_c4_1_c1_real_capture import laser_scan_sample_evidence


def scan(ranges, range_min=0.12, range_max=10.0):
    return SimpleNamespace(
        ranges=list(ranges),
        range_min=range_min,
        range_max=range_max,
        header=SimpleNamespace(
            frame_id="scan_link",
            stamp=SimpleNamespace(sec=17, nanosec=23),
        ),
    )


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    invalid = laser_scan_sample_evidence(
        scan([float("inf"), float("nan"), 0.0, 11.0]), 123
    )
    check(invalid["valid"] is False, "non-usable scan accepted")
    check(invalid["range_count"] == 4, "range count not recorded")
    check(invalid["finite_count"] == 2, "finite count incorrect")
    check(invalid["in_range_count"] == 0, "out-of-range sample accepted")
    check(invalid["nonfinite_count"] == 2, "nonfinite count incorrect")

    valid = laser_scan_sample_evidence(scan([float("inf"), 1.5, 2.0]), 456)
    check(valid["valid"] is True, "usable scan rejected")
    check(valid["in_range_count"] == 2, "in-range count incorrect")
    check(valid["finite_min"] == 1.5 and valid["finite_max"] == 2.0,
          "finite extrema incorrect")
    check(valid["frame_id"] == "scan_link", "frame identity not recorded")
    check(valid["stamp_sec"] == 17 and valid["stamp_nanosec"] == 23,
          "sensor timestamp not recorded")

    malformed_bounds = laser_scan_sample_evidence(scan([1.0], math.nan, 10.0), 789)
    check(malformed_bounds["valid"] is False, "malformed bounds accepted")
    check(malformed_bounds["in_range_count"] == 0, "malformed bounds counted as valid")

    source = (ROOT / "scripts/c3/run_c4_1_c1_real_capture.py").read_text()
    check("laser_scan_sample_evidence(message, time.monotonic_ns())" in source,
          "production callback does not use bounded scan evidence")
    check('"LASER_SCAN_NOT_FRESH_VALID"' in source,
          "production gate lost its fail-closed scan condition")
    print({
        "schema": "tag_ch2_bookstore_s1_laserscan_readiness_test_v1",
        "status": "PASS",
        "evidence_type": "SYNTHETIC_TEST_ONLY",
        "assertions": 14,
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
