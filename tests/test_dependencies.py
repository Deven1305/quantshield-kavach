"""Smoke tests: the pinned stack installs and works on this machine (Windows laptops and Linux CI)."""

import sys

import duckdb
from cedarpy import is_authorized

POLICIES = (
    '@id("BASE_PERMIT") permit (principal, action, resource);\n'
    '@id("SIZE_ABOVE_LANE") forbid (principal, action, resource) when { context.size > 2 };'
)


def _request(size: int) -> dict:
    return {
        "principal": 'Kavach::ApiKey::"riya-7f2a"',
        "action": 'Kavach::Action::"PlaceOrder"',
        "resource": 'Kavach::Product::"BTCUSD"',
        "context": {"size": size},
    }


def _reason_codes(result) -> list[str]:
    # Reasons are positional ids such as "policy1"; the @id annotation carries our reason code.
    annotations = result.diagnostics.id_annotations_by_reason
    return [annotations[reason] for reason in result.diagnostics.reasons]


def test_python_is_3_12():
    assert sys.version_info[:2] == (3, 12)


def test_cedarpy_reports_the_forbid_reason_code():
    result = is_authorized(_request(size=5), POLICIES, [])
    assert not result.allowed
    assert _reason_codes(result) == ["SIZE_ABOVE_LANE"]


def test_cedarpy_allows_an_in_lane_order():
    result = is_authorized(_request(size=1), POLICIES, [])
    assert result.allowed
    assert _reason_codes(result) == ["BASE_PERMIT"]


def test_duckdb_runs_a_query():
    # duckdb 2.0 removed fetchone() from relations (a relation keeps no result between calls); use fetchall().
    assert duckdb.sql("select 41 + 1").fetchall() == [(42,)]
