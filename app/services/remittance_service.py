from datetime import date
from decimal import Decimal, InvalidOperation

from peewee import MySQLDatabase

from app.config.database import database_proxy
from app.models.load_orders import LoadOrder, LoadOrderDestination
from app.models.masters import Carrier, Client, ClientAddress, Driver, Product, Truck
from app.models.remittances import Remittance, RemittanceItem, RemittanceSeries
from app.models.security import User
from app.models.system import NumberSequence
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.f150_batch_service import F150BatchService
from app.services.permission_service import PermissionService
from app.services.pricing import as_money, price_for_client_list


ANNUL_PERMISSION_MESSAGE = (
    "No tiene permiso para anular remitos. Se requiere la autorización de un administrador."
)


def can_annul_remittances(user: User | None) -> bool:
    """Indica si el usuario puede anular remitos sin autorizacion adicional."""
    if user is None or not getattr(user, "active", False):
        return False
    return PermissionService().has_permission(
        user, "Operaciones", "anular", "Remitos"
    )


class RemittanceIssueBlocked(ValueError):
    """La emision quedo bloqueada por datos obligatorios del F150.

    El remito sigue siendo un borrador editable: no se consumio numeracion,
    no se creo lote/archivo F150 y no se registro la auditoria de emision.
    """

    def __init__(self, identity: str, issues: list[str]):
        self.identity = identity
        self.issues = list(dict.fromkeys(issues))
        super().__init__(self.operator_message())

    def operator_message(self) -> str:
        lines = "\n".join(f"- {issue}" for issue in self.issues)
        return (
            "Faltan o son inválidos datos obligatorios para generar el "
            "formulario F150.\n\n"
            f"Remito {self.identity}:\n{lines}\n\n"
            f"{self._correction_guidance()}\n\n"
            "El remito permanece guardado como borrador y puede seguir "
            "modificándose. Corrija los datos indicados y vuelva a intentar la "
            "emisión. No se ha consumido ningún número del talonario."
        )

    def _correction_guidance(self) -> str:
        text = " ".join(self.issues).casefold()
        entries = []
        if "cliente" in text or "destino" in text:
            entries.append(
                "Cliente/destino: Maestros → Clientes (CUIT, nombre, domicilio y "
                "localidad DGR) o el botón Corregir datos DGR de la pantalla F150."
            )
        if "transportista" in text:
            entries.append(
                "Transportista: Maestros → Transportistas (CUIT, nombre, tipo, "
                "código, domicilio fiscal y localidad DGR)."
            )
        if "chofer" in text:
            entries.append(
                "Chofer: Maestros → Choferes (CUIT/documento, nombre, domicilio "
                "fiscal y localidad DGR)."
            )
        if "camión" in text or "camion" in text:
            entries.append(
                "Camión/acoplado: Maestros → Transporte (patente, tipo de "
                "chasis y tipo de acoplado)."
            )
        if "detalle:" in text or "no tiene detalle" in text or "producto" in text:
            entries.append(
                "Producto: Maestros → Productos (clasificación y unidad DGR, "
                "precio) o el botón Corregir datos DGR de la pantalla F150."
            )
        if "origen dgr" in text:
            entries.append(
                "Origen DGR: Configuración del F150 (localidad de origen)."
            )
        if "numeracion" in text or "numeración" in text or "numero de remito" in text:
            entries.append("Numeración: Talonarios / número del formulario.")
        if not entries:
            return "Revise los datos del remito y de los maestros."
        return "Dónde corregir:\n" + "\n".join(f"- {entry}" for entry in entries)


class RemittanceAlreadyIssued(ValueError):
    """Otro puesto ya emitio o cambio de estado el remito antes de este intento.

    Es la salida del segundo operador cuando dos puestos intentan emitir el
    mismo borrador: el primero gana el bloqueo, emite y consume un solo numero;
    el segundo espera, relee el estado real y recibe este mensaje sin efectos.
    """

    def __init__(self, identity: str, status: str | None):
        self.identity = identity
        self.status = status
        if status == Remittance.STATUS_ISSUED:
            detail = "ya fue emitido por otro puesto"
        else:
            detail = f"ya no está en borrador (estado actual: {status or 'desconocido'})"
        super().__init__(
            f"El remito {identity} {detail}. "
            "Actualice la lista para ver el estado actual y vuelva a intentar."
        )


