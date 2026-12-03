import {
  test,
  expect,
  type Page,
  type APIRequestContext,
} from "@playwright/test";
import { readFile, writeFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

const api = "http://127.0.0.1:8001/api/v1";
const key = "specflow-controlled-local";
const headers = { "X-API-Key": key };
const workspace = process.env.SPECFLOW_FAULT_WORKSPACE ?? "";
const scenario = process.env.SPECFLOW_FAULT_SCENARIO ?? "";
const phase = process.env.SPECFLOW_FAULT_PHASE ?? "";
let fixture: {
  pid: number;
  repository: string;
  commit: string;
  scenario: string;
  profile_id: string;
  restarted: boolean;
  product_source: unknown;
  [key: string]: unknown;
};

async function read(request: APIRequestContext, path: string) {
  const response = await request.get(api + path, { headers });
  expect(response.ok(), `GET ${path} returned ${response.status()}`).toBe(true);
  return response.json();
}
async function login(page: Page) {
  await page.goto("http://127.0.0.1:8001/app/");
  await page.getByLabel("API Key", { exact: true }).fill(key);
  await page.getByRole("button", { name: "连接服务", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "项目与任务", exact: true }),
  ).toBeVisible();
}
async function createTask(page: Page, request: APIRequestContext) {
  await login(page);
  await page.getByLabel("项目名称", { exact: true }).fill("独立摘要恢复项目");
  await page
    .getByLabel("服务器上的仓库路径", { exact: true })
    .fill(fixture.repository);
  await page.getByRole("button", { name: "登记项目", exact: true }).click();
  await expect
    .poll(async () => (await read(request, "/projects")).items.length)
    .toBe(1);
  const project = (await read(request, "/projects")).items[0];
  await page.goto(
    `http://127.0.0.1:8001/app/#/tasks/new?project_id=${project.id}`,
  );
  await page
    .getByLabel("本次需求", { exact: true })
    .fill("仅配置查看组，并修正文档说明。摘要原调用恢复验证。");
  await page
    .getByLabel("固定 Git commit", { exact: true })
    .fill(fixture.commit);
  await page
    .getByLabel("执行配置", { exact: true })
    .selectOption(fixture.profile_id);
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
  const accepted = await response.json();
  await page.waitForURL(/#\/tasks\/planning\//);
  expect(page.url()).toContain(accepted.planning_id);
  return accepted as { planning_id: string; input_id: string };
}
function oracle(id: string) {
  const script =
    "import pathlib,json,sqlite3,sys\np=pathlib.Path(sys.argv[1]).resolve(); assert json.loads((p/'CONTROLLED-FIXTURE.json').read_text())['kind']=='specflow-controlled.v1'\nc=sqlite3.connect((p/'local.sqlite3').as_uri()+'?mode=ro',uri=True); c.row_factory=sqlite3.Row; c.execute('PRAGMA query_only=ON'); rid=sys.argv[2]\nr={'calls':[],'jobs':[dict(x) for x in c.execute('SELECT id,input_id,status,error_code FROM contract_review_jobs WHERE review_id=? ORDER BY attempt_no',(rid,))],'summaries':[dict(x) for x in c.execute(\"SELECT id,input_id,status,body FROM planning_governance_records WHERE review_id=? AND kind='summary' ORDER BY created_at,id\",(rid,))],'acceptances':[dict(x) for x in c.execute('SELECT call_id,count(*) AS count FROM planning_acceptances WHERE review_id=? GROUP BY call_id',(rid,))],'budget':json.loads(c.execute('SELECT body FROM contract_review_budget_accounts WHERE review_id=?',(rid,)).fetchone()[0]),'runtime':dict(c.execute('SELECT * FROM contract_review_runtime WHERE id=1').fetchone())}\nfor x in c.execute('SELECT c.id,c.step_id,c.job_id,c.status,c.body,s.role,s.step_seq,j.input_id FROM contract_review_calls c JOIN contract_review_steps s ON s.id=c.step_id JOIN contract_review_jobs j ON j.id=c.job_id WHERE j.review_id=? ORDER BY j.attempt_no,s.step_seq',(rid,)):\n b=json.loads(x['body']); messages=b.get('projection',{}).get('payload',{}).get('messages',[]); wire=json.loads(messages[1]['content']) if len(messages)>1 else {}; r['calls'].append({'id':x['id'],'step_id':x['step_id'],'job_id':x['job_id'],'status':x['status'],'role':x['role'],'input_id':x['input_id'],'local_io_state':b.get('local_io_state'),'remote_outcome':b.get('remote_outcome'),'wire_input_id':wire.get('input_id'),'wire_summary_id':wire.get('summary_context',{}).get('summary_id'),'wire_summary_step_id':wire.get('summary_step_id')})\nprint(json.dumps(r,ensure_ascii=False))";
  return JSON.parse(
    execFileSync(
      resolve("../.venv/Scripts/python.exe"),
      ["-c", script, workspace, id],
      { encoding: "utf8" },
    ),
  );
}
async function summary(request: APIRequestContext, id: string) {
  const values = await read(request, `/planning-requests/${id}/summaries`);
  return values.items[0];
}
async function readEntered() {
  try {
    return JSON.parse(
      await readFile(`${workspace}/SUMMARY-ENTERED.json`, "utf8"),
    );
  } catch {
    return null;
  }
}
test.beforeAll(async ({ request }) => {
  expect(workspace.replaceAll("\\", "/")).toMatch(
    /\/work\/web-execution\/fault-controlled-[^/]+$/,
  );
  fixture = JSON.parse(
    await readFile(`${workspace}/HARNESS-CURRENT.json`, "utf8"),
  );
  expect(fixture.scenario).toBe(scenario);
  const bootstrap = await read(request, "/ui/bootstrap");
  expect(bootstrap.execution_mode).toBe("controlled");
  expect(
    bootstrap.profiles.some(
      (profile: { id: string; enabled: boolean }) =>
        profile.id === fixture.profile_id && profile.enabled,
    ),
  ).toBe(true);
});
test.beforeEach(async ({ browser }, testInfo) => {
  await testInfo.attach("actual-recovery-source-and-runtime", {
    body: JSON.stringify({
      fixture,
      chrome: browser.version(),
      scenario,
      phase,
      api,
    }),
    contentType: "application/json",
  });
});

if (scenario === "summary_timeout")
  test("E2E-W07/W09 摘要真实超时后Web同input接受原响应且不重派", async ({
    page,
    request,
  }, testInfo) => {
    const accepted = await createTask(page, request);
    const id = accepted.planning_id;
    await expect.poll(readEntered).toBeTruthy();
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("blocked_runtime");
    const waiting = await summary(request, id);
    expect(waiting.status).toBe("waiting_result");
    expect(waiting.call_status).toBe("UNKNOWN");
    expect(waiting.call_remote_outcome).toBe("unknown");
    expect(waiting.local_io_state).toBe("unconfirmed");
    await expect(
      page
        .getByText(
          "原调用远端结果未知，已登记的调用与占额仍保留；请按服务端允许的原身份查证或恢复。",
        )
        .first(),
    ).toBeVisible();
    await expect(
      page.getByText(waiting.call_id, { exact: true }).first(),
    ).toBeVisible();
    await expect(
      page.getByText(waiting.step_id, { exact: true }).first(),
    ).toBeVisible();
    await page.getByRole("link", { name: "修订与控制", exact: true }).click();
    await page.getByLabel("控制操作", { exact: true }).selectOption("resume");
    await expect(
      page.getByRole("button", { name: "确认此控制操作", exact: true }),
    ).toBeDisabled();
    const before = oracle(id);
    expect(
      before.calls.filter((call: { role: string }) => call.role === "summary"),
    ).toHaveLength(1);
    await writeFile(
      `${workspace}/RELEASE-SUMMARY`,
      "release the original controlled adapter response",
    );
    await expect
      .poll(async () => (await summary(request, id)).call_status)
      .toBe("response_recorded");
    await expect(
      page.getByRole("button", { name: "确认此控制操作", exact: true }),
    ).toBeEnabled();
    await page
      .getByLabel("操作原因", { exact: true })
      .fill("只接受已经收尾的原summary响应，不重新派发摘要。");
    const resumedResponse = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        response.url().endsWith("/resume"),
    );
    await page
      .getByRole("button", { name: "确认此控制操作", exact: true })
      .click();
    const resumed = await resumedResponse;
    expect(resumed.status()).toBe(202);
    expect((await resumed.json()).input_id).toBe(accepted.input_id);
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("delivered");
    const current = await summary(request, id);
    expect(current.summary_id).toBe(waiting.summary_id);
    expect(current.call_id).toBe(waiting.call_id);
    expect(current.status).toBe("completed");
    const after = oracle(id);
    expect(
      after.calls.filter((call: { role: string }) => call.role === "summary"),
    ).toHaveLength(1);
    expect(
      after.acceptances.find(
        (item: { call_id: string }) => item.call_id === waiting.call_id,
      ).count,
    ).toBe(1);
    expect(
      after.calls.some(
        (call: {
          role: string;
          wire_summary_id: string;
          wire_input_id: string;
        }) =>
          call.role === "analysis" &&
          call.wire_summary_id === waiting.summary_id &&
          call.wire_input_id === accepted.input_id,
      ),
    ).toBe(true);
    expect(
      JSON.parse(
        await readFile(`${workspace}/SUMMARY-DISPATCHES.json`, "utf8"),
      ),
    ).toHaveLength(1);
    await page.getByRole("link", { name: "调查进度", exact: true }).click();
    await expect(
      page.getByText("completed", { exact: true }).first(),
    ).toBeVisible();
    await testInfo.attach("same-input-original-summary-acceptance-oracle", {
      body: JSON.stringify({ accepted, waiting, current, before, after }),
      contentType: "application/json",
    });
    await page.screenshot({
      path: testInfo.outputPath("summary-original-resumed.png"),
      fullPage: true,
    });
  });

