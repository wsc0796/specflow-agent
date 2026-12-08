import { webcrypto } from "node:crypto";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "./client";
import { CommandJournal, JOURNAL_KEY, type CommandRecord } from "./journal";

const bootstrap = {
  execution_mode: "controlled",
  profiles: [],
  capabilities: {},
};
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" },
  });
beforeEach(() => {
  sessionStorage.clear();
  sessionStorage.setItem(JOURNAL_KEY, "[]");
  vi.stubGlobal("crypto", webcrypto);
});

const prior = (
  id: string,
  state: CommandRecord["state"] = "unconfirmed",
): CommandRecord => ({
  command_id: id,
  idempotency_key: id,
  operation: "planning.answers",
  scope: {
    parent_kind: "planning",
    parent_id: "planning-one",
    project_id: "project-one",
  },
  versions: {},
  payload_fingerprint: "a".repeat(64),
  state,
  created_at: "2026-11-23T00:00:00Z",
});
function storage(initial: string | null = null) {
  let bytes = initial;
  return {
    getItem: vi.fn(() => bytes),
    setItem: vi.fn((_key: string, value: string) => {
      bytes = value;
    }),
    value: () => bytes,
    replace: (value: string | null) => {
      bytes = value;
    },
  };
}
const businessCalls = (transport: ReturnType<typeof vi.fn>) =>
  transport.mock.calls.filter(
    ([path]) =>
      path !== "/api/v1/ui/bootstrap" &&
      path !== "/api/v1/command-receipts/lookup",
  );

