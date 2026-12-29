"""Deterministic fault injection through FastAPI, LangGraph and the Responses SDK, no network."""

from collections import Counter
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from openai import OpenAI

from scenarios import materials, profiles, scripted_answer, workflows, workspace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from mock_provider import response_for, responses_request, responses_result  # noqa: E402
from app.prompts import PROMPT_VERSION  # noqa: E402
from app.schemas import AnalysisOutput  # noqa: E402

FAULTS = ("bad_json", "wrong_quote", "persistent_wrong_quote", "duplicate_tool_id")


class Provider:
    """Use the real SDK request/response codecs and replace only its HTTP transport."""

    def __init__(self, number, rows):
        self.analysis = AnalysisOutput.model_validate(
            workspace(number, rows)["analysis"]
        ).model_dump()
        self.fault = None
        self.calls = []

    def client(self, **kwargs):
        transport = httpx.MockTransport(self.respond)
        return OpenAI(
            **kwargs, http_client=httpx.Client(transport=transport, trust_env=False)
        )

    def respond(self, request):
        assert str(request.url) == "https://mock.invalid/v1/responses"
        body = responses_request(json.loads(request.content))
        self.calls.append(bool(body["tools"]))
        message = response_for(body, analysis=self.analysis)
        if self.fault and body["tools"]:
            if message.get("tool_calls"):
                if self.fault == "duplicate_tool_id":
                    message["tool_calls"] *= 2
            elif self.fault == "bad_json":
                message["content"] = "malformed"
                self.fault = None
            elif self.fault in {"wrong_quote", "persistent_wrong_quote"}:
                draft = json.loads(message["content"])
                draft["question"]["source_quote"] = "synthetic-unverified-quote"
                message["content"] = json.dumps(draft)
                if self.fault == "wrong_quote":
                    self.fault = None
        return httpx.Response(200, json=responses_result(message, "mock-codex"))


def simulate(client, provider, number, rows, totals):
    def post(path, **payload):
        r = client.post(path, json=payload)
        assert r.is_success, (number, r.status_code, r.text[:200])
        return r.json()

    item = post(
        "/api/workspaces",
        name=f"fixture-{number}",
        role=rows[0]["role"],
        materials=materials(rows),
    )
    base = "/api/workspaces/" + item["id"]
    post(base + "/analyze", mode="live")
    count = 3 if len(rows) == 2 else 5
    item = post(base + "/sessions", mode="live", count=count, max_topic_turns=3)
    session = item["sessions"][-1]
    path = base + f"/sessions/{session['id']}/answers"
    fault = FAULTS[(number - 1) % len(FAULTS)]
    provider.fault = fault
    for i in range(count):
        question = session["questions"][-1]
        payload = {
            "request_id": f"fixture-{number}-{i}",
            "expected_revision": item["revision"],
            "question_id": question["id"],
            "answer": scripted_answer(number, rows, i, question),
        }
        if i == 0 and fault in {"persistent_wrong_quote", "duplicate_tool_id"}:
            before = sum(provider.calls)
            rejected = client.post(path, json=payload)
            assert rejected.status_code == 502
            detail = rejected.json()["detail"]
            assert (
                "question.source_quote"
                if fault == "persistent_wrong_quote"
                else "编号缺失或重复"
            ) in detail
            expected = 3 if fault == "persistent_wrong_quote" else 1
            assert sum(provider.calls) - before == expected
            assert (
                client.get(base).json() == item
            )  # Includes revision, drafts, answers and decisions.
            provider.fault = None
            totals["rolled_back"] += 1
        item = post(path, **payload)
        session = item["sessions"][-1]
        assert len(session["turns"]) == i + 1
        if i == 0:
            nodes = session["trace"][-1]["loop"]["nodes"]
            if fault in {"bad_json", "wrong_quote"}:
                assert nodes.count("repair") == 1 and nodes.count("act") == 1
                totals["repaired"] += 1
            else:
                assert "repair" not in nodes
                totals["explicit_retries"] += 1
        calls = len(provider.calls)
        replay = post(path, **payload)["sessions"][-1]
        assert replay["turns"] == session["turns"] and len(provider.calls) == calls
        totals["idempotent_replays"] += 1
    saved = client.get(base).json()["sessions"][-1]
    assert saved["status"] == "completed" and len(saved["turns"]) == count
    assert len(saved["assessments"]) == count and all(
        row["status"] == "verified" for row in saved["assessments"].values()
    )
    report = saved["report"]
    assert len(report["scores"]) == 6 and report["total_score"] is not None
    assert {r["turn_id"] for r in report["reference_answers"]} == {
        t["id"] for t in saved["turns"]
    }
    totals["completed"] += 1


def evaluate():
    cases = profiles() + workflows()
    totals = Counter()
    with (
        TemporaryDirectory(prefix="offernote-runtime-") as tmp,
        patch.dict(
            os.environ,
            OFFERNOTE_API_KEY="fixture",
            OFFERNOTE_MODEL="mock-codex",
            OFFERNOTE_BASE_URL="https://mock.invalid/v1",
            OFFERNOTE_REDIS_URL="",
            OFFERNOTE_DB=str(Path(tmp) / "fixtures.sqlite3"),
        ),
    ):
        from app.main import create_app

        with TestClient(create_app(os.environ["OFFERNOTE_DB"])) as client:
            for n, rows in enumerate(cases, 1):
                provider = Provider(n, rows)
                with patch("openai.OpenAI", provider.client):
                    simulate(client, provider, n, rows, totals)
    return {
        "protocol": PROMPT_VERSION,
        "provider": "scripted Responses via httpx.MockTransport",
        "cases": len(cases),
        "faults": Counter(FAULTS[i % len(FAULTS)] for i in range(len(cases))),
        **totals,
    }


if __name__ == "__main__":
    result = evaluate()
    print(json.dumps(result, indent=2))
    if result != json.loads(
        (HERE / "runtime-results.json").read_text(encoding="utf-8")
    ):
        raise SystemExit("Runtime replay diverged from the published fixture counts.")
