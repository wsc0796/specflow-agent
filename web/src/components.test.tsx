import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ActionButton, ErrorNotice, Field } from "./components";
import { ApiError } from "./api/client";

describe("truthful action presentation", () => {
  it("labels a compound input+datalist without appending help text", () => {
    render(
      <Field label="固定 Git commit" hint="选择固定版本">
        <input list="commit-options" />
        <datalist id="commit-options">
          <option value="fixed" />
        </datalist>
      </Field>,
    );
    expect(
      screen.getByLabelText("固定 Git commit", { exact: true }),
    ).toHaveAccessibleName("固定 Git commit");
  });
  it("keeps help text in the accessible description rather than changing the field name", () => {
    render(
      <Field label="服务器上的仓库路径" hint="由后端校验允许范围">
        <input name="path" />
      </Field>,
    );
    const input = screen.getByLabelText("服务器上的仓库路径", { exact: true });
    expect(input).toHaveAccessibleName("服务器上的仓库路径");
    expect(input).toHaveAccessibleDescription("由后端校验允许范围");
  });
  it("a missing server permission never enables a mutation", () => {
    render(
      <ActionButton resource={{}} operation="write.execute">
        执行
      </ActionButton>,
    );
    expect(screen.getByRole("button", { name: "执行" })).toBeDisabled();
    expect(screen.getByText("服务端尚未提供当前操作许可")).toBeInTheDocument();
  });
  it("shows the server disabled reason independently from other status", () => {
    render(
      <ActionButton
        resource={{
          allowed_actions: {
            "planning.resume": { enabled: false, reason: "原调用 UNKNOWN" },
          },
        }}
        operation="planning.resume"
      >
        恢复
      </ActionButton>,
    );
    expect(screen.getByText("原调用 UNKNOWN")).toBeInTheDocument();
    expect(screen.getByRole("button")).toBeDisabled();
  });
  it("version conflicts preserve a clear refresh-and-compare instruction", () => {
    render(
      <ErrorNotice
        error={new ApiError(409, "INPUT_VERSION_CONFLICT", "输入变化", "req-1")}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("保留当前草稿");
    expect(screen.getByText("req-1")).toBeInTheDocument();
  });
});
