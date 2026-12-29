"""Snapshot gerencial diario hacia FEMAG Web (#806).

Reutiliza el resumen gerencial y la comparacion de recompra existentes. Solo
publica los campos del contrato diario, sin direcciones, telefonos ni envios.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from time import time
from uuid import uuid4

from app.reports.managerial_account_risk import ManagerialAccountRiskService
from app.reports.managerial_dashboard import ManagerialDashboardService
from app.services.managerial_snapshot_publisher import ManagerialSnapshotPublisher
from app.services.managerial_summary_service import ManagerialSummaryService
from app.services.sync_service import SyncService

STREAM_FACTORY_MANAGERIAL_DAILY = "factory_managerial_daily"


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _number(value) -> float:
    return float(value or 0)


def _period(period) -> dict:
    return {
        "start": period.start.isoformat(),
        "end": period.end.isoformat(),
    }


def _metrics(metrics, *, previous: bool = False) -> dict:
    source = "previous" if previous else "current"
    return {
        "valued_dispatches": _number(
            getattr(metrics.valued_dispatches, source)
        ),
        "tonnes": _number(getattr(metrics.tonnes, source)),
        "orders": _number(getattr(metrics.orders, source)),
        "average_ticket": _number(getattr(metrics.average_ticket, source)),
    }


def _risk(risk_result) -> dict:
    totals = risk_result.totals
    return {
        "balance": _number(totals.balance),
        "overdue": _number(totals.overdue),
        "due_7": _number(totals.due_7),
    }


def _client(row: dict) -> dict:
    return {
        "client_id": int(row["client_id"]),
        "client_name": str(row.get("client_name") or ""),
        "balance": _number(row.get("balance")),
        "overdue": _number(row.get("overdue")),
        "due_7": _number(row.get("due_7")),
        "max_days_overdue": int(row.get("max_days_overdue") or 0),
    }


def _product(row: dict) -> dict:
    return {
        "client_id": int(row["client_id"]),
        "client_name": str(row.get("client_name") or ""),
        "product_id": int(row["product_id"]),
        "product_name": str(row.get("product_name") or ""),
        "previous_kilos": _number(row.get("previous_kilos")),
        "current_kilos": _number(row.get("current_kilos")),
        "previous_total": _number(row.get("previous_total")),
        "current_total": _number(row.get("current_total")),
        "status": str(row.get("status") or ""),
    }


class ManagerialDailyPublisher:
    def __init__(
        self,
        *,
        dashboard_service: ManagerialDashboardService | None = None,
        risk_service: ManagerialAccountRiskService | None = None,
        summary_service: ManagerialSummaryService | None = None,
        min_interval_minutes: int = 30,
    ) -> None:
        self.summary_service = summary_service or ManagerialSummaryService(
            dashboard_service=dashboard_service,
            risk_service=risk_service,
        )
        self.min_interval_minutes = int(min_interval_minutes)

    def should_publish(self, *, now: datetime | None = None) -> bool:
        if now is not None and now.tzinfo is not None:
            now = now.astimezone(timezone.utc).replace(tzinfo=None)
        return ManagerialSnapshotPublisher._should_publish_stream(
            STREAM_FACTORY_MANAGERIAL_DAILY, self.min_interval_minutes, now=now
        )

    def build(self, as_of: date | None = None) -> dict:
        today = as_of or date.today()
        summary = self.summary_service.build(as_of=today)
        today_snapshot = summary.today_snapshot
        month_snapshot = summary.month_snapshot
        current_period = month_snapshot.period
        previous_period = month_snapshot.previous_period
        product_rows = self.summary_service.dashboard_service.product_client_repurchase(
            current_period, previous_period
        )
        alerts = self.summary_service.commercial_followup(summary)
        return {
            "schema_version": "1.0",
            "snapshot_id": str(uuid4()),
            "generated_at": _iso_now(),
            "as_of": today.isoformat(),
            "currency": str(month_snapshot.currency or ""),
            "period": _period(current_period),
            "previous_period": _period(previous_period),
            "today": _metrics(today_snapshot),
            "month": _metrics(month_snapshot),
            "previous_month": _metrics(month_snapshot, previous=True),
            "risk": _risk(summary.risk_result),
            "alerts": [
                {
                    "product_id": a.product_id,
                    "product_name": a.product_name,
                    "variation_percent": a.variation_percent,
                    "lost_count": a.lost_count,
                    "lost_tonnes": a.lost_tonnes,
                    "top_client_name": a.top_client_name,
                    "top_client_tonnes": a.top_client_tonnes,
                }
                for a in alerts
            ],
            "clients": [
                _client(row) for row in (summary.risk_result.rows or ())
            ],
            "products": [_product(row) for row in product_rows],
        }

    def publish(self, client, *, as_of: date | None = None) -> dict:
        snapshot = self.build(as_of=as_of)
        response = client.post_managerial_daily_snapshot(snapshot)
        accepted = isinstance(response, dict) and response.get("accepted") is True
        if accepted:
            SyncService.set_cursor(
                STREAM_FACTORY_MANAGERIAL_DAILY,
                int(time()),
                synced_at=datetime.now(timezone.utc),
            )
        return {
            "accepted": accepted,
            "snapshot_id": snapshot["snapshot_id"],
            "generated_at": snapshot["generated_at"],
        }