class RemittanceEditConflict(ValueError):
    """El remito cambio de estado o fue editado mientras se guardaba.

    La ventana de edicion puede haber quedado abierta mientras otro puesto
    emitia o modificaba el mismo borrador. El guardado se rechaza completo para
    no pisar snapshots, renglones ni datos de un remito ya emitido.
    """

    def __init__(self, status: str | None):
        self.status = status
        if status == Remittance.STATUS_ISSUED:
            message = (
                "Este remito fue emitido desde otro puesto mientras usted lo estaba "
                "editando. No es posible guardar las modificaciones. Actualice la "
                "información para consultar el remito emitido."
            )
        elif status == Remittance.STATUS_ANNULLED:
            message = (
                "Este remito fue anulado desde otro puesto mientras usted lo estaba "
                "editando. No es posible guardar las modificaciones. Actualice la "
                "información para consultar el remito."
            )
        else:
            message = (
                "Este remito fue modificado desde otro puesto mientras usted lo estaba "
                "editando. No es posible guardar las modificaciones. Actualice la "
                "información para consultar el remito actualizado."
            )
        super().__init__(message)


class RemittanceChangedElsewhere(ValueError):
    """La pantalla del operador quedo desactualizada antes de emitir."""

    def __init__(self):
        super().__init__(
            "Este remito fue modificado desde otro puesto desde que se actualizó "
            "la lista. No es posible emitirlo con los datos que está viendo. "
            "Actualice la información para consultar el remito actualizado."
        )


