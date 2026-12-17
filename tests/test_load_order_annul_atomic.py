"""Anular una orden de carga es atómico y el permiso vive en el servicio (#1078).

Si un paso posterior a cambiar el estado falla (reverso contable o reverso
de stock), la anulación entera se revierte: la orden sigue emitida, el chofer
sigue bloqueado y no quedan movimientos, historial ni auditoría nuevos.
"""

from decimal import Decimal

import pytest

from conftest import _complete_order_for_issue, _crear_usuario, _master_data, _valid_order_payload


def _escena_emitida():
    """Orden emitida con deuda en cuenta corriente y salida de stock."""
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService

    _crear_usuario("admin")
    data = _master_data()
    producto = data["product"]
    producto.peso_unitario_kg = Decimal("25")
    producto.precio_neto_base = 1000.0
    producto.save()

    payload = _valid_order_payload(data)
    payload["products"] = [{"product": producto, "quantity": 40}]
    order = LoadOrderService(current_user="admin").create_order(**payload)
    _complete_order_for_issue(order, current_user="admin")
    issued = LoadOrderOperationService(current_user="admin").issue(order)
    return issued, producto


def _snapshot(order_id):
    """Estado observable completo de la orden, para comparar antes/después."""
    from app.models.accounting import ClientAccountMovement
    from app.models.audit import AuditLog
    from app.models.load_orders import LoadOrder, LoadOrderStatusHistory
    from app.models.masters import Driver
    from app.models.stock import StockMovement

    order = LoadOrder.get_by_id(order_id)
    return {
        "status": order.status,
        "driver_available": Driver.get_by_id(order.driver_id).available,
        "account_movements": [
            (
                movement.id,
                movement.movement_type,
                movement.is_reversal,
                str(movement.total_amount),
            )
            for movement in ClientAccountMovement.select().order_by(ClientAccountMovement.id)
        ],
        "stock_movements": [
            (
                movement.id,
                movement.movement_type,
                movement.is_reversal,
                str(movement.quantity_kg),
            )
            for movement in StockMovement.select().order_by(StockMovement.id)
        ],
        "history": [
            (entry.old_status, entry.new_status, entry.user, entry.observation)
            for entry in LoadOrderStatusHistory.select()
            .where(LoadOrderStatusHistory.order == order_id)
            .order_by(LoadOrderStatusHistory.id)
        ],
        "audit": [
            (
                entry.user,
                entry.module,
                entry.action,
                entry.record_ref,
                str(entry.old_value),
                str(entry.new_value),
                entry.observation,
            )
            for entry in AuditLog.select().order_by(AuditLog.id)
        ],
    }


def _assert_annulled_completely(order_id, producto):
    from app.models.accounting import ClientAccountMovement
    from app.models.audit import AuditLog
    from app.models.load_orders import LoadOrder
    from app.models.masters import Driver
    from app.models.stock import StockMovement
    from app.services.stock_service import StockService

    order = LoadOrder.get_by_id(order_id)
    assert order.status == LoadOrder.STATUS_ANNULLED
    assert Driver.get_by_id(order.driver_id).available is True
    assert (
        ClientAccountMovement.select()
        .where(ClientAccountMovement.is_reversal == True)  # noqa: E712
        .count()
        == 1
    )
    assert StockMovement.select().count() == 2
    assert StockService.balance_for(producto).balance_kg == Decimal("0.000")
    actions = [
        entry.action
        for entry in AuditLog.select()
        .where(AuditLog.record_ref == f"LoadOrder:{order_id}")
        .order_by(AuditLog.id)
    ]
    assert actions.count("cambiar estado") == 2  # emisión y anulación
    assert actions.count("anular") == 1


def test_annul_rolls_back_everything_when_account_reversal_fails(db, monkeypatch):
    from app.services.account_ledger_service import AccountLedgerService
    from app.services.load_order_operation_service import LoadOrderOperationService

    issued, producto = _escena_emitida()
    before = _snapshot(issued.id)
    assert before["status"] == "Emitida"
    assert before["driver_available"] is False
    assert before["account_movements"]
    assert before["stock_movements"]

    def _fail(self, order):
        raise RuntimeError("falla forzada en reverse_for_load_order")

    monkeypatch.setattr(AccountLedgerService, "reverse_for_load_order", _fail)
    with pytest.raises(RuntimeError, match="falla forzada en reverse_for_load_order"):
        LoadOrderOperationService(current_user="admin").annul(
            issued, reason="Anulación con falla contable"
        )

    assert _snapshot(issued.id) == before

    monkeypatch.undo()
    annulled = LoadOrderOperationService(current_user="admin").annul(
        issued, reason="Anulación de prueba"
    )
    assert annulled.status == "Anulada"
    _assert_annulled_completely(issued.id, producto)


