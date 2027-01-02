from datetime import datetime, timedelta, timezone

import pytest
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QMessageBox

from app.models.audit import AuditLog
from app.services.commercial_trial import CommercialTrial
from app.ui.commercial_trial import CommercialTrialDialog
from test_issue_1149_pantalla_pilotos import _user, qapp
from test_issue_1153_trial import account, assert_isolated
from test_issue_1125_etapa2_motor_conversacional import _provider, _reply

PHONE = "5493764000101"
NOW = datetime(2027, 1, 2, 12, 0, 0, tzinfo=timezone.utc)


class FakeGateway:
    configured = True

    def __init__(self, inbound=None):
        self.sent = []
        self.inbound = list(inbound or [])
        self.list_calls = []
        self.fail_send = None
        self.fail_list = None

    def send_text(self, *, phone, message, external_ref=None):
        if self.fail_send:
            raise RuntimeError(self.fail_send)
        row = {
            "phone": phone,
            "message": message,
            "external_ref": external_ref,
            "messageId": f"gw-{len(self.sent) + 1}",
            "status": "accepted",
        }
        self.sent.append(row)
        return {"messageId": row["messageId"], "status": row["status"]}

    def list_inbound(self, *, from_iso=None, cursor=None, limit=None):
        self.list_calls.append({"from_iso": from_iso, "limit": limit})
        if self.fail_list:
            raise RuntimeError(self.fail_list)
        return list(self.inbound), {"hasMore": False}


def _gw_dt(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _inbound(item_id, text=None, *, sender=PHONE, created=None, **extra):
    item = {
        "id": item_id,
        "direction": "inbound",
        "senderPhone": sender,
        "createdAt": _gw_dt(created or datetime.now(timezone.utc) + timedelta(seconds=1)),
    }
    if text is not None:
        item["message"] = text
    item.update(extra)
    return item


def _pump(dialog, condition, iterations=400):
    for _ in range(iterations):
        QTest.qWait(10)
        if condition():
            return True
    return condition()


def _start_whatsapp(dialog, monkeypatch, phone="+54 9 376 400-0101"):
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)
    dialog.whatsapp_input.setText(phone)
    dialog.whatsapp_button.click()
    assert _pump(
        dialog,
        lambda: dialog.send_worker is None
        and dialog._pending_draft is None
        and dialog.input.isEnabled(),
    )


def test_whatsapp_requires_gateway_valid_number_and_starts(db):
    client = account()
    user = _user(db, "operador")
    gateway = FakeGateway()
    gateway.configured = False
    trial = CommercialTrial(
        user, client.id, provider=_provider(_reply()), gateway=gateway
    )
    with pytest.raises(ValueError, match="gateway"):
        trial.start_whatsapp(PHONE)
    gateway.configured = True
    trial.provider.enabled = False
    with pytest.raises(ValueError, match="Inteligencia artificial"):
        trial.start_whatsapp(PHONE)
    trial.provider.enabled = True
    for bad in ("", "123", "12345678", "+1 555 1234567"):
        with pytest.raises(ValueError, match="celular"):
            trial.start_whatsapp(bad)
    started = trial.start_whatsapp("+54 9 376 400-0101")
    assert started["telefono"] == PHONE
    assert started["desde"].endswith("Z")
    assert trial.whatsapp_active
    assert trial.whatsapp_phone == PHONE
    assert AuditLog.select().where(
        AuditLog.action == "iniciar prueba WhatsApp"
    ).exists()
    user.active = False
    user.save()
    with pytest.raises(PermissionError):
        trial.start_whatsapp(PHONE)
    assert_isolated()


