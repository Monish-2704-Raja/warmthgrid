// Mirrors backend/app/domain/models.py (API contract).
export type Provenance = "VERIFIED" | "ESTIMATED" | "STALE" | "UNKNOWN";
export type Severity = "NORMAL" | "COLD" | "SEVERE";
export type Kind = "shelter" | "street" | "depot";
export type Tier = "CRITICAL" | "HIGH" | "MODERATE" | "LOW" | "N/A";
export type Role = "viewer" | "field_volunteer" | "coordinator" | "admin";

export interface Envelope<T> {
  data: T;
  error: { code: string; message: string; details?: { field: string; message: string }[] } | null;
  meta: { requestId: string; timestamp: string; pagination?: { limit: number; offset: number; total: number; hasNext: boolean }; next_before?: string | null; unread_total?: number };
}

export interface ValueP {
  value: number | null;
  provenance: Provenance;
  as_of: string | null;
  age_hours: number | null;
  note: string | null;
}

export interface Factor {
  key: string;
  label: string;
  raw: number;
  normalised: number;
  weight: number;
  contribution: number;
  explanation: string;
}

export interface Assessment {
  location_id: string;
  name: string;
  kind: Kind;
  area: string;
  lat: number | null; // null = not yet placed on the map (real sites)
  lon: number | null;
  headcount: ValueP;
  scenario_adjustment: number | null;
  expected_people: number | null;
  stock: ValueP;
  gap: number | null;
  gap_status: "SHORTAGE" | "COVERED" | "UNKNOWN" | "SOURCE";
  surplus: number;
  supply_eligible: boolean;
  supply_block_reason: string | null;
  priority_score: number | null;
  priority_tier: Tier;
  factors: Factor[];
  severity_weight: number;
  confidence: number;
  warnings: string[];
  simulated: boolean;
}

export interface HourRow { time: string; temp_c: number; apparent_c: number | null; wind_kmh: number | null }
export interface DayRow { date: string; min_c: number; max_c: number; weather_code: number | null }

export interface Weather {
  source: "open-meteo" | "reference-snapshot" | "scenario";
  simulated: boolean;
  fetched_at: string;
  forecast_for: string;
  latitude: number;
  longitude: number;
  current_temp_c: number | null;
  apparent_temp_c: number | null;
  humidity_pct: number | null;
  wind_kmh: number | null;
  weather_code: number | null;
  weather_label: string;
  tonight_min_c: number;
  today_max_c: number;
  daily: DayRow[];
  hourly: HourRow[];
  severity: Severity;
  severity_basis: string;
  imd_reference: "NONE" | "COLD_WAVE" | "SEVERE_COLD_WAVE";
  imd_basis: string;
  stale: boolean;
  note: string | null;
}

export interface Scenario {
  id: "REAL" | "LIVE" | "A" | "B" | "C" | "D" | "E" | "F";
  name: string;
  description: string;
  simulated_weather: boolean;
  tonight_min_c: number | null;
  offline_locations: string[];
  stock_multipliers: Record<string, number>;
  headcount_multiplier: number;
  real_data: boolean;
}

export type DataMode = "LIVE" | "DEMO";

export interface Overview {
  scenario: Scenario;
  weather: { severity: Severity; tonight_min_c: number; source: Weather["source"]; simulated: boolean; imd_reference: string; fetched_at: string; stale: boolean; current_temp_c: number | null; label: string };
  registered_locations: { total: number; shelters: number; street: number; depots: number };
  people_expected: number;
  people_without_blankets: number;
  unknown_demand_sites: number;
  inventory: { total_blankets: number; dispatchable_verified: number; blocked_unverified: number };
  shortage_locations: number;
  critical_locations: number;
  pending_approvals: number;
  in_transit_lines: number;
  confirmed_deliveries: number;
  blankets_delivered: number;
  data_warnings: number;
  simulated_data: boolean;
  mode: DataMode;
  unplaced_locations: number;
}

export interface Line { source_id: string; destination_id: string; quantity: number; distance_km: number }

export interface Metrics {
  strategy: "nearest" | "proportional" | "optimised";
  label: string;
  people_expected: number;
  people_covered: number;
  people_uncovered: number;
  blankets_moved: number;
  blanket_km: number;
  route_km: number;
  routes: number;
  shortage_locations: number;
  utilisation_pct: number;
  fairness_jain: number;
  min_coverage_pct: number;
  severity_weighted_coverage_pct: number;
}

export interface StrategyResult { metrics: Metrics; lines: Line[] }

