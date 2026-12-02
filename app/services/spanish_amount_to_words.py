"""Importe en letras, como lo imprime el legacy en los pagarés (#1004).

El legacy escribe el importe del pagaré en mayúsculas y **sin tildes**:
``UN MILLON QUINIENTOS MIL CON CERO CENTAVOS.`` Por eso este módulo no
acentúa nada: no es una decisión estética, es el formato que la planta ya
tiene impreso y firmado en la planta.

Reglas del español que se respetan:

- ``UNO`` se apocopa a ``UN`` delante de ``MIL`` y ``MILLON``: 21.000 es
  "VEINTIUN MIL", no "VEINTIUNO MIL".
- ``CIEN`` va solo (100) y ``CIENTO`` cuandoalgo más lo acompaña
  (101): 100.000 es "CIEN MIL".
- Los Millones llevan "MILLONES" en plural y "UN MILLON" en singular.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENTS = Decimal("0.01")
ZERO = Decimal("0")

MENOR_30 = {
    1: "UNO",
    2: "DOS",
    3: "TRES",
    4: "CUATRO",
    5: "CINCO",
    6: "SEIS",
    7: "SIETE",
    8: "OCHO",
    9: "NUEVE",
    10: "DIEZ",
    11: "ONCE",
    12: "DOCE",
    13: "TRECE",
    14: "CATORCE",
    15: "QUINCE",
    16: "DIECISEIS",
    17: "DIECISIETE",
    18: "DIECIOCHO",
    19: "DIECINUEVE",
    20: "VEINTE",
    21: "VEINTIUNO",
    22: "VEINTIDOS",
    23: "VEINTITRES",
    24: "VEINTICUATRO",
    25: "VEINTICINCO",
    26: "VEINTISEIS",
    27: "VEINTISIETE",
    28: "VEINTIOCHO",
    29: "VEINTINUEVE",
}

DECENAS = {
    30: "TREINTA",
    40: "CUARENTA",
    50: "CINCUENTA",
    60: "SESENTA",
    70: "SETENTA",
    80: "OCHENTA",
    90: "NOVENTA",
}

CENTENAS = {
    100: "CIENTO",
    200: "DOSCIENTOS",
    300: "TRESCIENTOS",
    400: "CUATROCIENTOS",
    500: "QUINIENTOS",
    600: "SEISCIENTOS",
    700: "SETECIENTOS",
    800: "OCHOCIENTOS",
    900: "NOVECIENTOS",
}


def _apocopar(texto: str) -> str:
    """``UNO`` -> ``UN`` delante de MIL o MILLON."""
    if texto.endswith("UNO"):
        return texto[:-3] + "UN"
    return texto


def _below_100(numero: int, apocope: bool = False) -> str:
    if numero < 30:
        texto = MENOR_30[numero]
    else:
        decena = (numero // 10) * 10
        unidad = numero % 10
        texto = DECENAS[decena]
        if unidad:
            texto = f"{texto} Y {MENOR_30[unidad]}"
    return _apocopar(texto) if apocope else texto


def _below_1000(numero: int, apocope: bool = False) -> str:
    centena = numero // 100
    resto = numero % 100
    partes = []
    if centena:
        if centena == 1:
            partes.append("CIENTO" if resto else "CIEN")
        else:
            partes.append(CENTENAS[centena * 100])
    if resto:
        partes.append(_below_100(resto, apocope))
    texto = " ".join(partes)
    return _apocopar(texto) if apocope else texto


def integer_to_words(numero: int) -> str:
    """Entero en palabras, sin tildes y en mayúsculas.

    >>> integer_to_words(1500000)
    'UN MILLON QUINIENTOS MIL'
    >>> integer_to_words(100000)
    'CIEN MIL'
    >>> integer_to_words(21000)
    'VEINTIUN MIL'
    """
    return _integer_to_words(numero)


def _integer_to_words(numero: int, apocope: bool = False) -> str:
    if numero < 0:
        raise ValueError("El importe en letras no admite numeros negativos.")
    if numero == 0:
        return "CERO"
    millones, resto_millones = divmod(numero, 1_000_000)
    miles, resto = divmod(resto_millones, 1_000)
    partes = []
    if millones:
        if millones == 1:
            partes.append("UN MILLON")
        else:
            partes.append(f"{_integer_to_words(millones, apocope=True)} MILLONES")
    if miles:
        if miles == 1:
            partes.append("MIL")
        else:
            partes.append(f"{_integer_to_words(miles, apocope=True)} MIL")
    if resto:
        # El resto es la ultima palabra del grupo: si el grupo va delante de
        # MIL o MILLON, tambien se apocopa ("VEINTIUN MIL").
        partes.append(_below_1000(resto, apocope))
    return " ".join(partes)


def cents_to_words(centavos: int) -> str:
    """Centavos en palabras: ``CERO CENTAVOS``, ``UN CENTAVO``, ``VEINTIUN CENTAVOS``."""
    if centavos == 0:
        return "CERO CENTAVOS"
    if centavos == 1:
        return "UN CENTAVO"
    if centavos < 100:
        return f"{_apocopar(_below_100(centavos))} CENTAVOS"
    return f"{integer_to_words(centavos)} CENTAVOS"


def amount_to_words(amount) -> str:
    """Importe con centavos en palabras, como lo imprime el legacy.

    >>> amount_to_words(Decimal("1500000.00"))
    'UN MILLON QUINIENTOS MIL CON CERO CENTAVOS'
    >>> amount_to_words(Decimal("1234.56"))
    'MIL DOSCIENTOS TREINTA Y CUATRO CON CINCUENTA Y SEIS CENTAVOS'
    """
    try:
        valor = Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Importe invalido para convertir a letras: {amount!r}") from exc
    if not valor.is_finite():
        raise ValueError("El importe en letras no admite valores infinitos.")
    if valor < ZERO:
        raise ValueError("El importe en letras no admite importes negativos.")
    redondeado = valor.quantize(CENTS, rounding=ROUND_HALF_UP)
    entero = int(redondeado)
    centavos = int((redondeado - entero) * 100)
    return f"{integer_to_words(entero)} CON {cents_to_words(centavos)}"


def amount_plain(amount) -> str:
    """Importe como lo escribe el legacy en la cabecera: ``1500000.00``.

    El legacy **no** pone separador de miles en esa línea: el operador lo ve
    como ``Por $ 1500000.00``. El formato con puntos se usa en las tablas de
    FEMAG, no en el pagaré.
    """
    try:
        valor = Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Importe invalido: {amount!r}") from exc
    return f"{valor.quantize(CENTS, rounding=ROUND_HALF_UP):f}"
