import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("OFFERNOTE_API_KEY", raising=False)
    app = create_app(str(tmp_path / "test.sqlite3"))
    with TestClient(app) as value:
        yield value
