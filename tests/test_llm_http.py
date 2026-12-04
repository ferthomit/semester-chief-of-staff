"""The real SDK over real HTTP, against a local fake of Parley (Dec 3).

Every other test replaces the provider with a fake object, so none of them built an OpenAI
client. On the live app, the timeout object chief.llm passed to the SDK raised TypeError when
the client was made (httpx 0.x Timeout given to httpx2 2.17), and every AI call failed: Ask
said "The assistant could not answer (TypeError)". These tests make a real client and real
requests, so that kind of break shows up here first."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from chief import ask, llm
from tests.test_lean import lean_env, new_app  # noqa: F401


def _completion(message: dict, finish: str) -> dict:
    return {"id": "x", "object": "chat.completion", "created": 1, "model": "gpt-5.4-mini",
            "choices": [{"index": 0, "finish_reason": finish, "message": message}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940,
                      "prompt_tokens_details": {"cached_tokens": 0}}}


class FakeParley:
    """Answers POST /v1/chat/completions with the next canned completion; records requests."""

    def __init__(self, replies: list[dict]):
        self.replies, self.requests = list(replies), []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.requests.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization")})
                data = json.dumps(outer.replies.pop(0)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture(autouse=True)
def _lean(lean_env):
    yield


def test_the_timeout_is_built_with_the_http_library_the_sdks_use():
    import httpx2
    t = llm._timeout(55)
    assert isinstance(t, httpx2.Timeout) and t.read == 55 and t.connect == llm.CONNECT_TIMEOUT_S
    import openai
    client = openai.OpenAI(api_key="test-key-not-real", base_url="http://127.0.0.1:9/v1", timeout=t, max_retries=0)
    client.with_options(timeout=llm._timeout(20), max_retries=0)       # what each call does near a deadline


def test_ask_answers_through_the_real_sdk_and_http():
    ws = new_app().session_state["plan_ws"]
    srv = FakeParley([
        _completion({"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function",
                     "function": {"name": "assignment",
                                  "arguments": json.dumps({"query": "Problem Set 6", "course": "FIN 556"})}}]},
                    "tool_calls"),
        _completion({"role": "assistant", "content": "Problem Set 6 (FIN 556 DFE) is due Sun Dec 6, 1:00 PM."}, "stop"),
    ])
    try:
        cfg = llm.LLMConfig(provider="openai", api_key="test-key-not-real", model="gpt-5.4-mini", base_url=srv.url)
        out = ask.run("Can you point me to Problem Set 6 of FIN 556?", ws, cfg, labels=ws.labels())
    finally:
        srv.close()
    assert out.status == "ok", out
    assert "Problem Set 6" in out.text and out.sources and out.sources[0][0] == "item"
    assert len(srv.requests) == 2 and srv.requests[0]["path"] == "/v1/chat/completions"
    assert [t["function"]["name"] for t in srv.requests[0]["body"]["tools"]] == [t["name"] for t in ask.TOOLS]
    assert srv.requests[1]["body"]["messages"][-1]["role"] == "tool"          # the tool result went back
    assert out.cost_usd > 0


def test_the_agent_provider_makes_a_real_request():
    srv = FakeParley([_completion({"role": "assistant", "content": "Done."}, "stop")])
    try:
        p = llm.make_provider(llm.LLMConfig(provider="openai", api_key="test-key-not-real", base_url=srv.url))
        import time
        p.deadline = time.monotonic() + 30
        p.start("system", "user")
        turn = p.step([])
    finally:
        srv.close()
    assert turn.text == "Done." and turn.stop == "end" and turn.usage.cost_usd > 0
