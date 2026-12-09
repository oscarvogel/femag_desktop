"""#1055: segundo precio opcional en una línea de la orden de carga.

Caso real: 14 pallets del mismo artículo, 7 a precio viejo y 7 a precio nuevo.
La línea sigue siendo una sola para la logística, pero el presupuesto sale con
dos renglones del artículo: la cantidad restante al precio de la línea y N
unidades al segundo precio.
"""

import os

import pytest

from conftest import _master_data

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _line_payload(**overrides):
    payload = {
        "quantity": 14.0,
        "precio_neto_unitario": 100.0,
        "descuento_porcentaje": 0.0,
        "iva_porcentaje": 21.0,
        "cantidad_segundo_precio": 7.0,
        "segundo_precio_neto_unitario": 80.0,
    }
    payload.update(overrides)
    return payload


def _create_order(data, **line_overrides):
    from app.services.load_order_service import LoadOrderService

    product = data["product"]
    product.precio_neto_base = 100.0
    product.save()
    return LoadOrderService(current_user="admin").create_order(
        carrier=data["carrier"],
        driver=data["driver"],
        truck=data["truck"],
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [
                    {"product": product, **_line_payload(**line_overrides)}
                ],
            }
        ],
        pallets=[],
    )


def _expected_amounts(*tramos):
    from app.services.money import compute_line_amounts, money_sum

    amounts = [
        compute_line_amounts(
            quantity=cantidad,
            unit_price=precio,
            discount_percentage=0.0,
            vat_percentage=21.0,
        )
        for cantidad, precio in tramos
    ]
    return {
        "neto_subtotal": float(money_sum(a.net_subtotal for a in amounts)),
        "descuento_importe": float(money_sum(a.discount_amount for a in amounts)),
        "neto_gravado": float(money_sum(a.net_taxable for a in amounts)),
        "iva_importe": float(money_sum(a.vat_amount for a in amounts)),
        "total": float(money_sum(a.total for a in amounts)),
    }


# ------------------------------------------------------------- persistencia


def test_line_with_second_price_persists_fields_and_sums_both_tramos(db):
    from app.models.load_orders import LoadOrderProduct

    data = _master_data()
    order = _create_order(data)
    line = LoadOrderProduct.get(LoadOrderProduct.order == order)

    assert line.quantity == 14.0
    assert line.cantidad_segundo_precio == 7.0
    assert line.segundo_precio_neto_unitario == 80.0
    assert line.tiene_segundo_precio is True
    assert line.tramos_precio() == [(7.0, 100.0), (7.0, 80.0)]
    expected = _expected_amounts((7.0, 100.0), (7.0, 80.0))
    for field, value in expected.items():
        assert getattr(line, field) == value, field


def test_budget_splits_a_second_price_line_in_two_items(db):
    from app.services.budget_service import BudgetService

    data = _master_data()
    order = _create_order(data)
    line = order.products.get()

    budgets = BudgetService("admin").ensure_for_load_order(order)

    assert len(budgets) == 1
    budget = budgets[0]
    items = list(budget.items.order_by())
    assert [(item.product_id, item.quantity, item.unit_price) for item in items] == [
        (data["product"].id, 7.0, 100.0),
        (data["product"].id, 7.0, 80.0),
    ]
    assert len({item.source_order_product_id for item in items}) == 1
    assert items[0].source_order_product_id == line.id
    assert sum(item.total for item in items) == pytest.approx(budget.total_amount)
    assert budget.total_amount == pytest.approx(line.total)


def test_full_billing_split_with_second_price_is_saved_as_no_split(db):
    from app.services.budget_service import BudgetService

    data = _master_data()
    # cantidad_facturar_ahora == quantity se normaliza a None (sin reparto),
    # por lo que no compite con el segundo precio y la línea se acepta.
    order = _create_order(data, cantidad_facturar_ahora=14.0)
    line = order.products.get()

    assert line.cantidad_facturar_ahora is None
    assert line.cantidad_segundo_precio == 7.0
    assert line.segundo_precio_neto_unitario == 80.0

    budget = BudgetService("admin").ensure_for_load_order(order)[0]
    items = list(budget.items.order_by())
    assert [(item.product_id, item.quantity, item.unit_price) for item in items] == [
        (data["product"].id, 7.0, 100.0),
        (data["product"].id, 7.0, 80.0),
    ]
    assert budget.total_amount == pytest.approx(line.total)


def test_line_without_second_price_still_creates_one_item(db):
    from app.services.budget_service import BudgetService

    data = _master_data()
    order = _create_order(
        data, cantidad_segundo_precio=None, segundo_precio_neto_unitario=None
    )
    line = order.products.get()

    budget = BudgetService("admin").ensure_for_load_order(order)[0]
    items = list(budget.items.order_by())

    assert len(items) == 1
    assert items[0].quantity == 14.0
    assert items[0].unit_price == 100.0
    assert budget.total_amount == pytest.approx(line.total)


