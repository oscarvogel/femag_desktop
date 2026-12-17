from pathlib import Path
from conftest import _crear_usuario, _valid_order_payload, _master_data

import pytest


def _complete_order_payload(data):
    data["product"].peso_unitario_kg = 2.5
    data["product"].save()
    payload = _valid_order_payload(data)
    payload["pallets"] = [
        {
            "sequence": 1,
            "pallet_type": data["pallet"],
            "allocations": [
                {
                    "client": data["client"],
                    "delivery_address": data["address"],
                    "product": data["product"],
                    "quantity": 100,
                }
            ],
        }
    ]
    return payload


def test_issue_blocks_incomplete_composition_before_status_change(db, tmp_path):
    from app.models.accounting import ClientAccountMovement
    from app.models.load_orders import LoadOrder
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    order = LoadOrderService(current_user="admin").create_order(**_valid_order_payload(data))

    with pytest.raises(ValueError, match="No se puede emitir.*faltan asignar"):
        LoadOrderOperationService(current_user="admin", prints_dir=tmp_path).issue(order)

    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_PENDING
    assert ClientAccountMovement.select().count() == 0


def test_issue_accepts_complete_composition(db, tmp_path):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    order = LoadOrderService(current_user="admin").create_order(**_complete_order_payload(data))

    issued = LoadOrderOperationService(current_user="admin", prints_dir=tmp_path).issue(order)

    assert issued.status == LoadOrder.STATUS_ISSUED



def test_operational_flow_emits_prints_again_and_annuls_order(db, tmp_path):
    from app.models.audit import AuditLog
    from app.models.load_orders import LoadOrder
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService

    _crear_usuario("admin")
    data = _master_data()
    order = LoadOrderService(current_user="admin").create_order(**_complete_order_payload(data))
    operations = LoadOrderOperationService(current_user="admin", prints_dir=tmp_path)

    issued = operations.issue(order)
    first_print = operations.print_order(issued)
    second_print = operations.print_order(issued)
    annulled = operations.annul(issued, reason="Prueba operativa")

    assert issued.status == LoadOrder.STATUS_ISSUED
    assert Path(first_print).exists()
    assert Path(second_print).exists()
    assert first_print == second_print
    assert Path(second_print).name == "orden_carga_1.pdf"
    assert annulled.status == LoadOrder.STATUS_ANNULLED
    assert AuditLog.select().where(AuditLog.action == "imprimir").count() == 2


def test_operational_flow_prints_pending_order_for_review(db, tmp_path):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    order = LoadOrderService(current_user="admin").create_order(**_valid_order_payload(data))

    path = LoadOrderOperationService(current_user="admin", prints_dir=tmp_path).print_order(order)

    assert Path(path).exists()
    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_PENDING


def test_operational_flow_rejects_reissuing_but_prints_annulled_order(db, tmp_path):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService

    _crear_usuario("admin")
    data = _master_data()
    order = LoadOrderService(current_user="admin").create_order(**_valid_order_payload(data))
    operations = LoadOrderOperationService(current_user="admin", prints_dir=tmp_path)
    annulled = operations.annul(order, reason="Prueba operativa")

    with pytest.raises(ValueError, match="anulada"):
        operations.issue(annulled)
    pdf_path = operations.print_order(annulled)
    assert Path(pdf_path).exists()
    assert Path(pdf_path).name == "orden_carga_1.pdf"
    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_ANNULLED


def test_operational_flow_requires_permission_to_annul(db, tmp_path):
    from app.models.load_orders import LoadOrder
    from app.services.load_order_operation_service import LoadOrderOperationService
    from app.services.load_order_service import LoadOrderService

    _crear_usuario("secretaria", "Secretaría")
    data = _master_data()
    order = LoadOrderService(current_user="secretaria").create_order(**_valid_order_payload(data))

    with pytest.raises(PermissionError, match="permiso"):
        LoadOrderOperationService(current_user="secretaria", prints_dir=tmp_path).annul(order, reason="Prueba sin permiso")

    assert LoadOrder.get_by_id(order.id).status == LoadOrder.STATUS_PENDING
