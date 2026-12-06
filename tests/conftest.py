import base64

import pytest
from fastapi.testclient import TestClient

from board.app import create_app
from board.store import Store

# Minimal valid 1x1 transparent PNG
TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
TINY_PNG_DATA_URL = "data:image/png;base64," + base64.b64encode(TINY_PNG_BYTES).decode("ascii")


@pytest.fixture
def root(tmp_path):
    return tmp_path


@pytest.fixture
def store(root):
    instance = Store(root)
    instance.ensure_layout()
    return instance


@pytest.fixture
def client(root):
    return TestClient(create_app(root))


@pytest.fixture
def seed(store):
    def _seed(name="arch", title="Architecture"):
        return store.create(name, title=title)

    return _seed
