import { useState, type FormEvent } from "react";
import type { ApiClient } from "../api/client";
import {
  answerPayload,
  answerableQuestion,
  revisionPayload,
  retryPayload,
} from "../api/commands";
import {
  activityLabels,
  entityId,
  items,
  planningVersion,
  stringValue,
  taskBase,
  taskActivities,
  type TaskActivity,
  type Entity,
  type Scope,
  type TaskKind,
} from "../api/types";
import {
  ActionButton,
  ActionFeedback,
  Details,
  Empty,
  ErrorNotice,
  Field,
  Panel,
  Loading,
  Pagination,
  Status,
  TextSections,
  useAction,
} from "../components";
import { usePage, useResource } from "../hooks";
import { KnowledgePage } from "./Knowledge";
import { WritePane } from "./Write";
import { ImpactPane } from "./Impact";
import { EvidenceReadback } from "./Evidence";
import { TaskActivitiesField } from "./TaskActivities";

export function TaskPage({
  client,
  kind,
  id,
  tab,
  features,
}: {
  client: ApiClient;
  kind: TaskKind;
  id: string;
  tab: string;
  features?: { write_execution: boolean; automatic_experience: boolean };
}) {
  const validKind = ["planning", "review", "impact"].includes(kind);
  const resource = useResource<Entity>(
    client,
    validKind ? `${taskBase(kind)}/${encodeURIComponent(id)}` : null,
    2000,
  );
  if (!validKind)
    return <ErrorNotice error={new Error("未知任务类型，请从项目列表选择")} />;
  const task = resource.data;
  const base = `${taskBase(kind)}/${id}`;
  const unavailable = (key: string) =>
    (key === "write" && features?.write_execution === false) ||
    (key === "memory" && features?.automatic_experience === false);
  return (
    <>
      <div className="page-heading">
        <h1>
          {kind === "planning"
            ? "需求规划"
            : kind === "review"
              ? "契约审阅"
              : "影响调查"}
        </h1>
        <Status value={task?.phase ?? task?.status} />
      </div>
      <p className="identity">
        任务 <code>{id}</code>{" "}
        {task?.input_id && (
          <>
            当前输入 <code>{task.input_id}</code>
          </>
        )}
      </p>
      <ErrorNotice error={resource.error} retry={resource.refresh} />
      {kind === "planning" && task && (
        <div className="notice" aria-label="当前输入冻结活动">
          {taskActivities(task.task_activities).length ? (
            <p>
              本次冻结活动：
              {taskActivities(task.task_activities)
                .map((activity) => activityLabels[activity])
                .join("、")}
            </p>
          ) : (
            <p>
              旧输入缺少有效活动确认。可继续调查和查阅历史；新增采用前，请在“修订与控制”确认活动并建立新输入。
            </p>
          )}
          <Details
            value={task.task_activity_confirmation}
            label="查看活动确认来源与回执"
          />
          <p>
            确认来源由控制端记录，actor_verified=false 不代表自然人身份认证。
          </p>
        </div>
      )}
      {resource.loading && !task && <Loading label="正在同步服务端状态…" />}
      <nav className="tabs" aria-label="任务页签">
        {(kind === "impact"
          ? [
              ["progress", "调查进度"],
              ["plan", "候选采用"],
              ["sources", "来源证据"],
            ]
          : [
              ["progress", "调查进度"],
              ["questions", "必要答复"],
              ["sources", "来源证据"],
              ["memory", "记忆与摘要"],
              ["plan", "方案与复核"],
              ["write", "条件写入"],
              ["control", "修订与控制"],
            ]
        )
          .filter(([key]) => !unavailable(key))
          .map(([key, label]) => (
            <a
              key={key}
              aria-current={tab === key ? "page" : undefined}
              href={`#/tasks/${kind}/${id}/${key}`}
            >
              {label}
            </a>
          ))}
      </nav>
      {task &&
        (unavailable(tab) ? (
          <p role="status">
            当前工作台未启用此功能，请使用调查、必要答复、来源证据或方案页签。
          </p>
        ) : tab === "questions" ? (
          <QuestionsPane
            client={client}
            task={task}
            kind={kind}
            base={base}
            refresh={resource.refresh}
          />
        ) : tab === "control" ? (
          <ControlPane
            client={client}
            task={task}
            kind={kind}
            base={base}
            refresh={resource.refresh}
          />
        ) : tab === "plan" ? (
          kind === "impact" ? (
            <ImpactPane
              client={client}
              task={task}
              base={base}
              refresh={resource.refresh}
            />
          ) : (
            <PlanPane client={client} task={task} kind={kind} base={base} />
          )
        ) : tab === "sources" ? (
          <SourcesPane client={client} task={task} kind={kind} base={base} />
        ) : tab === "memory" ? (
          <>
            <SummaryPane client={client} kind={kind} base={base} />
            <KnowledgePage
              client={client}
              projectId={task.project_id ?? ""}
              context={task}
            />
          </>
        ) : tab === "write" ? (
          <WritePane
            client={client}
            task={task}
            kind={kind}
            base={base}
            refreshTask={resource.refresh}
          />
        ) : (
          <ProgressPane client={client} task={task} kind={kind} base={base} />
        ))}
    </>
  );
}
function ProgressPane({
  client,
  task,
  kind,
  base,
}: {
  client: ApiClient;
  task: Entity;
  kind: TaskKind;
  base: string;
}) {
  const events = usePage(
    client,
    `${base}/events`,
    2500,
    kind === "planning" ? "after" : "cursor",
  );
  const [selectedEvent, setSelectedEvent] = useState("");
  return (
    <>
      <Panel title="当前义务与调查">
        <TextSections value={task} />
        {task.reason && <p>{task.reason}</p>}
        {task.error_code && <p className="notice error">{task.error_code}</p>}
        <BudgetFacts value={task.budget} />
        <Details value={task.budget} label="预算、已知用量与未知责任" />
        <Details value={task.allowed_actions} label="当前可用操作及禁用原因" />
      </Panel>
      {kind === "planning" && (
        <SummaryPane client={client} kind={kind} base={base} />
      )}
      {Array.isArray(task.memory_uses) && (
        <Panel title="本次输入的记忆采用与排除">
          {!task.memory_uses.length && (
            <Empty>
              当前输入尚无已记录的记忆采用或排除；项目中的可复用候选尚不等于本次已经采用。
            </Empty>
          )}
          {task.memory_uses.map((value, index) => {
            const use = value as Entity;
            return (
              <article
                className="record-card"
                key={`${stringValue(use.entry_id)}:${index}`}
              >
                <Status value={use.outcome} />
                <p>
                  经验条目 <code>{stringValue(use.entry_id)}</code>
                </p>
                <a
                  href={`#/knowledge?project_id=${task.project_id ?? ""}&entry_id=${encodeURIComponent(stringValue(use.entry_id))}`}
                >
                  审阅此经验的当前状态
                </a>
                <Details value={use} label="查看本次采用引用" />
              </article>
            );
          })}
          <p>这里保留本次调查的采用决定；经验后续撤回不会抹去历史采用记录。</p>
        </Panel>
      )}
      <Panel
        title="事件与历史"
        extra={<button onClick={events.refresh}>刷新事件</button>}
      >
        <ErrorNotice error={events.error} retry={events.refresh} />
        {!items(events.data).length && <Empty>暂无可显示的事件。</Empty>}
        {items(events.data).map((event, i) => (
          <article
            className="event"
            key={stringValue(event.event_id ?? event.id ?? i)}
          >
            <strong>
              {stringValue(
                event.type ?? event.event_type ?? event.kind ?? "事件",
              )}
            </strong>
            <Status value={event.status ?? event.outcome} />
            <button
              type="button"
              className="subtle"
              onClick={() =>
                setSelectedEvent(stringValue(event.event_id ?? event.id))
              }
            >
              展开事件详情与依据
            </button>
            <Details value={event} label="查看事件关联与来源" />
          </article>
        ))}
        <Pagination pager={events} label="事件" />
      </Panel>
      {selectedEvent && (
        <EventEvidencePane
          key={selectedEvent}
          client={client}
          base={base}
          eventId={selectedEvent}
          kind={kind}
          projectId={task.project_id ?? ""}
        />
      )}
    </>
  );
}
function EventEvidencePane({
  client,
  base,
  eventId,
  kind,
  projectId,
}: {
  client: ApiClient;
  base: string;
  eventId: string;
  kind: TaskKind;
  projectId: string;
}) {
  const detail = useResource<Entity>(
    client,
    `${base}/events/${encodeURIComponent(eventId)}`,
  );
  const payload =
    detail.data?.payload && typeof detail.data.payload === "object"
      ? (detail.data.payload as Entity)
      : null;
  const [evidenceId, setEvidenceId] = useState("");
  const evidence = useResource<Entity>(
    client,
    kind === "planning" && evidenceId
      ? `${base}/evidence/${encodeURIComponent(evidenceId)}`
      : null,
  );
  return (
    <Panel title="事件正文与证据回查">
      <ErrorNotice error={detail.error} retry={detail.refresh} />
      {detail.data && (
        <>
          <p>
            事件 <code>{eventId}</code>
          </p>
          <Status value={detail.data.event_type} />
          <Status value={detail.data.evidence_integrity} />
          {payload?.entry_id != null && (
            <p>
              经验条目{" "}
              <a
                href={`#/knowledge?project_id=${projectId}&entry_id=${encodeURIComponent(stringValue(payload.entry_id))}`}
              >
                {stringValue(payload.entry_id)}
              </a>
            </p>
          )}
          {payload?.outcome != null && <Status value={payload.outcome} />}
          {payload?.reason != null && (
            <p className="prose">{stringValue(payload.reason)}</p>
          )}
          {payload?.assessment != null && (
            <Details value={payload.assessment} label="本次适用条件判断" />
          )}
          {kind === "planning" &&
            Array.isArray(payload?.current_evidence_refs) &&
            payload.current_evidence_refs.map((ref, index) => (
              <button
                type="button"
                className="subtle"
                key={index}
                onClick={() => setEvidenceId(stringValue(ref))}
              >
                回查采用原文 {index + 1}
              </button>
            ))}
          <Details value={detail.data} label="查看已核对归属与完整事件正文" />
        </>
      )}
      <ErrorNotice error={evidence.error} />
      {evidence.data && <EvidenceReadback references={[evidence.data]} />}
    </Panel>
  );
}
function QuestionsPane({
  client,
  task,
  kind,
  base,
  refresh,
}: {
  client: ApiClient;
  task: Entity;
  kind: TaskKind;
  base: string;
  refresh: () => void;
}) {
  const questions = useResource<unknown>(client, `${base}/questions`, 3000);
  const action = useAction();
  const [draftBasis, setDraftBasis] = useState<{
    task: Entity;
    questions: Entity;
  } | null>(null);
  const basisTask = draftBasis?.task ?? task;
  const basisQuestions =
    draftBasis?.questions ?? ((questions.data ?? {}) as Entity);
  const rows = items(basisQuestions);
  const basisChanged =
    draftBasis != null &&
    (basisTask.input_id !== task.input_id ||
      basisTask.control_version !== task.control_version ||
      basisTask.version !== task.version);
  const [answerTypes, setAnswerTypes] = useState<Record<string, string>>({});
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const answers = rows
      .filter((q) =>
        answerableQuestion(kind === "planning" ? "planning" : "review", q),
      )
      .map((q) => ({
        question_id: stringValue(q.question_id ?? q.id),
        question_revision: Number(q.question_revision ?? q.revision),
        text: String(values.get(stringValue(q.question_id ?? q.id)) ?? ""),
        answer_type:
          answerTypes[stringValue(q.question_id ?? q.id)] ?? "clarify",
        option_id: String(
          values.get("option_" + stringValue(q.question_id ?? q.id)) ?? "",
        ),
      }));
    await action.run(
      () =>
        client.command(
          kind === "review" ? "review.resolutions" : `${kind}.answers`,
          {
            parent_kind: kind === "planning" ? "planning" : "review",
            parent_id: entityId(task),
            project_id: task.project_id,
          },
          `${base}/${kind === "planning" ? "answers" : "resolution-batches"}`,
          answerPayload(
            kind === "planning" ? "planning" : "review",
            basisTask,
            basisQuestions,
            answers,
          ),
        ),
      () => {
        setDraftBasis(null);
        questions.refresh();
        refresh();
      },
    );
  }
  return (
    <Panel title="必要问题与部分答复">
      <ErrorNotice error={questions.error} retry={questions.refresh} />
      <ActionFeedback state={action} />
      {basisChanged && (
        <div className="notice attention" role="status">
          <p>
            当前服务端依据已变化。草稿仍绑定原问题版本，不会自动改用新版本重发。
          </p>
          <button type="button" onClick={() => setDraftBasis(null)}>
            核对当前问题并将新依据用于下一次明确提交
          </button>
        </div>
      )}
      {!rows.length ? (
        <Empty>
          当前没有待回答的问题。请仍以服务端进度与阻塞状态判断是否完成。
        </Empty>
      ) : (
        <form
          onSubmit={submit}
          onChangeCapture={() => {
            if (!draftBasis)
              setDraftBasis({
                task,
                questions: (questions.data ?? {}) as Entity,
              });
          }}
        >
          {rows.map((q) => (
            <div
              className="record-card"
              key={stringValue(q.question_id ?? q.id)}
            >
              <Field
                label={stringValue(
                  q.text ?? q.question ?? q.prompt ?? q.title ?? q.id,
                )}
                hint={`问题版本 ${q.question_revision ?? q.revision ?? "未提供"}`}
              >
                <textarea
                  name={stringValue(q.question_id ?? q.id)}
                  rows={3}
                  maxLength={16000}
                  disabled={
                    !answerableQuestion(
                      kind === "planning" ? "planning" : "review",
                      q,
                    )
                  }
                />
              </Field>
              <Status value={q.applicability ?? q.answer_status} />
              {q.answer != null && (
                <Details value={q.answer} label="已保存的答复与效力" />
              )}
              {kind === "review" && q.answer_status !== "answered" && (
                <>
                  <Field label="答复方式">
                    <select
                      value={answerTypes[stringValue(q.id)] ?? "clarify"}
                      onChange={(event) =>
                        setAnswerTypes((current) => ({
                          ...current,
                          [stringValue(q.id)]: event.target.value,
                        }))
                      }
                    >
                      <option value="clarify">补充说明</option>
                      <option value="select">选择列出的政策选项</option>
                      <option value="mark_insufficient">标明仍缺证据</option>
                    </select>
                  </Field>
                  {answerTypes[stringValue(q.id)] === "select" && (
                    <Field label="政策选项">
                      <select name={"option_" + stringValue(q.id)}>
                        <option value="">选择选项</option>
                        {Array.isArray(q.options) &&
                          q.options.map((option, index) => (
                            <option
                              key={index}
                              value={stringValue((option as Entity).id)}
                            >
                              {stringValue(
                                (option as Entity).text ??
                                  (option as Entity).label ??
                                  (option as Entity).id,
                              )}
                            </option>
                          ))}
                      </select>
                    </Field>
                  )}
                </>
              )}
              <Details value={q} label="问题依据、后果与选项" />
            </div>
          ))}
          <ActionButton
            resource={task}
            operation={
              kind === "review" ? "review.resolutions" : `${kind}.answers`
            }
            busy={action.busy}
            type="submit"
            disabled={
              !rows.some((question) =>
                answerableQuestion(
                  kind === "planning" ? "planning" : "review",
                  question,
                ),
              )
            }
          >
            提交已填写的答复
          </ActionButton>
        </form>
      )}
    </Panel>
  );
}
export function ControlPane({
  client,
  task,
  kind,
  base,
  refresh,
}: {
  client: ApiClient;
  task: Entity;
  kind: TaskKind;
  base: string;
  refresh: () => void;
}) {
  const action = useAction();
  const [draftBasis, setDraftBasis] = useState(task);
  const [activities, setActivities] = useState<TaskActivity[]>(() =>
    taskActivities(task.task_activities),
  );
  const [activitiesConfirmed, setActivitiesConfirmed] = useState(false);
  const basisChanged =
    draftBasis.input_id !== task.input_id ||
    draftBasis.control_version !== task.control_version ||
    draftBasis.version !== task.version;
  const [control, setControl] = useState("pause");
  const [retryMode, setRetryMode] = useState<"fresh" | "reuse_completed">(
    "fresh",
  );
  const scope: Scope = {
    parent_kind: kind === "planning" ? "planning" : "review",
    parent_id: entityId(task),
    project_id: task.project_id,
  };
  const versions =
    kind === "planning"
      ? planningVersion(draftBasis)
      : { expected_version: draftBasis.version };
  async function revise(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (kind === "planning" && (!activities.length || !activitiesConfirmed))
      return;
    const values = new FormData(event.currentTarget);
    await action.run(
      () =>
        client.command(
          `${kind}.revisions`,
          scope,
          `${base}/revisions`,
          revisionPayload(
            kind === "planning" ? "planning" : "review",
            draftBasis,
            String(values.get("request") ?? ""),
            String(values.get("reason") ?? ""),
            kind === "planning" ? activities : undefined,
          ),
        ),
      refresh,
    );
  }
  async function operate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    await action.run(
      () =>
        kind === "review"
          ? client.command(
              "review.retry",
              scope,
              `${base}/retries`,
              retryPayload(
                draftBasis,
                retryMode,
                String(values.get("reason") ?? ""),
                String(values.get("fallback") ?? "stop") as
                  "stop" | "restart_fresh",
              ),
            )
          : client.command(`${kind}.${control}`, scope, `${base}/${control}`, {
              ...versions,
              reason: values.get("reason"),
            }),
      refresh,
    );
  }
  return (
    <>
      <ActionFeedback state={action} />
      {basisChanged && (
        <div className="notice attention" role="status">
          <p>服务端依据已变化；正文草稿保留，当前操作仍绑定原版本。</p>
          <Details
            value={{
              draft: {
                input_id: draftBasis.input_id,
                control_version: draftBasis.control_version,
                version: draftBasis.version,
              },
              current: {
                input_id: task.input_id,
                control_version: task.control_version,
                version: task.version,
              },
            }}
            label="比较原草稿与当前版本"
          />
          <button
            type="button"
            onClick={() => {
              setDraftBasis(task);
              setActivitiesConfirmed(false);
            }}
          >
            已核对差异，将当前版本用于下一次明确提交
          </button>
        </div>
      )}
      <Panel title="修订当前需求">
        <p>
          提交变化后，原义务须重新复核。取消编辑配置不授权删除既有组或撤权。
        </p>
        <form onSubmit={revise}>
          <Field label="修订后的完整需求">
            <textarea
              name="request"
              rows={5}
              required
              defaultValue={stringValue(task.request)}
              onChange={() => setActivitiesConfirmed(false)}
            />
          </Field>
          <Field label="变化原因">
            <textarea name="reason" rows={2} required />
          </Field>
          {kind === "planning" && (
            <TaskActivitiesField
              activities={activities}
              onChange={setActivities}
              confirmed={activitiesConfirmed}
              onConfirm={setActivitiesConfirmed}
            />
          )}
          <ActionButton
            resource={task}
            operation={`${kind}.revisions`}
            busy={action.busy}
            type="submit"
            disabled={
              kind === "planning" &&
              (!activities.length || !activitiesConfirmed)
            }
          >
            提交需求修订
          </ActionButton>
        </form>
      </Panel>
      <Panel title="运行控制">
        <form onSubmit={operate}>
          <Field label="控制操作">
            {kind === "review" ? (
              <select
                value={retryMode}
                onChange={(event) =>
                  setRetryMode(
                    event.target.value as "fresh" | "reuse_completed",
                  )
                }
              >
                <option value="fresh">明确重新调查（fresh）</option>
                <option value="reuse_completed">复用合法完成前缀</option>
              </select>
            ) : (
              <select
                value={control}
                onChange={(e) => setControl(e.target.value)}
              >
                {["pause", "cancel", "resume", "restart"].map((v) => (
                  <option key={v} value={v}>
                    {
                      (
                        {
                          pause: "暂停后续派发",
                          cancel: "取消本次任务",
                          resume: "恢复原有执行",
                          restart: "明确重新开始",
                        } as Record<string, string>
                      )[v]
                    }
                  </option>
                ))}
              </select>
            )}
          </Field>
          {kind === "review" && retryMode === "reuse_completed" && (
            <Field label="无法安全复用时">
              <select name="fallback">
                <option value="stop">停止，保留原因</option>
                <option value="restart_fresh">明确允许退回fresh</option>
              </select>
            </Field>
          )}
          <Field label="操作原因">
            <input name="reason" required />
          </Field>
          <p className="notice">
            取消与停止等待不等于已撤销在途调用。UNKNOWN
            必须按原身份查证，不能通过重新开始绕过预算或未知结果。
          </p>
          <ActionButton
            resource={task}
            operation={
              kind === "review" ? "review.retry" : `${kind}.${control}`
            }
            busy={action.busy}
            type="submit"
          >
            确认此控制操作
          </ActionButton>
        </form>
        <Details value={task.allowed_actions} label="查看全部许可与禁用原因" />
      </Panel>
    </>
  );
}
function PlanPane({
  client,
  task,
  kind,
  base,
}: {
  client: ApiClient;
  task: Entity;
  kind: TaskKind;
  base: string;
}) {
  const plan = useResource<Entity>(
    client,
    kind === "impact"
      ? null
      : `${base}/${kind === "planning" ? "plan" : "report"}`,
    3000,
  );
  const versions = useResource<unknown>(
    client,
    kind === "planning" ? `${base}/plans` : null,
  );
  const [historical, setHistorical] = useState("");
  const old = useResource<Entity>(
    client,
    historical ? `${base}/plans/${encodeURIComponent(historical)}` : null,
  );
  const action = useAction();
  const shown = historical ? old.data : plan.data;
  return (
    <Panel title={historical ? "历史方案（不代表当前义务）" : "当前方案与复核"}>
      <ErrorNotice
        error={historical ? old.error : plan.error}
        retry={plan.refresh}
      />
      {kind === "impact" ? (
        <>
          <p>影响候选须明确采用后进入契约任务。</p>
          <Details value={task} label="查看影响候选与依据" />
        </>
      ) : (
        <>
          {kind === "planning" && (
            <Field label="方案版本">
              <select
                value={historical}
                onChange={(e) => setHistorical(e.target.value)}
              >
                <option value="">当前有效版本</option>
                {items(versions.data).map((v) => (
                  <option
                    key={v.id}
                    value={v.id}
                  >{`历史版本 ${v.revision}（${v.input_id}）`}</option>
                ))}
              </select>
            </Field>
          )}
          {!shown ? (
            <Empty>尚无可交付方案。请查看必要问题、阻塞与调查进度。</Empty>
          ) : (
            <>
              <Status
                value={
                  shown.execution_status ??
                  (shown.payload as Entity | undefined)?.execution_status ??
                  "NOT_RUN"
                }
              />
              <TextSections value={shown.payload ?? shown} />
              <Details value={shown} label="查看方案、review与证据引用" />
              <button
                onClick={() =>
                  void action.run(() =>
                    client.download(
                      `${base}/${kind === "planning" ? (historical ? `plans/${historical}` : "plan") : "report"}?format=markdown`,
                      `specflow-${entityId(task)}.md`,
                    ),
                  )
                }
              >
                下载当前显示的方案
              </button>
              <ActionFeedback state={action} />
            </>
          )}
        </>
      )}
    </Panel>
  );
}
function SourcesPane({
  client,
  task,
  kind,
  base,
}: {
  client: ApiClient;
  task: Entity;
  kind: TaskKind;
  base: string;
}) {
  const directory = useResource<unknown>(
    client,
    kind === "planning" ? `${base}/directory?level=L0` : null,
  );
  const [result, setResult] = useState<unknown>(null);
  const [evidenceId, setEvidenceId] = useState("");
  const acceptedEvidence = useResource<unknown>(
    client,
    kind === "planning" ? `${base}/evidence` : null,
    3000,
  );
  const action = useAction();
  const evidence = useResource<unknown>(
    client,
    evidenceId && kind === "planning"
      ? `${base}/evidence/${encodeURIComponent(evidenceId)}`
      : null,
  );
  const candidates =
    result &&
    typeof result === "object" &&
    Array.isArray((result as Entity).candidates)
      ? ((result as Entity).candidates as Entity[])
      : [];
  const [indexResult, setIndexResult] = useState<unknown>(null);
  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    await action.run(
      () =>
        client.query(`${base}/retrieval`, {
          tool: "retrieve",
          query: values.get("query"),
        }),
      setResult,
    );
  }
  return (
    <>
      <Panel title="授权资料目录">
        <ErrorNotice error={directory.error} retry={directory.refresh} />
        <Details
          value={directory.data ?? task.source_refs}
          label="查看固定资料目录与版本"
        />
      </Panel>
      {kind === "planning" && (
        <Panel title="检索与原文回查">
          <h3>当前任务已接受的原文</h3>
          <ErrorNotice
            error={acceptedEvidence.error}
            retry={acceptedEvidence.refresh}
          />
          {!items(acceptedEvidence.data).length && (
            <Empty>暂无已接受原文；检索片段不自动成为证据。</Empty>
          )}
          {items(acceptedEvidence.data).map((item, index) => (
            <button
              className="candidate-row"
              key={stringValue(item.evidence_id ?? index)}
              onClick={() => setEvidenceId(stringValue(item.evidence_id))}
            >
              <strong>{stringValue(item.path ?? item.evidence_id)}</strong>
              <span>
                原文行 {stringValue(item.start_line)}—
                {stringValue(item.end_line)} ·{" "}
                {stringValue(item.applicability ?? item.origin_input_id)}
              </span>
            </button>
          ))}
          <p>
            当前索引：
            <Status
              value={(task.retrieval_index as Entity | undefined)?.status}
            />
          </p>
          <div className="toolbar">
            <button
              disabled={action.busy}
              onClick={() =>
                void action.run(
                  () => client.query(`${base}/index-preview`, {}),
                  setIndexResult,
                )
              }
            >
              预览当前资料索引
            </button>
            <button
              disabled={action.busy}
              onClick={() =>
                void action.run(
                  () => client.query(`${base}/index`, {}),
                  setIndexResult,
                )
              }
            >
              明确构建当前输入索引
            </button>
          </div>
          {indexResult != null && (
            <Details value={indexResult} label="查看索引处理事实" />
          )}
          <form onSubmit={search}>
            <Field label="调查问题">
              <input name="query" required />
            </Field>
            <button disabled={action.busy}>检索候选</button>
          </form>
          <ActionFeedback state={action} />
          {candidates.map((candidate, index) => (
            <article
              className="record-card"
              key={stringValue(candidate.id ?? index)}
            >
              <h3>
                {stringValue(
                  candidate.path ?? candidate.source_id ?? "检索候选",
                )}
              </h3>
              <p className="prose">{stringValue(candidate.snippet)}</p>
              <p>
                来源类型：{stringValue(candidate.source_kind)}；范围{" "}
                {stringValue(candidate.start_line)}—
                {stringValue(candidate.end_line)}
              </p>
              <Status value={candidate.usage} />
              <Details value={candidate} label="查看候选完整来源与版本" />
              {candidate.evidence_id != null && (
                <button
                  type="button"
                  onClick={() =>
                    setEvidenceId(stringValue(candidate.evidence_id))
                  }
                >
                  回查此候选已授权原文
                </button>
              )}
              {candidate.source_kind === "candidate_memory" &&
                candidate.source_id != null && (
                  <a
                    href={`#/knowledge?project_id=${task.project_id ?? ""}&entry_id=${encodeURIComponent(stringValue(candidate.source_id))}`}
                  >
                    审阅此记忆的完整条件
                  </a>
                )}
            </article>
          ))}
          {result != null && (
            <Details value={result} label="查看真实检索响应（候选不是答案）" />
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              setEvidenceId(
                String(new FormData(e.currentTarget).get("evidence") ?? ""),
              );
            }}
          >
            <Field label="回查已授权证据编号">
              <input name="evidence" required />
            </Field>
            <button>读取原文</button>
          </form>
          <ErrorNotice error={evidence.error} />
          {evidence.data != null && (
            <EvidenceReadback references={[evidence.data]} />
          )}
          <Details value={evidence.data} label="查看原文与来源版本" />
          <p>在页面查看原文不等于模型已接受或实际请求已经包含该证据。</p>
        </Panel>
      )}
    </>
  );
}
export function SummaryPane({
  client,
  kind,
  base,
}: {
  client: ApiClient;
  kind: TaskKind;
  base: string;
}) {
  const summaries = useResource<unknown>(
    client,
    kind === "planning" ? `${base}/summaries` : null,
    3000,
  );
  const background = useResource<unknown>(
    client,
    kind === "planning" ? `${base}/background-jobs` : null,
    2000,
  );
  const [evidenceId, setEvidenceId] = useState("");
  const evidence = useResource<unknown>(
    client,
    evidenceId && kind === "planning"
      ? `${base}/evidence/${encodeURIComponent(evidenceId)}`
      : null,
  );
  if (kind !== "planning") return null;
  return (
    <Panel title="自动摘要与后台处理">
      <ErrorNotice
        error={background.error ?? summaries.error}
        retry={() => {
          summaries.refresh();
          background.refresh();
        }}
      />
      {!items(summaries.data).length && (
        <Empty>
          尚无摘要产物。未达到触发条件不等于已经压缩；生成失败与未知结果在下方单列。
        </Empty>
      )}
      {items(summaries.data).map((summary) => {
        const result =
          summary.result && typeof summary.result === "object"
            ? (summary.result as Entity)
            : summary;
        return (
          <article
            className="record-card"
            key={stringValue(summary.summary_id ?? summary.id)}
          >
            <Status value={summary.status} />
            <Status value={summary.applicability} />
            <RecoveryFacts value={summary} />
            <p className="prose">
              {stringValue(result.text ?? result.summary)}
            </p>
            <p className="identity">
              原输入{" "}
              <code>
                {stringValue(summary.origin_input ?? summary.input_id)}
              </code>{" "}
              · 父调查作业{" "}
              <code>
                {stringValue(summary.parent_job_id ?? summary.job_id)}
              </code>
            </p>
            <Details value={summary} label="覆盖范围、来源指纹与原文引用" />
            {Array.isArray(result.evidence_refs) &&
              result.evidence_refs.map((ref, index) => (
                <button
                  className="subtle"
                  key={index}
                  type="button"
                  onClick={() =>
                    setEvidenceId(
                      typeof ref === "string"
                        ? ref
                        : stringValue((ref as Entity).evidence_id),
                    )
                  }
                >
                  回查摘要原文 {index + 1}
                </button>
              ))}
          </article>
        );
      })}
      {evidenceId && (
        <>
          <ErrorNotice error={evidence.error} />
          <EvidenceReadback references={evidence.data ? [evidence.data] : []} />
        </>
      )}
      {items(background.data).map((job, i) => (
        <article
          className="event"
          key={stringValue(job.id ?? job.step_id ?? i)}
        >
          <strong>
            {job.kind === "summary_step" || job.purpose === "summary"
              ? "当前调查内摘要子步骤"
              : job.purpose === "memory_extraction"
                ? job.job_id != null
                  ? "经验提炼意图"
                  : "经验提炼作业"
                : job.purpose === "knowledge_revision"
                  ? "经验修订请求"
                  : job.purpose === "analysis"
                    ? "调查作业"
                    : stringValue(job.purpose ?? "后台任务")}
          </strong>
          <Status value={job.step_status ?? job.job_status ?? job.status} />
          <Status value={job.call_remote_outcome} />
          <RecoveryFacts value={job} />
          {job.blocked_reason != null && (
            <p className="notice attention">
              {stringValue(job.blocked_reason)}
            </p>
          )}
          <Details value={job} label="查看父任务、调用、预算与恢复事实" />
        </article>
      ))}
    </Panel>
  );
}

