from httpx import Response


async def test_create_user_success(client):
    resp = await client.post(
        "/api/user",
        json={
            "username": "newuser",
            "email": "newemail@example.com",
            "password": "password123",
        },
    )

    assert resp.status_code == 201
    body = resp.json()

    assert body["username"] == "newuser"
    assert "password" not in body
    assert "password_hash" not in body


async def test_create_user_duplicate_username(client):
    payload = {
        "username": "newuser",
        "email": "newemail@example.com",
        "password": "password123",
    }
    await client.post("/api/user", json=payload)
    resp = await client.post("/api/user", json={**payload, "email": "next@example.com"})

    assert resp.status_code == 400
    body = resp.json()

    assert body["detail"] == "Username already exists"


async def test_create_user_short_password_422(client):
    payload = {
        "username": "newuser",
        "email": "newemail@example.com",
        "password": "short",
    }
    resp = await client.post("/api/user", json=payload)
    assert resp.status_code == 422


async def test_login_success_returns_token(client):
    payload = {
        "username": "newuser",
        "email": "newemail@example.com",
        "password": "password123",
    }
    await client.post("/api/user", json=payload)

    token = await client.post(
        "/api/user/login",
        data={"username": "newemail@example.com", "password": "password123"},
    )

    assert token.status_code == 200
    assert token.json()["token_type"] == "bearer"
    assert token.json()["access_token"]


async def test_login_wrong_password_401(client):
    payload = {
        "username": "newuser",
        "email": "newemail@example.com",
        "password": "password123",
    }
    await client.post("/api/user", json=payload)

    resp: Response = await client.post(
        "/api/user/login",
        data={"username": "newemail@example.com", "password": "wrongpassword"},
    )
    assert resp.status_code == 401
