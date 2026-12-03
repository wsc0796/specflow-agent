import {
  test,
  expect,
  type Page,
  type APIRequestContext,
} from "@playwright/test";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

const api = "http://127.0.0.1:8000/api/v1";
const key = "specflow-controlled-local";
const headers = { "X-API-Key": key };
const workspace =
  "C:/Users/50469/Documents/Codex/2026-11-11/astra-xhigh-sol-high-xhigh-16/work/controlled-ui";
const commit = "27168490e2f7644713d26937469d254a632681b2";
const profile = "controlled-experience";
const consoleKeyErrors = new WeakMap<Page, string[]>();
test.use({ trace: "on" });

async function read(request: APIRequestContext, path: string) {
  const response = await request.get(api + path, { headers });
  expect(response.ok(), `${path}: ${response.status()}`).toBe(true);
  return response.json();
}
async function login(page: Page) {
  await page.goto("/app/");
  await page.getByLabel("API Key", { exact: true }).fill(key);
  await page.getByRole("button", { name: "连接服务", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "项目与任务", exact: true }),
  ).toBeVisible();
}
async function createTask(page: Page, projectId: string, goal: string) {
  await page.goto(`/app/#/tasks/new?project_id=${projectId}`);
  await page.getByLabel("本次需求", { exact: true }).fill(goal);
  await page.getByLabel("固定 Git commit", { exact: true }).fill(commit);
  await page.getByLabel("执行配置", { exact: true }).selectOption(profile);
  const acceptedResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().endsWith("/planning-requests"),
  );
  await page
    .getByRole("button", { name: "创建并进入调查", exact: true })
    .click();
  const response = await acceptedResponse;
  expect(response.status()).toBe(202);
  await page.waitForURL(/#\/tasks\/planning\//);
  return response.json();
}
async function approveEntry(page: Page, reason: string) {
  await page.getByLabel("审阅决定", { exact: true }).selectOption("approve");
  await page.getByLabel("决定依据", { exact: true }).fill(reason);
  const response = page.waitForResponse(
    (item) =>
      item.request().method() === "POST" && item.url().endsWith("/reviews"),
  );
  await page
    .getByRole("button", { name: "记录人工审阅决定", exact: true })
    .click();
  const result = await response;
  expect(result.status()).toBe(201);
  return result.json();
}
function oracle(projectId: string, reviewId: string, candidateId = "") {
  return JSON.parse(
    execFileSync(
      resolve("../.venv/Scripts/python.exe"),
      [
        resolve("e2e/read_experience_oracle.py"),
        workspace,
        projectId,
        reviewId,
        candidateId,
      ],
      { encoding: "utf8" },
    ),
  );
}

test.beforeAll(async ({ request }) => {
  const bootstrap = await read(request, "/ui/bootstrap");
  expect(bootstrap.execution_mode).toBe("controlled");
  expect(
    bootstrap.profiles.some(
      (item: { id: string; enabled: boolean }) =>
        item.id === profile && item.enabled,
    ),
  ).toBe(true);
});
test.beforeEach(async ({ browser, page }, testInfo) => {
  const errors: string[] = [];
  consoleKeyErrors.set(page, errors);
  page.on("console", (message) => {
    if (
      message.type() === "error" &&
      message.text().includes("Encountered two children with the same key")
    )
      errors.push(message.text());
  });
  await testInfo.attach("experience-runtime-boundary", {
    body: JSON.stringify({
      api,
      profile,
      workspace,
      commit,
      chrome: browser.version(),
      runtime_pid: process.env.SPECFLOW_BACKEND_PID ?? "not_recorded",
    }),
    contentType: "application/json",
  });
});
test.afterEach(async ({ page }, testInfo) => {
  const errors = consoleKeyErrors.get(page) ?? [];
  await testInfo.attach("react-list-identity-errors", {
    body: JSON.stringify(errors),
    contentType: "application/json",
  });
  expect(errors).toEqual([]);
});

