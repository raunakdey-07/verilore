"""What an assistant is offered by default is the job, and little else (#380).

Every tool's description and schema is read by the model before it asks anything.
Nineteen of them cost about 26,000 tokens, most of it the same response schema
written out eleven times, and the first question had to be nested inside a
`request` object that weak models got wrong.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from verilore.api.models.memory import MemoryRequest, MemoryResponse, State

DEFAULT = {
    "memory_brief",
    "memory_check",
    "memory_recall",
    "memory_history",
    "memory_remember",
    "list_corpora",
}


@pytest.fixture
def server(monkeypatch):
    import verilore.mcp_server as mcp_server

    manager = mcp_server.mcp._tool_manager
    monkeypatch.setattr(manager, "_tools", dict(manager._tools))
    return mcp_server


@pytest.fixture
def service(monkeypatch):
    import verilore.api.services.memory_public as module

    answer = MemoryResponse(query="q", corpus="docs", state=State(as_of="2026-01-01T00:00:00Z"))
    monkeypatch.setattr(module, "execute", AsyncMock(return_value=answer))
    return module


@pytest.mark.parametrize("unset", [None, "", "  ", "default"])
def test_six_tools_are_offered_when_nothing_is_set(server, unset):
    assert set(server.apply_tool_profile(unset)) == DEFAULT


async def test_the_default_set_costs_a_model_under_three_thousand_tokens(server):
    server.apply_tool_profile(None)
    listed = [
        t.model_dump(by_alias=True, exclude_none=True, mode="json")
        for t in await server.mcp.list_tools()
    ]
    # Three characters a token is more than any current tokenizer spends on this
    # text, so the bound holds without shipping one.
    size = len(json.dumps(listed, ensure_ascii=False)) + len(server.INSTRUCTIONS)
    assert size / 3 < 3000, f"about {size // 3} tokens"


async def test_a_question_and_a_corpus_are_all_recall_needs(server, service):
    result = await server.mcp.call_tool("memory_recall", {"question": "Which?", "corpus": "docs"})
    assert not result.is_error
    service.execute.assert_awaited_once_with("query", MemoryRequest(query="Which?", corpus="docs"))
    text = result.content[0].text
    assert text.startswith("No memory matched that question.")
    assert "verilore explain" not in text, "a command line hint is no use to a model"
    assert result.structured_content is None


async def test_full_returns_the_whole_object(server, service):
    result = await server.mcp.call_tool(
        "memory_recall", {"question": "Which?", "corpus": "docs", "full": True}
    )
    assert result.structured_content == service.execute.return_value.public_dict()
    assert json.loads(result.content[0].text) == result.structured_content


@pytest.mark.parametrize(
    "tool,operation", [("memory_recall", "query"), ("memory_history", "history")]
)
async def test_the_nested_form_older_clients_send_still_returns_the_object(
    server, service, tool, operation
):
    body = {"corpus": "docs", "query": "Which?", "as_of": "2026-01-01T00:00:00Z"}
    result = await server.mcp.call_tool(tool, {"request": body})
    assert result.structured_content == service.execute.return_value.public_dict()
    service.execute.assert_awaited_once_with(operation, MemoryRequest(**body))


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"question": "Which?"},
        {"corpus": "docs"},
        {"question": "  ", "corpus": "docs"},
        {"question": "Which?", "corpus": "not a corpus"},
        {"question": "Which?", "corpus": "docs", "valid_at": "next week"},
    ],
)
async def test_a_mistake_is_explained_and_reaches_no_service(server, service, arguments):
    result = await server.mcp.call_tool("memory_recall", arguments)
    assert result.is_error
    assert json.loads(result.content[0].text)["code"] == "invalid_request"
    service.execute.assert_not_called()


async def test_history_answers_in_the_short_form(server, service):
    result = await server.mcp.call_tool("memory_history", {"question": "Which?", "corpus": "docs"})
    service.execute.assert_awaited_once_with(
        "history", MemoryRequest(query="Which?", corpus="docs")
    )
    assert result.structured_content is None and not result.is_error
