import type { Scope } from "./types";

export const JOURNAL_KEY = "specflow.command-identities.v2";
export type CommandState = "pending" | "recorded" | "unconfirmed" | "rejected";
export interface JournalSnapshot {
  state: "empty" | "healthy" | "restricted";
  records: CommandRecord[];
  reason: string | null;
}
export class JournalError extends Error {
  constructor(
    public readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "JournalError";
  }
}
type JournalStorage = Pick<Storage, "getItem" | "setItem">;
const restrictedStorage = new WeakSet<JournalStorage>();
let defaultStorageRestricted = false;
const CAPACITY = 100;
const object = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);
const versionKey =
  /^(expected_)?(input_id|control_version|review_version|version|revision|asset_version|active_version)$/;
export interface CommandRecord {
  command_id: string;
  idempotency_key: string;
  operation: string;
  scope: Scope;
  versions: Record<string, string | number>;
  payload_fingerprint: string;
  state: CommandState;
  created_at: string;
  resource_id?: string;
  receipt_id?: string;
}
const identity = (value: unknown): value is string =>
  typeof value === "string" && /^[a-zA-Z0-9_.:-]{1,180}$/.test(value);
export function sanitizeRecord(record: CommandRecord): CommandRecord {
  const scope: Scope = { parent_kind: record.scope.parent_kind };
  if (identity(record.scope.parent_id))
    scope.parent_id = record.scope.parent_id;
  if (identity(record.scope.project_id))
    scope.project_id = record.scope.project_id;
  if (identity(record.scope.planning_id))
    scope.planning_id = record.scope.planning_id;
  return {
    command_id: record.command_id,
    idempotency_key: record.idempotency_key,
    operation: record.operation,
    scope,
    versions: Object.fromEntries(
      Object.entries(record.versions).filter(
        ([key, value]) =>
          versionKey.test(key) &&
          (typeof value === "number" || identity(value)),
      ),
    ),
    payload_fingerprint: /^[a-f0-9]{64}$/.test(record.payload_fingerprint)
      ? record.payload_fingerprint
      : "",
    state: record.state,
    created_at: record.created_at,
    ...(identity(record.resource_id)
      ? { resource_id: record.resource_id }
      : {}),
    ...(identity(record.receipt_id) ? { receipt_id: record.receipt_id } : {}),
  };
}
function validScope(value: unknown): value is Scope {
  return (
    object(value) &&
    typeof value.parent_kind === "string" &&
    [
      "service",
      "project",
      "planning",
      "review",
      "impact",
      "knowledge",
      "improvement",
      "change",
    ].includes(value.parent_kind) &&
    ["parent_id", "project_id", "planning_id"].every(
      (key) =>
        !Object.hasOwn(value, key) ||
        value[key] === undefined ||
        identity(value[key]),
    )
  );
}
export function commandScopeKey(
  operation: string,
  scope: Scope,
): string | null {
  if (
    [
      "knowledge.applicability.confirm",
      "knowledge.applicability.withdraw",
    ].includes(operation)
  )
    return scope.parent_kind === "knowledge" &&
      scope.project_id &&
      scope.parent_id &&
      scope.planning_id
      ? JSON.stringify(["applicability", scope.planning_id, scope.parent_id])
      : null;
  if (["knowledge.review", "knowledge.revise"].includes(operation))
    return scope.parent_kind === "knowledge" &&
      scope.project_id &&
      scope.parent_id
      ? JSON.stringify([operation, scope.parent_id])
      : null;
  if (operation === "project.create")
    return scope.parent_kind === "service" ? "project.create" : null;
  if (["planning.create", "review.create", "impact.create"].includes(operation))
    return scope.parent_kind === "project" &&
      (scope.project_id || scope.parent_id)
      ? JSON.stringify([operation, scope.project_id ?? scope.parent_id])
      : null;
  const kind =
    /^planning\.(answers|revisions|pause|cancel|resume|restart|summary|memory-extraction)$/.test(
      operation,
    )
      ? "planning"
      : /^review\.(revisions|resolutions|retry)$/.test(operation)
        ? "review"
        : operation === "impact.adopt"
          ? "impact"
          : null;
  if (kind)
    return scope.parent_kind === kind && scope.parent_id
      ? JSON.stringify([operation, scope.parent_id])
      : null;
  if (/^write\.(propose|approval|execute|reconcile)$/.test(operation))
    return ["planning", "review"].includes(scope.parent_kind) && scope.parent_id
      ? JSON.stringify([operation, scope.parent_kind, scope.parent_id])
      : null;
  return JSON.stringify([operation, scopeKey(scope)]);
}
function parseRecord(value: unknown): CommandRecord | null {
  if (
    !object(value) ||
    !identity(value.command_id) ||
    !identity(value.idempotency_key) ||
    !identity(value.operation) ||
    !validScope(value.scope) ||
    !commandScopeKey(value.operation, value.scope) ||
    !object(value.versions) ||
    !Object.entries(value.versions).every(
      ([key, version]) =>
        !versionKey.test(key) ||
        (typeof version === "number"
          ? Number.isFinite(version)
          : identity(version)),
    ) ||
    !(
      value.payload_fingerprint === "" ||
      (typeof value.payload_fingerprint === "string" &&
        /^[a-f0-9]{64}$/.test(value.payload_fingerprint))
    ) ||
    typeof value.state !== "string" ||
    !["pending", "recorded", "unconfirmed", "rejected"].includes(value.state) ||
    typeof value.created_at !== "string" ||
    !Number.isFinite(Date.parse(value.created_at)) ||
    ["resource_id", "receipt_id"].some(
      (key) =>
        Object.hasOwn(value, key) &&
        value[key] !== undefined &&
        !identity(value[key]),
    )
  )
    return null;
  return sanitizeRecord(value as unknown as CommandRecord);
}
const scopeKey = (scope: Scope) =>
  JSON.stringify([
    scope.parent_kind,
    scope.parent_id ?? null,
    scope.project_id ?? null,
    scope.planning_id ?? null,
  ]);