if (scenario === "summary_late_input")
  test("E2E-W07 旧input摘要晚到只留历史且不成为新input依据", async ({
    page,
    request,
  }, testInfo) => {
    const accepted = await createTask(page, request);
    const id = accepted.planning_id;
    await expect.poll(readEntered).toBeTruthy();
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("blocked_runtime");
    const old = await summary(request, id);
    await page.getByRole("link", { name: "修订与控制", exact: true }).click();
    const goal =
      "仅配置查看组，并修正文档说明。已撤回编辑配置，不授权删除既有组或撤权。";
    await page.getByLabel("修订后的完整需求", { exact: true }).fill(goal);
    await page
      .getByLabel("变化原因", { exact: true })
      .fill("原摘要尚在途，用户明确改变需求，新输入不能沿用旧结果。");
    const revisedResponse = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        response.url().endsWith("/revisions"),
    );
    await page
      .getByRole("button", { name: "提交需求修订", exact: true })
      .click();
    const revised = await revisedResponse;
    expect(revised.status()).toBe(202);
    const change = await revised.json();
    expect(change.input_id).not.toBe(accepted.input_id);
    await writeFile(
      `${workspace}/RELEASE-SUMMARY`,
      "release an original response after the new input committed",
    );
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("delivered");
    const values = await read(request, `/planning-requests/${id}/summaries`);
    const historical = values.items.find(
      (item: { summary_id: string }) => item.summary_id === old.summary_id,
    );
    expect(historical.applicability).toBe("stale");
    expect(historical.status).not.toBe("completed");
    expect(historical.call_status).toBe("response_recorded");
    const facts = oracle(id);
    expect(
      facts.acceptances.some(
        (item: { call_id: string }) => item.call_id === old.call_id,
      ),
    ).toBe(false);
    expect(
      facts.calls
        .filter(
          (call: { role: string; input_id: string }) =>
            call.role === "analysis" && call.input_id === change.input_id,
        )
        .every(
          (call: { wire_summary_id: string }) =>
            call.wire_summary_id !== old.summary_id,
        ),
    ).toBe(true);
    await page.getByRole("link", { name: "调查进度", exact: true }).click();
    await expect(page.getByText(goal, { exact: true })).toBeVisible();
    await expect(
      page.getByText(change.input_id, { exact: true }).first(),
    ).toBeVisible();
    await testInfo.attach("late-summary-history-isolation-oracle", {
      body: JSON.stringify({ accepted, old, change, values, facts }),
      contentType: "application/json",
    });
  });

