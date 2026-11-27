from httpx import Response


async def test_agent_run_requires_auth(client):
    resp: Response = await client.post("/api/agent/run", json={"message": "hi"})

    assert resp.status_code == 401
