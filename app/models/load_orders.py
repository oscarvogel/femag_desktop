import secrets
from datetime import date
from decimal import Decimal

from peewee import (
    BooleanField,
    CharField,
    DateField,
    DateTimeField,
    DecimalField,
    FloatField,
    ForeignKeyField,
    IntegerField,
    TextField,
)

from app.models.base import BaseModel, utc_now
from app.models.masters import (
    Carrier,
    Client,
    ClientAddress,
    Driver,
    PalletType,
    Product,
    Salesperson,
    TipoIVA,
    Truck,
)

# Momento de facturación de una parte del renglón. Una orden puede repartir la
# cantidad de un renglón entre las dos partes, y cada parte se factura como un
# presupuesto independiente con su propio número y su propio vencimiento.
BILLING_TIMING_IMMEDIATE = "immediate"
BILLING_TIMING_DEFERRED = "deferred"
BILLING_TIMINGS = (BILLING_TIMING_IMMEDIATE, BILLING_TIMING_DEFERRED)


def generate_load_order_qr_token() -> str:
    """Generate an opaque token suitable for identifying a load order from a QR."""
    return secrets.token_urlsafe(24)


class LoadOrder(BaseModel):
    STATUS_PENDING = "Pendiente"
    STATUS_LEGACY_DRAFT = "Borrador"
    STATUS_ISSUED = "Emitida"
    STATUS_CLOSED = "Cerrada"
    STATUS_ANNULLED = "Anulada"
    PENDING_STATUSES = (STATUS_PENDING, STATUS_LEGACY_DRAFT)
    ACTIVE_STATUSES = (*PENDING_STATUSES, STATUS_ISSUED)
    FINAL_STATUSES = (STATUS_CLOSED, STATUS_ANNULLED)

    order_number = IntegerField(unique=True)
    date = DateField(default=date.today)
    client = ForeignKeyField(Client, backref="load_orders", null=True)
    delivery_address = ForeignKeyField(ClientAddress, backref="load_orders", null=True)
    carrier = ForeignKeyField(Carrier, backref="load_orders")
    driver = ForeignKeyField(Driver, backref="load_orders")
    truck = ForeignKeyField(Truck, backref="load_orders")
    trailer_domain = CharField(null=True)
    status = CharField(default=STATUS_PENDING)
    observations = TextField(null=True)
    qr_token = CharField(max_length=64, null=True, default=generate_load_order_qr_token)
    created_by = CharField(null=True)
    updated_by = CharField(null=True)

    @property
    def is_active(self) -> bool:
        return self.status in self.ACTIVE_STATUSES

    @property
    def is_pending(self) -> bool:
        return self.status in self.PENDING_STATUSES

    @property
    def is_unissued(self) -> bool:
        return self.status not in (self.STATUS_ISSUED, *self.FINAL_STATUSES)

    def ensure_qr_token(self) -> str:
        """Persist a token for historical orders created before QR support existed."""
        if not self.qr_token:
            self.qr_token = generate_load_order_qr_token()
            self.save(only=[LoadOrder.qr_token])
        return self.qr_token

    def qr_payload(self) -> str:
        """Versioned payload that a future webapp can resolve without exposing order data."""
        return f"FEMAG:LOAD_ORDER:{self.ensure_qr_token()}"


class LoadOrderDestination(BaseModel):
    order = ForeignKeyField(LoadOrder, backref="destinations", on_delete="CASCADE")
    client = ForeignKeyField(Client, backref="load_order_destinations")
    delivery_address = ForeignKeyField(ClientAddress, backref="load_order_destinations")
    # Snapshot del vendedor al crear la operacion (#546). Se guarda por destino
    # porque una orden puede tener clientes con vendedores distintos. Las
    # operaciones legacy quedan en NULL y el reporte cae al vendedor actual.
    salesperson = ForeignKeyField(
        Salesperson,
        backref="load_order_destinations",
        null=True,
        on_delete="SET NULL",
    )
    sequence = IntegerField(default=1)
    observations = TextField(null=True)


