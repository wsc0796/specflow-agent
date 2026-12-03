import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "../api/client";
import { ImprovementsPage } from "./Improvements";
afterEach(() => vi.useRealTimers());

describe("activation draft CAS", () => {
  it("does not silently adopt a new active version while a human reason is being edited", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const client = new ApiClient();
    let activeVersion = "policy-one";
    vi.spyOn(client, "get").mockImplementation(async (path) => {
      if (path === "/improvement-proposals?project_id=project-one")
        return {
          items: [{ id: "proposal-one", title: "待激活的策略提案" }],
        } as never;
      if (path === "/improvement-proposals/proposal-one")
        return {
          id: "proposal-one",
          status: "approved",
          command_defaults: {
            "improvement.activate": {
              expected_active_version: activeVersion,
              proposal_hash: "a".repeat(64),
              approval_id: "approval-one",
            },
          },
          allowed_actions: {
            "improvement.activate": { enabled: true, reason: null },
          },
        } as never;
      return { items: [] } as never;
    });
    const command = vi
      .spyOn(client, "command")
      .mockRejectedValue(
        new ApiError(409, "ACTIVE_VERSION_CONFLICT", "激活指针已变化"),
      );
    await act(async () => {
      render(<ImprovementsPage client={client} projectId="project-one" />);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /待激活的策略提案/ }));
    });
    const activate = screen.getByRole("button", {
      name: "确认激活后续新输入版本",
    });
    const form = within(activate.closest("form")!);
    fireEvent.change(form.getByLabelText("理由"), {
      target: { value: "核对原回归及批准后，只授权此精确版本" },
    });
    activeVersion = "policy-two";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
    });
    expect(
      form.getByText("批准、回归或激活依据已变化；原草稿仍绑定原版本。"),
    ).toBeVisible();
    await act(async () => {
      fireEvent.submit(activate.closest("form")!);
    });
    expect(command).toHaveBeenCalledTimes(1);
    expect(command.mock.calls[0][3]).toMatchObject({
      expected_active_version: "policy-one",
    });
    expect(form.getByLabelText("理由")).toHaveValue(
      "核对原回归及批准后，只授权此精确版本",
    );
    fireEvent.click(
      form.getByRole("button", {
        name: "已核对最新回执，将当前绑定用于下一次操作",
      }),
    );
    await act(async () => {
      fireEvent.submit(activate.closest("form")!);
    });
    expect(command.mock.calls[1][3]).toMatchObject({
      expected_active_version: "policy-two",
    });
  });
});
