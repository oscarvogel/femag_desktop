"""Señales visuales para campos de fecha que no aceptan fechas futuras (#1000)."""

from __future__ import annotations

from PyQt5.QtCore import QDate
from PyQt5.QtGui import QColor, QTextCharFormat
from PyQt5.QtWidgets import QDateEdit, QLabel

# Legibles sobre el fondo claro y sobre el oscuro.
DISABLED_DAY_COLOR = "#7b8794"
_VISIBLE_DAYS = 42


def limit_to_today(date_edit: QDateEdit, subject: str) -> QLabel:
    """Topea el campo en hoy y hace visible el tope.

    Qt no distingue los días fuera de rango cuando el tema fija el color del
    texto: quedaban iguales a los habilitados, el clic no hacía nada y el
    operador creía que el sistema estaba colgado. Devuelve el texto de ayuda
    para ubicar debajo del campo.
    """
    today = QDate.currentDate()
    date_edit.setMaximumDate(today)
    calendar = date_edit.calendarWidget()

    header = QTextCharFormat()
    header.setForeground(QColor("#17345a"))
    header.setBackground(QColor("#e6edf5"))
    calendar.setHeaderTextFormat(header)

    disabled = QTextCharFormat()
    disabled.setForeground(QColor(DISABLED_DAY_COLOR))
    disabled.setFontStrikeOut(True)

    # Hoy es el tope, así que la última página visible es la del mes actual:
    # alcanza con marcar los días que entran en su grilla.
    for offset in range(1, _VISIBLE_DAYS + 1):
        calendar.setDateTextFormat(today.addDays(offset), disabled)

    text = f"La fecha del {subject} no puede ser posterior a hoy ({today.toString('dd/MM/yyyy')})."
    date_edit.setToolTip(text)
    hint = QLabel(text)
    hint.setObjectName(f"{date_edit.objectName()}Hint")
    hint.setWordWrap(True)
    return hint
