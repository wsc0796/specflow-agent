import {
  test,
  expect,
  type Page,
  type APIRequestContext,
} from "@playwright/test";
import { readFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

const api = "http://127.0.0.1:8000/api/v1";
const key = "specflow-controlled-local";
const repository =
  "C:/Users/50469/Documents/Codex/2026-11-11/astra-xhigh-sol-high-xhigh-16/work/controlled-ui/repository";
const commit = "27168490e2f7644713d26937469d254a632681b2";
const headers = { "X-API-Key": key };
let projectId = "";
let planningId = "";
let writePlanningId = "";
let writeProposalId = "";

async function login(page: Page) {
  await page.goto("/app/");
  await page.getByLabel("API Key", { exact: true }).fill(key);
  await page.getByRole("button", { name: "连接服务", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "项目与任务", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("离线受控", { exact: true })).toBeVisible();
}
async function read(request: APIRequestContext, path: string) {
  const response = await request.get(api + path, { headers });
  expect(response.ok(), `GET ${path}: ${response.status()}`).toBeTruthy();
  const value = await response.json();
  if (
    [
      "/projects",
      "/planning-requests",
      "/contract-reviews",
      "/contract-impact-discoveries",
    ].includes(path.split("?")[0]) &&
    Array.isArray(value.items)
  ) {
    let cursor = value.next_cursor;
    const rows = [...value.items];
    while (cursor != null) {
      const next = new URL(api + path);
      next.searchParams.set("cursor", String(cursor));
      const pageResponse = await request.get(next.toString(), { headers });
      expect(pageResponse.ok()).toBe(true);
      const page = await pageResponse.json();
      rows.push(...page.items);
      expect(page.next_cursor).not.toBe(cursor);
      cursor = page.next_cursor;
    }
    return { ...value, items: rows, next_cursor: null };
  }
  return value;
}
async function createPlanning(
  page: Page,
  requestText: string,
  profileId = "controlled-governance",
) {
  await page.goto(`/app/#/tasks/new?project_id=${projectId}`);
  await page.getByLabel("本次需求", { exact: true }).fill(requestText);
  await page.getByLabel("固定 Git commit", { exact: true }).fill(commit);
  await page.getByLabel("执行配置", { exact: true }).selectOption(profileId);
  await page
    .getByRole("button", { name: "创建并进入调查", exact: true })
    .click();
}
async function proposeDocument(page: Page, id: string, note: string) {
  await page.goto(`/app/#/tasks/planning/${id}/write`);
  await page
    .getByRole("checkbox", { name: "更新配置说明", exact: true })
    .check();
  await page
    .getByLabel("已授权来源", { exact: true })
    .selectOption({ label: "docs/guide.md（documentation）" });
  await page
    .getByRole("button", { name: "查看当前固定原文", exact: true })
    .click();
  await expect(page.locator("pre.diff").first()).toContainText(
    "Controlled document fixture",
  );
  const original = await page.locator("pre.diff").first().innerText();
  await page
    .getByLabel("目标完整内容", { exact: true })
    .fill(original + "\n" + note + "\n");
  await page
    .getByLabel("为什么需要这些修改", { exact: true })
    .fill("只修正文档说明，保留原组和权限；不得修改原仓库。");
  await page
    .getByLabel("宿主登记的验证配置", { exact: true })
    .selectOption("documents");
  const accepted = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().endsWith("/change-proposals"),
  );
  await page
    .getByRole("button", { name: "生成提议与完整差异", exact: true })
    .click();
  const response = await accepted;
  expect(response.status()).toBe(201);
  const value = await response.json();
  await expect(page.getByLabel("选择变更提议")).toHaveValue(value.proposal_id);
  return value.proposal_id as string;
}
async function decideWrite(page: Page, operation: "approve" | "revoke") {
  await page.getByLabel("人工决定", { exact: true }).selectOption(operation);
  await page
    .getByLabel("决定理由", { exact: true })
    .fill(
      operation === "approve"
        ? "已查看精确diff、基线与固定验证配置，授权本次隔离应用。"
        : "撤销后续授权，不表示已有文件被自动回滚。",
    );
  if (operation === "approve")
    await page
      .getByRole("checkbox", {
        name: "明确允许登记的验证过程（批准时必须勾选）",
        exact: true,
      })
      .check();
  const accepted = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().endsWith("/approvals"),
  );
  await page
    .getByRole("button", { name: "记录精确批准或撤销", exact: true })
    .click();
  const response = await accepted;
  expect(response.status()).toBe(201);
  return response.json();
}
test.describe.serial("真实受控API与Chrome核心流程", () => {
  test.beforeAll(async ({ request }) => {
    const bootstrap = await read(request, "/ui/bootstrap");
    expect(bootstrap.execution_mode).toBe("controlled");
    expect(
      bootstrap.profiles.some(
        (p: { id: string; enabled: boolean }) =>
          p.id === "controlled-governance" && p.enabled,
      ),
    ).toBe(true);
    const projects = await read(request, "/projects");
    const existing = projects.items.find(
      (item: { name: string }) => item.name === "Chrome受控项目",
    );
    if (existing) {
      projectId = existing.id;
      const rows = await read(
        request,
        `/planning-requests?project_id=${projectId}`,
      );
      planningId =
        rows.items.find((item: { phase: string }) => item.phase === "delivered")
          ?.id ?? "";
    }
  });
  test.beforeEach(async ({ browser }, testInfo) => {
    await testInfo.attach("execution-boundary", {
      body: JSON.stringify({
        chrome: browser.version(),
        api,
        mode: "controlled",
        repository,
        commit,
      }),
      contentType: "application/json",
    });
  });
  test("E2E-W01 空壳、错误key与内存认证", async ({ page }) => {
    const business: string[] = [];
    page.on("request", (r) => {
      if (new URL(r.url()).pathname.startsWith("/api/v1/"))
        business.push(r.url());
    });
    await page.goto("/app/");
    await expect(
      page.getByRole("heading", { name: "连接本地工作台" }),
    ).toBeVisible();
    expect(business).toHaveLength(0);
    await page
      .getByLabel("API Key", { exact: true })
      .fill("wrong-synthetic-key");
    await page.getByRole("button", { name: "连接服务", exact: true }).click();
    await expect(page.getByRole("alert")).toContainText("401");
    await page.getByLabel("API Key", { exact: true }).fill(key);
    await page.getByRole("button", { name: "连接服务", exact: true }).click();
    await expect(
      page.getByRole("heading", { name: "项目与任务", exact: true }),
    ).toBeVisible();
    expect(
      await page.evaluate(() =>
        JSON.stringify({
          local: { ...localStorage },
          session: { ...sessionStorage },
        }),
      ),
    ).not.toContain(key);
    await page.reload();
    await expect(
      page.getByRole("heading", { name: "连接本地工作台" }),
    ).toBeVisible();
  });
  test("E2E-W02 实际受理后丢202，reload只lookup不重放正文", async ({
    page,
    request,
  }) => {
    await login(page);
    const projects = await read(request, "/projects");
    const existing = projects.items.find(
      (p: { name: string }) => p.name === "Chrome受控项目",
    );
    if (existing) projectId = existing.id;
    else {
      await page.getByLabel("项目名称", { exact: true }).fill("Chrome受控项目");
      await page
        .getByLabel("服务器上的仓库路径", { exact: true })
        .fill(repository);
      await page.getByRole("button", { name: "登记项目", exact: true }).click();
      await expect
        .poll(async () => {
          const rows = await read(request, "/projects");
          return rows.items.find(
            (p: { name: string }) => p.name === "Chrome受控项目",
          )?.id;
        })
        .toBeTruthy();
      const rows = await read(request, "/projects");
      projectId = rows.items.find(
        (p: { name: string }) => p.name === "Chrome受控项目",
      ).id;
    }
    const text = "仅配置查看组，并修正文档说明。Chrome丢回执对照";
    await page.route("**/api/v1/planning-requests", async (route) => {
      if (route.request().method() !== "POST") {
        await route.continue();
        return;
      }
      const response = await route.fetch();
      expect(response.status()).toBe(202);
      const body = await response.json();
      planningId = body.planning_id;
      await route.abort("failed"); // Real backend committed; only the browser delivery is lost.
    });
    await createPlanning(page, text);
    await expect(page.getByRole("alert")).toContainText(
      "TRANSPORT_UNCONFIRMED",
    );
    expect(planningId).toBeTruthy();
    const stored = await page.evaluate(() =>
      sessionStorage.getItem("specflow.command-identities.v2"),
    );
    expect(stored).not.toContain(text);
    expect(stored).not.toContain(repository);
    expect(stored).not.toContain(key);
    await page.unroute("**/api/v1/planning-requests");
    await page.reload();
    await page.getByLabel("API Key", { exact: true }).fill(key);
    await page.getByRole("button", { name: "连接服务", exact: true }).click();
    await page.getByRole("link", { name: "受理与恢复", exact: true }).click();
    await page
      .locator("article")
      .filter({ hasText: "planning.create" })
      .first()
      .getByRole("button", { name: "查询原受理记录" })
      .click();
    await expect(
      page.getByText("已找到原受理记录；继续核对对应业务状态"),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "打开原受理任务", exact: true }),
    ).toHaveAttribute("href", `#/tasks/planning/${planningId}`);
    const task = await read(request, `/planning-requests/${planningId}`);
    expect(task.project_id).toBe(projectId);
    const rows = await read(
      request,
      `/planning-requests?project_id=${projectId}`,
    );
    expect(
      rows.items.filter(
        (item: { planning_id?: string; id?: string }) =>
          (item.planning_id ?? item.id) === planningId,
      ),
    ).toHaveLength(1);
    const beforeMissing = rows.items
      .map((item: { id: string }) => item.id)
      .sort();
    let missingCommand = "";
    let dispatched = 0;
    page.on("request", (request) => {
      if (
        request.method() === "POST" &&
        new URL(request.url()).pathname === "/api/v1/planning-requests"
      )
        dispatched++;
    });
    await page.route("**/api/v1/planning-requests", async (route) => {
      if (route.request().method() === "POST") {
        missingCommand = route.request().headers()["idempotency-key"];
        await route.abort("failed");
      } else await route.continue();
    });
    await createPlanning(
      page,
      "仅查看；此正文在受控网络层阻止派发，lookup未找到仍不能自动重发。",
    );
    await expect(page.getByRole("alert")).toContainText(
      "TRANSPORT_UNCONFIRMED",
    );
    await page.unroute("**/api/v1/planning-requests");
    await page.reload();
    await page.getByLabel("API Key", { exact: true }).fill(key);
    await page.getByRole("button", { name: "连接服务", exact: true }).click();
    await page.getByRole("link", { name: "受理与恢复", exact: true }).click();
    await page
      .locator("article")
      .filter({ hasText: missingCommand })
      .getByRole("button", { name: "查询原受理记录" })
      .click();
    await expect(
      page.getByText("暂未找到记录，受理仍待核对，不自动重发", { exact: true }),
    ).toBeVisible();
    expect(dispatched).toBe(1);
    expect(
      (await read(request, `/planning-requests?project_id=${projectId}`)).items
        .map((item: { id: string }) => item.id)
        .sort(),
    ).toEqual(beforeMissing);
  });
  test("E2E-W03 必要澄清通过当前版本答复", async ({ page, request }) => {
    await login(page);
    await createPlanning(page, "需要澄清：仅配置查看组，并修正文档说明。");
    await page.waitForURL(/#\/tasks\/planning\//);
    const id = page.url().split("/tasks/planning/")[1].split("/")[0];
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("waiting_user");
    await page.getByRole("link", { name: "必要答复", exact: true }).click();
    await page
      .getByRole("button", { name: "提交已填写的答复", exact: true })
      .click();
    await expect(page.getByRole("alert")).toContainText("HTTP_422");
    const answer = page.locator("textarea").first();
    await answer.fill(
      "不允许管理员例外；本次仅配置查看组，不配置编辑组；保留既有组和权限。",
    );
    await page
      .getByRole("button", { name: "提交已填写的答复", exact: true })
      .click();
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("delivered");
    const questions = await read(request, `/planning-requests/${id}/questions`);
    expect(
      questions.items.some(
        (q: {
          applicability: string;
          answer_applicability: string;
          answer?: { text: string };
        }) =>
          q.applicability === "answered" &&
          q.answer_applicability === "current" &&
          q.answer?.text.includes("不允许管理员例外"),
      ),
    ).toBe(true);
    await expect(page.locator("textarea").first()).toBeDisabled();
  });
  test("E2E-W04 revision与旧轮询隔离", async ({ page, request }, testInfo) => {
    await login(page);
    await createPlanning(page, "配置查看组和编辑组，并修正文档说明。");
    await page.waitForURL(/#\/tasks\/planning\//);
    const id = page.url().split("/tasks/planning/")[1].split("/")[0];
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("delivered");
    const old = await read(request, `/planning-requests/${id}`);
    const oldPlan = await read(request, `/planning-requests/${id}/plan`);
    await page.getByRole("link", { name: "修订与控制", exact: true }).click();
    await page
      .getByLabel("修订后的完整需求", { exact: true })
      .fill("仅配置查看组，并修正文档说明；取消编辑配置，不删除已有组或撤权。");
    await page
      .getByLabel("变化原因", { exact: true })
      .fill("用户明确收缩范围，旧义务须逐项复核。");
    let release: () => void = () => {};
    const delayed = new Promise<void>((resolve) => {
      release = resolve;
    });
    let captured = false;
    await page.route(`**/api/v1/planning-requests/${id}`, async (route) => {
      if (!captured && route.request().method() === "GET") {
        captured = true;
        const response = await route.fetch();
        await delayed;
        try {
          await route.fulfill({ response });
        } catch {
          /* Mutation refresh may cancel this obsolete request. */
        }
      } else await route.continue();
    });
    await expect.poll(() => captured).toBe(true);
    await page
      .getByRole("button", { name: "提交需求修订", exact: true })
      .click();
    await expect
      .poll(
        async () => (await read(request, `/planning-requests/${id}`)).input_id,
      )
      .not.toBe(old.input_id);
    release();
    await page.unroute(`**/api/v1/planning-requests/${id}`);
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("delivered");
    const current = await read(request, `/planning-requests/${id}`);
    const plan = await read(request, `/planning-requests/${id}/plan`);
    expect(plan.input_id).toBe(current.input_id);
    expect(plan.payload.goal).toContain("仅配置查看组");
    await expect(
      page.getByText(current.input_id, { exact: true }),
    ).toBeVisible();
    await page.getByRole("link", { name: "方案与复核", exact: true }).click();
    await page
      .getByLabel("方案版本", { exact: true })
      .selectOption(oldPlan.plan_id);
    await expect(
      page.getByRole("heading", { name: "历史方案（不代表当前义务）" }),
    ).toBeVisible();
    await testInfo.attach("server-revision-and-history", {
      body: JSON.stringify({ old, current, plan, oldPlan }),
      contentType: "application/json",
    });
  });
  test("E2E-W05 pause/resume/cancel与真实CAS冲突保草稿", async ({
    page,
    request,
  }, testInfo) => {
    await login(page);
    await createPlanning(page, "需要澄清：本次配置查看组与编辑组。");
    await page.waitForURL(/#\/tasks\/planning\//);
    const id = page.url().split("/tasks/planning/")[1].split("/")[0];
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("waiting_user");
    await page.getByRole("link", { name: "修订与控制", exact: true }).click();
    await page
      .getByLabel("修订后的完整需求", { exact: true })
      .fill("仅配置查看组；保留已有权限。");
    await page
      .getByLabel("变化原因", { exact: true })
      .fill("保留这份未提交草稿。");
    const before = await read(request, `/planning-requests/${id}`);
    const external = await request.post(
      `${api}/planning-requests/${id}/pause`,
      {
        headers: { ...headers, "Idempotency-Key": `web-stale-control-${id}` },
        data: {
          expected_input_id: before.input_id,
          expected_control_version: before.control_version,
          reason: "受控并发操作，产生真实服务端版本冲突",
        },
      },
    );
    expect(external.status()).toBe(202);
    await page
      .getByRole("button", { name: "提交需求修订", exact: true })
      .click();
    await expect(page.getByRole("alert")).toContainText("CONFLICT");
    await expect(
      page.getByLabel("修订后的完整需求", { exact: true }),
    ).toHaveValue("仅配置查看组；保留已有权限。");
    await expect(
      page.getByRole("button", {
        name: "已核对差异，将当前版本用于下一次明确提交",
        exact: true,
      }),
    ).toBeVisible();
    await page
      .getByRole("button", {
        name: "已核对差异，将当前版本用于下一次明确提交",
        exact: true,
      })
      .click();
    await page.getByLabel("控制操作", { exact: true }).selectOption("resume");
    await page
      .getByLabel("操作原因", { exact: true })
      .fill("明确恢复当前任务。");
    await page
      .getByRole("button", { name: "确认此控制操作", exact: true })
      .click();
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("waiting_user");
    await page
      .getByRole("button", {
        name: "已核对差异，将当前版本用于下一次明确提交",
        exact: true,
      })
      .click();
    await page.getByLabel("控制操作", { exact: true }).selectOption("cancel");
    await page
      .getByLabel("操作原因", { exact: true })
      .fill("明确取消后续调度，不冒称撤回在途调用。");
    await page
      .getByRole("button", { name: "确认此控制操作", exact: true })
      .click();
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("cancelled");
    const final = await read(request, `/planning-requests/${id}`);
    expect(final.allowed_actions["planning.resume"].enabled).toBe(false);
    await testInfo.attach("server-control-facts", {
      body: JSON.stringify({ before, final }),
      contentType: "application/json",
    });
  });
  test("E2E-W06 真实检索、完整原文与受限归属", async ({
    page,
    request,
  }, testInfo) => {
    await login(page);
    await page.goto(`/app/#/tasks/planning/${planningId}/sources`);
    await page
      .getByRole("button", { name: "明确构建当前输入索引", exact: true })
      .click();
    await expect(page.getByRole("status")).toContainText("服务端响应");
    await page.getByLabel("调查问题", { exact: true }).fill("Viewing editing");
    await page.getByRole("button", { name: "检索候选", exact: true }).click();
    await page
      .getByText("查看真实检索响应（候选不是答案）", { exact: true })
      .click();
    await expect(
      page.locator("details").filter({ hasText: "查看真实检索响应" }),
    ).toContainText("candidate_requires_current_original_read");
    const evidence = await read(
      request,
      `/planning-requests/${planningId}/evidence`,
    );
    expect(evidence.items.length).toBeGreaterThan(0);
    const original = evidence.items.find(
      (item: { path: string }) => item.path === "docs/guide.md",
    );
    expect(original).toBeTruthy();
    await page.getByRole("button", { name: /docs\/guide\.md.*原文行/ }).click();
    await expect(page.getByLabel("原文出处与版本")).toContainText(
      "Viewing and editing are separate requirements.",
    );
    const denial = await request.get(
      `${api}/planning-requests/${planningId}/evidence/not-owned-evidence`,
      { headers },
    );
    expect(denial.status()).toBe(404);
    const pathDenied = await request.get(
      `${api}/planning-requests/${planningId}/evidence/..%2F..%2Fsecret`,
      { headers },
    );
    expect(pathDenied.ok()).toBe(false);
    await testInfo.attach("accepted-source-oracle", {
      body: JSON.stringify(evidence),
      contentType: "application/json",
    });
  });
  test("E2E-W10 当前方案、历史边界与真实下载", async ({
    page,
    request,
  }, testInfo) => {
    await login(page);
    await expect
      .poll(
        async () =>
          (await read(request, `/planning-requests/${planningId}`)).phase,
      )
      .toBe("delivered");
    await page.goto(`/app/#/tasks/planning/${planningId}/plan`);
    await expect(
      page.getByRole("heading", { name: "当前方案与复核" }),
    ).toBeVisible();
    await expect(
      page.getByText("NOT_RUN", { exact: true }).first(),
    ).toBeVisible();
    const plan = await read(request, `/planning-requests/${planningId}/plan`);
    expect(plan.payload.execution_status).toBe("NOT_RUN");
    const download = page.waitForEvent("download");
    await page
      .getByRole("button", { name: "下载当前显示的方案", exact: true })
      .click();
    const file = await download;
    expect(file.suggestedFilename()).toContain(planningId);
    const downloadPath = testInfo.outputPath("current-plan.md");
    await file.saveAs(downloadPath);
    expect(await readFile(downloadPath, "utf8")).toContain("NOT_RUN");
  });
  test("E2E-W17 键盘、窄屏与503保留需求", async ({
    page,
    request,
  }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/app/");
    await page.getByLabel("API Key", { exact: true }).fill(key);
    await page.getByLabel("API Key", { exact: true }).press("Tab");
    await expect(
      page.getByRole("button", { name: "连接服务", exact: true }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("heading", { name: "项目与任务", exact: true }),
    ).toBeVisible();
    await page.goto(`/app/#/tasks/new?project_id=${projectId}`);
    await page.getByLabel("本次需求", { exact: true }).focus();
    await page.keyboard.insertText(
      "需要澄清：仅配置查看组，并修正文档说明。键盘主流程。",
    );
    await page.getByLabel("固定 Git commit", { exact: true }).focus();
    await page.keyboard.insertText(commit);
    await page.getByLabel("执行配置", { exact: true }).focus();
    await page.keyboard.press("Home");
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("button", { name: "创建并进入调查", exact: true }),
    ).toBeEnabled();
    await page
      .getByRole("button", { name: "创建并进入调查", exact: true })
      .focus();
    await expect(
      page.getByRole("button", { name: "创建并进入调查", exact: true }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await page.waitForURL(/#\/tasks\/planning\//);
    const keyboardId = page.url().split("/tasks/planning/")[1].split("/")[0];
    await expect
      .poll(
        async () =>
          (await read(request, `/planning-requests/${keyboardId}`)).phase,
      )
      .toBe("waiting_user");
    await page.getByRole("link", { name: "必要答复", exact: true }).focus();
    await page.keyboard.press("Enter");
    await page.getByRole("textbox").first().focus();
    await page.keyboard.insertText(
      "仅查看组，不允许管理员例外；保留现有组和权限。",
    );
    await page
      .getByRole("button", { name: "提交已填写的答复", exact: true })
      .focus();
    await page.keyboard.press("Enter");
    await expect
      .poll(
        async () =>
          (await read(request, `/planning-requests/${keyboardId}`)).phase,
      )
      .toBe("delivered");
    await page.getByRole("link", { name: "方案与复核", exact: true }).focus();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("heading", { name: "当前方案与复核", exact: true }),
    ).toBeVisible();
    const keyboardDownload = page.waitForEvent("download");
    await page
      .getByRole("button", { name: "下载当前显示的方案", exact: true })
      .focus();
    await page.keyboard.press("Enter");
    await (
      await keyboardDownload
    ).saveAs(testInfo.outputPath("keyboard-plan.md"));
    await page.goto(`/app/#/tasks/new?project_id=${projectId}`);
    const draft = "503时保留的真实未受理需求正文";
    await page.getByLabel("本次需求", { exact: true }).fill(draft);
    await page.getByLabel("固定 Git commit", { exact: true }).fill(commit);
    await page
      .getByLabel("执行配置", { exact: true })
      .selectOption("controlled-governance");
    const before = await read(
      request,
      `/planning-requests?project_id=${projectId}`,
    );
    let dispatchAttempts = 0;
    await page.route("**/api/v1/planning-requests", async (route) => {
      if (route.request().method() === "POST") {
        dispatchAttempts++;
        await route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({
            error: {
              code: "CONTROLLED_INFRA_503",
              message: "受控浏览器网关故障，没有派发业务请求",
            },
          }),
        });
      } else await route.continue();
    });
    await page
      .getByRole("button", { name: "创建并进入调查", exact: true })
      .click();
    await expect(page.getByRole("alert")).toContainText("CONTROLLED_INFRA_503");
    await expect(page.getByLabel("本次需求", { exact: true })).toHaveValue(
      draft,
    );
    await page
      .getByRole("button", { name: "创建并进入调查", exact: true })
      .click();
    await expect(page.getByRole("alert")).toContainText(
      "COMMAND_CONFIRMATION_REQUIRED",
    );
    expect(dispatchAttempts).toBe(1);
    expect(
      (await read(request, `/planning-requests?project_id=${projectId}`)).items,
    ).toEqual(before.items);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath("mobile-preserved-error.png"),
      fullPage: true,
    });
  });
  test("E2E-W11 精确diff批准与执行前撤销", async ({
    page,
    request,
  }, testInfo) => {
    await login(page);
    await createPlanning(
      page,
      "仅配置查看组，并修正文档说明。写入批准撤销对照。",
    );
    await page.waitForURL(/#\/tasks\/planning\//);
    writePlanningId = page.url().split("/tasks/planning/")[1].split("/")[0];
    await expect
      .poll(
        async () =>
          (await read(request, `/planning-requests/${writePlanningId}`)).phase,
      )
      .toBe("delivered");
    const before = await readFile(`${repository}/docs/guide.md`, "utf8");
    writeProposalId = await proposeDocument(
      page,
      writePlanningId,
      "Only the viewing group is in scope; existing permissions stay unchanged.",
    );
    const detailPath = `/planning-requests/${writePlanningId}/change-proposals/${writeProposalId}`;
    const proposed = await read(request, detailPath);
    expect(proposed.edits[0].diff).toContain("Only the viewing group");
    await expect(
      page.getByRole("button", {
        name: "在隔离副本执行已批准提议",
        exact: true,
      }),
    ).toBeDisabled();
    const approval = await decideWrite(page, "approve");
    await expect
      .poll(async () => (await read(request, detailPath)).status)
      .toBe("approved");
    await expect(
      page.getByRole("button", {
        name: "在隔离副本执行已批准提议",
        exact: true,
      }),
    ).toBeEnabled();
    await decideWrite(page, "revoke");
    await expect
      .poll(async () => (await read(request, detailPath)).status)
      .toBe("revoked");
    await expect(
      page.getByRole("button", {
        name: "在隔离副本执行已批准提议",
        exact: true,
      }),
    ).toBeDisabled();
    const revoked = await read(request, detailPath);
    expect(revoked.execution_id).toBeNull();
    expect(await readFile(`${repository}/docs/guide.md`, "utf8")).toBe(before);
    await testInfo.attach("precise-approval-revocation-facts", {
      body: JSON.stringify({
        proposed,
        approval,
        revoked,
        original_unchanged: true,
      }),
      contentType: "application/json",
    });
  });
  test("E2E-W12 新输入使原批准失效且宿主实际拒写", async ({
    page,
    request,
  }, testInfo) => {
    await login(page);
    await page.goto(
      `/app/#/tasks/planning/${writePlanningId}/write?proposal_id=${writeProposalId}`,
    );
    await decideWrite(page, "approve");
    const before = await readFile(`${repository}/docs/guide.md`, "utf8");
    const proposal = await read(
      request,
      `/planning-requests/${writePlanningId}/change-proposals/${writeProposalId}`,
    );
    await page.getByRole("link", { name: "修订与控制", exact: true }).click();
    await page
      .getByLabel("修订后的完整需求", { exact: true })
      .fill("仅配置查看组，并修正文档说明。变更后的新依据，不继承旧批准。");
    await page
      .getByLabel("变化原因", { exact: true })
      .fill("批准后输入变化，需要重新提议与精确批准。");
    await page
      .getByRole("button", { name: "提交需求修订", exact: true })
      .click();
    await expect
      .poll(
        async () =>
          (await read(request, `/planning-requests/${writePlanningId}`))
            .input_id,
      )
      .not.toBe(proposal.input_revision_id);
    await expect
      .poll(
        async () =>
          (await read(request, `/planning-requests/${writePlanningId}`)).phase,
      )
      .toBe("delivered");
    await page.goto(
      `/app/#/tasks/planning/${writePlanningId}/write?proposal_id=${writeProposalId}`,
    );
    await expect(page.getByText("superseded", { exact: true })).toBeVisible();
    await expect(
      page.getByRole("button", {
        name: "在隔离副本执行已批准提议",
        exact: true,
      }),
    ).toBeDisabled();
    const current = await read(
      request,
      `/planning-requests/${writePlanningId}`,
    );
    const rejection = await request.post(
      `${api}/planning-requests/${writePlanningId}/change-executions`,
      {
        headers: {
          ...headers,
          "Idempotency-Key": `web-invalidated-baseline-${writePlanningId}`,
        },
        data: {
          expected_version: current.review_version,
          proposal_id: writeProposalId,
          approval_id: proposal.approvals.at(-1).approval_id,
        },
      },
    );
    expect(rejection.status()).toBe(409);
    const error = await rejection.json();
    expect(error.error.code).toBe("CHANGE_BASELINE_CHANGED");
    const stale = await read(
      request,
      `/planning-requests/${writePlanningId}/change-proposals/${writeProposalId}`,
    );
    expect(stale.execution_id).toBeNull();
    expect(await readFile(`${repository}/docs/guide.md`, "utf8")).toBe(before);
    await testInfo.attach("host-baseline-rejection", {
      body: JSON.stringify({ current, stale, error, original_unchanged: true }),
      contentType: "application/json",
    });
  });
  test("E2E-W13 Web执行丢202后原身份恢复、真实验证与ZIP下载", async ({
    page,
    request,
  }, testInfo) => {
    await login(page);
    await createPlanning(
      page,
      "仅配置查看组，并修正文档说明。真实隔离交付与恢复。",
    );
    await page.waitForURL(/#\/tasks\/planning\//);
    const id = page.url().split("/tasks/planning/")[1].split("/")[0];
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("delivered");
    const before = await readFile(`${repository}/docs/guide.md`, "utf8");
    const note =
      "Only viewing configuration is requested. Existing groups and permissions remain unchanged.";
    const proposalId = await proposeDocument(page, id, note);
    await decideWrite(page, "approve");
    await expect(
      page.getByRole("button", {
        name: "在隔离副本执行已批准提议",
        exact: true,
      }),
    ).toBeEnabled();
    let executionId = "";
    let attempts = 0;
    await page.route(
      `**/api/v1/planning-requests/${id}/change-executions`,
      async (route) => {
        attempts++;
        const response = await route.fetch();
        expect(response.status()).toBe(202);
        executionId = (await response.json()).execution_id;
        await route.abort("failed");
      },
    );
    await page
      .getByRole("button", { name: "在隔离副本执行已批准提议", exact: true })
      .click();
    await expect(page.getByRole("alert")).toContainText(
      "TRANSPORT_UNCONFIRMED",
    );
    expect(executionId).toMatch(/^che_[A-Za-z0-9]+$/);
    await page.unroute(`**/api/v1/planning-requests/${id}/change-executions`);
    await page.reload();
    await page.getByLabel("API Key", { exact: true }).fill(key);
    await page.getByRole("button", { name: "连接服务", exact: true }).click();
    await page.getByRole("link", { name: "受理与恢复", exact: true }).click();
    const command = page
      .locator("article")
      .filter({ hasText: "write.execute" })
      .first();
    await command
      .getByRole("button", { name: "查询原受理记录", exact: true })
      .click();
    await command
      .getByRole("link", { name: "按原对象继续核对业务事实", exact: true })
      .click();
    await expect(page).toHaveURL(
      new RegExp(`[?&]execution_id=${executionId}(?:&|$)`),
    );
    await expect
      .poll(
        async () =>
          (
            await read(
              request,
              `/planning-requests/${id}/change-executions/${executionId}`,
            )
          ).status,
      )
      .toBe("completed");
    const execution = await read(
      request,
      `/planning-requests/${id}/change-executions/${executionId}`,
    );
    expect(execution.proposal_id).toBe(proposalId);
    expect(execution.validation_result).toBe("PASS");
    expect(execution.validation.process_started).toBe(true);
    expect(execution.validation.process_tree_quiesced).toBe(true);
    expect(
      execution.operations.filter(
        (operation: { kind: string }) => operation.kind === "apply",
      ),
    ).toHaveLength(1);
    expect(attempts).toBe(1);
    await expect(
      page.getByRole("button", { name: "只读核对原执行事实", exact: true }),
    ).toBeDisabled();
    const download = page.waitForEvent("download");
    await page
      .getByRole("button", { name: "下载已封存 ZIP 产物", exact: true })
      .click();
    const zipPath = testInfo.outputPath("sealed-delivery.zip");
    await (await download).saveAs(zipPath);
    const zipOracle = JSON.parse(
      execFileSync(
        resolve("../.venv/Scripts/python.exe"),
        [
          "-c",
          "import hashlib,json,sys,zipfile\nz=zipfile.ZipFile(sys.argv[1]); r=json.loads(z.read('SPECFlow-RECEIPT.json'))\nassert all(hashlib.sha256(z.read('delivery/'+p)).hexdigest()==h for p,h in r['files'].items())\nassert sys.argv[2] in z.read('delivery/docs/guide.md').decode('utf-8')\nprint(json.dumps({'artifact_id':r['artifact_id'],'validation_result':r['validation_result'],'files':z.namelist(),'hashes_match':True}))",
          zipPath,
          note,
        ],
        { encoding: "utf8" },
      ),
    );
    expect(zipOracle.artifact_id).toBe(execution.artifact_id);
    expect(zipOracle.validation_result).toBe("PASS");
    const copy = await readFile(
      `${repository}/../executions/${executionId}/delivery/docs/guide.md`,
      "utf8",
    );
    expect(copy).toContain(note);
    expect(await readFile(`${repository}/docs/guide.md`, "utf8")).toBe(before);
    expect(
      (
        await request.get(`${api}/change-artifacts/${execution.artifact_id}`)
      ).status(),
    ).toBe(401);
    expect(
      (
        await request.get(
          `${api}/planning-requests/${planningId}/change-executions/${executionId}`,
          { headers },
        )
      ).status(),
    ).toBe(404);
    await testInfo.attach("independent-delivery-oracle", {
      body: JSON.stringify({
        execution,
        zipOracle,
        original_unchanged: true,
        copy_contains_requested_text: true,
        dispatch_attempts: attempts,
      }),
      contentType: "application/json",
    });
    await page.screenshot({
      path: testInfo.outputPath("sealed-write-result.png"),
      fullPage: true,
    });
  });
  test("E2E-W07 同调查自动摘要、下一真实wire采用与旧输入失效", async ({
    page,
    request,
  }, testInfo) => {
    await login(page);
    await createPlanning(
      page,
      "仅配置查看组，并修正文档说明。自动摘要真实链。",
      "controlled-summary",
    );
    await page.waitForURL(/#\/tasks\/planning\//);
    const id = page.url().split("/tasks/planning/")[1].split("/")[0];
    await expect
      .poll(async () =>
        (await read(request, `/planning-requests/${id}/summaries`)).items.some(
          (item: { status: string; applicability: string }) =>
            item.status === "completed" && item.applicability === "active",
        ),
      )
      .toBe(true);
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("delivered");
    const original = (
      await read(request, `/planning-requests/${id}/summaries`)
    ).items.find(
      (item: { applicability: string }) => item.applicability === "active",
    );
    await page.getByRole("link", { name: "记忆与摘要", exact: true }).click();
    await expect(
      page.getByText(original.result.summary, { exact: true }),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "回查摘要原文 1", exact: true })
      .click();
    await expect(page.getByLabel("原文出处与版本")).toContainText(
      "Controlled document fixture",
    );
    const oracle = JSON.parse(
      execFileSync(
        resolve("../.venv/Scripts/python.exe"),
        [
          "-c",
          "import json,sqlite3,sys,pathlib\np=pathlib.Path(sys.argv[1]).resolve(); assert json.loads((p.parent/'CONTROLLED-FIXTURE.json').read_text())['kind']=='specflow-controlled.v1'\nc=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True); c.row_factory=sqlite3.Row; c.execute('PRAGMA query_only=ON')\nrows=list(c.execute('SELECT c.id,c.job_id,c.status,c.body,s.role,s.step_seq FROM contract_review_calls c JOIN contract_review_steps s ON s.id=c.step_id JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=? ORDER BY s.step_seq',(sys.argv[2],)))\nsc=[r for r in rows if r['role']=='summary']; assert len(sc)==1 and sc[0]['status']=='accepted'\nused=[]\nfor r in rows:\n b=json.loads(r['body']); payload=b.get('projection',{}).get('payload',{}); m=payload.get('messages',[]); wire=json.loads(m[1]['content']) if len(m)>1 else {}\n if r['role']=='analysis' and wire.get('summary_context'): used.append({'call_id':r['id'],'step_seq':r['step_seq'],'job_id':r['job_id'],'summary_context':wire['summary_context']})\nassert used and used[0]['step_seq']>sc[0]['step_seq'] and used[0]['job_id']==sc[0]['job_id']\njobs=c.execute('SELECT count(*) FROM contract_review_jobs WHERE review_id=?',(sys.argv[2],)).fetchone()[0]; assert jobs==1\ne=list(c.execute('SELECT event_type,event_seq FROM contract_review_events WHERE review_id=? ORDER BY event_seq',(sys.argv[2],))); a=next(r['event_seq'] for r in e if r['event_type']=='summary_accepted'); published=next(r['event_seq'] for r in e if r['event_type']=='planning_published'); assert a<published\nbudget=c.execute('SELECT count(*) FROM contract_review_budget_entries WHERE call_id=?',(sc[0]['id'],)).fetchone()[0]; assert budget>0\nprint(json.dumps({'summary_call_id':sc[0]['id'],'parent_job_id':sc[0]['job_id'],'job_count':jobs,'summary_event_seq':a,'published_event_seq':published,'budget_entries':budget,'actual_analysis_wire':used},ensure_ascii=False))",
          `${repository}/../local.sqlite3`,
          id,
        ],
        { encoding: "utf8" },
      ),
    );
    expect(oracle.actual_analysis_wire[0].summary_context.summary_id).toBe(
      original.summary_id,
    );
    const background = await read(
      request,
      `/planning-requests/${id}/background-jobs`,
    );
    expect(
      background.items.some(
        (item: { purpose: string; job_id: string }) =>
          item.purpose === "summary" && item.job_id === original.job_id,
      ),
    ).toBe(true);
    await page.getByRole("link", { name: "修订与控制", exact: true }).click();
    await page
      .getByLabel("修订后的完整需求", { exact: true })
      .fill(
        "仅配置查看组，不配置编辑组；修正文档说明。旧摘要不得成为新输入当前依据。",
      );
    await page
      .getByLabel("变化原因", { exact: true })
      .fill("摘要输入版本改变，旧产物留史并失效。");
    await page
      .getByRole("button", { name: "提交需求修订", exact: true })
      .click();
    await expect
      .poll(
        async () => (await read(request, `/planning-requests/${id}`)).input_id,
      )
      .not.toBe(original.origin_input);
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("delivered");
    const summaries = await read(request, `/planning-requests/${id}/summaries`);
    expect(
      summaries.items.find(
        (item: { summary_id: string }) =>
          item.summary_id === original.summary_id,
      ).applicability,
    ).toBe("stale");
    await testInfo.attach("independent-summary-wire-and-lineage", {
      body: JSON.stringify({ original, oracle, background, summaries }),
      contentType: "application/json",
    });
  });
});
