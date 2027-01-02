"""Conversación de prueba con el modelo del agente y WhatsApp de prueba opcional."""
from html import escape

from PyQt5.QtCore import Qt, QThread, QTimer
from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QTextEdit,
    QVBoxLayout,
)

from app.services.commercial_conversation_service import MAX_INBOUND_CHARS
from app.ui.form_feedback import FormFeedback


PROBLEMS = {
    "opencode_http_400": "OpenCode no aceptó la solicitud. Comprobá la compatibilidad del modelo.",
    "opencode_http_401": "La clave de OpenCode no es válida o venció.",
    "opencode_http_402": "Saldo de API insuficiente. Si tenés Go, activalo para la prueba en Configurar agente.",
    "opencode_http_403": "OpenCode denegó el acceso. Revisá permisos del modelo y región.",
    "opencode_http_404": "OpenCode no encontró el modelo. Revisá su identificador.",
    "opencode_http_429": "OpenCode alcanzó el límite de uso. Esperá antes de reintentar.",
    "timeout": "El modelo tardó demasiado. Podés reintentar sin perder la conversación.",
}

POLL_INTERVAL_MS = 4000


class _Call(QThread):
    result = None

    def __init__(self, consult, parent):
        super().__init__(parent)
        self.consult = consult

    def run(self):
        try:
            self.result = self.consult()
        except Exception:
            self.result = None


