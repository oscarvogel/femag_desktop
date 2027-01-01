from datetime import date, datetime, timezone

import pytest

from app.models.commercial_agent import CommercialMessage, CommercialOpportunity
from app.models.load_orders import LoadOrder
from app.models.masters import Product
from app.models.system import AppParameter
from app.services.commercial_agent_context import CommercialAgentSettings, build_ai_provider
from app.services.commercial_configuration import KEY, public_values, save_configuration
from app.services.commercial_pilot_service import CommercialPilotService
from test_issue_1149_pilotos_agente_comercial import (
    NOW, _messaging, _mkclient, _mkconversation, _select, _settings,
)
from test_issue_1149_pantalla_pilotos import _user, qapp
from test_issue_1125_commercial_opportunities import _mkorder, _mkclient as order_client


def monthly(**overrides):
    return _messaging(_settings(pilot_source="db", monthly_enabled=True, **overrides))


def test_monthly_preview_approval_and_next_month(db):
    client = _mkclient()
    _select(client)
    service = monthly()
    at_boundary = datetime(2027, 1, 1, 2, 59, tzinfo=timezone.utc)
    result = service.process_monthly(now=at_boundary, dry_run=True)
    assert "pedido de compra de diciembre" in result["consultas"][0]["texto"]
    assert not CommercialMessage.select().exists()
    assert not CommercialOpportunity.select().exists()
    message = service.process_monthly(now=NOW)["consultas"][0]["mensaje_id"]
    assert service.process_monthly(now=NOW)["consultas"] == []
    assert service.dispatch_outbox(now=NOW)["enviados"] == 0
    CommercialPilotService().approve_message(message)
    assert service.dispatch_outbox(now=NOW)["enviados"] == 1
    assert service.process_monthly(now=at_boundary)["consultas"] == []
    january = at_boundary.replace(hour=3)
    assert "enero" in service.process_monthly(now=january)["consultas"][0]["texto"]
    assert CommercialOpportunity.select().count() == 2
    assert not LoadOrder.select().exists()


@pytest.mark.parametrize("status", ["opt_out", "cerrada", "pausada_humano", "escalada"])
def test_no_contact(db, status):
    client = _mkclient()
    _select(client)
    _mkconversation(client, status=status)
    assert not monthly().process_monthly(now=NOW)["consultas"]


def test_orders_and_dispatch_revalidation(db):
    client = order_client("Prueba", "30700006001")
    client.whatsapp_phone = "5493764000001"
    client.save()
    _select(client)
    product = Product.create(name="P", unit="bolsa", peso_unitario_kg=10)
    _mkorder(1, date(2026, 11, 5), client, product, 10, 100, LoadOrder.STATUS_PENDING)
    service = monthly()
    assert not service.process_monthly(now=NOW)["consultas"]
    LoadOrder.update(status=LoadOrder.STATUS_ANNULLED).execute()
    message = service.process_monthly(now=NOW)["consultas"][0]["mensaje_id"]
    CommercialPilotService().approve_message(message)
    _mkorder(2, date(2026, 12, 1), client, product, 10, 100)
    assert service.dispatch_outbox(now=NOW)["enviados"] == 0
    assert not service.gateway.sent


def test_db_opencode_and_secret_rotation(db, monkeypatch):
    from app.services.ai_provider import AIRequest

    monkeypatch.setenv("FEMAG_DB_ENGINE", "sqlite")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_SEND_MODE", "pilot")
    assert CommercialAgentSettings.from_db().send_mode == "off"
    user = _user(db, "operador")
    values = dict(ai_provider="opencode", ai_model="modelo-prueba",
                  ai_api_key="clave-ficticia", monthly_enabled=True)
    with pytest.raises(PermissionError):
        save_configuration(values, user=user, administrator=None, original={})
    save_configuration(values, user=user, administrator=user, original={})
    assert "clave-ficticia" not in AppParameter.get(AppParameter.key == KEY).value
    assert "ai_api_key" not in public_values()
    settings = CommercialAgentSettings.from_db()
    assert settings.monthly_enabled and settings.pilot_source == "db"
    provider = build_ai_provider(settings)
    assert provider.name == "opencode"

    def transport(url, headers, payload, timeout):
        assert url == "https://opencode.ai/inference/openai/v1/chat/completions"
        assert payload == {"messages": [], "model": "modelo-prueba", "stream": False}
        assert headers["Authorization"] == "Bearer clave-ficticia"
        return {"choices": [{"message": {"content": "OK"}}]}

    provider._transport = transport
    assert provider.complete(AIRequest(messages=[]), timeout=1).text == "OK"
    with pytest.raises(ValueError):
        save_configuration({"ai_provider": "minimax"}, user=user, administrator=user,
                           original=public_values())


def test_dialog(db, qapp, tmp_path):
    from app.ui.commercial_settings import CommercialSettingsDialog
    from PyQt5.QtWidgets import QComboBox, QTabWidget

    dialog = CommercialSettingsDialog(_user(db, "admin"))
    dialog.show()
    tabs = dialog.findChild(QTabWidget)
    dialog.findChild(QComboBox, "ai_provider").setCurrentText("opencode")
    assert dialog.readers["ai_model"]().startswith("deepseek")
    for i in range(tabs.count()):
        tabs.setCurrentIndex(i)
        qapp.processEvents()
        assert dialog.grab().save(str(tmp_path / f"config-{i}.png"))
    dialog.close()


def test_previous_month_is_not_sent_and_does_not_block(db):
    _select(_mkclient())
    service = monthly()
    message = service.process_monthly(now=NOW)["consultas"][0]["mensaje_id"]
    CommercialPilotService().approve_message(message)
    january = datetime(2027, 1, 4, 15, tzinfo=timezone.utc)
    assert service.dispatch_outbox(now=january)["enviados"] == 0
    assert len(service.process_monthly(now=january)["consultas"]) == 1
    assert CommercialMessage.get_by_id(message).status == "descartado"
    assert not service.gateway.sent


def test_db_cycle_preview(db, monkeypatch):
    from app.jobs import commercial_agent as job

    class Session:
        def close(self):
            pass

    _select(_mkclient())
    AppParameter.create(key=KEY, value='{"monthly_enabled":true,"send_mode":"dry_run"}')
    monkeypatch.setattr(job, "_connect", lambda **kw: Session())
    assert len(job.run_cycle()["monthly"]["consultas"]) == 1
    assert not CommercialMessage.select().exists()