def test_send_whatsapp_uses_phone_ref_and_audits(db):
    client = account()
    user = _user(db, "operador")
    gateway = FakeGateway()
    trial = CommercialTrial(
        user, client.id, provider=_provider(_reply()), gateway=gateway
    )
    with pytest.raises(ValueError, match="WhatsApp"):
        trial.prepare_whatsapp_send("Hola")
    trial.start_whatsapp(PHONE)
    ref1 = trial.new_whatsapp_ref()
    ref2 = trial.new_whatsapp_ref()
    assert ref1 != ref2 and ref1.startswith("commercial:trial:")

    result = trial.prepare_whatsapp_send("Hola desde el bot", ref=ref1)()
    assert result["estado"] == "enviado"
    assert gateway.sent == [{
        "phone": PHONE,
        "message": "Hola desde el bot",
        "external_ref": ref1,
        "messageId": "gw-1",
        "status": "accepted",
    }]
    outcome = trial.finish_whatsapp_send(result, tipo="apertura", text="Hola desde el bot")
    assert outcome == {
        "estado": "enviado",
        "ref": ref1,
        "message_id": "gw-1",
        "gateway_status": "accepted",
    }
    audit = AuditLog.get(AuditLog.action == "envío WhatsApp de prueba")
    assert audit.module == "Agente comercial"
    assert audit.new_value["telefono"] == PHONE
    assert audit.new_value["tipo"] == "apertura"
    assert audit.new_value["gateway_message_id"] == "gw-1"

    gateway.fail_send = "gateway caído"
    failed = trial.prepare_whatsapp_send("Otro", ref=ref2)()
    assert failed["estado"] == "error" and "gateway caído" in failed["error"]
    outcome = trial.finish_whatsapp_send(failed, text="Otro")
    assert outcome["estado"] == "error"
    assert AuditLog.select().where(
        AuditLog.action == "envío WhatsApp de prueba fallido"
    ).exists()
    assert_isolated()


def test_poll_filters_by_test_number_window_groups_and_dedupes(db):
    client = account()
    user = _user(db, "operador")
    started = NOW
    gateway = FakeGateway()
    trial = CommercialTrial(
        user, client.id, provider=_provider(_reply()), gateway=gateway
    )
    trial.start_whatsapp(PHONE)
    trial.whatsapp_started_at = started
    items = [
        _inbound("m1", "Hola", created=started + timedelta(seconds=5)),
        _inbound(
            "m2",
            sender="+54 9 376 400-0101",
            caption="Foto",
            mediaType="image",
            created=started + timedelta(seconds=6),
        ),
        _inbound("m3", "Otro", sender="5493764000999",
                 created=started + timedelta(seconds=7)),
        _inbound("m4", "Grupo", created=started + timedelta(seconds=8),
                 isGroup=True),
        _inbound("m5", "Saliente", created=started + timedelta(seconds=9),
                 direction="outbound"),
        _inbound("m6", "Viejo", created=started - timedelta(seconds=1)),
        _inbound("m7", created=started + timedelta(seconds=10), mediaType="audio"),
    ]
    gateway.inbound = items
    consult = trial.prepare_whatsapp_inbound()
    raw = consult()
    assert gateway.list_calls[-1]["from_iso"] == _gw_dt(started)
    result = trial.finish_whatsapp_inbound(raw)
    assert result["estado"] == "ok"
    assert [(m["id"], m["tipo"], m["texto"]) for m in result["mensajes"]] == [
        ("m1", "texto", "Hola"),
        ("m2", "texto", "Foto"),
        ("m7", "multimedia", ""),
    ]
    assert result["mensajes"][2]["media_type"] == "audio"
    again = trial.finish_whatsapp_inbound(raw)
    assert again["mensajes"] == []

    bad = trial.finish_whatsapp_inbound({"estado": "error", "error": "timeout"})
    assert bad == {"estado": "error", "error": "timeout", "mensajes": []}
    assert trial.finish_whatsapp_inbound(None)["estado"] == "error"
    assert_isolated()


