"""Alto de fila para grillas que llevan campos incrustados.

El QSS de la aplicacion da a los campos un alto minimo de 36 px mas borde,
pero las filas de ``QTableWidget`` nacen de ~30 px. Con ``setCellWidget`` los
campos se pisan entre filas consecutivas. Este helper mide cada campo con el
estilo ya aplicado y fija el alto de fila para que entre completo, dejando
aire libre entre los campos de filas consecutivas.
"""

from __future__ import annotations

from PyQt5.QtCore import QEvent, QObject
from PyQt5.QtWidgets import QTableWidget, QWidget


#: Aire libre minimo entre los campos de filas consecutivas.
ROW_GAP = 4


def _field_height(widget: QWidget) -> int:
    height = max(widget.sizeHint().height(), widget.minimumSizeHint().height())
    return height if height > 0 else widget.height()


class _RowHeightKeeper(QObject):
    """Reajusta las filas si el estilo o la fuente llegan despues del armado."""

    def __init__(self, table: QTableWidget) -> None:
        super().__init__(table)
        self._table = table
        self._fitting = False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            not self._fitting
            and event.type() in (QEvent.Show, QEvent.StyleChange, QEvent.Polish)
        ):
            self._refit()
        return False

    def _refit(self) -> None:
        self._fitting = True
        try:
            fit_row_heights(self._table)
        finally:
            self._fitting = False


def fit_row_heights(table: QTableWidget, *, gap: int = ROW_GAP) -> None:
    """Fija el alto de cada fila segun el alto real de sus campos.

    Los ``cellWidget`` quedan en su alto natural: si la celda se estirara
    hasta el borde de la fila, el aire libre entre filas desapareceria.
    """
    if not isinstance(getattr(table, "_femag_row_height_keeper", None), _RowHeightKeeper):
        keeper = _RowHeightKeeper(table)
        table._femag_row_height_keeper = keeper
        table.installEventFilter(keeper)

    for row in range(table.rowCount()):
        tallest = 0
        for column in range(table.columnCount()):
            widget = table.cellWidget(row, column)
            if widget is None:
                continue
            height = _field_height(widget)
            if height <= 0:
                continue
            widget.setFixedHeight(height)
            tallest = max(tallest, height)
        if tallest:
            table.setRowHeight(row, tallest + gap)
