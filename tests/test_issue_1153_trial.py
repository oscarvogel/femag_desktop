import json
from datetime import timedelta

import pytest
from PyQt5.QtTest import QTest

from app.models.commercial_agent import (
    CommercialConversation, CommercialMessage, CommercialOpportunity,
    CommercialPilotClient, CommercialSignal,
)
from app.models.load_orders import LoadOrder
from app.services.commercial_agent_context import argentina_today
from app.services.commercial_trial import CommercialTrial
from app.ui.commercial_agent_pilot import CommercialAgentPilotPage
from app.ui.commercial_trial import CommercialTrialDialog
from test_issue_1149_pantalla_pilotos import _user, qapp
from test_issue_1125_commercial_opportunities import _mkclient, _mkorder
from test_issue_1125_etapa2_motor_conversacional import _mkproduct, _provider, _reply


def account():
    client = _mkclient("Comercio de prueba", "30700006001")
    client.descuento_porcentaje = 10
    client.save()
    _mkorder(1, argentina_today() - timedelta(days=42), client, _mkproduct(), 4, 54000)
    return client


def assert_isolated():
    for model in (CommercialPilotClient, CommercialConversation, CommercialOpportunity,
                  CommercialMessage, CommercialSignal):
        assert not model.select().exists()
    assert LoadOrder.select().count() == 1


def test_chat(db, qapp, tmp_path):
    client = account()
    user = _user(db, "operador")
    provider = _provider(
        _reply(mensaje="La bolsa cuesta $ 13.500 netos más IVA. ¿Cuántas necesitás?",
               senales=[{"tipo": "interes", "producto": "Bolsas de fécula nativa",
                         "detalle": "Consulta precio", "fecha": None, "hora": None}]),
        _reply(accion="escalar", motivo_escalamiento="solicita_negociar", mensaje=""),
    )
    trial = CommercialTrial(user, client.id, provider=provider)
    assert "13500.00" == trial.facts["productos"][0]["precio_unitario_neto"]
    trial.provider_name = "Prueba automatizada"
    dialog = CommercialTrialDialog(trial)
    dialog.show()
    for i, text in enumerate(("¿Cuánto me cuesta la bolsa?", "¿Me hacés descuento?")):
        assert dialog.approve.isVisible()
        assert not dialog.send.isEnabled()
        dialog.approve.click()
        dialog.input.setText(text)
        dialog.send.click()
        for _ in range(200):
            QTest.qWait(10)
            if not dialog.worker:
                break
        assert dialog.worker is None
        assert dialog.grab().save(str(tmp_path / f"prueba-{i}.png"))
        assert text in dialog.chat.toPlainText()
    assert trial.closed
    assert "mismo WhatsApp" in dialog.chat.toPlainText()
    assert "Señal" in dialog.chat.toPlainText()
    assert len(provider.requests) == 2
    body = provider.requests[1].messages[-1]["content"]
    assert client.name not in body and client.cuit not in body
    assert "13.500" in body and "pedido de compra" in body
    assert len(json.loads(body.split("\n", 1)[1])["historial"]) == 3
    assert_isolated()
    dialog.close()


def test_without_phone_or_agent_schema(db, qapp):
    client = account()
    CommercialPilotClient.drop_table()
    try:
        page = CommercialAgentPilotPage(user=_user(db, "admin_test"))
        page.client_search.setText(client.name)
        page.search_button.click()
        assert page.candidates_table.rowCount() == 1
        page.candidates_table.selectRow(0)
        qapp.processEvents()
        assert page.trial_button.isEnabled()
        assert not page.add_button.isEnabled()
        assert not CommercialPilotClient.table_exists()
        page.close()
    finally:
        CommercialPilotClient.create_table()


def test_no_model_and_optout(db):
    client = account()
    trial = CommercialTrial(_user(db, "admin_test"), client.id)
    with pytest.raises(ValueError, match="Inteligencia artificial"):
        trial.prepare("¿Precio?")
    text = "No me escriban más"
    assert trial.finish(text, trial.prepare(text)())["estado"] == "opt_out"
    assert trial.closed
    assert_isolated()


def test_denied_and_inactive(db):
    client = account()
    with pytest.raises(PermissionError):
        CommercialTrial(None, client.id)
    client.active = False
    client.save()
    with pytest.raises(ValueError):
        CommercialTrial(_user(db, "test"), client.id)
    assert_isolated()


def test_opencode_go_trial_headers_and_errors(db, monkeypatch):
    from urllib.error import HTTPError
    from app.services.commercial_configuration import load_agent_settings, save_configuration
    from app.services.ai_provider import AIProviderRejectedError

    monkeypatch.setenv("FEMAG_DB_ENGINE", "sqlite")
    user = _user(db, "operador")
    client = account()
    save_configuration(dict(ai_provider="opencode", ai_model="deepseek-v4.1-flash",
                            ai_api_key="test-only", opencode_go_trial=True),
                       user=user, administrator=user, original={})
    assert "/go/" not in load_agent_settings().ai_base_url
    trial = CommercialTrial(user, client.id)
    sessions = []

    def transport(url, headers, payload, timeout):
        assert url == "https://opencode.ai/inference/go/openai/v1/chat/completions"
        assert headers["User-Agent"].startswith("FEMAG-Desktop/")
        sessions.append(headers["x-opencode-session"])
        raise AIProviderRejectedError("no mostrar") from HTTPError(url, 402, "balance", {}, None)

    trial.provider._transport = transport
    for _ in range(2):
        result = trial.finish("Hola", trial.prepare("Hola")())
        assert result["problemas"] == ["opencode_http_402"]
    assert sessions[0] == sessions[1] and sessions[0]
    assert len(trial.history) == 1
    assert_isolated()
