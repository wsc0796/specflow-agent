import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "../api/client";
import { KnowledgePage } from "./Knowledge";
import type { Entity } from "../api/types";
afterEach(() => vi.useRealTimers());

describe("human review binds the version actually reviewed", () => {
  it("keeps the original source fingerprint when polling invalidates a review draft", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const client = new ApiClient();
    let sourceFingerprint = "a".repeat(64);
    const entry = {
      id: "knowledge-one",
      revision: 1,
      text: "只在本次明确条件下复用",
      candidate_hash: "b".repeat(64),
      applicability: "当前需求明确需要查看组",
      applicability_guard: {
        version: "activity-guard.v1",
        scope: "required",
        required_activities: ["investigate"],
        remaining_conditions: [],
      },
      source_refs: [],
      allowed_actions: { "knowledge.review": { enabled: true, reason: null } },
    };
    vi.spyOn(client, "get").mockImplementation(async (path) => {
      if (path === "/projects/project-one/knowledge/knowledge-one")
        return { ...entry, source_fingerprint: sourceFingerprint } as never;
      if (path === "/projects/project-one/knowledge")
        return { items: [entry] } as never;
      return { items: [] } as never;
    });
    const command = vi
      .spyOn(client, "command")
      .mockRejectedValue(
        new ApiError(409, "KNOWLEDGE_REVISION_CONFLICT", "来源已变化"),
      );
    await act(async () => {
      render(
        <KnowledgePage
          client={client}
          projectId="project-one"
          entryId="knowledge-one"
          context={{ input_id: "input-one", control_version: 1 }}
        />,
      );
    });
    const reason = screen.getByLabelText("决定依据");
    fireEvent.change(reason, {
      target: { value: "仅批准我核对过的完整条件与原文版本" },
    });
    fireEvent.click(
      screen.getByLabelText("我已核对完整原文、自然语言适用条件与不适用情形"),
    );
    fireEvent.click(
      screen.getByLabelText("我已确认结构化条件与原文对应，且未省略剩余前提"),
    );
    sourceFingerprint = "c".repeat(64);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
    });
    expect(
      screen.getByText("候选正文或来源版本已变化；审阅草稿仍绑定原精确版本。"),
    ).toBeVisible();
    await act(async () => {
      fireEvent.submit(reason.closest("form")!);
    });
    expect(command).toHaveBeenCalledTimes(1);
    expect(command.mock.calls[0][3]).toMatchObject({
      expected_revision: 1,
      candidate_hash: "b".repeat(64),
      source_fingerprint: "a".repeat(64),
    });
    expect(screen.getByLabelText("决定依据")).toHaveValue(
      "仅批准我核对过的完整条件与原文版本",
    );
  });
});

const currentTask: Entity = {
  planning_id: "planning-one",
  input_id: "input-one",
  control_version: 1,
  input_hash: "input-hash-one",
  project_id: "project-one",
};
const candidate: Entity = {
  id: "knowledge-one",
  revision: 1,
  text: "先核对现状再制定方案",
  applicability:
    "仅在用户明确要求制定方案且已取得变更窗口时适用；不要代替执行授权。",
  candidate_hash: "candidate-hash-one",
  source_fingerprint: "source-one",
  source_refs: [],
  applicability_guard: {
    version: "activity-guard.v1",
    scope: "required",
    required_activities: ["plan_configuration_change"],
    remaining_conditions: ["已取得变更窗口"],
  },
  allowed_actions: {
    "knowledge.review": { enabled: true, reason: null },
    "knowledge.revise": { enabled: true, reason: null },
  },
};
function binding(overrides: Partial<Entity> = {}): Entity {
  return {
    items: [],
    input_id: "input-one",
    input_hash: "input-hash-one",
    control_version: 1,
    entry_revision: 1,
    candidate_hash: "candidate-hash-one",
    review_receipt_id: "approval-one",
    applicability_assessment: {
      status: "unknown",
      gaps: ["仍需核实已取得变更窗口"],
      supplement_eligible: true,
    },
    allowed_actions: {
      "knowledge.applicability.confirm": { enabled: true, reason: null },
      "knowledge.applicability.withdraw": {
        enabled: false,
        reason: "尚无本次补充确认",
      },
    },
    ...overrides,
  };
}
async function knowledgeFixture(
  entry: Entity = candidate,
  snapshot: () => Entity = () => binding(),
) {
  const client = new ApiClient();
  vi.spyOn(client, "get").mockImplementation(async (path) => {
    if (path.endsWith("/applicability-confirmations"))
      return snapshot() as never;
    if (path === "/projects/project-one/knowledge/knowledge-one")
      return entry as never;
    if (path === "/projects/project-one/knowledge")
      return { items: [entry] } as never;
    return { items: [] } as never;
  });
  const command = vi.spyOn(client, "command").mockResolvedValue({});
  await act(async () => {
    render(
      <KnowledgePage
        client={client}
        projectId="project-one"
        entryId="knowledge-one"
        context={currentTask}
      />,
    );
  });
  return { client, command };
}