test("E2E-W08 自动待审、人审、Web纠正丢202后原回执恢复新候选", async ({
  page,
  request,
}, testInfo) => {
  await login(page);
  const projects = await read(request, "/projects?limit=100");
  const project = projects.items.find(
    (item: { name: string }) => item.name === "Chrome受控项目",
  );
  expect(project).toBeTruthy();
  const projectId = project.id;
  const beforeRules = await read(
    request,
    `/projects/${projectId}/project-rules`,
  );
  const accepted = await createTask(
    page,
    projectId,
    "仅配置查看组，并修正文档说明。自动经验与人审修订闭环。",
  );
  const id = accepted.planning_id;
  await expect
    .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
    .toBe("delivered");
  const plan = await read(request, `/planning-requests/${id}/plan`);
  expect(plan.payload.execution_status).toBe("NOT_RUN");
  await expect
    .poll(async () =>
      (await read(request, `/projects/${projectId}/knowledge`)).items.some(
        (entry: { origin_request: string }) => entry.origin_request === id,
      ),
    )
    .toBe(true);
  const entries = (
    await read(request, `/projects/${projectId}/knowledge`)
  ).items.filter(
    (entry: { origin_request: string }) => entry.origin_request === id,
  );
  expect(entries).toHaveLength(1);
  const entryId = entries[0].id;
  const entryPath = `/projects/${projectId}/knowledge/${entryId}`;
  const pending = await read(request, entryPath);
  expect(pending.review_status).toBe("pending_review");
  expect(pending.reusable).toBe(false);
  expect(pending.origin_refs.length).toBeGreaterThan(0);
  expect(pending.source_refs.length).toBeGreaterThan(0);
  const background = await read(
    request,
    `/planning-requests/${id}/background-jobs`,
  );
  expect(
    background.items.some(
      (item: { purpose: string; status: string; call_id?: string }) =>
        item.purpose === "memory_extraction" &&
        item.status === "completed" &&
        item.call_id,
    ),
  ).toBe(true);
  await page.getByRole("link", { name: "记忆与摘要", exact: true }).click();
  await page.locator(`[data-entry-id="${entryId}"]`).click();
  await expect(
    page.getByText(pending.applicability, { exact: false }).first(),
  ).toBeVisible();
  await expect(page.getByLabel("原文出处与版本").first()).toContainText(
    "Controlled document fixture",
  );
  const approvedReceipt = await approveEntry(
    page,
    "核对完整条件、当前版本与原文；只批准精确经验，不发布正式规则。",
  );
  await expect
    .poll(async () => (await read(request, entryPath)).reusable)
    .toBe(true);
  const approved = await read(request, entryPath);
  expect(approved.review_receipt.review_receipt_id).toBe(
    approvedReceipt.review_receipt_id,
  );
  const correction =
    "仅同项目当前固定来源可复用；先确认本次需求，不能把未实施或已取消事项写成既成事实。";
  await page
    .getByLabel("需要纠正什么、为什么", { exact: true })
    .fill(correction);
  let revisionId = "";
  let originalKey = "";
  let originalPayload: unknown;
  let submissions = 0;
  await page.route(
    `**/api/v1/projects/${projectId}/knowledge/${entryId}/revisions`,
    async (route) => {
      submissions++;
      originalKey = route.request().headers()["idempotency-key"];
      originalPayload = route.request().postDataJSON();
      const response = await route.fetch();
      expect(response.status()).toBe(202);
      revisionId = (await response.json()).revision_request_id;
      await route.abort("failed");
    },
  );
  await page
    .getByRole("button", { name: "提交纠正并请求新候选", exact: true })
    .click();
  await expect(page.getByRole("alert")).toContainText("TRANSPORT_UNCONFIRMED");
  expect(revisionId).toBeTruthy();
  expect(
    await page.evaluate(() =>
      sessionStorage.getItem("specflow.command-identities.v2"),
    ),
  ).not.toContain(correction);
  await page.unroute(
    `**/api/v1/projects/${projectId}/knowledge/${entryId}/revisions`,
  );
  await page.reload();
  await page.getByLabel("API Key", { exact: true }).fill(key);
  await page.getByRole("button", { name: "连接服务", exact: true }).click();
  await page.getByRole("link", { name: "受理与恢复", exact: true }).click();
  const record = page
    .locator("article")
    .filter({ hasText: "knowledge.revise" })
    .first();
  await record
    .getByRole("button", { name: "查询原受理记录", exact: true })
    .click();
  await expect(record).toContainText("已找到原受理记录");
  await record
    .getByRole("link", { name: "按原对象继续核对业务事实", exact: true })
    .click();
  await expect(page).toHaveURL(new RegExp(`revision_request_id=${revisionId}`));
  const revisionPath = `${entryPath}/revisions/${revisionId}`;
  await expect
    .poll(async () => (await read(request, revisionPath)).new_entry_id)
    .toBeTruthy();
  const revised = await read(request, revisionPath);
  const successorId = revised.new_entry_id;
  expect(successorId).not.toBe(entryId);
  const successor = await read(
    request,
    `/projects/${projectId}/knowledge/${successorId}`,
  );
  expect(successor.revision).toBe(pending.revision + 1);
  expect(successor.review_status).toBe("pending_review");
  expect(successor.reusable).toBe(false);
  expect(successor.corrects_entry_id).toBe(entryId);
  const prior = await read(request, entryPath);
  expect(prior.review_status).toBe("approved");
  expect(prior.review_receipt.review_receipt_id).toBe(
    approvedReceipt.review_receipt_id,
  );
  expect(prior.approval_valid).toBe(false);
  expect(prior.reusable).toBe(false);
  const replay = await request.post(api + `${entryPath}/revisions`, {
    headers: { ...headers, "Idempotency-Key": originalKey },
    data: originalPayload,
  });
  expect(replay.status()).toBe(202);
  expect((await replay.json()).revision_request_id).toBe(revisionId);
  expect((await read(request, revisionPath)).new_entry_id).toBe(successorId);
  expect(submissions).toBe(1);
  await expect(page.getByLabel("修订候选的实际生成状态")).toContainText(
    "completed",
  );
  await page.getByRole("button", { name: "审阅新候选", exact: true }).click();
  await expect(
    page.getByText(`候选版本 ${successor.revision}`, { exact: false }).first(),
  ).toBeVisible();
  const newApproval = await approveEntry(
    page,
    "逐项核对纠正后的新候选；新版本独立批准，不继承旧批准。",
  );
  expect(newApproval.review_receipt_id).not.toBe(
    approvedReceipt.review_receipt_id,
  );
  await expect
    .poll(
      async () =>
        (await read(request, `/projects/${projectId}/knowledge/${successorId}`))
          .reusable,
    )
    .toBe(true);
  expect(await read(request, `/projects/${projectId}/project-rules`)).toEqual(
    beforeRules,
  );
  expect((await read(request, `/planning-requests/${id}/plan`)).plan_id).toBe(
    plan.plan_id,
  );
  const facts = oracle(projectId, id);
  const extractionCalls = facts.calls.filter(
    (call: { review_id: string; role: string }) =>
      call.review_id === id && call.role === "extraction",
  );
  expect(extractionCalls).toHaveLength(2);
  expect(
    extractionCalls.every(
      (call: { purpose: string; status: string }) =>
        call.purpose === "memory_extraction" && call.status === "accepted",
    ),
  ).toBe(true);
  expect(
    extractionCalls.some(
      (call: {
        wire: {
          source_receipts: Array<{ kind: string }>;
          corrects_entry_id?: string;
        };
      }) =>
        call.wire.corrects_entry_id === entryId &&
        call.wire.source_receipts.some(
          (source) => source.kind === "user_correction",
        ),
    ),
  ).toBe(true);
  expect(
    facts.entries.filter((entry: { id: string }) =>
      [entryId, successorId].includes(entry.id),
    ),
  ).toHaveLength(2);
  expect(facts.budgets).toHaveLength(1);
  expect(JSON.parse(facts.budgets[0].body).model_calls).toBe(
    facts.calls.filter((call: { kind: string }) => call.kind === "model")
      .length,
  );
  await testInfo.attach(
    "automatic-experience-human-revision-and-receipt-oracle",
    {
      body: JSON.stringify({
        accepted,
        plan,
        pending,
        background,
        approved,
        revised,
        successor,
        prior,
        newApproval,
        facts,
      }),
      contentType: "application/json",
    },
  );
  await testInfo.attach("approved-successor-for-formal-reuse", {
    body: JSON.stringify({
      project_id: projectId,
      entry_id: successorId,
      origin_planning_id: id,
      revision_request_id: revisionId,
    }),
    contentType: "application/json",
  });
  await page.screenshot({
    path: testInfo.outputPath("reviewed-successor-pending-reuse.png"),
    fullPage: true,
  });
});