export const commandIdentity = (record: CommandRecord): string =>
  JSON.stringify([
    record.command_id,
    record.idempotency_key,
    record.operation,
    scopeKey(record.scope),
    Object.entries(record.versions).sort(([a], [b]) => a.localeCompare(b)),
    record.payload_fingerprint,
    record.created_at,
  ]);
const completeIdentity = (record: CommandRecord) =>
  JSON.stringify([
    commandIdentity(record),
    record.state,
    record.resource_id ?? null,
    record.receipt_id ?? null,
  ]);
export const unresolved = (record: CommandRecord): boolean =>
  record.state === "pending" || record.state === "unconfirmed";

export class CommandJournal {
  private failureObserved = false;
  constructor(private readonly storage?: JournalStorage) {}
  private currentStorage(): JournalStorage {
    return this.storage ?? globalThis.sessionStorage;
  }
  private restricted(
    records: CommandRecord[],
    reason: string,
    storage?: JournalStorage,
  ): JournalSnapshot {
    this.failureObserved = true;
    if (!this.storage) defaultStorageRestricted = true;
    if (storage) restrictedStorage.add(storage);
    return { state: "restricted", records, reason };
  }
  snapshot(): JournalSnapshot {
    let storage: JournalStorage | undefined;
    try {
      storage = this.currentStorage();
      const text = storage.getItem(JOURNAL_KEY);
      if (text === null)
        return this.failureObserved ||
          restrictedStorage.has(storage) ||
          (!this.storage && defaultStorageRestricted)
          ? this.restricted(
              [],
              "命令历史曾读取失败，当前缺失不能视为首次空记录。",
              storage,
            )
          : { state: "empty", records: [], reason: null };
      const raw: unknown = JSON.parse(text);
      if (!Array.isArray(raw))
        return this.restricted(
          [],
          "命令日志根结构无效，原记录未被覆盖。",
          storage,
        );
      const candidates = raw.map((row: unknown) => ({
        raw: row,
        record: parseRecord(row),
      }));
      const conflicts = new Set<unknown>();
      const groups = new Map<string, typeof candidates>();
      for (const candidate of candidates) {
        if (!object(candidate.raw)) continue;
        const keys: string[] = [];
        if (identity(candidate.raw.command_id))
          keys.push(`command:${candidate.raw.command_id}`);
        if (
          validScope(candidate.raw.scope) &&
          typeof candidate.raw.operation === "string" &&
          commandScopeKey(candidate.raw.operation, candidate.raw.scope) &&
          identity(candidate.raw.idempotency_key)
        )
          keys.push(
            `key:${commandScopeKey(candidate.raw.operation, candidate.raw.scope)}:${candidate.raw.idempotency_key}`,
          );
        for (const key of keys)
          groups.set(key, [...(groups.get(key) ?? []), candidate]);
      }
      for (const group of groups.values()) {
        if (
          group.length > 1 &&
          (!group.every((candidate) => candidate.record) ||
            new Set(
              group.map((candidate) => completeIdentity(candidate.record!)),
            ).size !== 1)
        )
          group.forEach((candidate) => conflicts.add(candidate));
      }
      const seen = new Set<string>();
      const records = candidates.flatMap((candidate) => {
        if (
          !candidate.record ||
          conflicts.has(candidate) ||
          seen.has(candidate.record.command_id)
        )
          return [];
        seen.add(candidate.record.command_id);
        return [candidate.record];
      });
      if (candidates.some((candidate) => !candidate.record) || conflicts.size)
        return this.restricted(
          records,
          "命令日志包含无效行或身份冲突；仅显示可明确识别的原命令，恢复仍受限。",
          storage,
        );
      this.failureObserved = false;
      if (!this.storage) defaultStorageRestricted = false;
      restrictedStorage.delete(storage);
      return { state: "healthy", records, reason: null };
    } catch {
      return this.restricted(
        [],
        "命令日志不可读取或不是有效 JSON，不能确定历史派发状态。",
        storage,
      );
    }
  }
  read(): CommandRecord[] {
    return this.snapshot().records;
  }
  writableSnapshot(): JournalSnapshot {
    const snapshot = this.snapshot();
    if (snapshot.state === "restricted")
      throw new JournalError(
        "JOURNAL_RECOVERY_RESTRICTED",
        "恢复受限：请核对原命令与服务端业务状态，当前禁止新增或重试正文派发。",
      );
    return snapshot;
  }
  put(record: CommandRecord): void {
    const clean = parseRecord(record);
    if (!clean)
      throw new JournalError(
        "JOURNAL_RECORD_INVALID",
        "命令身份或版本字段无效，未写入日志。 ",
      );
    const snapshot = this.writableSnapshot();
    const existing = snapshot.records.find(
      (row) => row.command_id === clean.command_id,
    );
    if (
      (existing && commandIdentity(existing) !== commandIdentity(clean)) ||
      snapshot.records.some(
        (row) =>
          row.command_id !== clean.command_id &&
          row.idempotency_key === clean.idempotency_key &&
          commandScopeKey(row.operation, row.scope) ===
            commandScopeKey(clean.operation, clean.scope),
      )
    )
      throw new JournalError(
        "JOURNAL_IDENTITY_CONFLICT",
        "原命令身份冲突，未覆盖已有记录。",
      );
    if (!existing && snapshot.records.filter(unresolved).length >= CAPACITY)
      throw new JournalError(
        "JOURNAL_CAPACITY_FULL",
        "已有 100 个未决命令，暂停新增派发；可继续查询并更新原命令。",
      );
    const rows = [
      clean,
      ...snapshot.records.filter((row) => row.command_id !== clean.command_id),
    ];
    const pending = rows.filter(unresolved);
    const terminal = rows
      .filter((row) => !unresolved(row))
      .slice(0, Math.max(0, CAPACITY - pending.length));
    try {
      this.currentStorage().setItem(
        JOURNAL_KEY,
        JSON.stringify([...pending, ...terminal]),
      );
    } catch {
      this.failureObserved = true;
      throw new JournalError(
        "JOURNAL_STORAGE_WRITE_FAILED",
        "命令日志无法写入，尚未取得可安全派发的新命令记录。",
      );
    }
  }
}
export async function fingerprint(value: unknown): Promise<string> {
  const sort = (v: unknown): unknown =>
    Array.isArray(v)
      ? v.map(sort)
      : v && typeof v === "object"
        ? Object.fromEntries(
            Object.entries(v)
              .sort(([a], [b]) => a.localeCompare(b))
              .map(([k, x]) => [k, sort(x)]),
          )
        : v;
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(JSON.stringify(sort(value))),
  );
  return [...new Uint8Array(digest)]
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}
