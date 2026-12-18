// WarmthGrid authorisation policies.
// Cedar denies by default: an action is allowed only if a permit matches and no forbid does.
// These run in addition to the role checks in code; both must allow. Edit with care: the test
// tests/test_cedar.py fails if these and the code disagree for any role and action.

// Administrators may do everything a coordinator can, plus manage users, channels and the demo data.
@id("admin-all")
permit (principal in WarmthGrid::Role::"admin", action, resource);

// Coordinators run operations: data, optimisation and the whole dispatch workflow.
@id("coordinator-operations")
permit (
  principal in WarmthGrid::Role::"coordinator",
  action in [
    WarmthGrid::Action::"submit_field_report",
    WarmthGrid::Action::"verify_field_report",
    WarmthGrid::Action::"record_stock_count",
    WarmthGrid::Action::"set_site_position",
    WarmthGrid::Action::"set_storage_capacity",
    WarmthGrid::Action::"set_data_mode",
    WarmthGrid::Action::"update_settings",
    WarmthGrid::Action::"run_optimisation",
    WarmthGrid::Action::"propose_dispatch",
    WarmthGrid::Action::"approve_dispatch",
    WarmthGrid::Action::"reject_dispatch",
    WarmthGrid::Action::"issue_dispatch",
    WarmthGrid::Action::"cancel_dispatch",
    WarmthGrid::Action::"confirm_delivery",
    WarmthGrid::Action::"record_issue",
    WarmthGrid::Action::"reconcile_dispatch",
    WarmthGrid::Action::"run_agents",
    WarmthGrid::Action::"cancel_agents",
    WarmthGrid::Action::"refresh_source",
    WarmthGrid::Action::"view_audit",
    WarmthGrid::Action::"view_operations"
  ],
  resource
);

// Field volunteers report what they see (reports arrive unverified) and confirm deliveries they make.
@id("field-reports")
permit (
  principal in WarmthGrid::Role::"field_volunteer",
  action in [
    WarmthGrid::Action::"submit_field_report",
    WarmthGrid::Action::"confirm_delivery",
    WarmthGrid::Action::"record_issue",
    WarmthGrid::Action::"view_audit"
  ],
  resource
);

// Viewers read the audit history; every other read needs only a valid session.
@id("viewer-audit")
permit (principal in WarmthGrid::Role::"viewer", action == WarmthGrid::Action::"view_audit", resource);

// A session that still owes a password change or two-step enrolment can do nothing, whatever its role.
@id("restricted-session")
forbid (principal, action, resource) when { context.restricted };
