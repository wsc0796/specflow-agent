import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "./api/client";
import { usePage, useResource } from "./hooks";

describe("resource response isolation", () => {
  it("a late response from the old resource cannot overwrite the new input", async () => {
    let resolveOld!: (value: unknown) => void;
    let resolveNew!: (value: unknown) => void;
    const client = new ApiClient();
    vi.spyOn(client, "get")
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveOld = resolve;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveNew = resolve;
          }),
      );
    const { result, rerender } = renderHook(
      ({ path }) => useResource<{ input_id: string }>(client, path),
      { initialProps: { path: "/planning-requests/old" } },
    );
    rerender({ path: "/planning-requests/new" });
    await act(async () => {
      resolveNew({ input_id: "new" });
    });
    await waitFor(() => expect(result.current.data?.input_id).toBe("new"));
    await act(async () => {
      resolveOld({ input_id: "old" });
    });
    expect(result.current.data?.input_id).toBe("new");
  });
});

describe("server list pagination", () => {
  it("uses the server cursor and clears it when the selected project changes", async () => {
    const client = new ApiClient();
    const get = vi.spyOn(client, "get").mockImplementation(async (path) => {
      if (path === "/tasks?project=a")
        return { items: [{ id: "first" }], next_cursor: "a next" } as never;
      if (path === "/tasks?project=a&cursor=a%20next")
        return { items: [{ id: "second" }], next_cursor: null } as never;
      if (path === "/tasks?project=b")
        return {
          items: [{ id: "different-project" }],
          next_cursor: null,
        } as never;
      throw new Error("Unexpected page path " + path);
    });
    const { result, rerender } = renderHook(
      ({ path }) => usePage(client, path),
      { initialProps: { path: "/tasks?project=a" } },
    );
    await waitFor(() => expect(result.current.hasNext).toBe(true));
    act(() => result.current.next());
    await waitFor(() => expect(result.current.page).toBe(2));
    await waitFor(() =>
      expect(result.current.data).toEqual({
        items: [{ id: "second" }],
        next_cursor: null,
      }),
    );
    rerender({ path: "/tasks?project=b" });
    await waitFor(() =>
      expect(result.current.data).toEqual({
        items: [{ id: "different-project" }],
        next_cursor: null,
      }),
    );
    expect(result.current.page).toBe(1);
    expect(result.current.hasPrevious).toBe(false);
    expect(get).not.toHaveBeenCalledWith(
      expect.stringContaining("project=b&cursor"),
      expect.anything(),
    );
  });
});