def test_annul_rolls_back_everything_when_stock_reversal_fails(db, monkeypatch):
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_stock_service import LoadOrderStockService

    issued, producto = _escena_emitida()
    before = _snapshot(issued.id)
    assert before["status"] == "Emitida"
    assert before["driver_available"] is False
    assert before["account_movements"]
    assert before["stock_movements"]

    def _fail(self, order, *, reason=None):
        raise RuntimeError("falla forzada en reverse_dispatch")

    monkeypatch.setattr(LoadOrderStockService, "reverse_dispatch", _fail)
    with pytest.raises(RuntimeError, match="falla forzada en reverse_dispatch"):
        LoadOrderOperationService(current_user="admin").annul(
            issued, reason="Anulación con falla de stock"
        )

    # El reverso contable ya se había generado dentro de la transacción:
    # también tiene que haberse revertido.
    assert _snapshot(issued.id) == before

    monkeypatch.undo()
    annulled = LoadOrderOperationService(current_user="admin").annul(
        issued, reason="Anulación de prueba"
    )
    assert annulled.status == "Anulada"
    _assert_annulled_completely(issued.id, producto)


def test_annul_requires_real_permission_in_service(db):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import can_annul_load_orders

    admin = _crear_usuario("admin")
    secretaria = _crear_usuario("secretaria", "Secretaría")
    inactivo = _crear_usuario("inactivo", "Administrador", active=False)
    assert can_annul_load_orders(admin)
    assert not can_annul_load_orders(secretaria)
    assert not can_annul_load_orders(inactivo)
    assert not can_annul_load_orders(None)

    issued, producto = _escena_emitida()
    before = _snapshot(issued.id)
    for username in ("secretaria", "inactivo", "usuario_inexistente"):
        with pytest.raises(PermissionError, match="permiso"):
            LoadOrderOperationService(current_user=username).annul(
                issued, reason="Intento sin permiso"
            )
        assert _snapshot(issued.id) == before

    annulled = LoadOrderOperationService(current_user="admin").annul(
        issued, reason="Anulación con permiso"
    )
    assert annulled.status == LoadOrder.STATUS_ANNULLED
    _assert_annulled_completely(issued.id, producto)


def test_annul_order_direct_uses_case_insensitive_user_and_keeps_audit(db):
    from app.models.audit import AuditLog
    from app.models.load_orders import LoadOrder, LoadOrderStatusHistory
    from app.services.load_order_service import LoadOrderService

    _crear_usuario("admin")
    data = _master_data()
    order = LoadOrderService(current_user="admin").create_order(**_valid_order_payload(data))

    # El control busca el User sin distinguir mayúsculas y no confía en el llamador.
    with pytest.raises(PermissionError, match="permiso"):
        LoadOrderService(current_user="fantasma").annul_order(
            order, reason="Sin usuario real"
        )
    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_PENDING

    annulled = LoadOrderService(current_user="ADMIN").annul_order(
        order, reason="Transportista incorrecto"
    )

    assert annulled.status == LoadOrder.STATUS_ANNULLED
    history = list(
        LoadOrderStatusHistory.select()
        .where(LoadOrderStatusHistory.order == order.id)
        .order_by(LoadOrderStatusHistory.id)
    )
    assert history[-1].new_status == LoadOrder.STATUS_ANNULLED
    assert history[-1].observation == "Transportista incorrecto"
    actions = [
        entry.action
        for entry in AuditLog.select()
        .where(AuditLog.record_ref == f"LoadOrder:{order.id}")
        .order_by(AuditLog.id)
    ]
    assert actions.count("cambiar estado") == 1
    assert actions.count("anular") == 1


def test_change_status_rejects_annulled(db):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_service import LoadOrderService

    _crear_usuario("admin")
    data = _master_data()
    service = LoadOrderService(current_user="admin")
    order = service.create_order(**_valid_order_payload(data))
    before = _snapshot(order.id)

    with pytest.raises(ValueError, match="annul_order"):
        service.change_status(order, LoadOrder.STATUS_ANNULLED, reason="Atajo")

    assert _snapshot(order.id) == before
