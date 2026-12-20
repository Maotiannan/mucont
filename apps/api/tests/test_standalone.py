"""Full local HTTP paths with an empty, per-test SQLite database. Never uses deployment config."""

import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from mu_contract_api.core.config import get_settings
from mu_contract_api.core.database import Base, create_session_factory
from mu_contract_api.main import create_app
from mu_contract_api.modules.customers.master_marks import local_customer_marks
from mu_contract_api.scripts.bootstrap import main as initialize


@pytest.fixture
def site(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    password = secrets.token_urlsafe(24)
    for key, value in dict(
        ENV="production",
        DATABASE_URL=f"sqlite+pysqlite:///{tmp_path}/test.sqlite",
        STORAGE_ROOT=str(tmp_path / "data"),
        STORAGE_OPERATIONS_ROOT=str(tmp_path / "ops"),
        PUBLIC_BASE_URL="https://testserver",
        CORS_ALLOWED_ORIGINS="https://testserver",
        AUTH_TOKEN_SECRET=secrets.token_hex(32),
        AUTH_OPERATOR_PASSWORD=password,
        AUTH_OPERATOR_ACCOUNT="tester",
        STAFF_ENABLED="false",
        COLLABORATION_ENABLED="false",
        MULEDGER_BASE_URL="",
        MULEDGER_INVOICE_DELIVERY_ENABLED="false",
    ).items():
        monkeypatch.setenv("MU_CONTRACT_" + key, value)
    settings = get_settings()
    factory = create_session_factory(settings.database_url)
    Base.metadata.create_all(factory.kw["bind"])
    initialize()
    initialize()

    def forbidden(*args, **kwargs):
        pytest.fail("Standalone mode must not contact an external site")

    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    with TestClient(
        create_app(), base_url="https://testserver", headers={"Origin": "https://testserver"}
    ) as client:
        yield client, factory, {"account": "tester", "password": password}
    factory.kw["bind"].dispose()


def login(site):
    client, factory, auth = site
    result = client.post("/platform/auth/login", json=auth)
    assert result.status_code == 200, result.status_code
    assert "token" not in result.json()
    assert "HttpOnly" in result.headers["set-cookie"] and "Secure" in result.headers["set-cookie"]
    return client


def test_access_and_isolation(site):
    client, factory, auth = site
    assert client.get("/customers/master-data").status_code == 401
    assert client.post("/customers/local/preview", json={}).status_code == 401
    assert (
        client.post(
            "/platform/auth/login", json=auth, headers={"origin": "https://foreign.invalid"}
        ).status_code
        == 403
    )
    assert (
        client.post("/platform/auth/login", json=dict(auth, password="错误密码")).status_code == 401
    )
    login(site)
    assert client.get("/customers/master-data").json()["items"] == []
    assert client.post("/platform/auth/staff/login", json={}).status_code == 404
    assert client.get("/integrations/collaboration/v1/factories").status_code == 404
    assert client.post("/integrations/muledger/v1/handovers/status", json={}).status_code == 404
    assert client.post("/platform/auth/logout").status_code == 200
    assert client.get("/customers/options").status_code == 401


def new_customer(client):
    data = dict(
        name="Sample",
        company="Demo Textiles",
        aliases=["DEMO"],
        address="42 Example Road",
        phone="000123",
        mark="DEMO MARK",
    )
    preview = client.post("/customers/local/preview", json=data)
    assert preview.status_code == 200
    assert client.get("/customers/master-data").json()["items"] == []
    confirmed = {**preview.json()["values"], "preview": preview.json()["preview"]}
    assert (
        client.post("/customers/local/execute", json=dict(confirmed, name="changed")).status_code
        == 409
    )
    assert client.post("/customers/local/execute", json=confirmed).status_code == 200
    assert client.post("/customers/local/execute", json=confirmed).status_code == 409
    return data, client.get("/customers/master-data").json()["items"][0]


def test_pi_match_read_and_latest_mark(site):
    client = login(site)
    data, customer = new_customer(client)
    choices = client.get("/customers/options?q=Demo").json()
    assert len(choices["items"]) == 1
    code = customer["muledger_customer_id"]
    assert choices["items"][0]["customerId"] == code
    assert (
        client.post("/customers/order-profile/preview", json={"order_no": "unknown"}).json()[
            "found"
        ]
        is False
    )
    matched = client.post("/customers/order-profile/preview", json={"order_no": "demo-07"}).json()
    assert matched["profile"]["customer_id"] == code
    assert matched["profile"]["customer_address"] == data["address"]
    body = dict(customer_id=code, request_id="read1", target_kind="pi", target_id="new-pi")
    saved = client.post("/customers/profile-reads", json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["customer_text"] == dict(
        name=data["company"],
        address=data["address"],
        phone=data["phone"],
        mark=data["mark"],
        consignee="",
    )
    cid = customer["customer_id"]
    assert (
        local_customer_marks([cid], session_factory=site[1], strict=True)[cid].mark == "DEMO MARK"
    )
    edit = dict(data, id=cid, revision=customer["source_updated_at"], mark="", aliases=["SECOND"])
    refreshed = client.post("/customers/local/preview", json=edit).json()
    payload = dict(refreshed["values"], preview=refreshed["preview"])
    assert client.post("/customers/local/execute", json=payload).status_code == 200
    assert client.post("/customers/local/execute", json=payload).status_code == 409
    assert not client.get("/customers/order-match?order_no=DEMO").json()["found"]
    assert client.get("/customers/order-match?order_no=second").json()["customer_id"] == cid
    assert local_customer_marks([cid], session_factory=site[1], strict=True)[cid].mark == ""
    assert client.post("/customers/profile-reads", json=body).json() == saved.json()
