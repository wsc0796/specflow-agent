export type TaskKind = "planning" | "review" | "impact";
export type ScopeKind =
  | "service"
  | "project"
  | "planning"
  | "review"
  | "impact"
  | "knowledge"
  | "improvement"
  | "change";
export interface Scope {
  project_id?: string;
  planning_id?: string;
  parent_kind: ScopeKind;
  parent_id?: string;
}
export interface Permission {
  enabled: boolean;
  reason: string | null;
}
export type AllowedActions = Record<string, Permission>;
export interface Profile {
  id: string;
  name: string;
  kind: TaskKind;
  enabled: boolean;
  disabled_reason?: string | null;
}
export interface Bootstrap {
  execution_mode: string;
  profiles: Profile[];
  capabilities: Record<string, unknown>;
  readiness?: {
    provider_host: string;
    model: string;
    dispatch_enabled: boolean;
    blocked_reason: string | null;
    authorization: string;
    expires: string;
    accounting: string;
    features: { write_execution: boolean; automatic_experience: boolean };
    budget: {
      calls: number;
      max_calls: number;
      max_cost_micro_usd: number;
      settled_micro_usd: number;
      reserved_micro_usd: number;
      unknown_calls: number;
    };
  };
}
export interface Page<T> {
  items: T[];
  next_cursor: string | number | null;
}
export type TaskActivity = "investigate" | "plan_configuration_change";
export interface TaskActivities {
  version: "task-activities.v1";
  activities: TaskActivity[];
}
export interface ApplicabilityGuard {
  version: string;
  scope: "required" | "universal";
  required_activities: TaskActivity[];
  remaining_conditions: string[];
}
export const activityLabels: Record<TaskActivity, string> = {
  investigate: "调查现状",
  plan_configuration_change: "制定配置变更方案",
};
export function taskActivities(value: unknown): TaskActivity[] {
  if (!value || typeof value !== "object") return [];
  const row = value as Partial<TaskActivities>;
  return row.version === "task-activities.v1" &&
    Array.isArray(row.activities) &&
    row.activities.length > 0 &&
    row.activities.every((activity) => Object.hasOwn(activityLabels, activity))
    ? [...new Set(row.activities)].sort()
    : [];
}
export function activityPayload(activities: TaskActivity[]): TaskActivities {
  return {
    version: "task-activities.v1",
    activities: [...new Set(activities)].sort(),
  };
}
export interface Entity {
  id?: string;
  planning_id?: string;
  review_id?: string;
  discovery_id?: string;
  project_id?: string;
  name?: string;
  title?: string;
  text?: string;
  statement?: string;
  status?: string;
  phase?: string;
  reason?: string | null;
  error_code?: string | null;
  input_id?: string;
  input_revision_id?: string;
  control_version?: number;
  review_version?: number;
  version?: number;
  revision?: number;
  candidate_hash?: string;
  source_fingerprint?: string;
  current_plan_id?: string | null;
  current_report_revision_id?: string | null;
  allowed_actions?: AllowedActions;
  [key: string]: unknown;
}
export interface ReceiptLookup {
  receipt_state: "recorded" | "not_recorded";
  command_id: string;
  operation: string;
  resource_refs: Array<{ kind?: string; id?: string; href?: string } | string>;
  receipt?: unknown;
  payload_fingerprint?: string;
}
export const taskBase = (kind: TaskKind) =>
  ({
    planning: "/planning-requests",
    review: "/contract-reviews",
    impact: "/contract-impact-discoveries",
  })[kind];
export const entityId = (value: Entity): string =>
  value.planning_id ?? value.review_id ?? value.discovery_id ?? value.id ?? "";
export const items = (value: unknown): Entity[] => {
  if (!value || typeof value !== "object") return [];
  const rows = (value as { items?: unknown }).items;
  return Array.isArray(rows)
    ? rows.filter((v): v is Entity => !!v && typeof v === "object")
    : [];
};
export const stringValue = (value: unknown): string =>
  typeof value === "string" ? value : value == null ? "" : String(value);
export const actionPermission = (
  entity: Entity | null | undefined,
  operation: string,
): Permission =>
  entity?.allowed_actions?.[operation] ?? {
    enabled: false,
    reason: "服务端尚未提供当前操作许可",
  };
export const planningVersion = (task: Entity) => ({
  expected_input_id: task.input_id,
  expected_control_version: task.control_version,
});
