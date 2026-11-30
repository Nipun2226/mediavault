import io
import uuid
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_health():
    assert client.get("/api/health").json()["status"] == "ok"

def test_home():
    response = client.get("/")
    assert response.status_code == 200
    assert "MediaVault" in response.text

def test_assets_endpoint():
    response = client.get("/api/assets")
    assert response.status_code == 200
    assert isinstance(response.json(), list)

def test_reject_unsupported_file():
    response = client.post("/api/assets/import", files=[
        ("files", ("malware.exe", io.BytesIO(b"not a media file"), "application/octet-stream"))
    ])
    assert response.status_code == 200
    assert response.json()["rejected"][0]["reason"] == "Unsupported file type"

def test_create_collection():
    name = "Test " + uuid.uuid4().hex
    response = client.post("/api/collections", json={"name": name})
    assert response.status_code == 200
    assert response.json()["name"] == name

def test_duplicate_collection_conflict():
    name = "Duplicate " + uuid.uuid4().hex
    client.post("/api/collections", json={"name": name})
    response = client.post("/api/collections", json={"name": name})
    assert response.status_code == 409