class LoadOrderProduct(BaseModel):
    order = ForeignKeyField(LoadOrder, backref="products", on_delete="CASCADE")
    destination = ForeignKeyField(LoadOrderDestination, backref="products", on_delete="CASCADE", null=True)
    product = ForeignKeyField(Product, backref="load_order_details")
    # Cantidad total despachada. No se toca: logística, remito, pallets y
    # liberación de costos siguen usando este valor.
    quantity = FloatField()
    # Parte de la cantidad que se factura al contado. ``None`` significa "sin
    # reparto explícito" y equivale a facturar la cantidad completa de una vez,
    # que es el comportamiento histórico de las órdenes ya emitidas.
    cantidad_facturar_ahora = FloatField(null=True)
    # Parte de la cantidad total que se factura a otro precio neto unitario.
    # ``None`` significa "un solo precio" y es el comportamiento histórico. Se
    # carga junto con ``segundo_precio_neto_unitario``: nunca uno sin el otro.
    cantidad_segundo_precio = FloatField(null=True)
    segundo_precio_neto_unitario = FloatField(null=True)
    unit = CharField()
    observations = TextField(null=True)
    precio_neto_unitario = FloatField(default=0.0)
    costo_unitario_aplicado = DecimalField(max_digits=14, decimal_places=4, null=True)
    descuento_porcentaje = FloatField(default=0.0)
    neto_subtotal = FloatField(default=0.0)
    descuento_importe = FloatField(default=0.0)
    neto_gravado = FloatField(default=0.0)
    iva_porcentaje = FloatField(default=21.0)
    iva_importe = FloatField(default=0.0)
    total = FloatField(default=0.0)
    lote = CharField(null=True)
    fecha_elaboracion = DateField(null=True)
    fecha_envasado = DateField(null=True)

    @property
    def tiene_reparto_facturacion(self) -> bool:
        """Indica si el renglón tiene un reparto explícito entre las dos partes."""
        return self.cantidad_facturar_ahora is not None

    @property
    def cantidad_facturacion_inmediata(self) -> float:
        """Cantidad de la parte facturada al contado.

        Sin reparto explícito la parte inmediata es la cantidad completa, que es
        el comportamiento histórico de la orden de carga.
        """
        if self.cantidad_facturar_ahora is None:
            return self.quantity
        return self.cantidad_facturar_ahora

    @property
    def cantidad_facturacion_diferida(self) -> float:
        """Cantidad de la parte pendiente de facturación."""
        return max(self.quantity - self.cantidad_facturacion_inmediata, 0.0)

    @property
    def tiene_segundo_precio(self) -> bool:
        """Indica si el renglón reparte la cantidad entre dos precios."""
        return (
            self.cantidad_segundo_precio is not None
            and self.segundo_precio_neto_unitario is not None
        )

    def tramos_precio(self) -> list[tuple[float, float]]:
        """Devuelve ``(cantidad, precio neto unitario)`` de cada tramo.

        Sin segundo precio hay un solo tramo con la cantidad completa, que es
        el comportamiento histórico. Con segundo precio, el tramo 1 es la
        cantidad restante al precio de la línea y el tramo 2 son las unidades
        cargadas al otro precio. La suma de las dos cantidades es ``quantity``.
        """
        if not self.tiene_segundo_precio:
            return [(self.quantity, self.precio_neto_unitario)]
        return [
            (
                self.quantity - self.cantidad_segundo_precio,
                self.precio_neto_unitario,
            ),
            (
                self.cantidad_segundo_precio,
                self.segundo_precio_neto_unitario,
            ),
        ]


class LoadOrderPallet(BaseModel):
    order = ForeignKeyField(LoadOrder, backref="pallets", on_delete="CASCADE")
    pallet_type = ForeignKeyField(PalletType, backref="load_order_details", null=True)
    sequence = IntegerField(default=1)
    measure = CharField(default="")
    weight = FloatField(default=0.0)
    quantity = IntegerField(default=1)
    observations = TextField(null=True)

    @property
    def kilos(self) -> Decimal:
        return sum((allocation.kilos for allocation in self.allocations), Decimal("0.000"))

    class Meta:
        indexes = ((('order', 'sequence'), True),)


class LoadOrderPalletAllocation(BaseModel):
    pallet = ForeignKeyField(LoadOrderPallet, backref="allocations", on_delete="CASCADE")
    destination = ForeignKeyField(LoadOrderDestination, backref="pallet_allocations", on_delete="CASCADE")
    product = ForeignKeyField(Product, backref="pallet_allocations")
    quantity = DecimalField(max_digits=14, decimal_places=3)
    peso_unitario_kg = DecimalField(max_digits=12, decimal_places=3)
    # Trazabilidad por contenido: cada producto del pallet tiene su lote y fechas.
    lote = CharField(null=True)
    fecha_elaboracion = DateField(null=True)
    fecha_envasado = DateField(null=True)

    @property
    def kilos(self) -> Decimal:
        return (self.quantity * self.peso_unitario_kg).quantize(Decimal("0.001"))

    class Meta:
        indexes = ((('pallet', 'destination', 'product'), True),)


