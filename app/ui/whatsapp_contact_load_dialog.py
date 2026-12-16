"""Carga de telefonos y WhatsApp pendientes de clientes (#923, #1059, #1063).

Esta pantalla es una herramienta de **carga de datos**, no de envio: lista los
clientes activos segun el contacto que falta, su movimiento y su saldo, y deja
que el operador cargue o corrija telefono y WhatsApp de a uno. Por eso no
depende del flag ``FEMAG_WHATSAPP_DEDICADO``: cargar los numeros no manda
ningun mensaje.

Cada cambio se guarda recien cuando el operador lo confirma en el dialogo del
cliente (``ClientPhoneEditDialog`` o ``ClientWhatsappEditDialog``), que valida
y audita con los servicios existentes. Esta pantalla no guarda el texto crudo
del campo de edicion.

Tambien muestra la lista de precios actual de cada cliente y permite cambiarla
entre 1 y 4 con confirmacion (#1063). La persistencia se delega a
``ClientService.set_price_list``, que valida, guarda solo ese campo y audita.
"""

from __future__ import annotations

from dataclasses import replace

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.masters import Client
from app.services.client_service import ClientService
from app.services.whatsapp_contact_service import (
    FALTA_AMBOS,
    FALTA_TELEFONO,
    FALTA_TELEFONO_O_WHATSAPP,
    FALTA_WHATSAPP,
    ClientePendiente,
    WhatsAppContactService,
)
from app.services.whatsapp_phone_classifier import ESTADO_VACIO, clasificar_telefono
from app.ui.client_phone_edit_dialog import ClientPhoneEditDialog
from app.ui.client_whatsapp_edit_dialog import ClientWhatsappEditDialog
from app.ui.whatsapp_phone_edit_widgets import ESTILOS_CLASIFICACION

#: Columnas de la grilla. La ultima es la de los botones de carga.
COLUMNA_CLIENTE = 0
COLUMNA_VENDEDOR = 1
COLUMNA_TELEFONO = 2
COLUMNA_ESTADO = 3
COLUMNA_WHATSAPP = 4
COLUMNA_SALDO = 5
COLUMNA_ULTIMO_MOVIMIENTO = 6
COLUMNA_LISTA = 7
COLUMNA_ACCION = 8

#: Las columnas de datos que muestra la grilla.
COLUMNAS = (
    "Cliente",
    "Vendedor",
    "Telefono",
    "Estado",
    "WhatsApp",
    "Saldo",
    "Último movimiento",
    "Lista",
)

#: Listas de precios que se pueden asignar a un cliente.
LISTAS_DE_PRECIOS = (1, 2, 3, 4)

#: Opciones del combo "Falta", con el valor que entiende el servicio.
OPCIONES_FALTA = (
    ("WhatsApp", FALTA_WHATSAPP),
    ("Teléfono", FALTA_TELEFONO),
    ("Teléfono o WhatsApp", FALTA_TELEFONO_O_WHATSAPP),
    ("Ambos", FALTA_AMBOS),
)

#: Alto maximo del dialogo: tiene que entrar en 1366x768.
ALTO_MAXIMO = 720

#: Tamano por defecto. La pantalla del cliente es 1638x969 y la de referencia
#: 1366x768: con el minimo (980x520) la columna "Cliente" queda angosta y los
#: nombres largos se eliden. Este tamano aprovecha la pantalla del cliente y
#: todavia entra en la pantalla chica.
TAMANO_POR_DEFECTO = (1320, 680)

#: Ancho fijo de la columna de acciones y maximo de cada boton de fila (#1059).
#: Con el texto largo y ResizeToContents la columna se comia casi todo el ancho
#: y dejaba la columna Cliente en 58 px.
ANCHO_COLUMNA_ACCION = 230
ANCHO_MAXIMO_BOTON_ACCION = 108


