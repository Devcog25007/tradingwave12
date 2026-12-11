from __future__ import annotations

import os
import tempfile
import uuid
from collections.abc import Iterator
from typing import Any

# Configure before tw_api is imported (settings are cached).
_tmp = tempfile.mkdtemp(prefix="tw-api-tests-")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ["TW_ENV"] = "test"
os.environ["RATE_LIMIT_PER_MINUTE"] = "100000"
os.environ["RATE_LIMIT_AUTH_PER_MINUTE"] = "100000"
os.environ.pop("REDIS_URL", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tw_api.main import create_app  # noqa: E402

PASSWORD = "Str0ng-Passw0rd"

EMA_DSL: dict[str, Any] = {
    "schema_version": "1.0",
    "name": "EMA crossover",
    "timeframe": "15m",
    "instruments": ["NSE:RELIANCE"],
    "entry": {"side": "long", "logic": "AND", "conditions": [
        {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_above", "right": {"ind": "ema", "params": {"period": 21}}}]},
    "exit": {"logic": "OR", "conditions": [
        {"left": {"ind": "ema", "params": {"period": 9}}, "op": "crosses_below", "right": {"ind": "ema", "params": {"period": 21}}}]},
    "risk": {"stop_loss_pct": 1.0, "target_pct": 2.0, "trailing_sl_pct": None, "partial_booking": [{"at_pct": 1.0, "qty_pct": 50}]},
    "sizing": {"mode": "pct_capital", "value": 10},
    "session": {"start": "09:20", "end": "15:10", "square_off": "15:15"},
}


@pytest.fixture(scope="session")
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


class User:
    def __init__(self, client: TestClient, email: str, data: dict[str, Any]) -> None:
        self.client = client
        self.email = email
        self.token = data["access_token"]
        self.user = data["user"]

    @property
    def h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def get(self, path: str, **kw: Any) -> Any:
        return self.client.get(f"/api/v1{path}", headers=self.h, **kw)

    def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        return self.client.post(f"/api/v1{path}", json=json, headers=self.h, **kw)

    def put(self, path: str, json: Any = None) -> Any:
        return self.client.put(f"/api/v1{path}", json=json, headers=self.h)

    def delete(self, path: str) -> Any:
        return self.client.delete(f"/api/v1{path}", headers=self.h)


def signup(client: TestClient, name: str = "Trader") -> User:
    email = f"{name.lower()}-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/v1/auth/signup", json={"email": email, "password": PASSWORD, "full_name": name})
    assert r.status_code == 201, r.text
    return User(client, email, r.json())


@pytest.fixture
def user(client: TestClient) -> User:
    return signup(client, "Alice")


@pytest.fixture
def other(client: TestClient) -> User:
    return signup(client, "Mallory")
