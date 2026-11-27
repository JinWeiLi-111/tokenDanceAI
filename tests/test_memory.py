from langchain.messages import AIMessage, HumanMessage, ToolMessage

from tokendanceai.agents.memory import load_messages, save_messages
from tokendanceai.models.model import Session, User
from tokendanceai.services.auth import hash_password


async def _make_session(db) -> int:
    """create a user and session, return session_id"""
    user = User(
        username="Leon", email="bob@e.com", password_hash=hash_password("x" * 8)
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    session = Session(user_id=user.id, title="test_session")
    db.add(session)
    await db.commit()
    await db.refresh(session)

    return session.id


async def test_human_message_roundtrip(db):
    sid = await _make_session(db=db)
    await save_messages(db, sid, [HumanMessage(content="hello world!")])

    loaded = await load_messages(db, sid)
    assert len(loaded) == 1
    assert isinstance(loaded[0], HumanMessage)
    assert loaded[0].content == "hello world!"


async def test_ai_message_with_tool_calls_roundtrip(db):
    """* key: tool_calls history must return completely"""
    sid = await _make_session(db=db)
    ai = AIMessage(
        content="let me check",
        tool_calls=[
            {"name": "search", "args": {"q": "x"}, "id": "call_1", "type": "tool_call"}
        ],
    )
    await save_messages(db, sid, [ai])

    loaded = await load_messages(db, sid)
    assert isinstance(loaded[0], AIMessage)
    assert len(loaded[0].tool_calls) == 1
    assert loaded[0].tool_calls[0]["name"] == "search"
    assert loaded[0].tool_calls[0]["id"] == "call_1"


async def test_tool_message_roundtrip(db):
    sid = await _make_session(db=db)
    tool_msg = ToolMessage(content="result data", tool_call_id="call_1", name="search")
    await save_messages(db, sid, [tool_msg])

    loaded = await load_messages(db, sid)
    assert isinstance(loaded[0], ToolMessage)
    assert loaded[0].tool_call_id == "call_1"
    assert loaded[0].name == "search"


async def test_full_conversation_roundtrip(db):
    """The order and content must match across a complete conversation turn."""
    sid = await _make_session(db=db)
    original = [
        HumanMessage(content="search for cats"),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search",
                    "args": {"q": "cats"},
                    "id": "c1",
                    "type": "tool_call",
                }
            ],
        ),
        ToolMessage(content="found 3 cats", tool_call_id="c1", name="search"),
        AIMessage(content="I found 3 cats"),
    ]
    await save_messages(db, sid, original)

    loaded = await load_messages(db, sid)
    assert len(loaded) == 4
    assert [type(m).__name__ for m in loaded] == [
        "HumanMessage",
        "AIMessage",
        "ToolMessage",
        "AIMessage",
    ]
    assert loaded[0].content == "search for cats"
    assert isinstance(loaded[1], AIMessage)
    assert loaded[1].tool_calls[0]["id"] == "c1"
    assert loaded[3].content == "I found 3 cats"