function RecoveryFacts({ value }: { value: Entity }) {
  const labels: Record<string, string> = {
    local_execution_status: "本地执行状态",
    parent_job_status: "父调查作业状态",
    call_status: "原调用状态",
    call_remote_outcome: "远端结果",
    local_io_state: "本地I/O收尾",
    call_id: "原调用",
    step_id: "原步骤",
  };
  return (
    <>
      <dl className="identity" aria-label="本地执行与远端结果">
        {Object.entries(labels)
          .filter(([key]) => value[key] != null)
          .map(([key, label]) => (
            <div key={key}>
              <dt>{label}</dt>
              <dd>
                <code>{stringValue(value[key])}</code>
              </dd>
            </div>
          ))}
      </dl>
      {value.call_remote_outcome === "unknown" && (
        <p className="notice attention">
          原调用远端结果未知，已登记的调用与占额仍保留；请按服务端允许的原身份查证或恢复。
        </p>
      )}
    </>
  );
}

function BudgetFacts({ value }: { value: unknown }) {
  if (!value || typeof value !== "object") return null;
  const budget = value as Entity;
  const ledger =
    budget.token_ledger && typeof budget.token_ledger === "object"
      ? (budget.token_ledger as Entity)
      : null;
  const output =
    ledger?.output_tokens && typeof ledger.output_tokens === "object"
      ? (ledger.output_tokens as Entity)
      : null;
  return (
    <dl className="identity" aria-label="已登记预算与未知责任">
      {typeof budget.model_calls === "number" && (
        <div>
          <dt>已登记模型调用数</dt>
          <dd>{budget.model_calls}</dd>
        </div>
      )}
      {typeof output?.unknown_calls === "number" && (
        <div>
          <dt>输出用量未知的调用数</dt>
          <dd>{output.unknown_calls}</dd>
        </div>
      )}
    </dl>
  );
}
