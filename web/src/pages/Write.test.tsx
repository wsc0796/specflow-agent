import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { WritePane } from "./Write";

const base = "/planning-requests/plan-one";
const options = {
  review_id: "plan-one",
  origin_kind: "planning_plan",
  origin_id: "plan-version-one",
  input_revision_id: "input-one",
  version: 4,
  candidate_ref: "candidate-one",
  ready_work_items: [{ id: "document-update", title: "更新配置说明" }],
  sources: [
    {
      source_id: "source-one",
      path: "docs/guide.md",
      role: "documentation",
      body_hash: "a".repeat(64),
    },
  ],
  validation_profile_ids: ["documents"],
  proposal_ids: ["proposal-one"],
  allowed_actions: { "write.propose": { enabled: true, reason: null } },
};
const proposal = {
  proposal_id: "proposal-one",
  proposal_hash: "b".repeat(64),
  version: 4,
  edits: [],
  approvals: [],
  status: "approved",
  allowed_actions: { "write.approval": { enabled: true, reason: null } },
};

describe("precise write form contract", () => {
  it("revocation sends no validation or expiry authorization", async () => {
    const user = userEvent.setup();
    const client = new ApiClient();
    vi.spyOn(client, "get").mockImplementation(
      async (path) =>
        (path === `${base}/change-proposals` ? options : proposal) as never,
    );
    const command = vi
      .spyOn(client, "command")
      .mockResolvedValue({ status: "revoked" });
    render(
      <WritePane
        client={client}
        task={{ planning_id: "plan-one", project_id: "project-one" }}
        kind="planning"
        base={base}
        refreshTask={vi.fn()}
      />,
    );
    await screen.findByLabelText("选择变更提议");
    await user.selectOptions(
      screen.getByLabelText("选择变更提议"),
      "proposal-one",
    );
    await user.selectOptions(
      await screen.findByLabelText("人工决定"),
      "revoke",
    );
    await user.type(
      screen.getByLabelText("决定理由"),
      "撤销后续授权，保留已有文件事实",
    );
    await user.click(
      screen.getByRole("button", { name: "记录精确批准或撤销" }),
    );
    await waitFor(() => expect(command).toHaveBeenCalledTimes(1));
    expect(command.mock.calls[0][3]).toEqual({
      expected_version: 4,
      operation: "revoke",
      proposal_hash: "b".repeat(64),
      reason: "撤销后续授权，保留已有文件事实",
      actor_label: "本地审阅者",
    });
  });
  it("approval binds UTC expiry and explicit validation authorization", async () => {
    const user = userEvent.setup();
    const client = new ApiClient();
    vi.spyOn(client, "get").mockImplementation(
      async (path) =>
        (path === `${base}/change-proposals` ? options : proposal) as never,
    );
    const command = vi
      .spyOn(client, "command")
      .mockResolvedValue({ status: "approved" });
    render(
      <WritePane
        client={client}
        task={{ planning_id: "plan-one" }}
        kind="planning"
        base={base}
        refreshTask={vi.fn()}
      />,
    );
    await user.selectOptions(
      await screen.findByLabelText("选择变更提议"),
      "proposal-one",
    );
    await user.type(
      await screen.findByLabelText("决定理由"),
      "确认当前diff与固定验证配置",
    );
    await user.click(
      screen.getByLabelText("明确允许登记的验证过程（批准时必须勾选）"),
    );
    await user.click(
      screen.getByRole("button", { name: "记录精确批准或撤销" }),
    );
    await waitFor(() => expect(command).toHaveBeenCalledTimes(1));
    expect(command.mock.calls[0][3]).toMatchObject({
      operation: "approve",
      execute_validation: true,
      expires_at: expect.stringMatching(/^\d{4}-\d{2}-\d{2}T.*Z$/),
    });
    expect(command.mock.calls[0][3]).not.toHaveProperty("valid_for_seconds");
  });
});
