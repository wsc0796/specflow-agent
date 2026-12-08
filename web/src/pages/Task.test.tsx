import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "../api/client";
import { type Entity } from "../api/types";
import { ControlPane, TaskPage } from "./Task";

const original: Entity = {
  planning_id: "planning-one",
  input_id: "input-one",
  control_version: 1,
  request: "查看组和编辑组",
  task_activities: {
    version: "task-activities.v1",
    activities: ["investigate"],
  },
  allowed_actions: { "planning.revisions": { enabled: true, reason: null } },
};

describe("revision draft identity", () => {
  it("preserves draft and original CAS after polling and conflict until explicit comparison", async () => {
    const client = new ApiClient();
    const command = vi
      .spyOn(client, "command")
      .mockRejectedValue(
        new ApiError(409, "INPUT_VERSION_CONFLICT", "版本已变化"),
      );
    const props = {
      client,
      kind: "planning" as const,
      base: "/planning-requests/planning-one",
      refresh: vi.fn(),
    };
    const view = render(<ControlPane {...props} task={original} />);
    const draft = screen.getByLabelText("修订后的完整需求");
    fireEvent.change(draft, { target: { value: "仅查看组，保留已有权限" } });
    fireEvent.change(screen.getByLabelText("变化原因"), {
      target: { value: "已取消编辑配置" },
    });
    fireEvent.click(
      screen.getByLabelText("我已确认上述活动符合本次完整需求，并冻结到新输入"),
    );
    const current = {
      ...original,
      input_id: "input-two",
      control_version: 2,
      task_activities: {
        version: "task-activities.v1",
        activities: ["plan_configuration_change"],
      },
    };
    view.rerender(<ControlPane {...props} task={current} />);
    expect(screen.getByLabelText("调查现状")).toBeChecked();
    expect(screen.getByLabelText("制定配置变更方案")).not.toBeChecked();
    await act(async () => {
      fireEvent.submit(draft.closest("form")!);
    });
    expect(command).toHaveBeenCalledTimes(1);
    expect(command.mock.calls[0][3]).toMatchObject({
      expected_input_id: "input-one",
      expected_control_version: 1,
      request: "仅查看组，保留已有权限",
      task_activities: {
        version: "task-activities.v1",
        activities: ["investigate"],
      },
    });
    expect(draft).toHaveValue("仅查看组，保留已有权限");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "INPUT_VERSION_CONFLICT",
    );
    await act(async () => {
      fireEvent.submit(draft.closest("form")!);
    });
    expect(command.mock.calls[1][3]).toMatchObject({
      expected_input_id: "input-one",
      expected_control_version: 1,
    });
    fireEvent.click(
      screen.getByRole("button", {
        name: "已核对差异，将当前版本用于下一次明确提交",
      }),
    );
    expect(
      screen.getByLabelText("我已确认上述活动符合本次完整需求，并冻结到新输入"),
    ).not.toBeChecked();
    fireEvent.click(
      screen.getByLabelText("我已确认上述活动符合本次完整需求，并冻结到新输入"),
    );
    await act(async () => {
      fireEvent.submit(draft.closest("form")!);
    });
    expect(command.mock.calls[2][3]).toMatchObject({
      expected_input_id: "input-two",
      expected_control_version: 2,
      request: "仅查看组，保留已有权限",
    });
  });
});

describe("workbench feature boundaries", () => {
  it("shows missing legacy activities without inventing confirmation", async () => {
    const client = new ApiClient();
    vi.spyOn(client, "get").mockResolvedValue({
      ...original,
      task_activities: undefined,
    });
    render(
      <TaskPage
        client={client}
        kind="planning"
        id="planning-one"
        tab="control"
      />,
    );
    expect(await screen.findByText(/旧输入缺少有效活动确认/)).toBeVisible();
    expect(screen.getByLabelText("调查现状")).not.toBeChecked();
    expect(screen.getByRole("button", { name: "提交需求修订" })).toBeDisabled();
  });

  it("displays host-recorded frozen activities and confirmation source", async () => {
    const client = new ApiClient();
    vi.spyOn(client, "get").mockResolvedValue({
      ...original,
      task_activity_confirmation: {
        receipt_id: "activity-receipt",
        source: "control_api",
        actor_verified: false,
      },
    });
    render(
      <TaskPage
        client={client}
        kind="planning"
        id="planning-one"
        tab="control"
      />,
    );
    expect(await screen.findByText("本次冻结活动：调查现状")).toBeVisible();
    fireEvent.click(screen.getByText("查看活动确认来源与回执"));
    expect(screen.getByText(/"receipt_id": "activity-receipt"/)).toBeVisible();
  });
  it("hides writing and blocks its direct hash tab without fetching write endpoints", async () => {
    const client = new ApiClient();
    const read = vi.spyOn(client, "get").mockResolvedValue(original);
    render(
      <TaskPage
        client={client}
        kind="planning"
        id="planning-one"
        tab="write"
        features={{ write_execution: false, automatic_experience: false }}
      />,
    );
    expect(
      await screen.findByText(/当前工作台未启用此功能/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "条件写入" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "记忆与摘要" }),
    ).not.toBeInTheDocument();
    expect(
      read.mock.calls.every(([path]) => !path.includes("change-proposals")),
    ).toBe(true);
  });
});
