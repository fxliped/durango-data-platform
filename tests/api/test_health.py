from fastapi.testclient import TestClient


def test_health_db_reachable(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_docs_available(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200


def test_cors_allows_web_ui(client: TestClient) -> None:
    resp = client.options(
        "/api/uploads",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_rejects_unknown_origin(client: TestClient) -> None:
    resp = client.options(
        "/api/uploads",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in resp.headers
