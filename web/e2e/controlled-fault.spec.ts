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
let fixture: {
  workspace: string;
  repository: string;
  commit: string;
  scenario: string;
  pid: number;
};

async function read(request: APIRequestContext, path: string) {
  const response = await request.get(api + path, { headers });
  expect(response.ok(), `${path} returned ${response.status()}`).toBe(true);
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
async function prepareWrite(page: Page, request: APIRequestContext) {
  await login(page);
  await page.getByLabel("项目名称", { exact: true }).fill("独立故障受控项目");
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
    .fill("仅配置查看组，并修正文档说明。独立故障闭环。");
  await page
    .getByLabel("固定 Git commit", { exact: true })
    .fill(fixture.commit);
  await page
    .getByLabel("执行配置", { exact: true })
    .selectOption("controlled-governance");
  await page
    .getByRole("button", { name: "创建并进入调查", exact: true })
    .click();
  await page.waitForURL(/#\/tasks\/planning\//);
  const id = page.url().split("/tasks/planning/")[1].split("/")[0];
  await expect
    .poll(async () => (await read(request, `/planning-requests/${id}`)).phase)
    .toBe("delivered");
  await page.getByRole("link", { name: "条件写入", exact: true }).click();
  await page
    .getByRole("checkbox", { name: "更新配置说明", exact: true })
    .check();
  await page
    .getByLabel("已授权来源", { exact: true })
    .selectOption({ label: "docs/guide.md（documentation）" });
  await page
    .getByRole("button", { name: "查看当前固定原文", exact: true })
    .click();
  const before = await readFile(`${fixture.repository}/docs/guide.md`, "utf8");
  const note =
    "The controlled copy contains only this explicitly approved documentation change.";
  await page
    .getByLabel("目标完整内容", { exact: true })
    .fill(before + "\n" + note + "\n");
  await page
    .getByLabel("为什么需要这些修改", { exact: true })
    .fill("仅在隔离副本修正文档，不改原仓库。");
  await page
    .getByLabel("宿主登记的验证配置", { exact: true })
    .selectOption("documents");
  const proposedResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().endsWith("/change-proposals"),
  );
  await page
    .getByRole("button", { name: "生成提议与完整差异", exact: true })
    .click();
  const response = await proposedResponse;
  expect(response.status()).toBe(201);
  const proposal = await response.json();
  await page
    .getByLabel("决定理由", { exact: true })
    .fill("已核对当前diff、原文与固定验证，确认本次精确授权。");
  await page
    .getByRole("checkbox", {
      name: "明确允许登记的验证过程（批准时必须勾选）",
      exact: true,
    })
    .check();
  await page
    .getByRole("button", { name: "记录精确批准或撤销", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "在隔离副本执行已批准提议", exact: true }),
  ).toBeEnabled();
  const executedResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().endsWith("/change-executions"),
  );
  await page
    .getByRole("button", { name: "在隔离副本执行已批准提议", exact: true })
    .click();
  const executed = await executedResponse;
  expect(executed.status()).toBe(202);
  const executionId = (await executed.json()).execution_id as string;
  expect(executionId).toMatch(/^che_[A-Za-z0-9]+$/);
  return {
    id,
    proposalId: proposal.proposal_id as string,
    executionId,
    before,
    note,
  };
}
function dbOracle(executionId?: string) {
  const script =
    "import json,pathlib,sqlite3,sys\np=pathlib.Path(sys.argv[1]); assert json.loads((p/'CONTROLLED-FIXTURE.json').read_text())['kind']=='specflow-controlled.v1'\nc=sqlite3.connect((p/'local.sqlite3').as_uri()+'?mode=ro',uri=True); c.row_factory=sqlite3.Row; c.execute('PRAGMA query_only=ON')\nr={'project_count':c.execute('SELECT count(*) FROM projects').fetchone()[0],'executions':[],'runtime':dict(c.execute('SELECT * FROM contract_review_runtime WHERE id=1').fetchone())}\nfor e in c.execute('SELECT * FROM change_executions'):\n body=json.loads(e['body']); ops=[dict(o) for o in c.execute('SELECT id,kind,status,body FROM change_operations WHERE execution_id=? ORDER BY sequence',(e['id'],))]; r['executions'].append({'id':e['id'],'status':e['status'],'body':body,'operations':ops})\nprint(json.dumps(r,ensure_ascii=False))";
  const value = JSON.parse(
    execFileSync(
      resolve("../.venv/Scripts/python.exe"),
      ["-c", script, workspace],
      { encoding: "utf8" },
    ),
  );
  if (executionId)
    expect(value.executions.map((entry: { id: string }) => entry.id)).toEqual([
      executionId,
    ]);
  return value;
}
test.beforeAll(async ({ request }) => {
  expect(workspace.replaceAll("\\", "/")).toMatch(
    /\/work\/web-execution\/fault-controlled-[^/]+$/,
  );
  fixture = JSON.parse(
    await readFile(`${workspace}/HARNESS-STARTED.json`, "utf8"),
  );
  expect(fixture.scenario).toBe(scenario);
  expect((await read(request, "/ui/bootstrap")).execution_mode).toBe(
    "controlled",
  );
});
test.beforeEach(async ({ browser }, testInfo) => {
  await testInfo.attach("controlled-fault-boundary", {
    body: JSON.stringify({ fixture, chrome: browser.version(), scenario, api }),
    contentType: "application/json",
  });
});

