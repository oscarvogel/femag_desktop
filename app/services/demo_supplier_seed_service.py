"""Datos demo de productores para probar cuenta corriente y recibo (#1021).

El seed de demo crea clientes, chofer y productos, pero no productores. Sin
productores no se puede abrir «Emitir pagaré», no hay tickets ni pagos, y el
recibo de pago (#1019) no tiene nada que mostrar.

Este modulo crea un caso chico y repetible:

- LOPEZ OSCAR (0725/0752): cinco tickets pagados, cuatro tickets con retencion
  y un pago con retencion, calcado del caso real usado en las validaciones.
- PRODUCTOR DEMO (0202): un ticket y un pago simple.
- COOP DEMO (0101): un ticket y un pago anulado.

Tambien deja cotizaciones de dolar **demo** (fuente ``DEMO``) para las fechas
del caso, para poder probar la comparacion historica sin usar valores reales.

Es idempotente: se puede correr en cada arranque del demo y no duplica nada.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal

from peewee import SqliteDatabase

from app.models.exchange_rates import ExchangeRate
from app.models.security import User
from app.models.suppliers import (
    Supplier,
    SupplierDocument,
    SupplierLegacyCode,
    SupplierPayment,
)
from app.services.auth_service import AuthService
from app.services.permission_service import PermissionService
from app.services.supplier_ledger_service import (
    AllocationRequest,
    DiscountRequest,
    SupplierLedgerService,
)
from app.services.supplier_promissory_note_service import (
    SupplierPromissoryNoteService,
)

DEMO_USER = "demo"
DEMO_PASSWORD = "demo"
DEMO_SOURCE = "demo"
DEMO_RATE_SOURCE = "DEMO"
DEMO_PROMISSORY_NOTE_NUMBER = "0900"

LOPEZ = "LOPEZ OSCAR"
COOP = "COOP DEMO"
PRODUCTOR = "PRODUCTOR DEMO"

TICKETS_LOPEZ = (
    ("000000045048", "135800.00", date(2026, 5, 6)),
    ("000000045052", "140000.00", date(2026, 5, 6)),
    ("000000045059", "130340.00", date(2026, 5, 6)),
    ("000000045066", "138600.00", date(2026, 5, 6)),
    ("000000045072", "145460.00", date(2026, 5, 6)),
)
TICKETS_PREVIOS_LOPEZ = (
    ("000000044874", "169120.00", date(2026, 4, 24)),
    ("000000044868", "130340.00", date(2026, 4, 24)),
    ("000000044860", "108080.00", date(2026, 4, 24)),
    ("000000044752", "127540.00", date(2026, 4, 24)),
)
RETENCION_LOPEZ = (
    ("000000044874", "169120.00"),
    ("000000044868", "130340.00"),
    ("000000044860", "108080.00"),
    ("000000044752", "92460.00"),
)


def seed_demo_suppliers(*, current_user: str = DEMO_USER) -> dict[str, int]:
    """Crea el caso demo de productores y devuelve un resumen de cantidades.

    Solo corre sobre SQLite: el seed nunca debe escribir en la MySQL de la
    planta.
    """
    database = getattr(Supplier._meta.database, "obj", Supplier._meta.database)
    if not isinstance(database, SqliteDatabase):
        raise RuntimeError(
            "El seed demo de productores solo corre sobre una base SQLite."
        )
    user = _ensure_demo_user()
    suppliers = _ensure_suppliers()
    documents = _ensure_documents(suppliers)
    _ensure_exchange_rates(current_user)
    _ensure_lopez_payment(suppliers[LOPEZ], documents, current_user)
    _ensure_simple_payment(suppliers[PRODUCTOR], documents, current_user)
    _ensure_annulled_payment(suppliers[COOP], documents, current_user, user)
    _ensure_promissory_note(suppliers[COOP], current_user)
    return {
        "suppliers": Supplier.select().where(
            Supplier.name.in_((LOPEZ, COOP, PRODUCTOR))
        ).count(),
        "suppliers_codes": SupplierLegacyCode.select().where(
            SupplierLegacyCode.source_instance == DEMO_SOURCE
        ).count(),
        "documents": SupplierDocument.select().where(
            SupplierDocument.source_instance == DEMO_SOURCE
        ).count(),
        "promissory_notes": SupplierDocument.select()
        .where(
            (SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE)
            & (
                SupplierDocument.source_code
                == DEMO_PROMISSORY_NOTE_NUMBER
            )
        )
        .count(),
        "payments": SupplierPayment.select()
        .where(
            SupplierPayment.supplier.in_(
                [supplier.id for supplier in suppliers.values()]
            )
        )
        .count(),
        "exchange_rates": ExchangeRate.select()
        .where(ExchangeRate.source == DEMO_RATE_SOURCE)
        .count(),
    }


def _ensure_demo_user() -> User:
    user = User.get_or_none(User.username == DEMO_USER)
    if user is not None:
        return user
    PermissionService().seed_defaults()
    return AuthService().create_user(DEMO_USER, DEMO_PASSWORD, "Administrador")


def _ensure_suppliers() -> dict[str, Supplier]:
    return {
        LOPEZ: _supplier(
            LOPEZ,
            codes=("0725", "0752"),
            locality="GARUHAPE",
            tax_id=None,
        ),
        COOP: _supplier(
            COOP,
            codes=("0101",),
            locality="PUERTO RICO",
            tax_id="30-11111111-1",
        ),
        PRODUCTOR: _supplier(
            PRODUCTOR,
            codes=("0202",),
            locality="POSADAS",
            tax_id=None,
        ),
    }


def _supplier(
    name: str,
    *,
    codes: tuple[str, ...],
    locality: str,
    tax_id: str | None,
) -> Supplier:
    supplier = Supplier.get_or_none(Supplier.name == name)
    if supplier is None:
        supplier = Supplier.create(
            name=name,
            normalized_name=name.upper(),
            locality=locality,
            tax_id=tax_id,
        )
    else:
        changed = False
        for field, value in (("locality", locality), ("tax_id", tax_id)):
            if getattr(supplier, field) != value:
                setattr(supplier, field, value)
                changed = True
        if changed:
            supplier.save()
    for code in codes:
        SupplierLegacyCode.get_or_create(
            source_key=f"{DEMO_SOURCE}:proveedo:{code}",
            defaults={
                "supplier": supplier,
                "source_instance": DEMO_SOURCE,
                "code": code,
                "name": name,
                "locality": locality,
            },
        )
    return supplier


def _ensure_documents(suppliers: dict[str, Supplier]) -> dict[str, SupplierDocument]:
    documents: dict[str, SupplierDocument] = {}
    for code, amount, issued in TICKETS_LOPEZ + TICKETS_PREVIOS_LOPEZ:
        documents[code] = _ticket(suppliers[LOPEZ], code, amount, issued)
    documents["000000046000"] = _ticket(
        suppliers[COOP], "000000046000", "100000.00", date(2026, 5, 6)
    )
    documents["000000046001"] = _ticket(
        suppliers[PRODUCTOR], "000000046001", "50000.00", date(2026, 5, 6)
    )
    return documents


def _ticket(
    supplier: Supplier, code: str, amount: str, issued: date
) -> SupplierDocument:
    document = SupplierDocument.get_or_none(
        SupplierDocument.source_key == f"{DEMO_SOURCE}:raw_material_ticket:{code}"
    )
    if document is not None:
        return document
    return SupplierDocument.create(
        supplier=supplier,
        kind=SupplierDocument.KIND_TICKET,
        source_key=f"{DEMO_SOURCE}:raw_material_ticket:{code}",
        source_instance=DEMO_SOURCE,
        source_code=code,
        issued_at=issued,
        amount=Decimal(amount),
        balance=Decimal(amount),
        currency="ARS",
        description="Ticket demo",
        source_hash="demo",
    )


def _existing_payment(key: str) -> SupplierPayment | None:
    return SupplierPayment.get_or_none(SupplierPayment.idempotency_key == key)


def _ensure_lopez_payment(
    supplier: Supplier,
    documents: dict[str, SupplierDocument],
    current_user: str,
) -> SupplierPayment:
    existing = _existing_payment("demo:supplier_payment:0725")
    if existing is not None:
        return existing
    ledger = SupplierLedgerService(current_user)
    return ledger.register_payment(
        supplier=supplier,
        amount=Decimal("690200.00"),
        method=SupplierPayment.METHOD_CASH,
        allocations=[
            AllocationRequest(documents[code], Decimal(amount))
            for code, amount, _issued in TICKETS_LOPEZ
        ],
        payment_date=date(2026, 5, 7),
        reference="Movimiento de caja 39638 del legacy (demo)",
        observations="Caso demo: pago con retencion para probar el recibo.",
        idempotency_key="demo:supplier_payment:0725",
        discounts=[
            DiscountRequest(
                documents[code], Decimal(amount), "Descuento aplicado (demo)"
            )
            for code, amount in RETENCION_LOPEZ
        ],
    )


def _ensure_simple_payment(
    supplier: Supplier,
    documents: dict[str, SupplierDocument],
    current_user: str,
) -> SupplierPayment:
    existing = _existing_payment("demo:supplier_payment:0202")
    if existing is not None:
        return existing
    ledger = SupplierLedgerService(current_user)
    return ledger.register_payment(
        supplier=supplier,
        amount=Decimal("50000.00"),
        method=SupplierPayment.METHOD_TRANSFER,
        allocations=[
            AllocationRequest(documents["000000046001"], Decimal("50000.00"))
        ],
        payment_date=date(2026, 5, 7),
        reference="TRF DEMO 0001",
        observations="Pago demo sin retencion.",
        idempotency_key="demo:supplier_payment:0202",
    )


def _ensure_annulled_payment(
    supplier: Supplier,
    documents: dict[str, SupplierDocument],
    current_user: str,
    user: User,
) -> SupplierPayment:
    ledger = SupplierLedgerService(current_user)
    existing = _existing_payment("demo:supplier_payment:0101")
    if existing is not None:
        if existing.is_active:
            ledger.annul_payment(
                existing,
                authorized_by=user,
                reason="Pago demo anulado para probar el recibo",
            )
        return existing
    payment = ledger.register_payment(
        supplier=supplier,
        amount=Decimal("40000.00"),
        method=SupplierPayment.METHOD_CHECK,
        allocations=[
            AllocationRequest(documents["000000046000"], Decimal("40000.00"))
        ],
        payment_date=date(2026, 5, 7),
        reference="Cheque demo 0001",
        observations="Pago demo anulado para probar el recibo ANULADO.",
        idempotency_key="demo:supplier_payment:0101",
    )
    ledger.annul_payment(
        payment,
        authorized_by=user,
        reason="Pago demo anulado para probar el recibo",
    )
    return payment


def _ensure_promissory_note(
    supplier: Supplier, current_user: str
) -> SupplierDocument:
    """Un pagaré nativo para poder probar la reimpresión y la anulación."""
    existing = SupplierDocument.get_or_none(
        (SupplierDocument.kind == SupplierDocument.KIND_PROMISSORY_NOTE)
        & (SupplierDocument.source_code == DEMO_PROMISSORY_NOTE_NUMBER)
    )
    if existing is not None:
        return existing
    return SupplierPromissoryNoteService(current_user).issue(
        supplier=supplier,
        issued_at=date(2026, 5, 7),
        amount=Decimal("80000.00"),
        concept="ANTICIPO DEMO",
        number=DEMO_PROMISSORY_NOTE_NUMBER,
    )


def _ensure_exchange_rates(current_user: str) -> None:
    rates = (
        (date(2026, 4, 24), "blue", "990.000000", "1010.000000"),
        (date(2026, 5, 6), "blue", "1000.000000", "1020.000000"),
        (date(2026, 5, 6), "bna", "980.000000", "1000.000000"),
        (date(2026, 5, 7), "blue", "1010.000000", "1030.000000"),
        (date(2026, 5, 7), "bna", "990.000000", "1010.000000"),
        (date(2026, 12, 3), "blue", "1500.000000", "1520.000000"),
    )
    for effective_date, rate_type, buy, sell in rates:
        fingerprint = hashlib.sha256(
            f"{effective_date}|{rate_type}|{buy}|{sell}|{DEMO_RATE_SOURCE}".encode(
                "utf-8"
            )
        ).hexdigest()
        ExchangeRate.get_or_create(
            base_currency="USD",
            quote_currency="ARS",
            rate_type=rate_type,
            source=DEMO_RATE_SOURCE,
            effective_date=effective_date,
            version=1,
            defaults={
                "buy_rate": Decimal(buy),
                "sell_rate": Decimal(sell),
                "origin": ExchangeRate.ORIGIN_MANUAL,
                "fingerprint": fingerprint,
                "created_by": current_user,
            },
        )
