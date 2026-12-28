"""The only place that knows about a specific LLM provider.

The agent talks to a `Conversation`. Supporting another provider means writing one more
class with a `send` method; nothing in the agent changes.
"""

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
from pydantic import BaseModel


class LLMError(Exception):
    """The provider failed or declined, after the SDK's own retries."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class Usage:
    input: int = 0  # not served from the cache
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    @property
    def fresh(self) -> int:
        """Tokens processed for the first time. Every turn re-sends the whole conversation,
        so counting cached tokens again would make long investigations look far bigger."""
        return self.input + self.cache_write + self.output


@dataclass(frozen=True)
class Reply:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = Usage()
    latency_ms: int = 0


class Conversation(Protocol):
    def send(
        self,
        text: str | None = None,
        tool_results: Sequence[ToolResult] = (),
        schema: type[BaseModel] | None = None,
    ) -> Reply:
        """Add a user turn and return the reply. With `schema`, the reply is JSON of that shape
        and no tools are called."""
        ...


class AnthropicConversation:
    """History is append-only: that keeps the prompt cache valid, and the API requires the
    model's thinking blocks to be sent back exactly as they came."""

    MAX_OUTPUT_TOKENS = 8000

    def __init__(
        self,
        client: anthropic.Anthropic,
        model: str,
        effort: str,
        system: str,
        tools: Sequence[ToolSpec] = (),
    ) -> None:
        self._client = client
        self._fixed: dict[str, Any] = {
            "model": model,
            "max_tokens": self.MAX_OUTPUT_TOKENS,
            "system": system,
            "cache_control": {"type": "ephemeral"},
        }
        if tools:
            self._fixed["tools"] = [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.input_model.model_json_schema(),
                }
                for tool in tools
            ]
        self._has_tools = bool(tools)
        self._effort = effort
        self._messages: list[dict[str, Any]] = []

    def send(
        self,
        text: str | None = None,
        tool_results: Sequence[ToolResult] = (),
        schema: type[BaseModel] | None = None,
    ) -> Reply:
        content: list[dict[str, Any]] = [
            {
                "type": "tool_result",
                "tool_use_id": result.call_id,
                "content": result.content,
                "is_error": result.is_error,
            }
            for result in tool_results
        ]
        if text:
            content.append({"type": "text", "text": text})
        self._messages.append({"role": "user", "content": content})

        request = {**self._fixed, "messages": self._messages}
        request["output_config"] = {"effort": self._effort}
        if schema:
            request["output_config"]["format"] = {
                "type": "json_schema",
                "schema": anthropic.transform_schema(schema),
            }
            if self._has_tools:
                request["tool_choice"] = {"type": "none"}

        started = time.monotonic()
        try:
            response = self._client.messages.create(**request)
        except anthropic.APIStatusError as exc:
            raise LLMError(f"API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"could not reach the API: {exc}") from exc
        if response.stop_reason not in ("end_turn", "tool_use"):
            raise LLMError(f"the model stopped early: {response.stop_reason}")

        self._messages.append({"role": "assistant", "content": response.content})
        usage = response.usage
        return Reply(
            text="".join(block.text for block in response.content if block.type == "text"),
            tool_calls=[
                ToolCall(block.id, block.name, dict(block.input))
                for block in response.content
                if block.type == "tool_use"
            ],
            usage=Usage(
                usage.input_tokens,
                usage.output_tokens,
                usage.cache_read_input_tokens or 0,
                usage.cache_creation_input_tokens or 0,
            ),
            latency_ms=int(1000 * (time.monotonic() - started)),
        )


class ScriptedConversation:
    """Returns prepared replies, so tests exercise the whole agent without an API."""

    def __init__(self, replies: Sequence[Reply]) -> None:
        self._replies = list(replies)
        self.received: list[tuple[str | None, list[ToolResult]]] = []

    def send(
        self,
        text: str | None = None,
        tool_results: Sequence[ToolResult] = (),
        schema: type[BaseModel] | None = None,
    ) -> Reply:
        self.received.append((text, list(tool_results)))
        return self._replies.pop(0)


def start_conversation(
    provider: str,
    api_key: str,
    model: str,
    effort: str,
    system: str,
    tools: Sequence[ToolSpec] = (),
) -> Conversation:
    if provider == "anthropic":
        # Without a key, the SDK falls back to its own environment variables or sign-in.
        client = anthropic.Anthropic(api_key=api_key or None, timeout=120)
        return AnthropicConversation(client, model, effort, system, tools)
    raise ValueError(f"unknown LLM provider {provider!r}")