describe("bounded journal dispatch and recovery", () => {
  it.each([false, true])(
    "an incomplete task-limited identity blocks business dispatch (wrong kind=%s)",
    async (wrongKind) => {
      const incomplete = {
        ...prior("incomplete"),
        operation: "knowledge.applicability.confirm",
        scope: {
          parent_kind: wrongKind ? "planning" : "knowledge",
          parent_id: "entry-one",
          project_id: "project-one",
        },
      };
      const backing = storage(JSON.stringify([incomplete]));
      const transport = vi.fn().mockImplementation(async () => json(bootstrap));
      const client = new ApiClient(new CommandJournal(backing), transport);
      await client.connect("synthetic");
      await expect(
        client.command(
          "knowledge.applicability.confirm",
          {
            parent_kind: "knowledge",
            parent_id: "entry-one",
            project_id: "project-one",
            planning_id: "planning-one",
          },
          "/confirm",
          {},
        ),
      ).rejects.toMatchObject({ code: "JOURNAL_RECOVERY_RESTRICTED" });
      expect(client.journal.read()).toEqual([]);
      expect(businessCalls(transport)).toHaveLength(0);
      expect(backing.setItem).not.toHaveBeenCalled();
    },
  );

  it("a valid legacy project alias still blocks a new key for the same registered operation scope", async () => {
    const old = {
      ...prior("old-create"),
      operation: "planning.create",
      scope: { parent_kind: "project" as const, parent_id: "project-one" },
    };
    const transport = vi.fn().mockImplementation(async () => json(bootstrap));
    const client = new ApiClient(
      new CommandJournal(storage(JSON.stringify([old]))),
      transport,
    );
    await client.connect("synthetic");
    await expect(
      client.command(
        "planning.create",
        {
          parent_kind: "project",
          parent_id: "project-one",
          project_id: "project-one",
        },
        "/planning-requests",
        {},
      ),
    ).rejects.toMatchObject({ code: "COMMAND_CONFIRMATION_REQUIRED" });
    expect(businessCalls(transport)).toHaveLength(0);
  });
  it("does not bypass an old unresolved identity after many terminal updates", async () => {
    const original = prior("old-one");
    const done = Array.from({ length: 110 }, (_, i) =>
      prior(`done-${i}`, "recorded"),
    );
    const journal = new CommandJournal(
      storage(JSON.stringify([...done, original])),
    );
    journal.put({ ...done[0], resource_id: "updated" });
    const transport = vi.fn().mockResolvedValue(json(bootstrap));
    const client = new ApiClient(journal, transport);
    await client.connect("synthetic");
    await expect(
      client.command(
        original.operation,
        original.scope,
        "/planning-requests/planning-one/answers",
        { text: "new body" },
      ),
    ).rejects.toMatchObject({ code: "COMMAND_CONFIRMATION_REQUIRED" });
    expect(businessCalls(transport)).toHaveLength(0);
    expect(journal.read()).toContainEqual(original);
  });

  it("sends no business HTTP when full, but original lookup updates can release capacity", async () => {
    const rows = Array.from({ length: 100 }, (_, i) => prior(`pending-${i}`));
    const journal = new CommandJournal(storage(JSON.stringify(rows)));
    const transport = vi.fn().mockImplementation(async (path) =>
      path === "/api/v1/ui/bootstrap"
        ? json(bootstrap)
        : path === "/api/v1/command-receipts/lookup"
          ? json({
              receipt_state: "recorded",
              command_id: rows[0].command_id,
              operation: rows[0].operation,
              resource_refs: [],
            })
          : json({ id: "project-new" }, 201),
    );
    const client = new ApiClient(journal, transport);
    await client.connect("synthetic");
    await expect(
      client.command(
        "project.create",
        { parent_kind: "service" },
        "/projects",
        { name: "new" },
      ),
    ).rejects.toMatchObject({ code: "JOURNAL_CAPACITY_FULL" });
    expect(businessCalls(transport)).toHaveLength(0);
    expect((await client.lookup(rows[0])).receipt_state).toBe("recorded");
    await client.command(
      "project.create",
      { parent_kind: "service" },
      "/projects",
      { name: "new" },
    );
    expect(businessCalls(transport)).toHaveLength(1);
    expect(
      journal.read().some((row) => row.command_id === rows[0].command_id),
    ).toBe(false);
  });

  it.each(["get", "set"])(
    "%s storage failure never dispatches business HTTP",
    async (method) => {
      const backing = storage("[]");
      if (method === "get")
        backing.getItem.mockImplementation(() => {
          throw new Error("get denied");
        });
      else
        backing.setItem.mockImplementation(() => {
          throw new Error("write denied");
        });
      const transport = vi.fn().mockResolvedValue(json(bootstrap));
      const client = new ApiClient(new CommandJournal(backing), transport);
      await client.connect("synthetic");
      await expect(
        client.command(
          "project.create",
          { parent_kind: "service" },
          "/projects",
          {},
        ),
      ).rejects.toMatchObject({
        code:
          method === "get"
            ? "JOURNAL_RECOVERY_RESTRICTED"
            : "JOURNAL_STORAGE_WRITE_FAILED",
      });
      expect(businessCalls(transport)).toHaveLength(0);
      expect(backing.value()).toBe("[]");
    },
  );

  it("shares historical restriction across clients when a failed read is followed by null", async () => {
    const backing = storage();
    backing.getItem.mockImplementationOnce(() => {
      throw new Error("temporary denial");
    });
    const transport = vi.fn().mockImplementation(async () => json(bootstrap));
    const first = new ApiClient(new CommandJournal(backing), transport);
    const second = new ApiClient(new CommandJournal(backing), transport);
    await first.connect("synthetic");
    await second.connect("synthetic");
    expect(first.journal.snapshot().state).toBe("restricted");
    await expect(
      second.command(
        "project.create",
        { parent_kind: "service" },
        "/projects",
        {},
      ),
    ).rejects.toMatchObject({ code: "JOURNAL_RECOVERY_RESTRICTED" });
    expect(businessCalls(transport)).toHaveLength(0);
    backing.replace("[]");
    expect(second.journal.snapshot().state).toBe("healthy");
  });

  it("a throwing sessionStorage property is restricted and cannot be bypassed by replacing the client", async () => {
    const originalStorage = globalThis.sessionStorage;
    const descriptor = Object.getOwnPropertyDescriptor(
      globalThis,
      "sessionStorage",
    )!;
    originalStorage.removeItem(JOURNAL_KEY);
    const transport = vi.fn().mockImplementation(async () => json(bootstrap));
    Object.defineProperty(globalThis, "sessionStorage", {
      configurable: true,
      get: () => {
        throw new Error("access denied");
      },
    });
    try {
      const first = new ApiClient(undefined, transport);
      await first.connect("synthetic");
      await expect(
        first.command(
          "project.create",
          { parent_kind: "service" },
          "/projects",
          {},
        ),
      ).rejects.toMatchObject({ code: "JOURNAL_RECOVERY_RESTRICTED" });
      Object.defineProperty(globalThis, "sessionStorage", descriptor);
      const second = new ApiClient(undefined, transport);
      await second.connect("synthetic");
      await expect(
        second.command(
          "project.create",
          { parent_kind: "service" },
          "/projects",
          {},
        ),
      ).rejects.toMatchObject({ code: "JOURNAL_RECOVERY_RESTRICTED" });
      expect(businessCalls(transport)).toHaveLength(0);
    } finally {
      Object.defineProperty(globalThis, "sessionStorage", descriptor);
      originalStorage.setItem(JOURNAL_KEY, "[]");
      new CommandJournal().snapshot();
    }
  });

  it("keeps safe residual lookup evidence and links without overwriting corruption or unlocking dispatch", async () => {
    const original = prior("safe-one");
    const bytes = JSON.stringify([original, { broken: true }]);
    const backing = storage(bytes);
    const receipt = {
      receipt_state: "recorded",
      command_id: original.command_id,
      operation: original.operation,
      resource_refs: [{ kind: "planning", id: "planning-one" }],
    };
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockResolvedValueOnce(json(receipt));
    const client = new ApiClient(new CommandJournal(backing), transport);
    await client.connect("synthetic");
    const result = await client.lookup(original);
    expect(result).toMatchObject(receipt);
    expect(result.journal_warning).toContain("本地日志未更新");
    expect(backing.setItem).not.toHaveBeenCalled();
    expect(backing.value()).toBe(bytes);
    expect(client.journal.snapshot().state).toBe("restricted");
    await expect(
      client.command(
        "project.create",
        { parent_kind: "service" },
        "/projects",
        {},
      ),
    ).rejects.toMatchObject({ code: "JOURNAL_RECOVERY_RESTRICTED" });
    await expect(client.retry(original, true)).rejects.toMatchObject({
      code: "JOURNAL_RECOVERY_RESTRICTED",
    });
    expect(businessCalls(transport)).toHaveLength(0);
  });

  it("does not query an arbitrary conflicting command identity", async () => {
    const original = prior("conflict");
    const backing = storage(
      JSON.stringify([original, { ...original, idempotency_key: "other" }]),
    );
    const transport = vi.fn().mockResolvedValue(json(bootstrap));
    const client = new ApiClient(new CommandJournal(backing), transport);
    await client.connect("synthetic");
    await expect(client.lookup(original)).rejects.toMatchObject({
      code: "JOURNAL_LOOKUP_IDENTITY_UNAVAILABLE",
    });
    expect(transport).toHaveBeenCalledTimes(1);
  });

  it("blocks an otherwise permitted original-body retry after history becomes restricted", async () => {
    const backing = storage("[]");
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockRejectedValueOnce(new TypeError("network"));
    const client = new ApiClient(new CommandJournal(backing), transport);
    await client.connect("synthetic");
    await expect(
      client.command(
        "project.create",
        { parent_kind: "service" },
        "/projects",
        { name: "original" },
      ),
    ).rejects.toMatchObject({ code: "TRANSPORT_UNCONFIRMED" });
    const original = client.journal.read()[0];
    expect(client.hasOriginalBody(original.command_id)).toBe(true);
    backing.replace(JSON.stringify([original, null]));
    await expect(client.retry(original, true)).rejects.toMatchObject({
      code: "JOURNAL_RECOVERY_RESTRICTED",
    });
    expect(businessCalls(transport)).toHaveLength(1);
  });

  it("preserves a successful business response if bookkeeping fails after its pending claim", async () => {
    const backing = storage("[]");
    backing.setItem
      .mockImplementationOnce((_key: string, value: string) =>
        backing.replace(value),
      )
      .mockImplementation(() => {
        throw new Error("write failed after HTTP");
      });
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockResolvedValueOnce(
        json({ planning_id: "accepted", status: "queued" }, 202),
      );
    const client = new ApiClient(new CommandJournal(backing), transport);
    await client.connect("synthetic");
    const response = await client.command(
      "planning.create",
      { parent_kind: "project", parent_id: "project-one" },
      "/planning-requests",
      {},
    );
    expect(response).toMatchObject({
      planning_id: "accepted",
      status: "queued",
    });
    expect(client.journal.read()[0].state).toBe("pending");
    expect(businessCalls(transport)).toHaveLength(1);
  });

  it("returns a successful lookup even when its healthy journal later cannot write", async () => {
    const original = prior("original");
    const backing = storage(JSON.stringify([original]));
    backing.setItem.mockImplementation(() => {
      throw new Error("quota");
    });
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockResolvedValueOnce(
        json({
          receipt_state: "recorded",
          resource_refs: [{ kind: "planning", id: "planning-one" }],
        }),
      );
    const client = new ApiClient(new CommandJournal(backing), transport);
    await client.connect("synthetic");
    const result = await client.lookup(original);
    expect(result.receipt_state).toBe("recorded");
    expect(result.journal_warning).toContain("本地日志未更新");
    expect(client.journal.read()[0].state).toBe("unconfirmed");
    expect(businessCalls(transport)).toHaveLength(0);
  });

  it("not_recorded stays query-only in restricted storage and never authorizes a retry", async () => {
    const original = prior("safe-one");
    const backing = storage(JSON.stringify([original, null]));
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockResolvedValueOnce(
        json({ receipt_state: "not_recorded", resource_refs: [] }),
      );
    const client = new ApiClient(new CommandJournal(backing), transport);
    await client.connect("synthetic");
    expect((await client.lookup(original)).receipt_state).toBe("not_recorded");
    expect(client.journal.snapshot().state).toBe("restricted");
    expect(backing.setItem).not.toHaveBeenCalled();
    await expect(client.retry(original, true)).rejects.toMatchObject({
      code: "JOURNAL_RECOVERY_RESTRICTED",
    });
    expect(businessCalls(transport)).toHaveLength(0);
  });
});

