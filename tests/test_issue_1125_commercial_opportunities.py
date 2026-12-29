"""Oportunidades comerciales y bandeja — #1125 etapa 1 (tramo A, sin envíos)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest


def _mkclient(name, cuit, salesperson=None, *, active=True):
    from app.models.masters import Client, ClientAddress

    kwargs = {"name": name, "cuit": cuit, "iva_condition": "RI", "active": active}
    if salesperson is not None:
        kwargs["salesperson"] = salesperson
    client = Client.create(**kwargs)
    ClientAddress.create(
        client=client,
        address_type="entrega",
        province="Misiones",
        city="Posadas",
        address="C " + name,
    )
    return client


def _mkorder(n, d, client, product, qty, total, status=None):
    from app.models.load_orders import (
        LoadOrder,
        LoadOrderDestination,
        LoadOrderProduct,
    )
    from app.models.masters import Carrier, Driver, Truck

    carrier = Carrier.create(name=f"TR{n}")
    driver = Driver.create(name=f"CH{n}", carrier=carrier)
    truck = Truck.create(domain=f"V{n:05d}"[-6:], carrier=carrier)
    order = LoadOrder.create(
        order_number=n,
        date=d,
        client=client,
        delivery_address=client.addresses.get(),
        carrier=carrier,
        driver=driver,
        truck=truck,
        status=status or LoadOrder.STATUS_CLOSED,
    )
    dest = LoadOrderDestination.create(
        order=order,
        client=client,
        delivery_address=client.addresses.get(),
        sequence=1,
    )
    LoadOrderProduct.create(
        order=order,
        destination=dest,
        product=product,
        quantity=qty,
        unit=product.unit,
        precio_neto_unitario=total / qty if qty else 0,
        neto_subtotal=total,
        descuento_importe=0,
        neto_gravado=total,
        iva_porcentaje=0,
        iva_importe=0,
        total=total,
    )
    return order


def _service():
    from app.services.commercial_opportunity_service import (
        CommercialOpportunityService,
    )

    return CommercialOpportunityService()


def test_sin_recompra_reutiliza_recompra_y_arma_evidencia(db):
    from app.models.masters import Product, Salesperson

    sales = Salesperson.create(name="Vendedor Uno")
    prod = Product.create(name="Almidon X", unit="bolsa", peso_unitario_kg=25)
    client = _mkclient("Fugado", "30700002001", sales)
    _mkorder(2001, date(2026, 9, 5), client, prod, 60, 60000)

    result = _service().detect(as_of=date(2026, 10, 12))

    assert result["counts"]["by_reason"].get("sin_recompra") == 1
    opp = next(
        o for o in result["opportunities"] if o["reason"] == "sin_recompra"
    )
    assert opp["client_id"] == client.id
    assert opp["client_name"] == "Fugado"
    assert opp["product_id"] == prod.id
    assert opp["salesperson_id"] == sales.id
    assert opp["salesperson_name"] == "Vendedor Uno"
    assert opp["opportunity_key"] == f"sin_recompra:{client.id}:{prod.id}:2026-10-01"
    ev = opp["evidence"]
    assert ev["repurchase_status"] == "sin_recompra"
    assert ev["previous_tonnes"] == 1.5
    assert ev["current_tonnes"] == 0
    assert ev["last_purchase_date"] == "2026-09-05"
    assert ev["current_period"]["start"] == "2026-10-01"
    assert ev["current_period"]["end"] == "2026-10-12"
    assert ev["previous_period"]["start"] == "2026-09-01"
    assert ev["previous_period"]["end"] == "2026-09-12"
    assert "no una pérdida confirmada" in ev["note"]
    assert ev["salesperson_is_current_assignment"] is True


def test_excluye_cliente_inactivo_y_no_cuenta_ordenes_anuladas(db):
    from app.models.load_orders import LoadOrder
    from app.models.masters import Product

    prod = Product.create(name="P", unit="bolsa", peso_unitario_kg=10)
    inactive = _mkclient("Inactivo", "30700002002", active=False)
    _mkorder(2010, date(2026, 9, 5), inactive, prod, 200, 90000)

    anulado = _mkclient("Anulado", "30700002003")
    _mkorder(2011, date(2026, 9, 5), anulado, prod, 200, 90000)
    _mkorder(
        2012,
        date(2026, 10, 3),
        anulado,
        prod,
        200,
        90000,
        status=LoadOrder.STATUS_ANNULLED,
    )

    result = _service().detect(as_of=date(2026, 10, 12))
    names = [o["client_name"] for o in result["opportunities"]]
    assert "Inactivo" not in names
    # La orden anulada no cuenta como recompra: sigue siendo sin_recompra.
    anulados = [o for o in result["opportunities"] if o["client_name"] == "Anulado"]
    assert len(anulados) == 1
    assert anulados[0]["reason"] == "sin_recompra"
    assert anulados[0]["evidence"]["current_tonnes"] == 0

    excluded = [e for e in result["excluded"] if e["client_name"] == "Inactivo"]
    assert excluded and excluded[0]["excluded_by"] == "cliente_inactivo"


def test_pedido_pendiente_explica_oportunidad_y_se_marca_sin_confundirlo(db):
    from app.models.load_orders import LoadOrder
    from app.models.masters import Product

    prod = Product.create(name="P", unit="bolsa", peso_unitario_kg=10)
    client = _mkclient("ConPedido", "30700002004")
    _mkorder(2020, date(2026, 9, 5), client, prod, 100, 50000)
    _mkorder(
        2021,
        date(2026, 10, 2),
        client,
        prod,
        100,
        50000,
        status=LoadOrder.STATUS_PENDING,
    )

    result = _service().detect(as_of=date(2026, 10, 12))

    # El pedido pendiente de octubre explica la ausencia de compra efectiva.
    assert not [
        o
        for o in result["opportunities"]
        if o["client_id"] == client.id and o["reason"] == "sin_recompra"
    ]
    excl = [
        e
        for e in result["excluded"]
        if e["client_id"] == client.id and e["excluded_by"] == "pedido_pendiente"
    ]
    assert excl
    assert excl[0]["pending_orders"][0]["order_number"] == 2021

    # Pero el pedido pendiente con 10 días sí es oportunidad de seguimiento,
    # sin llamarlo despacho ni factura.
    pend = [
        o
        for o in result["opportunities"]
        if o["reason"] == "pedido_sin_seguimiento"
        and o["client_id"] == client.id
    ]
    assert len(pend) == 1
    ev = pend[0]["evidence"]
    assert ev["document_kind"] == "pedido"
    assert ev["is_dispatch"] is False
    assert ev["is_invoice"] is False
    assert ev["order_status"] == LoadOrder.STATUS_PENDING
    assert ev["order_date"] == "2026-10-02"
    assert ev["age_days"] == 10
    assert pend[0]["product_id"] is None
    assert ev["items"][0]["product_id"] == prod.id


def test_pedido_pendiente_reciente_no_se_marca(db):
    from app.models.load_orders import LoadOrder
    from app.models.masters import Product

    prod = Product.create(name="P", unit="bolsa", peso_unitario_kg=10)
    client = _mkclient("Reciente", "30700002005")
    _mkorder(2030, date(2026, 9, 5), client, prod, 100, 50000)
    _mkorder(
        2031,
        date(2026, 10, 10),
        client,
        prod,
        100,
        50000,
        status=LoadOrder.STATUS_PENDING,
    )

    result = _service().detect(as_of=date(2026, 10, 12))
    assert not [
        o
        for o in result["opportunities"]
        if o["reason"] == "pedido_sin_seguimiento"
    ]
    assert result["counts"]["by_reason"].get("pedido_sin_seguimiento") is None


def test_caida_volumen_y_umbral_configurable(db):
    from app.models.masters import Product
    from app.services.commercial_opportunity_service import (
        CommercialOpportunitySettings,
    )

    prod = Product.create(name="Mezcla", unit="bolsa", peso_unitario_kg=25)
    menos = _mkclient("Menos", "30700002010")
    _mkorder(2040, date(2026, 9, 3), menos, prod, 100, 10000)  # 2,5 TN
    _mkorder(2041, date(2026, 10, 3), menos, prod, 40, 4000)  # 1,0 TN

    result = _service().detect(as_of=date(2026, 10, 12))
    opp = [
        o
        for o in result["opportunities"]
        if o["client_id"] == menos.id and o["reason"] == "caida_volumen"
    ]
    assert len(opp) == 1
    assert opp[0]["priority"] == 1.5
    ev = opp[0]["evidence"]
    assert ev["variation_kilos_percent"] == -60.0
    assert ev["lost_tonnes"] == 1.5

    strict = CommercialOpportunitySettings(min_lost_tonnes=2.0)
    result2 = _service().detect(as_of=date(2026, 10, 12), settings=strict)
    assert not [
        o
        for o in result2["opportunities"]
        if o["client_id"] == menos.id and o["reason"] == "caida_volumen"
    ]


def test_frecuencia_vencida_con_datos_suficientes_y_poca_historia(db):
    from app.models.masters import Product
    from app.services.commercial_opportunity_service import (
        CommercialOpportunitySettings,
    )

    prod = Product.create(name="Fecula", unit="bolsa", peso_unitario_kg=25)
    fiel = _mkclient("Fiel", "30700002020")
    _mkorder(2050, date(2025, 11, 10), fiel, prod, 40, 40000)
    _mkorder(2051, date(2025, 12, 10), fiel, prod, 40, 40000)
    _mkorder(2052, date(2026, 1, 9), fiel, prod, 40, 40000)

    as_of = date(2026, 3, 15)
    result = _service().detect(as_of=as_of)
    opp = [
        o
        for o in result["opportunities"]
        if o["client_id"] == fiel.id
        and o["reason"] == "recompra_vencida"
    ]
    assert len(opp) == 1
    ev = opp[0]["evidence"]
    assert ev["history_orders"] == 3
    assert ev["history_sufficient"] is True
    assert ev["usual_frequency_days"] == 30.0
    assert ev["days_since_last_purchase"] == 65
    assert ev["last_purchase_date"] == "2026-01-09"
    assert ev["overdue_ratio"] == round(65 / 30, 2)

    # Con dos compras no hay frecuencia suficiente para concluir.
    corto = _mkclient("Corto", "30700002021")
    _mkorder(2053, date(2025, 11, 10), corto, prod, 40, 40000)
    _mkorder(2054, date(2025, 12, 10), corto, prod, 40, 40000)
    result_corto = _service().detect(as_of=as_of)
    assert not [
        o
        for o in result_corto["opportunities"]
        if o["client_id"] == corto.id
    ]

    # El factor de vencimiento es configurable.
    strict = CommercialOpportunitySettings(frequency_overdue_factor=3.0)
    result_strict = _service().detect(as_of=as_of, settings=strict)
    assert not [
        o
        for o in result_strict["opportunities"]
        if o["client_id"] == fiel.id
    ]


def test_recompra_de_periodo_tiene_precedencia_sobre_frecuencia(db):
    from app.models.masters import Product

    prod = Product.create(name="Yerba", unit="bolsa", peso_unitario_kg=25)
    client = _mkclient("Precedencia", "30700002022")
    _mkorder(2060, date(2026, 8, 2), client, prod, 40, 40000)
    _mkorder(2061, date(2026, 8, 22), client, prod, 40, 40000)
    _mkorder(2062, date(2026, 9, 1), client, prod, 40, 40000)

    result = _service().detect(as_of=date(2026, 10, 12))
    mine = [o for o in result["opportunities"] if o["client_id"] == client.id]
    assert len(mine) == 1
    assert mine[0]["reason"] == "sin_recompra"
    assert mine[0]["evidence"]["history_sufficient"] is True
    assert mine[0]["evidence"]["usual_frequency_days"] == 15.0


def test_bandeja_persistente_idempotente_y_conserva_seguimiento(db):
    from app.models.audit import AuditLog
    from app.models.commercial_agent import CommercialOpportunity
    from app.models.masters import Product, Salesperson

    sales = Salesperson.create(name="Vendedor Uno")
    prod = Product.create(name="Almidon X", unit="bolsa", peso_unitario_kg=25)
    client = _mkclient("Fugado", "30700002030", sales)
    _mkorder(2070, date(2026, 9, 5), client, prod, 60, 60000)

    service = _service()
    as_of = date(2026, 10, 12)
    first = service.persist(
        service.detect(as_of=as_of)["opportunities"], as_of=as_of
    )
    assert first["created"] == 1
    assert CommercialOpportunity.select().count() == 1
    row = CommercialOpportunity.get()
    assert row.status == CommercialOpportunity.STATUS_NEW
    assert row.responsible == "Vendedor Uno"
    assert row.cutoff_date == as_of

    again = service.persist(
        service.detect(as_of=as_of)["opportunities"], as_of=as_of
    )
    assert again["created"] == 0
    assert CommercialOpportunity.select().count() == 1

    updated = service.update_followup(
        row.id,
        status=CommercialOpportunity.STATUS_IN_REVIEW,
        responsible="Dante",
        next_contact_date=date(2026, 10, 20),
        actor="dante",
        note="Llamar por el pedido",
    )
    assert updated["status"] == CommercialOpportunity.STATUS_IN_REVIEW
    assert updated["responsible"] == "Dante"
    assert updated["next_contact_date"] == "2026-10-20"
    audit = AuditLog.select().where(AuditLog.module == "Agente comercial").get()
    assert audit.record_ref == row.opportunity_key
    assert audit.user == "dante"
    assert audit.action == "actualizar seguimiento"

    later = as_of + timedelta(days=1)
    service.persist(
        service.detect(as_of=later)["opportunities"], as_of=later
    )
    row = CommercialOpportunity.get_by_id(row.id)
    assert row.status == CommercialOpportunity.STATUS_IN_REVIEW
    assert row.responsible == "Dante"
    assert row.next_contact_date == date(2026, 10, 20)
    assert row.cutoff_date == later


def test_snapshot_cierra_solo_las_nuevas_ya_no_detectadas(db):
    from app.models.commercial_agent import CommercialOpportunity
    from app.models.masters import Product

    prod = Product.create(name="Almidon X", unit="bolsa", peso_unitario_kg=25)
    a = _mkclient("Cliente A", "30700002040")
    b = _mkclient("Cliente B", "30700002041")
    _mkorder(2080, date(2026, 9, 5), a, prod, 60, 60000)
    _mkorder(2081, date(2026, 9, 5), b, prod, 60, 60000)
    service = _service()
    as_of = date(2026, 10, 12)
    candidates = service.detect(as_of=as_of)["opportunities"]
    service.persist(candidates, as_of=as_of)
    rows = {r.client_name: r for r in CommercialOpportunity.select()}
    assert set(rows) == {"Cliente A", "Cliente B"}
    # Un humano descarta la de B; A queda nueva sin tocar.
    service.update_followup(
        rows["Cliente B"].id,
        status=CommercialOpportunity.STATUS_DISCARDED,
        actor="dante",
    )

    closed = service.persist([], as_of=as_of, full_scan=True)
    assert closed["closed"] == 1
    row_a = CommercialOpportunity.get_by_id(rows["Cliente A"].id)
    row_b = CommercialOpportunity.get_by_id(rows["Cliente B"].id)
    assert row_a.status == CommercialOpportunity.STATUS_CLOSED
    assert row_a.closed_reason == "ya_no_detectada"
    assert row_b.status == CommercialOpportunity.STATUS_DISCARDED
    assert row_b.closed_reason == "descartada_manual"

    # Una oportunidad cerrada no se reabre sola al reaparecer el candidato.
    service.persist(candidates, as_of=as_of)
    row_a = CommercialOpportunity.get_by_id(rows["Cliente A"].id)
    assert row_a.status == CommercialOpportunity.STATUS_CLOSED


def test_simulacion_no_escribe_ni_expone_bandeja(db):
    from app.models.commercial_agent import CommercialOpportunity
    from app.models.masters import Product

    prod = Product.create(name="Almidon X", unit="bolsa", peso_unitario_kg=25)
    client = _mkclient("SoloLectura", "30700002050")
    _mkorder(2090, date(2026, 9, 5), client, prod, 60, 60000)

    service = _service()
    result = service.detect(as_of=date(2026, 10, 12), client_id=client.id)
    assert result["opportunities"]
    assert CommercialOpportunity.select().count() == 0
    assert service.list_inbox() == []


def test_list_inbox_y_compromisos_vencidos(db):
    from app.models.commercial_agent import CommercialOpportunity
    from app.models.masters import Product

    prod = Product.create(name="Almidon X", unit="bolsa", peso_unitario_kg=25)
    client = _mkclient("Compromiso", "30700002060")
    _mkorder(2100, date(2026, 9, 5), client, prod, 60, 60000)
    service = _service()
    as_of = date(2026, 10, 12)
    service.persist(service.detect(as_of=as_of)["opportunities"], as_of=as_of)
    row = CommercialOpportunity.get()

    inbox = service.list_inbox(client_id=client.id)
    assert len(inbox) == 1
    assert inbox[0]["followup_overdue"] is False
    assert service.list_inbox(followup_due_on=as_of) == []

    service.update_followup(
        row.id,
        next_contact_date=date(2026, 10, 10),
        actor="dante",
    )
    due = service.list_inbox(followup_due_on=as_of)
    assert len(due) == 1
    assert due[0]["followup_overdue"] is True

    with pytest.raises(ValueError):
        service.update_followup(row.id, status="inventado")
    with pytest.raises(ValueError):
        service.update_followup(row.id, next_contact_date="10/10/2026")
    with pytest.raises(ValueError):
        service.update_followup(999999, status="nueva")


def test_cli_parser_settings_y_tabla_agentica(db, monkeypatch):
    from app.jobs.commercial_agent import _settings_from_args, build_parser
    from app.models import AGENT_MODELS
    from app.models.commercial_agent import CommercialOpportunity
    from app.services.commercial_opportunity_service import (
        CommercialOpportunitySettings,
    )

    assert CommercialOpportunity in AGENT_MODELS
    assert "commercial_opportunity" in db.get_tables()

    parser = build_parser()
    args = parser.parse_args(
        [
            "simulate",
            "--client-id",
            "7",
            "--as-of",
            "2026-10-12",
            "--frequency-min-orders",
            "4",
            "--pending-min-age-days",
            "3",
        ]
    )
    assert args.command == "simulate"
    assert args.client_id == 7
    assert args.as_of == date(2026, 10, 12)
    settings = _settings_from_args(args)
    assert settings.frequency_min_orders == 4
    assert settings.pending_order_min_age_days == 3
    with pytest.raises(SystemExit):
        parser.parse_args([])

    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_FREQUENCY_MIN_ORDERS", "5")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_FREQUENCY_OVERDUE_FACTOR", "2.5")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_PENDING_MIN_AGE_DAYS", "9")
    env_settings = CommercialOpportunitySettings.from_env()
    assert env_settings.frequency_min_orders == 5
    assert env_settings.frequency_overdue_factor == 2.5
    assert env_settings.pending_order_min_age_days == 9

    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_FREQUENCY_MIN_ORDERS", "no-numero")
    assert CommercialOpportunitySettings.from_env().frequency_min_orders == 3