def test_fractional_second_quantity_with_discount_keeps_budget_integrity(db):
    from app.services.budget_service import BudgetService

    data = _master_data()
    data["client"].descuento_porcentaje = 10.0
    data["client"].save()
    order = _create_order(
        data,
        cantidad_segundo_precio=7.5,
        precio_neto_unitario=100.33,
        segundo_precio_neto_unitario=80.17,
        descuento_porcentaje=None,
    )
    line = order.products.get()

    budget = BudgetService("admin").ensure_for_load_order(order)[0]
    items = list(budget.items.order_by())

    assert [(item.quantity, item.unit_price) for item in items] == [
        (6.5, 100.33),
        (7.5, 80.17),
    ]
    assert sum(item.total for item in items) == pytest.approx(budget.total_amount)
    assert budget.total_amount == pytest.approx(line.total)


# ------------------------------------------------- idempotencia y regeneración


def test_ensure_is_idempotent_and_second_price_change_regenerates_same_number(db):
    from app.services.budget_service import BudgetService

    data = _master_data()
    order = _create_order(data)
    service = BudgetService("admin")

    first = service.ensure_for_load_order_client(
        order, data["client"], delivery_address=data["address"]
    )
    second = service.ensure_for_load_order_client(
        order, data["client"], delivery_address=data["address"]
    )
    assert first.id == second.id
    assert first.budget_number == second.budget_number

    # Editar la línea sin emitir: cambia el segundo precio.
    from app.services.load_order_service import LoadOrderService

    LoadOrderService(current_user="admin").update_order(
        order,
        destinations=[
            {
                "client": data["client"],
                "delivery_address": data["address"],
                "products": [
                    {
                        "product": data["product"],
                        **_line_payload(segundo_precio_neto_unitario=90.0),
                    }
                ],
            }
        ],
    )
    regenerated = service.ensure_for_load_order_client(
        order, data["client"], delivery_address=data["address"]
    )

    assert regenerated.id == first.id
    assert regenerated.budget_number == first.budget_number
    assert [item.unit_price for item in regenerated.items.order_by()] == [100.0, 90.0]
    assert service._budget_matches_order(
        regenerated, [order.products.get()], regenerated.timing
    )


# --------------------------------------------------------------- validaciones


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"segundo_precio_neto_unitario": None}, "juntos"),
        ({"cantidad_segundo_precio": None}, "juntos"),
        ({"cantidad_segundo_precio": 0.0}, "mayor a cero"),
        ({"cantidad_segundo_precio": 14.0}, "mayor a cero"),
        ({"segundo_precio_neto_unitario": 0.0}, "mayor a cero"),
        ({"segundo_precio_neto_unitario": -5.0}, "mayor a cero"),
        ({"cantidad_facturar_ahora": 7.0}, "no se puede combinar"),
    ],
)
def test_service_rejects_invalid_second_price(db, overrides, match):
    data = _master_data()
    with pytest.raises(ValueError, match=match):
        _create_order(data, **overrides)


# ------------------------------------------------------------ auditoría


def test_monetary_audit_reports_no_differences_with_second_price(db):
    from app.services.budget_service import BudgetService
    from app.services.monetary_audit import ORDER_MATCH, STATUS_OK
    from app.services.monetary_audit_readonly import MonetaryIntegrityAuditor

    data = _master_data()
    order = _create_order(data)
    budget = BudgetService("admin").ensure_for_load_order(order)[0]

    audits = MonetaryIntegrityAuditor(db).run(budget_number=budget.budget_number)

    assert len(audits) == 1
    assert audits[0].budget_integrity == STATUS_OK
    assert audits[0].order_budget == ORDER_MATCH


# ------------------------------------------------------- edición y payload


def test_persisted_payload_keeps_second_price_when_editing(db):
    from app.services.load_order_service import LoadOrderService

    data = _master_data()
    order = _create_order(data)
    service = LoadOrderService(current_user="admin")

    payload = service._persisted_destination_payload(order)
    line = payload[0]["products"][0]
    assert line["cantidad_segundo_precio"] == 7.0
    assert line["segundo_precio_neto_unitario"] == 80.0


# ------------------------------------------------------------------- UI


def _ui_dialog(**kwargs):
    from PyQt5.QtWidgets import QApplication, QComboBox, QDoubleSpinBox

    from app.ui.desktop_app import LoadOrderProductDialog

    app = QApplication.instance() or QApplication([])
    dialog = LoadOrderProductDialog(**kwargs)
    app.processEvents()
    return app, dialog, QComboBox, QDoubleSpinBox