def test_closed_trial_blocks_whatsapp_and_inbound(db):
    client = account()
    user = _user(db, "operador")
    gateway = FakeGateway()
    trial = CommercialTrial(
        user, client.id, provider=_provider(_reply()), gateway=gateway
    )
    trial.start_whatsapp(PHONE)
    text = "No me escriban más"
    assert trial.finish(text, trial.prepare(text)())["estado"] == "opt_out"
    assert trial.closed and not trial.whatsapp_active
    assert trial.prepare_whatsapp_inbound() is None
    assert trial.finish_whatsapp_inbound(
        {"estado": "ok", "items": [{"id": "x"}]}
    ) == {"estado": "inactivo", "mensajes": []}
    with pytest.raises(ValueError, match="terminó"):
        trial.start_whatsapp(PHONE)
    assert_isolated()


def test_dialog_whatsapp_interaction_typed_and_from_phone(db, qapp, monkeypatch):
    client = account()
    user = _user(db, "operador")
    provider = _provider(
        _reply(mensaje="La bolsa cuesta $ 13.500 netos más IVA."),
        _reply(mensaje="Perfecto, son 10 bolsas."),
    )
    gateway = FakeGateway()
    trial = CommercialTrial(user, client.id, provider=provider, gateway=gateway)
    prompts = []

    def confirm(*args, **kwargs):
        prompts.append(args)
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    dialog = CommercialTrialDialog(trial)
    dialog.show()
    try:
        assert dialog.approve.isVisible()
        assert not dialog.whatsapp_status.text()
        dialog.whatsapp_input.setText("+54 9 376 400-0101")
        dialog.whatsapp_button.click()
        assert _pump(
            dialog,
            lambda: dialog.send_worker is None
            and dialog._pending_draft is None
            and dialog.input.isEnabled(),
        )
        assert prompts and PHONE in prompts[0][2]
        assert dialog.whatsapp_button.text() == "Detener WhatsApp"
        assert dialog.whatsapp_input.isEnabled() is False
        assert dialog._poll_timer.isActive()
        assert "Escuchando respuestas" in dialog.whatsapp_status.text()
        assert gateway.sent[0]["phone"] == PHONE
        assert gateway.sent[0]["message"] == trial.opening
        assert gateway.sent[0]["external_ref"].startswith("commercial:trial:")
        assert "Envío por WhatsApp" in dialog.chat.toPlainText()
        dialog._poll_timer.stop()

        gateway.inbound = [_inbound("w1", "¿Cuánto me cuesta la bolsa?")]
        dialog._poll_inbound()
        assert _pump(
            dialog,
            lambda: len(gateway.sent) == 2
            and dialog.worker is None
            and dialog.send_worker is None
            and dialog.poll_worker is None
            and dialog.input.isEnabled(),
        )
        assert gateway.sent[1]["phone"] == PHONE
        assert gateway.sent[1]["message"] == "La bolsa cuesta $ 13.500 netos más IVA."
        chat = dialog.chat.toPlainText()
        assert "Cliente (WhatsApp)" in chat
        assert "¿Cuánto me cuesta la bolsa?" in chat

        dialog.input.setText("Quiero 10 bolsas")
        dialog.send.click()
        assert _pump(
            dialog,
            lambda: len(gateway.sent) == 3
            and dialog.worker is None
            and dialog.send_worker is None
            and dialog.input.isEnabled(),
        )
        assert gateway.sent[2]["message"] == "Perfecto, son 10 bolsas."
        assert len(trial.history) == 5
        assert_isolated()
    finally:
        dialog._poll_timer.stop()
        dialog.close()


