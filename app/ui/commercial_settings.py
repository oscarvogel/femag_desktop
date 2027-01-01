"""Parámetros del agente comercial compartidos con el servicio de Windows."""
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit,
    QMessageBox, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from app.services.commercial_configuration import PROVIDERS, public_values, save_configuration
from app.ui.admin_authorization_dialog import AdminAuthorizationDialog


class CommercialSettingsDialog(QDialog):
    def __init__(self, user, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Configuración del agente comercial")
        self.resize(540, 375)
        self.user = user
        self.original = public_values()
        self.readers = {}
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        def tab(title):
            page = QWidget()
            tabs.addTab(page, title)
            return QFormLayout(page)

        def field(key, label, default="", *, secret=False):
            value = self.original.get(key)
            if isinstance(default, tuple):
                widget = QComboBox()
                widget.addItems(default)
                widget.setCurrentText(value or default[0])
                reader = widget.currentText
            elif isinstance(default, bool):
                widget = QCheckBox(label)
                widget.setChecked(self.original.get(key, default))
                label = ""
                reader = widget.isChecked
            elif isinstance(default, int):
                widget = QSpinBox()
                widget.setRange(1, 10000)
                widget.setValue(self.original.get(key, default))
                reader = widget.value
            else:
                widget = QLineEdit(value or default)
                if secret:
                    widget.setEchoMode(QLineEdit.Password)
                    widget.setPlaceholderText("Vacío conserva la clave del mismo destino")
                reader = lambda: widget.text().strip()
            widget.setObjectName(key)
            form.addRow(label, widget)
            self.readers[key] = reader
            return widget

        form = tab("Contacto")
        field("send_mode", "Modo de envío", ("off", "dry_run", "pilot"))
        field("monthly_enabled", "Consultar el pedido del mes a los pilotos", False)
        field("approval_required", "Exigir aprobación antes de enviar", True)
        field("kill_switch", "Detener el agente", False)
        field("schedule_start", "Desde (hora argentina)", "09:00")
        field("schedule_end", "Hasta", "18:00")
        field("max_outbound_per_day", "Máximo diario", 20)
        field("max_outbound_per_conversation_per_day", "Por conversación y día", 2)
        form = tab("WhatsApp")
        field("instance_id", "Instancia")
        field("gateway_base_url", "URL HTTPS del gateway")
        field("gateway_api_key", "Clave del gateway", secret=True)
        form = tab("Inteligencia artificial")
        provider = field("ai_provider", "Proveedor", tuple(PROVIDERS))
        model = field("ai_model", "Modelo de conversación", PROVIDERS[provider.currentText()][1])
        provider.currentTextChanged.connect(lambda name: model.setText(PROVIDERS[name][1]))
        key = field("ai_api_key", "Clave de IA", secret=True)
        provider.currentTextChanged.connect(key.clear)
        go = field("opencode_go_trial", "Usar OpenCode Go en Probar conversación", False)
        go.setToolTip("El agente automático usa la API por saldo. La prueba Go consume tu suscripción.")
        go.setEnabled(provider.currentText() == "opencode")
        provider.currentTextChanged.connect(lambda name: go.setEnabled(name == "opencode"))
        audio = field("transcribe_provider", "Transcripción", ("disabled", "minimax", "openai_compatible"))
        field("transcribe_model", "Modelo de audio").setPlaceholderText("Predeterminado del proveedor")
        audio_key = field("transcribe_api_key", "Clave de audio", secret=True)
        audio.currentTextChanged.connect(audio_key.clear)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Guardar")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self):
        values = {key: reader() for key, reader in self.readers.items()}
        auth = AdminAuthorizationDialog(
            parent=self, title="Confirmar configuración del agente",
            message=(f"Modo {values['send_mode']} · IA {values['ai_provider']} · "
                     f"Consulta mensual {'sí' if values['monthly_enabled'] else 'no'} · "
                     f"Aprobación {'sí' if values['approval_required'] else 'no'}. "
                     "Autorizá los cambios para la próxima corrida del servidor."),
        )
        if not auth.exec_():
            return
        try:
            save_configuration(values, user=self.user, administrator=auth.authorized_user(),
                               original=self.original)
        except (ValueError, PermissionError) as exc:
            QMessageBox.warning(self, "Configuración", str(exc))
            return
        except Exception:
            QMessageBox.warning(self, "Configuración", "No se pudieron guardar los parámetros.")
            return
        self.accept()
