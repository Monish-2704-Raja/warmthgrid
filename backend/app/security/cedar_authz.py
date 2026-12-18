"""Cedar policy evaluation: a second, central authorisation layer.

Every role check in code (`Principal.require`) also asks Cedar. An action is allowed only when
both agree, so Cedar can narrow access but never widen it. Cedar denies by default.

The schema and policies are loaded and validated once at import; an invalid policy set stops the
app from starting rather than failing open.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import cedarpy

log = logging.getLogger("warmthgrid.authz")

_DIR = Path(__file__).parent / "policies"
SCHEMA_TEXT = (_DIR / "warmthgrid.cedarschema").read_text()
POLICY_TEXT = (_DIR / "warmthgrid.cedar").read_text()

ACTIONS = frozenset({
    "submit_field_report", "verify_field_report", "record_stock_count", "set_site_position",
    "set_data_mode", "update_settings", "run_optimisation", "propose_dispatch", "approve_dispatch",
    "reject_dispatch", "issue_dispatch", "cancel_dispatch", "confirm_delivery", "run_agents",
    "cancel_agents", "refresh_source", "view_audit", "view_operations", "reset_demo_data", "manage_users",
    "manage_channels", "record_issue", "reconcile_dispatch", "set_storage_capacity",
})


class PolicyError(RuntimeError):
    pass


def _load() -> tuple[cedarpy.PolicySet, cedarpy.Schema]:
    res = cedarpy.validate_policies(POLICY_TEXT, SCHEMA_TEXT)
    if not res.validation_passed:
        raise PolicyError(f"Cedar policies do not validate against the schema: {res.errors}")
    return cedarpy.PolicySet.from_str(POLICY_TEXT), cedarpy.Schema.from_str(SCHEMA_TEXT)


POLICIES, SCHEMA = _load()
# Cedar names policies policy0, policy1… in file order; map them back to their @id annotations.
_NAMES = {f"policy{i}": name for i, name in enumerate(re.findall(r'@id\("([^"]+)"\)', POLICY_TEXT))}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    policies: tuple[str, ...]  # ids of the policies that decided it (empty = default deny)
    errors: tuple[str, ...]

    @property
    def reason(self) -> str:
        if self.allowed:
            return "permitted by " + ", ".join(self.policies)
        if self.policies:
            return "forbidden by policy " + ", ".join(self.policies)
        return "no policy permits it (deny by default)"


def decide(user_id: str, role: str, action: str, *, restricted: bool = False) -> Decision:
    if action not in ACTIONS:  # a typo must refuse, not slip past
        raise PolicyError(f"unknown action {action!r}")
    entities = [
        {"uid": {"type": "WarmthGrid::User", "id": user_id}, "attrs": {"role": role},
         "parents": [{"type": "WarmthGrid::Role", "id": role}]},
        {"uid": {"type": "WarmthGrid::Role", "id": role}, "attrs": {}, "parents": []},
        {"uid": {"type": "WarmthGrid::App", "id": "warmthgrid"}, "attrs": {}, "parents": []},
    ]
    request = {
        "principal": {"type": "WarmthGrid::User", "id": user_id},
        "action": {"type": "WarmthGrid::Action", "id": action},
        "resource": {"type": "WarmthGrid::App", "id": "warmthgrid"},
        "context": {"restricted": restricted},
    }
    r = cedarpy.is_authorized(request, POLICIES, entities, SCHEMA)
    errors = tuple(str(e) for e in (r.diagnostics.errors or []))
    if errors:  # an evaluation error is a deny, and is logged
        log.error("cedar evaluation error", extra={"action": action, "errors": errors})
        return Decision(False, (), errors)
    return Decision(r.allowed, tuple(_NAMES.get(str(p), str(p)) for p in (r.diagnostics.reasons or [])), ())
