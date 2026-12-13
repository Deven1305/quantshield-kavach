"""Drift watch beside the order stream: telemetry, forecasts, conformal p-values, market stress and the ladder.

Nothing here runs in the order path; it only writes flags and lane modes that the gate reads.
"""
