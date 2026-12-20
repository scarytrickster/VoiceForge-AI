import httpx
import pytest

from app.main import app


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix,mime", [
    ("", "text/html"), ("/style.css", "text/css"), ("/app.js", "javascript"),
    ("/stream.js", "javascript"),
])
async def test_local_playground(suffix, mime):
    path = "/playground" + suffix
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(path)
        assert response.status_code == 200
        assert mime in response.headers["content-type"]
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert "GROQ_API_KEY" not in response.text
        assert path not in app.openapi()["paths"]

    remote = httpx.ASGITransport(app=app, client=("192.0.2.1", 8000))
    async with httpx.AsyncClient(transport=remote, base_url="http://test") as client:
        assert (await client.get(path)).status_code == 403
