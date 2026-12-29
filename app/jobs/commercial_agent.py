"""Agente comercial — detección, bandeja y conversación (#1125).

Comandos de la etapa 1 (detección y bandeja, sin envíos):

    python -m app.jobs.commercial_agent simulate --client-id 123 --as-of 2026-12-29
    python -m app.jobs.commercial_agent snapshot --as-of 2026-12-29
    python -m app.jobs.commercial_agent inbox --status nueva

Comandos del tramo B1 (motor conversacional, sin red saliente):

    python -m app.jobs.commercial_agent draft --opportunity-id 7
    python -m app.jobs.commercial_agent reply --client-id 123 --message "..."
    python -m app.jobs.commercial_agent reply --conversation-id 3 --message "..."

``simulate``, ``draft`` y ``reply`` sin ``--save`` son simulaciones manuales y
reproducibles: sólo leen datos, no escriben en la base ni envían mensajes.
``snapshot`` actualiza la bandeja persistente (tabla propia
``commercial_opportunity``) y respeta el seguimiento humano ya cargado.
``draft --save`` y ``reply --save`` guardan la conversación y los mensajes
como borrador en las tablas propias del agente; nunca envían a WhatsApp.

La configuración de umbrales se lee de variables de entorno
(``FEMAG_COMMERCIAL_AGENT_*`` y las de recompra gerencial) y se puede pisar
por línea de comando. La de la IA usa ``FEMAG_COMMERCIAL_AGENT_AI_*``.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from datetime import date

from app.config.database import initialize_runtime_database
from app.services.commercial_opportunity_service import (
    CommercialOpportunityService,
    CommercialOpportunitySettings,
)


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Fecha inválida (use AAAA-MM-DD): {value}"
        ) from exc


def _add_settings_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--min-drop-percent", type=float, default=None)
    parser.add_argument("--min-lost-tonnes", type=float, default=None)
    parser.add_argument("--min-previous-tonnes", type=float, default=None)
    parser.add_argument("--frequency-min-orders", type=int, default=None)
    parser.add_argument("--frequency-overdue-factor", type=float, default=None)
    parser.add_argument("--pending-min-age-days", type=int, default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="commercial_agent",
        description=(
            "Detección y bandeja de oportunidades comerciales (sin envíos)."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    simulate = subparsers.add_parser(
        "simulate",
        help="Simulación manual de un cliente (o todos): lee, no escribe ni envía.",
    )
    simulate.add_argument("--client-id", type=int, default=None)
    simulate.add_argument("--as-of", type=_parse_date, default=None)
    _add_settings_arguments(simulate)

    snapshot = subparsers.add_parser(
        "snapshot",
        help="Actualiza la bandeja persistente de oportunidades.",
    )
    snapshot.add_argument("--as-of", type=_parse_date, default=None)
    _add_settings_arguments(snapshot)

    inbox = subparsers.add_parser(
        "inbox",
        help="Lista la bandeja persistente de oportunidades.",
    )
    inbox.add_argument("--status", default=None)
    inbox.add_argument("--client-id", type=int, default=None)
    inbox.add_argument("--include-closed", action="store_true")
    inbox.add_argument("--due-on", type=_parse_date, default=None)

    draft = subparsers.add_parser(
        "draft",
        help="Redacta el primer contacto de una oportunidad (sin enviar).",
    )
    draft.add_argument("--opportunity-id", type=int, required=True)
    draft.add_argument("--as-of", type=_parse_date, default=None)
    draft.add_argument(
        "--save",
        action="store_true",
        help="Guarda la conversación y el borrador en las tablas del agente.",
    )

    reply = subparsers.add_parser(
        "reply",
        help="Procesa un mensaje entrante y redacta la respuesta (sin enviar).",
    )
    reply.add_argument("--conversation-id", type=int, default=None)
    reply.add_argument("--client-id", type=int, default=None)
    reply.add_argument("--opportunity-id", type=int, default=None)
    reply.add_argument("--message", required=True)
    reply.add_argument("--gateway-message-id", default=None)
    reply.add_argument(
        "--save",
        action="store_true",
        help="Guarda el entrante, el borrador de respuesta y las señales.",
    )

    return parser


def _settings_from_args(args) -> CommercialOpportunitySettings:
    settings = CommercialOpportunitySettings.from_env()
    overrides = {
        "min_drop_percent": getattr(args, "min_drop_percent", None),
        "min_lost_tonnes": getattr(args, "min_lost_tonnes", None),
        "min_previous_tonnes": getattr(args, "min_previous_tonnes", None),
        "frequency_min_orders": getattr(args, "frequency_min_orders", None),
        "frequency_overdue_factor": getattr(args, "frequency_overdue_factor", None),
        "pending_order_min_age_days": getattr(
            args, "pending_min_age_days", None
        ),
    }
    clean = {key: value for key, value in overrides.items() if value is not None}
    return replace(settings, **clean) if clean else settings


def _connect(*, write: bool):
    database = initialize_runtime_database()
    database.connect(reuse_if_open=True)
    if write:
        from app.config.schema import ensure_agent_schema

        # Sólo tablas propias del agente (no migra tablas comerciales).
        ensure_agent_schema(database)
    return database


def run_simulation(
    *,
    as_of: date | None = None,
    client_id: int | None = None,
    settings: CommercialOpportunitySettings | None = None,
) -> dict:
    """Simulación reproducible sin modificar la base ni enviar mensajes."""
    database = _connect(write=False)
    try:
        return CommercialOpportunityService().detect(
            as_of=as_of, settings=settings, client_id=client_id
        )
    finally:
        database.close()


def run_snapshot(
    *,
    as_of: date | None = None,
    settings: CommercialOpportunitySettings | None = None,
) -> dict:
    """Detecta sobre todos los clientes y actualiza la bandeja persistente."""
    as_of = as_of or date.today()
    database = _connect(write=True)
    try:
        service = CommercialOpportunityService()
        detection = service.detect(as_of=as_of, settings=settings)
        inbox = service.persist(
            detection["opportunities"], as_of=as_of, full_scan=True
        )
        return {
            "as_of": detection["as_of"],
            "settings": detection["settings"],
            "counts": detection["counts"],
            "inbox": inbox,
            "opportunities": detection["opportunities"],
            "excluded": detection["excluded"],
        }
    finally:
        database.close()


def run_inbox(
    *,
    status: str | None = None,
    client_id: int | None = None,
    include_closed: bool = False,
    due_on: date | None = None,
) -> dict:
    database = _connect(write=False)
    try:
        rows = CommercialOpportunityService().list_inbox(
            status=status,
            client_id=client_id,
            include_closed=include_closed,
            followup_due_on=due_on,
        )
        return {"count": len(rows), "opportunities": rows}
    finally:
        database.close()


def run_draft(
    *,
    opportunity_id: int,
    save: bool = False,
    as_of: date | None = None,
) -> dict:
    """Primer contacto de una oportunidad; sin ``save`` no escribe nada."""

    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    database = _connect(write=save)
    try:
        return CommercialConversationService().draft_first_contact(
            opportunity_id=opportunity_id, save=save, as_of=as_of
        )
    finally:
        database.close()


def run_reply(
    *,
    text: str,
    client_id: int | None = None,
    conversation_id: int | None = None,
    opportunity_id: int | None = None,
    gateway_message_id: str | None = None,
    save: bool = False,
) -> dict:
    """Respuesta a un entrante; sin ``save`` no escribe nada."""

    from app.services.commercial_conversation_service import (
        CommercialConversationService,
    )

    database = _connect(write=save)
    try:
        return CommercialConversationService().reply_to_inbound(
            text=text,
            client_id=client_id,
            conversation_id=conversation_id,
            opportunity_id=opportunity_id,
            save=save,
            gateway_message_id=gateway_message_id,
        )
    finally:
        database.close()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "simulate":
        payload = run_simulation(
            as_of=args.as_of,
            client_id=args.client_id,
            settings=_settings_from_args(args),
        )
    elif args.command == "snapshot":
        payload = run_snapshot(
            as_of=args.as_of, settings=_settings_from_args(args)
        )
    elif args.command == "draft":
        try:
            payload = run_draft(
                opportunity_id=args.opportunity_id,
                save=args.save,
                as_of=args.as_of,
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    elif args.command == "reply":
        try:
            payload = run_reply(
                text=args.message,
                client_id=args.client_id,
                conversation_id=args.conversation_id,
                opportunity_id=args.opportunity_id,
                gateway_message_id=args.gateway_message_id,
                save=args.save,
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    else:
        payload = run_inbox(
            status=args.status,
            client_id=args.client_id,
            include_closed=args.include_closed,
            due_on=args.due_on,
        )
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
