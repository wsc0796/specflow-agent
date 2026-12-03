import { useState, type FormEvent } from "react";
import type { ApiClient } from "../api/client";
import { entityId, items, stringValue, type Entity } from "../api/types";
import {
  ActionButton,
  ActionFeedback,
  Details,
  Empty,
  ErrorNotice,
  Field,
  Panel,
  Status,
  useAction,
} from "../components";
import { useResource } from "../hooks";

export function ImprovementsPage({
  client,
  projectId,
}: {
  client: ApiClient;
  projectId: string;
}) {
  const projects = useResource<unknown>(client, "/projects");
  const [project, setProject] = useState(projectId);
  const [contextId, setContextId] = useState("");
  const [assetId, setAssetId] = useState("");
  const [generationId, setGenerationId] = useState("");
  const [proposalId, setProposalId] = useState("");
  const [generationBasis, setGenerationBasis] = useState<{
    task: Entity;
    asset: Entity;
  } | null>(null);
  const [operationBases, setOperationBases] = useState<Record<string, Entity>>(
    {},
  );
  const tasks = useResource<unknown>(
    client,
    project ? `/planning-requests?project_id=${project}` : null,
  );
  const context = useResource<Entity>(
    client,
    contextId ? `/planning-requests/${contextId}` : null,
    3000,
  );
  const assets = useResource<unknown>(
    client,
    project ? `/policy-versions?project_id=${project}` : null,
  );
  const proposals = useResource<unknown>(
    client,
    project ? `/improvement-proposals?project_id=${project}` : null,
    3000,
  );
  const generation = useResource<Entity>(
    client,
    generationId ? `/improvement-generations/${generationId}` : null,
    2000,
  );
  const proposal = useResource<Entity>(
    client,
    proposalId ? `/improvement-proposals/${proposalId}` : null,
    2500,
  );
  const evaluationId = stringValue(proposal.data?.latest_evaluation_id);
  const evaluation = useResource<unknown>(
    client,
    proposalId && evaluationId
      ? `/improvement-proposals/${proposalId}/evaluations/${evaluationId}`
      : null,
    2500,
  );
  const action = useAction();
  const asset = items(assets.data).find(
    (row) => stringValue(row.asset_id ?? row.id) === assetId,
  );
  const generationBasisChanged =
    generationBasis != null &&
    context.data != null &&
    asset != null &&
    (generationBasis.task.input_id !== context.data.input_id ||
      generationBasis.task.control_version !== context.data.control_version ||
      generationBasis.asset.version !== asset.version);
  const selectProposal = (id: string) => {
    setProposalId(id);
    setOperationBases({});
  };
  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const task = generationBasis?.task ?? context.data;
    const boundAsset = generationBasis?.asset ?? asset;
    if (!task || !boundAsset) return;
    const values = new FormData(event.currentTarget);
    await action.run(
      () =>
        client.command<Entity>(
          "improvement.generate",
          { parent_kind: "project", parent_id: project, project_id: project },
          "/improvement-generations",
          {
            project_id: project,
            context_input_id: task.input_id,
            control_version: task.control_version,
            asset_id: boundAsset.asset_id ?? boundAsset.id,
            kind: boundAsset.kind ?? boundAsset.asset_type,
            expected_asset_version: boundAsset.version,
            allowed_feedback_refs: values.getAll("feedback"),
            objective: values.get("objective"),
          },
        ),
      (value) => {
        setGenerationId(stringValue(value.generation_id ?? value.id));
        setGenerationBasis(null);
      },
    );
  }
  async function operate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!proposal.data) return;
    const values = new FormData(event.currentTarget);
    const operation = String(values.get("operation"));
    const boundProposal = operationBases[operation] ?? proposal.data;
    const suffix = (
      {
        evaluate: "evaluations",
        approve: "approvals",
        activate: "activations",
        rollback: "rollbacks",
      } as Record<string, string>
    )[operation];
    const defaults =
      (
        boundProposal.command_defaults as
          Record<string, Record<string, unknown>> | undefined
      )?.[`improvement.${operation}`] ?? {};
    const body = {
      ...defaults,
      reason: values.get("reason"),
      ...(operation === "approve" ? { decision: values.get("decision") } : {}),
      ...(operation === "rollback"
        ? { previous_version: values.get("previous_version") }
        : {}),
    };
    await action.run(
      () =>
        client.command(
          `improvement.${operation}`,
          {
            parent_kind: "improvement",
            parent_id: proposalId,
            project_id: project,
          },
          `/improvement-proposals/${proposalId}/${suffix}`,
          body,
        ),
      () => {
        setOperationBases((current) => {
          const updated = { ...current };
          delete updated[operation];
          return updated;
        });
        proposal.refresh();
        proposals.refresh();
        assets.refresh();
      },
    );
  }
  const feedback = Array.isArray(context.data?.allowed_feedback_refs)
    ? context.data.allowed_feedback_refs
    : [];
  return (
    <>
      <h1>受控改进闭环</h1>
      <p>
        系统提出应用内 Prompt、Skill
        或策略修改，经独立回归和人工确认后激活。不会修改全局技能、工具或 Harness
        代码。
      </p>
      <Field label="项目">
        <select
          value={project}
          onChange={(e) => {
            setProject(e.target.value);
            setProposalId("");
            setAssetId("");
            setContextId("");
            setGenerationId("");
            setGenerationBasis(null);
            setOperationBases({});
          }}
        >
          <option value="">选择项目</option>
          {items(projects.data).map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </Field>
      <ActionFeedback state={action} />
      <div className="columns">
        <Panel title="请求系统提出修改">
          <ErrorNotice error={assets.error ?? tasks.error} />
          {generationBasisChanged && (
            <div className="notice attention" role="status">
              <p>
                上下文或资产版本已变化；生成草稿仍绑定原依据，不会静默改版本重发。
              </p>
              <button
                type="button"
                onClick={() => {
                  if (context.data && asset)
                    setGenerationBasis({ task: context.data, asset });
                }}
              >
                已核对反馈与资产，将当前依据用于下一次生成
              </button>
            </div>
          )}
          <form
            onSubmit={generate}
            onChangeCapture={() => {
              if (!generationBasis && context.data && asset)
                setGenerationBasis({ task: context.data, asset });
            }}
          >
            <Field label="当前需求与反馈上下文">
              <select
                value={contextId}
                onChange={(e) => {
                  setContextId(e.target.value);
                  setGenerationBasis(null);
                }}
                required
              >
                <option value="">选择规划任务</option>
                {items(tasks.data).map((t) => (
                  <option key={entityId(t)} value={entityId(t)}>
                    {stringValue(t.title ?? t.request ?? entityId(t))}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="本产品登记的版本资产">
              <select
                value={assetId}
                onChange={(e) => {
                  setAssetId(e.target.value);
                  setGenerationBasis(null);
                }}
                required
              >
                <option value="">选择 Prompt / Skill / 策略</option>
                {items(assets.data).map((a) => (
                  <option
                    key={stringValue(a.asset_id ?? a.id)}
                    value={stringValue(a.asset_id ?? a.id)}
                  >
                    {stringValue(a.name ?? a.asset_id ?? a.id)} ·{" "}
                    {stringValue(a.kind ?? a.asset_type)} · 版本 {a.version}
                  </option>
                ))}
              </select>
            </Field>
            <fieldset>
              <legend>允许用于生成的反馈</legend>
              {!feedback.length && (
                <p>服务端尚未提供可用反馈，不会读取隐藏评分材料。</p>
              )}
              {feedback.map((f, i) => {
                const id =
                  typeof f === "string" ? f : stringValue((f as Entity).id);
                return (
                  <label className="check" key={i}>
                    <input type="checkbox" name="feedback" value={id} />
                    {typeof f === "string"
                      ? f
                      : stringValue((f as Entity).label ?? id)}
                  </label>
                );
              })}
            </fieldset>
            <Field label="改进目标">
              <textarea name="objective" required rows={4} />
            </Field>
            <ActionButton
              resource={context.data}
              operation="improvement.generate"
              busy={action.busy}
              type="submit"
              disabled={!asset}
            >
              请求系统生成版本提案
            </ActionButton>
          </form>
          {generationId && (
            <>
              <ErrorNotice error={generation.error} />
              <Status
                value={generation.data?.job_status ?? generation.data?.status}
              />
              <Details
                value={generation.data}
                label="生成来源、原调用、预算与接受的提案"
              />
              {Array.isArray(generation.data?.proposal_ids) &&
                generation.data.proposal_ids.map((id) => (
                  <button
                    key={String(id)}
                    onClick={() => selectProposal(String(id))}
                  >
                    查看已生成提案
                  </button>
                ))}
            </>
          )}
        </Panel>
        <Panel title="提案与版本目录">
          <ErrorNotice error={proposals.error} />
          {!items(proposals.data).length && (
            <Empty>暂无提案。请先请求系统生成，不用手写成功记录替代。</Empty>
          )}
          {items(proposals.data).map((p) => (
            <button
              className="candidate-row"
              key={p.id}
              onClick={() => selectProposal(p.id ?? "")}
            >
              <span>{stringValue(p.title ?? p.objective ?? p.id)}</span>
              <Status value={p.status} />
            </button>
          ))}
          <Details value={assets.data} label="当前激活版本与全部历史" />
        </Panel>
      </div>
      {proposal.data && (
        <Panel title="差异、独立回归与人工决定">
          <Status value={proposal.data.status} />
          <pre className="diff">
            {stringValue(
              proposal.data.diff ??
                proposal.data.new_content ??
                "服务端尚未提供完整差异",
            )}
          </pre>
          <Details
            value={proposal.data}
            label="冻结资产版本、内容指纹及决定回执"
          />
          <ErrorNotice error={evaluation.error} />
          <Details
            value={evaluation.data ?? proposal.data.latest_evaluation}
            label="独立回归检查与证据（未评不算通过）"
          />
          {["evaluate", "approve", "activate", "rollback"].map((operation) => (
            <form
              className="record-card"
              key={`${proposalId}:${operation}`}
              onSubmit={operate}
              onChangeCapture={() => {
                if (!operationBases[operation] && proposal.data)
                  setOperationBases((current) => ({
                    ...current,
                    [operation]: proposal.data!,
                  }));
              }}
            >
              <input type="hidden" name="operation" value={operation} />
              <h3>
                {
                  (
                    {
                      evaluate: "运行固定独立回归",
                      approve: "记录人工批准或拒绝",
                      activate: "激活已批准版本",
                      rollback: "回滚到明确的历史版本",
                    } as Record<string, string>
                  )[operation]
                }
              </h3>
              {operationBases[operation] &&
                JSON.stringify(
                  (
                    operationBases[operation].command_defaults as
                      Record<string, unknown> | undefined
                  )?.[`improvement.${operation}`],
                ) !==
                  JSON.stringify(
                    (
                      proposal.data?.command_defaults as
                        Record<string, unknown> | undefined
                    )?.[`improvement.${operation}`],
                  ) && (
                  <div className="notice attention" role="status">
                    <p>批准、回归或激活依据已变化；原草稿仍绑定原版本。</p>
                    <button
                      type="button"
                      onClick={() => {
                        if (proposal.data)
                          setOperationBases((current) => ({
                            ...current,
                            [operation]: proposal.data!,
                          }));
                      }}
                    >
                      已核对最新回执，将当前绑定用于下一次操作
                    </button>
                  </div>
                )}
              {operation === "approve" && (
                <Field label="人工决定">
                  <select name="decision">
                    <option value="approve">批准精确提案与回归结果</option>
                    <option value="reject">拒绝</option>
                  </select>
                </Field>
              )}
              {operation === "rollback" && (
                <Field label="目标 previous version">
                  <select name="previous_version" required>
                    <option value="">选择历史版本</option>
                    {Array.isArray(proposal.data?.previous_versions) &&
                      proposal.data.previous_versions.map((v, i) => (
                        <option
                          key={i}
                          value={
                            typeof v === "object"
                              ? stringValue((v as Entity).version)
                              : stringValue(v)
                          }
                        >
                          {typeof v === "object"
                            ? stringValue(
                                (v as Entity).label ?? (v as Entity).version,
                              )
                            : stringValue(v)}
                        </option>
                      ))}
                  </select>
                </Field>
              )}
              <Field label="理由">
                <input name="reason" required />
              </Field>
              <ActionButton
                resource={proposal.data}
                operation={`improvement.${operation}`}
                busy={action.busy}
                type="submit"
              >
                {operation === "evaluate"
                  ? "启动独立回归"
                  : operation === "approve"
                    ? "记录此人工决定"
                    : operation === "activate"
                      ? "确认激活后续新输入版本"
                      : "确认创建回滚激活记录"}
              </ActionButton>
            </form>
          ))}
        </Panel>
      )}
    </>
  );
}