export interface Run {
  id: string;
  created_at: string;
  created_by: string;
  scenario_id: string;
  solver: string;
  solver_status: string;
  fallback_used: boolean;
  fallback_reason: string | null;
  runtime_ms: number;
  formulation: {
    objective: string;
    constraints: string[];
    parameters: Record<string, number>;
    variables: number;
    sources: { id: string; s_i: number }[];
    destinations: { id: string; d_j: number; w_j: number; f_j: number }[];
    distance_matrix_km: Record<string, Record<string, number>>;
  };
  inputs_digest: string;
  optimised: StrategyResult;
  baselines: { nearest: StrategyResult; proportional: StrategyResult };
  excluded_sources: { id: string; name: string; surplus: number; reason: string }[];
  excluded_destinations: { id: string; name: string; reason: string }[];
  total_supply: number;
  total_demand: number;
}

export type PlanStatus = "PROPOSED" | "APPROVED" | "DISPATCHED" | "PARTIALLY_DELIVERED" | "COMPLETED" | "REJECTED" | "CANCELLED";

export interface DispatchLine {
  id: string;
  source_id: string;
  source_name: string;
  destination_id: string;
  destination_name: string;
  quantity: number;
  distance_km: number;
  status: "PENDING" | "IN_TRANSIT" | "DELIVERED" | "SHORT" | "FAILED" | "CANCELLED";
  resource_id: string;
  load_units: number | null;
  delivered_quantity: number | null;
  received_damaged: number | null;
  reconciled: { outcome: "RETURNED" | "LOST"; quantity: number; by: string; at: string; note: string }[];
  discrepancy: string | null;
  delivered_at: string | null;
  confirmed_by: string | null;
  instruction: string | null;
}

export interface Plan {
  id: string;
  run_id: string;
  scenario_id: string;
  status: PlanStatus;
  created_at: string;
  created_by: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  lines: DispatchLine[];
  summary: string | null;
  version: number;
  ledger: boolean;
}

export interface AuditEvent { id: string; at: string; actor: string; role: string; action: string; entity: string; entity_id: string; detail: Record<string, unknown> }

export type ModelProvider = "ollama" | "bedrock" | "sagemaker" | "deterministic";

export interface ProviderStatus {
  provider: ModelProvider;
  model: string | null;
  available: boolean;
  reason: string | null;
  checked_at: number;
}

export interface Explanation {
  topic: string;
  mode: ModelProvider;
  model: string | null;
  text: string;
  bullets: string[];
  generated_at: string;
  grounded_on: string[];
  fallback_reason: string | null;
}

export interface Location {
  id: string; name: string; kind: Kind; area: string; lat: number | null; lon: number | null; capacity: number | null;
  storage_capacity_units?: number | null;
  stock: number; stock_verified: boolean; stock_counted_at: string | null; operational: boolean; version: number;
}

export interface Observation {
  id: string; location_id: string; headcount: number; blankets_observed: number | null; observed_at: string;
  reporter: string; verified: boolean; verified_by: string | null; notes: string | null; simulated: boolean;
}

export interface OpSettings {
  surge_pct: Record<string, Record<Severity, number>>;
  shelter_reserve_pct: number;
  fairness_floor: number;
  distance_weight: number;
  max_route_km: number;
  road_factor: number;
  fresh_hours: number;
  stale_hours: number;
  approval_valid_hours: number;
  approved_unverified_sources: string[];
}

export interface DataQuality {
  thresholds: { fresh_hours: number; stale_hours: number };
  provenance_counts: { headcount: Partial<Record<Provenance, number>>; stock: Partial<Record<Provenance, number>> };
  locations: { location_id: string; name: string; kind: Kind; confidence: number; headcount: ValueP; stock: ValueP; warnings: string[] }[];
  unverified_reports: Observation[];
  weather: { source: string; last_error: string | null };
  mean_confidence: number | null;
}

