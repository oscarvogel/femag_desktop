"""Snapshot gerencial diario #806: contrato, paridad y cursor."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.models.sync import SyncCursor
from app.reports.managerial_dashboard import ReportPeriod
from app.services.managerial_daily_publisher import (
    STREAM_FACTORY_MANAGERIAL_DAILY,
    ManagerialDailyPublisher,
)
from app.services.managerial_summary_service import ManagerialSummaryService
from app.services.sync_service import SyncService


@dataclass(frozen=True)
class _Metric:
    current: float
    previous: float


class _Dashboard:
    def __init__(self) -> None:
        self.snapshot_periods: list[ReportPeriod] = []
        self.repurchase_calls: list[tuple[ReportPeriod, ReportPeriod]] = []

    def snapshot(self, period: ReportPeriod) -> SimpleNamespace:
        self.snapshot_periods.append(period)
        previous = period.previous_equivalent()
        if period.start == period.end:
            return SimpleNamespace(
                period=period,
                previous_period=previous,
                currency="ARS",
                valued_dispatches=_Metric(1500.5, 900.25),
                tonnes=_Metric(12.345, 8.5),
                orders=_Metric(3.0, 2.0),
                average_ticket=_Metric(500.17, 450.125),
            )
        return SimpleNamespace(
            period=period,
            previous_period=previous,
            currency="ARS",
            valued_dispatches=_Metric(25000.75, 21000.5),
            tonnes=_Metric(240.125, 200.5),
            orders=_Metric(18.0, 15.0),
            average_ticket=_Metric(1388.93, 1400.03),
        )

    def product_client_repurchase(
        self, current: ReportPeriod, previous: ReportPeriod
    ) -> list[dict]:
        self.repurchase_calls.append((current, previous))
        return [
            {
                "client_id": 7,
                "client_name": "CLIENTE UNO",
                "product_id": 10,
                "product_name": "FECULA 25 KG",
                "salesperson_id": 1,
                "salesperson_name": "VENDEDOR UNO",
                "previous_kilos": 5000.5,
                "current_kilos": 4000.25,
                "previous_total": 1000.0,
                "current_total": 800.5,
                "status": "compro_menos",
                "previous_last_date": "2026-09-10",
                "current_last_date": "2026-10-10",
                "address": "Calle Falsa 123",
                "phone": "555-0101",
            },
            {
                "client_id": 8,
                "client_name": "CLIENTE DOS",
                "product_id": 11,
                "product_name": "ALMIDON 1 KG",
                "salesperson_id": None,
                "salesperson_name": "",
                "previous_kilos": 0.0,
                "current_kilos": 2500.0,
                "previous_total": 0.0,
                "current_total": 625.0,
                "status": "nuevo",
                "previous_last_date": None,
                "current_last_date": "2026-10-12",
                "address": "Otra Calle 456",
                "phone": "555-0102",
            },
        ]


class _RiskService:
    def __init__(self) -> None:
        self.filters = []

    def report(self, filters) -> SimpleNamespace:
        self.filters.append(filters)
        rows = (
            {
                "client_id": 7,
                "client_name": "CLIENTE UNO",
                "balance": 1000.5,
                "overdue": 250.25,
                "due_7": 100.0,
                "due_future": 650.25,
                "due_15": 100.0,
                "due_30": 100.0,
                "max_days_overdue": 45,
                "oldest_unpaid_due": date(2026, 8, 31),
                "credit_limit": 5000.0,
                "address": "Calle Falsa 123",
                "phone": "555-0101",
            },
            {
                "client_id": 8,
                "client_name": "CLIENTE DOS",
                "balance": 0.0,
                "overdue": 0.0,
                "due_7": 0.0,
                "due_future": 0.0,
                "due_15": 0.0,
                "due_30": 0.0,
                "max_days_overdue": 0,
                "oldest_unpaid_due": None,
                "credit_limit": None,
                "address": "Otra Calle 456",
                "phone": "555-0102",
            },
        )
        totals = SimpleNamespace(
            balance=1000.5,
            overdue=250.25,
            due_7=100.0,
            due_15=100.0,
            due_30=100.0,
            clients_with_debt=1,
            clients_overdue=1,
        )
        return SimpleNamespace(rows=rows, totals=totals, currency="ARS")


class _NoSendSummaryService(ManagerialSummaryService):
    def send_email(self, *args, **kwargs):  # pragma: no cover - debe fallar
        raise AssertionError("build no debe enviar email")

    def send_whatsapp(self, *args, **kwargs):  # pragma: no cover - debe fallar
        raise AssertionError("build no debe enviar WhatsApp")


class _Client:
    def __init__(self, response) -> None:
        self.response = response
        self.snapshots: list[dict] = []

    def post_managerial_daily_snapshot(self, snapshot: dict):
        self.snapshots.append(snapshot)
        return self.response


def _components():
    dashboard = _Dashboard()
    risk = _RiskService()
    summary = _NoSendSummaryService(
        dashboard_service=dashboard, risk_service=risk
    )
    return dashboard, risk, summary


def test_build_contract_and_parity_with_existing_services():
    dashboard, risk, summary_service = _components()
    publisher = ManagerialDailyPublisher(summary_service=summary_service)
    as_of = date(2026, 10, 15)

    expected_summary = ManagerialSummaryService(
        dashboard_service=dashboard, risk_service=risk
    ).build(as_of=as_of)
    snapshot = publisher.build(as_of=as_of)

    from webapp.managerial_daily_service import validate_daily

    validate_daily(snapshot)
    assert set(snapshot) == {
        "schema_version",
        "snapshot_id",
        "generated_at",
        "as_of",
        "currency",
        "period",
        "previous_period",
        "today",
        "month",
        "previous_month",
        "risk",
        "alerts",
        "clients",
        "products",
    }
    assert snapshot["schema_version"] == "1.0"
    assert UUID(snapshot["snapshot_id"])
    assert snapshot["generated_at"].endswith("Z")
    generated = datetime.fromisoformat(
        snapshot["generated_at"].replace("Z", "+00:00")
    )
    assert generated.utcoffset() == timedelta(0)
    assert snapshot["as_of"] == "2026-10-15"
    assert snapshot["currency"] == "ARS"
    assert snapshot["period"] == {"start": "2026-10-01", "end": "2026-10-15"}
    assert snapshot["previous_period"] == {
        "start": "2026-09-01",
        "end": "2026-09-15",
    }
    assert snapshot["today"] == {
        "valued_dispatches": 1500.5,
        "tonnes": 12.345,
        "orders": 3.0,
        "average_ticket": 500.17,
    }
    assert snapshot["month"] == {
        "valued_dispatches": 25000.75,
        "tonnes": 240.125,
        "orders": 18.0,
        "average_ticket": 1388.93,
    }
    assert snapshot["previous_month"] == {
        "valued_dispatches": 21000.5,
        "tonnes": 200.5,
        "orders": 15.0,
        "average_ticket": 1400.03,
    }
    assert snapshot["month"]["valued_dispatches"] == (
        expected_summary.month_snapshot.valued_dispatches.current
    )
    assert snapshot["previous_month"]["valued_dispatches"] == (
        expected_summary.month_snapshot.valued_dispatches.previous
    )
    assert snapshot["risk"] == {
        "balance": 1000.5,
        "overdue": 250.25,
        "due_7": 100.0,
    }
    assert snapshot["risk"]["balance"] == expected_summary.risk_result.totals.balance
    assert snapshot["clients"] == [
        {
            "client_id": 7,
            "client_name": "CLIENTE UNO",
            "balance": 1000.5,
            "overdue": 250.25,
            "due_7": 100.0,
            "max_days_overdue": 45,
        },
        {
            "client_id": 8,
            "client_name": "CLIENTE DOS",
            "balance": 0.0,
            "overdue": 0.0,
            "due_7": 0.0,
            "max_days_overdue": 0,
        },
    ]
    assert snapshot["products"] == [
        {
            "client_id": 7,
            "client_name": "CLIENTE UNO",
            "product_id": 10,
            "product_name": "FECULA 25 KG",
            "previous_kilos": 5000.5,
            "current_kilos": 4000.25,
            "previous_total": 1000.0,
            "current_total": 800.5,
            "status": "compro_menos",
        },
        {
            "client_id": 8,
            "client_name": "CLIENTE DOS",
            "product_id": 11,
            "product_name": "ALMIDON 1 KG",
            "previous_kilos": 0.0,
            "current_kilos": 2500.0,
            "previous_total": 0.0,
            "current_total": 625.0,
            "status": "nuevo",
        },
    ]
    serialized = json.dumps(snapshot)
    assert "Calle Falsa" not in serialized
    assert "Otra Calle" not in serialized
    assert "555-0101" not in serialized
    assert "salesperson" not in serialized
    assert "oldest_unpaid_due" not in serialized
    assert dashboard.repurchase_calls[-1] == (
        expected_summary.month_snapshot.period,
        expected_summary.month_snapshot.previous_period,
    )


def test_publish_updates_cursor_only_when_response_accepts(db):
    dashboard, risk, _ = _components()
    publisher = ManagerialDailyPublisher(
        dashboard_service=dashboard, risk_service=risk
    )
    assert publisher.min_interval_minutes == 30
    assert publisher.should_publish() is True

    rejected = _Client({"accepted": False})
    result = publisher.publish(rejected, as_of=date(2026, 10, 15))
    assert result["accepted"] is False
    assert len(rejected.snapshots) == 1
    assert (
        SyncCursor.get_or_none(
            SyncCursor.stream == STREAM_FACTORY_MANAGERIAL_DAILY
        )
        is None
    )

    SyncService.set_cursor(
        STREAM_FACTORY_MANAGERIAL_DAILY,
        42,
        synced_at=datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc),
    )
    still_rejected = publisher.publish(
        _Client({"accepted": False}), as_of=date(2026, 10, 15)
    )
    assert still_rejected["accepted"] is False
    cursor = SyncCursor.get(
        SyncCursor.stream == STREAM_FACTORY_MANAGERIAL_DAILY
    )
    assert cursor.cursor_value == 42
    assert cursor.last_synced_at == datetime(2026, 10, 15, 12, 0, 0)

    accepted = _Client({"accepted": True, "snapshot_id": "recibido"})
    result = publisher.publish(accepted, as_of=date(2026, 10, 15))
    assert result["accepted"] is True
    assert result["snapshot_id"] == accepted.snapshots[0]["snapshot_id"]
    cursor = SyncCursor.get(
        SyncCursor.stream == STREAM_FACTORY_MANAGERIAL_DAILY
    )
    assert cursor.cursor_value > 0
    assert cursor.last_synced_at is not None
    assert publisher.should_publish(
        now=cursor.last_synced_at + timedelta(minutes=29, seconds=59)
    ) is False
    assert publisher.should_publish(
        now=cursor.last_synced_at + timedelta(minutes=30)
    ) is True


@pytest.mark.parametrize(
    "response",
    [None, {}, {"accepted": False}, {"accepted": 1}, {"ok": True}],
)
def test_publish_does_not_update_cursor_without_accepted_true(db, response):
    dashboard, risk, _ = _components()
    publisher = ManagerialDailyPublisher(
        dashboard_service=dashboard, risk_service=risk
    )

    result = publisher.publish(_Client(response), as_of=date(2026, 10, 15))

    assert result["accepted"] is False
    assert (
        SyncCursor.get_or_none(
            SyncCursor.stream == STREAM_FACTORY_MANAGERIAL_DAILY
        )
        is None
    )
