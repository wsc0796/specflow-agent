import { describe, expect, it, vi } from "vitest";
import {
  CommandJournal,
  JOURNAL_KEY,
  sanitizeRecord,
  type CommandRecord,
} from "./journal";

const record: CommandRecord = {
  command_id: "cmd-1",
  idempotency_key: "cmd-1",
  operation: "planning.answers",
  scope: { parent_kind: "planning", parent_id: "p-1", project_id: "project-1" },
  versions: { expected_input_id: "input-1", expected_control_version: 2 },
  payload_fingerprint: "a".repeat(64),
  state: "pending",
  created_at: "2026-11-11T00:00:00Z",
};
describe("non-sensitive command journal", () => {
  it("stores only the identity whitelist, never payload, answer, key secret or prompt", () => {
    sessionStorage.clear();
    const journal = new CommandJournal();
    const unsafe = {
      ...record,
      payload: { answer: "PRIVATE ANSWER" },
      api_key: "API SECRET",
      prompt: "PROMPT BODY",
      receipt: { body: "RECEIPT SECRET" },
    };
    journal.put(unsafe);
    const text = sessionStorage.getItem(JOURNAL_KEY)!;
    expect(text).not.toContain("PRIVATE");
    expect(text).not.toContain("SECRET");
    expect(text).not.toContain("PROMPT");
    expect(journal.read()).toEqual([record]);
  });
  it("updates the same identity and preserves the original key across reload", () => {
    sessionStorage.clear();
    new CommandJournal().put(record);
    new CommandJournal().put({ ...record, state: "unconfirmed" });
    const reloaded = new CommandJournal().read();
    expect(reloaded).toHaveLength(1);
    expect(reloaded[0].idempotency_key).toBe("cmd-1");
    expect(reloaded[0].state).toBe("unconfirmed");
  });
  it("preserves only a valid planning identity for task-bound knowledge recovery", () => {
    sessionStorage.clear();
    const scoped = {
      ...record,
      operation: "knowledge.applicability.confirm",
      scope: {
        parent_kind: "knowledge" as const,
        parent_id: "entry-one",
        project_id: "project-one",
        planning_id: "planning-one",
      },
    };
    new CommandJournal().put(scoped);
    expect(new CommandJournal().read()[0].scope).toEqual(scoped.scope);
    expect(
      sanitizeRecord({
        ...scoped,
        scope: { ...scoped.scope, planning_id: "C:/private/path" },
      }).scope,
    ).not.toHaveProperty("planning_id");
    expect(sanitizeRecord(record).scope).toEqual(record.scope);
  });
  it("drops sensitive version extensions and arbitrary paths", () => {
    const cleaned = sanitizeRecord({
      ...record,
      scope: { parent_kind: "planning", parent_id: "C:/private/path" },
      versions: {
        expected_input_id: "input-1",
        answer: "do not persist",
        expected_version: "PRIVATE BODY",
      },
    });
    expect(cleaned.scope.parent_id).toBeUndefined();
    expect(cleaned.versions).toEqual({ expected_input_id: "input-1" });
  });
  it("restricts invalid storage without treating it as a first empty history", () => {
    sessionStorage.setItem(JOURNAL_KEY, "not-json");
    expect(new CommandJournal().read()).toEqual([]);
    expect(new CommandJournal().snapshot().state).toBe("restricted");
    sessionStorage.setItem(
      JOURNAL_KEY,
      JSON.stringify([{ payload: "secret" }]),
    );
    expect(new CommandJournal().read()).toEqual([]);
  });
});

