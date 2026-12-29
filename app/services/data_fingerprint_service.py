"""Huella de datos por ruta para el refresco automático multi-estación (#636).

Cada ruta declara explícitamente los modelos que lee su pantalla.  Por cada
modelo se ejecuta **una** consulta agregada de solo lectura que resume el
estado de la tabla sin traer filas:

- ``COUNT(*)``: detecta altas y bajas.
- ``MAX(id)``: detecta altas.
- ``MAX(updated_at)``: detecta la edición más reciente.
- ``SUM(updated_at)``: detecta ediciones de filas cuyo ``updated_at`` quedó
  por debajo del máximo (por ejemplo, por relojes desfasados entre puestos) y
  que de otro modo no cambiarían el máximo.

La expresión de la suma depende del motor (MySQL / SQLite) y se arma con
identificadores de los modelos, nunca con datos del usuario.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from peewee import MySQLDatabase, SqliteDatabase

from app.config.database import database_proxy
from app.models.accounting import ClientAccountMovement
from app.models.budgets import Budget, BudgetItem
from app.models.client_agenda import ClientAgendaEntry
from app.models.dgr import DgrCountry, DgrLocality
from app.models.exchange_rates import ExchangeRate
from app.models.f150 import F150Batch, F150BatchRemittance
from app.models.load_orders import (
    LoadOrder,
    LoadOrderBudgetStatus,
    LoadOrderClosure,
    LoadOrderDestination,
    LoadOrderLooseAllocation,
    LoadOrderPallet,
    LoadOrderPalletAllocation,
    LoadOrderProduct,
    LoadOrderReturnLine,
    LoadOrderStatusHistory,
)
from app.models.masters import (
    Carrier,
    Client,
    ClientAddress,
    ClientEmail,
    ClientFiscalCertificate,
    Driver,
    PalletType,
    Product,
    ProductCostHistory,
    Salesperson,
    TipoIVA,
    Truck,
)
from app.models.notifications import AvisoLectura
from app.models.payments import ClientPayment
from app.models.remittances import Remittance, RemittanceItem, RemittanceSeries
from app.models.stock import StockMovement
from app.models.stock_count import StockCount, StockCountLine
from app.models.suppliers import (
    Supplier,
    SupplierAccountMovement,
    SupplierCompensation,
    SupplierDiscount,
    SupplierDocument,
    SupplierDocumentExclusion,
    SupplierLegacyCode,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.models.system import AppParameter
from app.models.treasury import CashAccount, CashMovement, CashTransfer


# Mapa explícito ruta -> modelos que la pantalla lee en su carga/refresco.
# Las rutas que no figuren acá conservan el comportamiento previo (refrescan
# en cada tick del temporizador).
ROUTE_MODELS: dict[str, tuple[type, ...]] = {
    "clients": (
        Client,
        Salesperson,
        ClientAddress,
        ClientEmail,
        ClientFiscalCertificate,
        ClientAgendaEntry,
        ClientAccountMovement,
        DgrLocality,
        AppParameter,
    ),
    "addresses": (ClientAddress, Client, DgrLocality),
    "products": (Product, TipoIVA, ProductCostHistory),
    "drivers": (Driver, Carrier, Truck, DgrLocality),
    "carriers": (Carrier, DgrLocality),
    "trucks": (Truck, Carrier),
    "salespeople": (Salesperson,),
    "vat_types": (TipoIVA,),
    "product_price_bulk": (Product,),
    "remittances": (
        Remittance,
        RemittanceItem,
        RemittanceSeries,
        LoadOrder,
        LoadOrderDestination,
        Client,
        ClientAddress,
        Carrier,
        Driver,
        Truck,
        Product,
    ),
    "f150": (
        F150Batch,
        F150BatchRemittance,
        Remittance,
        RemittanceItem,
        RemittanceSeries,
        Client,
        ClientAddress,
        Carrier,
        Driver,
        Truck,
        Product,
        DgrLocality,
        DgrCountry,
        AppParameter,
    ),
    # AuditLog no se incluye a propósito: crece con cualquier acción del sistema
    # y forzaría refrescos de más.
    "load_orders": (
        Remittance,  # El paso siguiente depende de los remitos vigentes.
        LoadOrder,
        LoadOrderDestination,
        LoadOrderProduct,
        LoadOrderPallet,
        LoadOrderPalletAllocation,
        LoadOrderLooseAllocation,
        LoadOrderStatusHistory,
        LoadOrderClosure,
        LoadOrderReturnLine,
        LoadOrderBudgetStatus,
        Budget,
        BudgetItem,
        Client,
        ClientAddress,
        Carrier,
        Driver,
        Truck,
        Product,
        PalletType,
        StockMovement,
        ClientAccountMovement,
        ClientPayment,
    ),
    "customer_ledger": (
        Client,
        ClientAccountMovement,
        LoadOrder,
        ClientPayment,
        Salesperson,
    ),
    "supplier_ledger": (
        Supplier,
        SupplierAccountMovement,
        SupplierDiscount,
        SupplierDocument,
        SupplierDocumentExclusion,
        SupplierLegacyCode,
        SupplierPayment,
        SupplierPaymentAllocation,
        SupplierCompensation,
        CashAccount,
        CashMovement,
    ),
    "suppliers": (Supplier, SupplierLegacyCode, SupplierDocument, SupplierPayment),
    "treasury": (
        CashAccount,
        CashMovement,
        CashTransfer,
        Supplier,
        SupplierPayment,
    ),
    "avisos": (
        AvisoLectura,
        LoadOrder,
        LoadOrderDestination,
        Client,
        ClientAccountMovement,
        ClientPayment,
        Product,
        Budget,
        StockMovement,
    ),
    "managerial_dashboard": (
        ClientAccountMovement,
        LoadOrder,
        LoadOrderDestination,
        LoadOrderLooseAllocation,
        LoadOrderPallet,
        LoadOrderPalletAllocation,
        LoadOrderProduct,
        Client,
        Product,
        Salesperson,
        Budget,
        BudgetItem,
        ExchangeRate,
    ),
    "product_profitability": (
        LoadOrder,
        LoadOrderProduct,
        Product,
        Client,
        LoadOrderDestination,
    ),
    "stock_count": (Product, StockCount, StockCountLine, StockMovement),
    "stock_initial_inventory": (Product, StockMovement),
}


def is_route_mapped(route: str) -> bool:
    return route in ROUTE_MODELS


def models_for_route(route: str) -> tuple[type, ...]:
    return ROUTE_MODELS.get(route, ())


def _engine_for(database) -> str:
    if isinstance(database, SqliteDatabase):
        return "sqlite"
    if isinstance(database, MySQLDatabase):
        return "mysql"
    name = database.__class__.__name__.lower()
    if "sqlite" in name:
        return "sqlite"
    if "mysql" in name or "maria" in name:
        return "mysql"
    raise RuntimeError(f"Motor de base no soportado para la huella: {type(database).__name__}")


def _quote_identifier(engine: str, identifier: str) -> str:
    if engine == "mysql":
        return "`" + identifier.replace("`", "``") + "`"
    return '"' + identifier.replace('"', '""') + '"'


def _updated_at_sum_expression(engine: str, quoted_column: str) -> str:
    if engine == "mysql":
        # SUM sobre segundos epoch; MySQL devuelve DECIMAL para no perder rango.
        return f"SUM(UNIX_TIMESTAMP({quoted_column}))"
    # SQLite: entero en milisegundos desde epoch para que la suma sea exacta y
    # determinista (julianday en float pierde precisión al sumar muchas filas).
    return (
        "SUM(CAST(ROUND((julianday("
        f"{quoted_column}) - 2440587.5) * 86400000.0) AS INTEGER))"
    )


def _normalize(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    return str(value)


def _model_fingerprint(model: type) -> tuple:
    database = database_proxy.obj
    if database is None:
        raise RuntimeError("No hay base de datos inicializada para calcular la huella.")
    engine = _engine_for(database)
    meta = model._meta
    table = _quote_identifier(engine, meta.table_name)
    id_column = _quote_identifier(engine, meta.primary_key.column_name)
    updated_column = _quote_identifier(engine, meta.fields["updated_at"].column_name)
    sum_expression = _updated_at_sum_expression(engine, updated_column)
    sql = (
        "SELECT COUNT(*), "
        f"MAX({id_column}), "
        f"MAX({updated_column}), "
        f"{sum_expression} "
        f"FROM {table}"
    )
    cursor = database.execute_sql(sql)
    try:
        row = cursor.fetchone()
    finally:
        close = getattr(cursor, "close", None)
        if callable(close):
            close()
    if row is None:
        row = (0, None, None, None)
    count, max_id, max_updated, sum_updated = row
    return (
        model.__name__,
        int(count or 0),
        None if max_id is None else int(max_id),
        _normalize(max_updated),
        _normalize(sum_updated),
    )


def route_fingerprint(route: str):
    """Devuelve una huella inmutable de la ruta, o ``None`` si no está mapeada.

    Cada modelo aporta una única consulta agregada de solo lectura.  Si la ruta
    no está en el mapa, devuelve ``None`` para que el llamador conserve el
    comportamiento anterior.
    """

    models = ROUTE_MODELS.get(route)
    if models is None:
        return None
    return tuple(_model_fingerprint(model) for model in models)


def compute_models_fingerprint(models) -> tuple:
    """Utilidad para calcular la huella de una lista explícita de modelos."""

    return tuple(_model_fingerprint(model) for model in models)
