"""Tests del core de tesoreria (#1042): cuentas, movimientos y saldo.

El caso central es el saldo: apertura + ingresos - egresos, con corte en la
fecha de apertura. Alrededor de eso se prueba que nada se borra ni se edita:
un error se corrige con un reverso y una transferencia se anula.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal

import pytest

from app.models.treasury import CashAccount, CashMovement, CashTransfer
from app.services.treasury_service import TreasuryError, TreasuryService

APERTURA = date(2026, 1, 1)
HOY = date.today()


def _cuenta(
    name="Caja 1",
    *,
    kind=CashAccount.KIND_CASH,
    opening_balance="0.00",
    opening_date=APERTURA,
    active=True,
    currency="ARS",
):
    return CashAccount.create(
        name=name,
        kind=kind,
        currency=currency,
        opening_balance=Decimal(opening_balance),
        opening_date=opening_date,
        active=active,
    )


def _servicio(user="admin"):
    return TreasuryService(user)


def _movimiento(
    servicio,
    cuenta,
    *,
    fecha=date(2026, 1, 10),
    direccion=CashMovement.DIRECTION_IN,
    importe="100.00",
    concepto="Movimiento",
    **extra,
):
    return servicio.register_movement(
        account=cuenta,
        movement_date=fecha,
        direction=direccion,
        amount=importe,
        concept=concepto,
        **extra,
    )


# ----------------------------------------------------------------------
# Saldo
# ----------------------------------------------------------------------
def test_balance_suma_apertura_mas_ingresos_menos_egresos(db):
    cuenta = _cuenta(opening_balance="1000.00")
    servicio = _servicio()

    _movimiento(servicio, cuenta, fecha=date(2026, 1, 5), importe="250.50")
    _movimiento(
        servicio,
        cuenta,
        fecha=date(2026, 1, 6),
        direccion=CashMovement.DIRECTION_OUT,
        importe="100.25",
    )

    assert servicio.balance(cuenta, at=date(2026, 2, 1)) == Decimal("1150.25")


def test_balance_filtra_por_fecha_y_por_apertura(db):
    cuenta = _cuenta(opening_balance="100.00", opening_date=date(2026, 1, 1))
    servicio = _servicio()

    # Dato anterior a la validacion de alta (legacy): el saldo igual lo ignora.
    CashMovement.create(
        account=cuenta,
        movement_date=date(2025, 12, 31),
        direction=CashMovement.DIRECTION_IN,
        amount=Decimal("999.00"),
        currency="ARS",
        concept="Saldo legacy",
        created_by="legacy",
    )
    _movimiento(servicio, cuenta, fecha=date(2026, 1, 5), importe="100.00")
    _movimiento(servicio, cuenta, fecha=date(2026, 1, 10), importe="50.00")

    assert servicio.balance(cuenta, at=date(2026, 1, 7)) == Decimal("200.00")
    assert servicio.balance(cuenta, at=date(2026, 1, 30)) == Decimal("250.00")


def test_balance_antes_de_la_apertura_es_cero(db):
    cuenta = _cuenta(opening_balance="500.00", opening_date=date(2026, 1, 10))
    servicio = _servicio()

    assert servicio.balance(cuenta, at=date(2026, 1, 9)) == Decimal("0.00")
    assert servicio.balance(cuenta, at=date(2026, 1, 10)) == Decimal("500.00")


def test_balances_devuelve_el_saldo_por_cuenta(db):
    caja = _cuenta("Caja 1", opening_balance="100.00")
    banco = _cuenta("Banco", kind=CashAccount.KIND_BANK)
    servicio = _servicio()
    _movimiento(servicio, caja, importe="40.00")

    saldos = servicio.balances(at=date(2026, 2, 1))

    assert saldos == {caja.id: Decimal("140.00"), banco.id: Decimal("0.00")}


def test_movements_filtra_por_rango_inclusivo(db):
    cuenta = _cuenta()
    servicio = _servicio()
    _movimiento(servicio, cuenta, fecha=date(2026, 1, 5))
    _movimiento(servicio, cuenta, fecha=date(2026, 1, 10))
    _movimiento(servicio, cuenta, fecha=date(2026, 1, 15))

    movimientos = servicio.movements(
        cuenta, date_from=date(2026, 1, 6), date_to=date(2026, 1, 14)
    )

    assert [mov.movement_date for mov in movimientos] == [date(2026, 1, 10)]


# ----------------------------------------------------------------------
# Registro de movimientos
# ----------------------------------------------------------------------
def test_register_movement_guarda_y_cuantiza(db):
    cuenta = _cuenta()
    servicio = _servicio("maria")

    movimiento = _movimiento(
        servicio,
        cuenta,
        importe=Decimal("10.005"),
        concepto="  Ajuste de caja  ",
        detail="  diferencia de conteo  ",
        source=CashMovement.SOURCE_EXPENSE,
    )

    assert movimiento.amount == Decimal("10.01")
    assert movimiento.currency == "ARS"
    assert movimiento.concept == "Ajuste de caja"
    assert movimiento.detail == "diferencia de conteo"
    assert movimiento.source == CashMovement.SOURCE_EXPENSE
    assert movimiento.created_by == "maria"
    assert CashMovement.select().count() == 1


def test_register_movement_rechaza_importes_no_positivos(db):
    cuenta = _cuenta()
    servicio = _servicio()

    for importe in ("0", "0.00", "-0.01", "-100", "no es un numero"):
        with pytest.raises(TreasuryError):
            _movimiento(servicio, cuenta, importe=importe)

    assert CashMovement.select().count() == 0


def test_register_movement_rechaza_cuenta_inactiva(db):
    cuenta = _cuenta(active=False)

    with pytest.raises(TreasuryError, match="inactiva"):
        _movimiento(_servicio(), cuenta)


def test_register_movement_rechaza_direccion_invalida(db):
    cuenta = _cuenta()

    with pytest.raises(TreasuryError, match="direccion"):
        _movimiento(_servicio(), cuenta, direccion="entrada")

    assert CashMovement.select().count() == 0


def test_register_movement_rechaza_origen_invalido(db):
    cuenta = _cuenta()

    with pytest.raises(TreasuryError, match="origen"):
        _movimiento(_servicio(), cuenta, source="banco")

    assert CashMovement.select().count() == 0


def test_register_movement_rechaza_concepto_vacio(db):
    cuenta = _cuenta()

    with pytest.raises(TreasuryError, match="concepto"):
        _movimiento(_servicio(), cuenta, concepto="   ")

    assert CashMovement.select().count() == 0


def test_register_movement_rechaza_fecha_anterior_a_la_apertura(db):
    cuenta = _cuenta(opening_date=date(2026, 1, 10))
    servicio = _servicio()

    with pytest.raises(TreasuryError, match="apertura"):
        _movimiento(servicio, cuenta, fecha=date(2026, 1, 9))

    assert CashMovement.select().count() == 0

    # El mismo dia de la apertura si es valido.
    _movimiento(servicio, cuenta, fecha=date(2026, 1, 10))
    assert CashMovement.select().count() == 1


# ----------------------------------------------------------------------
# Transferencias
# ----------------------------------------------------------------------
def test_register_transfer_crea_el_par_y_mueve_los_saldos(db):
    caja = _cuenta("Caja 1", opening_balance="1000.00")
    banco = _cuenta("Banco", kind=CashAccount.KIND_BANK)
    servicio = _servicio()

    transferencia = servicio.register_transfer(
        from_account=caja,
        to_account=banco,
        amount="300.00",
        transfer_date=date(2026, 1, 10),
        concept="Deposito",
    )

    movimientos = list(
        CashMovement.select()
        .where(CashMovement.transfer == transferencia)
        .order_by(CashMovement.id)
    )
    assert len(movimientos) == 2
    egreso, ingreso = movimientos
    assert egreso.account_id == caja.id
    assert egreso.direction == CashMovement.DIRECTION_OUT
    assert ingreso.account_id == banco.id
    assert ingreso.direction == CashMovement.DIRECTION_IN
    assert egreso.amount == ingreso.amount == Decimal("300.00")
    assert egreso.movement_date == ingreso.movement_date == date(2026, 1, 10)
    assert egreso.concept == "Transferencia a Banco"
    assert ingreso.concept == "Transferencia desde Caja 1"
    assert egreso.source == CashMovement.SOURCE_TRANSFER
    assert transferencia.status == CashTransfer.STATUS_ACTIVE

    assert servicio.balance(caja, at=date(2026, 2, 1)) == Decimal("700.00")
    assert servicio.balance(banco, at=date(2026, 2, 1)) == Decimal("300.00")


def test_register_transfer_rechaza_cuentas_iguales_inactivas_e_importe_cero(db):
    caja = _cuenta("Caja 1")
    otra = _cuenta("Caja 2")
    inactiva = _cuenta("Caja 3", active=False)
    servicio = _servicio()

    with pytest.raises(TreasuryError, match="distintas"):
        servicio.register_transfer(
            from_account=caja,
            to_account=caja,
            amount="10.00",
            transfer_date=date(2026, 1, 10),
            concept="Deposito",
        )
    with pytest.raises(TreasuryError, match="inactiva"):
        servicio.register_transfer(
            from_account=caja,
            to_account=inactiva,
            amount="10.00",
            transfer_date=date(2026, 1, 10),
            concept="Deposito",
        )
    with pytest.raises(TreasuryError, match="mayor a cero"):
        servicio.register_transfer(
            from_account=caja,
            to_account=otra,
            amount="0",
            transfer_date=date(2026, 1, 10),
            concept="Deposito",
        )

    assert CashTransfer.select().count() == 0
    assert CashMovement.select().count() == 0


def test_register_transfer_rechaza_fecha_anterior_a_la_apertura_mas_tardia(db):
    caja = _cuenta("Caja 1", opening_date=date(2026, 1, 1))
    banco = _cuenta(
        "Banco", kind=CashAccount.KIND_BANK, opening_date=date(2026, 1, 10)
    )
    servicio = _servicio()

    with pytest.raises(TreasuryError, match="apertura"):
        servicio.register_transfer(
            from_account=caja,
            to_account=banco,
            amount="10.00",
            transfer_date=date(2026, 1, 5),
            concept="Deposito",
        )

    assert CashTransfer.select().count() == 0
    assert CashMovement.select().count() == 0

    # Justo en el corte (la apertura mas tardia) si es valido.
    servicio.register_transfer(
        from_account=caja,
        to_account=banco,
        amount="10.00",
        transfer_date=date(2026, 1, 10),
        concept="Deposito",
    )
    assert CashTransfer.select().count() == 1


# ----------------------------------------------------------------------
# Reversos y anulaciones
# ----------------------------------------------------------------------
def test_reverse_movement_devuelve_el_saldo_y_no_borra_el_original(db, monkeypatch):
    from app.services import treasury_service

    hoy_anulacion = date(2026, 3, 1)
    monkeypatch.setattr(treasury_service, "local_today", lambda: hoy_anulacion)
    cuenta = _cuenta(opening_balance="100.00")
    servicio = _servicio()
    original = _movimiento(
        servicio,
        cuenta,
        direccion=CashMovement.DIRECTION_OUT,
        importe="40.00",
        concepto="Pago de servicio",
    )
    assert servicio.balance(cuenta, at=date(2026, 2, 1)) == Decimal("60.00")

    reverso = servicio.reverse_movement(original, reason="Se cargo dos veces")

    assert reverso.direction == CashMovement.DIRECTION_IN
    assert reverso.amount == Decimal("40.00")
    assert reverso.source == CashMovement.SOURCE_REVERSAL
    assert reverso.reversal_of_id == original.id
    assert reverso.detail == "Se cargo dos veces"
    assert reverso.account_id == cuenta.id
    assert reverso.currency == "ARS"
    assert reverso.source_ref == f"CashMovement:{original.id}:reverse"
    assert reverso.transfer_id is None
    assert reverso.created_by == "admin"
    assert reverso.movement_date == hoy_anulacion
    # El original conserva su fecha: el reverso no lo reescribe.
    assert CashMovement.get_by_id(original.id).movement_date == date(2026, 1, 10)

    # El dia ya cerrado no se mueve; el saldo actual vuelve al de antes.
    assert servicio.balance(cuenta, at=date(2026, 1, 10)) == Decimal("60.00")
    assert servicio.balance(cuenta, at=hoy_anulacion) == Decimal("100.00")

    # Repetir la correccion no duplica el reverso.
    repetido = servicio.reverse_movement(original, reason="Se cargo dos veces")
    assert repetido.id == reverso.id
    assert CashMovement.select().count() == 2


def test_reverse_movement_con_fecha_futura_respeta_la_fecha_del_original(
    db, monkeypatch
):
    from app.services import treasury_service

    monkeypatch.setattr(treasury_service, "local_today", lambda: date(2026, 1, 15))
    cuenta = _cuenta(opening_balance="100.00")
    servicio = _servicio()
    original = _movimiento(
        servicio,
        cuenta,
        fecha=date(2026, 2, 1),
        direccion=CashMovement.DIRECTION_OUT,
        importe="40.00",
    )

    reverso = servicio.reverse_movement(original, reason="Cargado por adelantado")

    # No puede haber un reverso antes del hecho que revierte.
    assert reverso.movement_date == date(2026, 2, 1)


def test_reverse_movement_exige_motivo(db):
    cuenta = _cuenta()
    servicio = _servicio()
    original = _movimiento(servicio, cuenta)

    with pytest.raises(TreasuryError, match="motivo"):
        servicio.reverse_movement(original, reason="  ")


def test_annul_transfer_revierte_los_dos_movimientos_y_marca_la_anulacion(
    db, monkeypatch
):
    from app.services import treasury_service

    hoy_anulacion = date(2026, 3, 1)
    monkeypatch.setattr(treasury_service, "local_today", lambda: hoy_anulacion)
    caja = _cuenta("Caja 1", opening_balance="1000.00")
    banco = _cuenta("Banco", kind=CashAccount.KIND_BANK)
    servicio = _servicio("admin")
    transferencia = servicio.register_transfer(
        from_account=caja,
        to_account=banco,
        amount="250.00",
        transfer_date=date(2026, 1, 10),
        concept="Deposito",
    )

    servicio.annul_transfer(transferencia, reason="Carga duplicada")

    # El dia de la transferencia conserva su efecto; el saldo actual vuelve.
    assert servicio.balance(caja, at=date(2026, 1, 10)) == Decimal("750.00")
    assert servicio.balance(banco, at=date(2026, 1, 10)) == Decimal("250.00")
    assert servicio.balance(caja, at=hoy_anulacion) == Decimal("1000.00")
    assert servicio.balance(banco, at=hoy_anulacion) == Decimal("0.00")

    anulada = CashTransfer.get_by_id(transferencia.id)
    assert anulada.status == CashTransfer.STATUS_ANNULLED
    assert anulada.annulled_by == "admin"
    assert anulada.annulment_reason == "Carga duplicada"
    assert anulada.annulled_at is not None

    # Los originales siguen en el libro y se agrego un reverso por cada uno,
    # fechado el dia de la anulacion.
    movimientos = list(
        CashMovement.select()
        .where(CashMovement.transfer == transferencia)
        .order_by(CashMovement.id)
    )
    assert len(movimientos) == 4
    assert CashMovement.select().where(
        CashMovement.source == CashMovement.SOURCE_TRANSFER
    ).count() == 2
    reversos = list(
        CashMovement.select()
        .where(CashMovement.source == CashMovement.SOURCE_REVERSAL)
        .order_by(CashMovement.id)
    )
    assert [reverso.movement_date for reverso in reversos] == [
        hoy_anulacion,
        hoy_anulacion,
    ]

    with pytest.raises(TreasuryError, match="ya esta anulada"):
        servicio.annul_transfer(transferencia, reason="Otra vez")


def test_annul_transfer_exige_motivo(db):
    caja = _cuenta("Caja 1")
    banco = _cuenta("Banco", kind=CashAccount.KIND_BANK)
    servicio = _servicio()
    transferencia = servicio.register_transfer(
        from_account=caja,
        to_account=banco,
        amount="10.00",
        transfer_date=date(2026, 1, 10),
        concept="Deposito",
    )

    with pytest.raises(TreasuryError, match="motivo"):
        servicio.annul_transfer(transferencia, reason="")


# ----------------------------------------------------------------------
# Cuentas por defecto
# ----------------------------------------------------------------------
def test_seed_default_accounts_crea_tres_y_es_idempotente(db):
    servicio = _servicio()

    cuentas = servicio.seed_default_accounts()

    assert [cuenta.name for cuenta in cuentas] == [
        "Caja 1",
        "Caja 2",
        "Otros/Cheques",
    ]
    assert all(cuenta.kind == CashAccount.KIND_CASH for cuenta in cuentas)
    assert all(cuenta.active for cuenta in cuentas)
    assert all(cuenta.opening_balance == Decimal("0.00") for cuenta in cuentas)
    assert all(cuenta.opening_date == HOY for cuenta in cuentas)
    assert CashAccount.select().count() == 3

    otra_vez = servicio.seed_default_accounts()

    assert [cuenta.id for cuenta in otra_vez] == [cuenta.id for cuenta in cuentas]
    assert CashAccount.select().count() == 3


# ----------------------------------------------------------------------
# Idempotencia por source_ref
# ----------------------------------------------------------------------
def test_source_ref_repetido_devuelve_el_movimiento_existente(db):
    cuenta = _cuenta()
    servicio = _servicio()
    datos = dict(
        account=cuenta,
        movement_date=date(2026, 1, 10),
        direction=CashMovement.DIRECTION_OUT,
        amount="120.00",
        concept="Pago a proveedor",
        source=CashMovement.SOURCE_PAYMENT,
        source_ref="pago:0001",
    )

    primero = servicio.register_movement(**datos)
    segundo = servicio.register_movement(**datos)

    assert primero.id == segundo.id
    assert CashMovement.select().count() == 1


def test_source_ref_repetido_con_otros_datos_falla(db):
    cuenta = _cuenta()
    servicio = _servicio()
    _movimiento(
        servicio,
        cuenta,
        importe="120.00",
        source_ref="pago:0001",
        source=CashMovement.SOURCE_PAYMENT,
    )

    with pytest.raises(TreasuryError, match="source_ref"):
        _movimiento(
            servicio,
            cuenta,
            importe="999.00",
            source_ref="pago:0001",
            source=CashMovement.SOURCE_PAYMENT,
        )

    assert CashMovement.select().count() == 1


# ----------------------------------------------------------------------
# Listado de transferencias y permisos (#1042)
# ----------------------------------------------------------------------
def test_list_transfers_ordena_descendente_y_filtra(db):
    caja = _cuenta("Caja 1", opening_balance="1000.00")
    banco = _cuenta("Banco", kind=CashAccount.KIND_BANK)
    servicio = _servicio()
    for dia, importe in ((5, "10.00"), (10, "20.00"), (10, "30.00")):
        servicio.register_transfer(
            from_account=caja,
            to_account=banco,
            amount=importe,
            transfer_date=date(2026, 1, dia),
            concept="Depósito",
        )
    anulada = servicio.register_transfer(
        from_account=caja,
        to_account=banco,
        amount="40.00",
        transfer_date=date(2026, 1, 15),
        concept="Depósito",
    )
    servicio.annul_transfer(anulada, reason="Carga duplicada")

    todas = servicio.list_transfers()

    assert [transfer.transfer_date for transfer in todas] == [
        date(2026, 1, 15),
        date(2026, 1, 10),
        date(2026, 1, 10),
        date(2026, 1, 5),
    ]
    assert todas[0].id > todas[1].id

    del_dia = servicio.list_transfers(
        date_from=date(2026, 1, 10), date_to=date(2026, 1, 10)
    )
    assert len(del_dia) == 2
    assert all(transfer.transfer_date == date(2026, 1, 10) for transfer in del_dia)

    activas = servicio.list_transfers(include_annulled=False)
    assert len(activas) == 3
    assert all(transfer.status == CashTransfer.STATUS_ACTIVE for transfer in activas)


def test_can_annul_treasury_por_perfil(db):
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService
    from app.services.treasury_service import can_annul_treasury

    PermissionService().seed_defaults()
    auth = AuthService()
    admin = auth.create_user("admin_anular_tesoreria", "clave", "Administrador")
    secretaria = auth.create_user("secretaria_anular_tesoreria", "clave", "Secretaría")
    gerencia = auth.create_user("gerencia_anular_tesoreria", "clave", "Gerencia")

    assert can_annul_treasury(admin)
    assert not can_annul_treasury(secretaria)
    assert not can_annul_treasury(gerencia)
    assert not can_annul_treasury(None)
