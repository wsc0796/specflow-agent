import { ApiError } from "./client";
import {
  activityPayload,
  planningVersion,
  type Entity,
  type TaskActivity,
} from "./types";

export interface AnswerDraft {
  question_id: string;
  question_revision?: number;
  text: string;
  answer_type?: string;
  option_id?: string;
}
export function answerableQuestion(
  kind: "planning" | "review",
  question: Entity,
): boolean {
  return kind === "planning"
    ? question.applicability === "open"
    : question.answer_status === "unanswered";
}
export function answerPayload(
  kind: "planning" | "review",
  task: Entity,
  snapshot: Entity,
  drafts: AnswerDraft[],
) {
  if (kind === "planning")
    return {
      ...planningVersion(task),
      answers: drafts
        .filter((draft) => draft.text.trim())
        .map((draft) => ({
          question_id: draft.question_id,
          question_revision: draft.question_revision,
          text: draft.text,
        })),
    };
  if (snapshot.is_current_report === false)
    throw new ApiError(
      409,
      "REPORT_NOT_CURRENT",
      "当前显示的是历史问题，请重新读取当前报告",
    );
  return {
    expected_version: task.version,
    input_revision_id: snapshot.input_revision_id,
    report_revision_id: snapshot.report_revision_id,
    answers: drafts
      .filter((draft) =>
        draft.answer_type === "select"
          ? !!draft.option_id
          : !!draft.text.trim(),
      )
      .map((draft) => ({
        question_id: draft.question_id,
        scope: "this_review",
        answer_type: draft.answer_type ?? "clarify",
        ...(draft.answer_type === "select"
          ? {
              option_id: draft.option_id,
              ...(draft.text ? { text: draft.text } : {}),
            }
          : draft.answer_type === "mark_insufficient"
            ? { reason: draft.text }
            : { text: draft.text }),
      })),
  };
}
export function revisionPayload(
  kind: "planning" | "review",
  task: Entity,
  request: string,
  reason: string,
  activities?: TaskActivity[],
) {
  return kind === "planning"
    ? {
        ...planningVersion(task),
        request,
        reason,
        ...(activities ? { task_activities: activityPayload(activities) } : {}),
      }
    : {
        expected_version: task.version,
        base_input_revision_id: task.input_revision_id ?? task.current_input_id,
        request,
        change_reason: reason,
      };
}
export function retryPayload(
  task: Entity,
  mode: "fresh" | "reuse_completed",
  reason: string,
  recoveryFallback: "stop" | "restart_fresh" = "stop",
) {
  return {
    expected_version: task.version,
    failed_job_id: task.job_id ?? task.active_job_id,
    input_revision_id: task.input_revision_id ?? task.current_input_id,
    reason,
    mode,
    ...(mode === "reuse_completed"
      ? { recovery_fallback: recoveryFallback }
      : {}),
  };
}
