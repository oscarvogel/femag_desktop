from datetime import date, timedelta

import pytest
from pytest import approx

from app.models.accounting import ClientAccountMovement
from app.models.payments import ClientPayment, ClientPaymentDetail, PaymentMethod
from app.services.account_date_rules import MAX_FUTURE_DAYS
from app.services.client_payment_service import ClientPaymentError, ClientPaymentService


def _make_client():
    from app.models.masters import Client

    return Client.create(name="Cliente Pago", cuit="30999999990", iva_condition="RI")


def test_register_payment_creates_payment_and_credit_movement(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    payment = service.register_payment(client=client, amount=1234.5, method=ClientPayment.METHOD_CASH)

    assert payment.receipt_number == "REC-00000001"
    assert payment.amount == approx(1234.5)
    assert payment.client == client
    assert payment.created_by == "admin"

    movements = list(ClientAccountMovement.select())
    assert len(movements) == 1
    m = movements[0]
    assert m.movement_type == ClientAccountMovement.TYPE_PAYMENT
    assert m.client == client
    assert m.total_amount == approx(-1234.5)
    assert m.amount == approx(-1234.5)
    assert m.net_amount == approx(-1234.5)
    assert m.vat_amount == 0
    assert m.discount_amount == 0
    assert m.is_reversal is False
    assert m.payment == payment
    assert m.load_order is None
    assert "REC-00000001" in m.description
    detail = ClientPaymentDetail.get(ClientPaymentDetail.payment == payment)
    assert detail.amount == approx(1234.5)
    assert detail.payment_method.code == ClientPayment.METHOD_CASH


def test_compound_payment_creates_one_receipt_one_ledger_movement_and_details(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    payment = service.register_compound_payment(
        client=client,
        payment_date=date(2026, 9, 3),
        details=[
            {"method": "efectivo", "amount": 500000},
            {"method": "transferencia", "amount": 1200000, "reference": "TRX-12345"},
            {"method": "cheque", "amount": 800000, "reference": "CH-84752"},
            {"method": "retenciones_percepciones", "amount": 120000, "reference": "IIBB 09/2026"},
            {"method": "holistor", "amount": 300000, "reference": "HOL-1234"},
        ],
    )

    assert payment.amount == approx(2920000)
    assert payment.method == "multiple"
    assert payment.reference is None
    details = list(
        ClientPaymentDetail.select()
        .where(ClientPaymentDetail.payment == payment)
        .order_by(ClientPaymentDetail.sequence)
    )
    assert len(details) == 5
    assert [row.payment_method.code for row in details] == [
        "efectivo",
        "transferencia",
        "cheque",
        "retenciones_percepciones",
        "holistor",
    ]
    assert sum(row.amount for row in details) == approx(2920000)

    movements = list(ClientAccountMovement.select())
    assert len(movements) == 1
    assert movements[0].total_amount == approx(-2920000)
    assert "5 medios" in movements[0].description


def test_default_payment_methods_include_retenciones_and_holistor(db):
    ClientPaymentService.ensure_default_payment_methods()
    methods = {row.code: row.name for row in PaymentMethod.select()}
    assert methods["retenciones_percepciones"] == "Retenciones / Percepciones"
    assert methods["holistor"] == "Holistor"


def test_receipt_number_is_correlative(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    first = service.register_payment(client=client, amount=100)
    second = service.register_payment(client=client, amount=200)
    third = service.register_payment(client=client, amount=50)

    assert first.receipt_number == "REC-00000001"
    assert second.receipt_number == "REC-00000002"
    assert third.receipt_number == "REC-00000003"


def test_register_payment_rejects_zero_amount(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    with pytest.raises(ClientPaymentError):
        service.register_payment(client=client, amount=0)


def test_register_payment_rejects_negative_amount(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    with pytest.raises(ClientPaymentError):
        service.register_payment(client=client, amount=-10)


def test_register_payment_rejects_unknown_method(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    with pytest.raises(ClientPaymentError):
        service.register_payment(client=client, amount=10, method="cripto")


def test_register_payment_requires_client(db):
    service = ClientPaymentService(current_user="admin")

    with pytest.raises(ClientPaymentError):
        service.register_payment(client=None, amount=10)


def test_payment_uses_explicit_date(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    payment = service.register_payment(
        client=client,
        amount=10,
        payment_date=date(2026, 7, 1),
        method="transferencia",
        reference="TRF-001",
    )

    assert payment.payment_date == date(2026, 7, 1)
    assert payment.method == "transferencia"
    assert payment.reference == "TRF-001"


def test_payment_accepts_other_method(db):
    client = _make_client()

    payment = ClientPaymentService(current_user="admin").register_payment(
        client=client,
        amount=75,
        method=ClientPayment.METHOD_OTHER,
        reference="Compensación manual",
    )

    assert payment.method == ClientPayment.METHOD_OTHER



def test_payment_preserves_cents_in_receipt_detail_and_ledger(db):
    from app.models.accounting import ClientAccountMovement
    from app.models.payments import ClientPaymentDetail

    client = _make_client()
    payment = ClientPaymentService(current_user="tesoreria").register_payment(
        client=client,
        amount=898220.62,
        method=ClientPayment.METHOD_RETENTION,
        reference="GANANCIAS MISIONES",
    )

    detail = ClientPaymentDetail.get(ClientPaymentDetail.payment == payment)
    movement = ClientAccountMovement.get(
        ClientAccountMovement.payment == payment,
        ClientAccountMovement.movement_type == ClientAccountMovement.TYPE_PAYMENT,
    )

    assert payment.amount == approx(898220.62)
    assert detail.amount == approx(898220.62)
    assert movement.total_amount == approx(-898220.62)


def test_register_payment_rejects_far_future_date(db):
    """Una fecha imposible no puede quedar guardada como un recibo (#1000)."""
    client = _make_client()
    service = ClientPaymentService(current_user="admin")
    future = date.today() + timedelta(days=MAX_FUTURE_DAYS + 1)

    with pytest.raises(ClientPaymentError):
        service.register_payment(client=client, amount=100, payment_date=future)

    assert ClientPayment.select().count() == 0
    assert ClientAccountMovement.select().count() == 0


def test_register_payment_rejects_tomorrow(db):
    """Un recibo es dinero ya recibido: mañana todavia no se puede registrar."""
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    with pytest.raises(ClientPaymentError) as excinfo:
        service.register_payment(
            client=client, amount=100, payment_date=date.today() + timedelta(days=1)
        )

    assert "no puede ser posterior al" in str(excinfo.value)
    assert ClientPayment.select().count() == 0
    assert ClientAccountMovement.select().count() == 0


def test_register_payment_rejects_wrong_year_date(db):
    """El caso real: el REC-00000514 quedo con 25/11/2028 (#1000)."""
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    with pytest.raises(ClientPaymentError) as excinfo:
        service.register_payment(
            client=client,
            amount=21120000,
            payment_date=date(2028, 11, 25),
            method=ClientPayment.METHOD_OTHER,
            reference="CERTALDO PAGO FC 2246 C/COM",
        )

    assert "no puede ser posterior al" in str(excinfo.value)
    assert ClientPayment.select().count() == 0
    assert ClientAccountMovement.select().count() == 0


def test_register_payment_accepts_today(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")
    today = date.today()

    payment = service.register_payment(client=client, amount=100, payment_date=today)

    assert payment.payment_date == today
    movement = ClientAccountMovement.get(
        ClientAccountMovement.payment == payment,
        ClientAccountMovement.movement_type == ClientAccountMovement.TYPE_PAYMENT,
    )
    assert movement.movement_date == today


def test_register_payment_keeps_past_date(db):
    client = _make_client()
    service = ClientPaymentService(current_user="admin")

    payment = service.register_payment(
        client=client, amount=10, payment_date=date(2026, 7, 1)
    )

    assert payment.payment_date == date(2026, 7, 1)
