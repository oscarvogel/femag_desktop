from datetime import date

from peewee import (
    BooleanField,
    CharField,
    DateField,
    DateTimeField,
    DecimalField,
    ForeignKeyField,
    TextField,
)

from app.models.base import BaseModel
from app.models.suppliers import Supplier, SupplierPayment


class CashAccount(BaseModel):
    """Cuenta de tesoreria: una caja fisica o una cuenta bancaria (#1042).

    El legacy asentaba la plata en ``femagfab.movcaja`` como un texto libre
    (``caja_1``, ``caja_2``, ``otros``), sin un maestro detras. Aca la cuenta es
    un registro propio, con su tipo, su moneda y su saldo de apertura, para
    poder calcular el saldo de cada una por separado.

    El saldo de apertura y su fecha fijan el corte: lo que ocurrio antes de
    ``opening_date`` no se reconstruye como movimientos, queda dentro del saldo
    inicial (igual que el saldo importado de los documentos de proveedores).
    """

    KIND_CASH = "caja"
    KIND_BANK = "banco"
    KINDS = (KIND_CASH, KIND_BANK)

    name = CharField(max_length=60, unique=True)
    kind = CharField(max_length=16, default=KIND_CASH)
    currency = CharField(max_length=8, default="ARS")
    opening_balance = DecimalField(max_digits=14, decimal_places=2, default=0)
    opening_date = DateField(default=date.today)
    active = BooleanField(default=True)
    notes = TextField(null=True)

    class Meta:
        table_name = "cash_account"
        indexes = ((("kind", "active"), False),)


class CashTransfer(BaseModel):
    """Transferencia de plata entre dos cuentas de tesoreria (#1042).

    No cambia el total de la tesoreria: sale de una cuenta y entra en otra. Por
    eso se guarda como una operacion propia, con sus dos cuentas y su importe,
    y genera **dos movimientos** (``egreso`` en el origen, ``ingreso`` en el
    destino) para que el libro de cada cuenta quede completo.

    Una transferencia no se borra ni se edita: se **anula**. La anulacion crea
    los movimientos contrarios y deja la transferencia marcada con el motivo,
    la fecha y el responsable.
    """

    STATUS_ACTIVE = "activo"
    STATUS_ANNULLED = "anulado"
    STATUSES = (STATUS_ACTIVE, STATUS_ANNULLED)

    from_account = ForeignKeyField(CashAccount, backref="transfers_out")
    to_account = ForeignKeyField(CashAccount, backref="transfers_in")
    amount = DecimalField(max_digits=14, decimal_places=2)
    currency = CharField(max_length=8, default="ARS")
    transfer_date = DateField()
    concept = CharField(max_length=120)
    detail = TextField(null=True)
    created_by = CharField(max_length=80)
    status = CharField(max_length=16, default=STATUS_ACTIVE)
    annulled_at = DateTimeField(null=True)
    annulled_by = CharField(max_length=80, null=True)
    annulment_reason = TextField(null=True)

    class Meta:
        table_name = "cash_transfer"
        indexes = ((("transfer_date",), False),)

    @property
    def is_active(self) -> bool:
        return self.status == self.STATUS_ACTIVE


class CashMovement(BaseModel):
    """Movimiento del libro de una cuenta de tesoreria (#1042).

    Es el hecho que cambia el saldo: un ingreso suma y un egreso resta. El
    movimiento no se edita ni se borra: un error se corrige con un **reverso**
    (``source=reverso``, ``reversal_of`` al original), asi queda el rastro de
    las dos operaciones.

    ``source`` dice de donde vino el hecho (pago a proveedor, gasto, ingreso,
    transferencia, reverso u otro). Las etapas siguientes del modulo enganchan
    los pagos y gastos a traves de ese campo, sin tocar el libro.

    ``source_ref`` es unico y opcional: es la clave de idempotencia para que un
    mismo hecho (por ejemplo un pago ya asentado) no genere dos movimientos si
    se reintenta la operacion.
    """

    DIRECTION_IN = "ingreso"
    DIRECTION_OUT = "egreso"
    DIRECTIONS = (DIRECTION_IN, DIRECTION_OUT)

    SOURCE_PAYMENT = "pago_proveedor"
    SOURCE_EXPENSE = "gasto"
    SOURCE_INCOME = "ingreso"
    SOURCE_TRANSFER = "transferencia"
    SOURCE_REVERSAL = "reverso"
    SOURCE_OTHER = "otro"
    SOURCES = (
        SOURCE_PAYMENT,
        SOURCE_EXPENSE,
        SOURCE_INCOME,
        SOURCE_TRANSFER,
        SOURCE_REVERSAL,
        SOURCE_OTHER,
    )

    account = ForeignKeyField(CashAccount, backref="movements")
    movement_date = DateField()
    direction = CharField(max_length=16)
    amount = DecimalField(max_digits=14, decimal_places=2)
    currency = CharField(max_length=8, default="ARS")
    concept = CharField(max_length=120)
    detail = TextField(null=True)
    source = CharField(max_length=32, default=SOURCE_OTHER)
    payment = ForeignKeyField(
        SupplierPayment, backref="cash_movements", null=True
    )
    supplier = ForeignKeyField(Supplier, backref="cash_movements", null=True)
    transfer = ForeignKeyField(CashTransfer, backref="movements", null=True)
    reversal_of = ForeignKeyField("self", backref="reversals", null=True)
    source_ref = CharField(max_length=180, unique=True, null=True)
    created_by = CharField(max_length=80)

    class Meta:
        table_name = "cash_movement"
        indexes = ((("account", "movement_date"), False),)
