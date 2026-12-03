import { useState, type FormEvent } from "react";
import type { ApiClient } from "../api/client";
import {
  activityPayload,
  entityId,
  items,
  stringValue,
  taskBase,
  type Bootstrap,
  type Entity,
  type TaskKind,
  type TaskActivity,
} from "../api/types";
import {
  ActionFeedback,
  Details,
  Empty,
  ErrorNotice,
  Field,
  Panel,
  Loading,
  Pagination,
  Status,
  useAction,
} from "../components";
import { navigate, usePage, useResource } from "../hooks";
import { TaskActivitiesField } from "./TaskActivities";

interface Option {
  id: string;
  label: string;
  value: unknown;
}
const catalogue = (value: unknown): Option[] =>
  Array.isArray(value)
    ? value.filter(
        (v): v is Option =>
          !!v &&
          typeof v === "object" &&
          typeof v.id === "string" &&
          "value" in v,
      )
    : [];

export function ProjectsPage({ client }: { client: ApiClient }) {
  const projects = usePage(client, "/projects");
  const [selected, setSelected] = useState("");
  const [kind, setKind] = useState<TaskKind>("planning");
  const tasks = usePage(
    client,
    selected
      ? `${taskBase(kind)}?project_id=${encodeURIComponent(selected)}`
      : null,
    3000,
  );
  const action = useAction();
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    await action.run(
      () =>
        client.command<Entity>(
          "project.create",
          { parent_kind: "service" },
          "/projects",
          { name: form.get("name"), repository_path: form.get("path") },
        ),
      () => projects.refresh(),
    );
  }
  return (
    <>
      <h1>项目与任务</h1>
      <div className="columns">
        <Panel
          title="已有项目"
          extra={<button onClick={projects.refresh}>刷新</button>}
        >
          <ErrorNotice error={projects.error} retry={projects.refresh} />
          {projects.loading && !projects.data && (
            <Loading label="读取项目中…" />
          )}
          {!projects.loading && !items(projects.data).length && (
            <Empty>暂无项目。请登记允许范围内的本地仓库。</Empty>
          )}
          <div className="selection-list">
            {items(projects.data).map((project) => (
              <button
                className={
                  selected === entityId(project) ? "selected" : "subtle"
                }
                aria-pressed={selected === entityId(project)}
                key={entityId(project)}
                onClick={() => setSelected(entityId(project))}
              >
                <span className="selection-name">
                  {project.name ?? entityId(project)}
                </span>
                <Status value={project.status} />
              </button>
            ))}
          </div>
          <Pagination pager={projects} label="项目" />
        </Panel>
        <Panel title="登记本地项目">
          <form onSubmit={create}>
            <Field label="项目名称">
              <input name="name" required maxLength={200} />
            </Field>
            <Field
              label="服务器上的仓库路径"
              hint="由后端校验允许根目录；浏览器不会扫描任意本机目录。"
            >
              <input name="path" required />
            </Field>
            <button disabled={action.busy}>登记项目</button>
          </form>
          <ActionFeedback state={action} />
        </Panel>
      </div>
      {selected && (
        <Panel
          title="项目任务"
          extra={
            <a className="button" href={`#/tasks/new?project_id=${selected}`}>
              创建任务
            </a>
          }
        >
          <div className="toolbar">
            <label>
              任务类型{" "}
              <select
                value={kind}
                onChange={(event) => setKind(event.target.value as TaskKind)}
              >
                <option value="planning">需求规划</option>
                <option value="review">契约审阅</option>
                <option value="impact">影响调查</option>
              </select>
            </label>
            <a href={`#/knowledge?project_id=${selected}`}>查看项目记忆</a>
          </div>
          <ErrorNotice error={tasks.error} retry={tasks.refresh} />
          {!items(tasks.data).length && <Empty>当前没有此类型任务。</Empty>}
          {items(tasks.data).map((task) => (
            <a
              className="task-row"
              key={entityId(task)}
              href={`#/tasks/${kind}/${entityId(task)}`}
            >
              <span>
                {stringValue(task.title ?? task.request ?? entityId(task))}
              </span>
              <Status value={task.phase ?? task.status} />
            </a>
          ))}
          <Pagination pager={tasks} label="任务" />
        </Panel>
      )}
    </>
  );
}
export function NewTaskPage({
  client,
  bootstrap,
  projectId,
}: {
  client: ApiClient;
  bootstrap: Bootstrap;
  projectId: string;
}) {
  const projects = usePage(client, "/projects");
  const [project, setProject] = useState(projectId);
  const [kind, setKind] = useState<TaskKind>("planning");
  const sources = useResource<Entity>(
    client,
    project ? `/projects/${project}/source-options` : null,
  );
  const action = useAction();
  const profiles = bootstrap.profiles.filter(
    (profile) => profile.kind === kind,
  );
  const [targets, setTargets] = useState([{ source_path: "", behavior: "" }]);
  const [activities, setActivities] = useState<TaskActivity[]>([]);
  const [activitiesConfirmed, setActivitiesConfirmed] = useState(false);
  const authorityOptions = catalogue(sources.data?.authority_bindings);
  const documentOptions = catalogue(sources.data?.documents);
  const groupOptions = catalogue(sources.data?.source_groups);
  const rulesetOptions = catalogue(sources.data?.ruleset_options);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (kind === "planning" && (!activities.length || !activitiesConfirmed))
      return;
    const form = new FormData(event.currentTarget);
    const defaults =
      (
        sources.data?.creation_defaults as
          Record<string, Record<string, unknown>> | undefined
      )?.[kind] ?? {};
    const selected = (name: string, options: Option[]) =>
      options
        .filter((option) => form.getAll(name).includes(option.id))
        .map((option) => option.value);
    const groups = selected("groups", groupOptions);
    const bindings = selected("bindings", authorityOptions);
    const ruleset = rulesetOptions.find(
      (option) => option.id === form.get("ruleset"),
    )?.value;
    const payload = {
      ...defaults,
      project_id: project,
      ...(kind === "impact"
        ? { change_request: form.get("request") }
        : { request: form.get("request") }),
      source: {
        kind: "git_commit",
        commit_sha: form.get("commit"),
        ...(kind !== "planning"
          ? {
              groups: groups.length
                ? groups
                : (defaults.source as Entity | undefined)?.groups,
            }
          : {}),
      },
      execution_profile_id: form.get("profile"),
      ...(kind === "planning"
        ? {
            documents: selected("documents", documentOptions),
            task_activities: activityPayload(activities),
          }
        : {}),
      ...(kind !== "planning"
        ? {
            authority_bindings: bindings.length
              ? bindings
              : defaults.authority_bindings,
            ruleset_usage: ruleset ?? defaults.ruleset_usage,
          }
        : {}),
      ...(kind === "review"
        ? {
            target_api_version: form.get("apiVersion"),
            targets: targets.map((target, i) => ({
              api_version: form.get("apiVersion"),
              source_path: target.source_path,
              checks: [
                { key: `web-check-${i + 1}`, behavior: target.behavior },
              ],
            })),
          }
        : {}),
    };
    await action.run(
      () =>
        client.command<Entity>(
          `${kind}.create`,
          { parent_kind: "project", project_id: project, parent_id: project },
          taskBase(kind),
          payload,
        ),
      (value) => {
        const id = entityId(value);
        if (id) navigate(`/tasks/${kind}/${id}`);
      },
    );
  }
  return (
    <>
      <h1>创建任务</h1>
      <Panel title="任务与资料">
        <form onSubmit={submit}>
          <Field label="项目">
            <select
              required
              value={project}
              onChange={(e) => {
                setProject(e.target.value);
                setActivitiesConfirmed(false);
              }}
            >
              <option value="">选择项目</option>
              {items(projects.data).map((p) => (
                <option key={entityId(p)} value={entityId(p)}>
                  {p.name ?? entityId(p)}
                </option>
              ))}
            </select>
          </Field>
          <Pagination pager={projects} label="项目" />
          <Field label="任务类型">
            <select
              value={kind}
              onChange={(e) => {
                setKind(e.target.value as TaskKind);
                setActivitiesConfirmed(false);
              }}
            >
              <option value="planning">需求规划</option>
              <option value="review" disabled={!bootstrap.capabilities.review}>
                契约审阅
              </option>
              <option value="impact" disabled={!bootstrap.capabilities.impact}>
                影响调查
              </option>
            </select>
          </Field>
          <Field
            label="本次需求"
            hint="目标与允许范围会成为固定输入；后续变化请通过需求修订提交。"
          >
            <textarea
              name="request"
              rows={5}
              required
              maxLength={16000}
              onChange={() => setActivitiesConfirmed(false)}
            />
          </Field>
          <Field
            label="固定 Git commit"
            hint="选择或输入后端允许的固定版本；未提交的工作区改动不会进入本次分析。"
          >
            <input name="commit" required list="commits" />
            <datalist id="commits">
              {Array.isArray(sources.data?.commits) &&
                sources.data.commits.map((v, i) => (
                  <option
                    key={i}
                    value={
                      typeof v === "string"
                        ? v
                        : stringValue((v as Entity).commit_sha)
                    }
                  />
                ))}
            </datalist>
          </Field>
          {kind === "planning" && (
            <TaskActivitiesField
              activities={activities}
              onChange={setActivities}
              confirmed={activitiesConfirmed}
              onConfirm={setActivitiesConfirmed}
            />
          )}
          <Field label="执行配置">
            <select name="profile" required>
              <option value="">选择后端已登记配置</option>
              {profiles.map((p) => (
                <option value={p.id} key={p.id} disabled={!p.enabled}>
                  {p.name}
                  {!p.enabled ? `：${p.disabled_reason ?? "不可用"}` : ""}
                </option>
              ))}
            </select>
          </Field>
          <ErrorNotice error={sources.error} retry={sources.refresh} />
          {kind === "planning" && documentOptions.length > 0 && (
            <fieldset>
              <legend>补充授权文档（MD/TXT）</legend>
              {documentOptions.map((option) => (
                <label className="check" key={option.id}>
                  <input type="checkbox" name="documents" value={option.id} />
                  {option.label}
                </label>
              ))}
            </fieldset>
          )}
          {kind !== "planning" && (
            <>
              <p className="notice">
                明确选择资料角色与权威依据；不会把所有文档默认为已批准规则。后端能合法确定的默认值会在创建依据中展示。
              </p>
              <fieldset>
                <legend>登记资料组</legend>
                {groupOptions.length ? (
                  groupOptions.map((option) => (
                    <label className="check" key={option.id}>
                      <input type="checkbox" name="groups" value={option.id} />
                      {option.label}
                    </label>
                  ))
                ) : (
                  <p>
                    当前没有可选资料组；仅可使用后端明确登记的合法默认资料。
                  </p>
                )}
              </fieldset>
              <fieldset>
                <legend>本次适用的权威绑定</legend>
                {authorityOptions.length ? (
                  authorityOptions.map((option) => (
                    <label className="check" key={option.id}>
                      <input
                        type="checkbox"
                        name="bindings"
                        value={option.id}
                      />
                      {option.label}
                    </label>
                  ))
                ) : (
                  <p>尚无可选权威绑定，后端将拒绝缺失或不适用的权威资料。</p>
                )}
              </fieldset>
              <Field label="项目正式规则使用方式">
                <select name="ruleset">
                  <option value="">使用服务器已明确登记的默认值</option>
                  {rulesetOptions.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </Field>
            </>
          )}
          {kind === "review" && (
            <>
              <Field label="目标 API 版本">
                <input name="apiVersion" required placeholder="例如 v1" />
              </Field>
              {targets.map((target, i) => (
                <fieldset key={i}>
                  <legend>审阅目标 {i + 1}</legend>
                  <Field label="需要核对的相对源码路径">
                    <input
                      required
                      value={target.source_path}
                      onChange={(e) =>
                        setTargets((current) =>
                          current.map((t, index) =>
                            index === i
                              ? { ...t, source_path: e.target.value }
                              : t,
                          ),
                        )
                      }
                    />
                  </Field>
                  <Field label="必须核对的行为">
                    <textarea
                      required
                      value={target.behavior}
                      onChange={(e) =>
                        setTargets((current) =>
                          current.map((t, index) =>
                            index === i
                              ? { ...t, behavior: e.target.value }
                              : t,
                          ),
                        )
                      }
                    />
                  </Field>
                  {targets.length > 1 && (
                    <button
                      type="button"
                      className="subtle"
                      onClick={() =>
                        setTargets((current) =>
                          current.filter((_, index) => index !== i),
                        )
                      }
                    >
                      移除此目标
                    </button>
                  )}
                </fieldset>
              ))}
              <button
                type="button"
                className="subtle"
                onClick={() =>
                  setTargets((current) => [
                    ...current,
                    { source_path: "", behavior: "" },
                  ])
                }
              >
                添加审阅目标
              </button>
            </>
          )}
          <Details value={sources.data} label="查看授权资料与创建依据" />
          {bootstrap.readiness && !bootstrap.readiness.dispatch_enabled && (
            <p role="status">
              分析暂不可用：{bootstrap.readiness.blocked_reason}
              。已登记项目可保留，额度授权后可继续。
            </p>
          )}
          <button
            disabled={
              action.busy ||
              !project ||
              (kind === "planning" &&
                (!activities.length || !activitiesConfirmed)) ||
              sources.loading ||
              !profiles.some((p) => p.enabled)
            }
          >
            创建并进入调查
          </button>
        </form>
        <ActionFeedback state={action} />
      </Panel>
    </>
  );
}