describe("candidate applicability review", () => {
  it("requires separate original-text, guard and universal confirmations before approval", async () => {
    const { command } = await knowledgeFixture({
      ...candidate,
      applicability_guard: {
        version: "activity-guard.v1",
        scope: "universal",
        required_activities: [],
        remaining_conditions: ["已取得变更窗口"],
      },
    });
    expect(
      screen.getByText(/仅在用户明确要求制定方案且已取得变更窗口时适用/, {
        selector: "p",
      }),
    ).toBeVisible();
    fireEvent.click(screen.getByText("完整结构化适用条件（含全部剩余前提）"));
    expect(
      within(
        screen
          .getByText("完整结构化适用条件（含全部剩余前提）")
          .closest("details")!,
      ).getByText(/"remaining_conditions"/),
    ).toBeVisible();
    const reason = screen.getByLabelText("决定依据");
    fireEvent.change(reason, { target: { value: "逐项核对全文与条件" } });
    fireEvent.click(
      screen.getByLabelText("我已核对完整原文、自然语言适用条件与不适用情形"),
    );
    fireEvent.click(
      screen.getByLabelText("我已确认结构化条件与原文对应，且未省略剩余前提"),
    );
    await act(async () => {
      fireEvent.submit(reason.closest("form")!);
    });
    expect(command).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByLabelText("我明确确认此候选在活动维度通用，其他前提仍须满足"),
    );
    await act(async () => {
      fireEvent.submit(reason.closest("form")!);
    });
    expect(command.mock.calls[0][3]).toMatchObject({
      operation: "approve",
      expected_revision: 1,
      candidate_hash: "candidate-hash-one",
      confirmed_applicability_guard: true,
      confirmed_original_text: true,
      confirmed_universal: true,
    });
  });

  it("keeps legacy candidates readable and uses revision for new guard instead of rewriting their hash", async () => {
    const { command } = await knowledgeFixture({
      ...candidate,
      applicability_guard: undefined,
    });
    expect(screen.getByText(/旧候选缺少有效适用条件/)).toBeVisible();
    expect(
      screen.getByRole("button", { name: "记录人工审阅决定" }),
    ).toBeDisabled();
    const correction = screen.getByLabelText("需要纠正什么、为什么");
    fireEvent.change(correction, {
      target: {
        value: "新版本补充制定配置变更方案活动及完整剩余条件，重新审批",
      },
    });
    await act(async () => {
      fireEvent.submit(correction.closest("form")!);
    });
    expect(command.mock.calls[0][0]).toBe("knowledge.revise");
    expect(command.mock.calls[0][3]).toMatchObject({
      expected_revision: 1,
      candidate_hash: "candidate-hash-one",
      context_input_id: "input-one",
      correction_text: "新版本补充制定配置变更方案活动及完整剩余条件，重新审批",
    });
    expect(command.mock.calls[0][3]).not.toHaveProperty("applicability_guard");
  });
});