// ----------------------------------------------------------------- agent workflows
export type AgentName = "supervisor" | "field_intelligence" | "optimiser" | "verifier";
export type WorkflowStatus = "running" | "verified" | "verified_with_warnings" | "rejected" | "failed" | "cancelled";
export interface WfCheck { id: string; label: string; scope: "plan" | "data" | "explanation" | "resource"; passed: boolean; severity: "error" | "warning"; detail: string }
export interface WfStep { step: AgentName; status: "ok" | "fallback" | "failed" | "skipped" | "cancelled"; mode: "model" | "deterministic"; attempts: number; duration_ms: number; fallback_reason: string | null; output: Record<string, unknown> | null }
export interface RobustOutcome { people_expected: number; people_covered: number; people_uncovered: number; severity_weighted_coverage_pct: number; min_coverage_pct: number; shortage_sites: number; sources_left_short: number }
export interface RobustCandidate { id: string; label: string; kind: string; solved_at: string; run_id: string | null; dispatchable: boolean; blankets_moved: number; blanket_km: number; routes: number; outcomes: Record<"low" | "base" | "high", RobustOutcome>; worst_swc_pct: number; worst_level: string; worst_people_uncovered: number; max_regret_pct: number }
export interface RobustAnalysis { scenario_id: string; assumptions: { level: "low" | "base" | "high"; multiplier: number; people_expected: number; sites_short: number; description: string }[]; candidates: RobustCandidate[]; best_overall: string; recommended: string; recommended_run_id: string | null; rationale: string; caveats: string[] }
export interface Workflow {
  id: string; created_at: string; created_by: string; status: WorkflowStatus; provider: ModelProvider; model: string | null;
  request: { goal: string | null; approved_unverified_sources: string[] }; scenario_id: string;
  plan: { steps: string[]; focus: string[]; rationale: string } | null;
  steps: WfStep[]; run_id: string | null; robust: RobustAnalysis | null;
  verification: { verdict: "pass" | "warn" | "reject"; checks: WfCheck[]; model_comment: { comment: string; concerns: string[] } | null; explanation_reliable: boolean } | null;
  dispatch_plan_id: string | null; finished_at: string | null; duration_ms: number | null; error: string | null; simulated: boolean;
}
export interface AgentEvent {
  id: string; workflow_id: string; seq: number; at: string; agent: AgentName;
  kind: "step_started" | "model_call" | "tool_call" | "output" | "validation" | "retry" | "fallback" | "error" | "step_finished" | "cancelled";
  provider: string; model: string | null; tool: string | null; attempt: number; input_ref: string | null;
  output: unknown; duration_ms: number | null; error: string | null; validation: Record<string, unknown> | null;
}

// ---------------------------------------------------------------- external sources
export type SourceStatus = "HEALTHY" | "DEGRADED" | "STALE" | "FAILING" | "DISABLED" | "NEVER_RUN";
export interface SourceRefresh {
  id: string; source_id: string; trigger: string; started_at: string; finished_at: string; ok: boolean;
  outcome: "updated" | "not_modified" | "error" | "disabled"; http_status: number | null; attempts: number;
  items: number | null; source_time: string | null; error: string | null; actor: string | null;
}
export interface CloudOperation {
  at: string; service: "s3" | "sns"; operation: string; target: string; ok: boolean;
  ref: string | null; error: string | null; environment: string; endpoint: string;
}
export interface ScheduledRun {
  received_at: string; message_id: string; outcome: "ok" | "nothing_due" | "ignored" | "failed";
  event_id?: string; event_time?: string; reason?: string; error?: string; attempt?: number; dropped?: boolean;
  duration_s?: number; snapshot_key?: string | null; sources_not_due?: string[];
  sources?: { source: string; outcome: string; items: number | null; error: string | null }[];
}
export interface CloudOperations {
  environment: string; endpoint: string; bucket: string | null; topic: string | null;
  operations: CloudOperation[];
  eventbridge: { rule: string; queue: string; runs: ScheduledRun[] } | null;
}

export interface OpsRoute { method: string; route: string; requests: number; errors_5xx: number; p50_ms: number | null; p95_ms: number | null }
export interface OpsMetrics {
  uptime_s: number; requests: number; errors_5xx: number; error_rate: number; events: Record<string, number>;
  routes: OpsRoute[]; scope: string;
  sign_in_limiter: { kind: string; shared: boolean; degraded: boolean };
  agent_workflows_last_100: Record<string, number>;
}

export interface SourceHealth {
  id: string; name: string; publisher: string; url: string; kind: string; schedule_s: number; max_age_s: number;
  terms: string; enabled: boolean; disabled_reason: string | null; status: SourceStatus; provenance: Provenance;
  fetched_at: string | null; source_time: string | null; age_s: number | null; last_error: string | null;
  consecutive_failures: number; last_refresh: SourceRefresh | null;
}
export interface DelhiAlert {
  identifier: string; sender: string; sent: string; event: string; kind: string; relevance: "cold" | "related" | "other";
  severity: string; urgency: string; certainty: string; headline: string; instruction: string; areas: string[];
  effective: string | null; expires: string | null; active: boolean;
}
export interface AlertsResponse {
  alerts: DelhiAlert[]; source: SourceHealth; checked_feed_items: number | null; unchecked_items: number | null;
}