const saved = (
  id: string,
  state: CommandRecord["state"] = "unconfirmed",
): CommandRecord => ({
  ...record,
  command_id: id,
  idempotency_key: id,
  state,
});
function memory(initial: string | null = null) {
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

describe("journal capacity protects unresolved identities", () => {
  it("keeps an old unresolved row while updating over 100 terminal rows", () => {
    const pending = saved("old-pending");
    const terminal = Array.from({ length: 110 }, (_, i) =>
      saved(`done-${i}`, "recorded"),
    );
    const storage = memory(JSON.stringify([...terminal, pending]));
    const journal = new CommandJournal(storage);
    journal.put({ ...terminal[0], resource_id: "updated-resource" });
    expect(journal.read()).toHaveLength(100);
    expect(
      journal.read().find((row) => row.command_id === pending.command_id),
    ).toEqual(pending);
    expect(
      journal.read().find((row) => row.command_id === "done-0")?.resource_id,
    ).toBe("updated-resource");
    expect(journal.read().some((row) => row.command_id === "done-109")).toBe(
      false,
    );
  });

  it("blocks new identities at 100 unresolved but allows existing updates and releases a terminal slot", () => {
    const rows = Array.from({ length: 100 }, (_, i) => saved(`pending-${i}`));
    const storage = memory(JSON.stringify(rows));
    const journal = new CommandJournal(storage);
    expect(() => journal.put(saved("new-one"))).toThrow(/100 个未决命令/);
    expect(storage.setItem).not.toHaveBeenCalled();
    journal.put({ ...rows[0], state: "pending" });
    expect(journal.read()).toHaveLength(100);
    journal.put({ ...rows[0], state: "recorded" });
    journal.put(saved("new-one"));
    expect(journal.read()).toHaveLength(100);
    expect(journal.read().every((row) => row.state === "unconfirmed")).toBe(
      true,
    );
    expect(
      journal.read().some((row) => row.command_id === rows[0].command_id),
    ).toBe(false);
  });

  it("never truncates an existing oversized unresolved history on status update", () => {
    const rows = Array.from({ length: 102 }, (_, i) => saved(`pending-${i}`));
    const journal = new CommandJournal(memory(JSON.stringify(rows)));
    journal.put({ ...rows[0], state: "pending" });
    expect(journal.read()).toHaveLength(102);
  });
});

describe("restricted snapshots preserve original bytes and safe lookup identities", () => {
  it.each([
    {
      operation: "knowledge.applicability.confirm",
      scope: {
        parent_kind: "knowledge",
        project_id: "project-one",
        parent_id: "entry-one",
      },
    },
    {
      operation: "knowledge.applicability.withdraw",
      scope: {
        parent_kind: "knowledge",
        planning_id: "planning-one",
        parent_id: "entry-one",
      },
    },
    {
      operation: "knowledge.applicability.confirm",
      scope: {
        parent_kind: "planning",
        project_id: "project-one",
        parent_id: "entry-one",
        planning_id: "planning-one",
      },
    },
    { operation: "planning.answers", scope: { parent_kind: "planning" } },
    {
      operation: "review.retry",
      scope: { parent_kind: "planning", parent_id: "review-one" },
    },
  ])("rejects missing or wrong required scope for $operation", (fields) => {
    const journal = new CommandJournal(
      memory(JSON.stringify([{ ...saved("incomplete"), ...fields }])),
    );
    expect(journal.snapshot()).toMatchObject({
      state: "restricted",
      records: [],
    });
  });

  it("keeps valid legacy project aliases and knowledge reviews readable", () => {
    const rows = [
      {
        ...saved("old-create"),
        operation: "planning.create",
        scope: { parent_kind: "project", parent_id: "project-one" },
      },
      {
        ...saved("old-review"),
        operation: "knowledge.review",
        scope: {
          parent_kind: "knowledge",
          project_id: "project-one",
          parent_id: "entry-one",
        },
      },
    ];
    expect(
      new CommandJournal(memory(JSON.stringify(rows))).snapshot(),
    ).toMatchObject({ state: "healthy", records: rows });
  });
  it.each(["not-json", "{}", "null"])(
    "restricts invalid root %s and preserves bytes",
    (initial) => {
      const storage = memory(initial);
      const journal = new CommandJournal(storage);
      expect(journal.snapshot()).toMatchObject({
        state: "restricted",
        records: [],
      });
      expect(() => journal.put(saved("new"))).toThrow(/恢复受限/);
      expect(storage.value()).toBe(initial);
      expect(storage.setItem).not.toHaveBeenCalled();
    },
  );

  it.each([
    { scope: [] },
    { scope: { parent_kind: "planning", parent_id: "C:/private" } },
    { scope: { parent_kind: "knowledge", planning_id: null } },
    { versions: [] },
    { versions: { expected_version: { nested: true } } },
  ])(
    "rejects malformed nested identity %j while retaining unrelated valid rows",
    (extension) => {
      const good = saved("safe-one");
      const storage = memory(
        JSON.stringify([good, { ...saved("bad-one"), ...extension }]),
      );
      const journal = new CommandJournal(storage);
      expect(journal.snapshot()).toMatchObject({
        state: "restricted",
        records: [good],
      });
      expect(storage.setItem).not.toHaveBeenCalled();
    },
  );

  it("ignores unknown extensions with the existing sensitive-data whitelist", () => {
    const good = saved("safe-one");
    const journal = new CommandJournal(
      memory(
        JSON.stringify([
          {
            ...good,
            payload: "PRIVATE",
            versions: { ...good.versions, answer: "SECRET" },
            scope: { ...good.scope, unknown: "IGNORED" },
          },
        ]),
      ),
    );
    expect(journal.snapshot()).toEqual({
      state: "healthy",
      records: [good],
      reason: null,
    });
  });

  it.each(["command", "scope-key", "scope-metadata", "malformed-duplicate"])(
    "excludes all ambiguous %s identities from lookup",
    (variant) => {
      const original = saved("conflicting");
      const other =
        variant === "command"
          ? { ...original, payload_fingerprint: "b".repeat(64) }
          : variant === "scope-key"
            ? {
                ...original,
                command_id: "another-command",
                payload_fingerprint: "b".repeat(64),
              }
            : variant === "scope-metadata"
              ? {
                  ...original,
                  scope: { ...original.scope, project_id: "other-project" },
                }
              : { ...original, versions: [] };
      const journal = new CommandJournal(
        memory(JSON.stringify([saved("safe-one"), original, other])),
      );
      expect(journal.snapshot()).toMatchObject({
        state: "restricted",
        records: [saved("safe-one")],
      });
    },
  );

  it("deduplicates identical rows without inventing a conflict", () => {
    const good = saved("safe-one");
    expect(
      new CommandJournal(memory(JSON.stringify([good, good]))).snapshot(),
    ).toMatchObject({ state: "healthy", records: [good] });
  });

  it("distinguishes initial absence from absence after a read error and only recovers on a complete nonmissing history", () => {
    const storage = memory();
    const journal = new CommandJournal(storage);
    expect(journal.snapshot().state).toBe("empty");
    storage.getItem.mockImplementationOnce(() => {
      throw new Error("blocked");
    });
    expect(journal.snapshot().state).toBe("restricted");
    expect(journal.snapshot().state).toBe("restricted");
    expect(new CommandJournal(storage).snapshot().state).toBe("restricted");
    storage.replace("[]");
    expect(journal.snapshot()).toEqual({
      state: "healthy",
      records: [],
      reason: null,
    });
  });

  it("does not access a throwing sessionStorage property during construction", () => {
    const descriptor = Object.getOwnPropertyDescriptor(
      globalThis,
      "sessionStorage",
    )!;
    Object.defineProperty(globalThis, "sessionStorage", {
      configurable: true,
      get: () => {
        throw new Error("denied");
      },
    });
    try {
      const journal = new CommandJournal();
      expect(journal.snapshot()).toMatchObject({
        state: "restricted",
        records: [],
      });
    } finally {
      Object.defineProperty(globalThis, "sessionStorage", descriptor);
    }
  });
});