class WhatsAppContactLoadDialog(QDialog):
    """Lista los clientes pendientes de WhatsApp y deja cargar sus numeros."""

    def __init__(self, *, current_user: str, parent=None):
        super().__init__(parent)
        self.setObjectName("whatsappContactLoadDialog")
        self.setWindowTitle("Cargar WhatsApp de clientes")
        self.current_user = current_user
        self.service = WhatsAppContactService(current_user)

        self.setMinimumSize(980, 520)
        self.setMaximumSize(1600, ALTO_MAXIMO)
        self.resize(*TAMANO_POR_DEFECTO)

        self.intro_label = QLabel(
            "Carga masiva de numeros de telefono y WhatsApp: se listan los clientes "
            "activos segun el contacto que falta, su saldo, su ultimo movimiento y "
            "su lista de precios. Cada numero queda guardado en la base apenas el "
            "operador lo confirma en el dialogo del cliente. La lista de precios "
            "se cambia desde la grilla con confirmacion."
        )
        self.intro_label.setObjectName("whatsappLoadIntro")
        self.intro_label.setWordWrap(True)

        self.only_with_movement = QCheckBox("Con movimiento")
        self.only_with_movement.setObjectName("whatsappLoadOnlyWithMovementCheck")
        self.only_with_movement.setToolTip(
            "Muestra los clientes con movimiento en cuenta corriente o con una orden "
            "que salio (emitida o cerrada). Las ordenes en borrador o anuladas no cuentan."
        )
        self.only_with_movement.setChecked(True)
        self.only_with_movement.toggled.connect(self._recargar)
        # Alias de compatibilidad con la pantalla #923: el filtro paso de
        # "solo con orden emitida" a "con movimiento".
        self.only_with_order = self.only_with_movement

        self.only_with_balance = QCheckBox("Con saldo")
        self.only_with_balance.setObjectName("whatsappLoadOnlyWithBalanceCheck")
        self.only_with_balance.setToolTip(
            "Muestra solo los clientes con saldo positivo en cuenta corriente."
        )
        self.only_with_balance.setChecked(False)
        self.only_with_balance.toggled.connect(self._recargar)

        self.falta_combo = QComboBox()
        self.falta_combo.setObjectName("whatsappLoadFaltaCombo")
        for etiqueta, valor in OPCIONES_FALTA:
            self.falta_combo.addItem(etiqueta, valor)
        self.falta_combo.setCurrentIndex(0)
        self.falta_combo.setToolTip(
            "Elige que contacto falta cargar en los clientes listados."
        )
        self.falta_combo.currentIndexChanged.connect(self._recargar)

        self.refresh_button = QPushButton("Recargar")
        self.refresh_button.setObjectName("whatsappLoadRefreshButton")
        self.refresh_button.clicked.connect(self._recargar)

        self.table = QTableWidget(0, len(COLUMNAS) + 1)
        self.table.setObjectName("whatsappLoadTable")
        self.table.setHorizontalHeaderLabels([*COLUMNAS, ""])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.verticalHeader().setVisible(False)
        encabezado = self.table.horizontalHeader()
        encabezado.setSectionResizeMode(COLUMNA_CLIENTE, QHeaderView.Stretch)
        # Los anchos van fijos: los botones de carga tienen que quedar siempre
        # visibles, sin barra horizontal.
        for columna, ancho in (
            (COLUMNA_VENDEDOR, 115),
            (COLUMNA_TELEFONO, 125),
            (COLUMNA_ESTADO, 90),
            (COLUMNA_WHATSAPP, 115),
            (COLUMNA_SALDO, 90),
            (COLUMNA_ULTIMO_MOVIMIENTO, 165),
            (COLUMNA_LISTA, 100),
        ):
            encabezado.setSectionResizeMode(columna, QHeaderView.Interactive)
            self.table.setColumnWidth(columna, ancho)
        encabezado.setSectionResizeMode(COLUMNA_ACCION, QHeaderView.Fixed)
        self.table.setColumnWidth(COLUMNA_ACCION, ANCHO_COLUMNA_ACCION)

        # La tabla va con scroll: el dialogo no crece con la cantidad de filas.
        self.scroll = QScrollArea()
        self.scroll.setObjectName("whatsappLoadScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.table)

        self.status_label = QLabel()
        self.status_label.setObjectName("whatsappLoadStatus")

        self.close_button = QPushButton("Cerrar")
        self.close_button.setObjectName("whatsappLoadCloseButton")
        self.close_button.setToolTip(
            "Cierra la pantalla. Los numeros ya cargados quedaron guardados."
        )
        self.close_button.clicked.connect(self._cerrar)

        filtros = QHBoxLayout()
        filtros.addWidget(self.only_with_movement)
        filtros.addWidget(self.only_with_balance)
        filtros.addWidget(QLabel("Falta"))
        filtros.addWidget(self.falta_combo)
        filtros.addStretch(1)
        filtros.addWidget(self.refresh_button)

        acciones = QHBoxLayout()
        acciones.addWidget(self.status_label, 1)
        acciones.addStretch(1)
        acciones.addWidget(self.close_button)

        root = QVBoxLayout(self)
        root.addWidget(self.intro_label)
        root.addLayout(filtros)
        root.addWidget(self.scroll, 1)
        root.addLayout(acciones)

        self._pendientes: list[ClientePendiente] = []
        self._cargados: list[int] = []
        self._telefonos_cargados: list[int] = []
        self._recargar()

    # ----------------------------------------------------------------- datos

    def _recargar(self, *_args) -> None:
        """Vuelve a leer los pendientes desde la base."""
        self._pendientes = self.service.listar_clientes_pendientes(
            solo_con_movimiento=self.only_with_movement.isChecked(),
            solo_con_saldo=self.only_with_balance.isChecked(),
            falta=self.falta_combo.currentData() or FALTA_WHATSAPP,
        )
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._pendientes))
        for fila, pendiente in enumerate(self._pendientes):
            self._pintar_fila(fila, pendiente)
        self._actualizar_estado()

    def _pintar_fila(self, fila: int, pendiente: ClientePendiente) -> None:
        """Pinta una fila de la grilla con sus botones de carga."""
        cliente_item = QTableWidgetItem(pendiente.nombre)
        if pendiente.ultima_orden:
            cliente_item.setToolTip(f"Ultima orden: {pendiente.ultima_orden}")
        if pendiente.ultimo_movimiento:
            cliente_item.setToolTip(
                f"Ultimo movimiento: {pendiente.ultimo_movimiento}"
                + (
                    f" | Ultima orden: {pendiente.ultima_orden}"
                    if pendiente.ultima_orden
                    else ""
                )
            )
        self.table.setItem(fila, COLUMNA_CLIENTE, cliente_item)
        self.table.setItem(fila, COLUMNA_VENDEDOR, QTableWidgetItem(pendiente.vendedor))
        self.table.setItem(fila, COLUMNA_TELEFONO, QTableWidgetItem(pendiente.telefono))

        estado_item = QTableWidgetItem(clasificar_telefono(pendiente.telefono).etiqueta)
        estado_item.setData(Qt.UserRole, pendiente.estado_telefono)
        self._pintar_estado(estado_item, pendiente.estado_telefono)
        self.table.setItem(fila, COLUMNA_ESTADO, estado_item)

        self.table.setItem(
            fila, COLUMNA_WHATSAPP, QTableWidgetItem(pendiente.whatsapp_phone)
        )
        saldo_item = QTableWidgetItem(f"{pendiente.saldo:.2f}")
        saldo_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.setItem(fila, COLUMNA_SALDO, saldo_item)
        movimiento_item = QTableWidgetItem(pendiente.ultimo_movimiento)
        if pendiente.ultimo_movimiento:
            movimiento_item.setToolTip(
                f"Ultimo movimiento: {pendiente.ultimo_movimiento}"
            )
        self.table.setItem(fila, COLUMNA_ULTIMO_MOVIMIENTO, movimiento_item)

        combo_lista = QComboBox()
        combo_lista.setObjectName(
            f"whatsappLoadPriceListCombo_{pendiente.client_id}"
        )
        combo_lista.setToolTip(
            "Lista de precios actual del cliente. Cambiarla pide confirmacion y "
            "afecta los precios de las proximas operaciones."
        )
        # El QSS general tiene padding y flecha anchos para formularios; en una
        # celda de grilla hay que compactarlo para que se lea "Lista N" (#1063).
        combo_lista.setStyleSheet(
            "QComboBox { padding: 4px 22px 4px 8px; min-height: 24px; }"
            "QComboBox::drop-down { width: 18px; }"
        )
        for numero in LISTAS_DE_PRECIOS:
            combo_lista.addItem(f"Lista {numero}", numero)
        self._seleccionar_lista(combo_lista, pendiente.lista_precios)
        combo_lista.currentIndexChanged.connect(
            lambda _indice, client_id=pendiente.client_id, widget=combo_lista: (
                self._cambiar_lista(client_id, widget)
            )
        )
        self.table.setCellWidget(fila, COLUMNA_LISTA, combo_lista)

        contenedor = QWidget()
        acciones_fila = QHBoxLayout(contenedor)
        acciones_fila.setContentsMargins(4, 2, 4, 2)
        acciones_fila.setSpacing(4)

        boton_telefono = QPushButton("Teléfono")
        boton_telefono.setObjectName(
            f"whatsappLoadPhoneButton_{pendiente.client_id}"
        )
        boton_telefono.setToolTip("Carga o corrige el telefono general de este cliente.")
        boton_telefono.setFixedWidth(ANCHO_MAXIMO_BOTON_ACCION)
        boton_telefono.clicked.connect(
            lambda _checked=False, objetivo=pendiente: self._cargar_telefono(objetivo)
        )

        boton_whatsapp = QPushButton("WhatsApp")
        boton_whatsapp.setObjectName(
            f"whatsappLoadRowButton_{pendiente.client_id}"
        )
        boton_whatsapp.setToolTip("Carga o corrige el numero de WhatsApp de este cliente.")
        boton_whatsapp.setFixedWidth(ANCHO_MAXIMO_BOTON_ACCION)
        boton_whatsapp.clicked.connect(
            lambda _checked=False, objetivo=pendiente: self._cargar_whatsapp(objetivo)
        )

        acciones_fila.addWidget(boton_telefono)
        acciones_fila.addWidget(boton_whatsapp)
        self.table.setCellWidget(fila, COLUMNA_ACCION, contenedor)

    def _pintar_estado(self, item: QTableWidgetItem, estado: str) -> None:
        """Colorea la celda de estado con el color de la clasificacion."""
        color, fondo, _borde = ESTILOS_CLASIFICACION.get(
            estado, ESTILOS_CLASIFICACION[ESTADO_VACIO]
        )
        item.setForeground(QColor(color))
        item.setBackground(QColor(fondo))

    def _actualizar_estado(self) -> None:
        cargados = len(set(self._cargados) | set(self._telefonos_cargados))
        self.status_label.setText(
            f"{len(self._pendientes)} cliente(s) pendiente(s) | "
            f"{cargados} cargado(s) en esta sesion"
        )

    # --------------------------------------------------------------- acciones

    def _obtener_cliente(
        self, pendiente: ClientePendiente, titulo: str
    ) -> Client | None:
        """Relee el cliente o avisa si se borro entre la lista y el click."""
        try:
            return Client.get_by_id(pendiente.client_id)
        except Client.DoesNotExist:
            # El cliente se borro entre que se armo la lista y que el operador
            # aprieto el boton: no es un error del sistema, se avisa y se sigue.
            QMessageBox.warning(
                self,
                titulo,
                "El cliente ya no existe en la base. "
                'Apriete "Recargar" para actualizar la lista.',
            )
            return None

    def _cargar_telefono(self, pendiente: ClientePendiente) -> None:
        """Abre el dialogo de telefono y actualiza la fila con lo guardado."""
        cliente = self._obtener_cliente(pendiente, "Cargar teléfono")
        if cliente is None:
            return
        dialogo = ClientPhoneEditDialog(
            client=cliente,
            current_user=self.current_user,
            parent=self,
        )
        if dialogo.exec_() != QDialog.Accepted:
            return
        # El dialogo ya valido, guardo y audito el telefono.
        telefono = (cliente.phone or "").strip()
        fila = self._fila_de(pendiente.client_id)
        if fila is not None:
            celda = self.table.item(fila, COLUMNA_TELEFONO)
            if celda is not None:
                celda.setText(telefono)
            clasificacion = clasificar_telefono(telefono)
            estado_item = QTableWidgetItem(clasificacion.etiqueta)
            estado_item.setData(Qt.UserRole, clasificacion.estado)
            self._pintar_estado(estado_item, clasificacion.estado)
            self.table.setItem(fila, COLUMNA_ESTADO, estado_item)
        if telefono and pendiente.client_id not in self._telefonos_cargados:
            self._telefonos_cargados.append(pendiente.client_id)
        self._actualizar_estado()

    def _cargar_whatsapp(self, pendiente: ClientePendiente) -> None:
        """Abre el dialogo del cliente y deja el numero cargado en la fila."""
        cliente = self._obtener_cliente(pendiente, "Cargar WhatsApp")
        if cliente is None:
            return
        dialogo = ClientWhatsappEditDialog(
            client=cliente,
            current_user=self.current_user,
            parent=self,
        )
        if dialogo.exec_() != QDialog.Accepted:
            return
        # El dialogo del cliente ya guardo el numero normalizado y lo audito:
        # aca solo se muestra en la fila lo que quedo en la base.
        numero = (cliente.whatsapp_phone or "").strip()
        fila = self._fila_de(pendiente.client_id)
        if fila is not None:
            celda = self.table.item(fila, COLUMNA_WHATSAPP)
            if celda is not None:
                celda.setText(numero)
        if numero and pendiente.client_id not in self._cargados:
            self._cargados.append(pendiente.client_id)
        self._actualizar_estado()

    @staticmethod
    def _seleccionar_lista(combo: QComboBox, lista: int) -> None:
        """Deja el combo en la lista indicada sin disparar el cambio."""
        indice = combo.findData(int(lista or 1))
        if indice < 0:
            indice = 0
        bloqueado = combo.blockSignals(True)
        try:
            combo.setCurrentIndex(indice)
        finally:
            combo.blockSignals(bloqueado)

    def _cambiar_lista(self, client_id: int, combo: QComboBox) -> None:
        """Confirma y guarda la lista de precios del cliente de esta fila."""
        # La fila se resuelve por client_id: si la grilla se recargo o filtro,
        # el combo viejo no puede escribir sobre otro cliente.
        fila = self._fila_de(client_id)
        if fila is None or self.table.cellWidget(fila, COLUMNA_LISTA) is not combo:
            return
        pendiente = self._pendientes[fila]
        nueva = combo.currentData()
        try:
            nueva = ClientService.validate_price_list(nueva)
        except ValueError as exc:
            self._seleccionar_lista(combo, pendiente.lista_precios)
            QMessageBox.warning(self, "Cambiar lista de precios", str(exc))
            return

        cliente = self._obtener_cliente(pendiente, "Cambiar lista de precios")
        if cliente is None:
            self._seleccionar_lista(combo, pendiente.lista_precios)
            return

        anterior = int(cliente.lista_precios or 1)
        if nueva == anterior:
            self._seleccionar_lista(combo, anterior)
            self._actualizar_pendiente_lista(client_id, combo, anterior)
            return

        respuesta = QMessageBox.question(
            self,
            "Cambiar lista de precios",
            f"Cliente: {pendiente.nombre}\n"
            f"Lista de precios: {anterior} → {nueva}\n\n"
            "¿Confirma el cambio? Afecta los precios de las próximas operaciones.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if respuesta != QMessageBox.Yes:
            self._actualizar_pendiente_lista(client_id, combo, anterior)
            return

        try:
            ClientService(self.current_user).set_price_list(cliente, nueva)
        except Exception as exc:  # noqa: BLE001 - se informa al operador
            self._actualizar_pendiente_lista(client_id, combo, anterior)
            QMessageBox.warning(
                self,
                "Cambiar lista de precios",
                "No se pudo guardar la lista de precios de "
                f"{pendiente.nombre}: {exc}",
            )
            return

        self._actualizar_pendiente_lista(client_id, combo, nueva)

    def _actualizar_pendiente_lista(
        self, client_id: int, combo: QComboBox, lista: int
    ) -> None:
        """Refleja en la fila la lista que quedo en la base, sin recargar."""
        self._seleccionar_lista(combo, lista)
        fila = self._fila_de(client_id)
        if fila is None:
            return
        if self.table.cellWidget(fila, COLUMNA_LISTA) is not combo:
            return
        self._pendientes[fila] = replace(
            self._pendientes[fila], lista_precios=int(lista)
        )

    def _fila_de(self, client_id: int) -> int | None:
        """La fila de la grilla de un cliente, si esta en la lista."""
        for fila, pendiente in enumerate(self._pendientes):
            if pendiente.client_id == client_id:
                return fila
        return None

    def _cerrar(self) -> None:
        """Cierra la carga. Los numeros ya quedaron guardados al confirmarlos."""
        self._recargar()
        self.accept()

    # -------------------------------------------------------------- resultado

    def numeros_cargados(self) -> list[int]:
        """Los ids de cliente a los que se les cargo el numero en esta sesion."""
        return list(self._cargados)
