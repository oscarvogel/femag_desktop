"""Consulta mensual por piloto. La respuesta sigue el circuito conversacional."""
from peewee import IntegrityError

from app.models.commercial_agent import (
    CommercialConversation as Conversation, CommercialMessage as Message,
    CommercialOpportunity as Opportunity, CommercialPilotClient as Pilot,
)
from app.models.load_orders import LoadOrder, LoadOrderDestination
from app.models.masters import Client
from app.services.commercial_agent_messaging import _send_phone, normalize_phone, DISPATCHABLE_STATUSES

MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()


def eligible(client, today):
    if not client.active or not Pilot.select().where(
        (Pilot.client_id == client.id) & (Pilot.status == Pilot.STATUS_ACTIVE)
    ).exists():
        return False
    first = today.replace(day=1)
    following = first.replace(year=first.year + first.month // 12, month=first.month % 12 + 1)
    destinations = LoadOrderDestination.select(LoadOrderDestination.order).where(
        LoadOrderDestination.client == client.id
    )
    return not LoadOrder.select().where(
        ((LoadOrder.client == client.id) | LoadOrder.id.in_(destinations))
        & (LoadOrder.status != LoadOrder.STATUS_ANNULLED)
        & (LoadOrder.status.in_(LoadOrder.PENDING_STATUSES)
           | ((LoadOrder.date >= first) & (LoadOrder.date < following)))
    ).exists()


def expire_previous_months(period):
    """Un borrador del mes pasado no debe trabar las consultas siguientes."""
    pending = Message.select().where(
        Message.dedupe_key.startswith(Opportunity.REASON_MONTHLY + ":")
        & Message.status.in_(DISPATCHABLE_STATUSES)
    )
    for message in pending:
        previous = (message.payload or {}).get("periodo")
        if not previous or previous >= period:
            continue
        with Message._meta.database.atomic():
            changed = Message.update(status=Message.STATUS_DISCARDED).where(
                (Message.id == message.id) & Message.status.in_(DISPATCHABLE_STATUSES)
            ).execute()
            if changed:
                Opportunity.update(status=Opportunity.STATUS_CLOSED, closed_reason="mes_vencido").where(
                    (Opportunity.opportunity_key == message.dedupe_key)
                    & (Opportunity.status == Opportunity.STATUS_NEW)
                ).execute()


def monthly_opening(today):
    return ("¡Hola! Soy la asistente comercial de Gabriela en FEMAG. "
            f"¿Ya tenés previsto el pedido de compra de {MONTHS[today.month - 1]}? "
            "Si querés, contame qué productos y cantidades necesitás.")


def plan_month(service, today, *, limit=None, dry_run=False):
    settings = service.settings
    preview = dry_run or settings.send_mode == "dry_run"
    result = {"modo": "simulacion" if preview else "borrador", "consultas": []}
    if not settings.monthly_enabled or settings.kill_switch or settings.send_mode == "off":
        return {"modo": "apagado", "consultas": []}
    period = today.strftime("%Y-%m")
    if not preview:
        expire_previous_months(period)
    body = monthly_opening(today)
    pilots = Pilot.select(Pilot.client_id).where(Pilot.status == Pilot.STATUS_ACTIVE)
    clients = Client.select().where(Client.active & Client.id.in_(pilots)).order_by(Client.id)
    for client in clients:
        key = f"{Opportunity.REASON_MONTHLY}:{client.id}:{period}"
        phone = normalize_phone(_send_phone(client))
        if not phone or Opportunity.get_or_none(Opportunity.opportunity_key == key):
            continue
        if not eligible(client, today):
            continue
        engine = service.conversations
        thread = Conversation.get_or_none(Conversation.conversation_key == engine.conversation_key(client.id))
        if Conversation.select().where(
            (Conversation.client_id == client.id) & Conversation.status.in_(Conversation.BLOCKED_STATUSES)
        ).exists():
            continue
        if thread and thread.status == Conversation.STATUS_DRAFT:
            prior = Message.select().where(Message.conversation == thread).order_by(Message.seq.desc()).first()
            if not prior or (prior.payload or {}).get("objetivo") != Opportunity.REASON_MONTHLY:
                continue
        if thread and (thread.next_contact_at
                       or Message.select().where((Message.conversation == thread)
                                                 & Message.status.in_(DISPATCHABLE_STATUSES)).exists()):
            continue
        item = {"cliente_id": client.id, "periodo": period, "texto": body}
        if not preview:
            try:
                with Opportunity._meta.database.atomic():
                    opportunity = Opportunity.create(
                        opportunity_key=key, client_id=client.id, client_name=client.name,
                        reason=Opportunity.REASON_MONTHLY, cutoff_date=today,
                        evidence={"periodo": period, "pedido_del_mes": False},
                    )
                    if thread is None:
                        thread = engine._create_conversation(
                            client=client, opportunity=opportunity, status=Conversation.STATUS_DRAFT
                        )
                    else:
                        thread.opportunity_id = opportunity.id
                        thread.save(only=[Conversation.opportunity_id])
                    message = Message.create(
                        conversation=thread, direction=Message.DIRECTION_OUTBOUND,
                        role=Message.ROLE_ASSISTANT, body=body, seq=engine._next_seq(thread),
                        status=Message.STATUS_DRAFT, dedupe_key=key,
                        payload={"objetivo": opportunity.reason, "periodo": period, "telefono": phone},
                    )
                    item["mensaje_id"] = message.id
                    service._audit("consulta mensual", key, new_value={"mensaje_id": message.id})
            except IntegrityError:
                if Opportunity.get_or_none(Opportunity.opportunity_key == key):
                    continue
                raise
        result["consultas"].append(item)
        if len(result["consultas"]) >= (limit or settings.dispatch_limit):
            break
    return result
