#!/usr/bin/env python3
"""Offline C2 L1 structural/identity validator; does not itself prove ROS execution."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'c2'))
from reference_context import validate_context


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--problem', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(validate_context(args.directory, args.problem), allow_nan=False))


if __name__ == '__main__':
    main()
