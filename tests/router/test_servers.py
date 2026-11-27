from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tokendanceai.models.model import MCPServerConfig


async def test_create_server_encrypts_token(auth_client: AsyncClient, db: AsyncSession):
    resp: Response = await auth_client.post(
        "api/servers",
        json={
            "name": "test_mcp_server",
            "url": "http://blog/mcp",
            "transport": "http",
            "api_token": "secret-token",
        },
    )
    assert resp.status_code == 201
    # password can't appear in response
    assert "secret-token" not in resp.text

    # assert password has been encrypted in db
    result = await db.execute(
        select(MCPServerConfig).where(MCPServerConfig.name == "test_mcp_server")
    )
    mcp_server_config = result.scalars().first()

    assert mcp_server_config is not None
    assert mcp_server_config.encrypted_api_token != "secret-token"


async def test_create_server_invalid_transport_422(auth_client: AsyncClient):
    resp: Response = await auth_client.post(
        "api/servers",
        json={
            "name": "test_mcp_server",
            "url": "http://blog/mcp",
            "transport": "stdio",
            "api_token": "secret-token",
        },
    )

    assert resp.status_code == 422


async def test_update_others_server_404(auth_client: AsyncClient, db: AsyncSession):
    db.add(
        MCPServerConfig(
            user_id=999,
            name="other_server",
            url="other_url",
            transport="http",
            encrypted_api_token="encrypted_api_token",
        )
    )
    await db.commit()

    resp = await auth_client.patch(
        "api/servers/1",
        json={
            "name": "other_server",
            "url": "other_url",
            "transport": "http",
            "encrypted_api_token": "encrypted_api_token",
        },
    )

    assert resp.status_code == 404