class RemittanceSeriesService:
    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()

    @staticmethod
    def _point_of_sale(value: str) -> str:
        normalized = str(value or "").strip().replace("-", "")
        if not normalized.isdigit() or len(normalized) > 4:
            raise ValueError("El punto de venta debe contener hasta 4 dígitos.")
        return normalized.zfill(4)

    @staticmethod
    def _validate_numbers(next_number: int, end_number: int | None) -> None:
        if next_number <= 0:
            raise ValueError("El próximo número debe ser mayor que cero.")
        if end_number is not None and end_number < next_number:
            raise ValueError("El número final no puede ser menor que el próximo número.")
        if next_number > 99999999 or (end_number is not None and end_number > 99999999):
            raise ValueError("La numeración del talonario admite hasta 8 dígitos.")

    def save(
        self,
        *,
        name: str,
        point_of_sale: str,
        next_number: int,
        end_number: int | None = None,
        active: bool = True,
        is_default: bool = False,
        series: RemittanceSeries | None = None,
    ) -> RemittanceSeries:
        name = str(name or "").strip()
        if not name:
            raise ValueError("Debe indicar un nombre para el talonario.")
        point = self._point_of_sale(point_of_sale)
        self._validate_numbers(next_number, end_number)
        if is_default and not active:
            raise ValueError("El talonario predeterminado debe estar activo.")
        used_numbers = [
            int(remittance.physical_number)
            for remittance in Remittance.select().where(
                (Remittance.physical_point_of_sale == point)
                & (Remittance.physical_number.is_null(False))
            )
        ]
        if used_numbers and next_number <= max(used_numbers):
            raise ValueError("El próximo número debe ser posterior al último remito emitido.")
        old_value = self.snapshot(series) if series is not None else None
        with database_proxy.atomic():
            if is_default:
                RemittanceSeries.update(is_default=False).where(
                    RemittanceSeries.is_default == True  # noqa: E712
                ).execute()
            if series is None:
                series = RemittanceSeries.create(
                    name=name,
                    document_type="Remito R",
                    point_of_sale=point,
                    next_number=next_number,
                    end_number=end_number,
                    active=active,
                    is_default=is_default,
                    created_by=self.current_user,
                    updated_by=self.current_user,
                )
                action = "crear talonario"
            else:
                series = RemittanceSeries.get_by_id(series.id)
                series.name = name
                series.point_of_sale = point
                series.next_number = next_number
                series.end_number = end_number
                series.active = active
                series.is_default = is_default
                series.updated_by = self.current_user
                series.save()
                action = "modificar talonario"
            self.audit_service.record(
                user=self.current_user,
                module="Remitos",
                action=action,
                record_ref=f"RemittanceSeries:{series.id}",
                old_value=old_value,
                new_value=self.snapshot(series),
            )
        return series

    def skip_number(self, series: RemittanceSeries, *, reason: str) -> RemittanceSeries:
        reason = str(reason or "").strip()
        if not reason:
            raise ValueError("Debe indicar por qué se salta la hoja.")
        with database_proxy.atomic():
            series = RemittanceSeries.get_by_id(series.id)
            self._ensure_available(series)
            skipped = series.next_number
            series.next_number += 1
            series.updated_by = self.current_user
            series.save()
            self.audit_service.record(
                user=self.current_user,
                module="Remitos",
                action="saltar hoja",
                record_ref=f"RemittanceSeries:{series.id}",
                old_value={"next_number": skipped},
                new_value={"next_number": series.next_number},
                observation=reason,
            )
        return series

    @staticmethod
    def default() -> RemittanceSeries | None:
        return (
            RemittanceSeries.select()
            .where(
                (RemittanceSeries.active == True)  # noqa: E712
                & (RemittanceSeries.is_default == True)  # noqa: E712
            )
            .order_by(RemittanceSeries.id)
            .first()
        )

    @staticmethod
    def preview(series: RemittanceSeries | None) -> str:
        if series is None:
            return "Sin talonario configurado"
        return f"{series.point_of_sale}-{series.next_number:08d} (se asigna al emitir)"

    @staticmethod
    def _ensure_available(series: RemittanceSeries) -> None:
        if not series.active:
            raise ValueError("El talonario seleccionado está inactivo.")
        if series.end_number is not None and series.next_number > series.end_number:
            raise ValueError("El talonario seleccionado no tiene más números disponibles.")

    def allocate(self, series: RemittanceSeries) -> tuple[str, str]:
        for _attempt in range(5):
            query = RemittanceSeries.select().where(
                RemittanceSeries.id == series.id
            )
            if isinstance(database_proxy.obj, MySQLDatabase):
                # MySQL/MariaDB usan REPEATABLE READ: una lectura normal puede
                # seguir viendo el next_number viejo aunque otro puesto ya lo
                # haya incrementado. El locking read espera y trae el valor
                # vigente, evitando el falso "no se pudo reservar" y los huecos.
                query = query.for_update()
            current = query.get()
            self._ensure_available(current)
            number = current.next_number
            updated = (
                RemittanceSeries.update(
                    next_number=number + 1,
                    updated_by=self.current_user,
                )
                .where(
                    (RemittanceSeries.id == current.id)
                    & (RemittanceSeries.next_number == number)
                )
                .execute()
            )
            if updated == 1:
                return current.point_of_sale, f"{number:08d}"
        raise RuntimeError("No se pudo reservar el próximo número del talonario.")

    @staticmethod
    def snapshot(series: RemittanceSeries | None) -> dict | None:
        if series is None:
            return None
        return {
            "id": series.id,
            "name": series.name,
            "document_type": series.document_type,
            "point_of_sale": series.point_of_sale,
            "next_number": series.next_number,
            "end_number": series.end_number,
            "active": series.active,
            "is_default": series.is_default,
        }


