from decimal import Decimal

from peewee import fn

from app.models.dgr import DgrLocality
from app.models.masters import (
    PRODUCT_KIND_LABELS,
    STOCK_ROLE_FINISHED,
    STOCK_ROLE_LABELS,
    Carrier,
    Driver,
    OperationalService,
    PalletType,
    Product,
    ProductCostHistory,
    Salesperson,
    TipoIVA,
    Truck,
)
from app.services.audit_service import AuditService
from app.services.client_email_service import ClientEmailService
from app.services.permission_service import PermissionService
from app.services.whatsapp_contact_service import WhatsAppContactService

#: Marca un valor que el llamador no pasa (para no pisar lo cargado). Es el
#: mismo centinela de ``client_service``: "no lo paso" es distinto de "lo
#: paso vacio" (#923).
_UNSET = object()


class MasterService:
    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()

    def _record(self, model_name: str, row, payload: dict):
        self.audit_service.record(
            user=self.current_user,
            module="Maestros",
            action="crear",
            record_ref=f"{model_name}:{row.id}",
            new_value=payload,
        )

    def create_product(
        self,
        name: str,
        unit: str,
        *,
        codigo: str | None = None,
        peso_unitario_kg: Decimal = Decimal("0.000"),
        precio_lista_1: float = 0.0,
        precio_lista_2: float = 0.0,
        precio_lista_3: float = 0.0,
        precio_lista_4: float = 0.0,
        product_kind: str = "producto",
        stock_role: str = STOCK_ROLE_FINISHED,
        tipo_iva: TipoIVA | None = None,
    ) -> Product:
        codigo = self._normalize_product_code(codigo)
        if codigo is not None:
            self._validate_unique_product_code(codigo)
        peso_unitario_kg = Decimal(str(peso_unitario_kg)).quantize(Decimal("0.001"))
        if peso_unitario_kg < 0:
            raise ValueError("El peso unitario no puede ser negativo.")
        if product_kind not in PRODUCT_KIND_LABELS:
            raise ValueError("La clasificación del artículo no es válida.")
        if stock_role not in STOCK_ROLE_LABELS:
            raise ValueError("El rol en el stock no es válido.")
        tipo_iva = tipo_iva or TipoIVA.iva_default()
        self._validate_tipo_iva(tipo_iva)
        row = Product.create(
            codigo=codigo,
            name=name,
            unit=unit,
            peso_unitario_kg=peso_unitario_kg,
            product_kind=product_kind,
            stock_role=stock_role,
            classification_source="manual",
            weight_source="manual",
            review_required=False,
            precio_neto_base=precio_lista_1,
            precio_lista_1=precio_lista_1,
            precio_lista_2=precio_lista_2,
            precio_lista_3=precio_lista_3,
            precio_lista_4=precio_lista_4,
            tipo_iva=tipo_iva,
        )
        self._record(
            "Product",
            row,
            {
                "codigo": codigo,
                "name": name,
                "unit": unit,
                "peso_unitario_kg": str(peso_unitario_kg),
                "stock_role": stock_role,
            },
        )
        return row

    def update_product(
        self,
        product: Product,
        name: str,
        unit: str,
        *,
        codigo: str | None = None,
        peso_unitario_kg=Decimal("0"),
        product_kind="producto",
        stock_role=None,
        tipo_iva: TipoIVA | None = None,
        **prices,
    ) -> Product:
        codigo = self._normalize_product_code(codigo)
        if codigo is not None:
            self._validate_unique_product_code(codigo, exclude_id=product.id)
        weight = Decimal(str(peso_unitario_kg)).quantize(Decimal("0.001"))
        if weight < 0:
            raise ValueError("El peso unitario no puede ser negativo.")
        if product_kind not in PRODUCT_KIND_LABELS:
            raise ValueError("La clasificación del artículo no es válida.")
        # Un producto que ya existe y nunca se clasifico como materia prima
        # (o de las imported del legacy) se conserva como terminado: cambiarlo
        # por la duda moveria el circuito de stock sin que nadie lo pida.
        role = stock_role or product.stock_role or STOCK_ROLE_FINISHED
        if role not in STOCK_ROLE_LABELS:
            raise ValueError("El rol en el stock no es válido.")
        tipo_iva = tipo_iva or product.tipo_iva or TipoIVA.iva_default()
        self._validate_tipo_iva(tipo_iva)
        product.codigo = codigo
        product.name, product.unit = name, unit
        product.peso_unitario_kg, product.product_kind = weight, product_kind
        product.stock_role = role
        product.tipo_iva = tipo_iva
        product.classification_source = product.weight_source = "manual"
        product.review_required = False
        for field in ("precio_lista_1", "precio_lista_2", "precio_lista_3", "precio_lista_4"):
            setattr(product, field, float(prices.get(field, 0.0)))
        product.precio_neto_base = product.precio_lista_1
        product.save()
        return product

    def set_product_active(self, product: Product, active: bool) -> Product:
        """Activate or deactivate a product without changing its history."""
        active = bool(active)
        previous = bool(product.active)
        if previous == active:
            return product

        product.active = active
        product.save(only=[Product.active])
        self.audit_service.record(
            user=self.current_user,
            module="Maestros",
            action="activar producto" if active else "desactivar producto",
            record_ref=f"Product:{product.id}",
            old_value={"active": previous},
            new_value={"active": active},
        )
        return product

    @staticmethod
    def _normalize_product_code(codigo: str | None) -> str | None:
        normalized = (codigo or "").strip()
        return normalized or None

    @staticmethod
    def _validate_unique_product_code(codigo: str, *, exclude_id: int | None = None) -> None:
        query = Product.select().where(fn.LOWER(Product.codigo) == codigo.lower())
        if exclude_id is not None:
            query = query.where(Product.id != exclude_id)
        if query.exists():
            raise ValueError(f"Ya existe un artículo con el código {codigo}.")

    @staticmethod
    def _validate_tipo_iva(tipo_iva: TipoIVA | None) -> None:
        if tipo_iva is None or not tipo_iva.activo:
            raise ValueError("Seleccione un tipo de IVA activo.")

    def create_tipo_iva(self, nombre: str, porcentaje: float, *, activo: bool = True) -> TipoIVA:
        nombre, porcentaje = self._validate_tipo_iva_values(nombre, porcentaje)
        self._validate_unique_tipo_iva_name(nombre)
        row = TipoIVA.create(nombre=nombre, porcentaje=porcentaje, activo=activo)
        self._record(
            "TipoIVA",
            row,
            {"nombre": nombre, "porcentaje": porcentaje, "activo": activo},
        )
        return row

    def update_tipo_iva(
        self,
        tipo_iva: TipoIVA,
        nombre: str,
        porcentaje: float,
        *,
        activo: bool,
    ) -> TipoIVA:
        nombre, porcentaje = self._validate_tipo_iva_values(nombre, porcentaje)
        self._validate_unique_tipo_iva_name(nombre, exclude_id=tipo_iva.id)
        old_value = {
            "nombre": tipo_iva.nombre,
            "porcentaje": tipo_iva.porcentaje,
            "activo": tipo_iva.activo,
        }
        tipo_iva.nombre = nombre
        tipo_iva.porcentaje = porcentaje
        tipo_iva.activo = activo
        tipo_iva.save()
        self.audit_service.record(
            user=self.current_user,
            module="Maestros",
            action="modificar",
            record_ref=f"TipoIVA:{tipo_iva.id}",
            old_value=old_value,
            new_value={"nombre": nombre, "porcentaje": porcentaje, "activo": activo},
        )
        return tipo_iva

    @staticmethod
    def _validate_tipo_iva_values(nombre: str, porcentaje: float) -> tuple[str, float]:
        nombre = nombre.strip()
        if not nombre:
            raise ValueError("Complete el nombre del tipo de IVA.")
        porcentaje = float(porcentaje)
        if porcentaje < 0 or porcentaje > 100:
            raise ValueError("El porcentaje de IVA debe estar entre 0 y 100.")
        return nombre, porcentaje

    @staticmethod
    def _validate_unique_tipo_iva_name(nombre: str, *, exclude_id: int | None = None) -> None:
        query = TipoIVA.select().where(fn.LOWER(TipoIVA.nombre) == nombre.lower())
        if exclude_id is not None:
            query = query.where(TipoIVA.id != exclude_id)
        if query.exists():
            raise ValueError("Ya existe un tipo de IVA con ese nombre.")

    @staticmethod
    def _normalize_salesperson_email(email: str | None) -> str | None:
        """Normaliza el email del vendedor reutilizando el criterio de los clientes."""
        normalized = (email or "").strip().lower()
        if not normalized:
            return None
        if not ClientEmailService.EMAIL_PATTERN.fullmatch(normalized):
            raise ValueError("Ingrese un email valido.")
        return normalized

    def create_salesperson(
        self,
        name: str,
        *,
        phone: str | None = None,
        whatsapp_phone: str | None = None,
        email: str | None = None,
        observations: str | None = None,
        active: bool = True,
    ) -> Salesperson:
        name = (name or "").strip()
        if not name:
            raise ValueError("Complete el nombre del vendedor.")
        if Salesperson.select().where(fn.LOWER(Salesperson.name) == name.lower()).exists():
            raise ValueError("Ya existe un vendedor con ese nombre.")
        # En el alta, ``None`` es el default normal: vendedor sin WhatsApp. Un
        # numero dudoso, en cambio, no crea al vendedor (#923).
        whatsapp = None
        if whatsapp_phone is not None:
            whatsapp = WhatsAppContactService.normalizar(whatsapp_phone) or None
        row = Salesperson.create(
            name=name,
            phone=(phone or "").strip() or None,
            whatsapp_phone=whatsapp,
            email=self._normalize_salesperson_email(email),
            observations=(observations or "").strip() or None,
            active=bool(active),
        )
        self._record(
            "Salesperson",
            row,
            {
                "name": name,
                "phone": row.phone,
                "whatsapp_phone": row.whatsapp_phone,
                "email": row.email,
                "active": row.active,
            },
        )
        return row

    def update_salesperson(
        self,
        salesperson: Salesperson,
        name: str,
        *,
        phone: str | None = None,
        whatsapp_phone: str | None | object = _UNSET,
        email: str | None = None,
        observations: str | None = None,
        active: bool = True,
    ) -> Salesperson:
        name = (name or "").strip()
        if not name:
            raise ValueError("Complete el nombre del vendedor.")
        duplicate = Salesperson.select().where(
            (fn.LOWER(Salesperson.name) == name.lower())
            & (Salesperson.id != salesperson.id)
        )
        if duplicate.exists():
            raise ValueError("Ya existe un vendedor con ese nombre.")
        # El WhatsApp se valida antes de tocar la fila: un numero dudoso (o un
        # ``None`` explicito, que es un error de quien lo llama) no deja al
        # vendedor a medio guardar (#923).
        if whatsapp_phone is not _UNSET:
            WhatsAppContactService.normalizar(whatsapp_phone)
        old_value = {
            "name": salesperson.name,
            "phone": salesperson.phone,
            "email": salesperson.email,
            "observations": salesperson.observations,
            "active": salesperson.active,
        }
        salesperson.name = name
        salesperson.phone = (phone or "").strip() or None
        salesperson.email = self._normalize_salesperson_email(email)
        salesperson.observations = (observations or "").strip() or None
        salesperson.active = bool(active)
        salesperson.save()
        self.audit_service.record(
            user=self.current_user,
            module="Maestros",
            action="modificar",
            record_ref=f"Salesperson:{salesperson.id}",
            old_value=old_value,
            new_value={
                "name": salesperson.name,
                "phone": salesperson.phone,
                "email": salesperson.email,
                "observations": salesperson.observations,
                "active": salesperson.active,
            },
        )
        # El WhatsApp se escribe y se audita con su propia accion ("actualizar
        # WhatsApp"), no escondido dentro de la edicion del maestro (#923).
        if whatsapp_phone is not _UNSET:
            WhatsAppContactService(
                self.current_user, self.audit_service
            ).set_salesperson_whatsapp_phone(salesperson, whatsapp_phone)
        return salesperson

    def create_driver(
        self,
        name: str,
        *,
        carrier: Carrier | None,
        usual_truck: Truck | None = None,
        cuit: str | None = None,
        document: str | None = None,
        phone: str | None = None,
        address: str | None = None,
        fiscal_address: str | None = None,
        locality: DgrLocality | None = None,
    ) -> Driver:
        if carrier is None:
            raise ValueError("El chofer debe estar asociado a un transportista.")
        row = Driver.create(
            name=name,
            carrier=carrier,
            usual_truck=usual_truck,
            cuit=cuit,
            document=document,
            phone=phone,
            address=address,
            fiscal_address=fiscal_address,
            locality=locality,
        )
        self._record(
            "Driver",
            row,
            {
                "name": name,
                "carrier_id": carrier.id,
                "usual_truck_id": usual_truck.id if usual_truck is not None else None,
                "locality_id": locality.id if locality is not None else None,
            },
        )
        return row

    def create_carrier(
        self,
        name: str,
        cuit: str | None = None,
        phone: str | None = None,
        address: str | None = None,
        fiscal_address: str | None = None,
        locality: DgrLocality | None = None,
    ) -> Carrier:
        row = Carrier.create(
            name=name,
            cuit=cuit,
            phone=phone,
            address=address,
            fiscal_address=fiscal_address,
            locality=locality,
        )
        self._record(
            "Carrier",
            row,
            {
                "name": name,
                "cuit": cuit,
                "locality_id": locality.id if locality is not None else None,
            },
        )
        return row

    def create_truck(
        self,
        domain: str,
        carrier: Carrier | None,
        *,
        trailer_domain: str | None = None,
    ) -> Truck:
        if carrier is None:
            raise ValueError("El camion debe estar asociado a un transportista.")
        row = Truck.create(domain=domain, trailer_domain=trailer_domain, carrier=carrier)
        self._record(
            "Truck",
            row,
            {"domain": domain, "trailer_domain": trailer_domain, "carrier_id": carrier.id},
        )
        return row

    def valid_drivers_for_carrier(self, carrier: Carrier) -> list[Driver]:
        return list(
            Driver.select()
            .where(
                Driver.carrier == carrier,
                Driver.active == True,  # noqa: E712
            )
            .order_by(Driver.name)
        )

    def valid_drivers_for_truck(self, truck: Truck) -> list[Driver]:
        return self.valid_drivers_for_carrier(truck.carrier)

    def is_driver_valid_for_carrier(self, driver: Driver, carrier: Carrier) -> bool:
        return bool(driver.active and driver.carrier_id is not None and driver.carrier_id == carrier.id)

    def is_driver_valid_for_truck(self, driver: Driver, truck: Truck) -> bool:
        return self.is_driver_valid_for_carrier(driver, truck.carrier)

    @staticmethod
    def _validate_non_negative_price(value: object, *, field_label: str) -> float:
        try:
            parsed = float(str(value).strip().replace(",", ".")) if str(value).strip() else 0.0
        except (TypeError, ValueError):
            raise ValueError(f"{field_label} debe ser un número válido.")
        if parsed < 0:
            raise ValueError(f"{field_label} no puede ser negativo.")
        return parsed

    def bulk_update_product_prices(
        self,
        updates: list[dict],
    ) -> int:
        """Persist price-list changes for many products at once.

        Each update dict must contain ``product_id`` and any of
        ``precio_lista_1``..``precio_lista_4``. Missing lists keep current value.
        Validates numeric and non-negative before saving. Returns count of
        updated products.
        """
        if not updates:
            return 0
        database = Product._meta.database
        updated = 0
        with database.atomic():
            for payload in updates:
                product_id = payload.get("product_id") or payload.get("id")
                if product_id is None:
                    raise ValueError("Cada actualización debe incluir product_id.")
                product = Product.get_by_id(int(product_id))
                for index in (1, 2, 3, 4):
                    field = f"precio_lista_{index}"
                    if field in payload:
                        value = self._validate_non_negative_price(
                            payload[field], field_label=f"Lista {index}"
                        )
                        setattr(product, field, value)
                product.precio_neto_base = float(product.precio_lista_1 or 0.0)
                product.save()
                self.audit_service.record(
                    user=self.current_user,
                    module="Maestros",
                    action="modificar",
                    record_ref=f"Product:{product.id}",
                    new_value={
                        "precio_lista_1": product.precio_lista_1,
                        "precio_lista_2": product.precio_lista_2,
                        "precio_lista_3": product.precio_lista_3,
                        "precio_lista_4": product.precio_lista_4,
                    },
                )
                updated += 1
        return updated

    def create_pallet_type(self, type: str, measure: str, weight: float) -> PalletType:
        row = PalletType.create(type=type, measure=measure, weight=weight)
        self._record("PalletType", row, {"type": type, "measure": measure, "weight": weight})
        return row

    def create_service(self, name: str) -> OperationalService:
        row = OperationalService.create(name=name)
        self._record("OperationalService", row, {"name": name})
        return row


    def update_product_cost(
        self,
        product: Product,
        new_cost,
        *,
        actor,
        reason: str | None = None,
    ) -> Product:
        """Update confidential product cost with administrator enforcement and history."""
        PermissionService().require_administrator(actor)
        if new_cost is None or str(new_cost).strip() == "":
            parsed = None
        else:
            try:
                parsed = Decimal(str(new_cost).strip().replace(",", ".")).quantize(Decimal("0.0001"))
            except Exception as exc:
                raise ValueError("El costo debe ser un número válido.") from exc
            if parsed < 0:
                raise ValueError("El costo no puede ser negativo.")

        previous = product.costo_unitario
        if previous == parsed:
            return product

        database = Product._meta.database
        with database.atomic():
            product.costo_unitario = parsed
            product.save(only=[Product.costo_unitario])
            ProductCostHistory.create(
                product=product,
                previous_cost=previous,
                new_cost=parsed,
                changed_by=actor.username,
                reason=(reason or "").strip() or None,
            )
            self.audit_service.record(
                user=actor.username,
                module="Maestros",
                action="modificar costo producto",
                record_ref=f"Product:{product.id}",
                old_value={"costo_unitario": str(previous) if previous is not None else None},
                new_value={"costo_unitario": str(parsed) if parsed is not None else None},
            )
        return product
