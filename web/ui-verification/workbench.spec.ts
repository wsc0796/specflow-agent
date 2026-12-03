import { test, expect } from "@playwright/test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
const artifacts =
  process.env.SPECFLOW_UI_ARTIFACTS ??
  path.join(os.tmpdir(), "specflow-ios-ui");
test("正式构建：离线创建、答复、审批、恢复、移动焦点与减少动效", async ({
  page,
  request,
}) => {
  expect(
    await (await request.get("http://127.0.0.1:5377/__mock/identity")).json(),
  ).toEqual({ mode: "isolated-offline", forwards: false });
  const writes: Array<{ url: string; body: any; key: string | undefined }> = [],
    assets: Array<{ url: string; status: number }> = [],
    errors: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST")
      writes.push({
        url: r.url(),
        body: r.postDataJSON(),
        key: r.headers()["idempotency-key"],
      });
  });
  page.on("response", (r) => {
    if (r.url().includes("/assets/"))
      assets.push({ url: r.url(), status: r.status() });
  });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/app/#/projects");
  await page
    .getByRole("textbox", { name: "API Key" })
    .fill("offline-preview-only");
  await page.getByRole("button", { name: "连接服务" }).click();
  await expect(
    page.getByText(
      "配置与权限边界验证 · 面向跨平台桌面和移动端的长名称测试项目",
    ),
  ).toBeVisible();
  const chip = page.locator(".selection-list button").last().locator(".status");
  const chipBox = await chip.boundingBox();
  expect(chipBox!.height).toBeLessThan(38);
  await page.screenshot({
    path: path.join(artifacts, "integrated-projects-desktop.png"),
    animations: "disabled",
  });
  await page.getByRole("link", { name: "创建任务", exact: true }).click();
  await page.getByLabel("项目", { exact: true }).selectOption("project-demo");
  await page
    .getByLabel("本次需求", { exact: true })
    .fill("只更新配置说明，保留现有权限");
  await page.getByLabel("固定 Git commit").fill("a".repeat(40));
  await page.getByLabel("调查现状", { exact: true }).check();
  await page.getByLabel(/我已确认上述活动/).check();
  await page.getByLabel("执行配置").selectOption("offline-planning");
  await page.getByRole("button", { name: "创建并进入调查" }).click();
  await expect(page).toHaveURL(/plan-created/);
  await expect(page.locator(".event")).toHaveCount(8);
  expect(
    await page
      .locator("button:visible")
      .evaluateAll((elements) =>
        elements
          .filter((el) => el.getBoundingClientRect().height < 44)
          .map((el) => el.textContent),
      ),
  ).toEqual([]);
  await page.getByRole("link", { name: "必要答复", exact: true }).click();
  await page
    .getByLabel("本次是否只修改配置说明，保留现有访问权限？")
    .fill("是，仅更新说明，不改变权限。");
  await page.getByRole("button", { name: "提交已填写的答复" }).click();
  await expect(
    page.getByText("已收到服务端响应，请以当前状态与回执为准。"),
  ).toBeVisible();
  await page.getByRole("link", { name: "条件写入", exact: true }).click();
  await page.getByLabel("选择变更提议").selectOption("proposal-demo");
  await page.getByLabel("决定理由").fill("核对当前精确差异与固定验证配置");
  await page.getByLabel("决定理由").focus();
  await page.waitForResponse((r) =>
    r.url().endsWith("/change-proposals/proposal-demo"),
  );
  await expect(page.getByLabel("决定理由")).toBeFocused();
  await expect(page.getByLabel("决定理由")).toHaveValue(
    "核对当前精确差异与固定验证配置",
  );
  const trigger = page.getByRole("button", { name: "审阅本次批准依据" }),
    dialog = page.getByRole("dialog", { name: "精确审批依据" });
  await trigger.click();
  await expect
    .poll(() => dialog.evaluate((el) => getComputedStyle(el).opacity))
    .toBe("1");
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press("Tab");
    expect(
      await dialog.evaluate((el) => el.contains(document.activeElement)),
    ).toBeTruthy();
  }
  await page.screenshot({
    path: path.join(artifacts, "integrated-approval-desktop.png"),
    animations: "disabled",
  });
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
  expect(writes).toHaveLength(2);
  await page.getByLabel("明确允许登记的验证过程（批准时必须勾选）").check();
  await page.getByRole("button", { name: "记录精确批准或撤销" }).click();
  await expect(
    page.getByText("已收到服务端响应，请以当前状态与回执为准。"),
  ).toBeVisible();
  expect(writes).toHaveLength(3);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole("button", { name: "调整外观" }).click();
  await page.getByRole("button", { name: "深色", exact: true }).click();
  await page.keyboard.press("Escape");
  await trigger.click();
  await expect
    .poll(() => dialog.evaluate((el) => getComputedStyle(el).opacity))
    .toBe("1");
  await page.screenshot({
    path: path.join(artifacts, "integrated-approval-mobile-dark.png"),
    animations: "disabled",
  });
  await dialog.evaluate((el) => (el.scrollTop = el.scrollHeight));
  await expect(
    dialog.getByRole("button", { name: "完成核对" }),
  ).toBeInViewport();
  await page.screenshot({
    path: path.join(artifacts, "integrated-approval-mobile-bottom.png"),
    animations: "disabled",
  });
  await page.keyboard.press("Escape");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await trigger.click();
  const reduced = await dialog.evaluate((el) => ({
    transition: getComputedStyle(el).transitionDuration,
    animation: getComputedStyle(el).animationName,
  }));
  expect(reduced.transition).toMatch(/^0s(?:, 0s)*$/);
  expect(reduced.animation).toBe("none");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "打开主导航" }).click();
  await page
    .getByRole("dialog", { name: "移动主导航" })
    .getByRole("link", { name: "受理与恢复" })
    .click();
  await page
    .locator("article")
    .filter({ hasText: "planning.create" })
    .getByRole("button", { name: "查询原受理记录" })
    .click();
  await expect(
    page.getByText("已找到原受理记录；继续核对对应业务状态"),
  ).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: path.join(artifacts, "integrated-recovery-mobile-dark.png"),
    fullPage: true,
    animations: "disabled",
  });
  const create = writes.filter((r) => r.url.endsWith("/planning-requests")),
    answers = writes.filter((r) => r.url.endsWith("/answers")),
    approval = writes.filter((r) => r.url.endsWith("/approvals")),
    lookup = writes.filter((r) => r.url.endsWith("/command-receipts/lookup"));
  expect(create).toHaveLength(1);
  expect(answers).toHaveLength(1);
  expect(approval).toHaveLength(1);
  expect(lookup).toHaveLength(1);
  expect(lookup[0].body.idempotency_key).toBe(create[0].key);
  expect(lookup[0].body.operation).toBe("planning.create");
  expect(approval[0].body).toMatchObject({
    expected_version: 3,
    operation: "approve",
    proposal_hash: "b".repeat(64),
    execute_validation: true,
  });
  expect(
    assets.some((a) => a.url.endsWith(".js") && a.status === 200),
  ).toBeTruthy();
  expect(
    assets.some((a) => a.url.endsWith(".css") && a.status === 200),
  ).toBeTruthy();
  expect(errors).toEqual([]);
  expect(
    writes.every((r) => r.url.startsWith("http://127.0.0.1:5377/")),
  ).toBeTruthy();
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    )
    .toBeTruthy();
  fs.writeFileSync(
    path.join(artifacts, "interaction-evidence.json"),
    JSON.stringify(
      {
        writes,
        assets,
        errors,
        reduced,
        chipBox,
        counts: {
          create: create.length,
          answers: answers.length,
          approval: approval.length,
          lookup: lookup.length,
        },
        pollingDraftRetained: true,
        focusTrapTabs: 8,
      },
      null,
      2,
    ),
  );
});

