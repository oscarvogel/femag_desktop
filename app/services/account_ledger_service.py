from datetime import timedelta

from app.models.accounting import ClientAccountMovement
from app.models.budgets import Budget
from app.models.load_orders import BILLING_TIMINGS
from app.models.load_orders import LoadOrder, LoadOrderBudgetStatus
from app.models.masters import Client
from app.services.audit_service import AuditService
from app.services.budget_service import ANY_ADDRESS, BudgetService
from app.services.money import money_to_float, totals_from_persisted_items


class AccountLedgerService:
    DOCUMENTAL_AMOUNT = 0
    CURRENCY = "ARS"

    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()
        self.budget_service = BudgetService(current_user, self.audit_service)

    def correct_movement_date(
        self,
        movement: ClientAccountMovement,
        new_date,
        *,
        reason: str | None = None,
    ) -> ClientAccountMovement:
        """Corrige la fecha de un movimiento con trazabilidad en auditor?a."""
        from app.services.account_date_rules import validate_movement_date

        movement = ClientAccountMovement.get_by_id(movement.id)
        normalized_date = validate_movement_date(new_date)
        old_date = movement.movement_date
        if old_date == normalized_date:
            return movement
        with ClientAccountMovement._meta.database.atomic():
            movement.movement_date = normalized_date
            movement.save(
                only=[
                    ClientAccountMovement.movement_date,
                    ClientAccountMovement.updated_at,
                ]
            )
            self.audit_service.record(
                user=self.current_user,
                module="Cuenta corriente",
                action="corregir_fecha_movimiento",
                record_ref=f"ClientAccountMovement:{movement.id}",
                old_value={
                    "movement_date": old_date.isoformat() if old_date else None,
                    "client_id": movement.client_id,
                    "total_amount": movement.total_amount,
                },
                new_value={"movement_date": normalized_date.isoformat()},
                observation=reason,
            )
        return movement

    def generate_for_load_order(self, order: LoadOrder) -> list[ClientAccountMovement]:
        order = LoadOrder.get_by_id(order.id)
        movements = []
        for client, address in self.budget_service.billing_targets(order):
            for timing in BILLING_TIMINGS:
                movement = self._movement_for_client_timing(
                    order, client, timing, delivery_address=address
                )
                if movement is not None:
                    movements.append(movement)
        return movements

    def _movement_for_client_timing(
        self,
        order: LoadOrder,
        client: Client,
        timing: str,
        *,
        delivery_address=ANY_ADDRESS,
    ) -> ClientAccountMovement | None:
        """Registra el movimiento de una parte de facturacion, o nada si no hay.

        Hay un movimiento por presupuesto: un cliente con varios lugares de
        entrega en la orden tiene un movimiento por cada uno (#1009). La parte
        que se factura hoy vence al contado; la que queda pendiente vence con el
        plazo de pago del cliente. Si esa parte no tiene mercaderia no se genera
        nada, y por lo tanto tampoco un movimiento.
        """
        budget = self.budget_service.ensure_for_load_order_client(
            order, client, timing=timing, delivery_address=delivery_address
        )
        if budget is None:
            return None
        totals = self._load_order_totals_for_budget(order, budget)
        movement_date = order.date
        immediate = timing == Budget.TIMING_IMMEDIATE
        plazo = max(int(client.dias_plazo_pago or 0), 0)
        # El contado solo aplica cuando la orden esta partida: si no hay nada
        # pendiente, el cliente compra normal y su plazo de pago se respeta.
        if immediate and not self.budget_service.has_deferred_portion(order, client):
            due_date = movement_date + timedelta(days=plazo)
        elif immediate:
            due_date = movement_date
        else:
            due_date = movement_date + timedelta(days=plazo)
        movement_type = (
            ClientAccountMovement.TYPE_LOAD_ORDER_IMMEDIATE
            if immediate
            else ClientAccountMovement.TYPE_LOAD_ORDER_DEFERRED
        )
        movement, created = self._get_or_create_movement(
            order,
            budget,
            movement_type,
            {
                "amount": self.DOCUMENTAL_AMOUNT,
                "net_amount": totals["neto_subtotal"],
                "discount_amount": totals["descuento_importe"],
                "vat_amount": totals["iva_importe"],
                "total_amount": totals["total"],
                "currency": self.CURRENCY,
                "movement_date": movement_date,
                "due_date": due_date,
                "description": self._description(order, budget, totals),
                "created_by": self.current_user,
            },
        )
        if not created and (movement.budget_id is None or not movement.reference):
            movement.budget = budget
            movement.reference = budget.display_number
            movement.save(only=[ClientAccountMovement.budget, ClientAccountMovement.reference])
        if created:
            self._update_budget_status(order, client, timing)
            self._record("generar", movement)
        return movement

    def generate_for_budget(
        self, order: LoadOrder, budget: Budget
    ) -> tuple[ClientAccountMovement, bool]:
        """Registra el movimiento de un presupuesto concreto de la orden.

        La emisión normal recorre los destinos actuales de la orden. Cuando un
        presupuesto quedó huérfano (por ejemplo, porque se editó la orden y se
        quitó ese cliente después de imprimirlo), volver a emitir desde los
        destinos no lo registra nunca. La reparación tiene que escribir
        exactamente el documento que detectó, no otro: por eso este método usa
        el presupuesto persistido como fuente de verdad.

        Devuelve ``(movimiento, creado)``. Es idempotente: si el movimiento ya
        existe no lo duplica.
        """
        order = LoadOrder.get_by_id(order.id)
        budget = Budget.get_by_id(budget.id)
        if budget.load_order_id != order.id:
            raise ValueError(
                f"El presupuesto {budget.display_number} no pertenece a la "
                f"OC-{order.order_number:06d}."
            )
        if budget.origin != Budget.ORIGIN_LOAD_ORDER:
            raise ValueError(
                f"El presupuesto {budget.display_number} no fue emitido desde una orden de carga."
            )
        client = budget.client
        timing = budget.timing
        items = list(budget.items)
        totals = totals_from_persisted_items(items)
        totales = {
            "neto_subtotal": money_to_float(totals.net_amount),
            "descuento_importe": money_to_float(totals.discount_amount),
            "iva_importe": money_to_float(totals.vat_amount),
            "total": money_to_float(totals.total_amount),
        }
        movement_date = order.date
        immediate = timing == Budget.TIMING_IMMEDIATE
        plazo = max(int(client.dias_plazo_pago or 0), 0)
        if immediate and not self.budget_service.has_deferred_portion(order, client):
            due_date = movement_date + timedelta(days=plazo)
        elif immediate:
            due_date = movement_date
        else:
            due_date = movement_date + timedelta(days=plazo)
        movement_type = (
            ClientAccountMovement.TYPE_LOAD_ORDER_IMMEDIATE
            if immediate
            else ClientAccountMovement.TYPE_LOAD_ORDER_DEFERRED
        )
        movement, created = self._get_or_create_movement(
            order,
            budget,
            movement_type,
            {
                "amount": self.DOCUMENTAL_AMOUNT,
                "net_amount": totales["neto_subtotal"],
                "discount_amount": totales["descuento_importe"],
                "vat_amount": totales["iva_importe"],
                "total_amount": totales["total"],
                "currency": self.CURRENCY,
                "movement_date": movement_date,
                "due_date": due_date,
                "description": self._description(order, budget, totales),
                "created_by": self.current_user,
            },
        )
        if created:
            self._update_budget_status(order, client, timing)
            self._record("generar", movement)
        return movement, created

    def reverse_for_load_order(self, order: LoadOrder) -> list[ClientAccountMovement]:
        order = LoadOrder.get_by_id(order.id)
        reversals = []
        # Se revierten las dos partes: dejar la deuda pendiente sin reverso
        # huerfanaria el movimiento diferido al anular la orden.
        originals = ClientAccountMovement.select().where(
            ClientAccountMovement.load_order == order,
            ClientAccountMovement.movement_type.in_(
                (
                    ClientAccountMovement.TYPE_LOAD_ORDER_IMMEDIATE,
                    ClientAccountMovement.TYPE_LOAD_ORDER_DEFERRED,
                )
            ),
            ClientAccountMovement.is_reversal == False,  # noqa: E712
        )
        for original in originals:
            if original.movement_type == ClientAccountMovement.TYPE_LOAD_ORDER_DEFERRED:
                reversal_type = ClientAccountMovement.TYPE_LOAD_ORDER_DEFERRED_REVERSAL
            else:
                reversal_type = ClientAccountMovement.TYPE_LOAD_ORDER_IMMEDIATE_REVERSAL
            reversal, created = ClientAccountMovement.get_or_create(
                load_order=order,
                client=original.client,
                movement_type=reversal_type,
                is_reversal=True,
                reverses=original,
                defaults={
                    "budget": original.budget,
                    "amount": -original.amount,
                    "net_amount": -original.net_amount,
                    "discount_amount": -original.discount_amount,
                    "vat_amount": -original.vat_amount,
                    "total_amount": -original.total_amount,
                    "currency": original.currency,
                    "movement_date": original.movement_date,
                    "due_date": original.due_date,
                    "description": f"Reverso {original.description}",
                    "source_ref": original.source_ref,
                    "reference": original.reference,
                    "created_by": self.current_user,
                },
            )
            reversals.append(reversal)
            if created:
                self._record("revertir", reversal)
        return reversals

    def _get_or_create_movement(
        self,
        order: LoadOrder,
        budget: Budget,
        movement_type: str,
        defaults: dict,
    ) -> tuple[ClientAccountMovement, bool]:
        """Movimiento original del presupuesto; lo crea si no existe.

        Se busca por el presupuesto, que es la clave del indice unico
        (``source_ref``): un cliente con varios lugares de entrega tiene un
        movimiento por cada presupuesto (#1009). Los movimientos viejos se
        grabaron con ``source_ref = LoadOrder:<id>`` y a veces sin presupuesto;
        se reconocen por orden, cliente y tipo para no duplicarlos.
        """
        source_ref = f"Budget:{budget.id}"
        base = (
            (ClientAccountMovement.client == budget.client_id)
            & (ClientAccountMovement.movement_type == movement_type)
            & (ClientAccountMovement.is_reversal == False)  # noqa: E712
        )
        movement = ClientAccountMovement.get_or_none(
            base & (ClientAccountMovement.source_ref == source_ref)
        )
        if movement is not None:
            return movement, False
        legacy = list(
            ClientAccountMovement.select()
            .where(
                base
                & (ClientAccountMovement.load_order == order)
                & (
                    (ClientAccountMovement.budget == budget)
                    | (ClientAccountMovement.budget.is_null(True))
                )
            )
            .order_by(ClientAccountMovement.id)
        )
        if legacy:
            # El que ya apunta a este presupuesto gana sobre uno sin presupuesto.
            legacy.sort(key=lambda movement: movement.budget_id is None)
            return legacy[0], False
        movement = ClientAccountMovement.create(
            load_order=order,
            client=budget.client,
            movement_type=movement_type,
            is_reversal=False,
            budget=budget,
            source_ref=source_ref,
            reference=budget.display_number,
            **defaults,
        )
        return movement, True

    def _load_order_totals_for_budget(self, order: LoadOrder, budget: Budget) -> dict:
        """Totales del renglón tomados del presupuesto ya emitido.

        Antes se recalculaban con un ``SUM`` en SQL sobre los renglones de la
        orden, por lo que la cuenta corriente podía persistir un importe
        distinto del presupuesto impreso si la orden cambiaba después. Ahora la
        cuenta corriente usa el presupuesto como única fuente, de modo que lo
        cobrado sea exactamente lo impreso.
        """
        items = list(budget.items)
        if not items:
            totals = self.budget_service.totals_for_order_rows(
                order,
                budget.client,
                timing=budget.timing,
                delivery_address=budget.delivery_address,
            )
        else:
            totals = totals_from_persisted_items(items)
        return {
            "neto_subtotal": money_to_float(totals.net_amount),
            "descuento_importe": money_to_float(totals.discount_amount),
            "iva_importe": money_to_float(totals.vat_amount),
            "total": money_to_float(totals.total_amount),
        }

    def _update_budget_status(
        self,
        order: LoadOrder,
        client: Client,
        timing: str = Budget.TIMING_IMMEDIATE,
    ) -> None:
        LoadOrderBudgetStatus.get_or_create(
            order=order,
            client=client,
            timing=timing,
            defaults={"status": LoadOrderBudgetStatus.STATUS_APPLIED},
        )
        updated = LoadOrderBudgetStatus.update(
            status=LoadOrderBudgetStatus.STATUS_APPLIED
        ).where(
            (LoadOrderBudgetStatus.order == order)
            & (LoadOrderBudgetStatus.client == client)
            & (LoadOrderBudgetStatus.timing == timing)
        )
        updated.execute()
        self.audit_service.record(
            user=self.current_user,
            module="Cuenta corriente",
            action="aplicar_presupuesto",
            record_ref=f"LoadOrderBudgetStatus:{order.id}:{client.id}",
            new_value={
                "order_id": order.id,
                "client_id": client.id,
                "timing": timing,
                "status": LoadOrderBudgetStatus.STATUS_APPLIED,
            },
        )

    def _clients_for_order(self, order: LoadOrder) -> list[Client]:
        clients: list[Client] = []
        client_ids = set()
        for destination in order.destinations.order_by():
            if destination.client.id not in client_ids:
                clients.append(destination.client)
                client_ids.add(destination.client.id)
        if not clients and order.client is not None:
            clients.append(order.client)
        return clients

    def _description(self, order: LoadOrder, budget, totals: dict | None = None) -> str:
        prefix = f"Presupuesto {budget.display_number} / OC-{order.order_number:06d}"
        if budget.timing == Budget.TIMING_DEFERRED:
            prefix = f"{prefix} (parte a facturar despues)"
        if totals and totals["total"]:
            return (
                f"{prefix} - Neto ${totals['total']:,.2f} (neto ${totals['neto_subtotal']:,.2f}, "
                f"desc. ${totals['descuento_importe']:,.2f}, IVA ${totals['iva_importe']:,.2f})"
            )
        return f"{prefix} - movimiento documental sin importe comercial"

    def _source_ref(self, order: LoadOrder) -> str:
        return f"LoadOrder:{order.id}"

    def _record(self, action: str, movement: ClientAccountMovement) -> None:
        self.audit_service.record(
            user=self.current_user,
            module="Cuenta corriente",
            action=action,
            record_ref=f"ClientAccountMovement:{movement.id}",
            new_value={
                "client_id": movement.client.id,
                "load_order_id": movement.load_order.id,
                "budget_id": movement.budget_id,
                "reference": movement.reference,
                "movement_type": movement.movement_type,
                "amount": movement.amount,
                "net_amount": movement.net_amount,
                "discount_amount": movement.discount_amount,
                "vat_amount": movement.vat_amount,
                "total_amount": movement.total_amount,
                "movement_date": movement.movement_date.isoformat() if movement.movement_date else None,
                "due_date": movement.due_date.isoformat() if movement.due_date else None,
                "source_ref": movement.source_ref,
            },
        )
