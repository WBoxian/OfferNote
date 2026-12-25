import os
from tempfile import TemporaryDirectory
import pytest
from fastapi.testclient import TestClient

_sandbox = TemporaryDirectory(prefix="offernote-tests-")
os.environ["OFFERNOTE_DB"] = os.path.join(_sandbox.name, "test.sqlite3")
os.environ["OFFERNOTE_REDIS_URL"] = ""
from app.main import create_app  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("OFFERNOTE_API_KEY", raising=False)
    app = create_app(str(tmp_path / "test.sqlite3"))
    with TestClient(app) as value:
        yield value
