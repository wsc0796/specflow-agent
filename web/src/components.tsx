import {
  cloneElement,
  Children,
  isValidElement,
  useId,
  useRef,
  useState,
  type ReactNode,
  type KeyboardEvent,
} from "react";
import { ApiError } from "./api/client";
import type { Entity } from "./api/types";
import { actionPermission, stringValue } from "./api/types";

export const Status = ({ value }: { value: unknown }) => {
  const text = stringValue(value) || "未提供状态";
  const tone =
    /failed|unknown|stale|rejected|invalid|restricted|unconfirmed|pending/i.test(
      text,
    )
      ? "attention"
      : /^(completed|succeeded|success|approved|active|ready|recorded)$/i.test(
            text,
          )
        ? "positive"
        : "neutral";
  return (
    <span className={`status ${tone}`}>
      <span className="status-dot" aria-hidden="true" />
      {text}
    </span>
  );
};

export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  const paths: Record<string, ReactNode> = {
    projects: (
      <>
        <rect x="3" y="5" width="18" height="15" rx="3" />
        <path d="M3 9h18M8 5V3" />
      </>
    ),
    create: (
      <>
        <rect x="3" y="3" width="18" height="18" rx="6" />
        <path d="M12 8v8M8 12h8" />
      </>
    ),
    knowledge: (
      <>
        <path d="M12 5c-3-2-6-2-9-1v15c3-1 6-1 9 1 3-2 6-2 9-1V4c-3-1-6-1-9 1zM12 5v15" />
      </>
    ),
    improvements: (
      <>
        <path d="m12 3 2.8 6.2L21 12l-6.2 2.8L12 21l-2.8-6.2L3 12l6.2-2.8z" />
      </>
    ),
    recovery: (
      <>
        <path d="M3 10a9 9 0 1 1 2 8M3 4v6h6M12 7v5l3 2" />
      </>
    ),
    appearance: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 3v18" />
      </>
    ),
    menu: <path d="M4 6h16M4 12h16M4 18h16" />,
    close: <path d="m6 6 12 12M6 18 18 6" />,
    check: <path d="m5 12 4 4L19 6" />,
  };
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name] ?? paths.projects}
    </svg>
  );
}

