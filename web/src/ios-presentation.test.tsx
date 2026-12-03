import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReviewDialog, Status } from "./components";
import App from "./App";
describe("iOS presentation preserves state meaning", () => {
  it("never styles unknown, pending or unconfirmed as success", () => {
    render(
      <>
        <Status value="UNKNOWN" />
        <Status value="pending" />
        <Status value="unconfirmed" />
        <Status value="recorded" />
      </>,
    );
    for (const value of ["UNKNOWN", "pending", "unconfirmed"]) {
      expect(screen.getByText(value)).toHaveClass("attention");
      expect(screen.getByText(value)).not.toHaveClass("positive");
    }
    expect(screen.getByText("recorded")).toHaveClass("positive");
  });
  it("keeps an opened review snapshot when server props change", () => {
    Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
      configurable: true,
      value: function (this: HTMLDialogElement) {
        this.setAttribute("open", "");
      },
    });
    Object.defineProperty(HTMLDialogElement.prototype, "close", {
      configurable: true,
      value: function (this: HTMLDialogElement) {
        this.removeAttribute("open");
      },
    });
    const view = render(
      <ReviewDialog title="审批依据" trigger="打开依据">
        <p>原对象 v1</p>
      </ReviewDialog>,
    );
    fireEvent.click(screen.getByRole("button", { name: "打开依据" }));
    view.rerender(
      <ReviewDialog title="审批依据" trigger="打开依据">
        <p>新对象 v2</p>
      </ReviewDialog>,
    );
    expect(screen.getByRole("dialog")).toHaveTextContent("原对象 v1");
    expect(screen.queryByText("新对象 v2")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "完成核对" }));
    fireEvent.click(screen.getByRole("button", { name: "打开依据" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("新对象 v2");
  });
  it("renders connection when appearance storage is unavailable", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    render(<App />);
    expect(
      screen.getByRole("heading", { name: "连接本地工作台" }),
    ).toBeVisible();
    expect(document.documentElement.dataset.appearance).toBe("system");
  });
});
