"""Issue #1149: pantalla PyQt5 de pilotos del agente comercial."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(autouse=True)
def _clean_agent_env(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("FEMAG_COMMERCIAL_AGENT_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(
        "FEMAG_COMMERCIAL_AGENT_ENV_FILE",
        str(tmp_path / "no-existe-agente.env"),
    )
    yield


@pytest.fixture()
def qapp():
    from PyQt5.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _mkclient(
    name="Cliente Piloto",
    cuit="30700006001",
    *,
    phone="5493764000101",
    active=True,
):
    from app.models.masters import Client

    return Client.create(
        name=name,
        cuit=cuit,
        iva_condition="RI",
        active=active,
        lista_precios=1,
        descuento_porcentaje=0.0,
        whatsapp_phone=phone,
    )


def _mkconversation(client, *, status="abierta", key_instance="test"):
    from app.models.commercial_agent import CommercialConversation

    return CommercialConversation.create(
        conversation_key=f"femag:{key_instance}:{client.id}",
        company_key="femag",
        instance_id=key_instance,
        client_id=client.id,
        client_name=client.name,
        client_phone=client.whatsapp_phone,
        status=status,
    )


def _mkdraft(conversation, *, body="Texto completo del saliente", seq=1):
    from app.models.commercial_agent import CommercialMessage

    return CommercialMessage.create(
        conversation=conversation,
        direction=CommercialMessage.DIRECTION_OUTBOUND,
        role=CommercialMessage.ROLE_ASSISTANT,
        body=body,
        seq=seq,
        status=CommercialMessage.STATUS_DRAFT,
        dedupe_key=f"out:{conversation.conversation_key}:{seq}",
    )


def _user(db, username: str, profile_name: str = "Administrador"):
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == profile_name)
    return User.create(username=username, password_hash="x", profile=profile)


def _select(client, actor="tester"):
    from app.services.commercial_pilot_service import CommercialPilotService

    return CommercialPilotService().add_client(client.id, actor=actor)


def test_pagina_refresh_muestra_estado_pilotos_salientes_y_conversaciones(
    db, qapp, monkeypatch
):
    from PyQt5.QtWidgets import QMessageBox

    from app.ui.commercial_agent_pilot import CommercialAgentPilotPage

    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE", "db")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED", "true")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_SEND_MODE", "pilot")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL", "https://gw.test")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY", "k")

    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args)
    )

    user = _user(db, "admin_piloto")
    client = _mkclient()
    _select(client)
    conversation = _mkconversation(client, status="abierta")
    _mkdraft(conversation, body="Texto completo del saliente")
    page = CommercialAgentPilotPage(user=user)
    try:
        page.refresh()
        assert warnings == []
        assert "Pilotos activos: 1" in page.status_label.text()
        assert "Borradores: 1" in page.status_label.text()
        assert "Modo de envío: pilot" in page.status_label.text()
        assert page.pilot_clients_table.rowCount() == 1
        assert page.outbox_table.rowCount() == 1
        assert page.conversations_table.rowCount() == 1
        assert page.approval_warning.isHidden()
        assert page.source_warning.isHidden()
    finally:
        page.deleteLater()


def test_avisos_de_aprobacion_desactivada_y_pilot_source_env(
    db, qapp, monkeypatch
):
    from PyQt5.QtWidgets import QMessageBox

    from app.ui.commercial_agent_pilot import (
        APPROVAL_WARNING,
        SOURCE_WARNING,
        CommercialAgentPilotPage,
    )

    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE", "env")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED", "false")
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: None
    )
    user = _user(db, "admin_avisos")
    page = CommercialAgentPilotPage(user=user)
    try:
        page.refresh()
        assert page.approval_warning.message == APPROVAL_WARNING
        assert not page.approval_warning.isHidden()
        assert page.source_warning.message == SOURCE_WARNING
        assert not page.source_warning.isHidden()
    finally:
        page.deleteLater()


def test_estado_lee_el_env_del_agente_si_esta_en_el_equipo(
    db, qapp, monkeypatch, tmp_path
):
    from PyQt5.QtWidgets import QMessageBox

    from app.services.commercial_pilot_service import CommercialPilotService
    from app.ui.commercial_agent_pilot import CommercialAgentPilotPage

    env_file = tmp_path / "commercial_agent.env"
    env_file.write_text(
        "FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE=db\n"
        "FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED=true\n"
        "FEMAG_COMMERCIAL_AGENT_SEND_MODE=pilot\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_ENV_FILE", str(env_file))
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: None
    )
    user = _user(db, "admin_env_archivo")
    page = CommercialAgentPilotPage(user=user)
    try:
        page.refresh()
        summary = CommercialPilotService().status_summary()
        assert summary["config_source"] == "archivo"
        assert summary["config_path"] == str(env_file)
        assert summary["pilot_source"] == "db"
        assert summary["approval_required"] is True
        assert summary["send_mode"] == "pilot"
        assert str(env_file) in page.status_label.text()
        assert "Origen allowlist: db" in page.status_label.text()
        assert page.approval_warning.isHidden()
        assert page.source_warning.isHidden()
    finally:
        page.deleteLater()


def test_variable_del_proceso_pisa_al_archivo_del_agente(
    db, qapp, monkeypatch, tmp_path
):
    from PyQt5.QtWidgets import QMessageBox

    from app.services.commercial_pilot_service import CommercialPilotService
    from app.ui.commercial_agent_pilot import (
        APPROVAL_WARNING,
        CommercialAgentPilotPage,
    )

    env_file = tmp_path / "commercial_agent.env"
    env_file.write_text(
        "FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE=db\n"
        "FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED=true\n"
        "FEMAG_COMMERCIAL_AGENT_SEND_MODE=pilot\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_ENV_FILE", str(env_file))
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED", "false")
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: None
    )
    user = _user(db, "admin_env_override")
    page = CommercialAgentPilotPage(user=user)
    try:
        page.refresh()
        summary = CommercialPilotService().status_summary()
        assert summary["config_source"] == "archivo"
        assert summary["approval_required"] is False
        assert "Aprobación manual: no" in page.status_label.text()
        assert page.approval_warning.message == APPROVAL_WARNING
        assert not page.approval_warning.isHidden()
    finally:
        page.deleteLater()


def test_sin_archivo_ni_variables_el_estado_avisa_no_disponible(
    db, qapp, monkeypatch
):
    from PyQt5.QtWidgets import QMessageBox

    from app.services.commercial_pilot_service import CommercialPilotService
    from app.ui.commercial_agent_pilot import CommercialAgentPilotPage

    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: None
    )
    user = _user(db, "admin_sin_config")
    page = CommercialAgentPilotPage(user=user)
    try:
        page.refresh()
        summary = CommercialPilotService().status_summary()
        assert summary["config_source"] is None
        assert summary["config_path"] is None
        text = page.status_label.text()
        assert "no disponible en este equipo" in text
        assert "Pilotos activos: 0 · Borradores: 0 · Pendientes: 0" in text
        assert page.approval_warning.isHidden()
        assert page.source_warning.isHidden()
        assert page.approval_warning.message == ""
        assert page.source_warning.message == ""
    finally:
        page.deleteLater()


def test_agregar_cliente_desde_la_ui_persiste_y_refresca(
    db, qapp, monkeypatch
):
    from PyQt5.QtWidgets import QMessageBox

    from app.models.commercial_agent import CommercialPilotClient
    from app.ui.commercial_agent_pilot import CommercialAgentPilotPage

    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE", "db")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED", "true")
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args)
    )
    monkeypatch.setattr(
        QMessageBox, "information", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)

    user = _user(db, "admin_agrega")
    client = _mkclient("Cliente UI", "30700006010")
    page = CommercialAgentPilotPage(user=user)
    try:
        assert page.pilot_clients_table.rowCount() == 0
        page.client_search.setText("Cliente UI")
        page.search_button.click()
        assert page.candidates_table.rowCount() == 1
        page.candidates_table.selectRow(0)
        qapp.processEvents()
        assert page.add_button.isEnabled()
        assert not page.remove_button.isEnabled()

        page.add_button.click()

        assert warnings == []
        row = CommercialPilotClient.get_or_none(
            CommercialPilotClient.client_id == client.id
        )
        assert row is not None
        assert row.status == CommercialPilotClient.STATUS_ACTIVE
        assert row.added_by == "admin_agrega"
        assert page.pilot_clients_table.rowCount() == 1
        assert page.candidates_table.item(0, 3).text() == "Sí"
        assert not page.add_button.isEnabled()
    finally:
        page.deleteLater()


def test_aprobar_saliente_desde_la_ui_cambia_estado_y_refresca(
    db, qapp, monkeypatch
):
    from PyQt5.QtWidgets import QMessageBox

    from app.models.commercial_agent import CommercialMessage
    from app.ui.commercial_agent_pilot import CommercialAgentPilotPage

    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE", "db")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED", "true")
    infos = []
    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args)
    )
    monkeypatch.setattr(
        QMessageBox, "information", lambda *args, **kwargs: infos.append(args)
    )
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)

    user = _user(db, "admin_aprueba")
    client = _mkclient("Cliente Aprueba", "30700006020")
    _select(client)
    conversation = _mkconversation(client, status="abierta")
    message = _mkdraft(conversation, body="Texto completo para aprobar")
    page = CommercialAgentPilotPage(user=user)
    try:
        page.refresh()
        assert page.outbox_table.rowCount() == 1
        page.outbox_table.selectRow(0)
        qapp.processEvents()
        assert page.outbox_text.toPlainText() == "Texto completo para aprobar"
        assert page.approve_button.isEnabled()
        assert page.discard_button.isEnabled()

        page.approve_button.click()

        assert warnings == []
        assert [args[2] for args in infos] == [
            "Aprobado: se envía en la próxima corrida del agente"
        ]
        assert CommercialMessage.get_by_id(message.id).status == "pendiente"
        assert page.outbox_table.rowCount() == 1
        assert page.outbox_table.item(0, 1).text() == "pendiente"
        assert not page.approve_button.isEnabled()
    finally:
        page.deleteLater()


def test_usuario_sin_modificar_tiene_botones_deshabilitados(
    db, qapp, monkeypatch
):
    from PyQt5.QtWidgets import QMessageBox

    from app.ui.commercial_agent_pilot import CommercialAgentPilotPage

    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE", "db")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED", "true")
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: None
    )
    user = _user(db, "solo_ver", "Solo consulta")
    selected = _mkclient("Seleccionado", "30700006030", phone="5493764000130")
    unselected = _mkclient("No seleccionado", "30700006031", phone="5493764000131")
    _select(selected)
    conversation = _mkconversation(selected, status="abierta")
    _mkdraft(conversation, body="Saliente visible")
    page = CommercialAgentPilotPage(user=user)
    try:
        page.refresh()
        assert page.pilot_clients_table.rowCount() == 1
        assert page.outbox_table.rowCount() == 1
        assert page.conversations_table.rowCount() == 1

        page.client_search.setText("No seleccionado")
        page.search_button.click()
        page.candidates_table.selectRow(0)
        page.outbox_table.selectRow(0)
        page.conversations_table.selectRow(0)
        qapp.processEvents()

        assert not page.add_button.isEnabled()
        assert not page.remove_button.isEnabled()
        assert not page.approve_button.isEnabled()
        assert not page.discard_button.isEnabled()
        assert not page.pause_button.isEnabled()
        assert not page.resume_button.isEnabled()
        assert "no tiene permiso para modificar" in page.permission_label.text()
        assert not page.permission_label.isHidden()
        assert unselected.id != selected.id
    finally:
        page.deleteLater()


def test_usuario_sin_permiso_de_ver_no_carga_datos(db, qapp, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    from app.ui.commercial_agent_pilot import CommercialAgentPilotPage

    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE", "db")
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: None
    )
    user = _user(db, "sin_ver", "Gerencia")
    client = _mkclient("Cliente Oculto", "30700006040")
    _select(client)
    conversation = _mkconversation(client)
    _mkdraft(conversation)
    page = CommercialAgentPilotPage(user=user)
    try:
        page.refresh()
        assert page.status_label.text() == ""
        assert page.pilot_clients_table.rowCount() == 0
        assert page.outbox_table.rowCount() == 0
        assert page.conversations_table.rowCount() == 0
        assert "no tiene permiso para ver" in page.permission_label.text()
    finally:
        page.deleteLater()
