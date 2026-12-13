"""The package layout exists and every package imports cleanly."""

import importlib

import pytest

PACKAGES = [
    "kavach",
    "kavach.delta",
    "kavach.venue",
    "kavach.gateway",
    "kavach.gateway.cedar",
    "kavach.state",
    "kavach.lanes",
    "kavach.watch",
    "kavach.actions",
    "kavach.marketplace",
    "kavach.herd",
    "kavach.alerts",
    "kavach.agent",
    "kavach.sims",
    "kavach.tools",
]


@pytest.mark.parametrize("name", PACKAGES)
def test_package_imports_and_says_why_it_exists(name):
    module = importlib.import_module(name)
    assert module.__doc__, f"{name} needs a docstring that says why it exists"
