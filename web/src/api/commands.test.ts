import { describe, expect, it } from "vitest";
import {
  answerPayload,
  answerableQuestion,
  revisionPayload,
  retryPayload,
} from "./commands";

describe("separate existing review and planning contracts", () => {
  it("uses authoritative applicability rather than the immutable original question status", () => {
    expect(
      answerableQuestion("planning", {
        status: "open",
        applicability: "answered",
        answer_applicability: "current",
      }),
    ).toBe(false);
    expect(
      answerableQuestion("planning", { status: "open", applicability: "open" }),
    ).toBe(true);
    expect(
      answerableQuestion("planning", {
        status: "open",
        applicability: "withdrawn",
      }),
    ).toBe(false);
    expect(answerableQuestion("review", { answer_status: "unanswered" })).toBe(
      true,
    );
  });
  const task = {
    version: 7,
    input_id: "pi-1",
    control_version: 2,
    input_revision_id: "ri-1",
    job_id: "job-1",
  };
  it("planning answers bind the current input and each question revision", () => {
    expect(
      answerPayload("planning", task, {}, [
        { question_id: "q", question_revision: 3, text: "仅查看" },
      ]),
    ).toEqual({
      expected_input_id: "pi-1",
      expected_control_version: 2,
      answers: [{ question_id: "q", question_revision: 3, text: "仅查看" }],
    });
  });
  it("planning revision freezes a canonical explicit activity set without changing review revisions", () => {
    expect(
      revisionPayload("planning", task, "新要求", "活动调整", [
        "plan_configuration_change",
        "investigate",
        "investigate",
      ]),
    ).toEqual({
      expected_input_id: "pi-1",
      expected_control_version: 2,
      request: "新要求",
      reason: "活动调整",
      task_activities: {
        version: "task-activities.v1",
        activities: ["investigate", "plan_configuration_change"],
      },
    });
    expect(
      revisionPayload("review", task, "新要求", "原因", ["investigate"]),
    ).not.toHaveProperty("task_activities");
  });
  it("review answers use report ownership and local answer variants, not planning schema", () => {
    expect(
      answerPayload(
        "review",
        task,
        { input_revision_id: "ri-1", report_revision_id: "report-1" },
        [
          { question_id: "q1", text: "说明", answer_type: "clarify" },
          {
            question_id: "q2",
            text: "",
            answer_type: "select",
            option_id: "o1",
          },
          {
            question_id: "q3",
            text: "证据仍缺",
            answer_type: "mark_insufficient",
          },
        ],
      ),
    ).toEqual({
      expected_version: 7,
      input_revision_id: "ri-1",
      report_revision_id: "report-1",
      answers: [
        {
          question_id: "q1",
          scope: "this_review",
          answer_type: "clarify",
          text: "说明",
        },
        {
          question_id: "q2",
          scope: "this_review",
          answer_type: "select",
          option_id: "o1",
        },
        {
          question_id: "q3",
          scope: "this_review",
          answer_type: "mark_insufficient",
          reason: "证据仍缺",
        },
      ],
    });
  });
  it("does not submit historical review questions", () => {
    expect(() =>
      answerPayload("review", task, { is_current_report: false }, []),
    ).toThrow("历史问题");
  });
  it("review revisions and explicit retry retain the original contract field names", () => {
    expect(revisionPayload("review", task, "新要求", "范围变更")).toEqual({
      expected_version: 7,
      base_input_revision_id: "ri-1",
      request: "新要求",
      change_reason: "范围变更",
    });
    expect(retryPayload(task, "fresh", "重新调查")).not.toHaveProperty(
      "recovery_fallback",
    );
    expect(retryPayload(task, "reuse_completed", "恢复", "stop")).toMatchObject(
      {
        mode: "reuse_completed",
        recovery_fallback: "stop",
        failed_job_id: "job-1",
      },
    );
  });
});
