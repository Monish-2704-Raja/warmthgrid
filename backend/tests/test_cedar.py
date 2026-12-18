"""Cedar policy layer: validation, deny-by-default, agreement with the code's role checks, audit of denials."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.domain.models import Role
from app.security import cedar_authz
from app.services.platform import ForbiddenError, Principal

from .conftest import COORD, FIELD, VIEWER

APP = Path(__file__).parents[1] / "app"
ROLES = [r.value for r in Role]
_CALL = re.compile(r"\.require\(([^)]*?),\s*action=\"([a-z_]+)\"\)")


def _code_rules() -> dict[str, set[str]]:
    """action -> roles the code allows, read from every require(...) call in the app."""
    rules: dict[str, set[str]] = {}
    for f in APP.rglob("*.py"):
        for roles, action in _CALL.findall(f.read_text()):
            allowed = {getattr(Role, name).value for name in re.findall(r"Role\.([A-Z]+)", roles)}
            prev = rules.setdefault(action, allowed)
            assert prev == allowed, f"{action} is checked with different roles in different places"
    return rules


def test_policies_validate_against_the_schema():
    assert cedar_authz.cedarpy.validate_policies(cedar_authz.POLICY_TEXT, cedar_authz.SCHEMA_TEXT).validation_passed


def test_every_action_is_used_in_code_and_declared_in_the_schema():
    used = set(_code_rules())
    assert used == cedar_authz.ACTIONS
    for a in cedar_authz.ACTIONS:
        assert re.search(rf"\b{a}\b", cedar_authz.SCHEMA_TEXT), a


@pytest.mark.parametrize("role", ROLES)
def test_cedar_agrees_with_the_code_for_every_role_and_action(role):
    for action, allowed in _code_rules().items():
        code = role in allowed or role == "admin"
        d = cedar_authz.decide("u-1", role, action)
        assert d.allowed == code, f"{role} / {action}: code says {code}, Cedar says {d.allowed} ({d.reason})"


def test_deny_by_default_names_no_policy():
    d = cedar_authz.decide("u-1", "viewer", "approve_dispatch")
    assert not d.allowed and d.policies == () and "deny by default" in d.reason


def test_decisions_name_the_policy_that_decided():
    assert cedar_authz.decide("u-1", "coordinator", "approve_dispatch").policies == ("coordinator-operations",)
    assert cedar_authz.decide("u-1", "admin", "manage_users").policies == ("admin-all",)


@pytest.mark.parametrize("role", ROLES)
def test_a_restricted_session_can_do_nothing(role):
    for action in cedar_authz.ACTIONS:
        d = cedar_authz.decide("u-1", role, action, restricted=True)
        assert not d.allowed and d.policies == ("restricted-session",)


def test_unknown_action_refuses_loudly():
    with pytest.raises(cedar_authz.PolicyError):
        cedar_authz.decide("u-1", "admin", "aprove_dispatch")


def test_an_invalid_policy_set_stops_startup(monkeypatch):
    monkeypatch.setattr(cedar_authz, "POLICY_TEXT", 'permit (principal, action == WarmthGrid::Action::"no_such", resource);')
    with pytest.raises(cedar_authz.PolicyError):
        cedar_authz._load()


def test_require_needs_both_layers():
    with pytest.raises(ForbiddenError) as e:  # role check refuses first
        Principal("v@x", Role.VIEWER).require(Role.COORDINATOR, action="approve_dispatch")
    assert e.value.layer == "role"
    with pytest.raises(ForbiddenError) as e:  # role allows, Cedar refuses the restricted session
        Principal("c@x", Role.COORDINATOR, restriction="mfa_enrollment").require(Role.COORDINATOR, action="approve_dispatch")
    assert e.value.layer == "cedar" and "restricted-session" in str(e.value)
    Principal("c@x", Role.COORDINATOR).require(Role.COORDINATOR, action="approve_dispatch")  # both allow


def test_denials_are_audited_and_reads_still_work(client):
    r = client.post("/v1/optimizations", json={}, headers=VIEWER)
    assert r.status_code == 403
    for h in (VIEWER, FIELD, COORD):
        assert client.get("/v1/audit-events?limit=50", headers=h).status_code == 200
    events = client.get("/v1/audit-events?limit=50", headers=COORD).json()["data"]
    denied = [e for e in events if e["action"] == "authz.denied"]
    assert denied and denied[0]["entity_id"] == "run_optimisation" and denied[0]["detail"]["layer"] == "role"
