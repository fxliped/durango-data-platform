from fastapi.testclient import TestClient

from durango.main import app

client = TestClient(app)


def test_docs_available() -> None:
    assert client.get("/docs").status_code == 200
