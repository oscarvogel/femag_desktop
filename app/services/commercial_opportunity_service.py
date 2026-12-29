"""Detección de oportunidades comerciales y bandeja de seguimiento (#1125, etapa 1).

Trabaja sin interfaz y sin envíos. Sólo lee datos comerciales reales (ERP
local) y, cuando se pide de forma explícita (``persist`` / ``snapshot``), guarda
la bandeja en la tabla propia del agente ``commercial_opportunity``. No modifica
pedidos, clientes, stock, precios ni envía mensajes externos.

Reutiliza la fuente única de recompra:
``ManagerialDashboardService.product_client_repurchase``.

Reglas de detección (Tramo A de #1125):

- **sin_recompra / caida_volumen**: compara el mes en curso contra el mismo
  tramo del mes anterior (``ReportPeriod.previous_equivalent()``), con los
  mismos kilos físicos y la misma tolerancia del informe de recompra. Sólo
  cuentan órdenes efectivas (``Emitida``/``Cerrada``); anuladas y pendientes no
  son compras. ``sin_recompra`` es alerta comercial, no pérdida confirmada.
- **recompra_vencida**: última compra y frecuencia habitual del cliente-
  producto (promedio de días entre pedidos efectivos) con datos suficientes
  (órdenes y antigüedad mínimas configurables). Sólo abre si la recompra ya
  venció respecto de la frecuencia; no reemplaza al criterio de período.
- **pedido_sin_seguimiento**: pedidos ``Pendiente``/``Borrador`` con cierta
  antigüedad, sin confundirlos con despacho ni factura. La evidencia lo deja
  explícito (``document_kind``, ``is_dispatch``, ``is_invoice``).
- Excluye clientes inactivos y oportunidades explicadas por un pedido
  pendiente del mismo cliente-producto (ese pedido ya da seguimiento a la
  compra).
- Prioriza por volumen estimado (toneladas) y, a igualdad, por antigüedad.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from datetime import date, timedelta

from peewee import JOIN

from app.config.database import database_proxy
from app.models.commercial_agent import CommercialOpportunity
from app.models.load_orders import (
    LoadOrder,
    LoadOrderDestination,
    LoadOrderProduct,
)
from app.models.masters import Client, Product, Salesperson
from app.reports.managerial_dashboard import ManagerialDashboardService, ReportPeriod
from app.services.audit_service import AuditService

AUDIT_MODULE = "Agente comercial"
DEFAULT_ACTOR = "agente_comercial"


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _iso_date(value) -> str | None:
    parsed = _as_date(value)
    return parsed.isoformat() if parsed else None


def _iso_datetime(value) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _period_info(period: ReportPeriod) -> dict:
    return {
        "label": period.label,
        "start": period.start.isoformat(),
        "end": period.end.isoformat(),
        "range": period.describe_range(),
    }


@dataclass(frozen=True)
class CommercialOpportunitySettings:
    """Umbrales configurables del detector.

    ``min_drop_percent`` y ``min_lost_tonnes`` comparten las variables del
    resumen gerencial diario (``FEMAG_MANAGERIAL_REPURCHASE_MIN_DROP_PCT`` y
    ``FEMAG_MANAGERIAL_REPURCHASE_MIN_LOST_TN``) para no tener dos criterios
    distintos de caída. El resto usa variables ``FEMAG_COMMERCIAL_AGENT_*``.
    """

    min_drop_percent: float = 15.0
    min_lost_tonnes: float = 1.0
    min_previous_tonnes: float = 1.0
    frequency_lookback_days: int = 365
    frequency_min_orders: int = 3
    frequency_min_span_days: int = 30
    frequency_overdue_factor: float = 1.5
    pending_order_min_age_days: int = 7

    def __post_init__(self) -> None:
        if min(
            self.min_drop_percent,
            self.min_lost_tonnes,
            self.min_previous_tonnes,
        ) < 0:
            raise ValueError("Los umbrales de volumen no pueden ser negativos.")
        if self.frequency_lookback_days <= 0:
            raise ValueError("frequency_lookback_days debe ser mayor que cero.")
        if self.frequency_min_orders < 2:
            raise ValueError("frequency_min_orders requiere al menos dos compras.")
        if self.frequency_min_span_days < 0:
            raise ValueError("frequency_min_span_days no puede ser negativo.")
        if self.frequency_overdue_factor <= 0:
            raise ValueError("frequency_overdue_factor debe ser mayor que cero.")
        if self.pending_order_min_age_days < 0:
            raise ValueError("pending_order_min_age_days no puede ser negativo.")

    @classmethod
    def from_env(cls) -> "CommercialOpportunitySettings":
        return cls(
            min_drop_percent=_env_float(
                "FEMAG_MANAGERIAL_REPURCHASE_MIN_DROP_PCT", 15.0
            ),
            min_lost_tonnes=_env_float(
                "FEMAG_MANAGERIAL_REPURCHASE_MIN_LOST_TN", 1.0
            ),
            min_previous_tonnes=_env_float(
                "FEMAG_COMMERCIAL_AGENT_MIN_PREVIOUS_TN", 1.0
            ),
            frequency_lookback_days=_env_int(
                "FEMAG_COMMERCIAL_AGENT_FREQUENCY_LOOKBACK_DAYS", 365
            ),
            frequency_min_orders=_env_int(
                "FEMAG_COMMERCIAL_AGENT_FREQUENCY_MIN_ORDERS", 3
            ),
            frequency_min_span_days=_env_int(
                "FEMAG_COMMERCIAL_AGENT_FREQUENCY_MIN_SPAN_DAYS", 30
            ),
            frequency_overdue_factor=_env_float(
                "FEMAG_COMMERCIAL_AGENT_FREQUENCY_OVERDUE_FACTOR", 1.5
            ),
            pending_order_min_age_days=_env_int(
                "FEMAG_COMMERCIAL_AGENT_PENDING_MIN_AGE_DAYS", 7
            ),
        )

    def as_dict(self) -> dict:
        return asdict(self)


class CommercialOpportunityService:
    """Detector, bandeja persistente y seguimiento de oportunidades comerciales."""

    def __init__(self, dashboard_service: ManagerialDashboardService | None = None):
        self.dashboard = dashboard_service or ManagerialDashboardService()

    # ------------------------------------------------------------------ periodo
    def analysis_period(self, as_of: date) -> tuple[ReportPeriod, ReportPeriod]:
        """Mes en curso hasta la fecha de corte contra el mismo tramo anterior."""
        current = ReportPeriod(as_of.replace(day=1), as_of, "Este mes")
        return current, current.previous_equivalent()

    # ------------------------------------------------------------------ carga
    def _client_info(self, client_id: int | None = None) -> dict[int, dict]:
        query = (
            Client.select(
                Client.id.alias("client_id"),
                Client.name.alias("client_name"),
                Client.active.alias("client_active"),
                Salesperson.id.alias("salesperson_id"),
                Salesperson.name.alias("salesperson_name"),
            )
            .join(
                Salesperson,
                JOIN.LEFT_OUTER,
                on=(Client.salesperson == Salesperson.id),
            )
            .dicts()
        )
        if client_id is not None:
            query = query.where(Client.id == client_id)
        return {int(row["client_id"]): row for row in query}

    def _pending_order_lines(
        self, as_of: date, client_id: int | None = None
    ) -> list[dict]:
        conditions = [
            LoadOrder.status.in_(LoadOrder.PENDING_STATUSES),
            LoadOrder.date <= as_of,
        ]
        if client_id is not None:
            conditions.append(LoadOrderDestination.client == client_id)
        return list(
            LoadOrderProduct.select(
                LoadOrder.id.alias("order_id"),
                LoadOrder.order_number.alias("order_number"),
                LoadOrder.date.alias("order_date"),
                LoadOrder.status.alias("order_status"),
                LoadOrderDestination.client.alias("client_id"),
                LoadOrder.client.alias("order_client_id"),
                LoadOrderProduct.product.alias("product_id"),
                Product.name.alias("product_name"),
                LoadOrderProduct.quantity.alias("quantity"),
                LoadOrderProduct.unit.alias("unit"),
                Product.peso_unitario_kg.alias("weight"),
            )
            .join(LoadOrder)
            .switch(LoadOrderProduct)
            .join(
                LoadOrderDestination,
                JOIN.LEFT_OUTER,
                on=(LoadOrderProduct.destination == LoadOrderDestination.id),
            )
            .switch(LoadOrderProduct)
            .join(Product)
            .where(*conditions)
            .dicts()
        )

    def _pending_orders(
        self, as_of: date, client_id: int | None = None
    ) -> tuple[dict[tuple[int, int], list[dict]], dict[tuple[int, int], dict]]:
        """Devuelve (pedidos por cliente-producto, pedidos agrupados por pedido-cliente)."""
        by_client_product: dict[tuple[int, int], list[dict]] = {}
        grouped: dict[tuple[int, int], dict] = {}
        for line in self._pending_order_lines(as_of, client_id=client_id):
            raw_client = line["client_id"] or line["order_client_id"]
            if raw_client is None:
                continue
            cid = int(raw_client)
            pid = int(line["product_id"])
            oid = int(line["order_id"])
            summary = {
                "order_id": oid,
                "order_number": int(line["order_number"]),
                "order_date": _iso_date(line["order_date"]),
                "order_status": line["order_status"],
            }
            by_client_product.setdefault((cid, pid), []).append(summary)
            target = grouped.setdefault(
                (oid, cid),
                {
                    "order_id": oid,
                    "order_number": int(line["order_number"]),
                    "order_date": _as_date(line["order_date"]),
                    "order_status": line["order_status"],
                    "client_id": cid,
                    "items": [],
                },
            )
            quantity = float(line["quantity"] or 0)
            weight = float(line["weight"] or 0)
            target["items"].append(
                {
                    "product_id": pid,
                    "product_name": line["product_name"],
                    "quantity": round(quantity, 3),
                    "unit": line["unit"],
                    "estimated_kilos": round(quantity * weight, 3),
                }
            )
        return by_client_product, grouped

    def _history_lines(
        self, as_of: date, lookback_days: int, client_id: int | None = None
    ) -> list[dict]:
        start = as_of - timedelta(days=max(int(lookback_days), 0))
        conditions = [
            LoadOrder.status.in_(self.dashboard.effective_statuses),
            LoadOrder.date <= as_of,
            LoadOrder.date >= start,
        ]
        if client_id is not None:
            conditions.append(LoadOrderDestination.client == client_id)
        return list(
            LoadOrderProduct.select(
                LoadOrder.id.alias("order_id"),
                LoadOrder.date.alias("order_date"),
                LoadOrderDestination.client.alias("client_id"),
                LoadOrder.client.alias("order_client_id"),
                LoadOrderProduct.product.alias("product_id"),
                Product.name.alias("product_name"),
                LoadOrderProduct.quantity.alias("quantity"),
                Product.peso_unitario_kg.alias("weight"),
            )
            .join(LoadOrder)
            .switch(LoadOrderProduct)
            .join(
                LoadOrderDestination,
                JOIN.LEFT_OUTER,
                on=(LoadOrderProduct.destination == LoadOrderDestination.id),
            )
            .switch(LoadOrderProduct)
            .join(Product)
            .where(*conditions)
            .dicts()
        )

    def _frequency_stats(
        self,
        as_of: date,
        settings: CommercialOpportunitySettings,
        client_id: int | None = None,
        clients: dict[int, dict] | None = None,
    ) -> dict[tuple[int, int], dict]:
        grouped: dict[tuple[int, int], dict] = {}
        for line in self._history_lines(
            as_of, settings.frequency_lookback_days, client_id=client_id
        ):
            raw_client = line["client_id"] or line["order_client_id"]
            if raw_client is None:
                continue
            cid = int(raw_client)
            key = (cid, int(line["product_id"]))
            target = grouped.setdefault(
                key,
                {
                    "orders": {},
                    "kilos": 0.0,
                    "client_name": (
                        (clients or {}).get(cid, {}).get("client_name") or ""
                    ),
                    "product_name": line["product_name"],
                },
            )
            oid = int(line["order_id"])
            target["orders"][oid] = _as_date(line["order_date"])
            quantity = float(line["quantity"] or 0)
            weight = float(line["weight"] or 0)
            target["kilos"] += quantity * weight
        stats: dict[tuple[int, int], dict] = {}
        for key, data in grouped.items():
            dates = [d for d in data["orders"].values() if d is not None]
            if not dates:
                continue
            order_count = len(data["orders"])
            first_date = min(dates)
            last_date = max(dates)
            span_days = (last_date - first_date).days
            usual = (
                round(span_days / (order_count - 1), 1) if order_count >= 2 else None
            )
            sufficient = bool(
                order_count >= settings.frequency_min_orders
                and span_days >= settings.frequency_min_span_days
                and usual is not None
                and usual > 0
            )
            stats[key] = {
                "orders": order_count,
                "first_date": first_date,
                "last_date": last_date,
                "usual_frequency_days": usual,
                "history_sufficient": sufficient,
                "days_since_last": (as_of - last_date).days,
                "average_order_tonnes_estimate": (
                    round((data["kilos"] / 1000.0) / order_count, 3)
                    if order_count
                    else 0.0
                ),
                "client_name": data["client_name"],
                "product_name": data["product_name"],
            }
        return stats

    # --------------------------------------------------------------- detector
    def detect(
        self,
        *,
        as_of: date | None = None,
        settings: CommercialOpportunitySettings | None = None,
        client_id: int | None = None,
    ) -> dict:
        """Simulación reproducible: no escribe ni envía nada.

        Devuelve oportunidades ordenadas por prioridad y antigüedad, junto con
        el detalle de candidatos excluidos (cliente inactivo o pedido pendiente
        que explica la oportunidad) y los parámetros usados.
        """
        as_of = as_of or date.today()
        settings = settings or CommercialOpportunitySettings.from_env()
        current, previous = self.analysis_period(as_of)
        result: dict = {
            "as_of": as_of.isoformat(),
            "cutoff_date": as_of.isoformat(),
            "current_period": _period_info(current),
            "previous_period": _period_info(previous),
            "settings": settings.as_dict(),
            "filters": {"client_id": client_id},
            "opportunities": [],
            "excluded": [],
        }
        if database_proxy.obj is None:
            result["counts"] = {"opportunities": 0, "excluded": 0, "by_reason": {}}
            return result

        clients = self._client_info(client_id)
        pending_by_client_product, pending_orders = self._pending_orders(
            as_of, client_id=client_id
        )
        frequency = self._frequency_stats(
            as_of, settings, client_id=client_id, clients=clients
        )
        rows = self.dashboard.product_client_repurchase(
            current, previous, client_id=client_id
        )
        period_tag = current.start.isoformat()
        opportunities: dict[str, dict] = {}
        excluded: list[dict] = []

        def is_active(cid: int) -> bool:
            info = clients.get(cid)
            return bool(info and info.get("client_active"))

        def client_payload(cid: int) -> dict:
            info = clients.get(cid) or {}
            return {
                "salesperson_id": info.get("salesperson_id"),
                "salesperson_name": info.get("salesperson_name") or "",
                "client_name": info.get("client_name") or "",
            }

        # 1) Recompra por período equivalente (sin_recompra / caida_volumen)
        for row in rows:
            cid = int(row["client_id"])
            pid = int(row["product_id"])
            cname = row["client_name"] or ""
            pname = row["product_name"] or ""
            if not is_active(cid):
                excluded.append(
                    {
                        "client_id": cid,
                        "client_name": cname,
                        "product_id": pid,
                        "product_name": pname,
                        "reason_candidate": row["status"],
                        "excluded_by": "cliente_inactivo",
                    }
                )
                continue
            reason = None
            priority = 0.0
            if (
                row["status"] == "sin_recompra"
                and float(row["previous_tonnes"]) >= settings.min_previous_tonnes
            ):
                reason = CommercialOpportunity.REASON_NO_REBUY
                priority = round(float(row["previous_tonnes"]), 3)
            elif (
                row["status"] == "compro_menos"
                and row["variation_kilos_percent"] is not None
                and float(row["variation_kilos_percent"])
                <= -abs(settings.min_drop_percent)
                and (
                    float(row["previous_tonnes"]) - float(row["current_tonnes"])
                )
                >= settings.min_lost_tonnes
            ):
                reason = CommercialOpportunity.REASON_VOLUME_DROP
                priority = round(
                    float(row["previous_tonnes"]) - float(row["current_tonnes"]),
                    3,
                )
            if reason is None:
                continue
            pending = pending_by_client_product.get((cid, pid)) or []
            if pending:
                excluded.append(
                    {
                        "client_id": cid,
                        "client_name": cname,
                        "product_id": pid,
                        "product_name": pname,
                        "reason_candidate": reason,
                        "excluded_by": "pedido_pendiente",
                        "pending_orders": pending,
                    }
                )
                continue
            freq = frequency.get((cid, pid)) or {}
            last_purchase = _as_date(
                row.get("current_last_date") or row.get("previous_last_date")
            )
            age_days = (as_of - last_purchase).days if last_purchase else 0
            client = client_payload(cid)
            key = f"{reason}:{cid}:{pid}:{period_tag}"
            evidence = {
                "source": "recompra",
                "erp_source": "ManagerialDashboardService.product_client_repurchase",
                "cutoff_date": as_of.isoformat(),
                "current_period": _period_info(current),
                "previous_period": _period_info(previous),
                "repurchase_status": row["status"],
                "previous_tonnes": row["previous_tonnes"],
                "current_tonnes": row["current_tonnes"],
                "lost_tonnes": round(
                    float(row["previous_tonnes"]) - float(row["current_tonnes"]),
                    3,
                ),
                "variation_kilos_percent": row["variation_kilos_percent"],
                "previous_orders": row["previous_orders"],
                "current_orders": row["current_orders"],
                "previous_last_date": row["previous_last_date"],
                "current_last_date": row["current_last_date"],
                "last_purchase_date": _iso_date(last_purchase),
                "usual_frequency_days": freq.get("usual_frequency_days"),
                "history_orders": freq.get("orders"),
                "history_sufficient": bool(freq.get("history_sufficient")),
                "salesperson_is_current_assignment": True,
            }
            if reason == CommercialOpportunity.REASON_NO_REBUY:
                evidence["note"] = (
                    "Sin recompra es una alerta comercial, no una pérdida confirmada."
                )
            opportunities[key] = {
                "opportunity_key": key,
                "reason": reason,
                "client_id": cid,
                "client_name": cname or client["client_name"],
                "product_id": pid,
                "product_name": pname,
                "salesperson_id": client["salesperson_id"],
                "salesperson_name": client["salesperson_name"],
                "priority": priority,
                "age_days": max(age_days, 0),
                "cutoff_date": as_of.isoformat(),
                "evidence": evidence,
            }

        # 2) Recompra vencida respecto de la frecuencia habitual
        covered_pairs = {
            (item["client_id"], item["product_id"])
            for item in opportunities.values()
            if item.get("product_id") is not None
        }
        for (cid, pid), stat in sorted(frequency.items()):
            if (cid, pid) in covered_pairs:
                continue
            if not stat["history_sufficient"]:
                continue
            if not is_active(cid):
                continue
            usual = float(stat["usual_frequency_days"] or 0)
            if usual <= 0:
                continue
            if stat["days_since_last"] <= usual * settings.frequency_overdue_factor:
                continue
            pending = pending_by_client_product.get((cid, pid)) or []
            if pending:
                excluded.append(
                    {
                        "client_id": cid,
                        "client_name": stat["client_name"] or "",
                        "product_id": pid,
                        "product_name": stat["product_name"] or "",
                        "reason_candidate": CommercialOpportunity.REASON_OVERDUE,
                        "excluded_by": "pedido_pendiente",
                        "pending_orders": pending,
                    }
                )
                continue
            client = client_payload(cid)
            key = f"{CommercialOpportunity.REASON_OVERDUE}:{cid}:{pid}:{period_tag}"
            evidence = {
                "source": "frecuencia",
                "erp_source": "LoadOrder efectivo (Emitida/Cerrada)",
                "cutoff_date": as_of.isoformat(),
                "current_period": _period_info(current),
                "previous_period": _period_info(previous),
                "last_purchase_date": stat["last_date"].isoformat(),
                "days_since_last_purchase": stat["days_since_last"],
                "usual_frequency_days": usual,
                "overdue_ratio": round(stat["days_since_last"] / usual, 2),
                "history_orders": stat["orders"],
                "history_first_date": stat["first_date"].isoformat(),
                "history_last_date": stat["last_date"].isoformat(),
                "history_sufficient": True,
                "average_order_tonnes_estimate": stat[
                    "average_order_tonnes_estimate"
                ],
                "salesperson_is_current_assignment": True,
                "note": (
                    "La recompra está vencida respecto de la frecuencia habitual; "
                    "confirmar antes de contactar."
                ),
            }
            opportunities[key] = {
                "opportunity_key": key,
                "reason": CommercialOpportunity.REASON_OVERDUE,
                "client_id": cid,
                "client_name": stat["client_name"] or client["client_name"],
                "product_id": pid,
                "product_name": stat["product_name"],
                "salesperson_id": client["salesperson_id"],
                "salesperson_name": client["salesperson_name"],
                "priority": stat["average_order_tonnes_estimate"],
                "age_days": stat["days_since_last"],
                "cutoff_date": as_of.isoformat(),
                "evidence": evidence,
            }

        # 3) Pedidos pendientes sin seguimiento (pedido != despacho != factura)
        for (order_id, cid), order in sorted(pending_orders.items()):
            if not is_active(cid):
                excluded.append(
                    {
                        "client_id": cid,
                        "client_name": (clients.get(cid) or {}).get("client_name") or "",
                        "product_id": None,
                        "product_name": None,
                        "reason_candidate": CommercialOpportunity.REASON_PENDING_ORDER,
                        "excluded_by": "cliente_inactivo",
                        "order_number": order["order_number"],
                    }
                )
                continue
            order_date = _as_date(order["order_date"])
            if order_date is None:
                continue
            age_days = (as_of - order_date).days
            if age_days < settings.pending_order_min_age_days:
                continue
            estimated_tonnes = round(
                sum(item["estimated_kilos"] for item in order["items"]) / 1000.0,
                3,
            )
            client = client_payload(cid)
            key = (
                f"{CommercialOpportunity.REASON_PENDING_ORDER}:{order_id}:{cid}"
            )
            evidence = {
                "source": "pedido",
                "erp_source": "LoadOrder",
                "document_kind": "pedido",
                "is_dispatch": False,
                "is_invoice": False,
                "note": (
                    "Pedido pendiente: no es despacho ni factura; requiere seguimiento."
                ),
                "cutoff_date": as_of.isoformat(),
                "order_id": order_id,
                "order_number": order["order_number"],
                "order_date": order_date.isoformat(),
                "order_status": order["order_status"],
                "age_days": age_days,
                "estimated_tonnes": estimated_tonnes,
                "items": order["items"],
                "salesperson_is_current_assignment": True,
            }
            opportunities[key] = {
                "opportunity_key": key,
                "reason": CommercialOpportunity.REASON_PENDING_ORDER,
                "client_id": cid,
                "client_name": client["client_name"],
                "product_id": None,
                "product_name": None,
                "salesperson_id": client["salesperson_id"],
                "salesperson_name": client["salesperson_name"],
                "priority": estimated_tonnes,
                "age_days": age_days,
                "cutoff_date": as_of.isoformat(),
                "evidence": evidence,
            }

        ordered = sorted(
            opportunities.values(),
            key=lambda item: (
                -float(item["priority"]),
                -int(item["age_days"]),
                item["opportunity_key"],
            ),
        )
        by_reason: dict[str, int] = {}
        for item in ordered:
            by_reason[item["reason"]] = by_reason.get(item["reason"], 0) + 1
        result["opportunities"] = ordered
        result["excluded"] = sorted(
            excluded,
            key=lambda item: (
                str(item.get("excluded_by") or ""),
                str(item.get("client_name") or ""),
                str(item.get("product_name") or ""),
                str(item.get("reason_candidate") or ""),
            ),
        )
        result["counts"] = {
            "opportunities": len(ordered),
            "excluded": len(result["excluded"]),
            "by_reason": dict(sorted(by_reason.items())),
        }
        return result

    # ------------------------------------------------------------- bandeja
    def persist(
        self,
        candidates: list[dict],
        *,
        as_of: date,
        full_scan: bool = True,
    ) -> dict:
        """Guarda/actualiza la bandeja sin pisar el seguimiento humano.

        Sólo escribe campos propios del detector (evidencia, prioridad, corte,
        vendedor). No reabre oportunidades cerradas/descartadas y preserva
        ``status``, ``responsible`` y ``next_contact_date`` cuando existen. Con
        ``full_scan=True`` cierra automáticamente las ``nueva`` que ya no se
        detectaron (las que un humano tomó no se tocan).
        """
        if database_proxy.obj is None:
            raise RuntimeError("La base de datos no está inicializada.")
        created = updated = unchanged = closed = 0
        seen: set[str] = set()
        for cand in candidates:
            key = str(cand["opportunity_key"])
            seen.add(key)
            row = CommercialOpportunity.get_or_none(
                CommercialOpportunity.opportunity_key == key
            )
            if row is None:
                CommercialOpportunity.create(
                    opportunity_key=key,
                    client_id=int(cand["client_id"]),
                    client_name=cand.get("client_name") or "",
                    product_id=cand.get("product_id"),
                    product_name=cand.get("product_name"),
                    salesperson_id=cand.get("salesperson_id"),
                    salesperson_name=cand.get("salesperson_name") or None,
                    reason=str(cand["reason"]),
                    priority=float(cand.get("priority") or 0.0),
                    status=CommercialOpportunity.STATUS_NEW,
                    responsible=cand.get("salesperson_name") or None,
                    cutoff_date=as_of,
                    evidence=cand["evidence"],
                )
                created += 1
                continue
            if row.status in (
                CommercialOpportunity.STATUS_CLOSED,
                CommercialOpportunity.STATUS_DISCARDED,
            ):
                unchanged += 1
                continue
            detector_values = {
                "client_name": cand.get("client_name") or "",
                "product_name": cand.get("product_name"),
                "salesperson_id": cand.get("salesperson_id"),
                "salesperson_name": cand.get("salesperson_name") or None,
                "reason": str(cand["reason"]),
                "priority": float(cand.get("priority") or 0.0),
                "cutoff_date": as_of,
                "evidence": cand["evidence"],
            }
            changed = False
            for field, value in detector_values.items():
                if getattr(row, field) != value:
                    setattr(row, field, value)
                    changed = True
            if changed:
                row.save()
                updated += 1
            else:
                unchanged += 1
        if full_scan:
            for row in (
                CommercialOpportunity.select().where(
                    CommercialOpportunity.status == CommercialOpportunity.STATUS_NEW
                )
            ):
                if row.opportunity_key in seen:
                    continue
                row.status = CommercialOpportunity.STATUS_CLOSED
                row.closed_reason = "ya_no_detectada"
                row.save()
                closed += 1
        return {
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "closed": closed,
            "total": len(candidates),
        }

    def serialize_opportunity(
        self, row: CommercialOpportunity, *, today: date | None = None
    ) -> dict:
        next_contact = _as_date(row.next_contact_date)
        return {
            "id": row.id,
            "opportunity_key": row.opportunity_key,
            "reason": row.reason,
            "status": row.status,
            "client_id": row.client_id,
            "client_name": row.client_name,
            "product_id": row.product_id,
            "product_name": row.product_name,
            "salesperson_id": row.salesperson_id,
            "salesperson_name": row.salesperson_name,
            "priority": row.priority,
            "responsible": row.responsible,
            "next_contact_date": _iso_date(next_contact),
            "followup_overdue": bool(
                today is not None
                and next_contact is not None
                and next_contact <= today
                and row.status in CommercialOpportunity.OPEN_STATUSES
            ),
            "cutoff_date": _iso_date(row.cutoff_date),
            "evidence": row.evidence or {},
            "closed_reason": row.closed_reason,
            "created_at": _iso_datetime(row.created_at),
            "updated_at": _iso_datetime(row.updated_at),
        }

    def list_inbox(
        self,
        *,
        status: str | None = None,
        client_id: int | None = None,
        include_closed: bool = False,
        followup_due_on: date | None = None,
    ) -> list[dict]:
        """Lista la bandeja persistente (por defecto sólo oportunidades abiertas)."""
        conditions = []
        if status is not None:
            conditions.append(CommercialOpportunity.status == status)
        elif not include_closed:
            conditions.append(
                CommercialOpportunity.status.in_(
                    CommercialOpportunity.OPEN_STATUSES
                )
            )
        if client_id is not None:
            conditions.append(CommercialOpportunity.client_id == client_id)
        if followup_due_on is not None:
            conditions.append(
                CommercialOpportunity.next_contact_date.is_null(False)
                & (CommercialOpportunity.next_contact_date <= followup_due_on)
            )
        query = CommercialOpportunity.select()
        if conditions:
            query = query.where(*conditions)
        rows = query.order_by(
            CommercialOpportunity.priority.desc(),
            CommercialOpportunity.cutoff_date.desc(),
            CommercialOpportunity.id,
        )
        return [
            self.serialize_opportunity(row, today=followup_due_on) for row in rows
        ]

    def update_followup(
        self,
        opportunity_id: int,
        *,
        status: str | None = None,
        responsible: str | None = None,
        next_contact_date: date | str | None = None,
        actor: str | None = None,
        note: str | None = None,
    ) -> dict:
        """Actualiza estado, responsable o próximo contacto y audita el cambio."""
        row = CommercialOpportunity.get_or_none(
            CommercialOpportunity.id == opportunity_id
        )
        if row is None:
            raise ValueError("La oportunidad comercial no existe.")
        if status is not None and status not in CommercialOpportunity.STATUSES:
            raise ValueError(
                f"Estado desconocido: {status!r}. Válidos: "
                + ", ".join(CommercialOpportunity.STATUSES)
            )
        date_touched = next_contact_date is not None
        parsed_date: date | None = None
        if date_touched:
            if isinstance(next_contact_date, str):
                try:
                    parsed_date = date.fromisoformat(next_contact_date)
                except ValueError as exc:
                    raise ValueError(
                        "La fecha de próximo contacto debe tener formato AAAA-MM-DD."
                    ) from exc
            elif isinstance(next_contact_date, date):
                parsed_date = next_contact_date
            else:
                raise ValueError(
                    "La fecha de próximo contacto debe tener formato AAAA-MM-DD."
                )
        old = {
            "status": row.status,
            "responsible": row.responsible,
            "next_contact_date": _iso_date(row.next_contact_date),
            "closed_reason": row.closed_reason,
        }
        if status is not None:
            row.status = status
            if status == CommercialOpportunity.STATUS_CLOSED:
                row.closed_reason = "cerrada_manual"
            elif status == CommercialOpportunity.STATUS_DISCARDED:
                row.closed_reason = "descartada_manual"
            else:
                row.closed_reason = None
        if responsible is not None:
            row.responsible = responsible.strip() or None
        if date_touched:
            row.next_contact_date = parsed_date
        new = {
            "status": row.status,
            "responsible": row.responsible,
            "next_contact_date": _iso_date(row.next_contact_date),
            "closed_reason": row.closed_reason,
        }
        if old != new:
            row.save()
            AuditService().record(
                user=actor or DEFAULT_ACTOR,
                module=AUDIT_MODULE,
                action="actualizar seguimiento",
                record_ref=row.opportunity_key,
                old_value=old,
                new_value=new,
                observation=note,
            )
        return self.serialize_opportunity(row)
