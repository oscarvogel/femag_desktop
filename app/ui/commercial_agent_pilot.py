"""Pantalla de pilotos del agente comercial (#1149).

Presenta el estado del agente, permite seleccionar clientes para el piloto,
revisar y aprobar/descartar salientes y pausar/reanudar conversaciones. Toda
la lógica de negocio vive en ``CommercialPilotService``.
"""

from __future__ import annotations

from datetime import timezone

from PyQt5.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.commercial_pilot_service import CommercialPilotService
from app.services.permission_service import PermissionService
from app.ui.form_feedback import FormFeedback
from app.utils.datetime_utils import as_datetime, utc_datetime_to_local

APPROVAL_WARNING = (
    "Aprobación manual desactivada: los borradores se envían solos en la "
    "próxima corrida."
)

def _format_datetime(value) -> str:
    if not value:
        return "-"
    moment = as_datetime(value)
    if moment is None:
        return str(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = utc_datetime_to_local(moment)
    if local is None:
        return str(value)
    return local.strftime("%d/%m/%Y %H:%M")


def _elide(text: str, limit: int = 80) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


class CommercialAgentPilotPage(QWidget):
    def __init__(
        self,
        *,
        user=None,
        parent=None,
        service: CommercialPilotService | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("commercialAgentPilotPage")
        self.user = user
        self.service = service or CommercialPilotService()
        self.actor = getattr(user, "username", None) or "humano"
        self._can_view = False
        self._can_modify = False
        self._pilots_available = False
        self._candidates: list[dict] = []
        self._outbox: list[dict] = []
        self._conversations: list[dict] = []
        self._build_ui()
        self._refresh(show_errors=False)

    # -- construcción ---------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 10)
        layout.setSpacing(6)

        title = QLabel("Agente comercial")
        title.setStyleSheet("font-size:18px;font-weight:700;")
        layout.addWidget(title)

        # Estado
        status_group = QGroupBox("Estado")
        status_layout = QVBoxLayout(status_group)
        self._compact_layout(status_layout)
        self.status_label = QLabel("")
        self.status_label.setObjectName("pilotStatusLabel")
        self.status_label.setWordWrap(True)
        self.approval_warning = FormFeedback("pilotApprovalWarningLabel")
        self.source_warning = FormFeedback("pilotSourceWarningLabel")
        self.permission_label = QLabel("")
        self.permission_label.setObjectName("pilotPermissionLabel")
        self.permission_label.setWordWrap(True)
        self.permission_label.setStyleSheet("color:#b91c1c;font-weight:600;")
        self.settings_button = QPushButton("Configurar agente…")
        self.settings_button.clicked.connect(self._configure)
        bar = QHBoxLayout()
        bar.addWidget(self.status_label, 1)
        bar.addWidget(self.settings_button)
        status_layout.addLayout(bar)
        status_layout.addWidget(self.approval_warning)
        status_layout.addWidget(self.source_warning)
        status_layout.addWidget(self.permission_label)
        layout.addWidget(status_group)

        # Clientes piloto
        clients_group = QGroupBox("Clientes piloto")
        clients_layout = QVBoxLayout(clients_group)
        self._compact_layout(clients_layout)
        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("Buscar cliente"))
        self.client_search = QLineEdit()
        self.client_search.setObjectName("pilotClientSearch")
        self.client_search.setPlaceholderText("Nombre, CUIT o teléfono")
        self.search_button = QPushButton("Buscar")
        self.search_button.setObjectName("pilotSearchButton")
        search_row.addWidget(self.client_search, 1)
        search_row.addWidget(self.search_button)
        clients_layout.addLayout(search_row)

        self.candidates_table = self._table(
            "pilotCandidatesTable",
            ["Cliente", "CUIT", "WhatsApp", "En piloto"],
        )
        self.candidates_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch
        )
        self.candidates_table.setMinimumHeight(75)
        self.candidates_table.setMaximumHeight(110)
        clients_layout.addWidget(self.candidates_table)

        buttons_row = QHBoxLayout()
        self.add_button = QPushButton("Agregar al piloto")
        self.add_button.setObjectName("pilotAddButton")
        self.remove_button = QPushButton("Quitar del piloto")
        self.remove_button.setObjectName("pilotRemoveButton")
        self.trial_button = QPushButton("Probar conversación…")
        self.trial_button.setObjectName("commercialTrialButton")
        self.trial_button.clicked.connect(self._try_conversation)
        buttons_row.addWidget(self.trial_button)
        buttons_row.addStretch(1)
        buttons_row.addWidget(self.remove_button)
        buttons_row.addWidget(self.add_button)
        clients_layout.addLayout(buttons_row)

        self.pilot_clients_table = self._table(
            "pilotClientsTable",
            ["Cliente", "WhatsApp", "Agregado por", "Fecha"],
        )
        self.pilot_clients_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch
        )
        self.pilot_clients_table.setMinimumHeight(65)
        self.pilot_clients_table.setMaximumHeight(90)
        clients_layout.addWidget(self.pilot_clients_table)
        layout.addWidget(clients_group)

        # Bandeja de salientes
        outbox_group = QGroupBox("Bandeja de salientes")
        outbox_layout = QVBoxLayout(outbox_group)
        self._compact_layout(outbox_layout)
        self.outbox_table = self._table(
            "pilotOutboxTable",
            ["Cliente", "Estado", "Teléfono", "Texto"],
        )
        header = self.outbox_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.outbox_table.setColumnWidth(0, 180)
        self.outbox_table.setMinimumHeight(75)
        self.outbox_table.setMaximumHeight(110)
        outbox_layout.addWidget(self.outbox_table)

        self.outbox_text = QPlainTextEdit()
        self.outbox_text.setObjectName("pilotOutboxText")
        self.outbox_text.setReadOnly(True)
        self.outbox_text.setMinimumHeight(45)
        self.outbox_text.setMaximumHeight(64)
        self.outbox_text.setPlaceholderText(
            "Seleccione un saliente para ver el texto completo."
        )
        outbox_layout.addWidget(self.outbox_text)

        outbox_buttons = QHBoxLayout()
        self.refresh_button = QPushButton("Actualizar")
        self.refresh_button.setObjectName("pilotRefreshButton")
        self.approve_button = QPushButton("Aprobar")
        self.approve_button.setObjectName("pilotApproveButton")
        self.discard_button = QPushButton("Descartar")
        self.discard_button.setObjectName("pilotDiscardButton")
        outbox_buttons.addWidget(self.refresh_button)
        outbox_buttons.addStretch(1)
        outbox_buttons.addWidget(self.discard_button)
        outbox_buttons.addWidget(self.approve_button)
        outbox_layout.addLayout(outbox_buttons)
        layout.addWidget(outbox_group)

        # Conversaciones
        conversations_group = QGroupBox("Conversaciones")
        conversations_layout = QVBoxLayout(conversations_group)
        self._compact_layout(conversations_layout)
        self.conversations_table = self._table(
            "pilotConversationsTable",
            ["Cliente", "Estado", "Último movimiento", "Próximo contacto"],
        )
        self.conversations_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch
        )
        self.conversations_table.setMinimumHeight(65)
        self.conversations_table.setMaximumHeight(90)
        conversations_layout.addWidget(self.conversations_table)
        conversation_buttons = QHBoxLayout()
        conversation_buttons.addStretch(1)
        self.resume_button = QPushButton("Reanudar")
        self.resume_button.setObjectName("pilotResumeButton")
        self.pause_button = QPushButton("Pausar")
        self.pause_button.setObjectName("pilotPauseButton")
        conversation_buttons.addWidget(self.pause_button)
        conversation_buttons.addWidget(self.resume_button)
        conversations_layout.addLayout(conversation_buttons)
        layout.addWidget(conversations_group)
        layout.addStretch(1)

        self.search_button.clicked.connect(self._search_clicked)
        self.client_search.returnPressed.connect(self._search_clicked)
        self.candidates_table.itemSelectionChanged.connect(
            self._update_action_buttons
        )
        self.add_button.clicked.connect(self._add_selected)
        self.remove_button.clicked.connect(self._remove_selected)
        self.outbox_table.itemSelectionChanged.connect(
            self._on_outbox_selected
        )
        self.approve_button.clicked.connect(self._approve_selected)
        self.discard_button.clicked.connect(self._discard_selected)
        self.refresh_button.clicked.connect(lambda: self.refresh())
        self.conversations_table.itemSelectionChanged.connect(
            self._update_action_buttons
        )
        self.pause_button.clicked.connect(self._pause_selected)
        self.resume_button.clicked.connect(self._resume_selected)

    @staticmethod
    def _compact_layout(layout) -> None:
        layout.setContentsMargins(10, 4, 10, 6)
        layout.setSpacing(4)

    @staticmethod
    def _table(object_name: str, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setObjectName(object_name)
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    # -- permisos y carga ----------------------------------------------

    def _compute_permissions(self) -> None:
        self.settings_button.setEnabled(False)
        permissions = PermissionService()
        active = bool(
            self.user is not None and getattr(self.user, "active", False)
        )
        self._can_view = bool(
            active
            and permissions.has_permission(
                self.user, "Inicio", "ver", "Pendientes"
            )
        )
        self._can_modify = bool(
            self._can_view
            and permissions.has_permission(
                self.user, "Inicio", "modificar", "Pendientes"
            )
        )

        self.settings_button.setEnabled(self._can_modify)

    def _try_conversation(self):
        candidate = self._selected_candidate()
        if not candidate or not self._can_modify:
            return
        from app.services.commercial_trial import CommercialTrial
        from app.ui.commercial_trial import CommercialTrialDialog

        try:
            trial = CommercialTrial(self.user, candidate["client_id"])
        except (PermissionError, ValueError) as exc:
            self._show_warning(str(exc))
            return
        except Exception:
            self._show_warning("No se pudo iniciar la prueba. Revisá la conexión y las claves del agente.")
            return
        if not getattr(trial.provider, "enabled", True):
            self._show_warning("Primero elegí el proveedor y el modelo y guardá la clave en "
                               "Configurar agente → Inteligencia artificial.")
            return
        dialog = CommercialTrialDialog(trial, self)
        dialog.exec_()
        dialog.deleteLater()

    def _configure(self):
        if not self._can_modify:
            return
        from app.ui.commercial_settings import CommercialSettingsDialog

        if CommercialSettingsDialog(self.user, self).exec_():
            self.refresh()

    def refresh(self) -> None:
        self._refresh(show_errors=True)

    def _refresh(self, *, show_errors: bool) -> None:
        try:
            self._compute_permissions()
        except Exception as exc:  # noqa: BLE001 - no tumbar la ventana
            self._can_view = False
            self._can_modify = False
            self._candidates = []
            self._outbox = []
            self._conversations = []
            self._render_candidates()
            self._render_pilots([])
            self._render_outbox()
            self._render_conversations()
            self._update_action_buttons()
            if show_errors:
                self._show_warning(
                    f"No se pudieron verificar los permisos: {exc}"
                )
            return

        if not self._can_view:
            self.permission_label.setText(
                "El usuario actual no tiene permiso para ver el panel del "
                "agente comercial."
            )
            self.permission_label.setVisible(True)
            self.status_label.setText("")
            self.approval_warning.clear_message()
            self.source_warning.clear_message()
            self._candidates = []
            self._outbox = []
            self._conversations = []
            self._render_candidates()
            self._render_pilots([])
            self._render_outbox()
            self._render_conversations()
            self._update_action_buttons()
            return

        if self._can_modify:
            self.permission_label.setText("")
            self.permission_label.setVisible(False)
        else:
            self.permission_label.setText(
                "El usuario actual no tiene permiso para modificar: las "
                "acciones están deshabilitadas."
            )
            self.permission_label.setVisible(True)

        try:
            self._pilots_available = self.service.pilots_available()
            summary = self.service.status_summary()
            pilots = self.service.list_pilot_clients()
            outbox = self.service.list_outbox()
            conversations = self.service.list_conversations()
            candidates = self.service.search_clients(
                self.client_search.text().strip(), include_without_phone=True
            )
        except Exception as exc:  # noqa: BLE001 - no tumbar la ventana
            if show_errors:
                self._show_warning(f"No se pudo cargar el panel: {exc}")
            self._update_action_buttons()
            return

        self._render_status(summary)
        if not self._pilots_available:
            self.status_label.setText(self.status_label.text() +
                                      " · Piloto sin instalar. Podés probar conversaciones sin WhatsApp.")
        self._candidates = candidates
        self._render_candidates()
        self._render_pilots(pilots)
        self._outbox = outbox
        self._render_outbox()
        self._conversations = conversations
        self._render_conversations()
        self._update_action_buttons()

    def _search_clicked(self) -> None:
        if not self._can_view:
            return
        try:
            self._candidates = self.service.search_clients(
                self.client_search.text().strip(), include_without_phone=True
            )
        except Exception as exc:  # noqa: BLE001
            self._show_warning(f"No se pudo buscar clientes: {exc}")
            return
        self._render_candidates()
        self._update_action_buttons()

    # -- render ---------------------------------------------------------

    def _render_status(self, summary: dict) -> None:
        monthly = "activa" if summary.get("monthly_enabled") else "inactiva"
        prefix = (f"Base de datos · Consulta mensual {monthly} · "
                  f"IA {summary.get('ai_provider')} {summary.get('ai_model')} · ")
        approval = "sí" if summary.get("approval_required") else "no"
        gateway = (
            "configurado" if summary.get("gateway_configured") else "no configurado"
        )
        kill_switch = " · Kill switch: activo" if summary.get("kill_switch") else ""
        self.status_label.setText(
            prefix
            + f"Modo de envío: {summary.get('send_mode', 'off')} · "
            f"Origen allowlist: {summary.get('pilot_source', 'db')} · "
            f"Aprobación manual: {approval} · Gateway: {gateway} · "
            f"Pilotos activos: {summary.get('pilot_count', 0)} · "
            f"Borradores: {summary.get('draft_count', 0)} · "
            f"Pendientes: {summary.get('pending_count', 0)}"
            f"{kill_switch}"
        )
        show_approval = not bool(summary.get("approval_required"))
        if show_approval:
            self.approval_warning.show_warning(APPROVAL_WARNING)
        else:
            self.approval_warning.clear_message()

    def _render_candidates(self) -> None:
        rows = [
            [
                row.get("name") or "",
                row.get("cuit") or "",
                row.get("phone") or "",
                "Sí" if row.get("selected") else "No",
            ]
            for row in self._candidates
        ]
        self._fill_table(self.candidates_table, rows)

    def _render_pilots(self, pilots: list[dict]) -> None:
        rows = [
            [
                row.get("client_name") or "",
                row.get("phone") or "",
                row.get("added_by") or "",
                _format_datetime(row.get("created_at")),
            ]
            for row in pilots
        ]
        self._fill_table(self.pilot_clients_table, rows, sortable=True)

    def _render_outbox(self) -> None:
        rows = [
            [
                row.get("client_name") or "",
                row.get("status") or "",
                row.get("phone") or "",
                _elide(row.get("body") or ""),
            ]
            for row in self._outbox
        ]
        self._fill_table(self.outbox_table, rows)
        self.outbox_text.setPlainText("")

    def _render_conversations(self) -> None:
        rows = []
        for row in self._conversations:
            movements = [
                row.get("last_inbound_at"),
                row.get("last_outbound_at"),
            ]
            moments = []
            for value in movements:
                if not value:
                    continue
                moment = as_datetime(value)
                if moment is None:
                    continue
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                moments.append(moment)
            last = max(moments).isoformat() if moments else None
            rows.append(
                [
                    row.get("client_name") or "",
                    row.get("status") or "",
                    _format_datetime(last),
                    _format_datetime(row.get("next_contact_at")),
                ]
            )
        self._fill_table(self.conversations_table, rows)

    @staticmethod
    def _fill_table(
        table: QTableWidget,
        rows: list[list[str]],
        *,
        sortable: bool = False,
    ) -> None:
        table.setUpdatesEnabled(False)
        table.setSortingEnabled(False)
        try:
            table.clearSelection()
            table.clearContents()
            table.setRowCount(len(rows))
            for row_index, values in enumerate(rows):
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value or ""))
                    item.setToolTip(str(value or ""))
                    table.setItem(row_index, column, item)
            table.setSortingEnabled(sortable)
        finally:
            table.setUpdatesEnabled(True)

    # -- selección y botones -------------------------------------------

    def _selected_candidate(self) -> dict | None:
        row = self.candidates_table.currentRow()
        if row < 0 or row >= len(self._candidates):
            return None
        return self._candidates[row]

    def _selected_outbox(self) -> dict | None:
        row = self.outbox_table.currentRow()
        if row < 0 or row >= len(self._outbox):
            return None
        return self._outbox[row]

    def _selected_conversation(self) -> dict | None:
        row = self.conversations_table.currentRow()
        if row < 0 or row >= len(self._conversations):
            return None
        return self._conversations[row]

    def _on_outbox_selected(self) -> None:
        message = self._selected_outbox()
        self.outbox_text.setPlainText(
            str(message.get("body") or "") if message else ""
        )
        self._update_action_buttons()

    def _update_action_buttons(self) -> None:
        can_modify = self._can_modify
        candidate = self._selected_candidate()
        selected = bool(candidate and candidate.get("selected"))
        self.trial_button.setEnabled(bool(can_modify and candidate))
        self.add_button.setEnabled(
            bool(can_modify and self._pilots_available and candidate and candidate.get("phone") and not selected)
        )
        self.remove_button.setEnabled(
            bool(can_modify and candidate is not None and selected)
        )

        message = self._selected_outbox()
        status = message.get("status") if message else None
        self.approve_button.setEnabled(
            bool(can_modify and message is not None and status == "borrador")
        )
        self.discard_button.setEnabled(
            bool(
                can_modify
                and message is not None
                and status in ("borrador", "pendiente")
            )
        )

        conversation = self._selected_conversation()
        conversation_status = conversation.get("status") if conversation else None
        self.pause_button.setEnabled(
            bool(
                can_modify
                and conversation is not None
                and conversation_status in ("borrador", "abierta")
            )
        )
        self.resume_button.setEnabled(
            bool(
                can_modify
                and conversation is not None
                and conversation_status in ("pausada_humano", "escalada")
            )
        )
        self.search_button.setEnabled(self._can_view)
        self.refresh_button.setEnabled(self._can_view)

    # -- acciones -------------------------------------------------------

    def _confirm(self, title: str, text: str) -> bool:
        return (
            QMessageBox.question(
                self,
                title,
                text,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def _show_info(self, text: str) -> None:
        QMessageBox.information(self, "Agente comercial", text)

    def _show_warning(self, text: str) -> None:
        QMessageBox.warning(self, "Agente comercial", text)

    def _add_selected(self) -> None:
        candidate = self._selected_candidate()
        if not self._can_modify or candidate is None or candidate.get("selected"):
            return
        if not self._confirm(
            "Agregar al piloto",
            f"¿Agregar a {candidate.get('name')} al piloto del agente comercial?",
        ):
            return
        try:
            result = self.service.add_client(
                candidate["client_id"], actor=self.actor
            )
        except Exception as exc:  # noqa: BLE001
            self._show_warning(f"No se pudo agregar el cliente: {exc}")
            return
        estado = result.get("estado")
        if estado in ("agregado", "reactivado"):
            self._show_info(
                f"Cliente agregado al piloto: {result.get('client_name')}."
            )
        elif estado == "ya_seleccionado":
            self._show_info("El cliente ya estaba seleccionado en el piloto.")
        else:
            self._show_info(
                f"No se agregó el cliente: {result.get('motivo') or estado}."
            )
        self.refresh()

    def _remove_selected(self) -> None:
        candidate = self._selected_candidate()
        if not self._can_modify or candidate is None or not candidate.get("selected"):
            return
        if not self._confirm(
            "Quitar del piloto",
            f"¿Quitar a {candidate.get('name')} del piloto del agente comercial?",
        ):
            return
        try:
            result = self.service.remove_client(
                candidate["client_id"], actor=self.actor
            )
        except Exception as exc:  # noqa: BLE001
            self._show_warning(f"No se pudo quitar el cliente: {exc}")
            return
        if result.get("estado") == "quitado":
            self._show_info(
                f"Cliente quitado del piloto: {result.get('client_name')}."
            )
        else:
            self._show_info(
                f"No se quitó el cliente: {result.get('motivo') or result.get('estado')}."
            )
        self.refresh()

    def _approve_selected(self) -> None:
        message = self._selected_outbox()
        if (
            not self._can_modify
            or message is None
            or message.get("status") != "borrador"
        ):
            return
        if not self._confirm(
            "Aprobar saliente",
            f"¿Aprobar el saliente para {message.get('client_name')}? "
            "Se enviará en la próxima corrida del agente.",
        ):
            return
        try:
            result = self.service.approve_message(
                message["message_id"], actor=self.actor
            )
        except Exception as exc:  # noqa: BLE001
            self._show_warning(f"No se pudo aprobar el saliente: {exc}")
            return
        estado = result.get("estado")
        if estado == "aprobado":
            self._show_info(
                "Aprobado: se envía en la próxima corrida del agente"
            )
        elif estado == "ya_aprobado":
            self._show_info("El saliente ya estaba aprobado.")
        else:
            self._show_info(
                f"No se aprobó el saliente: {result.get('motivo') or estado}."
            )
        self.refresh()

    def _discard_selected(self) -> None:
        message = self._selected_outbox()
        if (
            not self._can_modify
            or message is None
            or message.get("status") not in ("borrador", "pendiente")
        ):
            return
        if not self._confirm(
            "Descartar saliente",
            f"¿Descartar el saliente para {message.get('client_name')}? "
            "No se enviará.",
        ):
            return
        try:
            result = self.service.discard_message(
                message["message_id"], actor=self.actor
            )
        except Exception as exc:  # noqa: BLE001
            self._show_warning(f"No se pudo descartar el saliente: {exc}")
            return
        if result.get("estado") == "descartado":
            extra = (
                " La conversación de primer contacto se cerró."
                if result.get("conversacion_cerrada")
                else ""
            )
            self._show_info(f"Saliente descartado.{extra}")
        else:
            self._show_info(
                f"No se descartó el saliente: {result.get('motivo') or result.get('estado')}."
            )
        self.refresh()

    def _pause_selected(self) -> None:
        conversation = self._selected_conversation()
        if (
            not self._can_modify
            or conversation is None
            or conversation.get("status") not in ("borrador", "abierta")
        ):
            return
        if not self._confirm(
            "Pausar conversación",
            f"¿Pausar la conversación de {conversation.get('client_name')}? "
            "El agente no enviará mensajes automáticos.",
        ):
            return
        try:
            result = self.service.pause_conversation(
                conversation["conversation_id"], actor=self.actor
            )
        except Exception as exc:  # noqa: BLE001
            self._show_warning(f"No se pudo pausar la conversación: {exc}")
            return
        if result.get("estado") == "pausada_humano":
            self._show_info("Conversación pausada.")
        else:
            self._show_info(
                f"No se pausó la conversación: {result.get('motivo') or result.get('estado')}."
            )
        self.refresh()

    def _resume_selected(self) -> None:
        conversation = self._selected_conversation()
        if (
            not self._can_modify
            or conversation is None
            or conversation.get("status")
            not in ("pausada_humano", "escalada")
        ):
            return
        try:
            result = self.service.resume_conversation(
                conversation["conversation_id"], actor=self.actor
            )
        except Exception as exc:  # noqa: BLE001
            self._show_warning(f"No se pudo reanudar la conversación: {exc}")
            return
        if result.get("estado") == "abierta":
            self._show_info("Conversación reanudada.")
        else:
            self._show_info(
                f"No se reanudó la conversación: {result.get('motivo') or result.get('estado')}."
            )
        self.refresh()
