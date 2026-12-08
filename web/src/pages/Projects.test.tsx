import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import type { Bootstrap } from "../api/types";
import { NewTaskPage } from "./Projects";

const bootstrap: Bootstrap = {
  execution_mode: "controlled_offline",
  profiles: [
    { id: "offline", name: "离线配置", kind: "planning", enabled: true },
  ],
  capabilities: {},
};

async function setup() {
  const client = new ApiClient();
  vi.spyOn(client, "get").mockImplementation(async (path) => {
    if (path === "/projects")
      return { items: [{ id: "project-one", name: "项目一" }] } as never;
    return {
      creation_defaults: {
        planning: {
          task_activities: {
            version: "task-activities.v1",
            activities: ["plan_configuration_change"],
          },
        },
      },
    } as never;
  });
  const command = vi.spyOn(client, "command").mockResolvedValue({});
  await act(async () => {
    render(
      <NewTaskPage
        client={client}
        bootstrap={bootstrap}
        projectId="project-one"
      />,
    );
  });
  fireEvent.change(screen.getByLabelText("本次需求"), {
    target: { value: "仅调查，权限上限不代表本次目标" },
  });
  fireEvent.change(screen.getByLabelText("固定 Git commit"), {
    target: { value: "a".repeat(40) },
  });
  fireEvent.change(screen.getByLabelText("执行配置"), {
    target: { value: "offline" },
  });
  return {
    command,
    form: screen
      .getByRole("button", { name: "创建并进入调查" })
      .closest("form")!,
  };
}

describe("explicit activities at task creation", () => {
  it("ignores profile defaults, requires human selection and sends investigation only", async () => {
    const { command, form } = await setup();
    expect(screen.getByLabelText("调查现状")).not.toBeChecked();
    expect(screen.getByLabelText("制定配置变更方案")).not.toBeChecked();
    expect(
      screen.getByRole("button", { name: "创建并进入调查" }),
    ).toBeDisabled();
    await act(async () => {
      fireEvent.submit(form);
    });
    expect(command).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText("调查现状"));
    expect(
      screen.getByRole("button", { name: "创建并进入调查" }),
    ).toBeDisabled();
    fireEvent.click(
      screen.getByLabelText("我已确认上述活动符合本次完整需求，并冻结到新输入"),
    );
    await act(async () => {
      fireEvent.submit(form);
    });
    expect(command.mock.calls[0][3]).toMatchObject({
      task_activities: {
        version: "task-activities.v1",
        activities: ["investigate"],
      },
    });
    expect(command.mock.calls[0][3]).not.toHaveProperty(
      "task_activity_confirmation",
    );
  });

  it("requires renewed confirmation after changing a selection and supports compound activities", async () => {
    const { command, form } = await setup();
    fireEvent.click(screen.getByLabelText("制定配置变更方案"));
    fireEvent.click(
      screen.getByLabelText("我已确认上述活动符合本次完整需求，并冻结到新输入"),
    );
    fireEvent.click(screen.getByLabelText("调查现状"));
    expect(
      screen.getByLabelText("我已确认上述活动符合本次完整需求，并冻结到新输入"),
    ).not.toBeChecked();
    await act(async () => {
      fireEvent.submit(form);
    });
    expect(command).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByLabelText("我已确认上述活动符合本次完整需求，并冻结到新输入"),
    );
    await act(async () => {
      fireEvent.submit(form);
    });
    expect(command.mock.calls[0][3]).toMatchObject({
      task_activities: {
        version: "task-activities.v1",
        activities: ["investigate", "plan_configuration_change"],
      },
    });
  });
});
