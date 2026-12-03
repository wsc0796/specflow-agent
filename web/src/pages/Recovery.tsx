import { useState } from "react";
import type { ApiClient, LookupResult } from "../api/client";
import type { ReceiptLookup } from "../api/types";
import { commandIdentity, type CommandRecord } from "../api/journal";

export function scopedRecoveryRoute(
  record: CommandRecord,
  lookup: ReceiptLookup,
): string | null {
  const { parent_kind: kind, parent_id: id } = record.scope;
  const validId = (value: unknown): value is string =>
    typeof value === "string" && /^[A-Za-z0-9_.:-]+$/.test(value);
  if (kind === "knowledge" && validId(id) && validId(record.scope.project_id)) {
    const receipt =
      lookup.receipt && typeof lookup.receipt === "object"
        ? (lookup.receipt as Record<string, unknown>)
        : {};
    const query = new URLSearchParams({
      project_id: record.scope.project_id,
      entry_id: id,
    });
    if (validId(receipt.revision_request_id))
      query.set("revision_request_id", receipt.revision_request_id);
    return `#/knowledge?${query}`;
  }
  if (
    !id ||
    !["planning", "review"].includes(kind) ||
    !/^[A-Za-z0-9_.:-]+$/.test(id)
  )
    return null;
  if (record.operation.startsWith("write.")) {
    const receipt =
      lookup.receipt && typeof lookup.receipt === "object"
        ? (lookup.receipt as Record<string, unknown>)
        : {};
    const query = new URLSearchParams();
    for (const field of ["proposal_id", "execution_id"])
      if (
        typeof receipt[field] === "string" &&
        /^[A-Za-z0-9_.:-]+$/.test(receipt[field])
      )
        query.set(field, receipt[field]);
    return `#/tasks/${kind}/${id}/write${query.size ? `?${query}` : ""}`;
  }
  return `#/tasks/${kind}/${id}`;
}

function resourceRoute(ref: unknown, operation: string): string | null {
  if (typeof ref === "string") {
    const match = ref.match(
      /^\/api\/v1\/(planning-requests|contract-reviews|contract-impact-discoveries)\/([A-Za-z0-9_.:-]+)$/,
    );
    if (match)
      return `#/tasks/${({ "planning-requests": "planning", "contract-reviews": "review", "contract-impact-discoveries": "impact" } as Record<string, string>)[match[1]]}/${match[2]}`;
    return null;
  }
  if (!ref || typeof ref !== "object") return null;
  const row = ref as Record<string, unknown>;
  const id =
    row.id ??
    row.resource_id ??
    row.planning_id ??
    row.review_id ??
    row.discovery_id;
  if (typeof id !== "string" || !/^[A-Za-z0-9_.:-]+$/.test(id)) return null;
  const kind = String(row.kind ?? row.resource_kind ?? operation.split(".")[0]);
  if (["planning", "planning_request"].includes(kind))
    return `#/tasks/planning/${id}`;
  if (["review", "contract_review"].includes(kind))
    return `#/tasks/review/${id}`;
  if (["impact", "impact_discovery"].includes(kind))
    return `#/tasks/impact/${id}`;
  return null;
}
import {
  ActionFeedback,
  Details,
  Empty,
  Panel,
  Status,
  useAction,
} from "../components";

export function RecoveryPage({ client }: { client: ApiClient }) {
  const [snapshot, setSnapshot] = useState(() => client.journal.snapshot());
  const records = snapshot.records;
  const [results, setResults] = useState<
    Record<string, { record: CommandRecord; result: LookupResult }>
  >({});
  const action = useAction();
  return (
    <>
      <h1>受理与恢复</h1>
      <p>
        这里仅保存非敏感操作身份与版本指纹。刷新后原正文已经丢失，不能自动重放；尚未找到受理记录也不能证明原请求未在途。
      </p>
      {snapshot.state === "restricted" && (
        <div className="notice attention" role="alert">
          <strong>恢复受限：已暂停新增和重试正文派发</strong>
          <p>{snapshot.reason}</p>
          <p>
            原存储未被覆盖。下方仅展示合法且无歧义的原身份，可查询回执或核对任务；查询完成不会自动解除限制。
          </p>
        </div>
      )}
      <p>
        记录仅属于当前标签页。缺失、删除、关闭或新开标签页都无法恢复原历史，也不提供跨标签页或全局防重保证。请从项目与任务核对服务端事实。
      </p>
      <Panel
        title="当前标签页的命令身份"
        extra={
          <button onClick={() => setSnapshot(client.journal.snapshot())}>
            刷新记录
          </button>
        }
      >
        <ActionFeedback state={action} />
        {!records.length && (
          <Empty>
            {snapshot.state === "restricted"
              ? "当前没有可安全识别的原命令。请从项目列表只读核对任务状态。"
              : "暂无命令记录。业务任务仍可从服务器项目列表查找。"}
          </Empty>
        )}
        {records.map((record) => (
          <article className="record-card" key={record.command_id}>
            <h3>
              {record.operation} <Status value={record.state} />
            </h3>
            <p>
              命令：<code>{record.command_id}</code>
            </p>
            <p>{record.created_at}</p>
            <button
              disabled={action.busy}
              onClick={() =>
                void action.run(
                  () => client.lookup(record),
                  (result) => {
                    setSnapshot(client.journal.snapshot());
                    setResults((current) => ({
                      ...current,
                      [commandIdentity(record)]: { record, result },
                    }));
                  },
                )
              }
            >
              查询原受理记录
            </button>
            {scopedRecoveryRoute(record, {
              receipt_state: "not_recorded",
              command_id: record.command_id,
              operation: record.operation,
              resource_refs: [],
            }) && (
              <a
                href={scopedRecoveryRoute(record, {
                  receipt_state: "not_recorded",
                  command_id: record.command_id,
                  operation: record.operation,
                  resource_refs: [],
                })!}
              >
                只读核对原对象
              </a>
            )}
          </article>
        ))}
      </Panel>
      {Object.keys(results).length > 0 && (
        <Panel title="本次查询已返回的服务端证据">
          <p>
            以下保留本页面内查询时的原身份与已返回结果；当前日志进一步受损也不会抹去这些证据，不因此解除派发限制。
          </p>
          {Object.entries(results).map(([identity, { record, result }]) => (
            <article className="notice" key={identity}>
              <p>
                原查询命令：<code>{record.command_id}</code>（{record.operation}
                ）
              </p>
              <strong>
                {result.receipt_state === "recorded"
                  ? "已找到原受理记录；继续核对对应业务状态"
                  : "暂未找到记录，受理仍待核对，不自动重发"}
              </strong>
              {result.journal_warning && (
                <p role="status">{result.journal_warning}</p>
              )}
              <Details value={result} label="查看服务端回执引用" />
              {result.receipt_state === "recorded" &&
                scopedRecoveryRoute(record, result) && (
                  <a
                    className="button"
                    href={scopedRecoveryRoute(record, result)!}
                  >
                    按原对象继续核对业务事实
                  </a>
                )}
              {result.resource_refs.map((ref, index) => {
                const route = resourceRoute(ref, record.operation);
                return route ? (
                  <a className="button" key={index} href={route}>
                    打开原受理任务
                  </a>
                ) : null;
              })}
            </article>
          ))}
        </Panel>
      )}
    </>
  );
}
