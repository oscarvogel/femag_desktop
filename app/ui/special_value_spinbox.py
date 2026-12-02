"""Spinbox numérico con texto especial para el valor mínimo.

Un ``QSpinBox`` con ``specialValueText`` muestra el texto especial (por ejemplo
``Contado``) cuando el valor es el mínimo. Con ese texto el campo no se puede
editar: la entrada del operador es rechazada y no hay forma de volver al estado
inicial, porque al borrar el contenido queda el sufijo y el valor no vuelve a 0.

Este control hace lo que el operador espera de un campo numérico:

* al enfocar (tab) o clickear, el contenido queda **seleccionado**, así que
  escribir el número lo reemplaza sin seleccionar a mano;
* al **borrar** el contenido, vuelve al valor mínimo y vuelve a mostrar el texto
  especial (``Contado`` / ``Sin limite``).

Es un control de presentación: no decide valores ni reglas de negocio.
"""

from __future__ import annotations

from PyQt5.QtCore import QEvent, QTimer
from PyQt5.QtWidgets import QSpinBox


class SpecialValueSpinBox(QSpinBox):
    """Spinbox editable cuyo valor mínimo se muestra como texto especial."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        line_edit = self.lineEdit()
        if line_edit is not None:
            line_edit.installEventFilter(self)
            line_edit.textChanged.connect(self._restore_special_value)

    # --- seleccionar todo al enfocar o clickear ---------------------------
    def focusInEvent(self, event) -> None:  # noqa: N802 - API Qt
        super().focusInEvent(event)
        self._select_all()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - API Qt
        if watched is self.lineEdit() and event.type() == QEvent.MouseButtonPress:
            # El click lo recibe el line edit del spinbox, no el spinbox: sin
            # esto el texto queda con el cursor donde se hizo click y la
            # escritura se agrega al valor existente.
            QTimer.singleShot(0, self._select_all)
        return super().eventFilter(watched, event)

    def _select_all(self) -> None:
        line_edit = self.lineEdit()
        if line_edit is not None and line_edit.text():
            line_edit.selectAll()

    # --- borrar el contenido vuelve al valor especial ---------------------
    def _restore_special_value(self, text: str) -> None:
        if text.strip() not in ("", self.suffix().strip()):
            return
        if self.value() != self.minimum():
            self.setValue(self.minimum())
            return
        # El valor ya era el mínimo pero el texto quedo vacio (o solo con el
        # sufijo): se re-renderiza el texto especial.
        self.setSpecialValueText(self.specialValueText())
