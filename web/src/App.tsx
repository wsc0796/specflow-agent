import { useEffect, useState, useRef, type FormEvent } from "react";
import { ApiClient } from "./api/client";
import type { Bootstrap } from "./api/types";
import { ErrorNotice, Field, Icon, trapDialogFocus } from "./components";
import { useRoute } from "./hooks";
import { ProjectsPage, NewTaskPage } from "./pages/Projects";
import { TaskPage } from "./pages/Task";
import { KnowledgePage } from "./pages/Knowledge";
import { ImprovementsPage } from "./pages/Improvements";
import { RecoveryPage } from "./pages/Recovery";

export default function App() {
  const [appearance, setAppearance] = useState(() => {
    try {
      const value = localStorage.getItem("specflow.appearance");
      return ["light", "dark"].includes(value ?? "") ? value! : "system";
    } catch {
      return "system";
    }
  });
  const appearanceDialog = useRef<HTMLDialogElement>(null);
  const navigationDialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    document.documentElement.dataset.appearance = appearance;
    try {
      localStorage.setItem("specflow.appearance", appearance);
    } catch {
      /* Appearance remains usable in memory. */
    }
  }, [appearance]);
  const [client] = useState(() => new ApiClient());
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false);
  const connected = bootstrap !== null;
  useEffect(() => {
    if (!connected) return;
    const interval = setInterval(() => {
      client
        .get<Bootstrap>("/ui/bootstrap")
        .then(setBootstrap)
        .catch(() => {});
    }, 5000);
    return () => clearInterval(interval);
  }, [client, connected]);
  const route = useRoute();
  const url = new URL(route, location.origin);
  const segments = url.pathname.split("/").filter(Boolean);
  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const form = event.currentTarget;
    const key = String(new FormData(form).get("apiKey") ?? "");
    try {
      setBootstrap(await client.connect(key));
      form.reset();
    } catch (e) {
      setError(e instanceof Error ? e : new Error("连接失败"));
    } finally {
      setBusy(false);
    }
  }
  const navigationItems = [
    ["projects", "项目与任务", "/projects"],
    ["create", "创建任务", "/tasks/new"],
    ...(!bootstrap?.readiness
      ? [
          ["knowledge", "记忆与证据", "/knowledge"],
          ["improvements", "受控改进", "/improvements"],
        ]
      : []),
    ["recovery", "受理与恢复", "/recovery"],
  ];
  const navigationLinks = navigationItems.map(([icon, label, path]) => (
    <a
      key={path}
      href={`#${path}`}
      aria-current={
        url.pathname === path ||
        (path === "/projects" &&
          url.pathname.startsWith("/tasks/") &&
          url.pathname !== "/tasks/new")
          ? "page"
          : undefined
      }
      onClick={() => navigationDialog.current?.close()}
    >
      <Icon name={icon} />
      <span>{label}</span>
    </a>
  ));
  const appearancePanel = (
    <dialog
      ref={appearanceDialog}
      className="sheet appearance-sheet"
      onKeyDown={trapDialogFocus}
      aria-labelledby="appearance-title"
    >
      <div className="sheet-heading">
        <h2 id="appearance-title">工作台外观</h2>
        <button
          type="button"
          className="icon-button subtle"
          aria-label="关闭外观"
          onClick={() => appearanceDialog.current?.close()}
        >
          <Icon name="close" />
        </button>
      </div>
      <p>选择适合当前环境的显示方式。</p>
      <div className="appearance-options">
        {[
          ["system", "跟随系统"],
          ["light", "浅色"],
          ["dark", "深色"],
        ].map(([value, label]) => (
          <button
            type="button"
            className={appearance === value ? "selected" : "subtle"}
            aria-pressed={appearance === value}
            key={value}
            onClick={() => setAppearance(value)}
          >
            <Icon name="appearance" />
            {label}
          </button>
        ))}
      </div>
    </dialog>
  );
  if (!bootstrap)
    return (
      <main className="connect">
        {appearancePanel}
        <button
          className="connect-appearance icon-button subtle"
          aria-label="调整外观"
          type="button"
          onClick={() => appearanceDialog.current?.showModal()}
        >
          <Icon name="appearance" />
        </button>
        <div className="brand">SpecFlow</div>
        <h1>连接本地工作台</h1>
        <p>
          使用现有 API Key 连接。凭据仅保存在当前页面内存，刷新后需要重新输入。
        </p>
        <form onSubmit={connect}>
          <Field label="API Key">
            <input
              name="apiKey"
              type="password"
              autoComplete="off"
              required
              autoFocus
            />
          </Field>
          <button disabled={busy}>{busy ? "连接中…" : "连接服务"}</button>
        </form>
        <ErrorNotice error={error} />
        <small>
          页面空壳不包含项目或业务数据。连接成功也不代表真实模型额度已经获准。
        </small>
      </main>
    );
  const mode = ["controlled", "test", "offline"].includes(
    bootstrap.execution_mode,
  )
    ? "离线受控"
    : bootstrap.execution_mode === "live"
      ? "真实模式（受预算与授权限制）"
      : `服务端模式：${bootstrap.execution_mode ?? "未提供"}`;
  return (
    <div className="app">
      <header className="app-header">
        <button
          type="button"
          className="mobile-menu icon-button subtle"
          aria-label="打开主导航"
          onClick={() => navigationDialog.current?.showModal()}
        >
          <Icon name="menu" />
        </button>
        <a className="brand" href="#/projects">
          SpecFlow
        </a>
        <span className="mode">
          <span className="status-dot" aria-hidden="true" />
          {mode}
        </span>
        <div className="header-actions">
          <button
            type="button"
            className="icon-button subtle"
            aria-label="调整外观"
            onClick={() => appearanceDialog.current?.showModal()}
          >
            <Icon name="appearance" />
          </button>
          <button
            className="subtle disconnect-button"
            aria-label="断开连接"
            onClick={() => {
              client.disconnect();
              setBootstrap(null);
            }}
          >
            <Icon name="close" />
            <span>断开连接</span>
          </button>
        </div>
      </header>
      {appearancePanel}
      <dialog
        ref={navigationDialog}
        className="sheet navigation-sheet"
        onKeyDown={trapDialogFocus}
        aria-label="移动主导航"
      >
        <div className="sheet-heading">
          <h2>前往</h2>
          <button
            type="button"
            className="icon-button subtle"
            aria-label="关闭主导航"
            onClick={() => navigationDialog.current?.close()}
          >
            <Icon name="close" />
          </button>
        </div>
        <nav className="mobile-navigation">{navigationLinks}</nav>
      </dialog>
      <aside className="navigation" aria-label="主导航">
        <p className="nav-caption">工作空间</p>
        {navigationLinks}
        <div className="nav-bottom">
          <span className="status-dot" />
          连接已建立<small>状态以服务端确认为准</small>
        </div>
      </aside>
      <main className="content">
        <p className="mobile-context">
          <span className="mode">{mode}</span>
        </p>
        <p className="trust">
          当前状态、操作许可和结果均以服务端为准；方案保存不表示已经实施。
        </p>
        {bootstrap.readiness && (
          <section className="notice" aria-label="真实模型与预算状态">
            <strong>
              {bootstrap.readiness.provider_host} · {bootstrap.readiness.model}
            </strong>
            <p>
              {bootstrap.readiness.dispatch_enabled
                ? "已获额度授权，可开始分析。"
                : `当前无法派发：${bootstrap.readiness.blocked_reason}`}
            </p>
            <p>
              请求 {bootstrap.readiness.budget.calls}/
              {bootstrap.readiness.budget.max_calls}； 费用上界 $
              {(bootstrap.readiness.budget.settled_micro_usd / 1000000).toFixed(
                4,
              )}
              ； 未结预占 $
              {(
                bootstrap.readiness.budget.reserved_micro_usd / 1000000
              ).toFixed(4)}
              ； 总额度 $
              {(
                bootstrap.readiness.budget.max_cost_micro_usd / 1000000
              ).toFixed(2)}{" "}
              USD。 UNKNOWN {bootstrap.readiness.budget.unknown_calls}。
            </p>
            <p>
              授权：{bootstrap.readiness.authorization || "未提供"}；有效期：
              {bootstrap.readiness.expires || "未提供"}。
            </p>
            <p>
              剩余请求{" "}
              {Math.max(
                0,
                bootstrap.readiness.budget.max_calls -
                  bootstrap.readiness.budget.calls,
              )}
              ；可用额度上界 $
              {Math.max(
                0,
                (bootstrap.readiness.budget.max_cost_micro_usd -
                  bootstrap.readiness.budget.settled_micro_usd -
                  bootstrap.readiness.budget.reserved_micro_usd) /
                  1000000,
              ).toFixed(4)}{" "}
              USD（已扣除未结预占）。
            </p>
            <small>
              {bootstrap.readiness.accounting}
              。本次只开放分析、澄清、证据引用、Reviewer
              和方案；代码实施与自动改进尚未启用。
            </small>
          </section>
        )}
        {segments[0] === "tasks" && segments[1] === "new" ? (
          <NewTaskPage
            key={`new:${url.searchParams.get("project_id") ?? ""}`}
            client={client}
            bootstrap={bootstrap}
            projectId={url.searchParams.get("project_id") ?? ""}
          />
        ) : segments[0] === "tasks" && segments.length >= 3 ? (
          <TaskPage
            key={`${segments[1]}:${segments[2]}:${url.search}`}
            client={client}
            kind={segments[1] as "planning" | "review" | "impact"}
            id={segments[2]}
            tab={segments[3] ?? "progress"}
            features={bootstrap.readiness?.features}
          />
        ) : segments[0] === "knowledge" ? (
          <KnowledgePage
            key={`knowledge:${url.searchParams.get("project_id") ?? ""}:${url.searchParams.get("entry_id") ?? ""}:${url.searchParams.get("revision_request_id") ?? ""}`}
            client={client}
            projectId={url.searchParams.get("project_id") ?? ""}
            entryId={url.searchParams.get("entry_id") ?? ""}
            revisionRequestId={
              url.searchParams.get("revision_request_id") ?? ""
            }
          />
        ) : segments[0] === "improvements" ? (
          <ImprovementsPage
            key={`improvements:${url.searchParams.get("project_id") ?? ""}`}
            client={client}
            projectId={url.searchParams.get("project_id") ?? ""}
          />
        ) : segments[0] === "recovery" ? (
          <RecoveryPage client={client} />
        ) : (
          <ProjectsPage client={client} />
        )}
      </main>
    </div>
  );
}
