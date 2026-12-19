from httpx import ASGITransport, AsyncClient

from online_cinema.main import app


async def test_docs_available() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/docs")
    assert response.status_code == 200
