import asyncio
import gzip
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from newsrs.llm_contract import (ProviderError, ProviderFailure, ProviderRequest,
                                 SourceContext, execute_provider, prepare_input)
from newsrs.llm_providers import (AnthropicProvider, LocalOpenAICompatibleProvider,
                                  OpenAIProvider, MAX_RESPONSE_BYTES)


class ByteStream(httpx.AsyncByteStream):
    def __init__(self, content):
        self.content = content

    async def __aiter__(self):
        yield self.content


def response(status, *, json_body=None, content=None, headers=None, text=None):
    if json_body is not None:
        content = json.dumps(json_body).encode("utf-8")
    if text is not None:
        content = text.encode("utf-8")
    return httpx.Response(status, headers=headers, stream=ByteStream(content or b""))


def request():
    source = SourceContext("r1", "Zdroj", "https://example.org", "Nedůvěryhodná zpráva", None, None)
    return ProviderRequest("chosen-model", prepare_input("Napiš píseň", source), max_output_tokens=100)


def run(provider):
    return asyncio.run(execute_provider(provider, request()))


def test_openai_request_and_response_are_separated_and_no_store():
    seen = []
    def handler(req):
        seen.append(req)
        body = json.loads(req.content)
        assert str(req.url) == "https://api.openai.com/v1/responses"
        assert req.headers["authorization"] == "Bearer secret"
        assert body["store"] is False
        assert "Nedůvěryhodná zpráva" not in body["instructions"]
        assert "Nedůvěryhodná zpráva" in body["input"]
        assert body["model"] == "chosen-model" and body["max_output_tokens"] == 100
        return response(200, json_body={"status": "completed", "model": "actual-model", "output": [
            {"type": "reasoning"}, {"type": "message", "role": "assistant", "status": "completed",
                                    "content": [{"type": "output_text", "text": "Sloka"}]}],
            "usage": {"input_tokens": 15, "output_tokens": 5}})
    provider = OpenAIProvider("secret", httpx.MockTransport(handler))
    result = run(provider)
    assert (result.text, result.model, result.input_tokens, result.output_tokens) == ("Sloka", "actual-model", 15, 5)
    assert "secret" not in repr(provider) and len(seen) == 1


def test_anthropic_request_and_response():
    def handler(req):
        body = json.loads(req.content)
        assert str(req.url) == "https://api.anthropic.com/v1/messages"
        assert req.headers["x-api-key"] == "secret"
        assert req.headers["anthropic-version"] == "2023-06-01"
        assert "Nedůvěryhodná zpráva" not in body["system"]
        assert "Nedůvěryhodná zpráva" in body["messages"][0]["content"]
        return response(200, json_body={"stop_reason": "end_turn", "model": "m", "content": [
            {"type": "text", "text": "Sloka"}], "usage": {"input_tokens": 3, "output_tokens": 2}})
    assert run(AnthropicProvider("secret", httpx.MockTransport(handler))).text == "Sloka"


def test_local_endpoint_is_loopback_only_and_never_sends_cloud_key():
    def handler(req):
        assert str(req.url) == "http://127.0.0.1:11434/v1/chat/completions"
        assert "authorization" not in req.headers
        body = json.loads(req.content)
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        return response(200, json_body={"model": "local", "choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": "Sloka"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
    assert run(LocalOpenAICompatibleProvider("http://127.0.0.1:11434/v1", httpx.MockTransport(handler))).text == "Sloka"
    for address in ("http://localhost:11434", "http://192.168.1.2:1234", "https://127.0.0.1", 
                    "http://127.0.0.1@evil.example", "http://127.0.0.1/v1?key=secret", "http://127.0.0.1/other"):
        with pytest.raises(ProviderError) as error:
            run(LocalOpenAICompatibleProvider(address, httpx.MockTransport(handler)))
        assert error.value.category is ProviderFailure.CONFIGURATION


@pytest.mark.parametrize(("status", "category"), [(302, ProviderFailure.REMOTE), (401, ProviderFailure.AUTHENTICATION),
    (403, ProviderFailure.AUTHENTICATION), (429, ProviderFailure.RATE_LIMIT), (500, ProviderFailure.REMOTE)])
def test_upstream_errors_are_sanitized_and_never_retried(status, category):
    calls = []
    def handler(req):
        calls.append(req)
        return response(status, headers={"location": "https://evil.example"}, text="secret private body")
    with pytest.raises(ProviderError) as error:
        run(OpenAIProvider("secret", httpx.MockTransport(handler)))
    assert error.value.category is category and "secret" not in str(error.value)
    assert len(calls) == 1


@pytest.mark.parametrize("response,category", [
    (response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1)), ProviderFailure.REMOTE),
    (response(200, content=b"invalid-json"), ProviderFailure.REMOTE),
    (response(200, headers={"content-encoding": "gzip"}, content=gzip.compress(b"invalid")), ProviderFailure.REMOTE),
    (response(200, json_body={"status": "incomplete", "output": [], "model": "m"}), ProviderFailure.INCOMPLETE),
    (response(200, json_body={"status": "completed", "output": [{"type": "message", "role": "assistant",
        "status": "completed", "content": [{"type": "refusal", "refusal": "sensitive"}]}], "model": "m"}), ProviderFailure.REFUSED),
])
def test_malformed_or_partial_response_is_rejected(response, category):
    with pytest.raises(ProviderError) as error:
        run(OpenAIProvider("secret", httpx.MockTransport(lambda req: response)))
    assert error.value.category is category


def test_network_failure_is_sanitized():
    def handler(req):
        raise httpx.ConnectError("secret private body", request=req)
    with pytest.raises(ProviderError) as error:
        run(OpenAIProvider("secret", httpx.MockTransport(handler)))
    assert error.value.category is ProviderFailure.NETWORK and "secret" not in str(error.value)


def test_local_provider_over_real_loopback_socket():
    received = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            received.append((self.path, self.headers.get("Authorization"),
                             json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = json.dumps({"model": "local", "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": "Skutečné místní spojení"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    except PermissionError:
        pytest.skip("Prostředí nepovoluje otevřít místní testovací port.")
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        provider = LocalOpenAICompatibleProvider(f"http://127.0.0.1:{server.server_port}")
        assert run(provider).text == "Skutečné místní spojení"
    finally:
        server.shutdown()
        server.server_close()
        worker.join()
    assert len(received) == 1 and received[0][0] == "/v1/chat/completions" and received[0][1] is None


@pytest.mark.parametrize("provider_class, body", [
    (AnthropicProvider, {"model": "m", "stop_reason": "max_tokens", "content": [{"type": "text", "text": "partial"}]}),
    (LocalOpenAICompatibleProvider, {"model": "m", "choices": [{"finish_reason": "length",
        "message": {"role": "assistant", "content": "partial"}}]}),
])
def test_other_providers_reject_truncated_output(provider_class, body):
    first_arg = "secret" if provider_class is AnthropicProvider else "http://127.0.0.1"
    provider = provider_class(first_arg, httpx.MockTransport(lambda req: response(200, json_body=body)))
    with pytest.raises(ProviderError) as error:
        run(provider)
    assert error.value.category is ProviderFailure.INCOMPLETE
