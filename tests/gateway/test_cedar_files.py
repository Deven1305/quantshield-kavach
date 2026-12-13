"""The shipped Cedar files validate, and every forbid policy is tagged with a known reason code."""

import re

import cedarpy

from kavach.gateway import reasons as R
from kavach.gateway.cedar import load_policies_text, load_schema_text


def test_policies_validate_against_the_schema():
    result = cedarpy.validate_policies(load_policies_text(), load_schema_text())
    assert result.validation_passed, result.errors


def test_every_policy_has_an_id_that_is_a_reason_code():
    text = load_policies_text()
    blocks = re.findall(r'@id\("([A-Z_0-9]+)"\)\s*(permit|forbid)', text)
    ids = [name for name, _ in blocks]
    assert len(ids) == len(set(ids)), "duplicate @id"
    forbids = {name for name, effect in blocks if effect == "forbid"}
    permits = {name for name, effect in blocks if effect == "permit"}
    assert permits == {R.BASE_PERMIT}
    assert forbids <= R.POLICY_REASONS
    assert R.POLICY_REASONS - forbids == set(), "every policy reason code needs a forbid"
    assert text.count("permit (") + text.count("forbid (") == len(blocks), "a policy without @id"
