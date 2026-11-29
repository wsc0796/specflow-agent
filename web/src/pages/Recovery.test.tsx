import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { CommandJournal, type CommandRecord } from "../api/journal";
import { RecoveryPage } from "./Recovery";

const original: CommandRecord = {
  command_id: "original-command",
  idempotency_key: "original-key",
  operation: "planning.answers",
  scope: {
    parent_kind: "planning",
    parent_id: "planning-one",
    project_id: "project-one",
  },
  versions: { expected_input_id: "input-one" },
  payload_fingerprint: "a".repeat(64),
  state: "unconfirmed",
  created_at: "2026-11-23T00:00:00Z",
};
async function fixture({
  corrupt = true,
  writeFailure = false,
  receiptState = "recorded",
} = {}) {
  const bytes = JSON.stringify(
    corrupt ? [original, { malformed: true }] : [original],
  );
  let value = bytes;
  const storage = {
    getItem: vi.fn(() => value),
    setItem: vi.fn((_key: string, text: string) => {
      if (writeFailure) throw new Error("quota");
      value = text;
    }),
  };
  const transport = vi.fn().mockImplementation(
    async (path) =>
      new Response(
        JSON.stringify(
          path === "/api/v1/ui/bootstrap"
            ? { execution_mode: "offline", profiles: [], capabilities: {} }
            : {
                receipt_state: receiptState,
                command_id: original.command_id,
                operation: original.operation,
                resource_refs:
                  receiptState === "recorded"
                    ? [{ kind: "planning", id: "planning-one" }]
                    : [],
              },
        ),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
  );
  const client = new ApiClient(new CommandJournal(storage), transport);
  await client.connect("synthetic");
  render(<RecoveryPage client={client} />);
  return { client, storage, transport, bytes, value: () => value };
}

describe("restricted recovery preserves server evidence", () => {
  it("shows safe residual identity, returns lookup links and remains restricted after refresh", async () => {
    const { transport, bytes, value, storage } = await fixture();
    expect(screen.getByRole("alert")).toHaveTextContent("恢复受限");
    expect(screen.getByText("original-command")).toBeVisible();
    expect(
      screen.getByRole("link", { name: "只读核对原对象" }),
    ).toHaveAttribute("href", "#/tasks/planning/planning-one");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "查询原受理记录" }));
    });
    expect(
      screen.getByText("已找到原受理记录；继续核对对应业务状态"),
    ).toBeVisible();
    expect(
      screen.getByText(/服务端回执已返回，但本地日志未更新/, { selector: "p" }),
    ).toBeVisible();
    expect(
      screen.getByRole("link", { name: "打开原受理任务" }),
    ).toHaveAttribute("href", "#/tasks/planning/planning-one");
    fireEvent.click(screen.getByRole("button", { name: "刷新记录" }));
    expect(screen.getByRole("alert")).toHaveTextContent("恢复受限");
    expect(value()).toBe(bytes);
    expect(storage.setItem).not.toHaveBeenCalled();
    expect(transport.mock.calls.map(([path]) => path)).toEqual([
      "/api/v1/ui/bootstrap",
      "/api/v1/command-receipts/lookup",
    ]);
    const lookup = JSON.parse(transport.mock.calls[1][1].body);
    expect(lookup).toMatchObject({
      command_id: "original-command",
      idempotency_key: "original-key",
      scope: original.scope,
    });
  });

  it("does not hide a recorded response or its links when an initially healthy journal cannot write", async () => {
    const { value, bytes } = await fixture({
      corrupt: false,
      writeFailure: true,
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "查询原受理记录" }));
    });
    expect(
      screen.getByText(/服务端回执已返回，但本地日志未更新/, { selector: "p" }),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "打开原受理任务" })).toBeVisible();
    expect(value()).toBe(bytes);
  });

  it("not_recorded explains uncertainty and exposes no resend action", async () => {
    await fixture({ receiptState: "not_recorded" });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "查询原受理记录" }));
    });
    expect(
      screen.getByText("暂未找到记录，受理仍待核对，不自动重发"),
    ).toBeVisible();
    expect(screen.getByRole("alert")).toHaveTextContent("恢复受限");
    expect(
      screen.queryByRole("button", { name: /重发|重试|清空|重置/ }),
    ).not.toBeInTheDocument();
  });

  it.each(["read-failure", "invalid-root"])(
    "retains a delayed successful receipt after storage becomes %s",
    async (change) => {
      let bytes = JSON.stringify([original]);
      let readFailed = false;
      const storage = {
        getItem: vi.fn(() => {
          if (readFailed) throw new Error("read failed in flight");
          return bytes;
        }),
        setItem: vi.fn(),
      };
      let completeLookup!: (response: Response) => void;
      const transport = vi.fn().mockImplementation(async (path) =>
        path === "/api/v1/ui/bootstrap"
          ? new Response(
              JSON.stringify({
                execution_mode: "offline",
                profiles: [],
                capabilities: {},
              }),
            )
          : new Promise<Response>((resolve) => {
              completeLookup = resolve;
            }),
      );
      const client = new ApiClient(new CommandJournal(storage), transport);
      await client.connect("synthetic");
      render(<RecoveryPage client={client} />);
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "查询原受理记录" }));
      });
      if (change === "read-failure") readFailed = true;
      else bytes = "{}";
      await act(async () => {
        completeLookup(
          new Response(
            JSON.stringify({
              receipt_state: "recorded",
              command_id: original.command_id,
              operation: original.operation,
              resource_refs: [{ kind: "planning", id: "planning-one" }],
            }),
          ),
        );
      });
      expect(screen.getByRole("alert")).toHaveTextContent("恢复受限");
      expect(
        screen.getByRole("heading", { name: "本次查询已返回的服务端证据" }),
      ).toBeVisible();
      expect(
        screen.getByText("已找到原受理记录；继续核对对应业务状态"),
      ).toBeVisible();
      expect(
        screen.getByText(/服务端回执已返回，但本地日志未更新/, {
          selector: "p",
        }),
      ).toBeVisible();
      expect(
        screen.getByRole("link", { name: "打开原受理任务" }),
      ).toHaveAttribute("href", "#/tasks/planning/planning-one");
      expect(
        screen.queryByRole("button", { name: "查询原受理记录" }),
      ).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "刷新记录" }));
      expect(
        screen.getByRole("link", { name: "打开原受理任务" }),
      ).toBeVisible();
      expect(screen.getByRole("alert")).toHaveTextContent("恢复受限");
      expect(storage.setItem).not.toHaveBeenCalled();
      expect(transport.mock.calls.map(([path]) => path)).toEqual([
        "/api/v1/ui/bootstrap",
        "/api/v1/command-receipts/lookup",
      ]);
    },
  );
});
