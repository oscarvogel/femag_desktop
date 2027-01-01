"""Conversación de prueba con el modelo del agente y transporte local."""
from html import escape

from PyQt5.QtCore import Qt, QThread
from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit, QVBoxLayout,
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
        self.setWindowTitle("Probar conversación · Sin WhatsApp")
        self.resize(765, 585)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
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
                        "Evitá escribir datos personales. No se envía WhatsApp, no se guarda la charla "
                        "y no se crean pedidos.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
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
        self.close_button = QPushButton("Cerrar prueba")
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self.approve)
        footer.addStretch()
        footer.addWidget(self.close_button)
        layout.addLayout(footer)
        self._draft(trial.opening)

    def _line(self, label, body, color="#156454"):
        self.chat.append(f'<p style="color:{color}"><b>{escape(label)}</b><br>'
                         + escape(body).replace("\n", "<br>") + "</p>")
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def _draft(self, text):
        self._line("Agente · Borrador", text)
        self.input.setEnabled(False)
        self.send.setEnabled(False)
        self.approve.setVisible(True)
        self.approve.setFocus()

    def _deliver(self):
        self._line("Envío simulado", "El cliente recibiría el mensaje anterior.", "#526675")
        self.approve.hide()
        self.input.setEnabled(True)
        self.send.setEnabled(True)
        self.input.setFocus()

    def _respond(self):
        if self.worker or not self.send.isEnabled():
            return
        try:
            consult = self.trial.prepare(self.input.text())
        except (ValueError, PermissionError) as exc:
            self.feedback.show_warning(str(exc))
            return
        self.feedback.clear_message()
        self.input.setEnabled(False)
        self.send.setEnabled(False)
        self.send.setText("Consultando…")
        self.close_button.setEnabled(False)
        self.worker = _Call(consult, self)
        self.worker.finished.connect(self._finish)
        self.worker.start()

    def _finish(self):
        response = self.worker.result
        self.worker.deleteLater()
        self.worker = None
        self.close_button.setEnabled(True)
        self.send.setText("Responder como cliente")
        text = self.input.text().strip()
        result = self.trial.finish(text, response) if response else {"estado": "proveedor_no_disponible"}
        state = result["estado"]
        if state == "proveedor_no_disponible":
            detail = ", ".join(result.get("problemas", []))
            self.feedback.show_error(PROBLEMS.get(
                detail, f"No se obtuvo respuesta de IA. Revisá clave, modelo y conexión. {detail}"
            ))
            self.input.setEnabled(True)
            self.send.setEnabled(True)
            self.input.setFocus()
            return
        self._line("Cliente · Leído por el agente", text, "#224b8d")
        self.input.clear()
        for signal in result.get("senales", []):
            self._line("Señal · " + signal["tipo"].replace("_", " "),
                       " ".join(filter(None, [signal["detalle"], signal["fecha"], signal["hora"]])),
                       "#76500f")
        if state == "ok":
            self._draft(result["mensaje"])
        elif state == "opt_out":
            self._line("Fin de la prueba", "El cliente pidió no recibir mensajes. La IA no responde.")
        else:
            reason = result.get("detalle") or result.get("motivo") or "Respuesta no válida"
            reason = {"solicita_negociar": "El cliente quiere negociar",
                      "pide_humano": "El cliente pidió hablar con una persona",
                      "no_puede_responder": "Faltan datos para responder",
                      "falta_confianza": "La respuesta necesita revisión",
                      "respuesta_no_valida": "La respuesta no pasó las validaciones"}.get(reason, reason)
            self._line("IA en pausa · Sin mensaje automático",
                       f"{reason}. El vendedor continúa en el mismo WhatsApp.", "#8a4812")

    def reject(self):
        if self.worker is None:
            super().reject()

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
        else:
            super().closeEvent(event)
