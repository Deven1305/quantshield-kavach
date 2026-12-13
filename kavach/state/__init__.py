"""Risk state per principal (positions, net delta, day P&L, pace).

Fed by Delta's private WebSocket rather than by polling REST, so KAVACH never spends the user's rate-limit quota.
"""
