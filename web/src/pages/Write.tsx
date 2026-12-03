import { useState, type FormEvent } from "react";
import type { ApiClient } from "../api/client";
import { stringValue, type Entity, type TaskKind } from "../api/types";
import {
  ActionButton,
  ActionFeedback,
  Details,
  Empty,
  ErrorNotice,
  Field,
  Panel,
  ReviewDialog,
  Status,
  useAction,
} from "../components";
import { useResource } from "../hooks";

interface WriteOptions extends Entity {
  review_id: string;
  origin_kind: "contract_report" | "planning_plan";
  origin_id: string;
  input_revision_id: string;
  version: number;
  candidate_ref: string;
  ready_work_items: Array<{ id: string; title: string }>;
  sources: Array<{
    source_id: string;
    path: string;
    role: string;
    body_hash: string;
  }>;
  validation_profile_ids: string[];
  proposal_ids: string[];
}
interface EditDraft {
  action: "replace" | "create";
  source_id: string;
  path: string;
  role: "documentation" | "example";
  new_text: string;
}
const blankEdit = (): EditDraft => ({
  action: "replace",
  source_id: "",
  path: "",
  role: "documentation",
  new_text: "",
});

export function WritePane({
  client,
  task,
  kind,
  base,
  refreshTask,
}: {
  client: ApiClient;
  task: Entity;
  kind: TaskKind;
  base: string;
  refreshTask: () => void;
}) {
  const options = useResource<WriteOptions>(
    client,
    kind !== "impact" ? `${base}/change-proposals` : null,
    3000,
  );
  const recovery = new URL(
    location.hash.replace(/^#/, "") || "/",
    location.origin,
  ).searchParams;
  const [selected, setSelected] = useState(recovery.get("proposal_id") ?? "");
  const [executionId, setExecutionId] = useState(
    recovery.get("execution_id") ?? "",
  );
  const [edits, setEdits] = useState<EditDraft[]>([blankEdit()]);
  const [sourcePreviews, setSourcePreviews] = useState<Record<string, Entity>>(
    {},
  );
  const proposal = useResource<Entity>(
    client,
    selected ? `${base}/change-proposals/${selected}` : null,
    2000,
  );
  const execution = useResource<Entity>(
    client,
    executionId ? `${base}/change-executions/${executionId}` : null,
    2000,
  );
  const action = useAction();
  const opt = options.data;
  const [editBasis, setEditBasis] = useState<WriteOptions | null>(null);
  const draftOptions = editBasis ?? opt;
  const editBasisChanged =
    editBasis != null &&
    opt != null &&
    (editBasis.version !== opt.version ||
      editBasis.input_revision_id !== opt.input_revision_id ||
      editBasis.origin_id !== opt.origin_id);
  const detail = proposal.data;
  const scope = {
    parent_kind:
      kind === "planning" ? ("planning" as const) : ("review" as const),
    parent_id: stringValue(task.planning_id ?? task.review_id ?? task.id),
    project_id: task.project_id,
  };
  const updateEdit = (index: number, patch: Partial<EditDraft>) =>
    setEdits((current) =>
      current.map((edit, i) => (i === index ? { ...edit, ...patch } : edit)),
    );
  const refreshed = () => {
    proposal.refresh();
    options.refresh();
    refreshTask();
  };

  async function propose(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draftOptions) return;
    const form = new FormData(event.currentTarget);
    const body = {
      expected_version: draftOptions.version,
      input_revision_id: draftOptions.input_revision_id,
      ...(draftOptions.origin_kind === "planning_plan"
        ? { plan_id: draftOptions.origin_id }
        : { report_revision_id: draftOptions.origin_id }),
      candidate: {
        candidate_ref: draftOptions.candidate_ref,
        work_item_refs: form.getAll("work"),
        rationale: form.get("reason"),
        validation_profile_id: form.get("profile"),
        edits: edits.map((edit) =>
          edit.action === "replace"
            ? {
                op: "replace",
                source_id: edit.source_id,
                new_text: edit.new_text,
              }
            : {
                op: "create",
                path: edit.path,
                role: edit.role,
                new_text: edit.new_text,
              },
        ),
      },
    };
    await action.run(
      () =>
        client.command<Entity>(
          "write.propose",
          scope,
          `${base}/change-proposals`,
          body,
        ),
      (value) => {
        setSelected(stringValue(value.proposal_id ?? value.id));
        setEditBasis(null);
        refreshed();
      },
    );
  }
  async function approval(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!detail || !opt) return;
    const form = new FormData(event.currentTarget);
    await action.run(
      () =>
        client.command(
          "write.approval",
          scope,
          `${base}/change-proposals/${selected}/approvals`,
          {
            expected_version: detail.version ?? opt.version,
            operation: form.get("decision"),
            proposal_hash: detail.proposal_hash,
            reason: form.get("reason"),
            actor_label: form.get("actor"),
            ...(form.get("decision") === "approve"
              ? {
                  execute_validation: form.get("validation") === "on",
                  expires_at: new Date(
                    Date.now() + Number(form.get("seconds")) * 1000,
                  ).toISOString(),
                }
              : {}),
          },
        ),
      refreshed,
    );
  }
  async function execute() {
    if (!detail || !opt) return;
    const approvals = Array.isArray(detail.approvals)
      ? (detail.approvals as Entity[])
      : [];
    await action.run(
      () =>
        client.command<Entity>(
          "write.execute",
          scope,
          `${base}/change-executions`,
          {
            expected_version: detail.version ?? opt.version,
            proposal_id: selected,
            approval_id: approvals.at(-1)?.approval_id,
          },
        ),
      (value) => {
        setExecutionId(stringValue(value.execution_id ?? value.id));
        refreshed();
      },
    );
  }
  async function reconcile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!opt) return;
    const form = new FormData(event.currentTarget);
    await action.run(
      () =>
        client.command(
          "write.reconcile",
          scope,
          `${base}/change-executions/${executionId}/reconcile`,
          {
            expected_version: execution.data?.version ?? opt.version,
            reason: form.get("reason"),
          },
        ),
      () => {
        execution.refresh();
        options.refresh();
        refreshTask();
      },
    );
  }
  async function readSource(sourceId: string) {
    await action.run(
      () =>
        client.get<Entity>(
          `${base}/change-sources/${encodeURIComponent(sourceId)}`,
        ),
      (value) => {
        setSourcePreviews((current) => ({ ...current, [sourceId]: value }));
      },
    );
  }
  if (kind === "impact")
    return (
      <Panel title="条件写入">
        <Empty>
          影响调查本身不执行文件变更，请先显式采用并进入对应审阅任务。
        </Empty>
      </Panel>
    );
  return (
    <>
      <h2>授权文档与示例写入</h2>
      <p>
        只在隔离副本内执行明确批准的文档/示例变更；原仓库保持不变。不是实际组权限配置执行器。
      </p>
      <ErrorNotice error={options.error} retry={options.refresh} />
      <ActionFeedback state={action} />
      <Panel title="创建真实变更提议">
        {editBasisChanged && (
          <div className="notice attention" role="status">
            <p>
              提议草稿仍绑定原方案与原资料版本。服务端依据已变化，不能自动改用新版本重发。
            </p>
            <button type="button" onClick={() => setEditBasis(opt)}>
              已核对来源与diff，将当前依据用于下一次明确提议
            </button>
          </div>
        )}
        {!draftOptions ? (
          <Empty>正在读取可提议的任务、资料与验证配置。</Empty>
        ) : (
          <form
            onSubmit={propose}
            onChangeCapture={() => {
              if (!editBasis && opt) setEditBasis(opt);
            }}
          >
            <fieldset>
              <legend>本次已ready的任务</legend>
              {!draftOptions.ready_work_items.length && (
                <Empty>尚无ready文档任务，不会凭空创建写入授权。</Empty>
              )}
              {draftOptions.ready_work_items.map((item) => (
                <label className="check" key={item.id}>
                  <input type="checkbox" name="work" value={item.id} />
                  {item.title}
                </label>
              ))}
            </fieldset>
            {edits.map((edit, index) => {
              const preview = sourcePreviews[edit.source_id];
              const source = draftOptions.sources.find(
                (value) => value.source_id === edit.source_id,
              );
              const previewCurrent =
                preview?.input_revision_id === draftOptions.input_revision_id &&
                preview?.body_hash === source?.body_hash;
              return (
                <fieldset key={index}>
                  <legend>文件变更 {index + 1}</legend>
                  <Field label="变更方式">
                    <select
                      value={edit.action}
                      onChange={(event) =>
                        updateEdit(index, {
                          action: event.target.value as EditDraft["action"],
                        })
                      }
                    >
                      <option value="replace">替换已授权文件</option>
                      <option value="create">创建允许范围内的新文件</option>
                    </select>
                  </Field>
                  {edit.action === "replace" ? (
                    <>
                      <Field label="已授权来源">
                        <select
                          required
                          value={edit.source_id}
                          onChange={(event) =>
                            updateEdit(index, { source_id: event.target.value })
                          }
                        >
                          <option value="">选择真实来源</option>
                          {draftOptions.sources.map((value) => (
                            <option
                              key={value.source_id}
                              value={value.source_id}
                            >
                              {value.path}（{value.role}）
                            </option>
                          ))}
                        </select>
                      </Field>
                      <button
                        type="button"
                        className="subtle"
                        disabled={!edit.source_id || action.busy}
                        onClick={() => void readSource(edit.source_id)}
                      >
                        查看当前固定原文
                      </button>
                      {preview && (
                        <>
                          <pre className="diff">
                            {stringValue(preview.current_text)}
                          </pre>
                          <button
                            type="button"
                            className="subtle"
                            disabled={!previewCurrent}
                            onClick={() =>
                              updateEdit(index, {
                                new_text: stringValue(preview.current_text),
                              })
                            }
                          >
                            用此原文替换编辑器内的本地草稿
                          </button>
                        </>
                      )}
                    </>
                  ) : (
                    <>
                      <Field label="新文件相对路径">
                        <input
                          required
                          value={edit.path}
                          onChange={(event) =>
                            updateEdit(index, { path: event.target.value })
                          }
                        />
                      </Field>
                      <Field label="文件用途">
                        <select
                          value={edit.role}
                          onChange={(event) =>
                            updateEdit(index, {
                              role: event.target.value as EditDraft["role"],
                            })
                          }
                        >
                          <option value="documentation">文档</option>
                          <option value="example">示例</option>
                        </select>
                      </Field>
                    </>
                  )}
                  <Field label="目标完整内容">
                    <textarea
                      rows={7}
                      value={edit.new_text}
                      onChange={(event) =>
                        updateEdit(index, { new_text: event.target.value })
                      }
                    />
                  </Field>
                  {edits.length > 1 && (
                    <button
                      type="button"
                      className="subtle"
                      onClick={() =>
                        setEdits((current) =>
                          current.filter((_, i) => i !== index),
                        )
                      }
                    >
                      移除此变更
                    </button>
                  )}
                </fieldset>
              );
            })}
            <button
              type="button"
              className="subtle"
              disabled={edits.length >= 10}
              onClick={() => setEdits((current) => [...current, blankEdit()])}
            >
              添加文件变更
            </button>
            <Field label="为什么需要这些修改">
              <textarea name="reason" required rows={3} />
            </Field>
            <Field label="宿主登记的验证配置">
              <select name="profile" required>
                <option value="">选择验证配置</option>
                {draftOptions.validation_profile_ids.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </Field>
            <ActionButton
              resource={opt}
              operation="write.propose"
              busy={action.busy}
              type="submit"
              disabled={!draftOptions.ready_work_items.length}
            >
              生成提议与完整差异
            </ActionButton>
          </form>
        )}
      </Panel>
      <Panel title="已有提议与完整diff">
        <select
          aria-label="选择变更提议"
          value={selected}
          onChange={(event) => {
            setSelected(event.target.value);
            setExecutionId("");
          }}
        >
          <option value="">选择提议</option>
          {opt?.proposal_ids.map((id) => (
            <option key={id} value={id}>
              {id}
            </option>
          ))}
        </select>
        <ErrorNotice error={proposal.error} />
        {detail && (
          <>
            <Status value={detail.status} />
            {Array.isArray(detail.edits) &&
              detail.edits.map((edit, index) => (
                <article className="record-card" key={index}>
                  <h3>{stringValue((edit as Entity).path)}</h3>
                  <pre className="diff">
                    {stringValue((edit as Entity).diff)}
                  </pre>
                </article>
              ))}
            <Details
              value={detail}
              label="绑定hash、策略、验证配置与批准历史"
            />
            <div className="review-callout">
              <div>
                <h3>先核对，再决定</h3>
                <p>审阅提议对象、版本与精确差异；授权和执行分开记录。</p>
              </div>
              <ReviewDialog title="精确审批依据" trigger="审阅本次批准依据">
                <p className="notice">
                  此处固定展示打开时的依据快照。关闭后请核对页面当前版本，再填写原审批表单。
                </p>
                <dl className="fact-grid">
                  <dt>提议对象</dt>
                  <dd>
                    <code>{selected}</code>
                  </dd>
                  <dt>版本</dt>
                  <dd>{stringValue(detail.version ?? opt?.version)}</dd>
                  <dt>绑定 hash</dt>
                  <dd>
                    <code>{stringValue(detail.proposal_hash)}</code>
                  </dd>
                  <dt>任务输入</dt>
                  <dd>
                    <code>{stringValue(opt?.input_revision_id)}</code>
                  </dd>
                </dl>
                <Details value={detail} label="完整依据、权限与批准历史" />
                {Array.isArray(detail.edits) &&
                  detail.edits.map((edit, index) => (
                    <article key={index}>
                      <h3>{stringValue((edit as Entity).path)}</h3>
                      <pre className="diff">
                        {stringValue((edit as Entity).diff)}
                      </pre>
                    </article>
                  ))}
                <p>
                  有效期与验证授权由下方原审批表单明确指定；本窗口不会提交操作。
                </p>
              </ReviewDialog>
            </div>
            <form onSubmit={approval}>
              <Field label="人工决定">
                <select name="decision">
                  <option value="approve">批准精确diff与本次验证</option>
                  <option value="revoke">撤销尚未执行的授权</option>
                </select>
              </Field>
              <Field label="操作标签（不是身份认证）">
                <input name="actor" required defaultValue="本地审阅者" />
              </Field>
              <Field label="决定理由">
                <textarea name="reason" required rows={2} />
              </Field>
              <Field label="授权有效秒数">
                <input
                  name="seconds"
                  type="number"
                  min={1}
                  max={604800}
                  defaultValue={86400}
                  required
                />
              </Field>
              <label className="check">
                <input name="validation" type="checkbox" />
                明确允许登记的验证过程（批准时必须勾选）
              </label>
              <ActionButton
                resource={detail}
                operation="write.approval"
                busy={action.busy}
                type="submit"
              >
                记录精确批准或撤销
              </ActionButton>
            </form>
            <ActionButton
              resource={detail}
              operation="write.execute"
              busy={action.busy}
              onClick={() => void execute()}
            >
              在隔离副本执行已批准提议
            </ActionButton>
            {detail.execution_id != null && (
              <button
                onClick={() => setExecutionId(stringValue(detail.execution_id))}
              >
                查看原执行结果
              </button>
            )}
          </>
        )}
      </Panel>
      {executionId && (
        <Panel title="执行、查证与验证封存">
          <ErrorNotice error={execution.error} />
          <Status value={execution.data?.status} />
          <Status value={execution.data?.validation_result} />
          <Details
            value={execution.data}
            label="逐文件事实、进程收尾与本次验证证据"
          />
          <form onSubmit={reconcile}>
            <Field label="查证原因">
              <input name="reason" required />
            </Field>
            <p>
              只读查证不会重新应用或重跑。未知结果不能直接标成失败，也不能通过新目录绕过原占用。
            </p>
            <ActionButton
              resource={execution.data}
              operation="write.reconcile"
              busy={action.busy}
              type="submit"
            >
              只读核对原执行事实
            </ActionButton>
          </form>
          {execution.data?.artifact_id != null && (
            <button
              onClick={() =>
                void action.run(() =>
                  client.download(
                    `/change-artifacts/${encodeURIComponent(stringValue(execution.data?.artifact_id))}`,
                    `specflow-${executionId}.zip`,
                  ),
                )
              }
            >
              下载已封存 ZIP 产物
            </button>
          )}
        </Panel>
      )}
    </>
  );
}
