import { stringValue, type Entity } from "../api/types";
import { Details, Empty } from "../components";

export function EvidenceReadback({
  references,
  originRequest,
}: {
  references: unknown;
  originRequest?: string;
}) {
  const rows = Array.isArray(references) ? references : [];
  if (!rows.length) return <Empty>服务端尚未提供可回查原文引用。</Empty>;
  return (
    <div aria-label="原文出处与版本">
      {rows.map((reference, index) => {
        if (!reference || typeof reference !== "object")
          return (
            <p key={index}>
              <code>{stringValue(reference)}</code>
            </p>
          );
        const row = reference as Entity;
        const text = row.excerpt ?? row.text ?? row.content;
        return (
          <article
            className="record-card"
            key={stringValue(row.evidence_id ?? row.id ?? index)}
          >
            <h3>
              {stringValue(
                row.path ?? row.logical_path ?? row.evidence_id ?? "原文出处",
              )}
            </h3>
            <p>
              原文行 {stringValue(row.start_line)}—{stringValue(row.end_line)} ·
              版本{" "}
              <code>
                {stringValue(
                  row.commit_sha ??
                    row.source_version ??
                    row.body_hash ??
                    row.input_id,
                )}
              </code>
            </p>
            {text != null && <pre className="diff">{stringValue(text)}</pre>}
            <Details value={row} label="查看完整来源身份与范围" />
            {originRequest && (
              <a
                href={`#/tasks/planning/${encodeURIComponent(originRequest)}/sources`}
              >
                在原任务中回查授权资料
              </a>
            )}
          </article>
        );
      })}
    </div>
  );
}