class RemittanceService:
    """Reglas de negocio del remito independiente.

    La Orden de carga es solo una fuente opcional de precarga. Los snapshots
    guardados en el remito son deliberadamente independientes de cambios
    posteriores en maestros u ordenes.
    """

    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()

    def _next_internal_number(self) -> str:
        sequence, _ = NumberSequence.get_or_create(
            name="remittance", defaults={"current_number": 0}
        )
        sequence.current_number += 1
        sequence.save()
        return f"REM-{sequence.current_number:08d}"

    @staticmethod
    def _normalize_physical_number(value: str | None, *, size: int) -> str | None:
        if value is None or not str(value).strip():
            return None
        normalized = str(value).strip().replace("-", "")
        if not normalized.isdigit():
            raise ValueError("La numeracion fisica del remito debe contener solo digitos.")
        if len(normalized) > size:
            raise ValueError("La numeracion fisica del remito excede el largo permitido.")
        return normalized.zfill(size)

    @staticmethod
    def _normalize_trailer_domain(value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("El semi/acoplado debe ser una patente valida.")
        cleaned = "".join(ch for ch in value.strip().upper() if ch.isalnum())
        return cleaned or None

    @staticmethod
    def _ensure_physical_unique(
        point: str | None,
        number: str | None,
        *,
        exclude_id: int | None = None,
    ) -> None:
        """Rechaza con mensaje claro un numero de remito ya utilizado.

        El numero no es correlativo: se acepta cualquier valor libre, pero
        nunca uno que ya exista en otro remito (incluidos anios/talonarios
        distintos que compartan punto y numero).
        """
        if not point or not number:
            return
        query = Remittance.select().where(
            (Remittance.physical_point_of_sale == point)
            & (Remittance.physical_number == number)
        )
        if exclude_id is not None:
            query = query.where(Remittance.id != exclude_id)
        if query.exists():
            raise ValueError(
                f"El remito {point}-{number} ya fue utilizado. "
                "Cargue otro numero."
            )

    @staticmethod
    def _driver_snapshot_document(driver: Driver | None) -> str | None:
        if driver is None:
            return None
        return driver.cuit or driver.document or None

    @staticmethod
    def _validate_header(client: Client, delivery_address: ClientAddress) -> None:
        if client is None:
            raise ValueError("Debe seleccionar un cliente.")
        if delivery_address is None:
            raise ValueError("Debe seleccionar un domicilio.")
        if delivery_address.client_id != client.id:
            raise ValueError("El domicilio seleccionado no pertenece al cliente.")
        if not delivery_address.active:
            raise ValueError("El domicilio seleccionado esta inactivo.")

    @staticmethod
    def _normalize_items(items: list[dict] | None, client: Client) -> list[dict]:
        """Prepara los renglones y les resuelve el precio de la lista del cliente.

        El precio se congela aqui y queda fijo al emitir: el F150 lo lee del
        renglon y nunca del maestro. Si el renglon trae un precio explicito,
        ese gana, que es como el operador corrige una negociacion.
        """
        if not items:
            raise ValueError("El remito debe contener al menos un producto.")
        normalized = []
        for row in items:
            product = row.get("product")
            if not isinstance(product, Product):
                raise ValueError("Cada renglon debe tener un producto valido.")
            try:
                quantity = Decimal(str(row.get("quantity")))
            except (InvalidOperation, TypeError, ValueError):
                raise ValueError("La cantidad del remito debe ser numerica.") from None
            if quantity <= 0:
                raise ValueError("La cantidad del remito debe ser mayor que cero.")
            description = str(row.get("printed_description") or product.name).strip()
            if not description:
                raise ValueError("Cada renglon debe tener una descripcion para imprimir.")
            if row.get("unit_price") is None:
                unit_price = price_for_client_list(product, client)
            else:
                try:
                    unit_price = as_money(Decimal(str(row.get("unit_price"))))
                except (InvalidOperation, TypeError, ValueError):
                    raise ValueError(
                        "El precio unitario del renglon debe ser numerico."
                    ) from None
            if unit_price < 0:
                raise ValueError("El precio unitario del renglon no puede ser negativo.")
            normalized.append(
                {
                    "product": product,
                    "product_name": product.name,
                    "printed_description": description,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "unit": str(row.get("unit") or product.unit),
                    "lot": row.get("lot"),
                    "production_date": row.get("production_date"),
                    "observations": row.get("observations"),
                }
            )
        return normalized

    def create_manual(
        self,
        *,
        client: Client,
        delivery_address: ClientAddress,
        items: list[dict],
        remittance_date: date | None = None,
        carrier: Carrier | None = None,
        truck: Truck | None = None,
        trailer_domain: str | None = None,
        driver: Driver | None = None,
        physical_point_of_sale: str | None = None,
        physical_number: str | None = None,
        document_reference: str | None = None,
        observations: str | None = None,
        source_order: LoadOrder | None = None,
        series: RemittanceSeries | None = None,
    ) -> Remittance:
        self._validate_header(client, delivery_address)
        normalized_items = self._normalize_items(items, client)
        point = self._normalize_physical_number(physical_point_of_sale, size=4)
        number = self._normalize_physical_number(physical_number, size=8)
        if bool(point) != bool(number):
            raise ValueError("Punto de venta y numero fisico deben cargarse juntos.")
        self._ensure_physical_unique(point, number)
        trailer_snapshot = self._normalize_trailer_domain(trailer_domain)
        if trailer_snapshot is None and truck is not None:
            trailer_snapshot = self._normalize_trailer_domain(truck.trailer_domain)

        with database_proxy.atomic():
            remittance = Remittance.create(
                remittance_number=self._next_internal_number(),
                physical_point_of_sale=point,
                physical_number=number,
                date=remittance_date or date.today(),
                status=Remittance.STATUS_DRAFT,
                client=client,
                delivery_address=delivery_address,
                source_order=source_order,
                series=series or RemittanceSeriesService.default(),
                carrier=carrier,
                truck=truck,
                driver=driver,
                client_name=client.name,
                client_cuit=client.cuit,
                client_iva_condition=client.iva_condition,
                delivery_address_text=delivery_address.address,
                delivery_city=delivery_address.city,
                delivery_province=delivery_address.province,
                document_reference=document_reference,
                carrier_name=carrier.name if carrier else None,
                carrier_cuit=carrier.cuit if carrier else None,
                truck_domain=truck.domain if truck else None,
                trailer_domain=trailer_snapshot,
                driver_name=driver.name if driver else None,
                driver_document=self._driver_snapshot_document(driver),
                observations=observations,
                created_by=self.current_user,
                updated_by=self.current_user,
            )
            self._replace_items(remittance, normalized_items)
            self.audit_service.record(
                user=self.current_user,
                module="Remitos",
                action="crear",
                record_ref=f"Remittance:{remittance.id}",
                new_value=self._snapshot(remittance),
            )
        return remittance

    def create_from_order(
        self,
        *,
        order: LoadOrder,
        destination: LoadOrderDestination,
        physical_point_of_sale: str | None = None,
        physical_number: str | None = None,
        remittance_date: date | None = None,
        document_reference: str | None = None,
    ) -> Remittance:
        order = LoadOrder.get_by_id(order.id)
        destination = LoadOrderDestination.get_by_id(destination.id)
        if destination.order_id != order.id:
            raise ValueError("El destino seleccionado no pertenece a la Orden de carga.")

        products = list(destination.products)
        if not products:
            raise ValueError("El destino seleccionado no tiene productos para remitir.")
        items = [
            {
                "product": line.product,
                "quantity": line.quantity,
                # El precio de la orden ya esta congelado por operacion: se
                # copia tal cual en vez de recalcularlo desde el maestro.
                "unit_price": line.precio_neto_unitario,
                "unit": line.unit,
                "printed_description": line.product.name,
                "lot": line.lote,
                "production_date": line.fecha_elaboracion,
                "observations": line.observations,
            }
            for line in products
        ]
        return self.create_manual(
            client=destination.client,
            delivery_address=destination.delivery_address,
            items=items,
            remittance_date=remittance_date,
            carrier=order.carrier,
            truck=order.truck,
            trailer_domain=order.trailer_domain,
            driver=order.driver,
            physical_point_of_sale=physical_point_of_sale,
            physical_number=physical_number,
            document_reference=document_reference or f"OC {order.order_number}",
            observations=None,
            source_order=order,
        )

    @staticmethod
    def _decimal_version(value) -> str | None:
        if value is None:
            return None
        return format(Decimal(str(value)).normalize(), "f")

    @staticmethod
    def edit_version(remittance: Remittance) -> tuple:
        """Huella determinista del estado editable de un remito.

        Se usa para detectar ediciones concurrentes sin agregar una columna de
        version: incluye cabecera, snapshots y renglones. Dos remitos con los
        mismos datos producen la misma huella; cualquier cambio relevante la
        cambia.
        """
        items = tuple(
            sorted(
                (
                    item.product_id,
                    RemittanceService._decimal_version(item.quantity),
                    RemittanceService._decimal_version(item.unit_price),
                    item.unit,
                    item.printed_description,
                    item.lot,
                    item.production_date.isoformat() if item.production_date else None,
                    item.observations,
                )
                for item in remittance.items
            )
        )
        return (
            remittance.status,
            remittance.client_id,
            remittance.delivery_address_id,
            remittance.carrier_id,
            remittance.truck_id,
            remittance.driver_id,
            remittance.source_order_id,
            remittance.series_id,
            remittance.date.isoformat() if remittance.date else None,
            remittance.physical_point_of_sale,
            remittance.physical_number,
            remittance.document_reference,
            remittance.observations,
            remittance.trailer_domain,
            remittance.client_name,
            remittance.client_cuit,
            remittance.client_iva_condition,
            remittance.delivery_address_text,
            remittance.delivery_city,
            remittance.delivery_province,
            remittance.carrier_name,
            remittance.carrier_cuit,
            remittance.truck_domain,
            remittance.driver_name,
            remittance.driver_document,
            items,
        )

    def update_draft(
        self,
        remittance: Remittance,
        *,
        expected_version: tuple | None = None,
        **changes,
    ) -> Remittance:
        if expected_version is None:
            expected_version = self.edit_version(remittance)
        with database_proxy.atomic():
            current = self.lock_remittance(remittance.id)
            self._assert_update_allowed(current, expected_version)
            old_snapshot = self._snapshot(current)
            items = changes.pop("items", None)
            # El cliente se resuelve antes que los renglones porque el precio de
            # cada uno sale de la lista de precios de ese cliente.
            client = changes.pop("client", current.client)
            delivery_address = changes.pop(
                "delivery_address", current.delivery_address
            )
            self._validate_header(client, delivery_address)
            normalized_items = (
                self._normalize_items(items, client) if items is not None else None
            )

            if "physical_point_of_sale" in changes or "physical_number" in changes:
                point = self._normalize_physical_number(
                    changes.pop(
                        "physical_point_of_sale", current.physical_point_of_sale
                    ),
                    size=4,
                )
                number = self._normalize_physical_number(
                    changes.pop("physical_number", current.physical_number),
                    size=8,
                )
                if bool(point) != bool(number):
                    raise ValueError(
                        "Punto de venta y numero fisico deben cargarse juntos."
                    )
                self._ensure_physical_unique(point, number, exclude_id=current.id)
                current.physical_point_of_sale = point
                current.physical_number = number

            current.client = client
            current.delivery_address = delivery_address
            current.client_name = client.name
            current.client_cuit = client.cuit
            current.client_iva_condition = client.iva_condition
            current.delivery_address_text = delivery_address.address
            current.delivery_city = delivery_address.city
            current.delivery_province = delivery_address.province

            if "series" in changes:
                current.series = changes["series"]

            for field in ("date", "document_reference", "observations"):
                if field in changes:
                    setattr(current, field, changes[field])
            for relation in ("carrier", "truck", "driver"):
                if relation not in changes:
                    continue
                value = changes[relation]
                setattr(current, relation, value)
                if relation == "carrier":
                    current.carrier_name = value.name if value else None
                    current.carrier_cuit = value.cuit if value else None
                elif relation == "truck":
                    current.truck_domain = value.domain if value else None
                    current.trailer_domain = (
                        self._normalize_trailer_domain(value.trailer_domain)
                        if value
                        else None
                    )
                elif relation == "driver":
                    current.driver_name = value.name if value else None
                    current.driver_document = self._driver_snapshot_document(value)

            if "trailer_domain" in changes:
                # El override manual del acoplado gana sobre el del camion. Un
                # vacio explicito no borra: conserva el del camion o el actual.
                override = self._normalize_trailer_domain(changes["trailer_domain"])
                if override is not None:
                    current.trailer_domain = override

            current.updated_by = self.current_user
            current.save()
            if normalized_items is not None:
                self._replace_items(current, normalized_items)
            self.audit_service.record(
                user=self.current_user,
                module="Remitos",
                action="modificar",
                record_ref=f"Remittance:{current.id}",
                old_value=old_snapshot,
                new_value=self._snapshot(current),
            )
        return current

    @classmethod
    def _assert_update_allowed(
        cls, remittance: Remittance, expected_version: tuple
    ) -> None:
        if remittance.status != Remittance.STATUS_DRAFT:
            raise RemittanceEditConflict(remittance.status)
        if cls.edit_version(remittance) != expected_version:
            raise RemittanceEditConflict(remittance.status)

    @staticmethod
    def _issue_identity(remittance: Remittance) -> str:
        if remittance.physical_point_of_sale and remittance.physical_number:
            return f"{remittance.physical_point_of_sale}-{remittance.physical_number}"
        return remittance.remittance_number

    @staticmethod
    def _refresh_issue_snapshots(remittance: Remittance) -> None:
        """Actualiza en memoria los snapshots que el F150 usa al emitir.

        Solo corre sobre borradores. Un dato corregido en el maestro tiene que
        poder usarse al reintentar la emision; los remitos ya emitidos nunca
        pasan por aca. Los precios de los renglones no se tocan: se congelan
        aparte con la regla de #683.
        """
        client = remittance.client
        if client is not None:
            remittance.client_name = client.name
            remittance.client_cuit = client.cuit
            remittance.client_iva_condition = client.iva_condition
        address = remittance.delivery_address
        if address is not None:
            remittance.delivery_address_text = address.address
            remittance.delivery_city = address.city
            remittance.delivery_province = address.province
        carrier = remittance.carrier
        if carrier is not None:
            remittance.carrier_name = carrier.name
            remittance.carrier_cuit = carrier.cuit
        truck = remittance.truck
        if truck is not None:
            remittance.truck_domain = truck.domain
            if remittance.trailer_domain is None:
                remittance.trailer_domain = RemittanceService._normalize_trailer_domain(
                    truck.trailer_domain
                )
        driver = remittance.driver
        if driver is not None:
            remittance.driver_name = driver.name
            remittance.driver_document = RemittanceService._driver_snapshot_document(driver)

    @staticmethod
    def lock_remittance(remittance_id: int) -> Remittance:
        """Bloquea la fila del remito hasta que termine esta transaccion.

        MySQL/MariaDB soportan ``SELECT ... FOR UPDATE``. El segundo puesto que
        intenta emitir o editar el mismo borrador queda esperando; cuando el
        primero confirma o revierte, relee el estado real en vez de trabajar
        sobre una copia vieja. SQLite (demo) no soporta ``FOR UPDATE``: se usa la
        lectura normal y la serializacion de escritura propia del motor.
        """
        query = Remittance.select().where(Remittance.id == remittance_id)
        if isinstance(database_proxy.obj, MySQLDatabase):
            query = query.for_update()
        return query.get()

    def issue(
        self,
        remittance: Remittance,
        *,
        expected_version: tuple | None = None,
    ) -> Remittance:
        remittance = Remittance.get_by_id(remittance.id)
        if remittance.status != Remittance.STATUS_DRAFT:
            raise RemittanceAlreadyIssued(
                self._issue_identity(remittance), remittance.status
            )
        # Guardar NO es emitir. El preflight del F150 corre dentro de la misma
        # transaccion que la emision: si falta un dato, se revierte tambien el
        # precio congelado y nunca se reserva un numero del talonario.
        with database_proxy.atomic():
            # El lock se toma antes de cualquier lectura o escritura de negocio.
            # El segundo puesto espera aca; al liberarse, revalida el estado real
            # y no reserva numeracion sobre un borrador que ya fue emitido.
            remittance = self.lock_remittance(remittance.id)
            if remittance.status != Remittance.STATUS_DRAFT:
                raise RemittanceAlreadyIssued(
                    self._issue_identity(remittance), remittance.status
                )
            if (
                expected_version is not None
                and self.edit_version(remittance) != expected_version
            ):
                raise RemittanceChangedElsewhere()
            old_snapshot = self._snapshot(remittance)
            self._refresh_issue_snapshots(remittance)
            self._freeze_item_prices(remittance)
            issues = F150BatchService.validation_issues(
                remittance, require_issued=False
            )
            if issues:
                raise RemittanceIssueBlocked(
                    self._issue_identity(remittance), issues
                )
            if not remittance.physical_point_of_sale or not remittance.physical_number:
                series = remittance.series or RemittanceSeriesService.default()
                if series is None:
                    raise ValueError(
                        "Debe cargar el numero de remito "
                        "(punto de venta y numero) antes de emitir."
                    )
                point, number = RemittanceSeriesService(self.current_user).allocate(series)
                remittance.series = series
                remittance.physical_point_of_sale = point
                remittance.physical_number = number
            else:
                self._ensure_physical_unique(
                    remittance.physical_point_of_sale,
                    remittance.physical_number,
                    exclude_id=remittance.id,
                )
            remittance.status = Remittance.STATUS_ISSUED
            remittance.issued_by = self.current_user
            remittance.updated_by = self.current_user
            remittance.save()
            self.audit_service.record(
                user=self.current_user,
                module="Remitos",
                action="emitir",
                record_ref=f"Remittance:{remittance.id}",
                old_value=old_snapshot,
                new_value=self._snapshot(remittance),
            )
        return remittance

    def annul(
        self,
        remittance: Remittance,
        *,
        reason: str,
        authorized_by: User | None = None,
    ) -> Remittance:
        if not reason or not reason.strip():
            raise ValueError("Debe indicar el motivo de anulacion.")
        session_user = AuthService._find_user_case_insensitive(self.current_user)
        if session_user is None or not session_user.active:
            raise PermissionError("El usuario de la sesión no existe o está inactivo.")
        authorized_username: str | None = None
        if not can_annul_remittances(session_user):
            if authorized_by is None or getattr(authorized_by, "id", None) is None:
                raise PermissionError(ANNUL_PERMISSION_MESSAGE)
            authorized_admin = User.get_or_none(User.id == authorized_by.id)
            if not PermissionService.is_administrator(authorized_admin):
                raise PermissionError(ANNUL_PERMISSION_MESSAGE)
            authorized_username = authorized_admin.username
        with database_proxy.atomic():
            remittance = self.lock_remittance(remittance.id)
            if remittance.status == Remittance.STATUS_ANNULLED:
                return remittance
            old_snapshot = self._snapshot(remittance)
            remittance.status = Remittance.STATUS_ANNULLED
            remittance.annulled_by = self.current_user
            remittance.annulment_reason = reason.strip()
            remittance.updated_by = self.current_user
            remittance.save()
            new_snapshot = self._snapshot(remittance)
            if authorized_username is not None:
                new_snapshot["authorized_by"] = authorized_username
            self.audit_service.record(
                user=self.current_user,
                module="Remitos",
                action="anular",
                record_ref=f"Remittance:{remittance.id}",
                old_value=old_snapshot,
                new_value=new_snapshot,
                observation=reason.strip(),
            )
        return remittance

    @staticmethod
    def _replace_items(remittance: Remittance, items: list[dict]) -> None:
        RemittanceItem.delete().where(RemittanceItem.remittance == remittance).execute()
        for row in items:
            RemittanceItem.create(remittance=remittance, **row)

    @staticmethod
    def _freeze_item_prices(remittance: Remittance) -> None:
        """Congela el precio de cada renglon al momento de emitir.

        Los renglones cargados antes de que existiera la columna llegan sin
        precio: se resuelve aca con la lista del cliente, que es el precio
        vigente en el momento de emitir. A partir de aca el remito ya no se
        edita, asi que el valor queda fijo, que es lo que necesita el F150.
        """
        for row in remittance.items:
            if row.unit_price is None:
                row.unit_price = price_for_client_list(row.product, remittance.client)
            row.save(only=[RemittanceItem.unit_price])

    @staticmethod
    def _snapshot(remittance: Remittance) -> dict:
        return {
            "id": remittance.id,
            "number": remittance.remittance_number,
            "physical": (
                f"{remittance.physical_point_of_sale}-{remittance.physical_number}"
                if remittance.physical_point_of_sale and remittance.physical_number
                else None
            ),
            "date": str(remittance.date),
            "status": remittance.status,
            "series_id": remittance.series_id,
            "client": remittance.client_name,
            "address": remittance.delivery_address_text,
            "truck_domain": remittance.truck_domain,
            "trailer_domain": remittance.trailer_domain,
            "source_order_id": remittance.source_order_id,
            "annulled_by": remittance.annulled_by,
            "annulment_reason": remittance.annulment_reason,
            "items": [
                {
                    "product": item.product_name,
                    "description": item.printed_description,
                    "quantity": str(item.quantity),
                    "unit": item.unit,
                }
                for item in remittance.items
            ],
        }