if (scenario === "summary_hardkill" && phase === "before_kill")
  test("E2E-W09 准备真实summary在途硬终止边界", async ({
    page,
    request,
  }, testInfo) => {
    expect(fixture.restarted).toBe(false);
    const accepted = await createTask(page, request);
    await expect.poll(readEntered).toBeTruthy();
    const entered = await readEntered();
    expect(entered.pid).toBe(fixture.pid);
    const current = await summary(request, accepted.planning_id);
    expect(current.call_id).toBeTruthy();
    expect(current.step_id).toBeTruthy();
    const facts = oracle(accepted.planning_id);
    const original = facts.calls.find(
      (call: { role: string }) => call.role === "summary",
    );
    expect(original.local_io_state).toBe("running");
    expect(facts.budget.model_calls).toBe(3);
    const state = { fixture, accepted, entered, current, facts };
    await writeFile(
      `${workspace}/HARDKILL-STATE.json`,
      JSON.stringify(state, null, 2),
    );
    await testInfo.attach("actual-inflight-before-owned-hardkill", {
      body: JSON.stringify(state),
      contentType: "application/json",
    });
  });

if (scenario === "summary_hardkill" && phase === "after_restart")
  test("E2E-W09 sameDB硬终止恢复后Web保留UNKNOWN和原预算不重派", async ({
    page,
    request,
  }, testInfo) => {
    expect(fixture.restarted).toBe(true);
    const before = JSON.parse(
      await readFile(`${workspace}/HARDKILL-STATE.json`, "utf8"),
    );
    expect(fixture.product_source).toEqual(before.fixture.product_source);
    const id = before.accepted.planning_id;
    await login(page);
    await page.goto(
      `http://127.0.0.1:8001/app/#/tasks/planning/${id}/progress`,
    );
    const current = await summary(request, id);
    expect(current.summary_id).toBe(before.current.summary_id);
    expect(current.call_id).toBe(before.current.call_id);
    expect(current.step_id).toBe(before.current.step_id);
    expect(current.status).toBe("interrupted");
    expect(current.local_execution_status).toBe("interrupted");
    expect(current.parent_job_status).toBe("interrupted");
    expect(current.call_status).toBe("UNKNOWN");
    expect(current.call_remote_outcome).toBe("unknown");
    await expect(
      page
        .getByText(
          "原调用远端结果未知，已登记的调用与占额仍保留；请按服务端允许的原身份查证或恢复。",
        )
        .first(),
    ).toBeVisible();
    await expect(
      page.getByText("interrupted", { exact: true }).first(),
    ).toBeVisible();
    await expect(
      page.getByText(current.call_id, { exact: true }).first(),
    ).toBeVisible();
    await expect(
      page.getByText(current.step_id, { exact: true }).first(),
    ).toBeVisible();
    const budget = page.getByLabel("已登记预算与未知责任");
    await expect(budget).toContainText("已登记模型调用数3");
    await expect(budget).toContainText("输出用量未知的调用数1");
    await page.getByRole("link", { name: "修订与控制", exact: true }).click();
    await page.getByLabel("控制操作", { exact: true }).selectOption("resume");
    await expect(
      page.getByRole("button", { name: "确认此控制操作", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByText("CALL_RESULT_UNKNOWN", { exact: true }),
    ).toBeVisible();
    await page.getByLabel("控制操作", { exact: true }).selectOption("restart");
    await expect(
      page.getByRole("button", { name: "确认此控制操作", exact: true }),
    ).toBeDisabled();
    const after = oracle(id);
    expect(after.calls.map((call: { id: string }) => call.id)).toEqual(
      before.facts.calls.map((call: { id: string }) => call.id),
    );
    expect(after.budget.model_calls).toBe(before.facts.budget.model_calls);
    expect(after.budget.token_ledger.output_tokens.unknown_calls).toBe(1);
    expect(
      after.calls.filter((call: { role: string }) => call.role === "summary"),
    ).toHaveLength(1);
    expect(
      JSON.parse(
        await readFile(`${workspace}/SUMMARY-DISPATCHES.json`, "utf8"),
      ),
    ).toHaveLength(1);
    expect(
      await readFile(`${workspace}/UNEXPECTED-REDISPATCH.json`, "utf8")
        .then(() => true)
        .catch(() => false),
    ).toBe(false);
    await testInfo.attach(
      "hardkill-original-identity-budget-and-no-redispatch",
      {
        body: JSON.stringify({ before, current, after, fixture }),
        contentType: "application/json",
      },
    );
    await page.screenshot({
      path: testInfo.outputPath("interrupted-original-summary-unknown.png"),
      fullPage: true,
    });
  });

if (scenario === "summary_cancel")
  test("E2E-W07/W09 Web取消保留原call未知责任、晚到只留史且零重派", async ({
    page,
    request,
  }, testInfo) => {
    const accepted = await createTask(page, request);
    const id = accepted.planning_id;
    await expect.poll(readEntered).toBeTruthy();
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("blocked_runtime");
    const original = await summary(request, id);
    expect(original.call_status).toBe("UNKNOWN");
    const before = oracle(id);
    await page.getByRole("link", { name: "修订与控制", exact: true }).click();
    await page.getByLabel("控制操作", { exact: true }).selectOption("cancel");
    await page
      .getByLabel("操作原因", { exact: true })
      .fill("取消后续调查；原摘要响应仍待核实，不声称已撤销远端调用。");
    const cancelledResponse = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        response.url().endsWith("/cancel"),
    );
    await page
      .getByRole("button", { name: "确认此控制操作", exact: true })
      .click();
    expect((await cancelledResponse).status()).toBe(202);
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("cancelled");
    const pending = await summary(request, id);
    expect(pending.call_id).toBe(original.call_id);
    expect(pending.call_remote_outcome).toBe("unknown");
    expect(pending.status).not.toBe("completed");
    const cancelledFacts = oracle(id);
    expect(cancelledFacts.budget.model_calls).toBe(before.budget.model_calls);
    expect(cancelledFacts.budget.token_ledger.output_tokens.unknown_calls).toBe(
      1,
    );
    await writeFile(
      `${workspace}/RELEASE-SUMMARY`,
      "original response may arrive after explicit Web cancellation",
    );
    await expect
      .poll(async () => (await summary(request, id)).call_status)
      .toBe("response_recorded");
    const historical = await summary(request, id);
    expect(historical.call_id).toBe(original.call_id);
    expect(historical.applicability).toBe("stale");
    expect(historical.status).not.toBe("completed");
    expect((await read(request, `/planning-requests/${id}`)).phase).toBe(
      "cancelled",
    );
    const after = oracle(id);
    expect(after.calls.map((call: { id: string }) => call.id)).toEqual(
      before.calls.map((call: { id: string }) => call.id),
    );
    expect(
      after.acceptances.some(
        (item: { call_id: string }) => item.call_id === original.call_id,
      ),
    ).toBe(false);
    expect(after.budget.model_calls).toBe(before.budget.model_calls);
    expect(
      after.budget.token_ledger.output_tokens.known,
    ).toBeGreaterThanOrEqual(before.budget.token_ledger.output_tokens.known);
    expect(
      JSON.parse(
        await readFile(`${workspace}/SUMMARY-DISPATCHES.json`, "utf8"),
      ),
    ).toHaveLength(1);
    await page.getByLabel("控制操作", { exact: true }).selectOption("resume");
    await expect(
      page.getByRole("button", { name: "确认此控制操作", exact: true }),
    ).toBeDisabled();
    await page.getByLabel("控制操作", { exact: true }).selectOption("restart");
    await expect(
      page.getByRole("button", { name: "确认此控制操作", exact: true }),
    ).toBeDisabled();
    await testInfo.attach("cancelled-task-original-call-and-late-history", {
      body: JSON.stringify({
        accepted,
        original,
        before,
        pending,
        cancelledFacts,
        historical,
        after,
      }),
      contentType: "application/json",
    });
  });

if (scenario === "summary_budget")
  test("E2E-W07/W09 真实累计预算耗尽拒新summary且Web重开不重置占额", async ({
    page,
    request,
  }, testInfo) => {
    const accepted = await createTask(page, request);
    const id = accepted.planning_id;
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("blocked_runtime");
    const first = await read(request, `/planning-requests/${id}`);
    expect(first.error_code).toBe("BUDGET_EXHAUSTED");
    expect(first.budget.model_calls).toBe(12);
    expect(first.budget.grant.model_calls).toBe(36);
    const attempts = [oracle(id)];
    for (const target of [24, 36]) {
      await login(page); // Browser reload cannot reset the host's existing review budget.
      await page.goto(
        `http://127.0.0.1:8001/app/#/tasks/planning/${id}/control`,
      );
      await page.getByLabel("控制操作", { exact: true }).selectOption("resume");
      await page
        .getByLabel("操作原因", { exact: true })
        .fill("明确恢复同一任务，仍受原累计grant约束，不创建新预算。");
      const response = page.waitForResponse(
        (item) =>
          item.request().method() === "POST" && item.url().endsWith("/resume"),
      );
      await page
        .getByRole("button", { name: "确认此控制操作", exact: true })
        .click();
      expect((await response).status()).toBe(202);
      await expect
        .poll(
          async () =>
            (await read(request, `/planning-requests/${id}`)).budget
              .model_calls,
        )
        .toBe(target);
      await expect
        .poll(
          async () => (await read(request, `/planning-requests/${id}`)).phase,
        )
        .toBe("blocked_runtime");
      attempts.push(oracle(id));
    }
    const exhausted = await read(request, `/planning-requests/${id}`);
    expect(exhausted.error_code).toBe("BUDGET_EXHAUSTED");
    expect(exhausted.budget.model_calls).toBe(
      exhausted.budget.grant.model_calls,
    );
    const summaries = await read(request, `/planning-requests/${id}/summaries`);
    const refused = summaries.items.find(
      (item: { status: string; blocked_reason?: string }) =>
        item.status === "failed" && item.blocked_reason === "BUDGET_EXHAUSTED",
    );
    expect(refused).toBeTruthy();
    expect(refused.call_id ?? null).toBeNull();
    expect(refused.result ?? null).toBeNull();
    expect(refused.applicability).toBe("stale");
    const dispatches = JSON.parse(
      await readFile(`${workspace}/BUDGET-DISPATCHES.json`, "utf8"),
    );
    expect(dispatches).toHaveLength(36);
    expect(
      dispatches.filter(
        (item: { response_kind: string }) => item.response_kind === "summary",
      ),
    ).toHaveLength(1);
    await page.getByRole("link", { name: "调查进度", exact: true }).click();
    await expect(
      page.getByText("BUDGET_EXHAUSTED", { exact: true }).first(),
    ).toBeVisible();
    await expect(page.getByLabel("已登记预算与未知责任")).toContainText(
      "已登记模型调用数36",
    );
    await login(page);
    await page.goto(`http://127.0.0.1:8001/app/#/tasks/planning/${id}/control`);
    await page.getByLabel("控制操作", { exact: true }).selectOption("restart");
    await page
      .getByLabel("操作原因", { exact: true })
      .fill("明确新input仍绑定原任务累计预算；不能通过restart清空占额。");
    const restartedResponse = page.waitForResponse(
      (item) =>
        item.request().method() === "POST" && item.url().endsWith("/restart"),
    );
    await page
      .getByRole("button", { name: "确认此控制操作", exact: true })
      .click();
    expect((await restartedResponse).status()).toBe(202);
    await expect
      .poll(
        async () => (await read(request, `/planning-requests/${id}`)).input_id,
      )
      .not.toBe(accepted.input_id);
    await expect
      .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
      .toBe("blocked_runtime");
    const current = await read(request, `/planning-requests/${id}`);
    expect(current.error_code).toBe("REVIEW_BUDGET_EXHAUSTED");
    expect(current.current_plan_id).toBeNull();
    const after = oracle(id);
    expect(after.budget.model_calls).toBe(36);
    expect(after.budget.grant).toEqual(first.budget.grant);
    expect(after.calls.map((call: { id: string }) => call.id)).toEqual(
      attempts.at(-1).calls.map((call: { id: string }) => call.id),
    );
    expect(
      JSON.parse(await readFile(`${workspace}/BUDGET-DISPATCHES.json`, "utf8")),
    ).toHaveLength(36);
    expect(
      (await read(request, `/planning-requests/${id}/summaries`)).items.every(
        (item: { applicability: string }) => item.applicability === "stale",
      ),
    ).toBe(true);
    await testInfo.attach("real-job-and-cumulative-budget-guard-oracle", {
      body: JSON.stringify({
        accepted,
        first,
        attempts,
        exhausted,
        summaries,
        refused,
        current,
        after,
        dispatches,
      }),
      contentType: "application/json",
    });
  });