test("正式构建：知识完整条件、影响候选编辑与改进四阶段窄屏阅读", async ({
  page,
  request,
}) => {
  expect(
    await (await request.get("http://127.0.0.1:5377/__mock/identity")).json(),
  ).toEqual({ mode: "isolated-offline", forwards: false });
  const writes: string[] = [],
    errors: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") writes.push(r.url());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  for (const width of [1440, 375]) {
    await page.setViewportSize({ width, height: 1000 });
    for (const [name, route] of [
      ["knowledge", "/knowledge?project_id=project-demo&entry_id=memory-demo"],
      ["impact", "/tasks/impact/impact-demo/plan"],
      ["improvements", "/improvements?project_id=project-demo"],
    ]) {
      await page.goto("/app/#" + route);
      await page.reload();
      await page
        .getByRole("textbox", { name: "API Key" })
        .fill("offline-preview-only");
      await page.getByRole("button", { name: "连接服务" }).click();
      if (name === "knowledge") {
        await expect(page.getByLabel("审阅决定")).toBeVisible();
        await page
          .getByText("完整结构化适用条件（含全部剩余前提）", { exact: true })
          .click();
        await expect(
          page
            .locator("details[open]")
            .getByText(/核对当前输入的授权文档与原权限/),
        ).toBeVisible();
      }
      if (name === "impact") {
        await page.getByLabel("对此候选的明确决定").selectOption("edit");
        await expect(page.getByLabel("目标相对路径")).toBeVisible();
        await page
          .getByLabel("目标相对路径")
          .fill(
            "src/configuration/a-very-long-path-used-to-confirm-that-edit-fields-stay-readable.ts",
          );
        await page
          .getByLabel("修订首条行为检查")
          .fill("保留原访问权限，不自动采用未核实的建议。");
      }
      if (name === "improvements") {
        await page.getByRole("button", { name: /明确文档批准边界/ }).click();
        await expect(
          page.getByRole("heading", { name: "运行固定独立回归" }),
        ).toBeVisible();
        await expect(
          page.getByRole("heading", { name: "回滚到明确的历史版本" }),
        ).toBeVisible();
      }
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({
        path: path.join(artifacts, `integrated-${name}-detail-${width}.png`),
        fullPage: true,
        animations: "disabled",
      });
      await expect
        .poll(() =>
          page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        )
        .toBeTruthy();
    }
  }
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
  fs.writeFileSync(
    path.join(artifacts, "readonly-detail-evidence.json"),
    JSON.stringify(
      {
        widths: [1440, 375],
        pages: ["knowledge", "impact", "improvements"],
        writes,
        errors,
      },
      null,
      2,
    ),
  );
});
