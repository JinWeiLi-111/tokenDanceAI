import json
from types import SimpleNamespace
from typing import Any, Sequence, Tuple

import pytest
from langchain.chat_models import BaseChatModel
from langchain.messages import AIMessage, ToolCall, ToolMessage
from langchain.tools import BaseTool

import tokendanceai.agents.runner as runner_mod
from tokendanceai.agents.memory import load_messages
from tokendanceai.agents.runner import (
    _sse_done,
    _sse_token,
    _sse_tool_call,
    _sse_tool_result,
    run_agent,
)
from tokendanceai.mcp.registry import MCPRegistry
from tokendanceai.models.model import MCPServerConfig, Session, User, UserLLMConfig
from tokendanceai.services.auth import hash_password
from tokendanceai.utils.crypto import encrypt


def test_sse_token_format():
    out = _sse_token("hello")

    # SSE frames must follow the format:
    # f"event: token\ndata: {json.dumps({'content': text}, ensure_ascii=False)}\n\n"
    assert out.startswith("event: token\n")
    assert out.endswith("\n\n")

    data: dict = json.loads(out.split("data: ")[1].strip())
    assert data["content"] == "hello"


def test_sse_tool_call_format():
    tc: ToolCall = ToolCall(
        name="test_tc", args={"test_args_key": "test_args_value"}, id="test_id"
    )
    output: str = _sse_tool_call(tc)

    # f"event: tool_call\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    assert output.startswith("event: tool_call\n")
    assert output.endswith("\n\n")

    data: dict = json.loads(output.split("data: ")[1].strip())
    assert data["name"] == "test_tc"
    assert data["args"] == {"test_args_key": "test_args_value"}
    assert data["id"] == "test_id"


def test_sse_tool_result_format():
    msg: ToolMessage = ToolMessage(
        tool_call_id="test_call_id",
        name="test_name",
        content="test_content",
    )
    output = _sse_tool_result(msg=msg)

    # f"event: tool_result\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    assert output.startswith("event: tool_result\n")
    assert output.endswith("\n\n")

    data: dict = json.loads(output.split("data: ")[1].strip())
    assert data["tool_call_id"] == "test_call_id"
    assert data["name"] == "test_name"
    assert data["content"] == "test_content"


def test_sse_done_format():
    assert _sse_done() == "event: done\ndata: {}\n\n"


def test_sse_frame_ends_with_double_newline():
    """Each SSE frame must end with \\n\\n;
    a missing newline can cause EventSource to merge consecutive events."""
    for frame in [
        _sse_token("a"),
        _sse_tool_call({"name": "n", "args": {}, "id": "i"}),
        _sse_done(),
    ]:
        assert frame.endswith("\n\n")


class _FakeAgent:
    """Fake agent whose astream yields a predefined sequence of events."""

    def __init__(self, events: str | list[str]):
        self._events = events

    async def astream(self, input: Any, stream_mode: str):
        for ev in self._events:
            yield ev


async def _user_with_config_and_session(db) -> Tuple[User, int]:
    user = User(
        username="leon", email="leon@gmail.com", password_hash=hash_password("x" * 8)
    )
    db.add(user)
    await db.flush()
    user.llm_config = UserLLMConfig(
        user_id=user.id,
        provider="openai",
        base_url="http://x",
        model="gpt-4o",
        encrypted_api_key=encrypt("sk-x"),
    )
    session = Session(user_id=user.id, title="t")
    db.add(session)
    await db.commit()
    await db.refresh(user)
    await db.refresh(session)
    return user, session.id


async def test_run_agent_streams_token_and_persists(db, monkeypatch):
    user, sid = await _user_with_config_and_session(db=db)

    # Predefined astream events: one token delta and one complete message in an updates event.
    ai_msg = AIMessage(content="hello")
    events = [
        ("messages", (AIMessage(content="hello"), {"langgraph_node": "agent"})),
        ("updates", {"agent": {"messages": [ai_msg]}}),
    ]

    # mock agent creation, model creation, and tool retrieval to return test doubles.
    async def fake_build_agent(llm: BaseChatModel, tools: list[BaseTool]):
        return _FakeAgent(events)

    monkeypatch.setattr(runner_mod, "build_agent", fake_build_agent)
    monkeypatch.setattr(runner_mod, "build_chat_model", lambda cfg: SimpleNamespace())

    async def fake_get_tools(
        self, user_id: int, server_configs: Sequence[MCPServerConfig]
    ):
        return []

    monkeypatch.setattr(MCPRegistry, "get_tools", fake_get_tools)

    registry = MCPRegistry()

    # collet SSE output
    frames: list[str] = []
    async for frame in run_agent(
        user=user, message="hi", session_id=sid, db=db, registry=registry
    ):
        frames.append(frame)

    # assert 1: transfer token delta
    assert any("event: token" in f for f in frames)
    # assert 2: every frame end with done
    assert any("event: done" in f for f in frames)
    # assert 3: save_messages in the finally block persists at least the user input and one AI message.
    persisted = await load_messages(db, sid)
    assert any(m.content == "hi" for m in persisted)  # 用户输入落库
    assert any(getattr(m, "content", "") == "hello" for m in persisted)  # ai 消息落库


async def test_run_agent_without_llm_config_raises(db, monkeypatch):
    """"""
    user = User(
        username="bob", email="bob@gmail.com", password_hash=hash_password("*" * 8)
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    session = Session(user_id=user.id, title="t")
    db.add(session)
    await db.commit()
    await db.refresh(session)

    async def fake_get_tools(
        self, user_id: int, server_configs: Sequence[MCPServerConfig]
    ):
        return []

    monkeypatch.setattr(MCPRegistry, "get_tools", fake_get_tools)

    gen = run_agent(
        user=user, message="hi", session_id=session.id, db=db, registry=MCPRegistry()
    )
    with pytest.raises(ValueError, match="hadn't set LLM config"):
        async for _ in gen:
            pass
