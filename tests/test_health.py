"""Health endpoint and middleware tests."""

from httpx import AsyncClient


async def test_health_check_and_request_id_header(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.headers.get("X-Request-ID")

    data = response.json()
    assert data["status"] == "ok"
    assert data["database"] == "healthy"
    assert data["app_name"] == "ProcureAI"


async def test_custom_request_id_is_echoed(client: AsyncClient) -> None:
    custom_id = "trace-day1-demo-001"
    response = await client.get("/api/v1/health", headers={"X-Request-ID": custom_id})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == custom_id
