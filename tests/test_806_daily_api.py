from datetime import date
from uuid import uuid4

import pytest

from app.models.sync import SyncProjection
from app.services.managerial_daily_publisher import ManagerialDailyPublisher
from webapp import create_app
from webapp import managerial_daily_service as daily

PATH = "/api/sync/v1/snapshots/managerial-daily"


def snapshot():
    data = ManagerialDailyPublisher().build(as_of=date(2026, 12, 29))
    data["clients"] = [
        dict(client_id=i, client_name=f"Cliente {i}", balance=0, overdue=0,
             due_7=0, max_days_overdue=0) for i in range(1, 25)
    ]
    return data


def test_daily_machine_only_and_retry(db, monkeypatch):
    monkeypatch.setenv("FEMAG_SYNC_API_TOKEN", "fixture")
    monkeypatch.delenv("FEMAG_SYNC_MANAGERIAL_DAILY", raising=False)
    client = create_app(secret_key="test").test_client()
    data = snapshot()
    headers = {"Authorization": "Bearer fixture"}
    assert client.post(PATH, json=data).status_code == 401
    assert client.post(PATH, json=data, headers=headers).status_code == 404
    monkeypatch.setenv("FEMAG_SYNC_MANAGERIAL_DAILY", "1")
    assert client.post(PATH, json=data, headers=headers).get_json()["accepted"]
    assert client.post(PATH, json=data, headers=headers).get_json()["duplicate"]
    assert SyncProjection.select().count() == 4
    data["clients"][0]["phone"] = "no publicar"
    assert client.post(PATH, json=data, headers=headers).status_code == 422
    assert SyncProjection.select().count() == 4


def test_atomic_daily_replacement(db, monkeypatch):
    data = snapshot()
    data["generated_at"] = "2026-12-29T12:00:00Z"
    daily.apply_daily(data)
    data["snapshot_id"] = str(uuid4())
    data["clients"] = data["clients"][:1]
    data["generated_at"] = "2026-12-29T11:59:00Z"
    assert daily.apply_daily(data)["stale"]
    data["generated_at"] = "2026-12-29T13:00:00Z"
    original = daily._upsert_projection

    def fail_on_detail(kind, *args):
        if kind == daily.RISK:
            raise RuntimeError("corte interrumpido")
        return original(kind, *args)

    with monkeypatch.context() as patch:
        patch.setattr(daily, "_upsert_projection", fail_on_detail)
        with pytest.raises(RuntimeError):
            daily.apply_daily(data)
    assert SyncProjection.select().count() == 4
    assert daily.apply_daily(data)["accepted"]
    assert SyncProjection.select().count() == 2


def test_reject_duplicate_ids_and_bad_numbers(db):
    data = snapshot()
    data["clients"].append(data["clients"][0])
    with pytest.raises(ValueError):
        daily.apply_daily(data)
    data["clients"].pop()
    data["month"]["tonnes"] = float("nan")
    with pytest.raises(ValueError):
        daily.apply_daily(data)
    assert not SyncProjection.select().exists()


def test_agent_to_authenticated_api_matches_desktop_and_skips_until_due(db, monkeypatch):
    from io import BytesIO

    from app.jobs.sync_agent import _publish_daily
    from app.models.accounting import ClientAccountMovement
    from app.models.masters import Client
    from app.services.managerial_summary_service import ManagerialSummaryService
    from app.services.sync_http_client import SyncHttpClient

    customer = Client.create(name="Cliente prueba", cuit="30999999991", iva_condition="RI")
    ClientAccountMovement.create(
        client=customer, movement_type="manual_debit", amount=123.45, total_amount=123.45,
        currency="ARS", movement_date=date(2020, 1, 1), due_date=date(2020, 1, 2),
        description="Prueba", source_ref="fixture:1",
    )
    monkeypatch.setenv("FEMAG_SYNC_API_TOKEN", "fixture")
    monkeypatch.setenv("FEMAG_SYNC_MANAGERIAL_DAILY", "1")
    web = create_app(secret_key="test").test_client()

    class LocalTransport:
        def open(self, request, **kwargs):
            assert request.selector == PATH
            response = web.post(PATH, data=request.data, headers=dict(request.header_items()))
            assert response.status_code == 200
            return BytesIO(response.data)

    client = SyncHttpClient("https://example.invalid", "fixture", opener=LocalTransport())
    expected = ManagerialSummaryService().build().risk_result.totals
    assert _publish_daily(client)["accepted"]
    assert _publish_daily(client) is None
    header = SyncProjection.get(SyncProjection.resource_type == daily.DAILY).payload
    detail = SyncProjection.get(SyncProjection.resource_type == daily.RISK).payload
    assert header["snapshot_id"] == detail["snapshot_id"]
    assert header["risk"]["overdue"] == expected.overdue == 123.45
    assert detail["rows"][0]["balance"] == expected.balance


def test_daily_opt_in_and_negative_ack(monkeypatch):
    from app.jobs.sync_agent import _publish_daily

    monkeypatch.delenv("FEMAG_SYNC_MANAGERIAL_DAILY", raising=False)
    assert _publish_daily(None, force=True) is None
    monkeypatch.setenv("FEMAG_SYNC_MANAGERIAL_DAILY", "1")
    monkeypatch.setattr(ManagerialDailyPublisher, "publish", lambda *args: {"accepted": False})
    with pytest.raises(RuntimeError, match="no acepto"):
        _publish_daily(None, force=True)
