"""HTTP timeout follows the same earliest parent/child deadline as perform_io."""

from datetime import UTC, datetime, timedelta

import httpx

from specflow.contract_review.profiles import dynamic_profile
from specflow.contract_review.provider import OpenAIReviewAdapter
from specflow.contract_review.schemas import CreateReview
from specflow.contract_review.worker import ReviewWorker
from specflow.llm.providers.config import OpenAICompatibleConfig


def test_child_deadline_bounds_actual_http_timeout_extensions(review_client):
    _, service, body = review_client
    seen = []

    def handle(request):
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    adapter = OpenAIReviewAdapter(
        OpenAICompatibleConfig("https://offline.invalid", "synthetic", "controlled-test", 5),
        transport=httpx.MockTransport(handle),
        execution_mode="test",
    )
    service.profiles["controlled-test-v1"] = dynamic_profile(
        "controlled-test-v1", "controlled-test", delegation=False, provider_binding=adapter.binding
    )
    service.create(CreateReview.model_validate(body), "child-timeout")
    worker = ReviewWorker(service, adapter)
    service.worker = worker
    worker.ledger.start()
    context = worker.ledger.claim()
    context["started_monotonic"] = 0
    context["child_deadline"] = (
        (datetime.now(UTC) + timedelta(seconds=0.5)).isoformat().replace("+00:00", "Z")
    )
    try:
        worker.model_call(context, "analysis", {"purpose": "Synthetic timeout extension probe"}, [])
        assert 0 < seen[0]["pool"] <= 0.5 and 0 < seen[0]["read"] <= 0.5
    finally:
        worker.ledger.fail(context, "INTERRUPTED", 0)
        adapter.close()
