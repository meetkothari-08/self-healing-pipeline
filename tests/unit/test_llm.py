from types import SimpleNamespace

import pytest

from healer.agent.schemas import PatchProposal
from healer.agent.tools import QueryInput
from healer.llm.client import AnthropicConversation, LLMError, ToolResult, ToolSpec


def response(content, stop_reason):
    usage = SimpleNamespace(
        input_tokens=5, output_tokens=3, cache_read_input_tokens=None, cache_creation_input_tokens=7
    )
    return SimpleNamespace(content=content, stop_reason=stop_reason, usage=usage)


def conversation(*responses):
    """An AnthropicConversation whose client records requests and returns prepared answers."""
    requests, waiting = [], list(responses)

    def create(**request):
        requests.append({**request, "messages": list(request["messages"])})
        return waiting.pop(0)

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    tools = [ToolSpec("query_db", "Run a query", QueryInput)]
    return AnthropicConversation(client, "some-model", "medium", "system", tools), requests


def test_tool_round_trip_keeps_the_history_unchanged():
    thinking = SimpleNamespace(type="thinking", signature="s")
    tool_use = SimpleNamespace(type="tool_use", id="t1", name="query_db", input={"sql": "select 1"})
    text = SimpleNamespace(type="text", text="{}")
    chat, requests = conversation(
        response([thinking, tool_use], "tool_use"), response([text], "end_turn")
    )

    reply = chat.send("an incident")
    assert reply.tool_calls[0].args == {"sql": "select 1"}
    assert reply.usage.fresh == 15

    chat.send("your diagnosis?", [ToolResult("t1", "one row")], schema=PatchProposal)
    first, second = requests
    assert second["messages"][:1] == first["messages"]
    assert second["messages"][1]["content"] == [thinking, tool_use]  # exactly as received
    assert [block["type"] for block in second["messages"][2]["content"]] == ["tool_result", "text"]
    assert second["tool_choice"] == {"type": "none"}
    assert second["output_config"]["format"]["type"] == "json_schema"


@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_unfinished_answers_are_errors(reason):
    chat, _ = conversation(response([], reason))
    with pytest.raises(LLMError, match=reason):
        chat.send("hello")
