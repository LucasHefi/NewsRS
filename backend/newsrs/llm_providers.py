"""Bounded, single-attempt text adapters; not yet exposed by the application API."""
from dataclasses import dataclass, field
import json
from urllib.parse import urlsplit

import httpx

from .llm_contract import ProviderError, ProviderFailure, ProviderRequest, ProviderResult

MAX_REQUEST_BYTES = 512 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024


def _credential(value: str) -> str:
    # Credentials never enter URLs, representations, error messages, or the database.
    if (not isinstance(value, str) or not value or len(value) > 4096
            or any(not 33 <= ord(ch) <= 126 for ch in value)):
        raise ProviderError(ProviderFailure.CONFIGURATION)
    return value


def _local_endpoint(base: str) -> str:
    try:
        parts = urlsplit(base)
        port = parts.port
        if (parts.scheme != "http" or parts.hostname not in {"127.0.0.1", "::1"}
                or parts.username is not None or parts.password is not None
                or parts.path not in {"", "/", "/v1", "/v1/"}
                or parts.query or parts.fragment or (port is not None and not 1 <= port <= 65535)):
            raise ValueError
        host = "[::1]" if parts.hostname == "::1" else "127.0.0.1"
        return f"http://{host}{':' + str(port) if port is not None else ''}/v1/chat/completions"
    except (ValueError, TypeError):
        raise ProviderError(ProviderFailure.CONFIGURATION) from None


def _failure(status: int) -> ProviderFailure:
    if status in (401, 403):
        return ProviderFailure.AUTHENTICATION
    if status == 429:
        return ProviderFailure.RATE_LIMIT
    return ProviderFailure.REMOTE


async def _post(url: str, headers: dict[str, str], payload: dict, timeout: float,
                transport: httpx.AsyncBaseTransport | None) -> dict:
    try:
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_REQUEST_BYTES:
            raise ProviderError(ProviderFailure.CONFIGURATION)
        async with httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False,
                                     trust_env=False) as client:
            async with client.stream("POST", url, headers={**headers, "Content-Type": "application/json",
                                     "Accept-Encoding": "identity"}, content=encoded) as response:
                if response.status_code != 200:
                    raise ProviderError(_failure(response.status_code))
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ProviderError(ProviderFailure.REMOTE)
                data = bytearray()
                async for chunk in response.aiter_raw():
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE_BYTES:
                        raise ProviderError(ProviderFailure.REMOTE)
        decoded = json.loads(data)
        if not isinstance(decoded, dict):
            raise ProviderError(ProviderFailure.REMOTE)
        return decoded
    except ProviderError:
        raise
    except httpx.TimeoutException:
        raise ProviderError(ProviderFailure.TIMEOUT) from None
    except httpx.RequestError:
        raise ProviderError(ProviderFailure.NETWORK) from None
    except (ValueError, UnicodeError, TypeError, RecursionError):
        raise ProviderError(ProviderFailure.REMOTE) from None


def _usage(value: object, input_key: str, output_key: str) -> tuple[int | None, int | None]:
    if value is None:
        return None, None
    if not isinstance(value, dict):
        raise ProviderError(ProviderFailure.REMOTE)
    counts = value.get(input_key), value.get(output_key)
    if any(v is not None and (type(v) is not int or v < 0) for v in counts):
        raise ProviderError(ProviderFailure.REMOTE)
    return counts


def _result(text: str, model: object, usage: tuple[int | None, int | None]) -> ProviderResult:
    if not isinstance(model, str):
        raise ProviderError(ProviderFailure.REMOTE)
    return ProviderResult(text=text, model=model, input_tokens=usage[0], output_tokens=usage[1])


