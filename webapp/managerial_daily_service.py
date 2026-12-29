"""Corte diario de gerencia por instalación FEMAG. Solo recibe datos calculados."""
from datetime import date, datetime, timezone
from math import isfinite
from uuid import UUID

from app.config.database import database_proxy
from app.models.sync import SyncProjection
from webapp.managerial_dashboard_service import _upsert_projection

DAILY = "managerial_daily"
RISK = "managerial_daily_risk"
PRODUCTS = "managerial_daily_products"
METRICS = {"valued_dispatches", "tonnes", "orders", "average_ticket"}
BALANCES = {"balance", "overdue", "due_7"}
VOLUMES = {"previous_kilos", "current_kilos", "previous_total", "current_total"}
HEADER = {"schema_version", "snapshot_id", "generated_at", "as_of", "currency",
          "period", "previous_period", "today", "month", "previous_month", "risk", "alerts"}


def _check(condition):
    if not condition:
        raise ValueError("Corte gerencial invalido")


def _fields(obj, keys):
    _check(isinstance(obj, dict) and obj.keys() == keys)


def _numbers(row, keys):
    for key in keys:
        value = row[key]
        _check(type(value) in (int, float) and abs(value) < 10**18 and isfinite(value))


def _text(value, length=255):
    _check(isinstance(value, str) and 0 < len(value.strip()) <= length)
    return value


def _day(value):
    parsed = date.fromisoformat(_text(value, 10))
    _check(parsed.isoformat() == value)
    return parsed


def validate_daily(data):
    _fields(data, HEADER | {"clients", "products"})
    _check(data["schema_version"] == "1.0")
    _check(str(UUID(_text(data["snapshot_id"], 36))) == data["snapshot_id"])
    generated = datetime.fromisoformat(_text(data["generated_at"], 40).replace("Z", "+00:00"))
    _check(generated.tzinfo is not None)
    _check(_text(data["currency"], 3).isalpha() and len(data["currency"]) == 3)
    day = _day(data["as_of"])
    for key in ("period", "previous_period"):
        period = data[key]
        _fields(period, {"start", "end"})
        _check(_day(period["start"]) <= _day(period["end"]))
    _check(_day(data["period"]["start"]) == day.replace(day=1))
    _check(_day(data["period"]["end"]) == day)
    _check(data["previous_period"]["end"] < data["period"]["start"])
    _check(isinstance(data["alerts"], list) and len(data["alerts"]) <= 3)
    for alert in data["alerts"]:
        metrics = {"variation_percent", "lost_tonnes", "top_client_tonnes"}
        _fields(alert, metrics | {"product_id", "product_name", "lost_count", "top_client_name"})
        _numbers(alert, metrics)
        for field in ("product_id", "lost_count"):
            _check(type(alert[field]) is int and 0 < alert[field] < 2**63)
        _text(alert["product_name"])
        _text(alert["top_client_name"])
    for key in ("today", "month", "previous_month", "risk"):
        keys = BALANCES if key == "risk" else METRICS
        _fields(data[key], keys)
        _numbers(data[key], keys)
    for key in ("clients", "products"):
        _check(isinstance(data[key], list))
        seen = set()
        for row in data[key]:
            common = {"client_id", "client_name"}
            if key == "clients":
                _fields(row, common | BALANCES | {"max_days_overdue"})
                _numbers(row, BALANCES)
                age = row["max_days_overdue"]
                _check(type(age) is int and 0 <= age < 10**7)
                identity = row["client_id"]
            else:
                _fields(row, common | VOLUMES | {"product_id", "product_name", "status"})
                _numbers(row, VOLUMES)
                _text(row["product_name"])
                _check(_text(row["status"], 40) in {
                    "nuevo", "sin_recompra", "compro_menos", "igual", "compro_mas"
                })
                _check(type(row["product_id"]) is int and 0 < row["product_id"] < 2**63)
                identity = (row["client_id"], row["product_id"])
            _text(row["client_name"])
            _check(type(row["client_id"]) is int and 0 < row["client_id"] < 2**63)
            _check(identity not in seen)
            seen.add(identity)
    return generated.astimezone(timezone.utc)


def apply_daily(data):
    generated = validate_daily(data)
    day = data["as_of"]
    header = {k: data[k] for k in HEADER}
    # Los bloques de diez filas caben en TEXT incluso con nombres UTF-8 largos.
    with database_proxy.atomic():
        query = SyncProjection.select().where(
            (SyncProjection.resource_type == DAILY) & (SyncProjection.resource_uid == day)
        )
        if database_proxy.for_update:
            query = query.for_update()
        current = query.first()
        if current and current.payload["snapshot_id"] == data["snapshot_id"]:
            return {"accepted": True, "duplicate": True}
        if not _upsert_projection(DAILY, day, header, generated):
            return {"accepted": False, "stale": True}
        SyncProjection.update(published_at=datetime.now(timezone.utc).replace(tzinfo=None)).where(
            (SyncProjection.resource_type == DAILY) & (SyncProjection.resource_uid == day)
        ).execute()
        for kind, rows in ((RISK, data["clients"]), (PRODUCTS, data["products"])):
            SyncProjection.delete().where(
                (SyncProjection.resource_type == kind)
                & SyncProjection.resource_uid.startswith(day + ":")
            ).execute()
            for i in range(0, len(rows), 10):
                part = {"snapshot_id": data["snapshot_id"], "as_of": day,
                        "generated_at": data["generated_at"], "rows": rows[i:i + 10]}
                _upsert_projection(kind, f"{day}:{i // 10}", part, generated)
    return {"accepted": True, "snapshot_id": data["snapshot_id"]}
