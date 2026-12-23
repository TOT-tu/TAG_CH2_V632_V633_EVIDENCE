#!/usr/bin/env python3
"""Shared offline classification for terminal navigation records.

This module contains the existing 75001 audit classification contract so
formal preflight and historical audit tooling can use the same implementation
without making the audit module a required import boundary.
"""


def classify(status, reason):
    """Return the established terminal classification for one record."""
    if status == 4:
        return "NAVIGATION_SUCCEEDED"
    if status == 6:
        return "NAVIGATION_ABORTED"
    if status == 5 and "considered complete by goal_preemption_complete_if_within_m" in reason:
        return "EXPLORER_DISTANCE_COMPLETION"
    if status == 5 and ("blocked" in reason or "invalid" in reason):
        return "FRONTIER_INVALIDATED_OR_BLOCKED"
    if status == 5 and ("RESELECTION" in reason or "REPLACEMENT" in reason):
        return "PREEMPTED_FOR_RESELECTION"
    return "TERMINAL_CAUSE_NOT_VERIFIED"
