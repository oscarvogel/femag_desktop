from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from peewee import fn

from app.models.load_orders import (
    LoadOrder,
    LoadOrderDestination,
    LoadOrderProduct,
)
from app.models.remittances import Remittance


NEXT_STEP_ARMAR_PALLETS = "pallets"
NEXT_STEP_EMITIR = "emit"
NEXT_STEP_CREAR_REMITO = "create_remittance"
NEXT_STEP_CERRAR = "close"
NEXT_STEP_VER_DETALLE = "detail"

NEXT_STEP_ARMAR_PALLETS_LABEL = "Armar pallets"
NEXT_STEP_EMITIR_LABEL = "Emitir"
NEXT_STEP_CREAR_REMITO_LABEL = "Crear remito"
NEXT_STEP_CERRAR_LABEL = "Cerrar"
NEXT_STEP_VER_DETALLE_LABEL = "Ver detalle"


@dataclass(frozen=True)
class NextLoadOrderStep:
    key: str
    label: str
    sigue: str


def compute_next_load_order_step(
    status: str,
    *,
    can_issue: bool = False,
    has_pending_remittance: bool = False,
    can_view_remittances: bool = False,
) -> NextLoadOrderStep:
    """Resuelve el paso siguiente y el texto de la columna ``Sigue``.

    Es una funcion pura: no consulta la base ni conoce widgets. Toda la regla
    de negocio del paso siguiente vive aca para poder probarla sin UI y para
    que la interfaz agentica use exactamente la misma regla.
    """
    if status == LoadOrder.STATUS_ANNULLED:
        return NextLoadOrderStep(
            NEXT_STEP_VER_DETALLE,
            NEXT_STEP_VER_DETALLE_LABEL,
            "Anulada",
        )
    if status == LoadOrder.STATUS_CLOSED:
        return NextLoadOrderStep(
            NEXT_STEP_VER_DETALLE,
            NEXT_STEP_VER_DETALLE_LABEL,
            "Terminada",
        )
    if status == LoadOrder.STATUS_ISSUED:
        if has_pending_remittance and can_view_remittances:
            return NextLoadOrderStep(
                NEXT_STEP_CREAR_REMITO,
                NEXT_STEP_CREAR_REMITO_LABEL,
                NEXT_STEP_CREAR_REMITO_LABEL,
            )
        return NextLoadOrderStep(
            NEXT_STEP_CERRAR,
            NEXT_STEP_CERRAR_LABEL,
            NEXT_STEP_CERRAR_LABEL,
        )
    if can_issue:
        return NextLoadOrderStep(
            NEXT_STEP_EMITIR,
            NEXT_STEP_EMITIR_LABEL,
            NEXT_STEP_EMITIR_LABEL,
        )
    return NextLoadOrderStep(
        NEXT_STEP_ARMAR_PALLETS,
        NEXT_STEP_ARMAR_PALLETS_LABEL,
        NEXT_STEP_ARMAR_PALLETS_LABEL,
    )


def _batch_pending_remittance_destinations(
    orders: list[LoadOrder],
) -> dict[int, list[int]]:
    """Destinos sin remito vigente para todas las ordenes de la pagina.

    Hace exactamente tres consultas para toda la pagina, nunca por fila:
    destinos, productos por destino y remitos. Un remito cubre un solo
    destino: dos destinos con el mismo cliente y domicilio necesitan dos
    remitos. Un destino sin productos no cuenta como pendiente porque
    ``RemittanceService.create_from_order`` lo rechaza.
    """
    order_ids = [order.id for order in orders]
    if not order_ids:
        return {}

    destinations_by_order: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    destination_rows = list(
        LoadOrderDestination.select(
            LoadOrderDestination.id,
            LoadOrderDestination.order,
            LoadOrderDestination.client,
            LoadOrderDestination.delivery_address,
        ).where(LoadOrderDestination.order.in_(order_ids))
    )
    for destination in destination_rows:
        destinations_by_order[destination.order_id].append(
            (
                destination.id,
                destination.client_id,
                destination.delivery_address_id,
            )
        )

    destinations_with_products = {
        row.destination_id
        for row in LoadOrderProduct.select(LoadOrderProduct.destination).where(
            LoadOrderProduct.order.in_(order_ids),
            LoadOrderProduct.destination.is_null(False),
        )
    }

    covered: Counter[tuple[int, int, int]] = Counter()
    remittance_rows = list(
        Remittance.select(
            Remittance.source_order,
            Remittance.client,
            Remittance.delivery_address,
        ).where(
            Remittance.source_order.in_(order_ids),
            Remittance.status != Remittance.STATUS_ANNULLED,
        )
    )
    for remittance in remittance_rows:
        covered[
            (
                remittance.source_order_id,
                remittance.client_id,
                remittance.delivery_address_id,
            )
        ] += 1

    pending: dict[int, list[int]] = {}
    for order_id in order_ids:
        order_pending: list[int] = []
        for destination_id, client_id, address_id in destinations_by_order.get(
            order_id, []
        ):
            if destination_id not in destinations_with_products:
                continue
            key = (order_id, client_id, address_id)
            if covered[key] > 0:
                covered[key] -= 1
                continue
            order_pending.append(destination_id)
        pending[order_id] = order_pending
    return pending


def _load_order_status_counts() -> tuple[int, int]:
    """Contadores de Pendientes y Emitidas en una sola consulta agregada."""
    grouped = (
        LoadOrder.select(LoadOrder.status, fn.COUNT(LoadOrder.id))
        .group_by(LoadOrder.status)
        .tuples()
    )
    counts = {status: count for status, count in grouped}
    pending = sum(counts.get(status, 0) for status in LoadOrder.PENDING_STATUSES)
    issued = counts.get(LoadOrder.STATUS_ISSUED, 0)
    return pending, issued