class CommercialTrialDialog(QDialog):
    def __init__(self, trial, parent=None):
        super().__init__(parent)
        self.trial = trial
        self.worker = None
        self.send_worker = None
        self.poll_worker = None
        self._whatsapp = False
        self._whatsapp_phone = ""
        self._pending_draft = None
        self._pending_ref = None
        self._pending_kind = "respuesta"
        self._active_text = ""
        self._active_origin = "ventana"
        self._inbound_queue = []
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll_inbound)
        self.setWindowTitle("Probar conversación")
        self.resize(765, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(8)
        model_label = (f"{trial.provider_name} · {trial.model}" if trial.provider_name != "disabled"
                       else "IA sin configurar")
        header = QLabel(f"<b>{escape(trial.name)}</b> &nbsp; · &nbsp; {escape(model_label)}")
        header.setWordWrap(True)
        layout.addWidget(header)
        products = trial.facts["productos"]
        self.context = QLabel()
        self.context.setTextFormat(Qt.PlainText)
        self.context.setWordWrap(True)
        def money(value):
            return f"{float(value):,.2f}".translate(str.maketrans(".,", ",."))

        self.context.setText("Compras recientes · Precios netos del cliente en ARS\n" + "  ·  ".join(
            f"{p['nombre']}  $ {money(p['precio_unitario_neto'])} / {p['unidad']}" for p in products
        ) if products else "Sin productos comprados en el período de referencia.")
        layout.addWidget(self.context)
        notice = QLabel("Al responder, la IA recibe productos, precios y el chat de prueba. "
                        "Evitá escribir datos personales. Sin número de prueba no se envía WhatsApp; "
                        "con número se envían mensajes reales desde la línea del agente. La charla "
                        "no se guarda y no se crean pedidos.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        whatsapp_row = QHBoxLayout()
        whatsapp_row.addWidget(QLabel("WhatsApp de prueba"))
        self.whatsapp_input = QLineEdit()
        self.whatsapp_input.setObjectName("trialWhatsAppInput")
        self.whatsapp_input.setMaxLength(32)
        self.whatsapp_input.setPlaceholderText("Número con código de área, ej. 5491153088679")
        self.whatsapp_button = QPushButton("Probar por WhatsApp")
        self.whatsapp_button.setObjectName("trialWhatsAppButton")
        self.whatsapp_button.setAutoDefault(False)
        self.whatsapp_button.clicked.connect(self._toggle_whatsapp)
        whatsapp_row.addWidget(self.whatsapp_input, 1)
        whatsapp_row.addWidget(self.whatsapp_button)
        layout.addLayout(whatsapp_row)
        self.whatsapp_status = QLabel("")
        self.whatsapp_status.setObjectName("trialWhatsAppStatus")
        self.whatsapp_status.setWordWrap(True)
        layout.addWidget(self.whatsapp_status)
        self.chat = QTextEdit()
        self.chat.setReadOnly(True)
        self.chat.setStyleSheet("QTextEdit {background:#f5f8fa; color:#183240; "
                                "border:1px solid #cbd9df; border-radius:6px; padding:10px;}")
        layout.addWidget(self.chat, 1)
        self.feedback = FormFeedback("trialFeedback")
        layout.addWidget(self.feedback)
        self.input = QLineEdit()
        self.input.setMaxLength(MAX_INBOUND_CHARS)
        self.input.setPlaceholderText("Escribí como cliente. Por ejemplo, ¿a cuánto me queda la bolsa?")
        self.input.returnPressed.connect(self._respond)
        self.send = QPushButton("Responder como cliente")
        self.send.setAutoDefault(False)
        self.send.clicked.connect(self._respond)
        row = QHBoxLayout()
        row.addWidget(self.input, 1)
        row.addWidget(self.send)
        layout.addLayout(row)
        self.approve = QPushButton("Simular envío al cliente")
        self.approve.setAutoDefault(False)
        self.approve.clicked.connect(self._deliver)
        self.retry_button = QPushButton("Reintentar envío por WhatsApp")
        self.retry_button.setObjectName("trialRetryButton")
        self.retry_button.setAutoDefault(False)
        self.retry_button.hide()
        self.retry_button.clicked.connect(self._retry_whatsapp_send)
        self.close_button = QPushButton("Cerrar prueba")
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self.approve)
        footer.addWidget(self.retry_button)
        footer.addStretch()
        footer.addWidget(self.close_button)
        layout.addLayout(footer)
        self._draft(trial.opening, tipo="apertura")

    def _line(self, label, body, color="#156454"):
        self.chat.append(f'<p style="color:{color}"><b>{escape(label)}</b><br>'
                         + escape(body).replace("\n", "<br>") + "</p>")
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def _busy(self):
        return bool(self.worker or self.send_worker or self.poll_worker)

    def _refresh_idle(self):
        idle = (
            self._pending_draft is None
            and not self._busy()
            and not self.trial.closed
        )
        self.input.setEnabled(idle)
        self.send.setEnabled(idle)

    def _draft(self, text, *, tipo="respuesta"):
        self._pending_draft = text
        self._pending_ref = None
        self._pending_kind = tipo
        self._line("Agente · Borrador", text)
        self.input.setEnabled(False)
        self.send.setEnabled(False)
        self.retry_button.hide()
        if self._whatsapp:
            self.approve.hide()
            self._send_whatsapp_draft()
        else:
            self.approve.setVisible(True)
            self.approve.setFocus()

    def _deliver(self):
        if self._whatsapp:
            return
        self._line("Envío simulado", "El cliente recibiría el mensaje anterior.", "#526675")
        self.approve.hide()
        self._pending_draft = None
        self._pending_ref = None
        self._refresh_idle()
        self.input.setFocus()

    # -- WhatsApp de prueba ---------------------------------------------

    def _toggle_whatsapp(self):
        if self._busy():
            return
        if self._whatsapp:
            self._stop_whatsapp()
            return
        if not self.trial.gateway_configured:
            self.feedback.show_warning(
                "Configurá el gateway y la instancia en Configurar agente → WhatsApp."
            )
            return
        if not getattr(self.trial.provider, "enabled", True):
            self.feedback.show_warning(
                "En Configurar agente → Inteligencia artificial elegí modelo y cargá la clave."
            )
            return
        try:
            phone = self.trial.normalize_test_phone(self.whatsapp_input.text())
        except ValueError as exc:
            self.feedback.show_warning(str(exc))
            return
        answer = QMessageBox.question(
            self,
            "Probar por WhatsApp",
            f"Se van a enviar mensajes reales de WhatsApp desde la línea del agente "
            f"al número {phone}.\n\nLas respuestas desde ese número se leen del gateway "
            "mientras esta ventana esté abierta para continuar la conversación.\n\n"
            "Si el número pertenece a un cliente en el piloto, el agente automático "
            "también podría responderle.\n\n¿Iniciar la prueba por WhatsApp?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            started = self.trial.start_whatsapp(phone)
        except (ValueError, PermissionError) as exc:
            self.feedback.show_warning(str(exc))
            return
        self.feedback.clear_message()
        self._whatsapp = True
        self._whatsapp_phone = started["telefono"]
        self.whatsapp_input.setEnabled(False)
        self.whatsapp_button.setText("Detener WhatsApp")
        self.setWindowTitle("Probar conversación · WhatsApp de prueba")
        self.whatsapp_status.setText(
            f"WhatsApp de prueba: {self._whatsapp_phone} · Escuchando respuestas…"
        )
        self._poll_timer.start()
        if self._pending_draft is not None:
            self.approve.hide()
            self._send_whatsapp_draft()
        else:
            self._refresh_idle()

    def _stop_whatsapp(self):
        if self._busy():
            return
        self._poll_timer.stop()
        self._inbound_queue = []
        self.trial.stop_whatsapp()
        self._whatsapp = False
        self.whatsapp_input.setEnabled(True)
        self.whatsapp_button.setText("Probar por WhatsApp")
        self.whatsapp_status.setText("")
        self.setWindowTitle("Probar conversación")
        self.retry_button.hide()
        self.feedback.clear_message()
        if self._pending_draft is not None:
            self.approve.setText("Simular envío al cliente")
            self.approve.setVisible(True)
            self.input.setEnabled(False)
            self.send.setEnabled(False)
            self.approve.setFocus()
        else:
            self.approve.hide()
            self._refresh_idle()

    def _send_whatsapp_draft(self):
        if self._busy() or not self._whatsapp or self._pending_draft is None:
            return
        try:
            if self._pending_ref is None:
                self._pending_ref = self.trial.new_whatsapp_ref()
            consult = self.trial.prepare_whatsapp_send(
                self._pending_draft, ref=self._pending_ref
            )
        except (ValueError, PermissionError) as exc:
            self.feedback.show_warning(str(exc))
            return
        self.feedback.clear_message()
        self.input.setEnabled(False)
        self.send.setEnabled(False)
        self.approve.hide()
        self.retry_button.hide()
        self.close_button.setEnabled(False)
        self.whatsapp_status.setText(
            f"WhatsApp de prueba: {self._whatsapp_phone} · Enviando…"
        )
        self.send_worker = _Call(consult, self)
        self.send_worker.finished.connect(self._finish_whatsapp_send)
        self.send_worker.start()

    def _finish_whatsapp_send(self):
        worker = self.send_worker
        result = worker.result if worker is not None else None
        if worker is not None:
            worker.deleteLater()
        self.send_worker = None
        self.close_button.setEnabled(True)
        outcome = self.trial.finish_whatsapp_send(
            result,
            tipo=self._pending_kind,
            text=self._pending_draft or "",
        )
        if outcome["estado"] == "enviado":
            detail = f"Número {self._whatsapp_phone}"
            if outcome.get("message_id"):
                detail += f" · id {outcome['message_id']}"
            if outcome.get("gateway_status"):
                detail += f" · estado {outcome['gateway_status']}"
            self._line("Envío por WhatsApp", detail, "#526675")
            self._pending_draft = None
            self._pending_ref = None
            self.retry_button.hide()
            self.feedback.clear_message()
            if self._whatsapp and not self.trial.closed:
                self.whatsapp_status.setText(
                    f"WhatsApp de prueba: {self._whatsapp_phone} · Escuchando respuestas…"
                )
            self._refresh_idle()
            if self.input.isEnabled():
                self.input.setFocus()
            self._process_next_inbound()
        else:
            error = outcome.get("error") or "error del gateway"
            self.feedback.show_error(f"No se pudo enviar por WhatsApp: {error}")
            self._line("Envío por WhatsApp fallido", error, "#a33a2b")
            self.retry_button.setVisible(True)
            self.retry_button.setFocus()
            self.whatsapp_status.setText(
                f"WhatsApp de prueba: {self._whatsapp_phone} · No se pudo enviar; "
                "reintentá o detené la prueba."
            )

    def _retry_whatsapp_send(self):
        if self._busy() or not self._whatsapp or self._pending_draft is None:
            return
        self._send_whatsapp_draft()

    def _poll_inbound(self):
        if not self._whatsapp or self._busy() or self.trial.closed:
            return
        if self._pending_draft is not None:
            return
        if self._inbound_queue:
            self._process_next_inbound()
            return
        consult = self.trial.prepare_whatsapp_inbound()
        if consult is None:
            return
        self.poll_worker = _Call(consult, self)
        self.poll_worker.finished.connect(self._finish_poll)
        self.poll_worker.start()

    def _finish_poll(self):
        worker = self.poll_worker
        result = worker.result if worker is not None else None
        if worker is not None:
            worker.deleteLater()
        self.poll_worker = None
        outcome = self.trial.finish_whatsapp_inbound(result)
        if not self._whatsapp:
            return
        if outcome["estado"] == "error":
            self.whatsapp_status.setText(
                f"WhatsApp de prueba: {self._whatsapp_phone} · Sin conexión con el gateway; "
                "reintentando…"
            )
            return
        if outcome["estado"] == "inactivo":
            return
        if not self.trial.closed:
            self.whatsapp_status.setText(
                f"WhatsApp de prueba: {self._whatsapp_phone} · Escuchando respuestas…"
            )
        if outcome["mensajes"]:
            self._inbound_queue.extend(outcome["mensajes"])
            self._process_next_inbound()

    def _process_next_inbound(self):
        if self._busy() or not self._whatsapp or self.trial.closed:
            return
        while self._inbound_queue:
            message = self._inbound_queue.pop(0)
            if message.get("tipo") != "texto":
                self._line(
                    "Cliente (WhatsApp)",
                    "Mensaje multimedia recibido. En la prueba se procesan sólo mensajes de texto.",
                    "#8a4812",
                )
                continue
            text = message.get("texto") or ""
            if not text.strip():
                continue
            self._start_reply(text, origin="whatsapp")
            return

    # -- conversación ----------------------------------------------------

    def _respond(self):
        if self._busy() or not self.send.isEnabled():
            return
        self._start_reply(self.input.text(), origin="ventana")

    def _start_reply(self, text, *, origin):
        try:
            consult = self.trial.prepare(text)
        except (ValueError, PermissionError) as exc:
            if origin == "ventana":
                self.feedback.show_warning(str(exc))
            else:
                self._line("Cliente (WhatsApp)", f"No se procesó: {exc}", "#8a4812")
            return
        self.feedback.clear_message()
        self._active_text = text
        self._active_origin = origin
        self.input.setEnabled(False)
        self.send.setEnabled(False)
        self.send.setText("Consultando…")
        self.close_button.setEnabled(False)
        self.worker = _Call(consult, self)
        self.worker.finished.connect(self._finish)
        self.worker.start()

    def _finish(self):
        worker = self.worker
        response = worker.result if worker is not None else None
        if worker is not None:
            worker.deleteLater()
        self.worker = None
        self.close_button.setEnabled(True)
        self.send.setText("Responder como cliente")
        text = (self._active_text or "").strip()
        origin = self._active_origin
        result = self.trial.finish(text, response) if response else {"estado": "proveedor_no_disponible"}
        state = result["estado"]
        if state == "proveedor_no_disponible":
            detail = ", ".join(result.get("problemas", []))
            self.feedback.show_error(PROBLEMS.get(
                detail, f"No se obtuvo respuesta de IA. Revisá clave, modelo y conexión. {detail}"
            ))
            self._refresh_idle()
            if self.input.isEnabled():
                self.input.setFocus()
            self._process_next_inbound()
            return
        label = "Cliente (WhatsApp)" if origin == "whatsapp" else "Cliente · Leído por el agente"
        self._line(label, text, "#224b8d")
        if origin == "ventana":
            self.input.clear()
        for signal in result.get("senales", []):
            self._line("Señal · " + signal["tipo"].replace("_", " "),
                       " ".join(filter(None, [signal["detalle"], signal["fecha"], signal["hora"]])),
                       "#76500f")
        if state == "ok":
            self._draft(result["mensaje"], tipo="respuesta")
        elif state == "opt_out":
            self._line("Fin de la prueba", "El cliente pidió no recibir mensajes. La IA no responde.")
            self._closed_ui()
        else:
            reason = result.get("detalle") or result.get("motivo") or "Respuesta no válida"
            reason = {"solicita_negociar": "El cliente quiere negociar",
                      "pide_humano": "El cliente pidió hablar con una persona",
                      "no_puede_responder": "Faltan datos para responder",
                      "falta_confianza": "La respuesta necesita revisión",
                      "respuesta_no_valida": "La respuesta no pasó las validaciones"}.get(reason, reason)
            self._line("IA en pausa · Sin mensaje automático",
                       f"{reason}. El vendedor continúa en el mismo WhatsApp.", "#8a4812")
            self._closed_ui()

    def _closed_ui(self):
        self._poll_timer.stop()
        self._inbound_queue = []
        self.trial.stop_whatsapp()
        self.input.setEnabled(False)
        self.send.setEnabled(False)
        self.approve.hide()
        self.retry_button.hide()
        self.whatsapp_input.setEnabled(False)
        self.whatsapp_button.setEnabled(False)
        if self._whatsapp:
            self.whatsapp_status.setText("Prueba terminada.")

    def reject(self):
        if not self._busy():
            self._poll_timer.stop()
            super().reject()

    def closeEvent(self, event):
        if self._busy():
            event.ignore()
        else:
            self._poll_timer.stop()
            super().closeEvent(event)
