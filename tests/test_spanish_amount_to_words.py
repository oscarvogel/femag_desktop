"""Tests del importe en letras de los pagarés (#1004).

El legacy escribe el importe en mayusculas y sin tildes. Estos casos fijan el
formato que la planta ya tiene impreso y firmado.
"""

from decimal import Decimal

import pytest

from app.services.spanish_amount_to_words import (
    amount_plain,
    amount_to_words,
    cents_to_words,
    integer_to_words,
)


@pytest.mark.parametrize(
    "importe, esperado",
    [
        ("1500000.00", "UN MILLON QUINIENTOS MIL CON CERO CENTAVOS"),
        ("1500000.01", "UN MILLON QUINIENTOS MIL CON UN CENTAVO"),
        ("0.00", "CERO CON CERO CENTAVOS"),
        ("0.21", "CERO CON VEINTIUN CENTAVOS"),
        ("1.00", "UNO CON CERO CENTAVOS"),
        ("31.45", "TREINTA Y UNO CON CUARENTA Y CINCO CENTAVOS"),
        ("1234.56", "MIL DOSCIENTOS TREINTA Y CUATRO CON CINCUENTA Y SEIS CENTAVOS"),
        ("100000.00", "CIEN MIL CON CERO CENTAVOS"),
        ("1000000.00", "UN MILLON CON CERO CENTAVOS"),
        ("2000000.00", "DOS MILLONES CON CERO CENTAVOS"),
    ],
)
def test_el_importe_en_letras(importe, esperado):
    assert amount_to_words(Decimal(importe)) == esperado


@pytest.mark.parametrize(
    "numero, esperado",
    [
        (100000, "CIEN MIL"),
        (21000, "VEINTIUN MIL"),
        (31000, "TREINTA Y UN MIL"),
        (101000, "CIENTO UN MIL"),
        (1500000, "UN MILLON QUINIENTOS MIL"),
        (1000001, "UN MILLON UNO"),
        (21000000, "VEINTIUN MILLONES"),
    ],
)
def test_el_apocope_antes_de_mil_y_millon(numero, esperado):
    assert integer_to_words(numero) == esperado


def test_los_centavos():
    assert cents_to_words(0) == "CERO CENTAVOS"
    assert cents_to_words(1) == "UN CENTAVO"
    assert cents_to_words(21) == "VEINTIUN CENTAVOS"
    assert cents_to_words(100) == "CIEN CENTAVOS"


def test_el_importe_plano_es_el_del_legacy():
    """El legacy escribe ``Por $ 1500000.00``: sin separador de miles."""
    assert amount_plain(Decimal("1500000.00")) == "1500000.00"
    assert amount_plain(Decimal("300000")) == "300000.00"


def test_un_importe_negativo_no_se_convierte():
    with pytest.raises(ValueError):
        amount_to_words(Decimal("-1"))
