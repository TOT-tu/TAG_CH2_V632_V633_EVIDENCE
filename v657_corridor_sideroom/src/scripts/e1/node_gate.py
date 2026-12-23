#!/usr/bin/env python3
"""Shared node-count gate used by the E1 production runner and offline tests."""
import argparse

def node_counts_allowed(skip_tag_ch2: bool, explorer_count: int, online_count: int) -> bool:
    return explorer_count == 1 and online_count == (0 if skip_tag_ch2 else 1)

def main() -> int:
    p = argparse.ArgumentParser(); p.add_argument('--skip-tag-ch2', action='store_true'); p.add_argument('--explorer-count', type=int, required=True); p.add_argument('--online-count', type=int, required=True)
    a = p.parse_args(); return 0 if node_counts_allowed(a.skip_tag_ch2, a.explorer_count, a.online_count) else 1

if __name__ == '__main__': raise SystemExit(main())