describe("digest completion is the dispatch serialization boundary", () => {
  function controlledDigest() {
    const release: Array<() => void> = [];
    vi.stubGlobal("crypto", {
      randomUUID: () => webcrypto.randomUUID(),
      subtle: {
        digest: () =>
          new Promise<ArrayBuffer>((resolve) => {
            release.push(() => resolve(new Uint8Array(32).buffer));
          }),
      },
    });
    return release;
  }

  it.each(["corrupt", "full"])(
    "rechecks %s history after hashing before any business HTTP",
    async (change) => {
      const release = controlledDigest();
      const backing = storage("[]");
      const transport = vi.fn().mockResolvedValue(json(bootstrap));
      const client = new ApiClient(new CommandJournal(backing), transport);
      await client.connect("synthetic");
      const pending = client.command(
        "project.create",
        { parent_kind: "service" },
        "/projects",
        {},
      );
      backing.replace(
        change === "corrupt"
          ? "broken"
          : JSON.stringify(
              Array.from({ length: 100 }, (_, i) => prior(`pending-${i}`)),
            ),
      );
      release[0]();
      await expect(pending).rejects.toMatchObject({
        code:
          change === "corrupt"
            ? "JOURNAL_RECOVERY_RESTRICTED"
            : "JOURNAL_CAPACITY_FULL",
      });
      expect(businessCalls(transport)).toHaveLength(0);
    },
  );

  it.each([false, true])(
    "two clients share a synchronous pending claim; different task=%s",
    async (differentTask) => {
      const release = controlledDigest();
      const backing = storage("[]");
      const businessResponses: Array<(response: Response) => void> = [];
      const transport = vi.fn().mockImplementation(async (path) =>
        path === "/api/v1/ui/bootstrap"
          ? json(bootstrap)
          : new Promise<Response>((resolve) => {
              businessResponses.push(resolve);
            }),
      );
      const first = new ApiClient(new CommandJournal(backing), transport);
      const second = new ApiClient(new CommandJournal(backing), transport);
      await first.connect("synthetic");
      await second.connect("synthetic");
      const scope = {
        parent_kind: "knowledge" as const,
        parent_id: "entry-one",
        project_id: "project-one",
        planning_id: "planning-one",
      };
      const firstPromise = first.command(
        "knowledge.applicability.confirm",
        scope,
        "/first",
        {},
      );
      const secondPromise = second.command(
        "knowledge.applicability.confirm",
        {
          ...scope,
          planning_id: differentTask ? "planning-two" : "planning-one",
        },
        "/second",
        {},
      );
      const secondOutcome = secondPromise.catch((error) => error);
      release[0]();
      release[1]();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      expect(businessCalls(transport)).toHaveLength(differentTask ? 2 : 1);
      if (!differentTask)
        expect(await secondOutcome).toMatchObject({
          code: "COMMAND_CONFIRMATION_REQUIRED",
        });
      expect(
        first.journal.read().filter((row) => row.state === "pending"),
      ).toHaveLength(differentTask ? 2 : 1);
      businessResponses.forEach((resolve) =>
        resolve(json({ id: "accepted" }, 201)),
      );
      await firstPromise;
      if (differentTask) await secondPromise;
    },
  );
});
describe("API truth and idempotency", () => {
  it("does not send a request before authentication", async () => {
    const transport = vi.fn();
    const client = new ApiClient(new CommandJournal(), transport);
    await expect(client.get("/projects")).rejects.toMatchObject({
      status: 401,
    });
    expect(transport).not.toHaveBeenCalled();
  });
  it("sends API key only as a header and never persists it", async () => {
    const transport = vi.fn().mockResolvedValue(json(bootstrap));
    const client = new ApiClient(new CommandJournal(), transport);
    await client.connect("SYNTHETIC-KEY");
    expect(transport.mock.calls[0][0]).toBe("/api/v1/ui/bootstrap");
    expect(
      new Headers(transport.mock.calls[0][1].headers).get("X-API-Key"),
    ).toBe("SYNTHETIC-KEY");
    expect(JSON.stringify(sessionStorage)).not.toContain("SYNTHETIC-KEY");
    client.disconnect();
    await expect(client.get("/projects")).rejects.toBeInstanceOf(ApiError);
  });
  it("understands current HTTP detail and domain error envelopes", async () => {
    const transport = vi
      .fn()
      .mockResolvedValueOnce(
        json({ detail: "Invalid or missing API key." }, 401),
      );
    await expect(
      new ApiClient(new CommandJournal(), transport).connect("wrong"),
    ).rejects.toMatchObject({
      status: 401,
      message: "Invalid or missing API key.",
    });
    transport.mockResolvedValueOnce(json(bootstrap)).mockResolvedValueOnce(
      json(
        {
          error: {
            code: "INPUT_VERSION_CONFLICT",
            message: "changed",
            request_id: "req-1",
            details: { current_input_id: "new" },
          },
        },
        409,
      ),
    );
    const client = new ApiClient(new CommandJournal(), transport);
    await client.connect("synthetic");
    await expect(client.get("/planning-requests/p")).rejects.toMatchObject({
      code: "INPUT_VERSION_CONFLICT",
      requestId: "req-1",
    });
  });
  it("records a real acceptance without persisting payload or claiming business completion", async () => {
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockResolvedValueOnce(
        json({ planning_id: "p-1", status: "queued" }, 202),
      );
    const client = new ApiClient(new CommandJournal(), transport);
    await client.connect("synthetic");
    const response = await client.command(
      "planning.create",
      { parent_kind: "project", parent_id: "project-1" },
      "/planning-requests",
      { request: "PRIVATE REQUIREMENT" },
    );
    expect(response.status).toBe("queued");
    const saved = client.journal.read()[0];
    expect(saved.state).toBe("recorded");
    expect(saved.resource_id).toBe("p-1");
    expect(sessionStorage.getItem(JOURNAL_KEY)).not.toContain(
      "PRIVATE REQUIREMENT",
    );
    expect(
      new Headers(transport.mock.calls[1][1].headers).get("Idempotency-Key"),
    ).toBe(saved.idempotency_key);
  });
  it("after a lost response and reload, performs only authenticated lookup, never body replay", async () => {
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockRejectedValueOnce(new TypeError("network"));
    const client = new ApiClient(new CommandJournal(), transport);
    await client.connect("synthetic");
    await expect(
      client.command(
        "planning.create",
        { parent_kind: "project", parent_id: "project-1" },
        "/planning-requests",
        { request: "BODY THAT MUST NOT PERSIST" },
      ),
    ).rejects.toMatchObject({ code: "TRANSPORT_UNCONFIRMED" });
    const saved = client.journal.read()[0];
    expect(saved.state).toBe("unconfirmed");
    const reloadedTransport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockResolvedValueOnce(
        json({
          receipt_state: "not_recorded",
          command_id: saved.command_id,
          operation: saved.operation,
          resource_refs: [],
        }),
      );
    const reloaded = new ApiClient(new CommandJournal(), reloadedTransport);
    await reloaded.connect("synthetic");
    expect(reloaded.hasOriginalBody(saved.command_id)).toBe(false);
    await expect(reloaded.retry(saved, true)).rejects.toMatchObject({
      code: "REPLAY_NOT_ALLOWED",
    });
    const result = await reloaded.lookup(saved);
    expect(result.receipt_state).toBe("not_recorded");
    expect(reloadedTransport).toHaveBeenCalledTimes(2);
    const lookupBody = JSON.parse(reloadedTransport.mock.calls[1][1].body);
    expect(lookupBody.idempotency_key).toBe(saved.idempotency_key);
    expect(JSON.stringify(lookupBody)).not.toContain("BODY THAT");
    await expect(
      reloaded.command("planning.create", saved.scope, "/planning-requests", {
        request: "new key must not bypass unknown",
      }),
    ).rejects.toMatchObject({ code: "COMMAND_CONFIRMATION_REQUIRED" });
    expect(reloadedTransport).toHaveBeenCalledTimes(2);
    expect(reloaded.journal.read()).toHaveLength(1);
  });
  it("an explicit in-memory retry requires server permission and keeps key and payload", async () => {
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockRejectedValueOnce(new TypeError("network"))
      .mockResolvedValueOnce(json({ planning_id: "p-1" }, 202));
    const client = new ApiClient(new CommandJournal(), transport);
    await client.connect("synthetic");
    await expect(
      client.command(
        "planning.create",
        { parent_kind: "project", parent_id: "project-one" },
        "/planning-requests",
        { request: "same" },
      ),
    ).rejects.toBeInstanceOf(ApiError);
    const record = client.journal.read()[0];
    await expect(client.retry(record, false)).rejects.toMatchObject({
      code: "REPLAY_NOT_ALLOWED",
    });
    await client.retry(record, true);
    expect(transport.mock.calls[1][1].body).toBe(
      transport.mock.calls[2][1].body,
    );
    expect(
      new Headers(transport.mock.calls[1][1].headers).get("Idempotency-Key"),
    ).toBe(
      new Headers(transport.mock.calls[2][1].headers).get("Idempotency-Key"),
    );
  });
  it("a server failure is not proof that the original mutation was never accepted", async () => {
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockResolvedValueOnce(json({ detail: "upstream unavailable" }, 503));
    const client = new ApiClient(new CommandJournal(), transport);
    await client.connect("synthetic");
    await expect(
      client.command(
        "project.create",
        { parent_kind: "service" },
        "/projects",
        { name: "private", repository_path: "C:/private" },
      ),
    ).rejects.toMatchObject({ status: 503 });
    expect(client.journal.read()[0].state).toBe("unconfirmed");
    expect(transport).toHaveBeenCalledTimes(2);
    await expect(
      client.command(
        "project.create",
        { parent_kind: "service" },
        "/projects",
        { name: "private", repository_path: "C:/private" },
      ),
    ).rejects.toMatchObject({ code: "COMMAND_CONFIRMATION_REQUIRED" });
    expect(transport).toHaveBeenCalledTimes(2);
  });
  it("separates the same knowledge entry across tasks and reloads its exact scope without persisting reasons", async () => {
    const transport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockRejectedValueOnce(new TypeError("lost confirmation response"))
      .mockResolvedValueOnce(json({ confirmation_id: "confirmation-two" }, 201))
      .mockResolvedValueOnce(
        json({ confirmation_id: "confirmation-one" }, 201),
      );
    const client = new ApiClient(new CommandJournal(), transport);
    await client.connect("synthetic");
    const scope = {
      parent_kind: "knowledge" as const,
      parent_id: "entry-one",
      project_id: "project-one",
      planning_id: "planning-one",
    };
    const body = {
      expected_input_id: "input-one",
      operation: "confirm",
      reason: "PRIVATE CONDITION REASON",
    };
    const path =
      "/planning-requests/planning-one/knowledge/entry-one/applicability-confirmations";
    await expect(
      client.command("knowledge.applicability.confirm", scope, path, body),
    ).rejects.toMatchObject({ code: "TRANSPORT_UNCONFIRMED" });
    const saved = new CommandJournal().read()[0];
    expect(saved.scope).toEqual(scope);
    await expect(
      client.command("knowledge.applicability.confirm", scope, path, body),
    ).rejects.toMatchObject({ code: "COMMAND_CONFIRMATION_REQUIRED" });
    await client.command(
      "knowledge.applicability.confirm",
      { ...scope, planning_id: "planning-two" },
      "/planning-requests/planning-two/knowledge/entry-one/applicability-confirmations",
      { ...body, expected_input_id: "input-two" },
    );
    expect(transport).toHaveBeenCalledTimes(3);
    await client.retry(saved, true);
    expect(transport.mock.calls[3][0]).toBe(transport.mock.calls[1][0]);
    expect(transport.mock.calls[3][1].body).toBe(
      transport.mock.calls[1][1].body,
    );
    expect(
      new Headers(transport.mock.calls[3][1].headers).get("Idempotency-Key"),
    ).toBe(saved.idempotency_key);
    expect(sessionStorage.getItem(JOURNAL_KEY)).not.toContain(
      "PRIVATE CONDITION REASON",
    );
    const reloadTransport = vi
      .fn()
      .mockResolvedValueOnce(json(bootstrap))
      .mockResolvedValueOnce(
        json({ receipt_state: "recorded", resource_refs: [] }),
      );
    const reloaded = new ApiClient(new CommandJournal(), reloadTransport);
    await reloaded.connect("synthetic");
    await reloaded.lookup(saved);
    const lookup = JSON.parse(reloadTransport.mock.calls[1][1].body);
    expect(lookup.scope).toEqual(scope);
    expect(lookup.idempotency_key).toBe(saved.idempotency_key);
    expect(JSON.stringify(lookup)).not.toContain("PRIVATE CONDITION REASON");
  });
});