export function trapDialogFocus(event: KeyboardEvent<HTMLDialogElement>) {
  if (event.key !== "Tab") return;
  const controls = [
    ...event.currentTarget.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])',
    ),
  ].filter((element) => element.getClientRects().length > 0);
  const first = controls[0],
    last = controls.at(-1);
  if (!first) {
    event.preventDefault();
    event.currentTarget.focus();
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last?.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

export function ReviewDialog({
  title,
  trigger,
  children,
}: {
  title: string;
  trigger: string;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [snapshot, setSnapshot] = useState<ReactNode>(null);
  return (
    <>
      <button
        type="button"
        className="subtle"
        onClick={() => {
          setSnapshot(children);
          dialog.current?.showModal();
        }}
      >
        {trigger}
      </button>
      <dialog
        className="sheet"
        onKeyDown={trapDialogFocus}
        ref={dialog}
        aria-labelledby={id}
        onClick={(event) => {
          const rect = event.currentTarget.getBoundingClientRect();
          if (
            event.target === event.currentTarget &&
            (event.clientX < rect.left ||
              event.clientX > rect.right ||
              event.clientY < rect.top ||
              event.clientY > rect.bottom)
          )
            dialog.current?.close();
        }}
      >
        <div className="sheet-heading">
          <h2 id={id}>{title}</h2>
          <button
            type="button"
            className="icon-button subtle"
            aria-label="关闭审阅"
            onClick={() => dialog.current?.close()}
          >
            <Icon name="close" />
          </button>
        </div>
        <div className="sheet-body">{snapshot}</div>
        <div className="sheet-footer">
          <button type="button" onClick={() => dialog.current?.close()}>
            完成核对
          </button>
        </div>
      </dialog>
    </>
  );
}
export const Panel = ({
  title,
  children,
  extra,
}: {
  title: string;
  children: ReactNode;
  extra?: ReactNode;
}) => (
  <section className="panel">
    <div className="section-heading">
      <h2>{title}</h2>
      {extra}
    </div>
    {children}
  </section>
);
export function Loading({ label = "正在读取…" }: { label?: string }) {
  return (
    <div className="skeleton" role="status">
      <span className="skeleton-line" aria-hidden="true" />
      <span className="skeleton-line short" aria-hidden="true" />
      <small>{label}</small>
    </div>
  );
}
export const Empty = ({ children }: { children: ReactNode }) => (
  <p className="empty">{children}</p>
);
export function Pagination({
  pager,
  label = "列表",
}: {
  pager: {
    page: number;
    hasPrevious: boolean;
    hasNext: boolean;
    loading: boolean;
    next: () => void;
    previous: () => void;
  };
  label?: string;
}) {
  if (!pager.hasPrevious && !pager.hasNext) return null;
  return (
    <nav className="toolbar" aria-label={`${label}分页`}>
      <button
        type="button"
        className="subtle"
        disabled={!pager.hasPrevious || pager.loading}
        onClick={pager.previous}
      >
        上一页{label}
      </button>
      <span>第 {pager.page} 页</span>
      <button
        type="button"
        className="subtle"
        disabled={!pager.hasNext || pager.loading}
        onClick={pager.next}
      >
        下一页{label}
      </button>
    </nav>
  );
}
export function ErrorNotice({
  error,
  retry,
}: {
  error: Error | null;
  retry?: () => void;
}) {
  if (!error) return null;
  return (
    <div className="notice error" role="alert">
      <strong>{error instanceof ApiError ? error.code : "操作未完成"}</strong>
      <p>{error.message}</p>
      {error instanceof ApiError && error.requestId && (
        <p>
          请求编号：<code>{error.requestId}</code>
        </p>
      )}
      {error instanceof ApiError &&
        error.status === 409 &&
        error.code !== "COMMAND_CONFIRMATION_REQUIRED" && (
          <p>
            服务端版本已变化。请保留当前草稿，刷新并核对后再决定是否提交新操作。
          </p>
        )}
      {error instanceof ApiError &&
        /UNCONFIRMED|UNKNOWN|CONFIRMATION_REQUIRED/.test(error.code) && (
          <a href="#/recovery">查询原命令受理与业务状态</a>
        )}
      {retry && (
        <button type="button" onClick={retry}>
          重新读取状态
        </button>
      )}
    </div>
  );
}
export function Details({
  value,
  label = "查看服务端记录",
}: {
  value: unknown;
  label?: string;
}) {
  return (
    <details className="record">
      <summary>{label}</summary>
      <pre>{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}
export function Field({
  label,
  children,
  hint,
}: {
  label: string;
  children: ReactNode;
  hint?: string;
}) {
  const id = useId();
  let assigned = false;
  const attach = (child: ReactNode): ReactNode => {
    if (!isValidElement<Record<string, unknown>>(child)) return child;
    if (
      !assigned &&
      typeof child.type === "string" &&
      ["input", "textarea", "select"].includes(child.type)
    ) {
      assigned = true;
      return cloneElement(child, {
        id: `${id}-control`,
        "aria-labelledby": `${id}-label`,
        ...(hint ? { "aria-describedby": `${id}-hint` } : {}),
      });
    }
    return child.props.children
      ? cloneElement(child, {
          children: Children.map(child.props.children as ReactNode, attach),
        })
      : child;
  };
  const control = Children.map(children, attach);
  return (
    <label className="field" htmlFor={`${id}-control`}>
      <span id={`${id}-label`}>{label}</span>
      {control}
      {hint && <small id={`${id}-hint`}>{hint}</small>}
    </label>
  );
}
export function ActionButton({
  resource,
  operation,
  busy,
  children,
  onClick,
  type = "button",
  disabled,
}: {
  resource: Entity | null | undefined;
  operation: string;
  busy?: boolean;
  children: ReactNode;
  onClick?: () => void;
  type?: "button" | "submit";
  disabled?: boolean;
}) {
  const permission = actionPermission(resource, operation);
  return (
    <span className="action">
      <button
        type={type}
        className={
          /cancel|reject|withdraw|retract|rollback|revoke/.test(operation)
            ? "danger"
            : undefined
        }
        disabled={busy || disabled || !permission.enabled}
        onClick={onClick}
      >
        {busy ? "提交中…" : children}
      </button>
      {!permission.enabled && (
        <small>{permission.reason ?? "当前不允许此操作"}</small>
      )}
    </span>
  );
}
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [notice, setNotice] = useState("");
  async function run<T>(
    action: () => Promise<T>,
    onSuccess?: (value: T) => void,
  ) {
    setBusy(true);
    setError(null);
    setNotice("");
    try {
      const result = await action();
      setNotice("已收到服务端响应，请以当前状态与回执为准。");
      onSuccess?.(result);
      return result;
    } catch (e) {
      setError(e instanceof Error ? e : new Error("操作未完成"));
      return undefined;
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, notice, run };
}
export function ActionFeedback({
  state,
}: {
  state: ReturnType<typeof useAction>;
}) {
  return (
    <>
      <ErrorNotice error={state.error} />
      {state.notice && (
        <p className="notice" role="status">
          {state.notice}
        </p>
      )}
    </>
  );
}
export function TextSections({ value }: { value: unknown }) {
  if (!value || typeof value !== "object") return <p>{stringValue(value)}</p>;
  const row = value as Record<string, unknown>;
  const labels: Record<string, string> = {
    goal: "当前目标",
    request: "本次需求",
    summary: "摘要",
    objective: "目标",
    constraints: "必须保留的约束",
    existing_behavior: "已有行为与依据",
    recommendation: "建议方案",
    scope: "范围",
    steps: "步骤",
    failure_and_rollback: "失败与恢复",
    limitations: "限制与待证事项",
    acceptance: "验收要求",
    changes: "本次变化",
    remaining_scope: "未完成范围",
    work_items: "任务项",
    blockers: "阻塞",
    conclusions: "调查结论",
    todos: "待办",
    inheritance: "继承与取消",
  };
  return (
    <>
      {Object.entries(labels)
        .filter(([key]) => row[key] != null)
        .map(([key, label]) => (
          <section className="text-section" key={key}>
            <h3>{label}</h3>
            {Array.isArray(row[key]) ||
            (row[key] != null && typeof row[key] === "object") ? (
              <ul>
                {(Array.isArray(row[key])
                  ? (row[key] as unknown[])
                  : Object.values(row[key] as Record<string, unknown>)
                ).map((v, i) => (
                  <li key={i}>
                    {typeof v === "string" ? v : <RecordText value={v} />}
                  </li>
                ))}
              </ul>
            ) : typeof row[key] === "string" ? (
              <p className="prose">{row[key]}</p>
            ) : (
              <Details value={row[key]} />
            )}
          </section>
        ))}
    </>
  );
}

function RecordText({ value }: { value: unknown }) {
  if (!value || typeof value !== "object") return <>{stringValue(value)}</>;
  const row = value as Entity;
  return (
    <div className="record-card">
      {Boolean(
        row.title ?? row.text ?? row.criterion ?? row.item_id ?? row.id,
      ) && (
        <strong>
          {stringValue(
            row.title ?? row.text ?? row.criterion ?? row.item_id ?? row.id,
          )}
        </strong>
      )}
      {row.readiness != null && <Status value={row.readiness} />}
      {row.outcome != null && <Status value={row.outcome} />}
      {row.execution_status != null && <Status value={row.execution_status} />}
      {["purpose", "reason", "method", "consequence"].map((field) =>
        row[field] != null ? (
          <p className="prose" key={field}>
            {stringValue(row[field])}
          </p>
        ) : null,
      )}
      {Array.isArray(row.locations) && (
        <p>涉及位置：{row.locations.map(stringValue).join("、")}</p>
      )}
      <Details value={row} label="查看依据、关联与完整条目" />
    </div>
  );
}