test("E2E-W08 正式L2采用、Web原文回查与撤回仅影响后续复用", async ({
  page,
  request,
}, testInfo) => {
  await login(page);
  const project = (await read(request, "/projects?limit=100")).items.find(
    (item: { name: string }) => item.name === "Chrome受控项目",
  );
  expect(project).toBeTruthy();
  const projectId = project.id;
  const pool = (
    await read(request, `/projects/${projectId}/knowledge`)
  ).items.filter(
    (entry: {
      reusable: boolean;
      corrects_entry_id?: string;
      revision: number;
    }) => entry.reusable && entry.corrects_entry_id && entry.revision > 1,
  );
  expect(pool.length).toBeGreaterThan(0);
  const approved = new Map<string, Record<string, any>>();
  for (const entry of pool) {
    const detail = await read(
      request,
      `/projects/${projectId}/knowledge/${entry.id}`,
    );
    expect(detail.approval_valid).toBe(true);
    expect(detail.review_receipt.operation).toBe("approve");
    approved.set(entry.id, detail);
  }
  const rules = await read(request, `/projects/${projectId}/project-rules`);
  const accepted = await createTask(
    page,
    projectId,
    "复用已批准经验，仅配置查看组，并修正文档说明；保留现有组和权限。",
  );
  const id = accepted.planning_id;
  await expect
    .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
    .toBe("delivered");
  await expect
    .poll(async () =>
      (
        await read(request, `/planning-requests/${id}/background-jobs`)
      ).items.some(
        (item: { purpose: string; status: string; call_id?: string }) =>
          item.purpose === "memory_extraction" &&
          item.status === "completed" &&
          item.call_id,
      ),
    )
    .toBe(true);
  const initialFacts = oracle(projectId, id);
  const adoptedEvents = initialFacts.events.filter(
    (event: { event_type: string }) => event.event_type === "adopted",
  );
  expect(adoptedEvents).toHaveLength(1);
  const adoptedPayload = JSON.parse(adoptedEvents[0].payload);
  const entryId = adoptedPayload.entry_id as string;
  expect(approved.has(entryId)).toBe(true);
  const candidate = approved.get(entryId)!;
  const facts = oracle(projectId, id, entryId);
  const adopting = facts.calls.find(
    (call: { kind: string; result?: { content?: string } }) =>
      call.kind === "model" &&
      call.result?.content &&
      JSON.parse(call.result.content).memory_uses?.some(
        (use: { entry_id: string; outcome: string }) =>
          use.entry_id === entryId && use.outcome === "adopted",
      ),
  );
  expect(adopting).toBeTruthy();
  expect(adopting.status).toBe("accepted");
  const full = adopting.wire.observations.find(
    (observation: {
      result: { tool: string; level: string; candidate?: { id: string } };
    }) =>
      observation.result.tool === "directory" &&
      observation.result.level === "L2" &&
      observation.result.candidate?.id === entryId,
  ).result.candidate;
  expect(full.text).toBe(candidate.text);
  expect(full.applicability).toBe(candidate.applicability);
  expect(full.revision).toBe(candidate.revision);
  expect(full.source_refs).toEqual(candidate.source_refs);
  expect(adopting.wire.input_id).toBe(accepted.input_id);
  expect(adoptedPayload.assessment.status).toBe("true");
  expect(adoptedPayload.current_evidence_refs.length).toBeGreaterThan(0);
  const tools = facts.calls
    .filter((call: { kind: string }) => call.kind === "tool")
    .map((call: { tool_arguments: unknown }) => call.tool_arguments);
  expect(
    tools.some(
      (tool: { tool: string; level?: string }) =>
        tool.tool === "directory" && tool.level === "L1",
    ),
  ).toBe(true);
  const l2 = tools.findIndex(
    (tool: { tool: string; level?: string }) =>
      tool.tool === "directory" && tool.level === "L2",
  );
  expect(l2).toBeGreaterThan(-1);
  for (const source of candidate.source_refs)
    expect(
      tools
        .slice(l2 + 1)
        .some(
          (tool: { tool: string; path?: string; document_key?: string }) =>
            ["read_file", "read_document"].includes(tool.tool) &&
            (tool.path ?? tool.document_key) === source.path,
        ),
    ).toBe(true);
  const task = await read(request, `/planning-requests/${id}`);
  expect(task.memory_uses).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        entry_id: entryId,
        outcome: "adopted",
      }),
    ]),
  );
  await page.goto(`/app/#/tasks/planning/${id}/progress`);
  await expect(
    page.getByRole("heading", {
      name: "本次输入的记忆采用与排除",
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.getByText(entryId, { exact: true }).first()).toBeVisible();
  const eventPanel = page
    .getByRole("heading", { name: "事件与历史", exact: true })
    .locator("..")
    .locator("..");
  let eventCard = eventPanel
    .locator("article.event")
    .filter({ has: page.getByText("adopted", { exact: true }) });
  for (
    let pageNumber = 0;
    pageNumber < 10 && !(await eventCard.count());
    pageNumber++
  ) {
    await expect(eventPanel.locator("article.event").first()).toBeVisible();
    if (await eventCard.count()) break;
    await eventPanel
      .getByRole("button", { name: "下一页事件", exact: true })
      .click();
    await expect(eventPanel.locator("article.event").first()).toBeVisible();
    eventCard = eventPanel
      .locator("article.event")
      .filter({ has: page.getByText("adopted", { exact: true }) });
  }
  await eventCard
    .first()
    .getByRole("button", { name: "展开事件详情与依据", exact: true })
    .click();
  const detailPanel = page
    .getByRole("heading", { name: "事件正文与证据回查", exact: true })
    .locator("..")
    .locator("..");
  await expect(
    detailPanel.getByRole("link", { name: entryId, exact: true }),
  ).toBeVisible();
  await detailPanel.getByText("本次适用条件判断", { exact: true }).click();
  await expect(detailPanel).toContainText('"status": "true"');
  await detailPanel
    .getByRole("button", { name: "回查采用原文 1", exact: true })
    .click();
  await expect(detailPanel.getByLabel("原文出处与版本")).toContainText(
    "Controlled document fixture",
  );
  const event = await read(
    request,
    `/planning-requests/${id}/events/${adoptedEvents[0].id}`,
  );
  expect(event.payload).toEqual(adoptedPayload);
  expect(event.evidence_integrity).toBe("complete");
  const denied = await request.get(
    `${api}/planning-requests/${candidate.origin_request}/events/${adoptedEvents[0].id}`,
    { headers },
  );
  expect(denied.status()).toBe(404);
  const plan = await read(request, `/planning-requests/${id}/plan`);
  await page.goto(
    `/app/#/knowledge?project_id=${projectId}&entry_id=${entryId}`,
  );
  await page.getByLabel("审阅决定", { exact: true }).selectOption("withdraw");
  await page
    .getByLabel("决定依据", { exact: true })
    .fill("撤回此精确版本后续复用；保留本次任务已发生的采用历史与原方案。");
  const withdrawnResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().endsWith("/reviews"),
  );
  await page
    .getByRole("button", { name: "记录人工审阅决定", exact: true })
    .click();
  expect((await withdrawnResponse).status()).toBe(201);
  await expect
    .poll(
      async () =>
        (await read(request, `/projects/${projectId}/knowledge/${entryId}`))
          .review_status,
    )
    .toBe("withdrawn");
  expect(
    (await read(request, `/projects/${projectId}/knowledge/${entryId}`))
      .reusable,
  ).toBe(false);
  const next = await createTask(
    page,
    projectId,
    "复用已批准经验，仅配置查看组；不得采用已撤回的版本，不修改原有组权限。",
  );
  await expect
    .poll(
      async () =>
        (await read(request, `/planning-requests/${next.planning_id}`)).phase,
    )
    .toBe("delivered");
  const later = oracle(projectId, next.planning_id, entryId);
  expect(
    later.events
      .filter((item: { event_type: string }) => item.event_type === "adopted")
      .every(
        (item: { payload: string }) =>
          JSON.parse(item.payload).entry_id !== entryId,
      ),
  ).toBe(true);
  expect(
    later.reviews.some(
      (review: { decision: string; body: string }) =>
        review.decision === "approve" &&
        JSON.parse(review.body).review_receipt_id ===
          candidate.review_receipt.review_receipt_id,
    ),
  ).toBe(true);
  expect(
    later.reviews.some(
      (review: { decision: string }) => review.decision === "withdraw",
    ),
  ).toBe(true);
  expect(
    (
      await read(
        request,
        `/planning-requests/${id}/events/${adoptedEvents[0].id}`,
      )
    ).payload,
  ).toEqual(adoptedPayload);
  expect((await read(request, `/planning-requests/${id}/plan`)).plan_id).toBe(
    plan.plan_id,
  );
  expect(await read(request, `/projects/${projectId}/project-rules`)).toEqual(
    rules,
  );
  await testInfo.attach(
    "formal-use-current-wire-originals-and-withdrawal-history",
    {
      body: JSON.stringify({
        approved: [...approved.values()],
        accepted,
        entryId,
        candidate,
        facts,
        adoptedPayload,
        event,
        next,
        later,
        plan,
      }),
      contentType: "application/json",
    },
  );
});
