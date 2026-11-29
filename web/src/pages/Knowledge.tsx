import { useState, type FormEvent } from "react";
import type { ApiClient } from "../api/client";
import {
  actionPermission,
  activityLabels,
  entityId,
  items,
  stringValue,
  type ApplicabilityGuard,
  type Entity,
} from "../api/types";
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
import { EvidenceReadback } from "./Evidence";

const validGuard = (guard: ApplicabilityGuard | undefined): boolean =>
  guard?.version === "activity-guard.v1" &&
  ["required", "universal"].includes(stringValue(guard.scope)) &&
  Array.isArray(guard.required_activities) &&
  guard.required_activities.every(
    (activity) =>
      typeof activity === "string" && Object.hasOwn(activityLabels, activity),
  ) &&
  (guard.scope === "universal" || guard.required_activities.length > 0) &&
  Array.isArray(guard.remaining_conditions) &&
  guard.remaining_conditions.every(
    (condition) => typeof condition === "string",
  );

const bindingKeys = [
  "input_id",
  "input_hash",
  "control_version",
  "entry_revision",
  "candidate_hash",
  "review_receipt_id",
] as const;

export function KnowledgePage({
  client,
  projectId,
  context,
  entryId = "",
  revisionRequestId = "",
}: {
  client: ApiClient;
  projectId: string;
  context?: Entity;
  entryId?: string;
  revisionRequestId?: string;
}) {
  const projects = useResource<unknown>(client, "/projects");
  const [project, setProject] = useState(projectId);
  const [selected, setSelected] = useState(entryId);
  const [contextId, setContextId] = useState("");
  const [revisionRequest, setRevisionRequest] = useState(revisionRequestId);
  const [reviewBasis, setReviewBasis] = useState<Entity | null>(null);
  const [reviewDecision, setReviewDecision] = useState("approve");
  const [supplementBasis, setSupplementBasis] = useState<Entity | null>(null);
  const [supplementOperation, setSupplementOperation] = useState("confirm");
  const [correctionBasis, setCorrectionBasis] = useState<{
    entry: Entity;
    task: Entity;
  } | null>(null);
  const tasks = useResource<unknown>(
    client,
    project && !context ? `/planning-requests?project_id=${project}` : null,
  );
  const current = useResource<Entity>(
    client,
    contextId ? `/planning-requests/${contextId}` : null,
    3000,
  );
  const task = context ?? current.data;
  const applicabilityPath =
    task && entityId(task) && selected
      ? `/planning-requests/${entityId(task)}/knowledge/${selected}/applicability-confirmations`
      : null;
  const applicability = useResource<Entity>(client, applicabilityPath, 2500);
  const list = useResource<unknown>(
    client,
    project ? `/projects/${project}/knowledge` : null,
    3000,
  );
  const detail = useResource<Entity>(
    client,
    project && selected ? `/projects/${project}/knowledge/${selected}` : null,
    2500,
  );
  const rules = useResource<unknown>(
    client,
    project ? `/projects/${project}/project-rules` : null,
  );
  const revised = useResource<Entity>(
    client,
    revisionRequest && selected
      ? `/projects/${project}/knowledge/${selected}/revisions/${revisionRequest}`
      : null,
    2500,
  );
  const action = useAction();
  const supplementAction = useAction();
  const entry = detail.data;
  const reviewEntry = reviewBasis ?? entry;
  const guard = entry?.applicability_guard as ApplicabilityGuard | undefined;
  const reviewGuard = reviewEntry?.applicability_guard as
    ApplicabilityGuard | undefined;
  const supplement = supplementBasis ?? applicability.data;
  const assessment = applicability.data?.applicability_assessment as
    Entity | undefined;
  const supplementBasisChanged =
    supplementBasis != null &&
    applicability.data != null &&
    bindingKeys.some(
      (key) => supplementBasis[key] !== applicability.data?.[key],
    );
  const correctionEntry = correctionBasis?.entry ?? entry;
  const correctionTask = correctionBasis?.task ?? task;
  const reviewBasisChanged =
    reviewBasis != null &&
    entry != null &&
    (reviewBasis.revision !== entry.revision ||
      reviewBasis.candidate_hash !== entry.candidate_hash ||
      reviewBasis.source_fingerprint !== entry.source_fingerprint);
  const correctionBasisChanged =
    correctionBasis != null &&
    entry != null &&
    task != null &&
    (correctionBasis.entry.revision !== entry.revision ||
      correctionBasis.entry.candidate_hash !== entry.candidate_hash ||
      correctionBasis.task.input_id !== task.input_id ||
      correctionBasis.task.control_version !== task.control_version);
  async function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reviewEntry) return;
    const values = new FormData(event.currentTarget);
    if (
      values.get("decision") === "approve" &&
      (!validGuard(reviewGuard) ||
        values.get("confirmed_guard") !== "on" ||
        values.get("confirmed_text") !== "on" ||
        (reviewGuard?.scope === "universal" &&
          values.get("confirmed_universal") !== "on"))
    )
      return;
    await action.run(
      () =>
        client.command(
          "knowledge.review",
          {
            parent_kind: "knowledge",
            parent_id: selected,
            project_id: project,
          },
          `/projects/${project}/knowledge/${selected}/reviews`,
          {
            expected_revision: reviewEntry.revision,
            candidate_hash: reviewEntry.candidate_hash,
            source_fingerprint: reviewEntry.source_fingerprint,
            operation: values.get("decision"),
            reason: values.get("reason"),
            confirmed_applicability_guard:
              values.get("confirmed_guard") === "on",
            confirmed_original_text: values.get("confirmed_text") === "on",
            confirmed_universal: values.get("confirmed_universal") === "on",
          },
        ),
      () => {
        setReviewBasis(null);
        list.refresh();
        detail.refresh();
        applicability.refresh();
      },
    );
  }
  async function confirmApplicability(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !supplement ||
      !applicabilityPath ||
      !actionPermission(
        applicability.data,
        `knowledge.applicability.${supplementOperation}`,
      ).enabled
    )
      return;
    const values = new FormData(event.currentTarget);
    if (
      supplementOperation === "confirm" &&
      values.get("confirmed_remaining") !== "on"
    )
      return;
    await supplementAction.run(
      () =>
        client.command(
          `knowledge.applicability.${supplementOperation}`,
          {
            parent_kind: "knowledge",
            parent_id: selected,
            project_id: project,
            planning_id: task ? entityId(task) : undefined,
          },
          applicabilityPath,
          {
            expected_input_id: supplement.input_id,
            expected_control_version: supplement.control_version,
            expected_input_hash: supplement.input_hash,
            expected_revision: supplement.entry_revision,
            candidate_hash: supplement.candidate_hash,
            review_receipt_id: supplement.review_receipt_id,
            operation: supplementOperation,
            reason: values.get("reason"),
          },
        ),
      () => {
        setSupplementBasis(null);
        applicability.refresh();
      },
    );
  }
  async function revise(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!correctionEntry || !correctionTask) return;
    const values = new FormData(event.currentTarget);
    await action.run(
      () =>
        client.command<Entity>(
          "knowledge.revise",
          {
            parent_kind: "knowledge",
            parent_id: selected,
            project_id: project,
          },
          `/projects/${project}/knowledge/${selected}/revisions`,
          {
            expected_revision: correctionEntry.revision,
            candidate_hash: correctionEntry.candidate_hash,
            context_input_id: correctionTask.input_id,
            control_version: correctionTask.control_version,
            correction_text: values.get("correction"),
            source_receipts: correctionTask.source_receipts ?? [],
          },
        ),
      (value) => {
        setRevisionRequest(stringValue(value.revision_request_id));
        setCorrectionBasis(null);
        detail.refresh();
        list.refresh();
      },
    );
  }
  return (
    <>
      <h1>{context ? "项目记忆审阅" : "记忆与证据"}</h1>
      {!context && (
        <Field label="项目">
          <select
            value={project}
            onChange={(e) => {
              setProject(e.target.value);
              setSelected("");
              setContextId("");
              setRevisionRequest("");
              setReviewBasis(null);
              setCorrectionBasis(null);
              setSupplementBasis(null);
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
      )}
      <div className="columns">
        <Panel title="待审与历史候选">
          <ErrorNotice error={list.error} retry={list.refresh} />
          {!items(list.data).length && (
            <Empty>
              暂无候选。完成任务或提交真实纠正后，自动归纳结果会先进入待审。
            </Empty>
          )}
          {items(list.data).map((item) => (
            <button
              className="candidate-row"
              data-entry-id={item.id}
              key={item.id}
              onClick={() => {
                setSelected(item.id ?? "");
                setRevisionRequest("");
                setReviewBasis(null);
                setCorrectionBasis(null);
                setSupplementBasis(null);
              }}
            >
              <strong>{stringValue(item.text ?? item.title ?? item.id)}</strong>
              <span>
                <Status value={item.review_status ?? "pending_review"} />{" "}
                <Status value={item.status} />
              </span>
            </button>
          ))}
        </Panel>
        <Panel title="完整条件、来源与审阅">
          <ErrorNotice error={detail.error} retry={detail.refresh} />
          <ActionFeedback state={action} />
          {!entry ? (
            <Empty>选择一条候选，核对完整条件和来源后再作决定。</Empty>
          ) : (
            <>
              <h3>{stringValue(entry.text ?? entry.title)}</h3>
              <p className="notice">
                适用条件：{stringValue(entry.applicability)}
              </p>
              <Details
                value={guard}
                label="完整结构化适用条件（含全部剩余前提）"
              />
              {!validGuard(guard) && (
                <p className="notice attention" role="status">
                  旧候选缺少有效适用条件，或条件版本未知。保留历史；请通过下方修订流程补条件，生成新版本并重新审批后再新增采用。
                </p>
              )}
              <p>
                候选版本 {entry.revision}{" "}
                <Status value={entry.review_status ?? "pending_review"} />{" "}
                <Status value={entry.execution_status ?? "NOT_RUN"} />
              </p>
              <p>
                可供后续复用：
                {entry.reusable === true
                  ? "是，仍须核当前条件"
                  : `否：${stringValue(entry.approval_invalid_reason ?? entry.invalid_reason ?? "尚无有效人工确认")}`}
              </p>
              <Details
                value={entry.source_refs}
                label="查看原文出处、范围与来源版本"
              />
              <Details
                value={entry.origin_refs}
                label="自动提炼来源与纠正回执"
              />
              <EvidenceReadback
                references={entry.source_refs}
                originRequest={stringValue(entry.origin_request)}
              />
              <Details value={entry.counterexamples} label="反例与不适用情形" />
              <Details value={entry} label="查看服务端完整候选与批准回执" />
              {reviewBasisChanged && (
                <div className="notice attention" role="status">
                  <p>候选正文或来源版本已变化；审阅草稿仍绑定原精确版本。</p>
                  <button type="button" onClick={() => setReviewBasis(entry)}>
                    已重新核对全文与来源，将当前版本用于下一次审阅
                  </button>
                </div>
              )}
              {reviewBasisChanged && (
                <Details
                  value={reviewEntry}
                  label="查看审阅草稿绑定的原候选全文与条件"
                />
              )}
              <form
                key={`review:${selected}`}
                onSubmit={review}
                onChangeCapture={() => {
                  if (!reviewBasis && entry) setReviewBasis(entry);
                }}
              >
                <Field label="审阅决定">
                  <select
                    name="decision"
                    value={reviewDecision}
                    onChange={(event) => setReviewDecision(event.target.value)}
                  >
                    <option value="approve">确认精确版本可复用</option>
                    <option value="reject">拒绝此候选</option>
                    <option value="withdraw">撤回后续复用批准</option>
                  </select>
                </Field>
                <fieldset
                  key={`review-checks:${selected}:${reviewEntry?.candidate_hash}:${reviewEntry?.source_fingerprint}`}
                >
                  <legend>核对完整原文与候选条件</legend>
                  <label className="check">
                    <input
                      type="checkbox"
                      name="confirmed_text"
                      required={reviewDecision === "approve"}
                    />
                    我已核对完整原文、自然语言适用条件与不适用情形
                  </label>
                  <label className="check">
                    <input
                      type="checkbox"
                      name="confirmed_guard"
                      required={reviewDecision === "approve"}
                    />
                    我已确认结构化条件与原文对应，且未省略剩余前提
                  </label>
                  {reviewGuard?.scope === "universal" && (
                    <label className="check">
                      <input
                        type="checkbox"
                        name="confirmed_universal"
                        required={reviewDecision === "approve"}
                      />
                      我明确确认此候选在活动维度通用，其他前提仍须满足
                    </label>
                  )}
                </fieldset>
                <Field label="决定依据">
                  <textarea name="reason" required rows={3} />
                </Field>
                <p>
                  确认不代表实施成功，也不会发布正式项目规则。候选修订或来源改变后不能继承旧批准。
                </p>
                <ActionButton
                  resource={entry}
                  operation="knowledge.review"
                  busy={action.busy}
                  type="submit"
                  disabled={
                    !entry.candidate_hash ||
                    !entry.source_fingerprint ||
                    (reviewDecision === "approve" && !validGuard(reviewGuard))
                  }
                >
                  记录人工审阅决定
                </ActionButton>
              </form>
            </>
          )}
        </Panel>
      </div>
      {entry && (
        <Panel title="本次任务适用性与剩余条件确认">
          {!context && (
            <Field label="本次适用性与纠正所依据的当前任务">
              <select
                value={contextId}
                onChange={(event) => {
                  setContextId(event.target.value);
                  setSupplementBasis(null);
                }}
              >
                <option value="">选择当前规划任务</option>
                {items(tasks.data).map((item) => (
                  <option key={entityId(item)} value={entityId(item)}>
                    {stringValue(item.title ?? item.request ?? entityId(item))}
                  </option>
                ))}
              </select>
            </Field>
          )}
          {!task ? (
            <p>先选择本次任务，后端才会判断当前输入是否适用。</p>
          ) : (
            <>
              <ErrorNotice
                error={applicability.error}
                retry={applicability.refresh}
              />
              {applicability.loading && !applicability.data && (
                <p role="status">正在读取本次任务适用性…</p>
              )}
              {assessment && (
                <div className="notice" aria-label="后端本次适用性判定">
                  <p>
                    后端判定：
                    {(
                      {
                        match: "匹配",
                        mismatch: "不匹配",
                        unknown: "未知",
                      } as Record<string, string>
                    )[stringValue(assessment.status)] ?? "未知"}
                  </p>
                  {Array.isArray(assessment.gaps) &&
                    assessment.gaps.length > 0 && (
                      <ul>
                        {assessment.gaps.map((gap, index) => (
                          <li key={index}>{stringValue(gap)}</li>
                        ))}
                      </ul>
                    )}
                  {assessment.status === "mismatch" && (
                    <p>本次活动不满足条件，人工补充确认也不能覆盖不匹配。</p>
                  )}
                  {assessment.status === "unknown" && (
                    <p>
                      未知不默认采用。缺候选条件先修订；缺活动先建立新输入；只有允许的剩余前提可在此确认。
                    </p>
                  )}
                </div>
              )}
              <Details
                value={applicability.data}
                label="查看本次输入、候选、审批与补充确认回执"
              />
              {supplementBasisChanged && (
                <div className="notice attention" role="status">
                  <p>本次输入、候选或审批已变化；补充确认草稿仍绑定原版本。</p>
                  <Details
                    value={supplementBasis}
                    label="查看补充确认草稿的原绑定"
                  />
                  <button
                    type="button"
                    onClick={() => setSupplementBasis(applicability.data)}
                  >
                    已核对输入、条件与审批，使用当前绑定重新确认
                  </button>
                </div>
              )}
              <form
                key={`supplement:${selected}:${contextId}`}
                onSubmit={confirmApplicability}
                onChangeCapture={() => {
                  if (!supplementBasis && applicability.data)
                    setSupplementBasis(applicability.data);
                }}
              >
                <Field label="本次剩余条件操作">
                  <select
                    value={supplementOperation}
                    onChange={(event) =>
                      setSupplementOperation(event.target.value)
                    }
                  >
                    <option value="confirm">确认本次输入的剩余前提</option>
                    <option value="withdraw">撤回本次补充确认</option>
                  </select>
                </Field>
                {supplementOperation === "confirm" && (
                  <label
                    className="check"
                    key={`remaining:${bindingKeys.map((key) => stringValue(supplement?.[key])).join(":")}`}
                  >
                    <input
                      type="checkbox"
                      name="confirmed_remaining"
                      required
                    />
                    我已核实完整剩余条件在本次冻结输入中成立
                  </label>
                )}
                <Field label="本次条件确认或撤回的理由">
                  <textarea name="reason" required rows={3} />
                </Field>
                <p>
                  此确认仅绑定当前任务输入、候选版本与审批，不继承到新输入；可撤回，也不授予执行修改权限。控制端准入不等于自然人身份认证。
                </p>
                <ActionButton
                  resource={applicability.data}
                  operation={`knowledge.applicability.${supplementOperation}`}
                  busy={supplementAction.busy}
                  type="submit"
                  disabled={
                    !supplement?.input_hash || !supplement?.review_receipt_id
                  }
                >
                  {supplementOperation === "confirm"
                    ? "记录本次剩余条件确认"
                    : "撤回本次剩余条件确认"}
                </ActionButton>
              </form>
              <ActionFeedback state={supplementAction} />
            </>
          )}
        </Panel>
      )}
      {entry && (
        <Panel title="请求生成修订候选">
          {correctionBasisChanged && (
            <div className="notice attention" role="status">
              <p>候选或纠正上下文已变化，原纠正草稿保留，不自动更新绑定。</p>
              <button
                type="button"
                onClick={() => {
                  if (entry && task) setCorrectionBasis({ entry, task });
                }}
              >
                已比较差异，将当前依据用于下一次纠正
              </button>
            </div>
          )}
          <form
            key={`correction:${selected}`}
            onSubmit={revise}
            onChangeCapture={() => {
              if (!correctionBasis && entry && task)
                setCorrectionBasis({ entry, task });
            }}
          >
            <Field label="需要纠正什么、为什么">
              <textarea name="correction" rows={4} required />
            </Field>
            <p>
              原候选与批准历史保留，服务端将登记不可变纠正来源；新候选生成后重新待审，失败或
              UNKNOWN 不会伪造新对象。
            </p>
            {!validGuard(guard) && (
              <p>
                请在纠正中补全所需活动、与原文对应的完整条件及剩余前提。新版本需重新审批，旧摘要和旧批准保持原样。
              </p>
            )}
            <ActionButton
              resource={entry}
              operation="knowledge.revise"
              busy={action.busy}
              type="submit"
              disabled={!task?.input_id}
            >
              提交纠正并请求新候选
            </ActionButton>
          </form>
          {revisionRequest && (
            <>
              <ErrorNotice error={revised.error} />
              {revised.data && (
                <div className="notice" aria-label="修订候选的实际生成状态">
                  <p>
                    修订请求：<code>{revisionRequest}</code>
                  </p>
                  <p>
                    生成状态：
                    <Status value={revised.data.status} /> 物化状态：
                    <Status value={revised.data.materialization_status} />
                  </p>
                  {revised.data.call_remote_outcome != null && (
                    <p>
                      远端结果：
                      <Status value={revised.data.call_remote_outcome} />
                    </p>
                  )}
                  {revised.data.call_id != null && (
                    <p>
                      原调用：<code>{stringValue(revised.data.call_id)}</code>
                    </p>
                  )}
                  {revised.data.step_id != null && (
                    <p>
                      原步骤：<code>{stringValue(revised.data.step_id)}</code>
                    </p>
                  )}
                  {revised.data.blocked_reason != null && (
                    <p>{stringValue(revised.data.blocked_reason)}</p>
                  )}
                </div>
              )}
              <Details
                value={revised.data}
                label="查看修订请求、调用与新候选引用"
              />
              {revised.data?.new_entry_id != null && (
                <button
                  onClick={() => {
                    setSelected(stringValue(revised.data?.new_entry_id));
                    setRevisionRequest("");
                    setReviewBasis(null);
                    setCorrectionBasis(null);
                    setSupplementBasis(null);
                  }}
                >
                  审阅新候选
                </button>
              )}
            </>
          )}
        </Panel>
      )}
      <Panel title="正式项目规则（独立于经验批准）">
        <ErrorNotice error={rules.error} />
        <Details value={rules.data} label="查看有效规则与历史效力" />
        <p>经验确认、拒绝、撤回均不会隐式变更正式规则。</p>
      </Panel>
    </>
  );
}