// ----------------------------------------------------------------- multi-resource
export type ResourceClass = "REUSABLE" | "ISSUED";
export type ShortageState = "CRITICAL_SHORTAGE" | "MODERATE_SHORTAGE" | "ADEQUATE" | "SURPLUS" | "UNKNOWN" | "STALE";
export interface ResourceDef {
  id: string; name: string; category: string; unit: string; resource_class: ResourceClass; description: string;
  suitability: string; sizes: string[]; issue_policy: string; per_person: number; eligible_share: Record<string, number>;
  load_units: number; config_note: string;
}
export interface Catalogue { resources: ResourceDef[]; severity_factor: Record<string, Record<string, number>>;
  weather_rules: { id: string; resources: string[]; field: string; op: string; threshold: number; factor: number; applies: string; reason: string }[];
  label: string }
export interface ResourceRequirement {
  location_id: string; location_name: string; kind: "shelter" | "street" | "depot"; resource_id: string; resource_class: ResourceClass;
  planning_date: string; expected_people: number | null; eligible_people: number | null; target: number | null; reserve: number;
  issued_in_window: number; remaining_requirement: number | null; on_hand: number | null; usable: number | null; reserved: number;
  quarantined: number; incoming_confirmed: number; in_transit_inbound: number; projected_supply: number | null;
  net_shortage: number | null; surplus: number; surplus_eligible: boolean; surplus_block_reason: string | null;
  stock_provenance: Provenance; stock_age_hours: number | null; state: ShortageState; explanation: string;
  weather_adjustments: string[]; data_complete: boolean; low: number | null; high: number | null; simulated: boolean;
}
export interface SiteResourceSummary { location_id: string; location_name: string; kind: string; state: ShortageState; explanation: string;
  critical_resources: string[]; unknown_resources: string[] }
export interface RequirementsView { planning_date: string; weather: Record<string, unknown>; settings: Record<string, number>; label: string;
  requirements: ResourceRequirement[]; sites: SiteResourceSummary[]; simulated: boolean }
export interface ResourceOverviewRow { resource_id: string; name: string; class: ResourceClass; usable_stock: number; requirement: number;
  net_shortage: number; eligible_surplus: number; blocked_surplus: number; critical_sites: number; unknown_or_stale_sites: number;
  pending: number; approved: number; in_transit: number; received: number; damaged: number; open: number }
export interface ResourceOverview { resources: ResourceOverviewRow[]; discrepancies: number; sites_by_state: Record<ShortageState, number>; label: string; simulated: boolean }
export interface InventoryRow {
  id: string; location_id: string; location_name: string; resource_id: string; size: string; on_hand: number; reserved: number;
  quarantined: number; incoming_confirmed: number; incoming_eta: string | null; usable: number; legacy_reserved: number;
  in_transit_inbound: number; provenance: Provenance; age_hours: number | null; available_for_allocation: boolean;
  verified: boolean; counted_at: string | null; source: string; simulated: boolean; version: number;
}
export interface StockMovement { id: string; at: string; kind: string; location_id: string; resource_id: string; size: string; quantity: number;
  on_hand_after: number | null; reserved_after: number | null; quarantined_after: number | null; plan_id: string | null; line_id: string | null; line_ids?: string[];
  actor: string; note: string | null; simulated: boolean }
export interface MultiLine { source_id: string; destination_id: string; resource_id: string; quantity: number; distance_km: number;
  load_units: number; demand_addressed: number; priority: string; fairness: string; reason: string; compromise: string | null }
export interface ResourceMetrics { resource_id: string; demand: number; supply: number; fulfilled: number; unmet: number; coverage_pct: number;
  item_km: number; load_km: number; utilisation_pct: number; fairness_jain: number; critical_sites_total: number; critical_sites_unresolved: number }
export interface MultiStrategy { strategy: "nearest" | "proportional" | "optimised"; label: string; lines: MultiLine[]; by_resource: ResourceMetrics[]; routes: number; load_km: number }
export interface MultiRun {
  id: string; created_at: string; created_by: string; scenario_id: string; planning_date: string; resources: string[]; solver: string;
  solver_status: string; stages: { stage: number | string; objective: string; status: string; optimal: boolean; ms?: number; note?: string }[];
  fallback_used: boolean; fallback_reason: string | null; fairness_relaxed: { destination: string; resource: string; floor: number; relaxed_to: number; reason: string }[];
  limiting_constraints: string[]; runtime_ms: number; formulation: Record<string, unknown>; inputs_digest: string; optimised: MultiStrategy;
  baselines: Record<"nearest" | "proportional", MultiStrategy>; excluded_sources: { id: string; name: string; resource: string; surplus: number; reason: string | null }[];
  excluded_destinations: { id: string; name: string; resource: string; reason: string }[]; demand_level: "low" | "base" | "high"; simulated: boolean;
}
