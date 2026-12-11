"""Broker account linking (Angel One, read-only) against a fake SmartAPI — no network."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from wave_core.brokers.testing import DEFAULT_TOTP_SECRET, FakeSmartAPI
from wave_core.brokers.totp import totp_now

from tw_api.core.db import new_session, utcnow
from tw_api.core.vault import EnvKeyProvider, KmsKeyProvider, SecretBox, VaultError
from tw_api.modules.audit.models import AuditLog
from tw_api.modules.brokers.models import BrokerAccount
from tw_api.modules.brokers.service import get_broker_transport

from .conftest import signup

KEY_B64 = "ZGV2LW9ubHktZGF0YS1rZXktMzItYnl0ZXMtbG9uZyE="


@pytest.fixture
def fake(client) -> Iterator[FakeSmartAPI]:  # type: ignore[no-untyped-def]
    f = FakeSmartAPI(api_key="ak-secret-123", client_code="R12345", pin="9182")
    f.add_instrument("NSE:SBIN", "3045", Decimal("800"))
    client.app.dependency_overrides[get_broker_transport] = lambda: f.transport
    yield f
    client.app.dependency_overrides.pop(get_broker_transport, None)


def link_body(fake: FakeSmartAPI, **kw: object) -> dict[str, object]:
    b: dict[str, object] = {"client_code": fake.client_code, "api_key": fake.api_key, "pin": fake.pin,
                            "totp": totp_now(fake.totp_secret)}
    b.update(kw)
    return b


def _row(acc_id: str) -> BrokerAccount:
    s = new_session(bypass_tenancy=True)
    try:
        return s.execute(select(BrokerAccount).where(BrokerAccount.id == uuid.UUID(acc_id))).scalar_one()
    finally:
        s.close()


def _audit_dump() -> str:
    s = new_session(bypass_tenancy=True)
    try:
        return " ".join(f"{a.action} {a.data}" for a in s.execute(select(AuditLog)).scalars())
    finally:
        s.close()


def test_link_status_and_read_only_views(user, fake) -> None:  # type: ignore[no-untyped-def]
    r = user.post("/brokers/accounts", json=link_body(fake, label="Main"))
    assert r.status_code == 201, r.text
    acc = r.json()
    assert acc["status"] == "linked" and acc["session_active"] is True and acc["client_code"] == "R1***45"
    assert acc["order_placement"] == "locked" and acc["read_only"] is True and acc["auto_reauth"] is False
    assert acc["session_expires_at"].endswith("+00:00") or acc["session_expires_at"]
    aid = acc["id"]

    listed = user.get("/brokers/accounts").json()
    assert [a["id"] for a in listed] == [aid]
    f = user.get(f"/brokers/accounts/{aid}/funds").json()
    assert f["available"] == 500000 and f["currency"] == "INR"
    assert user.get(f"/brokers/accounts/{aid}/positions").json() == []
    assert user.get(f"/brokers/accounts/{aid}/holdings").json() == []
    assert user.get(f"/brokers/accounts/{aid}/orders").json() == []
    assert user.get(f"/brokers/accounts/{aid}/trades").json() == []
    p = user.get(f"/brokers/accounts/{aid}/profile").json()
    assert p["client_code"] == "R12345" and "email" not in p
    q = user.get(f"/brokers/accounts/{aid}/quote", params={"symbol": "NSE:SBIN"})
    assert q.status_code == 200 and q.json()["ltp"] == 800
    assert user.get(f"/brokers/accounts/{aid}/quote", params={"symbol": "NSE:NOPE"}).status_code == 404

    # one active link per broker per user
    assert user.post("/brokers/accounts", json=link_body(fake)).status_code == 409
    # no broker order endpoint exists; the live gate still answers 403
    assert user.post("/live/orders", json={"symbol": "NSE:SBIN"}).status_code == 403
    assert not any(c.path.endswith(("placeOrder", "modifyOrder", "cancelOrder")) for c in fake.transport.calls)


def test_secrets_are_sealed_never_returned_or_audited(user, fake) -> None:  # type: ignore[no-untyped-def]
    r = user.post("/brokers/accounts", json=link_body(fake, totp=None, totp_secret=DEFAULT_TOTP_SECRET,
                                                      remember_login=True))
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    row = _row(aid)
    assert row.secrets_blob and row.session_blob and row.stores_login_secrets
    assert row.key_id == "data-1"
    plain = [fake.api_key, fake.pin, DEFAULT_TOTP_SECRET, fake.jwt or "", fake.refresh or ""]
    for blob in (row.secrets_blob, row.session_blob):
        for s in plain:
            assert s.encode() not in blob
    every_response = r.text + user.get("/brokers/accounts").text + user.get(f"/brokers/accounts/{aid}").text
    every_response += user.get("/audit?limit=200").text + _audit_dump()
    for s in plain:
        assert s not in every_response
    assert "broker.link" in _audit_dump()


def test_bad_credentials_rejected_and_audited(user, fake) -> None:  # type: ignore[no-untyped-def]
    r = user.post("/brokers/accounts", json=link_body(fake, pin="0000"))
    assert r.status_code == 400 and "0000" not in r.text
    assert user.get("/brokers/accounts").json() == []
    assert "broker.link_failed" in _audit_dump()
    # validation errors never echo the secret back
    r = user.post("/brokers/accounts", json=link_body(fake, pin="abcd"))
    assert r.status_code == 422 and "abcd" not in r.text
    r = user.post("/brokers/accounts", json=link_body(fake, totp=None))
    assert r.status_code == 422
    r = user.post("/brokers/accounts", json=link_body(fake, remember_login=True))
    assert r.status_code == 422 and "TOTP secret" in r.text


def test_session_expiry_and_reauth_paths(user, fake) -> None:  # type: ignore[no-untyped-def]
    aid = user.post("/brokers/accounts", json=link_body(fake)).json()["id"]
    # broker invalidates the token -> 409 (not 401: the web client must stay signed in to TradingWave)
    fake.expire_session()
    r = user.get(f"/brokers/accounts/{aid}/funds")
    assert r.status_code == 409 and "re-authenticate" in r.text
    assert user.get(f"/brokers/accounts/{aid}").json()["status"] == "session_expired"
    # no stored secrets -> PIN + TOTP required
    assert user.post(f"/brokers/accounts/{aid}/reauth", json={}).status_code == 422
    r = user.post(f"/brokers/accounts/{aid}/reauth", json={"pin": fake.pin, "totp": totp_now(fake.totp_secret)})
    assert r.status_code == 200 and r.json()["status"] == "linked"
    assert user.get(f"/brokers/accounts/{aid}/funds").status_code == 200
    # valid session -> refresh-token renewal
    r = user.post(f"/brokers/accounts/{aid}/reauth")
    assert r.status_code == 200
    audit = _audit_dump()
    assert "refresh_token" in audit and "pin_totp" in audit
    # wrong PIN marks the account auth_failed
    fake.expire_session()
    r = user.post(f"/brokers/accounts/{aid}/reauth", json={"pin": "1111", "totp": totp_now(fake.totp_secret)})
    assert r.status_code == 400
    assert user.get(f"/brokers/accounts/{aid}").json()["status"] == "auth_failed"


def test_local_midnight_expiry_and_stored_secret_reauth(user, fake) -> None:  # type: ignore[no-untyped-def]
    aid = user.post("/brokers/accounts", json=link_body(fake, totp=None, totp_secret=DEFAULT_TOTP_SECRET,
                                                        remember_login=True)).json()["id"]
    s = new_session(bypass_tenancy=True)
    row = s.get(BrokerAccount, uuid.UUID(aid))
    assert row is not None
    row.session_expires_at = utcnow() - timedelta(seconds=1)
    s.commit()
    s.close()
    assert user.get(f"/brokers/accounts/{aid}").json()["status"] == "session_expired"
    r = user.post(f"/brokers/accounts/{aid}/reauth")
    assert r.status_code == 200 and r.json()["status"] == "linked", r.text
    assert "stored_secrets" in _audit_dump()


def test_unlink_destroys_credentials(user, fake) -> None:  # type: ignore[no-untyped-def]
    aid = user.post("/brokers/accounts", json=link_body(fake)).json()["id"]
    r = user.delete(f"/brokers/accounts/{aid}")
    assert r.status_code == 200 and r.json()["credentials_destroyed"] is True
    row = _row(aid)
    assert row.secrets_blob is None and row.session_blob is None and row.status == "unlinked"
    assert fake.jwt is None  # broker-side logout happened
    assert user.get(f"/brokers/accounts/{aid}").status_code == 404
    assert user.get("/brokers/accounts").json() == []
    assert "broker.unlink" in _audit_dump()
    assert user.post("/brokers/accounts", json=link_body(fake)).status_code == 201  # can link again


def test_accounts_are_private_to_their_owner(client, user, fake) -> None:  # type: ignore[no-untyped-def]
    aid = user.post("/brokers/accounts", json=link_body(fake)).json()["id"]
    other = signup(client, "Eve")
    assert other.get(f"/brokers/accounts/{aid}").status_code == 404
    assert other.get(f"/brokers/accounts/{aid}/funds").status_code == 404
    assert other.delete(f"/brokers/accounts/{aid}").status_code == 404
    assert other.get("/brokers/accounts").json() == []


def test_broker_errors_map_to_http(user, fake) -> None:  # type: ignore[no-untyped-def]
    from wave_core.brokers.transport import HttpResponse

    aid = user.post("/brokers/accounts", json=link_body(fake)).json()["id"]
    fake.inject("rms", HttpResponse(403, "Access denied because of exceeding access rate"))
    assert user.get(f"/brokers/accounts/{aid}/funds").status_code == 429
    fake.inject("position", HttpResponse(503, "down"))
    assert user.get(f"/brokers/accounts/{aid}/positions").status_code == 502


def test_manifest_advertises_read_only_linking(client) -> None:  # type: ignore[no-untyped-def]
    ms = {m["code"]: m for m in client.get("/api/v1/brokers").json()}
    assert ms["angelone"]["account_linking"] is True and ms["angelone"]["live_enabled"] is False
    assert ms["zerodha"]["account_linking"] is False
    assert "MARKET" not in ms["angelone"]["capabilities"]["order_types"]


def test_vault_rotation_aad_binding_and_kms() -> None:
    other = "b3RoZXIta2V5LTMyLWJ5dGVzLWxvbmctZm9yLXRlc3Q="
    old = SecretBox(EnvKeyProvider(None, KEY_B64))
    blob = old.seal({"api_key": "x"}, "broker_account:1:secrets")
    rotated = SecretBox(EnvKeyProvider(f"k2:{other}", KEY_B64))
    assert rotated.open(blob, "broker_account:1:secrets") == {"api_key": "x"}  # old kid still readable
    new = rotated.seal({"a": 1}, "aad")
    assert rotated.kid_of(new) == "k2"
    with pytest.raises(VaultError):
        rotated.open(blob, "broker_account:2:secrets")  # moved to another row
    import base64

    kms = SecretBox(KmsKeyProvider({"kms-1": b"wrapped"}, "kms-1", lambda kid, w: base64.b64decode(other)))
    assert kms.open(kms.seal({"z": 2}, "a"), "a") == {"z": 2}
    with pytest.raises(VaultError):
        EnvKeyProvider("bad", KEY_B64)