describe("task-bound remaining-condition confirmations", () => {
  it.each(["mismatch", "unknown"])(
    "shows server %s gaps and cannot locally override a blocked confirmation",
    async (status) => {
      const { command } = await knowledgeFixture(candidate, () =>
        binding({
          applicability_assessment: {
            status,
            gaps: ["本次缺少制定配置变更方案活动"],
          },
          allowed_actions: {
            "knowledge.applicability.confirm": {
              enabled: false,
              reason: "活动或条件门禁未通过",
            },
          },
        }),
      );
      expect(
        within(screen.getByLabelText("后端本次适用性判定")).getByText(
          "本次缺少制定配置变更方案活动",
        ),
      ).toBeVisible();
      expect(
        screen.getByRole("button", { name: "记录本次剩余条件确认" }),
      ).toBeDisabled();
      const reason = screen.getByLabelText("本次条件确认或撤回的理由");
      fireEvent.change(reason, { target: { value: "不能覆盖不匹配或缺条件" } });
      fireEvent.click(
        screen.getByLabelText("我已核实完整剩余条件在本次冻结输入中成立"),
      );
      await act(async () => {
        fireEvent.submit(reason.closest("form")!);
      });
      expect(command).not.toHaveBeenCalled();
    },
  );

  it("retains the original input/candidate/approval binding after polling and only rebases explicitly", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let snapshot = binding();
    const { command } = await knowledgeFixture(candidate, () => snapshot);
    command.mockRejectedValue(
      new ApiError(409, "INPUT_REVISION_CONFLICT", "本次输入已变化"),
    );
    const reason = screen.getByLabelText("本次条件确认或撤回的理由");
    fireEvent.change(reason, { target: { value: "核对本次变更窗口" } });
    fireEvent.click(
      screen.getByLabelText("我已核实完整剩余条件在本次冻结输入中成立"),
    );
    snapshot = binding({
      input_id: "input-two",
      input_hash: "input-hash-two",
      control_version: 2,
      entry_revision: 2,
      candidate_hash: "candidate-hash-two",
      review_receipt_id: "approval-two",
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
    });
    expect(
      screen.getByText(
        "本次输入、候选或审批已变化；补充确认草稿仍绑定原版本。",
      ),
    ).toBeVisible();
    await act(async () => {
      fireEvent.submit(reason.closest("form")!);
    });
    expect(command.mock.calls[0]).toMatchObject([
      "knowledge.applicability.confirm",
      {
        parent_id: "knowledge-one",
        project_id: "project-one",
        planning_id: "planning-one",
      },
      "/planning-requests/planning-one/knowledge/knowledge-one/applicability-confirmations",
      {
        expected_input_id: "input-one",
        expected_input_hash: "input-hash-one",
        expected_control_version: 1,
        expected_revision: 1,
        candidate_hash: "candidate-hash-one",
        review_receipt_id: "approval-one",
        operation: "confirm",
        reason: "核对本次变更窗口",
      },
    ]);
    expect(reason).toHaveValue("核对本次变更窗口");
    fireEvent.click(
      screen.getByRole("button", {
        name: "已核对输入、条件与审批，使用当前绑定重新确认",
      }),
    );
    expect(
      screen.getByLabelText("我已核实完整剩余条件在本次冻结输入中成立"),
    ).not.toBeChecked();
    fireEvent.click(
      screen.getByLabelText("我已核实完整剩余条件在本次冻结输入中成立"),
    );
    await act(async () => {
      fireEvent.submit(reason.closest("form")!);
    });
    expect(command.mock.calls[1][3]).toMatchObject({
      expected_input_id: "input-two",
      expected_input_hash: "input-hash-two",
      expected_control_version: 2,
      expected_revision: 2,
      candidate_hash: "candidate-hash-two",
      review_receipt_id: "approval-two",
    });
  });

  it("withdraws only the selected task/input approval and refreshes the server assessment", async () => {
    let snapshot = binding({
      applicability_assessment: {
        status: "match",
        gaps: [],
        supplement_receipt_id: "confirm-one",
      },
      allowed_actions: {
        "knowledge.applicability.withdraw": { enabled: true, reason: null },
      },
    });
    const { command } = await knowledgeFixture(candidate, () => snapshot);
    fireEvent.change(screen.getByLabelText("本次剩余条件操作"), {
      target: { value: "withdraw" },
    });
    const reason = screen.getByLabelText("本次条件确认或撤回的理由");
    fireEvent.change(reason, { target: { value: "本次变更窗口已取消" } });
    command.mockImplementation(async () => {
      snapshot = binding({
        applicability_assessment: {
          status: "unknown",
          gaps: ["本次补充确认已撤回"],
        },
      });
      return {} as never;
    });
    await act(async () => {
      fireEvent.submit(reason.closest("form")!);
    });
    expect(command.mock.calls[0][0]).toBe("knowledge.applicability.withdraw");
    expect(command.mock.calls[0][3]).toMatchObject({
      operation: "withdraw",
      expected_input_id: "input-one",
      expected_input_hash: "input-hash-one",
      candidate_hash: "candidate-hash-one",
      review_receipt_id: "approval-one",
      reason: "本次变更窗口已取消",
    });
    expect(
      within(screen.getByLabelText("后端本次适用性判定")).getByText(
        "本次补充确认已撤回",
      ),
    ).toBeVisible();
  });
});
