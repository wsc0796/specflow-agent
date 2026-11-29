import {
  CommandJournal,
  JournalError,
  commandIdentity,
  commandScopeKey,
  fingerprint,
  unresolved,
  type CommandRecord,
} from "./journal";
import type { Bootstrap, Entity, ReceiptLookup, Scope } from "./types";
export type LookupResult = ReceiptLookup & { journal_warning?: string };

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public requestId?: string,
    public details?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}
export class ApiClient {
  private key = "";
  private readonly bodies = new Map<
    string,
    { path: string; payload: unknown }
  >();
  constructor(
    public readonly journal = new CommandJournal(),
    private readonly transport: typeof fetch = (...args) => fetch(...args),
  ) {}
  async connect(key: string): Promise<Bootstrap> {
    this.key = key;
    try {
      const result = await this.get<Bootstrap>("/ui/bootstrap");
      if (
        !result ||
        typeof result.execution_mode !== "string" ||
        !Array.isArray(result.profiles) ||
        !result.capabilities ||
        typeof result.capabilities !== "object"
      )
        throw new ApiError(
          502,
          "BOOTSTRAP_CONTRACT_INVALID",
          "服务端能力响应不完整，暂不开放业务操作",
        );
      return result;
    } catch (error) {
      this.key = "";
      throw error;
    }
  }
  disconnect(): void {
    this.key = "";
    this.bodies.clear();
  }
  private async raw(
    path: string,
    options: RequestInit = {},
  ): Promise<Response> {
    if (!this.key)
      throw new ApiError(401, "AUTH_REQUIRED", "请先输入 API Key 连接本地服务");
    const headers = new Headers(options.headers);
    headers.set("X-API-Key", this.key);
    if (options.body) headers.set("Content-Type", "application/json");
    let response: Response;
    const controller = new AbortController();
    let timedOut = false;
    const abort = () => controller.abort();
    options.signal?.addEventListener("abort", abort, { once: true });
    if (options.signal?.aborted) controller.abort();
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, 45_000);
    try {
      response = await this.transport("/api/v1" + path, {
        ...options,
        headers,
        signal: controller.signal,
        cache: "no-store",
      });
    } catch (error) {
      if (
        !timedOut &&
        error instanceof DOMException &&
        error.name === "AbortError"
      )
        throw error;
      throw new ApiError(
        0,
        "TRANSPORT_UNCONFIRMED",
        "连接中断或等待超时，受理与业务结果尚待确认；请查询原命令记录",
      );
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", abort);
    }
    if (!response.ok) {
      let data: {
        error?: {
          code?: string;
          message?: string;
          request_id?: string;
          details?: unknown;
        };
        detail?: unknown;
      } = {};
      try {
        data = await response.json();
      } catch {
        /* Non-JSON failure remains an HTTP error. */
      }
      const detail =
        typeof data.detail === "string"
          ? data.detail
          : data.detail
            ? JSON.stringify(data.detail)
            : `请求失败（HTTP ${response.status}）`;
      throw new ApiError(
        response.status,
        data.error?.code ?? `HTTP_${response.status}`,
        data.error?.message ?? detail,
        data.error?.request_id,
        data.error?.details ?? data.detail,
      );
    }
    return response;
  }
  async get<T = unknown>(path: string, signal?: AbortSignal): Promise<T> {
    return (await this.raw(path, { signal })).json();
  }
  async query<T = unknown>(path: string, payload: unknown): Promise<T> {
    return (
      await this.raw(path, { method: "POST", body: JSON.stringify(payload) })
    ).json();
  }
  async command<T = Entity>(
    operation: string,
    scope: Scope,
    path: string,
    payload: unknown,
  ): Promise<T> {
    const payloadFingerprint = await fingerprint(payload);
    const pending = this.journal
      .writableSnapshot()
      .records.find(
        (record) =>
          record.operation === operation &&
          unresolved(record) &&
          commandScopeKey(record.operation, record.scope) ===
            commandScopeKey(operation, scope),
      );
    if (pending)
      throw new ApiError(
        409,
        "COMMAND_CONFIRMATION_REQUIRED",
        "此对象的原操作仍待确认。请先查询原受理记录；不会生成新命令或重新派发正文。",
        undefined,
        { command_id: pending.command_id },
      );
    const key = crypto.randomUUID();
    const obj =
      payload && typeof payload === "object"
        ? (payload as Record<string, unknown>)
        : {};
    const versions = Object.fromEntries(
      Object.entries(obj).filter(
        ([name, v]) =>
          name.startsWith("expected_") &&
          (typeof v === "string" || typeof v === "number"),
      ),
    ) as Record<string, string | number>;
    const record: CommandRecord = {
      command_id: key,
      idempotency_key: key,
      operation,
      scope,
      versions,
      payload_fingerprint: payloadFingerprint,
      state: "pending",
      created_at: new Date().toISOString(),
    };
    this.journal.put(record); // Storage failure prevents dispatch: do not lose the stable command identity.
    this.bodies.set(key, { path, payload });
    return this.send<T>(record, path, payload);
  }
  private async send<T>(
    record: CommandRecord,
    path: string,
    payload: unknown,
  ): Promise<T> {
    let result: T;
    try {
      result = (await (
        await this.raw(path, {
          method: "POST",
          headers: { "Idempotency-Key": record.idempotency_key },
          body: JSON.stringify(payload),
        })
      ).json()) as T;
    } catch (error) {
      const knownRejection =
        error instanceof ApiError &&
        [400, 401, 403, 404, 409, 422, 429].includes(error.status) &&
        !/UNKNOWN/.test(error.code);
      try {
        this.journal.put({
          ...record,
          state: knownRejection ? "rejected" : "unconfirmed",
        });
      } catch {
        /* Preserve the actual HTTP outcome; the original pending identity remains. */
      }
      throw error;
    }
    const value = result as Entity;
    try {
      this.journal.put({
        ...record,
        state: "recorded",
        resource_id:
          value.planning_id ??
          value.review_id ??
          value.discovery_id ??
          value.id,
      });
    } catch {
      /* The server response is evidence even when local bookkeeping fails. */
    }
    this.bodies.delete(record.command_id);
    return result;
  }
  async lookup(record: CommandRecord): Promise<LookupResult> {
    const snapshot = this.journal.snapshot();
    if (
      !snapshot.records.some(
        (row) => commandIdentity(row) === commandIdentity(record),
      )
    )
      throw new JournalError(
        "JOURNAL_LOOKUP_IDENTITY_UNAVAILABLE",
        "没有可明确识别的原命令身份，不能任意选择冲突记录查询。",
      );
    const result = await this.query<ReceiptLookup>("/command-receipts/lookup", {
      operation: record.operation,
      scope: record.scope,
      command_id: record.command_id,
      idempotency_key: record.idempotency_key,
      ...(record.payload_fingerprint
        ? { payload_fingerprint: record.payload_fingerprint }
        : {}),
    });
    if (result.receipt_state === "recorded") {
      try {
        this.journal.put({ ...record, state: "recorded" });
      } catch {
        return {
          ...result,
          journal_warning:
            "服务端回执已返回，但本地日志未更新；原记录与已有恢复限制保留，请继续核对业务事实。",
        };
      }
    }
    if (snapshot.state === "restricted")
      return {
        ...result,
        journal_warning:
          "本次只完成原身份查询，本地日志仍受限；未查到回执不表示未执行，也不允许重新派发。",
      };
    return result;
  }
  hasOriginalBody(commandId: string): boolean {
    return this.bodies.has(commandId);
  }
  async retry<T>(
    record: CommandRecord,
    serverAllowsRetry: boolean,
  ): Promise<T> {
    const snapshot = this.journal.writableSnapshot();
    const saved = snapshot.records.find(
      (row) => commandIdentity(row) === commandIdentity(record),
    );
    const original = this.bodies.get(record.command_id);
    if (!original || !serverAllowsRetry || !saved || !unresolved(saved))
      throw new ApiError(
        409,
        "REPLAY_NOT_ALLOWED",
        "原正文不在内存或服务端不允许重放；只能查询原受理状态",
      );
    this.journal.put({ ...saved, state: "pending" });
    return this.send<T>(saved, original.path, original.payload);
  }
  async download(path: string, filename: string): Promise<void> {
    const blob = await (await this.raw(path)).blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}
