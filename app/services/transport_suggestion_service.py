from dataclasses import dataclass

from app.models.load_orders import LoadOrder
from app.models.masters import Carrier, Driver, Truck
from app.services.load_order_service import LoadOrderService

SOURCE_LAST_ORDER = "last_order"
SOURCE_USUAL_TRUCK = "usual_truck"
SOURCE_ONLY_ACTIVE_TRUCK = "only_active_truck"
SOURCE_NONE = "none"


@dataclass(frozen=True)
class TransportSuggestion:
    truck: Truck | None
    trailer_domain: str | None
    source: str = SOURCE_NONE


class TransportSuggestionService:
    """Sugiere camión y semi para un chofer a partir del historial operativo (#1094).

    Servicio de solo lectura: no escribe maestros, no audita y no define
    permisos propios (la UI mantiene sus validaciones).

    Regla: se toma la última orden válida (``Emitida`` o ``Cerrada``) del
    chofer con su transportista actual, ordenada por fecha operativa
    descendente (``date desc``) con desempate estable por ``id desc``. Se
    sugiere la combinación real de esa orden (camión y semi de la misma
    orden), siempre que el camión siga activo y pertenezca al transportista
    actual y que el semi normalizado siga siendo una opción vigente del
    transportista. Si el historial no alcanza, se cae al camión habitual
    válido del maestro y, en su defecto, al único camión activo del
    transportista. Sin criterio válido no se inventan patentes.
    """

    def suggest_for_driver(self, driver: Driver | None) -> TransportSuggestion:
        if driver is None or not getattr(driver, "active", True):
            return TransportSuggestion(None, None, SOURCE_NONE)

        carrier_id = getattr(driver, "carrier_id", None)
        if carrier_id is None:
            return TransportSuggestion(None, None, SOURCE_NONE)
        carrier = Carrier.get_or_none(carrier_id)
        if carrier is None or not carrier.active:
            return TransportSuggestion(None, None, SOURCE_NONE)

        available_trailers = self._available_trailer_domains(carrier)

        last_order = (
            LoadOrder.select()
            .where(
                (LoadOrder.driver == driver)
                & (LoadOrder.carrier == carrier)
                & LoadOrder.status.in_((LoadOrder.STATUS_ISSUED, LoadOrder.STATUS_CLOSED))
            )
            .order_by(LoadOrder.date.desc(), LoadOrder.id.desc())
            .first()
        )
        if last_order is not None:
            truck = Truck.get_or_none(last_order.truck_id)
            if truck is not None and truck.active and truck.carrier_id == carrier.id:
                trailer = self._valid_trailer(last_order.trailer_domain, available_trailers)
                return TransportSuggestion(truck, trailer, SOURCE_LAST_ORDER)
            # El camión histórico ya no es válido: no se reutiliza su semi
            # ni esa combinación; se sigue con los fallbacks.

        usual_truck_id = getattr(driver, "usual_truck_id", None)
        if usual_truck_id is not None:
            usual = Truck.get_or_none(usual_truck_id)
            if usual is not None and usual.active and usual.carrier_id == carrier.id:
                trailer = self._valid_trailer(usual.trailer_domain, available_trailers)
                return TransportSuggestion(usual, trailer, SOURCE_USUAL_TRUCK)

        trucks = list(
            Truck.select().where(
                (Truck.active == True)  # noqa: E712
                & (Truck.carrier == carrier)
            )
        )
        if len(trucks) == 1:
            trailer = self._valid_trailer(trucks[0].trailer_domain, available_trailers)
            return TransportSuggestion(trucks[0], trailer, SOURCE_ONLY_ACTIVE_TRUCK)

        return TransportSuggestion(None, None, SOURCE_NONE)

    @staticmethod
    def _valid_trailer(value, available_trailers: set[str]) -> str | None:
        normalized = LoadOrderService._normalize_trailer_domain(value)
        return normalized if normalized in available_trailers else None

    @staticmethod
    def _available_trailer_domains(carrier: Carrier) -> set[str]:
        query = Truck.select(Truck.trailer_domain).where(
            (Truck.active == True)  # noqa: E712
            & (Truck.carrier == carrier)
            & (Truck.trailer_domain.is_null(False))
        )
        return {
            normalized
            for row in query
            if row.trailer_domain
            for normalized in (LoadOrderService._normalize_trailer_domain(row.trailer_domain),)
            if normalized
        }