class LoadOrderLooseAllocation(BaseModel):
    """Mercadería despachada suelta / sin pallet, modelada explícitamente.

    Mantiene la trazabilidad de cliente/destino/producto/cantidad sin recurrir
    a pallets ficticios ni a un "pallet 0".
    """

    order = ForeignKeyField(LoadOrder, backref="loose_allocations", on_delete="CASCADE")
    destination = ForeignKeyField(LoadOrderDestination, backref="loose_allocations", on_delete="CASCADE")
    product = ForeignKeyField(Product, backref="loose_allocations")
    quantity = DecimalField(max_digits=14, decimal_places=3)
    peso_unitario_kg = DecimalField(max_digits=12, decimal_places=3)
    # Trazabilidad por contenido suelto.
    lote = CharField(null=True)
    fecha_elaboracion = DateField(null=True)
    fecha_envasado = DateField(null=True)

    @property
    def kilos(self) -> Decimal:
        return (self.quantity * self.peso_unitario_kg).quantize(Decimal("0.001"))

    class Meta:
        indexes = ((("order", "destination", "product"), True),)


class LoadOrderStatusHistory(BaseModel):
    order = ForeignKeyField(LoadOrder, backref="status_history", on_delete="CASCADE")
    old_status = CharField(null=True)
    new_status = CharField()
    user = CharField(null=True)
    observation = TextField(null=True)


class LoadOrderClosure(BaseModel):
    """Auditable delivery-closure cycle for an issued load order."""

    STATUS_ACTIVE = "active"
    STATUS_REOPENED = "reopened"
    STATUSES = (STATUS_ACTIVE, STATUS_REOPENED)

    order = ForeignKeyField(LoadOrder, backref="closures", on_delete="CASCADE")
    status = CharField(default=STATUS_ACTIVE)
    active_marker = BooleanField(default=True, null=True)
    closed_at = DateTimeField(default=utc_now)
    closed_by = CharField()
    observations = TextField(null=True)
    no_payment_reason = TextField(null=True)
    reopened_at = DateTimeField(null=True)
    reopened_by = CharField(null=True)
    reopen_reason = TextField(null=True)

    @property
    def is_active(self) -> bool:
        return self.status == self.STATUS_ACTIVE and self.active_marker is True

    class Meta:
        indexes = ((("order", "active_marker"), True),)


class LoadOrderReturnLine(BaseModel):
    """Returned quantity captured at delivery closure without mutating the issued order."""

    closure = ForeignKeyField(LoadOrderClosure, backref="return_lines", on_delete="CASCADE")
    order_product = ForeignKeyField(LoadOrderProduct, backref="return_lines")
    client = ForeignKeyField(Client, backref="load_order_return_lines")
    quantity = FloatField()
    reason = TextField()
    unit_price = FloatField(default=0.0)
    credit_amount = FloatField(default=0.0)
    created_by = CharField(null=True)
    # De que parte de la facturacion sale la devolucion. Con una orden partida el
    # operador lo indica, para que el credito caiga contra el presupuesto
    # correcto: son dos deudas con vencimientos distintos.
    timing = CharField(default=BILLING_TIMING_IMMEDIATE)

    class Meta:
        # El indice incluye ``timing`` porque el mismo producto puede volver en el
        # mismo cierre, parte de lo facturado hoy y parte de lo diferido.
        indexes = ((("closure", "order_product", "timing"), True),)


class LoadOrderBudgetStatus(BaseModel):
    STATUS_PENDING = "Pendiente"
    STATUS_APPROVED = "Aprobado"
    STATUS_REJECTED = "Rechazado"
    STATUS_ANNULLED = "Anulado"
    STATUS_APPLIED = "Aplicado a cuenta corriente"

    order = ForeignKeyField(LoadOrder, backref="budget_statuses", on_delete="CASCADE")
    client = ForeignKeyField(Client, backref="budget_statuses")
    # El estado se lleva por parte para que la parte facturada al contado y la
    # diferida puedan seguir caminos distintos dentro de la misma orden.
    timing = CharField(default=BILLING_TIMING_IMMEDIATE)
    status = CharField(default=STATUS_PENDING)