def test_product_dialog_returns_second_price_fields(db):
    from app.models.masters import Client, Product
    from app.ui.form_feedback import FormFeedback

    client = Client.create(
        name="Cliente Segundo Precio UI", cuit="30700001003", iva_condition="RI"
    )
    product = Product.create(
        name="Producto Segundo Precio UI",
        unit="kg",
    )
    app, dialog, QComboBox, QDoubleSpinBox = _ui_dialog(client=client)

    index = dialog.findChild(QComboBox, "productDialogProductInput").findData(product.id)
    dialog.findChild(QComboBox, "productDialogProductInput").setCurrentIndex(index)
    dialog.findChild(QDoubleSpinBox, "productDialogQuantityInput").setValue(14.0)
    dialog.findChild(QDoubleSpinBox, "productDialogPrecioInput").setValue(100.0)
    dialog.findChild(QDoubleSpinBox, "productDialogIvaInput").setValue(21.0)
    check = dialog.segundo_precio_check
    check.setChecked(True)
    dialog.findChild(QDoubleSpinBox, "productDialogCantidadSegundoPrecioInput").setValue(7.0)
    dialog.findChild(QDoubleSpinBox, "productDialogSegundoPrecioInput").setValue(80.0)
    app.processEvents()

    assert dialog.cantidad_despues_input.isEnabled() is False

    dialog._accept_product()

    assert dialog.product is not None
    assert dialog.product["cantidad_segundo_precio"] == 7.0
    assert dialog.product["segundo_precio_neto_unitario"] == 80.0
    expected = _expected_amounts((7.0, 100.0), (7.0, 80.0))
    assert dialog.product["total"] == pytest.approx(expected["total"])
    assert dialog.product["neto_subtotal"] == pytest.approx(expected["neto_subtotal"])
    # El diálogo sigue mostrando un mensaje pendiente de validación, no un error.
    feedback = dialog.findChild(FormFeedback, "productDialogFeedback")
    assert feedback.kind != "warning"


def test_product_dialog_rejects_invalid_second_price(db):
    from app.models.masters import Product
    from app.ui.form_feedback import FormFeedback

    product = Product.create(name="Producto Segundo Precio inválido", unit="kg")
    app, dialog, QComboBox, QDoubleSpinBox = _ui_dialog()

    index = dialog.findChild(QComboBox, "productDialogProductInput").findData(product.id)
    dialog.findChild(QComboBox, "productDialogProductInput").setCurrentIndex(index)
    dialog.findChild(QDoubleSpinBox, "productDialogQuantityInput").setValue(14.0)
    dialog.findChild(QDoubleSpinBox, "productDialogPrecioInput").setValue(100.0)
    dialog.segundo_precio_check.setChecked(True)
    dialog.cantidad_segundo_input.setValue(14.0)
    dialog.segundo_precio_input.setValue(80.0)
    app.processEvents()

    dialog._accept_product()

    assert dialog.product is None
    feedback = dialog.findChild(FormFeedback, "productDialogFeedback")
    assert "menor que la cantidad total" in feedback.message
    assert feedback.kind == "warning"


def test_product_dialog_does_not_allow_split_and_second_price_together(db):
    from app.models.masters import Product

    product = Product.create(name="Producto Segundo Precio split", unit="kg")
    app, dialog, QComboBox, QDoubleSpinBox = _ui_dialog()

    index = dialog.findChild(QComboBox, "productDialogProductInput").findData(product.id)
    dialog.findChild(QComboBox, "productDialogProductInput").setCurrentIndex(index)
    dialog.findChild(QDoubleSpinBox, "productDialogQuantityInput").setValue(14.0)
    dialog.cantidad_despues_input.setValue(7.0)
    app.processEvents()

    assert dialog.segundo_precio_check.isEnabled() is False

    # Al revés: con segundo precio activo, la cantidad a facturar después queda
    # deshabilitada en cero.
    dialog.cantidad_despues_input.setValue(0.0)
    app.processEvents()
    dialog.segundo_precio_check.setChecked(True)
    app.processEvents()
    assert dialog.cantidad_despues_input.isEnabled() is False
    assert dialog.cantidad_despues_input.value() == 0.0


def test_product_dialog_loads_second_price_when_editing(db):
    from app.models.masters import Product

    product = Product.create(name="Producto Segundo Precio edición", unit="kg")
    app, dialog, _QComboBox, _QDoubleSpinBox = _ui_dialog(
        product={
            "product_id": product.id,
            "product_label": product.name,
            "quantity": 14.0,
            "cantidad_facturar_ahora": None,
            "cantidad_segundo_precio": 7.0,
            "segundo_precio_neto_unitario": 80.0,
            "unit": "kg",
            "precio_neto_unitario": 100.0,
            "descuento_porcentaje": 0.0,
            "iva_porcentaje": 21.0,
            "total": 1524.6,
        }
    )

    assert dialog.segundo_precio_check.isChecked() is True
    assert dialog.cantidad_segundo_input.value() == 7.0
    assert dialog.segundo_precio_input.value() == 80.0
