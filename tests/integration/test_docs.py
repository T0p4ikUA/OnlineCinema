from httpx import AsyncClient

from tests.conftest import MakeUser

DOC_PATHS = ("/docs", "/redoc", "/openapi.json")


async def test_health(client: AsyncClient) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_docs_require_authentication(client: AsyncClient) -> None:
    for path in DOC_PATHS:
        resp = await client.get(path)
        assert resp.status_code == 401, path
        assert resp.headers["www-authenticate"].startswith("Basic")


async def test_docs_available_for_active_user(
    client: AsyncClient, make_user: MakeUser
) -> None:
    await make_user()
    auth = ("user@example.com", "Str0ng!Pass")
    docs = await client.get("/docs", auth=auth)
    assert docs.status_code == 200
    assert "swagger" in docs.text.lower()
    schema = (await client.get("/openapi.json", auth=auth)).json()
    assert schema["openapi"].startswith("3.")
    assert "/api/v1/movies" in schema["paths"]


async def test_docs_reject_wrong_password_and_inactive_user(
    client: AsyncClient, make_user: MakeUser
) -> None:
    await make_user()
    wrong = await client.get("/docs", auth=("user@example.com", "Wrong!Pass1"))
    assert wrong.status_code == 401

    await client.post(
        "/api/v1/accounts/register",
        json={"email": "inactive@example.com", "password": "Str0ng!Pass"},
    )
    inactive = await client.get("/docs", auth=("inactive@example.com", "Str0ng!Pass"))
    assert inactive.status_code == 401
