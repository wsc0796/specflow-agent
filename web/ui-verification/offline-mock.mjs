import fs from "node:fs";
import path from "node:path";
import os from "node:os";
const logFile = path.join(
  process.env.SPECFLOW_UI_ARTIFACTS ??
    path.join(os.tmpdir(), "specflow-ios-ui"),
  "requests.jsonl",
);
fs.mkdirSync(path.dirname(logFile), { recursive: true });
export const task = {
  planning_id: "plan-demo",
  project_id: "project-demo",
  input_id: "input-demo-v1",
  control_version: 3,
  version: 3,
  phase: "awaiting_answers",
  title: "完善配置变更的审阅与恢复体验",
  request:
    "让配置变更的每一次决定都有明确依据，并能在中断后安全核对。保留原有权限、预算与未知结果保护。",
  objective: "梳理授权文档，形成可验证、可追溯的配置变更方案。",
  constraints: [
    "只分析本次授权仓库与文档。",
    "UNKNOWN 结果保留为待核实，禁止自动重发。",
  ],
  task_activities: {
    version: "task-activities.v1",
    activities: ["investigate", "plan_configuration_change"],
  },
  task_activity_confirmation: {
    receipt_id: "activity-demo",
    source: "control_api",
    actor_verified: false,
  },
  budget: {
    calls: 4,
    max_calls: 20,
    unknown_calls: 1,
    settled_micro_usd: 250000,
    reserved_micro_usd: 100000,
    max_cost_micro_usd: 2000000,
  },
  allowed_actions: {
    "planning.answers": { enabled: true, reason: null },
    "planning.revisions": { enabled: true, reason: null },
    "planning.pause": {
      enabled: false,
      reason: "当前等待答复，没有运行中的派发。",
    },
  },
};
const page = (items) => ({ items, next_cursor: null });
const project = {
  id: "project-demo",
  name: "SpecFlow · 配置工作台",
  status: "active",
};
const proposal = {
  proposal_id: "proposal-demo",
  proposal_hash: "b".repeat(64),
  version: 3,
  status: "pending",
  edits: [
    {
      path: "docs/configuration-guide.md",
      diff: "--- a/docs/configuration-guide.md\n+++ b/docs/configuration-guide.md\n@@ -1,3 +1,5 @@\n # 配置变更\n+先核对当前版本与审批对象。\n+未知结果只查询原命令回执，不自动重发。\n 保留原有权限与恢复约束。",
    },
  ],
  approvals: [],
  allowed_actions: {
    "write.approval": { enabled: true, reason: null },
    "write.execute": {
      enabled: false,
      reason: "尚无有效批准。审批与执行是两个独立动作。",
    },
  },
};
function createOfflineMock() {
  return {
    name: "specflow-isolated-offline",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        const url = new URL(req.url, "http://127.0.0.1");
        if (
          !url.pathname.startsWith("/api/") &&
          !url.pathname.startsWith("/__mock/")
        )
          return next();
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        const raw = Buffer.concat(chunks).toString();
        let body;
        try {
          body = raw ? JSON.parse(raw) : null;
        } catch {
          body = null;
        }
        const entry = {
          time: new Date().toISOString(),
          method: req.method,
          path: url.pathname,
          body,
          idempotency_key: req.headers["idempotency-key"] ?? null,
        };
        fs.appendFileSync(logFile, JSON.stringify(entry) + "\n");
        const send = (value, status = 200) => {
          res.statusCode = status;
          res.setHeader("Content-Type", "application/json; charset=utf-8");
          res.end(JSON.stringify(value));
        };
        if (url.pathname === "/__mock/identity")
          return send({ mode: "isolated-offline", forwards: false });
        if (url.pathname === "/__mock/requests")
          return send(
            fs
              .readFileSync(logFile, "utf8")
              .trim()
              .split("\n")
              .filter(Boolean)
              .map((x) => JSON.parse(x)),
          );
        const q = url.pathname.replace("/api/v1", "");
        if (req.method === "POST") {
          if (q === "/planning-requests") {
            return send({ ...task, planning_id: "plan-created" }, 201);
          }
          if (q === "/projects")
            return send({ ...project, id: "project-created" }, 201);
          if (
            q === "/planning-requests/plan-demo/answers" ||
            q === "/planning-requests/plan-created/answers"
          )
            return send({ status: "recorded", planning_id: q.split("/")[2] });
          if (
            /^\/planning-requests\/[^/]+\/change-proposals\/proposal-demo\/approvals$/.test(
              q,
            )
          )
            return send({ status: "recorded", proposal_id: "proposal-demo" });
          if (q === "/command-receipts/lookup")
            return send({
              receipt_state: "recorded",
              command_id: body.command_id,
              operation: body.operation,
              payload_fingerprint: body.payload_fingerprint,
              resource_refs: [{ kind: "planning", id: "plan-created" }],
              receipt: { status: "recorded" },
            });
          return send(
            {
              error: {
                code: "OFFLINE_MOCK_UNHANDLED",
                message: "隔离预览未实现此写入，不会转发到真实服务。",
              },
            },
            501,
          );
        }
        if (req.method !== "GET")
          return send(
            { error: { code: "OFFLINE_MOCK_METHOD", message: "不支持此方法" } },
            405,
          );
        if (q === "/ui/bootstrap")
          return send({
            execution_mode: "offline",
            profiles: [
              {
                id: "offline-planning",
                name: "离线配置分析",
                kind: "planning",
                enabled: true,
              },
              {
                id: "offline-review",
                name: "离线契约审阅",
                kind: "review",
                enabled: true,
              },
              {
                id: "offline-impact",
                name: "离线影响调查",
                kind: "impact",
                enabled: true,
              },
            ],
            capabilities: { review: true, impact: true },
          });
        if (q === "/projects")
          return send(
            page([
              project,
              {
                id: "project-long",
                name: "配置与权限边界验证 · 面向跨平台桌面和移动端的长名称测试项目",
                status: "ready",
              },
            ]),
          );
        if (q === "/projects/project-demo/source-options")
          return send({
            commits: ["a".repeat(40)],
            documents: [
              {
                id: "guide",
                label: "配置变更说明",
                value: {
                  source_id: "guide",
                  path: "docs/configuration-guide.md",
                },
              },
            ],
            authority_bindings: [],
            source_groups: [],
            ruleset_options: [],
            creation_defaults: { planning: {} },
          });
        if (
          [
            "/planning-requests",
            "/contract-reviews",
            "/contract-impact-discoveries",
          ].includes(q)
        )
          return send(
            page([
              {
                ...task,
                review_id:
                  q === "/contract-reviews" ? "review-demo" : undefined,
                discovery_id:
                  q === "/contract-impact-discoveries"
                    ? "impact-demo"
                    : undefined,
              },
            ]),
          );
        if (
          /^\/(planning-requests|contract-reviews|contract-impact-discoveries)\/[^/]+$/.test(
            q,
          )
        )
          return send({
            ...task,
            planning_id: q.split("/")[2],
            ...(q.includes("impact")
              ? {
                  planning_id: undefined,
                  discovery_id: "impact-demo",
                  catalog: {
                    catalog_hash: "c".repeat(64),
                    candidates: [
                      {
                        candidate_id: "impact-candidate-demo",
                        source_path:
                          "src/configuration/authorization-boundary.ts",
                        relation: "requires_review",
                        rationale:
                          "文档变更涉及授权边界说明，需要显式核对而非自动采用。",
                        unknowns: ["原有权限行为仍待核对。"],
                        source_refs: [],
                        suggested_checks: [
                          { behavior: "保留原访问权限与未知结果保护" },
                        ],
                      },
                    ],
                  },
                }
              : {}),
            ...(q.includes("reviews")
              ? { planning_id: undefined, review_id: "review-demo" }
              : {}),
          });
        const leaf = q.split("/").slice(3).join("/");
        if (leaf === "events")
          return send(
            page(
              Array.from({ length: 8 }, (_, i) => ({
                id: "event-" + i,
                type: [
                  "固定输入已确认",
                  "资料检索完成",
                  "等待必要答复",
                  "未知责任保留",
                ][i % 4],
                status: i === 3 ? "UNKNOWN" : i < 3 ? "completed" : "pending",
                sequence: i + 1,
                summary: "保持原命令身份与服务端业务事实一致。",
                source_path: "docs/configuration-guide.md",
              })),
            ),
          );
        if (leaf.startsWith("events/"))
          return send({
            id: leaf.split("/")[1],
            type: "source_checked",
            payload: {
              summary: "已核对授权范围内的配置说明。",
              reason: "原文与方案版本一致。",
            },
            status: "completed",
          });
        if (leaf === "questions")
          return send(
            page([
              {
                id: "question-demo",
                question_id: "question-demo",
                question_revision: 1,
                revision: 1,
                applicability: "open",
                answer_status: "unanswered",
                text: "本次是否只修改配置说明，保留现有访问权限？",
              },
            ]),
          );
        if (leaf === "plan" || leaf === "report")
          return send({
            id: "plan-version-demo",
            execution_status: "NOT_RUN",
            payload: {
              goal: task.objective,
              summary: "在固定输入与授权文档范围内形成审阅方案。",
              steps: [
                "先核对文档与来源版本。",
                "明确审批对象与精确差异。",
                "提交后只读查询原受理回执。",
              ],
              acceptance: [
                "权限保持不变，未知结果不显示成功。",
                "移动端可完整阅读审批依据。",
              ],
            },
          });
        if (leaf === "plans")
          return send(
            page([{ id: "plan-v1", revision: 1, input_id: "input-demo-v1" }]),
          );
        if (leaf === "change-proposals")
          return send({
            review_id: q.split("/")[2],
            origin_kind: "planning_plan",
            origin_id: "plan-version-demo",
            input_revision_id: "input-demo-v1",
            version: 3,
            candidate_ref: "candidate-demo",
            ready_work_items: [
              { id: "docs-change", title: "更新配置变更说明" },
            ],
            sources: [
              {
                source_id: "guide",
                path: "docs/configuration-guide.md",
                role: "documentation",
                body_hash: "a".repeat(64),
              },
            ],
            validation_profile_ids: ["documents-offline"],
            proposal_ids: ["proposal-demo"],
            allowed_actions: {
              "write.propose": { enabled: true, reason: null },
            },
          });
        if (leaf === "change-proposals/proposal-demo") return send(proposal);
        if (leaf === "change-sources/guide")
          return send({
            current_text: "# 配置变更\n保留原有权限与恢复约束。",
            input_revision_id: "input-demo-v1",
            body_hash: "a".repeat(64),
          });
        if (leaf === "directory")
          return send({
            level: "L0",
            items: [
              {
                source_id: "guide",
                path: "docs/configuration-guide.md",
                role: "documentation",
              },
            ],
          });
        if (["summaries", "background-jobs", "evidence"].includes(leaf))
          return send(page([]));
        if (q === "/projects/project-demo/knowledge")
          return send(
            page([
              {
                id: "memory-demo",
                entry_id: "memory-demo",
                text: "配置说明更新应保留原访问权限与原命令身份。",
                status: "pending",
              },
            ]),
          );
        if (q === "/projects/project-demo/knowledge/memory-demo")
          return send({
            id: "memory-demo",
            entry_id: "memory-demo",
            revision: 1,
            applicability: "本次为配置说明变更，且保留现有权限时适用。",
            source_refs: [],
            text: "配置说明更新应保留原访问权限与原命令身份。",
            status: "pending",
            version: 1,
            applicability_guard: {
              version: "activity-guard.v1",
              scope: "required",
              required_activities: ["plan_configuration_change"],
              remaining_conditions: ["核对当前输入的授权文档与原权限。"],
            },
            allowed_actions: {
              "knowledge.review": {
                enabled: false,
                reason: "隔离预览仅展示经验依据。",
              },
            },
          });
        if (q === "/projects/project-demo/project-rules")
          return send(
            page([
              {
                id: "rule-demo",
                text: "文档批准不等于实际权限配置执行授权。",
                status: "active",
              },
            ]),
          );
        if (q === "/policy-versions")
          return send(
            page([
              {
                id: "policy-demo",
                asset_id: "policy-demo",
                title: "配置说明规则",
                status: "active",
                version: 1,
              },
            ]),
          );
        if (q === "/improvement-proposals")
          return send(
            page([
              {
                id: "improvement-demo",
                proposal_id: "improvement-demo",
                title: "明确文档批准边界",
                status: "pending",
              },
            ]),
          );
        if (q === "/improvement-proposals/improvement-demo")
          return send({
            id: "improvement-demo",
            proposal_id: "improvement-demo",
            status: "pending",
            version: 1,
            diff: "- 批准变更\n+ 批准精确文档差异与验证范围",
            previous_versions: [
              { version: "policy-v1", label: "原配置说明规则 v1" },
            ],
            allowed_actions: {},
          });
        return send(
          {
            error: {
              code: "OFFLINE_MOCK_UNHANDLED",
              message: "隔离预览未登记此接口：" + q,
            },
          },
          501,
        );
      });
    },
  };
}

export function offlineMock() {
  const plugin = createOfflineMock();
  return { ...plugin, configurePreviewServer: plugin.configureServer };
}