@dataclass(frozen=True)
class OpenAIProvider:
    api_key: str = field(repr=False)
    transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False, compare=False)

    async def generate(self, request: ProviderRequest) -> ProviderResult:
        if request.max_output_tokens < 16:
            raise ProviderError(ProviderFailure.CONFIGURATION)
        data = await _post("https://api.openai.com/v1/responses",
            {"Authorization": "Bearer " + _credential(self.api_key)},
            {"model": request.model, "instructions": request.input.system_instruction,
             "input": request.input.source_message, "max_output_tokens": request.max_output_tokens,
             "store": False}, request.timeout_seconds, self.transport)
        if data.get("status") == "incomplete":
            raise ProviderError(ProviderFailure.INCOMPLETE)
        if data.get("status") != "completed" or not isinstance(data.get("output"), list):
            raise ProviderError(ProviderFailure.REMOTE)
        texts = []
        for item in data["output"]:
            if not isinstance(item, dict):
                raise ProviderError(ProviderFailure.REMOTE)
            if item.get("type") == "reasoning":
                continue
            if (item.get("type") != "message" or item.get("role") != "assistant"
                    or item.get("status") != "completed" or not isinstance(item.get("content"), list)):
                raise ProviderError(ProviderFailure.REMOTE)
            for part in item["content"]:
                if isinstance(part, dict) and part.get("type") == "refusal":
                    raise ProviderError(ProviderFailure.REFUSED)
                if not isinstance(part, dict) or part.get("type") != "output_text" or not isinstance(part.get("text"), str):
                    raise ProviderError(ProviderFailure.REMOTE)
                texts.append(part["text"])
        return _result("".join(texts), data.get("model"), _usage(data.get("usage"), "input_tokens", "output_tokens"))


@dataclass(frozen=True)
class AnthropicProvider:
    api_key: str = field(repr=False)
    transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False, compare=False)

    async def generate(self, request: ProviderRequest) -> ProviderResult:
        data = await _post("https://api.anthropic.com/v1/messages",
            {"x-api-key": _credential(self.api_key), "anthropic-version": "2023-06-01"},
            {"model": request.model, "system": request.input.system_instruction,
             "messages": [{"role": "user", "content": request.input.source_message}],
             "max_tokens": request.max_output_tokens}, request.timeout_seconds, self.transport)
        if data.get("stop_reason") in {"max_tokens", "model_context_window_exceeded"}:
            raise ProviderError(ProviderFailure.INCOMPLETE)
        if data.get("stop_reason") == "refusal":
            raise ProviderError(ProviderFailure.REFUSED)
        if data.get("stop_reason") != "end_turn" or not isinstance(data.get("content"), list):
            raise ProviderError(ProviderFailure.REMOTE)
        texts = []
        for part in data["content"]:
            if not isinstance(part, dict) or part.get("type") != "text" or not isinstance(part.get("text"), str):
                raise ProviderError(ProviderFailure.REMOTE)
            texts.append(part["text"])
        return _result("".join(texts), data.get("model"), _usage(data.get("usage"), "input_tokens", "output_tokens"))


@dataclass(frozen=True)
class LocalOpenAICompatibleProvider:
    base_url: str = field(repr=False)
    transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False, compare=False)

    async def generate(self, request: ProviderRequest) -> ProviderResult:
        data = await _post(_local_endpoint(self.base_url), {},
            {"model": request.model, "messages": [
                {"role": "system", "content": request.input.system_instruction},
                {"role": "user", "content": request.input.source_message}],
             "max_tokens": request.max_output_tokens, "stream": False}, request.timeout_seconds, self.transport)
        choices = data.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ProviderError(ProviderFailure.REMOTE)
        choice = choices[0]
        message = choice.get("message")
        if choice.get("finish_reason") == "length":
            raise ProviderError(ProviderFailure.INCOMPLETE)
        if isinstance(message, dict) and message.get("refusal"):
            raise ProviderError(ProviderFailure.REFUSED)
        if (choice.get("finish_reason") != "stop" or not isinstance(message, dict)
                or message.get("role") != "assistant" or not isinstance(message.get("content"), str)
                or message.get("refusal") or message.get("tool_calls")):
            raise ProviderError(ProviderFailure.REMOTE)
        return _result(message["content"], data.get("model"), _usage(data.get("usage"), "prompt_tokens", "completion_tokens"))