def test_dialog_without_gateway_or_invalid_number_does_not_send(db, qapp, monkeypatch):
    client = account()
    user = _user(db, "operador")
    gateway = FakeGateway()
    gateway.configured = False
    trial = CommercialTrial(
        user, client.id, provider=_provider(_reply()), gateway=gateway
    )
    asked = []

    def fail_question(*args, **kwargs):
        asked.append(args)
        raise AssertionError("No debe pedir confirmación si no se puede iniciar.")

    monkeypatch.setattr(QMessageBox, "question", fail_question)
    dialog = CommercialTrialDialog(trial)
    try:
        dialog.whatsapp_input.setText(PHONE)
        dialog.whatsapp_button.click()
        assert not asked and not gateway.sent
        assert "gateway" in dialog.feedback.message
        assert dialog.whatsapp_button.text() == "Probar por WhatsApp"
        assert not dialog._whatsapp

        gateway.configured = True
        dialog.whatsapp_input.setText("123")
        dialog.whatsapp_button.click()
        assert not asked and not gateway.sent
        assert "celular" in dialog.feedback.message

        trial.provider.enabled = False
        dialog.whatsapp_input.setText(PHONE)
        dialog.whatsapp_button.click()
        assert not asked and not gateway.sent
        assert "Inteligencia artificial" in dialog.feedback.message

        trial.provider.enabled = True
        no_prompts = []

        def decline(*args, **kwargs):
            no_prompts.append(args)
            return QMessageBox.No

        monkeypatch.setattr(QMessageBox, "question", decline)
        dialog.whatsapp_button.click()
        assert no_prompts and PHONE in no_prompts[0][2]
        assert not dialog._whatsapp and not gateway.sent
        assert dialog.whatsapp_button.text() == "Probar por WhatsApp"
    finally:
        dialog._poll_timer.stop()
        dialog.close()


def test_dialog_send_failure_retry_stop_and_poll_error(db, qapp, monkeypatch):
    client = account()
    user = _user(db, "operador")
    gateway = FakeGateway()
    gateway.fail_send = "sin conexión"
    trial = CommercialTrial(
        user, client.id, provider=_provider(_reply()), gateway=gateway
    )
    dialog = CommercialTrialDialog(trial)
    dialog.show()
    try:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        dialog.whatsapp_input.setText(PHONE)
        dialog.whatsapp_button.click()
        assert _pump(
            dialog,
            lambda: dialog.send_worker is None and dialog.retry_button.isVisible(),
        )
        assert not gateway.sent
        assert "No se pudo enviar por WhatsApp" in dialog.feedback.message
        assert not dialog.input.isEnabled()

        gateway.fail_send = None
        dialog.retry_button.click()
        assert _pump(
            dialog,
            lambda: dialog.send_worker is None
            and dialog._pending_draft is None
            and dialog.input.isEnabled(),
        )
        assert len(gateway.sent) == 1
        assert not dialog.retry_button.isVisible()

        gateway.fail_list = "timeout"
        dialog._poll_timer.stop()
        dialog._poll_inbound()
        assert _pump(dialog, lambda: dialog.poll_worker is None)
        assert "Sin conexión con el gateway" in dialog.whatsapp_status.text()
        gateway.fail_list = None

        dialog.whatsapp_button.click()
        assert not dialog._whatsapp
        assert not trial.whatsapp_active
        assert dialog.whatsapp_button.text() == "Probar por WhatsApp"
        assert dialog.whatsapp_input.isEnabled()
        assert dialog.input.isEnabled()
    finally:
        dialog._poll_timer.stop()
        dialog.close()


def test_dialog_multimedia_and_other_numbers_are_ignored(db, qapp, monkeypatch):
    client = account()
    user = _user(db, "operador")
    gateway = FakeGateway()
    trial = CommercialTrial(
        user, client.id, provider=_provider(_reply()), gateway=gateway
    )
    dialog = CommercialTrialDialog(trial)
    dialog.show()
    try:
        _start_whatsapp(dialog, monkeypatch)
        dialog._poll_timer.stop()
        gateway.inbound = [
            _inbound("o1", "De otro número", sender="5493764000999"),
            _inbound("a1", mediaType="audio"),
        ]
        dialog._poll_inbound()
        assert _pump(
            dialog,
            lambda: dialog.poll_worker is None and dialog.worker is None,
        )
        assert len(gateway.sent) == 1
        assert "multimedia" in dialog.chat.toPlainText().lower()
        assert "De otro número" not in dialog.chat.toPlainText()
        assert dialog.input.isEnabled()
    finally:
        dialog._poll_timer.stop()
        dialog.close()
