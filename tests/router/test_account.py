from httpx import AsyncClient, Response


async def test_get_account_not_set_404(auth_client: AsyncClient):
    resp: Response = await auth_client.get("/api/account")

    assert resp.status_code == 404


async def test_upsert_account_creates_then_updates(auth_client: AsyncClient):
    # create
    resp1 = await auth_client.post(
        "/api/account",
        json={
            "provider": "openai",
            "base_url": "test_url",
            "model": "test_model",
            "api_key": "sk-1",
        },
    )

    assert resp1.status_code == 200
    assert "sk-1" not in resp1.text
    assert resp1.json()["provider"] == "openai"

    # update
    resp2 = await auth_client.post(
        "/api/account",
        json={
            "provider": "anthropic",
            "base_url": "test_url",
            "model": "test_model",
            "api_key": "sk-1",
        },
    )

    assert resp2.status_code == 200
    assert resp2.json()["provider"] == "anthropic"