if (scenario === "unknown_after_apply")
  test("E2E-W13 UNKNOWN写后落盘失败与Web只读reconcile", async ({
    page,
    request,
  }, testInfo) => {
    const { id, proposalId, executionId, before, note } = await prepareWrite(
      page,
      request,
    );
    const path = `/planning-requests/${id}/change-executions/${executionId}`;
    await expect
      .poll(async () => (await read(request, path)).status)
      .toBe("unknown");
    const copyPath = `${workspace}/executions/${executionId}/delivery/docs/guide.md`;
    const applied = await readFile(copyPath, "utf8");
    expect(applied).toContain(note);
    expect(await readFile(`${fixture.repository}/docs/guide.md`, "utf8")).toBe(
      before,
    );
    const injection = JSON.parse(
      await readFile(`${workspace}/INJECTION.json`, "utf8"),
    );
    expect(injection.execution_id).toBe(executionId);
    const beforeFacts = dbOracle(executionId);
    expect(
      beforeFacts.executions[0].operations.map(
        (operation: { kind: string }) => operation.kind,
      ),
    ).toEqual(["prepare", "apply"]);
    expect(beforeFacts.executions[0].operations[1].status).toBe("authorized");
    expect(beforeFacts.runtime.slot_execution_instance_id).toBe(executionId);
    await expect(
      page.getByText("unknown", { exact: true }).first(),
    ).toBeVisible();
    await page
      .getByLabel("查证原因", { exact: true })
      .fill("物理apply已返回但持久化失败，只核对原副本，不重新应用或验证。");
    await expect(
      page.getByRole("button", { name: "只读核对原执行事实", exact: true }),
    ).toBeEnabled();
    await page
      .getByRole("button", { name: "只读核对原执行事实", exact: true })
      .click();
    await expect
      .poll(async () => (await read(request, path)).last_reconciliation?.result)
      .toBe("after");
    const current = await read(request, path);
    expect(current.status).toBe("unknown");
    expect(current.artifact_id).toBeNull();
    expect(current.validation_result).toBe("NOT_RUN");
    expect(current.db_owner_terminated).toBe(true);
    expect(current.process_tree_quiesced).toBe(true);
    expect(await readFile(copyPath, "utf8")).toBe(applied);
    const afterFacts = dbOracle(executionId);
    expect(afterFacts.executions[0].operations).toEqual(
      beforeFacts.executions[0].operations,
    );
    expect(afterFacts.runtime.slot_execution_instance_id).toBe(executionId);
    await expect(
      page.getByRole("button", { name: "下载已封存 ZIP 产物", exact: true }),
    ).toHaveCount(0);
    const proposal = await read(
      request,
      `/planning-requests/${id}/change-proposals/${proposalId}`,
    );
    expect(proposal.allowed_actions["write.execute"].enabled).toBe(false);
    await testInfo.attach("unknown-original-effects-and-reconcile", {
      body: JSON.stringify({
        injection,
        beforeFacts,
        current,
        afterFacts,
        original_unchanged: true,
        copy_unchanged_after_reconcile: true,
      }),
      contentType: "application/json",
    });
    await page.screenshot({
      path: testInfo.outputPath("unknown-readonly-reconcile.png"),
      fullPage: true,
    });
  });

