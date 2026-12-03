import { useState, type FormEvent } from "react";
import type { ApiClient } from "../api/client";
import { ApiError } from "../api/client";
import {
  entityId,
  items,
  stringValue,
  type Bootstrap,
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

interface Choice {
  disposition: "" | "take" | "edit" | "exclude";
  reason: string;
  behavior: string;
  path: string;
}
interface Catalog extends Entity {
  catalog_hash: string;
  candidates: Entity[];
}
interface Option {
  id: string;
  label: string;
  value: unknown;
}
const options = (value: unknown): Option[] =>
  Array.isArray(value)
    ? value.filter(
        (item): item is Option =>
          !!item &&
          typeof item === "object" &&
          typeof item.id === "string" &&
          "value" in item,
      )
    : [];
const emptyChoice = (): Choice => ({
  disposition: "",
  reason: "",
  behavior: "",
  path: "",
});

export function ImpactPane({
  client,
  task,
  base,
  refresh,
}: {
  client: ApiClient;
  task: Entity;
  base: string;
  refresh: () => void;
}) {
  const catalog = task.catalog as Catalog | null;
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [destinationKind, setDestinationKind] = useState<"create" | "revise">(
    "create",
  );
  const [reviewId, setReviewId] = useState("");
  const [accepted, setAccepted] = useState<Entity | null>(null);
  const bootstrap = useResource<Bootstrap>(client, "/ui/bootstrap");
  const source = useResource<Entity>(
    client,
    task.project_id ? `/projects/${task.project_id}/source-options` : null,
  );
  const reviews = useResource<unknown>(
    client,
    task.project_id ? `/contract-reviews?project_id=${task.project_id}` : null,
  );
  const destination = useResource<Entity>(
    client,
    reviewId ? `/contract-reviews/${reviewId}` : null,
  );
  const action = useAction();
  const candidateId = (candidate: Entity) =>
    stringValue(candidate.candidate_id ?? candidate.id);
  const choice = (candidate: Entity) =>
    choices[candidateId(candidate)] ?? emptyChoice();
  const selected = (catalog?.candidates ?? []).filter((candidate) =>
    ["take", "edit"].includes(choice(candidate).disposition),
  );
  const update = (id: string, patch: Partial<Choice>) =>
    setChoices((current) => ({
      ...current,
      [id]: { ...(current[id] ?? emptyChoice()), ...patch },
    }));
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!catalog) return;
    const form = new FormData(event.currentTarget);
    await action.run(
      async () => {
        if (
          catalog.candidates.some((candidate) => !choice(candidate).disposition)
        )
          throw new ApiError(
            422,
            "EXPLICIT_DISPOSITION_REQUIRED",
            "请逐条明确采用、编辑或排除，不能默认采用发现结果",
          );
        const defaults =
          (source.data?.creation_defaults as Record<string, Entity> | undefined)
            ?.review ?? {};
        const pick = (name: string, value: unknown) =>
          options(value)
            .filter((option) => form.getAll(name).includes(option.id))
            .map((option) => option.value);
        const authority = pick("authority", source.data?.authority_bindings);
        const groups = pick("groups", source.data?.source_groups);
        const rules =
          options(source.data?.ruleset_options).find(
            (option) => option.id === form.get("ruleset"),
          )?.value ?? defaults.ruleset_usage;
        const targets = selected.map((candidate) => {
          const draft = choice(candidate);
          const checks = Array.isArray(candidate.suggested_checks)
            ? (candidate.suggested_checks as Entity[])
            : [];
          return {
            api_version: candidate.api_version ?? form.get("apiVersion"),
            source_path:
              draft.disposition === "edit" && draft.path
                ? draft.path
                : candidate.source_path,
            ...(candidate.endpoint ? { endpoint: candidate.endpoint } : {}),
            checks: checks.map((check, index) =>
              index === 0 && draft.disposition === "edit" && draft.behavior
                ? { ...check, behavior: draft.behavior }
                : check,
            ),
          };
        });
        const dispositions = catalog.candidates.map((candidate) => {
          const draft = choice(candidate);
          return {
            candidate_id: candidateId(candidate),
            disposition: draft.disposition,
            ...(draft.disposition !== "exclude"
              ? { target_index: selected.indexOf(candidate) }
              : {}),
            ...(draft.reason ? { reason: draft.reason } : {}),
          };
        });
        const common = {
          request: form.get("request"),
          targets,
          source: {
            kind: "git_commit",
            commit_sha: form.get("commit"),
            groups: groups.length
              ? groups
              : (defaults.source as Entity | undefined)?.groups,
          },
          authority_bindings: authority.length
            ? authority
            : defaults.authority_bindings,
          ruleset_usage: rules,
          execution_profile_id: form.get("profile"),
        };
        const dest = selected.length
          ? destinationKind === "create"
            ? {
                kind: "create",
                request: {
                  ...defaults,
                  ...common,
                  project_id: task.project_id,
                  target_api_version: form.get("apiVersion"),
                },
              }
            : {
                kind: "revise",
                review_id: reviewId,
                request: {
                  ...common,
                  expected_version: destination.data?.version,
                  base_input_revision_id:
                    destination.data?.input_revision_id ??
                    destination.data?.current_input_id,
                  change_reason: form.get("changeReason"),
                },
              }
          : undefined;
        return client.command<Entity>(
          "impact.adopt",
          {
            parent_kind: "impact",
            parent_id: entityId(task),
            project_id: task.project_id,
          },
          `${base}/adoptions`,
          {
            catalog_hash: catalog.catalog_hash,
            dispositions,
            manual_additions: [],
            ...(dest ? { destination: dest } : {}),
          },
        );
      },
      (value) => {
        setAccepted(value);
        refresh();
        reviews.refresh();
      },
    );
  }
  if (!catalog)
    return (
      <Panel title="影响发现与显式采用">
        <Empty>
          尚无可采用的冻结候选目录。调查完成不等于候选已经进入正式审阅。
        </Empty>
      </Panel>
    );
  const destinationId = stringValue(
    accepted?.review_id ?? accepted?.destination_review_id,
  );
  return (
    <Panel title="逐条核对影响候选并显式采用">
      <ActionFeedback state={action} />
      <form onSubmit={submit}>
        {catalog.candidates.map((candidate) => {
          const id = candidateId(candidate);
          const draft = choice(candidate);
          return (
            <article className="record-card" key={id}>
              <h3>{stringValue(candidate.source_path)}</h3>
              <Status value={candidate.relation} />
              <p>{stringValue(candidate.rationale)}</p>
              <Details
                value={candidate.source_refs}
                label="影响依据与原文来源"
              />
              <Details value={candidate.unknowns} label="仍未确认的关系" />
              <Field label="对此候选的明确决定">
                <select
                  value={draft.disposition}
                  required
                  onChange={(event) =>
                    update(id, {
                      disposition: event.target.value as Choice["disposition"],
                    })
                  }
                >
                  <option value="">选择决定</option>
                  <option value="take">采用其建议审阅目标</option>
                  <option value="edit">编辑目标后采用</option>
                  <option value="exclude">明确排除</option>
                </select>
              </Field>
              <Field label="决定理由">
                <input
                  required={
                    draft.disposition === "exclude" ||
                    draft.disposition === "edit"
                  }
                  value={draft.reason}
                  onChange={(event) =>
                    update(id, { reason: event.target.value })
                  }
                />
              </Field>
              {draft.disposition === "edit" && (
                <>
                  <Field label="目标相对路径">
                    <input
                      value={draft.path}
                      placeholder={stringValue(candidate.source_path)}
                      onChange={(event) =>
                        update(id, { path: event.target.value })
                      }
                    />
                  </Field>
                  <Field label="修订首条行为检查">
                    <textarea
                      value={draft.behavior}
                      onChange={(event) =>
                        update(id, { behavior: event.target.value })
                      }
                    />
                  </Field>
                </>
              )}
              <Details
                value={candidate.suggested_checks}
                label="建议检查（不是已证事实）"
              />
            </article>
          );
        })}
        {selected.length > 0 && (
          <fieldset>
            <legend>采用到哪个审阅任务</legend>
            <Field label="目标方式">
              <select
                value={destinationKind}
                onChange={(event) =>
                  setDestinationKind(event.target.value as "create" | "revise")
                }
              >
                <option value="create">创建新契约审阅</option>
                <option value="revise">显式修订已有审阅</option>
              </select>
            </Field>
            {destinationKind === "revise" && (
              <>
                <Field label="已有审阅">
                  <select
                    required
                    value={reviewId}
                    onChange={(event) => setReviewId(event.target.value)}
                  >
                    <option value="">选择当前审阅</option>
                    {items(reviews.data).map((review) => (
                      <option key={entityId(review)} value={entityId(review)}>
                        {stringValue(review.request ?? review.id)}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="修订原因">
                  <input name="changeReason" required />
                </Field>
              </>
            )}
            <Field label="审阅要求">
              <textarea name="request" required rows={4} />
            </Field>
            <Field label="目标 API 版本">
              <input name="apiVersion" required />
            </Field>
            <Field label="固定 Git commit">
              <input name="commit" required list="impact-commits" />
              <datalist id="impact-commits">
                {Array.isArray(source.data?.commits) &&
                  source.data.commits.map((commit, index) => (
                    <option
                      key={index}
                      value={
                        typeof commit === "string"
                          ? commit
                          : stringValue((commit as Entity).commit_sha)
                      }
                    />
                  ))}
              </datalist>
            </Field>
            <Field label="后端登记的审阅配置">
              <select name="profile" required>
                <option value="">选择配置</option>
                {bootstrap.data?.profiles
                  .filter((profile) => profile.kind === "review")
                  .map((profile) => (
                    <option
                      key={profile.id}
                      value={profile.id}
                      disabled={!profile.enabled}
                    >
                      {profile.name}
                      {!profile.enabled ? "（不可用）" : ""}
                    </option>
                  ))}
              </select>
            </Field>
            <fieldset>
              <legend>资料组与权威依据</legend>
              {options(source.data?.source_groups).map((option) => (
                <label key={option.id} className="check">
                  <input type="checkbox" name="groups" value={option.id} />
                  {option.label}
                </label>
              ))}
              {options(source.data?.authority_bindings).map((option) => (
                <label key={option.id} className="check">
                  <input type="checkbox" name="authority" value={option.id} />
                  {option.label}
                </label>
              ))}
            </fieldset>
            <Field label="正式规则使用方式">
              <select name="ruleset">
                <option value="">后端合法登记默认值</option>
                {options(source.data?.ruleset_options).map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.label}
                  </option>
                ))}
              </select>
            </Field>
            <ErrorNotice
              error={source.error ?? destination.error ?? bootstrap.error}
            />
          </fieldset>
        )}
        <ActionButton
          resource={task}
          operation="impact.adopt"
          type="submit"
          busy={action.busy}
        >
          提交全部候选的显式决定
        </ActionButton>
      </form>
      {accepted && <Details value={accepted} label="实际采用受理与目标引用" />}
      {destinationId && (
        <a className="button" href={`#/tasks/review/${destinationId}`}>
          进入已受理的契约审阅
        </a>
      )}
    </Panel>
  );
}
