from httpx import Response

from tokendanceai.models.model import Session, User
from tokendanceai.services.auth import hash_password


async def test_list_sessions_requires_auth(client):
    resp: Response = await client.get("/api/sessions")

    assert resp.status_code == 401


async def test_list_sessions_return_user_sessions(auth_client, db, test_user):
    db.add(Session(user_id=test_user.id, title="my session"))
    await db.commit()

    resp: Response = await auth_client.get("/api/sessions")
    assert resp.status_code == 200
    assert len(resp.json()) == 1
    assert resp.json()[0]["title"] == "my session"


async def test_delete_others_session_404(auth_client, db):
    another_user = User(
        username="another_user",
        email="another_email@gmail.com",
        password_hash=hash_password("xk123456"),
    )

    db.add(another_user)
    await db.commit()
