"""Agente comercial — detección, bandeja y conversación (#1125).

Comandos de la etapa 1 (detección y bandeja, sin envíos):

    python -m app.jobs.commercial_agent simulate --client-id 123 --as-of 2026-12-29
    python -m app.jobs.commercial_agent snapshot --as-of 2026-12-29
    python -m app.jobs.commercial_agent inbox --status nueva

Comandos del tramo B1 (motor conversacional, sin red saliente):

    python -m app.jobs.commercial_agent draft --opportunity-id 7
    python -m app.jobs.commercial_agent reply --client-id 123 --message "..."
    python -m app.jobs.commercial_agent reply --conversation-id 3 --message "..."

Comandos del tramo B2 (WhatsApp controlado; el envío real sólo con
``FEMAG_COMMERCIAL_AGENT_SEND_MODE=pilot``, allowlist y gateway configurado):

    python -m app.jobs.commercial_agent poll --dry-run
    python -m app.jobs.commercial_agent poll
    python -m app.jobs.commercial_agent send --dry-run
    python -m app.jobs.commercial_agent send
    python -m app.jobs.commercial_agent sync-status
    python -m app.jobs.commercial_agent run
    python -m app.jobs.commercial_agent pause --conversation-id 3 --by "Dante"
    python -m app.jobs.commercial_agent resume --conversation-id 3 --by "Dante"
    python -m app.jobs.commercial_agent escalations
    python -m app.jobs.commercial_agent metrics --days 30

Comandos de pilotos y aprobación humana (#1149):

    python -m app.jobs.commercial_agent pilot-list
    python -m app.jobs.commercial_agent pilot-add --client-id 123 --by "Dante"
    python -m app.jobs.commercial_agent pilot-remove --client-id 123 --by "Dante"
    python -m app.jobs.commercial_agent pilot-status
    python -m app.jobs.commercial_agent drafts --limit 100
    python -m app.jobs.commercial_agent approve --message-id 7 --by "Dante"
    python -m app.jobs.commercial_agent discard --message-id 7 --by "Dante"

``simulate``, ``draft`` y ``reply`` sin ``--save`` son simulaciones manuales y
reproducibles: sólo leen datos, no escriben en la base ni envían mensajes.
``snapshot`` actualiza la bandeja persistente (tabla propia
``commercial_opportunity``) y respeta el seguimiento humano ya cargado.
``draft --save`` y ``reply --save`` guardan la conversación y los mensajes
como borrador en las tablas propias del agente; nunca envían a WhatsApp.
``poll --dry-run`` y ``send --dry-run`` no escriben ni llaman a la red de
envío; ``send`` en modo ``off`` (el defecto) tampoco envía nada.

La configuración de umbrales se lee de variables de entorno
(``FEMAG_COMMERCIAL_AGENT_*`` y las de recompra gerencial) y se puede pisar
por línea de comando. La de la IA usa ``FEMAG_COMMERCIAL_AGENT_AI_*``; la del
gateway de WhatsApp, ``FEMAG_COMMERCIAL_AGENT_GATEWAY_*``; y la transcripción
de notas de voz (#1145), ``FEMAG_COMMERCIAL_AGENT_TRANSCRIBE_*`` (apagada por
defecto: sin proveedor el agente responde un acuse corto sin IA).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

from app.config.database import initialize_runtime_database
from app.services.commercial_opportunity_service import (
    CommercialOpportunityService,
    CommercialOpportunitySettings,
)

DEFAULT_ENV_FILE = Path(r"C:\ProgramData\FEMAG\commercial_agent.env")
logger = logging.getLogger(__name__)


def _load_config() -> Path | None:
    """Carga commercial_agent.env antes de leer la base y las variables del agente."""
    configured = os.getenv("FEMAG_COMMERCIAL_AGENT_ENV_FILE", "").strip()
    path = Path(configured) if configured else DEFAULT_ENV_FILE
    if not path.is_file():
        if configured:
            raise SystemExit(f"No existe el archivo de configuración {path}.")
        return None
    try:
        from dotenv import load_dotenv

        load_dotenv(path, override=False)
    except ImportError:
        pass
    os.environ.setdefault("FEMAG_ENV_FILE", str(path))
    os.environ.setdefault("FEMAG_COMMERCIAL_AGENT_ENV_FILE", str(path))
    return path


def _configure_logging() -> None:
    log_file = os.getenv("FEMAG_COMMERCIAL_AGENT_LOG_FILE", "").strip()
    handlers = None
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers = [logging.FileHandler(log_file, encoding="utf-8")]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=handlers,
        force=True,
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

    poll = subparsers.add_parser(
        "poll",
        help="Lee mensajes entrantes del gateway y redacta respuestas (sin enviar).",
    )
    poll.add_argument("--limit", type=int, default=None)
    poll.add_argument("--max-pages", type=int, default=None)
    poll.add_argument(
        "--dry-run",
        action="store_true",
        help="Sólo informa qué se procesaría; no escribe ni llama a la IA.",
    )

    send = subparsers.add_parser(
        "send",
        help="Procesa el outbox según el modo configurado (off/dry_run/pilot).",
    )
    send.add_argument("--message-id", type=int, default=None)
    send.add_argument("--limit", type=int, default=None)
    send.add_argument(
        "--dry-run",
        action="store_true",
        help="Evalúa la política de envío sin escribir ni llamar al gateway.",
    )

    sync_status = subparsers.add_parser(
        "sync-status",
        help="Consulta el gateway y actualiza el estado de los envíos no terminales.",
    )
    sync_status.add_argument("--limit", type=int, default=50)

    run = subparsers.add_parser(
        "run",
        help="Un ciclo completo: polling entrante, agenda de seguimientos y outbox.",
    )
    run.add_argument("--limit", type=int, default=None)
    run.add_argument("--dry-run", action="store_true")

    pause = subparsers.add_parser(
        "pause",
        help="Pausa humana: la conversación deja de enviar automáticamente.",
    )
    pause.add_argument("--conversation-id", type=int, required=True)
    pause.add_argument("--by", default="humano")
    pause.add_argument("--note", default=None)

    resume = subparsers.add_parser(
        "resume",
        help="Devuelve al agente una conversación pausada o escalada.",
    )
    resume.add_argument("--conversation-id", type=int, required=True)
    resume.add_argument("--by", default="humano")

    escalations = subparsers.add_parser(
        "escalations",
        help="Lista las conversaciones escaladas para revisión humana.",
    )
    escalations.add_argument("--limit", type=int, default=50)

    metrics = subparsers.add_parser(
        "metrics",
        help="Resumen de conversaciones, mensajes, señales y escalamientos.",
    )
    metrics.add_argument("--days", type=int, default=30)

    agenda = subparsers.add_parser(
        "agenda",
        help="Agenda de contactos comprometidos con clientes.",
    )
    agenda.add_argument("--due-on", type=_parse_date, default=None)
    agenda.add_argument("--days", type=int, default=None)
    agenda.add_argument("--only-open", action="store_true")
    agenda.add_argument("--limit", type=int, default=200)

    pilot_list = subparsers.add_parser(
        "pilot-list",
        help="Lista los clientes seleccionados para el piloto del agente.",
    )
    pilot_list.set_defaults()

    pilot_add = subparsers.add_parser(
        "pilot-add",
        help="Agrega un cliente a la selección del piloto.",
    )
    pilot_add.add_argument("--client-id", type=int, required=True)
    pilot_add.add_argument("--by", default="humano")

    pilot_remove = subparsers.add_parser(
        "pilot-remove",
        help="Quita un cliente de la selección del piloto.",
    )
    pilot_remove.add_argument("--client-id", type=int, required=True)
    pilot_remove.add_argument("--by", default="humano")

    pilot_status = subparsers.add_parser(
        "pilot-status",
        help="Resumen de configuración y conteos del piloto.",
    )
    pilot_status.set_defaults()

    drafts = subparsers.add_parser(
        "drafts",
        help="Lista los salientes en borrador o pendientes de clientes piloto.",
    )
    drafts.add_argument("--limit", type=int, default=100)

    approve = subparsers.add_parser(
        "approve",
        help="Aprueba un saliente en borrador para la próxima corrida.",
    )
    approve.add_argument("--message-id", type=int, required=True)
    approve.add_argument("--by", default="humano")

    discard = subparsers.add_parser(
        "discard",
        help="Descarta un saliente en borrador o pendiente.",
    )
    discard.add_argument("--message-id", type=int, required=True)
    discard.add_argument("--by", default="humano")

    subparsers.add_parser(
        "init-schema",
        help="Crea las tablas propias del agente (lo usa el instalador).",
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


def _messaging(settings=None):
    from app.services.commercial_agent_context import CommercialAgentSettings
    from app.services.commercial_agent_messaging import CommercialMessagingService

    return CommercialMessagingService(
        settings or CommercialAgentSettings.from_env()
    )


def run_poll(
    *,
    limit: int | None = None,
    max_pages: int | None = None,
    dry_run: bool = False,
) -> dict:
    """Lee entrantes del gateway; con ``dry_run`` no escribe."""

    database = _connect(write=not dry_run)
    try:
        return _messaging().poll_inbound(
            limit=limit, dry_run=dry_run, max_pages=max_pages
        )
    finally:
        database.close()


def run_send(
    *,
    message_id: int | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    settings=None,
) -> dict:
    """Procesa el outbox; fuera de ``pilot`` no llama al gateway de envío."""

    from app.services.commercial_agent_context import CommercialAgentSettings

    effective = settings or CommercialAgentSettings.from_env()
    mode = "dry_run" if dry_run else effective.send_mode
    write = bool(mode == "pilot" and not effective.kill_switch)
    database = _connect(write=write)
    try:
        return _messaging(effective).dispatch_outbox(
            message_id=message_id, limit=limit, dry_run=dry_run
        )
    finally:
        database.close()


def run_sync_status(*, limit: int = 50) -> dict:
    database = _connect(write=True)
    try:
        return _messaging().refresh_statuses(limit=limit)
    finally:
        database.close()


def run_cycle(*, limit: int | None = None, dry_run: bool = False) -> dict:
    """Un ciclo de servicio: polling entrante, agenda de seguimientos y outbox."""

    database = _connect(write=not dry_run)
    try:
        service = _messaging()
        polled = service.poll_inbound(limit=limit, dry_run=dry_run)
        agenda = service.process_agenda(limit=limit, dry_run=dry_run)
        sent = service.dispatch_outbox(limit=limit, dry_run=dry_run)
        return {"poll": polled, "agenda": agenda, "send": sent}
    finally:
        database.close()


def run_agenda(
    *,
    due_on: date | None = None,
    days: int | None = None,
    only_open: bool = False,
    limit: int = 200,
) -> dict:
    """Lista la agenda de contactos comprometidos (sólo lectura)."""

    from app.services.commercial_agenda_service import CommercialAgendaService

    database = _connect(write=False)
    try:
        items = CommercialAgendaService().list_items(
            due_on=due_on,
            within_days=days,
            only_open=only_open,
            limit=limit,
        )
        return {"count": len(items), "items": items}
    finally:
        database.close()


def run_pause(
    *, conversation_id: int, by: str = "humano", note: str | None = None
) -> dict:
    database = _connect(write=True)
    try:
        return _messaging().pause_conversation(
            conversation_id=conversation_id, by=by, note=note
        )
    finally:
        database.close()


def run_resume(*, conversation_id: int, by: str = "humano") -> dict:
    database = _connect(write=True)
    try:
        return _messaging().resume_conversation(
            conversation_id=conversation_id, by=by
        )
    finally:
        database.close()


def run_escalations(*, limit: int = 50) -> dict:
    database = _connect(write=False)
    try:
        rows = _messaging().list_escalations(limit=limit)
        return {"count": len(rows), "escalations": rows}
    finally:
        database.close()


def run_metrics(*, days: int = 30) -> dict:
    database = _connect(write=False)
    try:
        return _messaging().metrics(days=days)
    finally:
        database.close()


def _pilot_service():
    from app.services.commercial_pilot_service import CommercialPilotService

    return CommercialPilotService()


def run_pilot_list() -> list[dict]:
    database = _connect(write=False)
    try:
        return _pilot_service().list_pilot_clients()
    finally:
        database.close()


def run_pilot_add(*, client_id: int, by: str = "humano") -> dict:
    database = _connect(write=True)
    try:
        return _pilot_service().add_client(client_id, actor=by)
    finally:
        database.close()


def run_pilot_remove(*, client_id: int, by: str = "humano") -> dict:
    database = _connect(write=True)
    try:
        return _pilot_service().remove_client(client_id, actor=by)
    finally:
        database.close()


def run_pilot_status() -> dict:
    database = _connect(write=False)
    try:
        return _pilot_service().status_summary()
    finally:
        database.close()


def run_drafts(*, limit: int = 100) -> list[dict]:
    database = _connect(write=False)
    try:
        return _pilot_service().list_outbox(limit=limit)
    finally:
        database.close()


def run_approve(*, message_id: int, by: str = "humano") -> dict:
    database = _connect(write=True)
    try:
        return _pilot_service().approve_message(message_id, actor=by)
    finally:
        database.close()


def run_discard(*, message_id: int, by: str = "humano") -> dict:
    database = _connect(write=True)
    try:
        return _pilot_service().discard_message(message_id, actor=by)
    finally:
        database.close()


def run_init_schema() -> dict:
    """Crea las tablas propias del agente con la conexión de escritura."""
    database = _connect(write=True)
    try:
        return {"estado": "ok"}
    finally:
        database.close()


def main(argv: list[str] | None = None) -> int:
    _load_config()
    _configure_logging()
    args = build_parser().parse_args(argv)
    try:
        return _run_command(args)
    except SystemExit as exc:
        logger.error("%s", exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        logger.exception("Fallo el agente comercial")
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def _run_command(args) -> int:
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
    elif args.command == "poll":
        payload = run_poll(
            limit=args.limit,
            max_pages=args.max_pages,
            dry_run=args.dry_run,
        )
    elif args.command == "send":
        payload = run_send(
            message_id=args.message_id,
            limit=args.limit,
            dry_run=args.dry_run,
        )
    elif args.command == "sync-status":
        payload = run_sync_status(limit=args.limit)
    elif args.command == "run":
        payload = run_cycle(limit=args.limit, dry_run=args.dry_run)
    elif args.command == "pause":
        try:
            payload = run_pause(
                conversation_id=args.conversation_id,
                by=args.by,
                note=args.note,
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    elif args.command == "resume":
        try:
            payload = run_resume(
                conversation_id=args.conversation_id, by=args.by
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    elif args.command == "escalations":
        payload = run_escalations(limit=args.limit)
    elif args.command == "metrics":
        payload = run_metrics(days=args.days)
    elif args.command == "agenda":
        payload = run_agenda(
            due_on=args.due_on,
            days=args.days,
            only_open=args.only_open,
            limit=args.limit,
        )
    elif args.command == "pilot-list":
        payload = run_pilot_list()
    elif args.command == "pilot-add":
        try:
            payload = run_pilot_add(
                client_id=args.client_id,
                by=args.by,
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    elif args.command == "pilot-remove":
        try:
            payload = run_pilot_remove(
                client_id=args.client_id,
                by=args.by,
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    elif args.command == "pilot-status":
        payload = run_pilot_status()
    elif args.command == "drafts":
        payload = run_drafts(limit=args.limit)
    elif args.command == "approve":
        try:
            payload = run_approve(
                message_id=args.message_id,
                by=args.by,
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    elif args.command == "discard":
        try:
            payload = run_discard(
                message_id=args.message_id,
                by=args.by,
            )
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    elif args.command == "init-schema":
        payload = run_init_schema()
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
