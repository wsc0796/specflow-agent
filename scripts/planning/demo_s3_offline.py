"""Actual local-encoder product story; only remote task/reviewer I/O is controlled."""

import argparse
import json
import time
from pathlib import Path

import httpx
from evaluate_retrieval import PROFILE, CorpusAdapter, checked, product, save, setup
from fastapi.testclient import TestClient

from specflow.contract_review.common import canonical


class StoryAdapter(CorpusAdapter):
    def complete(self, payload):
        data = json.loads(payload["messages"][1]["content"])
        if "candidate_plan" in data:
            return super().complete(payload)
        self.requests.append(data)
        observations = data["observations"]
        if not observations:
            value = self.tool({"tool": "build_index"})
        elif len(observations) == 1:
            value = self.tool(
                {
                    "tool": "retrieve",
                    "query": "如何分页并继续上次的位置",
                    "mode": "hybrid",
                    "path_prefixes": ["notes"],
                    "limit": 5,
                }
            )
        elif len(observations) == 2:
            candidate = observations[1]["result"]["candidates"][0]
            assert candidate["kind"] == "candidate_memory"
            assert candidate["path"] == "notes/page_navigation.md"
            source = candidate["source_refs"][0]
            value = self.tool(
                {
                    "tool": "read_file",
                    "path": source["path"],
                    "start_line": source["start_line"],
                    "end_line": source["end_line"],
                }
            )
        elif not data["memory_uses"]:
            candidate = observations[1]["result"]["candidates"][0]
            refs = [item["evidence_id"] for item in observations[2]["result"]["evidence"]]
            value = {
                "schema_version": "planning.s2.v1",
                "action": "record_progress",
                "conclusions": [
                    {
                        "id": "current-pagination",
                        "statement": "当前原文描述有界分页和续页游标。",
                        "evidence_refs": refs,
                    }
                ],
                "memory_uses": [
                    {
                        "entry_id": candidate["source_id"],
                        "outcome": "adopted",
                        "reason": "逐项核验当前固定来源原文；采用为调查线索，未升级为正式规则。",
                        "current_evidence_refs": refs,
                    }
                ],
            }
        else:
            refs = [item["evidence_id"] for item in observations[2]["result"]["evidence"]]
            assert data["rules_basis"]["active"]
            value = {
                "schema_version": "planning.s2.v1",
                "action": "propose_plan",
                "delivery": "complete",
                "plan": {
                    "schema_version": "planning-plan.s2.v1",
                    "goal": "说明如何调查有界分页与游标接续。",
                    "constraints": ["候选只作调查线索，正式引用仍来自当前已接受原文。"],
                    "existing_behavior": ["当前固定原文说明分页返回有界页和continuation cursor。"],
                    "recommendation": "后续按实际接口保留游标，继续取页直至next cursor为空。",
                    "scope": ["合成固定夹具的检索、原文核验与规划工程链路。"],
                    "failure_and_rollback": ["索引或候选后处理失败独立记录，不回滚既有交付。"],
                    "steps": ["实现阶段按实际接口设计分页客户端，并验证完整/空页与结束条件。"],
                    "changes": ["依据当前原文核验候选；没有自动执行或成功经验升级。"],
                    "evidence_refs": refs,
                    "acceptance": [
                        {
                            "criterion": "分页终止和游标接续符合真实接口合同。",
                            "method": "实现后再运行相应测试，当前NOT_RUN。",
                            "evidence_refs": refs,
                        }
                    ],
                    "limitations": [
                        "远程任务模型与Reviewer为受控替身；本轮仅CPU embedding为真实模型。",
                        "业务方案质量、执行成功与ROI仍未验证。",
                    ],
                },
            }
        return {"content": canonical(value), "usage": {"input_tokens": 1, "output_tokens": 1}}

    @staticmethod
    def tool(arguments):
        return {"schema_version": "planning.s2.v1", "action": "read_tool", "arguments": arguments}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument(
        "--dev", type=Path, default=Path("benchmarks/planning/retrieval-dev-v1.json")
    )
    args = parser.parse_args()
    data = json.loads(args.dev.read_text(encoding="utf-8"))

    def blocked(*args, **kwargs):
        raise AssertionError("Remote HTTP forbidden in the local S3 story")

    httpx.HTTPTransport.handle_request = blocked
    httpx.AsyncHTTPTransport.handle_async_request = blocked
    setup(args.root, data["corpus"], args.model)
    manifest = json.loads((args.root / "setup-manifest.json").read_text(encoding="utf-8"))
    adapter = StoryAdapter(data["corpus"])
    app = product(args.root, args.model, adapter)
    with TestClient(app) as client:
        client.headers["X-API-Key"] = "local-retrieval-dev-fixture"
        rule = checked(
            client.post(
                f"/api/v1/projects/{manifest['project_id']}/project-rules",
                json={
                    "operation": "confirm",
                    "expected_ruleset_version": 0,
                    "text": "候选只是线索，正式引用前必须接受当前原文；不自动执行实施任务。",
                    "scope": {"scope_kind": "project"},
                    "reason": "本工程故事显式规则。",
                },
                headers={"Idempotency-Key": "story-rule"},
            ),
            201,
        )
        request = {
            "project_id": manifest["project_id"],
            "request": "调查分页及继续上次读取的位置，给出可交接方案。",
            "source": {"kind": "git_commit", "commit_sha": manifest["commit_sha"]},
            "documents": [
                {
                    "document_key": item["path"],
                    "path": str(args.root / "authorized_documents" / item["path"]),
                }
                for item in data["corpus"]
                if item["kind"] == "knowledge_document"
            ],
            "execution_profile_id": PROFILE["profile_id"],
        }
        accepted = checked(
            client.post(
                "/api/v1/planning-requests", json=request, headers={"Idempotency-Key": "story"}
            ),
            202,
        )
        base = "/api/v1/planning-requests/" + accepted["planning_id"]
        deadline = time.monotonic() + 120
        while True:
            state = checked(client.get(base))
            if state["phase"] == "delivered":
                break
            if state["phase"] in ("blocked_runtime", "failed") or time.monotonic() > deadline:
                raise RuntimeError(canonical(state))
            time.sleep(0.05)
        plan = checked(client.get(base + "/plan"))
        markdown = client.get(base + "/plan?format=markdown")
        assert markdown.status_code == 200
        domain = app.state.contract_reviews.planning
        with domain.store.read() as conn:
            events = [
                {"body": json.loads(row["body"]), "payload": json.loads(row["payload"])}
                for row in conn.exec_driver_sql(
                    "SELECT body,payload FROM contract_review_events WHERE "
                    "review_id=? ORDER BY event_seq",
                    (accepted["planning_id"],),
                ).mappings()
            ]
            cp, checkpoint = domain.checkpoint(conn, accepted["planning_id"])
            assert (
                conn.exec_driver_sql("SELECT count(*) FROM project_contract_decisions").scalar_one()
                == 1
            )
        types = [event["body"]["event_type"] for event in events]
        for kind in ("retrieved", "projected", "adopted", "planning_published"):
            assert kind in types, types
        evidence = checkpoint["observations"][2]["result"]["evidence"]
        assert evidence[0]["path"] == "_fixture_provenance/c05.txt"
        assert len(checkpoint["memory_use_refs"]) == 1
        assert state["retrieval_index"]["encoder"]["provider"] == "CPUExecutionProvider"
        save(
            args.root / "story-report.json",
            {
                "planning_id": accepted["planning_id"],
                "input_id": accepted["input_id"],
                "plan_id": state["current_plan_id"],
                "rule": rule,
                "state": state,
                "plan": plan,
                "raw_evidence": evidence,
                "event_types": types,
                "model_io": "controlled-remote-substitute",
                "embedding": "actual-fixed-local-CPU",
                "business_semantics": "NOT_RUN",
                "automatic_rule_promotions": 0,
            },
        )
        save(args.root / "story-events.json", events)
        save(args.root / "story-projections.json", adapter.requests)
        (args.root / "story-plan.md").write_text(markdown.text, encoding="utf-8")
    print(
        canonical(
            {
                "story": "actual API→Worker→local semantic retrieval→accepted "
                "original→adopted candidate→review→plan",
                "report": str(args.root / "story-report.json"),
                "business_semantics": "NOT_RUN",
            }
        )
    )


if __name__ == "__main__":
    main()