if (scenario === "revoke_during_execution")
  test("E2E-W11 在途执行后撤销保留已有文件并阻止后续派发", async ({
    page,
    request,
  }, testInfo) => {
    const { id, proposalId, executionId, before, note } = await prepareWrite(
      page,
      request,
    );
    await expect
      .poll(async () => {
        try {
          return JSON.parse(
            await readFile(`${workspace}/INJECTION.json`, "utf8"),
          ).execution_id;
        } catch {
          return null;
        }
      })
      .toBe(executionId);
    const copyPath = `${workspace}/executions/${executionId}/delivery/docs/guide.md`;
    expect(await readFile(copyPath, "utf8")).toContain(note);
    const path = `/planning-requests/${id}/change-executions/${executionId}`;
    const running = await read(request, path);
    expect(running.status).toBe("running");
    await page.goto(
      `http://127.0.0.1:8001/app/#/tasks/planning/${id}/write?proposal_id=${proposalId}&execution_id=${executionId}`,
    );
    await page.getByLabel("人工决定", { exact: true }).selectOption("revoke");
    await page
      .getByLabel("决定理由", { exact: true })
      .fill("实际文件动作已发生，现在撤销后续授权；不授权自动回滚已有文件。");
    const revokedResponse = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        response.url().endsWith("/approvals"),
    );
    await page
      .getByRole("button", { name: "记录精确批准或撤销", exact: true })
      .click();
    expect((await revokedResponse).status()).toBe(201);
    await writeFile(
      `${workspace}/RELEASE-HOLD`,
      "release after actual Web revocation",
    );
    await expect
      .poll(async () => (await read(request, path)).status)
      .toBe("failed");
    const stopped = await read(request, path);
    expect(stopped.error_code).toBe("CHANGE_APPROVAL_REVOKED");
    expect(stopped.validation_result).toBe("NOT_RUN");
    expect(stopped.artifact_id).toBeNull();
    expect(stopped.process_tree_quiesced).toBe(true);
    expect(await readFile(copyPath, "utf8")).toContain(note);
    expect(await readFile(`${fixture.repository}/docs/guide.md`, "utf8")).toBe(
      before,
    );
    const facts = dbOracle(executionId);
    expect(
      facts.executions[0].operations.map(
        (operation: { kind: string }) => operation.kind,
      ),
    ).toEqual(["prepare", "apply"]);
    expect(facts.runtime.slot_execution_instance_id).toBeNull();
    await testInfo.attach("inflight-revocation-does-not-undo-effects", {
      body: JSON.stringify({
        running,
        stopped,
        facts,
        original_unchanged: true,
        already_applied_copy_preserved: true,
      }),
      contentType: "application/json",
    });
  });

if (scenario === "read_only")
  test("E2E-W17 真实只读宿主拒绝业务写入且保留草稿", async ({
    page,
    request,
  }, testInfo) => {
    await login(page);
    const bootstrap = await read(request, "/ui/bootstrap");
    expect(
      bootstrap.profiles.every(
        (profile: { enabled: boolean }) => !profile.enabled,
      ),
    ).toBe(true);
    await page
      .getByLabel("项目名称", { exact: true })
      .fill("只读环境不应创建的项目");
    await page
      .getByLabel("服务器上的仓库路径", { exact: true })
      .fill(fixture.repository);
    const response = page.waitForResponse(
      (item) =>
        item.request().method() === "POST" && item.url().endsWith("/projects"),
    );
    await page.getByRole("button", { name: "登记项目", exact: true }).click();
    expect((await response).status()).toBe(409);
    await expect(page.getByRole("alert")).toContainText("PLANNING_READ_ONLY");
    await expect(page.getByLabel("项目名称", { exact: true })).toHaveValue(
      "只读环境不应创建的项目",
    );
    expect((await read(request, "/projects")).items).toEqual([]);
    const facts = dbOracle();
    expect(facts.project_count).toBe(0);
    expect(facts.executions).toEqual([]);
    await testInfo.attach("readonly-real-server-rejection", {
      body: JSON.stringify({ bootstrap, facts }),
      contentType: "application/json",
    });
  });
