from collections import Counter
from datetime import date, timedelta

from app.config.database import database_proxy
from app.models.budgets import Budget, BudgetItem
from app.models.load_orders import (
    BILLING_TIMINGS,
    LoadOrder,
    LoadOrderDestination,
    LoadOrderProduct,
)
from app.models.masters import Client, ClientAddress, Product
from app.models.system import NumberSequence
from app.services.audit_service import AuditService
from app.services.budget_stock_service import BudgetStockService, BudgetStockShortfallError
from app.services.client_service import ClientService
from app.services.money import (
    BudgetTotals,
    LineAmounts,
    assert_totals_match_items,
    compute_line_amounts,
    compute_totals,
    money_to_float,
    quantize_money,
    totals_from_persisted_items,
    to_decimal,
)


#: Marca de "lugar de entrega no indicado": se resuelve con los destinos de la
#: orden. ``None`` no sirve para eso porque es un valor real: el presupuesto
#: heredado que agrupa todos los destinos del cliente.
ANY_ADDRESS = object()


class BudgetService:
    CURRENCY = "ARS"

    def __init__(self, current_user: str, audit_service: AuditService | None = None):
        self.current_user = current_user
        self.audit_service = audit_service or AuditService()
        self.stock = BudgetStockService(current_user, audit_service=self.audit_service)

    def _next_budget_number(self) -> int:
        sequence, _ = NumberSequence.get_or_create(
            name="budget", defaults={"current_number": 0}
        )
        sequence.current_number += 1
        sequence.save()
        return sequence.current_number

    def ensure_for_load_order(self, order: LoadOrder) -> list[Budget]:
        """Emite los presupuestos de cada destino, uno por parte de facturacion.

        Un destino es un cliente en un lugar de entrega (#1009): un distribuidor
        con tres direcciones en la misma orden tiene tres presupuestos, cada uno
        con su mercaderia y su sobre. Una orden puede repartir la cantidad de un
        renglon entre la parte que se factura al contado y la que queda
        pendiente, asi que cada destino puede tener hasta dos presupuestos.
        Devuelve solo los que se emitieron: si un renglon esta totalmente
        diferido no hay nada que facture hoy.
        """
        order = LoadOrder.get_by_id(order.id)
        budgets = []
        for client, address in self.billing_targets(order):
            for timing in BILLING_TIMINGS:
                budget = self.ensure_for_load_order_client(
                    order, client, timing=timing, delivery_address=address
                )
                if budget is not None:
                    budgets.append(budget)
        return budgets

    def billing_targets(
        self, order: LoadOrder
    ) -> list[tuple[Client, ClientAddress | None]]:
        """Destinos que llevan presupuesto propio, en el orden de la orden.

        Cada par es ``(cliente, lugar de entrega)``. El lugar es ``None`` en dos
        casos heredados que se siguen leyendo como antes de #1009:

        - la orden vieja sin destinos, con cliente en la cabecera;
        - un presupuesto ya emitido que agrupa todos los destinos de un cliente
          en una orden que ya no se puede editar. No se reescribe un documento
          emitido: ese cliente sigue con un solo presupuesto.

        En una orden pendiente, un presupuesto agrupado heredado lo adopta el
        primer destino del cliente al emitirse (ver
        :meth:`ensure_for_load_order_client`).
        """
        grouped_clients: set[int] = set()
        if not order.is_unissued:
            grouped_clients = {
                budget.client_id
                for budget in Budget.select(Budget.client).where(
                    (Budget.load_order == order)
                    & (Budget.origin == Budget.ORIGIN_LOAD_ORDER)
                    & (Budget.delivery_address.is_null(True))
                )
            }
        targets: list[tuple[Client, ClientAddress | None]] = []
        seen: set[tuple[int, int | None]] = set()
        for destination in order.destinations.order_by(LoadOrderDestination.sequence):
            if destination.client_id in grouped_clients:
                key = (destination.client_id, None)
                address = None
            else:
                key = (destination.client_id, destination.delivery_address_id)
                address = destination.delivery_address
            if key not in seen:
                seen.add(key)
                targets.append((destination.client, address))
        if not targets and order.client_id is not None:
            targets.append((order.client, None))
        return targets

    def _resolve_address(self, order: LoadOrder, client: Client, delivery_address):
        """Lugar de entrega indicado, o el unico que el cliente tiene en la orden."""
        if delivery_address is not ANY_ADDRESS:
            return delivery_address
        addresses = [
            address
            for target_client, address in self.billing_targets(order)
            if target_client.id == client.id
        ]
        if len(addresses) > 1:
            raise ValueError(
                f"{client.name} tiene {len(addresses)} lugares de entrega en la "
                f"OC-{order.order_number:06d}: hay un presupuesto por cada uno."
            )
        return addresses[0] if addresses else None

    @staticmethod
    def _existing_budget(
        order: LoadOrder, client: Client, address: ClientAddress | None, timing: str
    ) -> Budget | None:
        query = Budget.select().where(
            (Budget.load_order == order)
            & (Budget.client == client)
            & (Budget.origin == Budget.ORIGIN_LOAD_ORDER)
            & (Budget.timing == timing)
        )
        if address is None:
            query = query.where(Budget.delivery_address.is_null(True))
        else:
            query = query.where(Budget.delivery_address == address)
        return query.first()

    def find_stale_load_order_budgets(self, order: LoadOrder | None = None) -> list[Budget]:
        """Presupuestos activos de clientes que ya no tienen mercadería en la orden."""
        query = Budget.select().where(
            (Budget.origin == Budget.ORIGIN_LOAD_ORDER)
            & (Budget.status == Budget.STATUS_ACTIVE)
            & (Budget.load_order.is_null(False))
        )
        if order is not None:
            query = query.where(Budget.load_order == order)
        stale = []
        for budget in query.order_by(Budget.load_order_id, Budget.id):
            if self._budget_is_stale(budget):
                stale.append(budget)
        return stale

    def _budget_is_stale(self, budget: Budget) -> bool:
        """El presupuesto ya no tiene destino en su orden.

        Sin lugar de entrega (heredado) alcanza con que el cliente siga en la
        orden; con lugar de entrega, tiene que seguir ese mismo destino.
        """
        order = budget.load_order
        clients = {client.id for client in self._clients_for_order(order)}
        if budget.client_id not in clients:
            return True
        if budget.delivery_address_id is None:
            return False
        keys = {
            (destination.client_id, destination.delivery_address_id)
            for destination in order.destinations
        }
        return (budget.client_id, budget.delivery_address_id) not in keys

    def annul_stale_load_order_budgets(
        self,
        order: LoadOrder,
        *,
        allow_issued: bool = False,
    ) -> list[Budget]:
        """Anula los presupuestos de clientes que se quitaron de la orden.

        Sólo actúa sobre órdenes pendientes (o con ``allow_issued`` explícito
        para una reparación manual) y nunca toca un presupuesto con movimiento
        contable o estado de aplicación. No borra: anula y deja auditoría.
        """
        from app.models.load_orders import LoadOrderBudgetStatus

        order = LoadOrder.get_by_id(order.id)
        if not allow_issued and not order.is_unissued:
            return []
        stale = []
        for budget in self.find_stale_load_order_budgets(order):
            if budget.account_movements.exists():
                continue
            applied = (
                LoadOrderBudgetStatus.select()
                .where(
                    (LoadOrderBudgetStatus.order == order)
                    & (LoadOrderBudgetStatus.client == budget.client)
                    & (LoadOrderBudgetStatus.timing == budget.timing)
                    & (
                        LoadOrderBudgetStatus.status
                        == LoadOrderBudgetStatus.STATUS_APPLIED
                    )
                )
                .exists()
            )
            if applied:
                continue
            note = (
                "Anulado automáticamente: el cliente ya no tiene mercadería en la orden."
            )
            budget.observations = (
                f"{budget.observations} / {note}" if budget.observations else note
            )
            budget.status = Budget.STATUS_ANNULLED
            budget.save()
            self._record("anular_cliente_sin_mercaderia", budget, reason=note)
            stale.append(budget)
        return stale

    def _observations_for_order_client(
        self,
        order: LoadOrder,
        client: Client,
        timing: str = Budget.TIMING_IMMEDIATE,
        delivery_address: ClientAddress | None = None,
    ) -> str | None:
        """Condiciones comerciales del destino dentro de la orden.

        Une las observaciones de los destinos de ese cliente (solo el del lugar
        de entrega, si se indica) y, como respaldo, las observaciones de sus
        renglones, sin duplicados, para que el PDF separado conserve la
        información comercial que antes mostraba el presupuesto combinado.
        """
        seen: list[str] = []

        def _remember(value: str | None) -> None:
            cleaned = (value or "").strip()
            if cleaned and cleaned not in seen:
                seen.append(cleaned)

        for destination in order.destinations.order_by(LoadOrderDestination.sequence):
            if destination.client_id != client.id:
                continue
            if (
                delivery_address is not None
                and destination.delivery_address_id != delivery_address.id
            ):
                continue
            _remember(destination.observations)
        for row in self._load_order_rows_for_client(order, client, delivery_address):
            _remember(row.observations)
        base = " / ".join(seen) if seen else None
        if timing == Budget.TIMING_DEFERRED:
            marca = f"Parte a facturar despues de la OC-{order.order_number:06d}."
            base = f"{base} / {marca}" if base else marca
        return base

    @staticmethod
    def _salesperson_for_order_client(
        order: LoadOrder, client: Client, delivery_address: ClientAddress | None = None
    ):
        """Vendedor snapshot del destino; fallback al actual en operaciones legacy."""
        query = LoadOrderDestination.select().where(
            (LoadOrderDestination.order == order)
            & (LoadOrderDestination.client == client)
        )
        if delivery_address is not None:
            query = query.where(LoadOrderDestination.delivery_address == delivery_address)
        destination = query.order_by(LoadOrderDestination.sequence).first()
        if destination is not None and destination.salesperson_id is not None:
            return destination.salesperson
        return client.salesperson

    def ensure_for_load_order_client(
        self,
        order: LoadOrder,
        client: Client,
        *,
        timing: str = Budget.TIMING_IMMEDIATE,
        delivery_address=ANY_ADDRESS,
    ) -> Budget | None:
        """Emite, o devuelve, el presupuesto de una parte de facturacion del destino.

        El destino es el cliente en ``delivery_address``. Sin indicarlo se usa el
        unico lugar de entrega del cliente en la orden; si tiene varios, hay que
        decir cual (#1009). ``None`` es el presupuesto heredado que agrupa todos
        los destinos del cliente.

        Devuelve ``None`` cuando esa parte no tiene mercaderia: un renglon
        totalmente diferido no genera presupuesto de la parte facturada hoy.
        """
        order = LoadOrder.get_by_id(order.id)
        client = Client.get_by_id(client.id)
        address = self._resolve_address(order, client, delivery_address)
        existing = self._existing_budget(order, client, address, timing)
        rows = self._load_order_rows_for_client(order, client, address)
        if not rows:
            raise ValueError("El cliente no tiene mercadería en la orden de carga.")

        if existing is None and address is not None and order.is_unissued:
            # Presupuesto heredado que agrupaba todos los destinos del cliente
            # (antes de #1009): mientras la orden se puede editar, lo adopta el
            # primer destino, conserva su numero y se rehace con su mercaderia.
            # Los demas destinos reciben numeros nuevos.
            grouped = self._existing_budget(order, client, None, timing)
            if grouped is not None:
                grouped.delivery_address = address
                grouped.save(only=[Budget.delivery_address])
                self._record("asignar_lugar_de_entrega", grouped)
                existing = grouped

        if existing is not None:
            if self._budget_matches_order(existing, rows, timing):
                backfill = self._observations_for_order_client(
                    order, client, timing, address
                )
                if backfill and not (existing.observations or "").strip():
                    existing.observations = backfill
                    existing.save(only=[Budget.observations])
                return existing
            # El documento no refleja la mercaderia actual. Mientras la orden se
            # puede editar se rehace con el mismo numero; una vez emitida no se
            # toca, porque la orden tampoco cambia mas y no se puede avisar.
            if not order.is_unissued:
                raise ValueError(
                    f"El presupuesto {existing.display_number} no coincide con la mercaderia "
                    f"de la OC-{order.order_number:06d}. No se puede emitir con el presupuesto "
                    "desactualizado: vuelva a imprimir el presupuesto para actualizarlo o "
                    "corrija la mercaderia de la orden. Si la orden ya estaba emitida, anule la "
                    "orden y genere una nueva."
                )
            self._regenerate_from_order(existing, order, rows, timing)
            return existing

        # Los importes de cada renglón se recalculan con la rutina monetaria
        # única y se persisten a partir de ese mismo resultado. Los totales de
        # cabecera se derivan de esos renglones, nunca de otra suma: por
        # construcción, SUM(renglones) == total general.
        lines = []
        for row in rows:
            for amounts in self._line_amounts_for_timing(row, timing):
                lines.append((row, amounts))
        if not lines:
            return None
        totals = compute_totals(amounts for _row, amounts in lines)

        with database_proxy.atomic():
            budget = Budget.create(
                budget_number=self._next_budget_number(),
                client=client,
                load_order=order,
                delivery_address=address,
                salesperson=self._salesperson_for_order_client(order, client, address),
                origin=Budget.ORIGIN_LOAD_ORDER,
                timing=timing,
                issue_date=order.date,
                observations=self._observations_for_order_client(
                    order, client, timing, address
                ),
                net_amount=money_to_float(totals.net_amount),
                discount_amount=money_to_float(totals.discount_amount),
                vat_amount=money_to_float(totals.vat_amount),
                total_amount=money_to_float(totals.total_amount),
                created_by=self.current_user,
            )
            for row, amounts in lines:
                BudgetItem.create(
                    budget=budget,
                    product=row.product,
                    source_order_product=row,
                    quantity=money_to_float(amounts.quantity),
                    unit=str(row.unit or ""),
                    unit_price=money_to_float(amounts.unit_price),
                    discount_percentage=money_to_float(amounts.discount_percentage),
                    net_subtotal=money_to_float(amounts.net_subtotal),
                    discount_amount=money_to_float(amounts.discount_amount),
                    net_taxable=money_to_float(amounts.net_taxable),
                    vat_percentage=money_to_float(amounts.vat_percentage),
                    vat_amount=money_to_float(amounts.vat_amount),
                    total=money_to_float(amounts.total),
                    observations=row.observations,
                )
            self._record("crear_desde_orden", budget)
        self.assert_monetary_integrity(budget)
        return budget

    def create_manual(
        self,
        *,
        client: Client,
        items: list[dict],
        issue_date: date | None = None,
        observations: str | None = None,
        stock_override_reason: str = "",
    ) -> Budget:
        """Crea un presupuesto manual y descuenta el stock de la mercaderia (#734).

        El presupuesto manual es la segunda puerta por la que la mercaderia sale
        de la planta, despues del despacho de la orden de carga. Por eso
        descuenta stock: si no, la mercaderia se va sin dejar rastro en el libro
        y el aviso de faltante de #732 no la ve.

        Si la mercaderia no alcanza, no se crea el presupuesto en silencio: se
        levanta :class:`BudgetStockShortfallError` con el detalle del faltante.
        La pantalla lo muestra y pide un motivo; con ese motivo se vuelve a llamar
        con ``stock_override_reason``, y la decision queda asentada en la
        auditoria y en los movimientos del libro.

        El descuento va en la misma transaccion que el documento y la deuda: si
        el movimiento fallara, no puede quedar un presupuesto emitido con mercaderia
        que no salio.
        """
        client = Client.get_by_id(client.id)
        ClientService.ensure_active(client)
        from app.models.accounting import ClientAccountMovement

        client = Client.get_by_id(client.id)
        normalized_items = [self._normalize_manual_item(item) for item in items]
        if not normalized_items:
            raise ValueError("El presupuesto debe tener al menos un producto.")
        totals = self._totals_from_normalized_items(normalized_items)
        movement_date = issue_date or date.today()
        due_date = movement_date + timedelta(days=max(int(client.dias_plazo_pago or 0), 0))

        # El faltante se calcula antes de crear nada: sin motivo, el presupuesto
        # no se crea, y con motivo el descuento va en la misma transaccion que el
        # documento.
        plan = self.stock.plan(normalized_items)
        faltantes = self.stock.shortfall(plan)
        motivo = (stock_override_reason or "").strip()
        if faltantes and not motivo:
            detalle = "; ".join(faltante.describe() for faltante in faltantes)
            raise BudgetStockShortfallError(
                f"No hay stock suficiente para crear el presupuesto: {detalle}",
                faltantes=faltantes,
            )

        with database_proxy.atomic():
            budget = Budget.create(
                budget_number=self._next_budget_number(),
                client=client,
                load_order=None,
                salesperson=client.salesperson,
                origin=Budget.ORIGIN_MANUAL,
                issue_date=movement_date,
                observations=observations,
                net_amount=money_to_float(totals.net_amount),
                discount_amount=money_to_float(totals.discount_amount),
                vat_amount=money_to_float(totals.vat_amount),
                total_amount=money_to_float(totals.total_amount),
                created_by=self.current_user,
            )
            for item in normalized_items:
                BudgetItem.create(budget=budget, **item)
            movement = ClientAccountMovement.create(
                client=client,
                load_order=None,
                budget=budget,
                payment=None,
                movement_type=ClientAccountMovement.TYPE_BUDGET_MANUAL,
                amount=0,
                net_amount=budget.net_amount,
                discount_amount=budget.discount_amount,
                vat_amount=budget.vat_amount,
                total_amount=budget.total_amount,
                currency=self.CURRENCY,
                movement_date=movement_date,
                due_date=due_date,
                description=f"Presupuesto {budget.display_number} - mercadería",
                observations=observations,
                source_ref=f"Budget:{budget.id}",
                reference=budget.display_number,
                is_reversal=False,
                created_by=self.current_user,
            )
            self.stock.register(budget, plan, override_reason=motivo)
            self._record("crear_manual", budget, movement=movement)
        self.assert_monetary_integrity(budget)
        return budget

    def annul_manual(self, budget: Budget, *, reason: str | None = None) -> Budget:
        from app.models.accounting import ClientAccountMovement

        budget = Budget.get_by_id(budget.id)
        if budget.origin != Budget.ORIGIN_MANUAL:
            raise ValueError("Solo los presupuestos manuales se anulan con este flujo.")
        if budget.status == Budget.STATUS_ANNULLED:
            return budget
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("Debe indicar el motivo de la anulación.")
        original = ClientAccountMovement.get_or_none(
            (ClientAccountMovement.budget == budget)
            & (ClientAccountMovement.movement_type == ClientAccountMovement.TYPE_BUDGET_MANUAL)
            & (ClientAccountMovement.is_reversal == False)  # noqa: E712
        )
        if original is None:
            raise ValueError("No se encontró el movimiento original del presupuesto.")

        with database_proxy.atomic():
            ClientAccountMovement.get_or_create(
                client=budget.client,
                budget=budget,
                movement_type=ClientAccountMovement.TYPE_BUDGET_MANUAL_REVERSAL,
                is_reversal=True,
                defaults={
                    "load_order": None,
                    "amount": -original.amount,
                    "net_amount": -original.net_amount,
                    "discount_amount": -original.discount_amount,
                    "vat_amount": -original.vat_amount,
                    "total_amount": -original.total_amount,
                    "currency": original.currency,
                    "movement_date": date.today(),
                    "due_date": original.due_date,
                    "description": f"Anulación {budget.display_number}",
                    "observations": budget.observations,
                    "source_ref": f"Budget:{budget.id}",
                    "reference": budget.display_number,
                    "reverses": original,
                    "created_by": self.current_user,
                },
            )
            budget.status = Budget.STATUS_ANNULLED
            budget.save(only=[Budget.status])
            # Anular un presupuesto manual devuelve la mercaderia: si no vuelve
            # al deposito, el libro descuenta una salida que no existio. No borra
            # nada: deja el movimiento de salida y su contrario, con el motivo.
            self.stock.reverse(
                budget,
                reason=f"Anulación del presupuesto {budget.display_number}: {reason}",
            )
            self._record("anular_manual", budget, reason=reason)
        return budget

    def _load_order_rows_for_client(
        self,
        order: LoadOrder,
        client: Client,
        delivery_address: ClientAddress | None = None,
    ) -> list[LoadOrderProduct]:
        """Renglones del cliente en la orden; solo los de un lugar, si se indica."""
        query = (
            LoadOrderProduct.select(LoadOrderProduct)
            .join(LoadOrderDestination, on=LoadOrderProduct.destination)
            .where(
                (LoadOrderProduct.order == order)
                & (LoadOrderDestination.client == client)
            )
        )
        if delivery_address is not None:
            query = query.where(LoadOrderDestination.delivery_address == delivery_address)
        rows = list(query.order_by(LoadOrderProduct.id))
        if rows:
            return rows
        if delivery_address is None and order.client_id == client.id:
            return list(
                LoadOrderProduct.select()
                .where(
                    (LoadOrderProduct.order == order)
                    & (LoadOrderProduct.destination.is_null(True))
                )
                .order_by(LoadOrderProduct.id)
            )
        return []

    def _clients_for_order(self, order: LoadOrder) -> list[Client]:
        clients = []
        seen = set()
        for destination in order.destinations.order_by(LoadOrderDestination.sequence):
            if destination.client_id not in seen:
                clients.append(destination.client)
                seen.add(destination.client_id)
        if not clients and order.client_id is not None:
            clients.append(order.client)
        return clients

    def _line_amounts_from_order_row(self, row: LoadOrderProduct) -> list[LineAmounts]:
        """Recalcula los importes de un renglón de orden con la rutina única.

        Se usan cantidad, precio, descuento e IVA del renglón y se recalcula el
        resto, de modo que el presupuesto no herede totales calculados con
        otra aritmética. Un renglón con segundo precio devuelve un importe por
        tramo, que es lo que después se persiste como dos renglones.
        """
        return [
            compute_line_amounts(
                quantity=cantidad,
                unit_price=precio,
                discount_percentage=row.descuento_porcentaje,
                vat_percentage=row.iva_porcentaje,
            )
            for cantidad, precio in row.tramos_precio()
            if cantidad > 0
        ]

    def _budget_matches_order(
        self, budget: Budget, rows: list[LoadOrderProduct], timing: str
    ) -> bool:
        """Si el detalle del presupuesto sigue siendo el de la orden.

        Se comparan producto, cantidad e importe de cada renglon, no el id del
        renglon de origen. Ese id es un detalle de implementacion que se pierde
        en cada edicion de la orden: ``_replace_destinations`` borra y recrea
        los renglones, y el vinculo del item queda en NULL por ``SET NULL``. Con
        la mercaderia intacta, comparar por id daba "no coincide" y la emision
        se caia (#726).
        """
        expected = Counter()
        for row in rows:
            for amounts in self._line_amounts_for_timing(row, timing):
                expected[self._merchandise_key(row.product_id, amounts.quantity, amounts.total)] += 1
        actual = Counter()
        for item in budget.items:
            actual[self._merchandise_key(item.product_id, item.quantity, item.total)] += 1
        return expected == actual

    @staticmethod
    def _merchandise_key(product_id, quantity, total) -> tuple:
        """Clave de un renglon de mercaderia, independiente del renglon de origen."""
        return (
            product_id,
            quantize_money(quantity),
            quantize_money(total),
        )

    def _regenerate_from_order(
        self,
        budget: Budget,
        order: LoadOrder,
        rows: list[LoadOrderProduct],
        timing: str,
    ) -> None:
        """Rehace el detalle de un presupuesto con la mercaderia actual.

        Solo se usa con la orden pendiente, donde todavia no se mando nada y el
        numero del presupuesto se conserva. Si la parte quedo sin mercaderia, el
        documento se anula en vez de quedar vacio.
        """
        BudgetItem.delete().where(BudgetItem.budget == budget).execute()
        lines = []
        for row in rows:
            for amounts in self._line_amounts_for_timing(row, timing):
                lines.append((row, amounts))
        if not lines:
            budget.status = Budget.STATUS_ANNULLED
            budget.net_amount = 0.0
            budget.discount_amount = 0.0
            budget.vat_amount = 0.0
            budget.total_amount = 0.0
            budget.observations = self._observations_for_order_client(
                order, budget.client, timing, budget.delivery_address
            )
            budget.save()
            self._record("anular_parte_sin_mercaderia", budget)
            return

        totals = compute_totals(amounts for _row, amounts in lines)
        budget.net_amount = money_to_float(totals.net_amount)
        budget.discount_amount = money_to_float(totals.discount_amount)
        budget.vat_amount = money_to_float(totals.vat_amount)
        budget.total_amount = money_to_float(totals.total_amount)
        budget.status = Budget.STATUS_ACTIVE
        budget.observations = self._observations_for_order_client(
            order, budget.client, timing, budget.delivery_address
        )
        budget.save()
        for row, amounts in lines:
            BudgetItem.create(
                budget=budget,
                product=row.product,
                source_order_product=row,
                quantity=money_to_float(amounts.quantity),
                unit=str(row.unit or ""),
                unit_price=money_to_float(amounts.unit_price),
                discount_percentage=money_to_float(amounts.discount_percentage),
                net_subtotal=money_to_float(amounts.net_subtotal),
                discount_amount=money_to_float(amounts.discount_amount),
                net_taxable=money_to_float(amounts.net_taxable),
                vat_percentage=money_to_float(amounts.vat_percentage),
                vat_amount=money_to_float(amounts.vat_amount),
                total=money_to_float(amounts.total),
                observations=row.observations,
            )
        self.assert_monetary_integrity(budget)
        self._record("recalcular_desde_orden", budget)

    def has_deferred_portion(self, order: LoadOrder, client: Client) -> bool:
        """True si a ese cliente le queda mercaderia para facturar despues.

        Sin esto no se podria distinguir una orden sin reparto, que se factura
        entera de una vez y sigue el plazo de pago del cliente, de una orden
        partida, donde la parte de hoy es al contado.
        """
        return any(
            row.cantidad_facturacion_diferida > 0
            for row in self._load_order_rows_for_client(order, client)
        )

    def _line_amounts_for_timing(
        self, row: LoadOrderProduct, timing: str
    ) -> list[LineAmounts]:
        """Recalcula los importes de una de las partes de un renglón.

        Las dos partes del reparto comparten el precio, el descuento y el IVA del
        renglón, así que repartir la cantidad reparte también el subtotal, el
        descuento y el IVA, y las dos partes suman exactamente el renglón.

        Con segundo precio no hay reparto de facturación: la línea completa va
        a la parte inmediata y devuelve un importe por tramo. La combinación de
        las dos cosas está prohibida desde la validación del servicio.
        """
        if row.tiene_segundo_precio:
            if timing == Budget.TIMING_DEFERRED:
                return []
            return [
                compute_line_amounts(
                    quantity=cantidad,
                    unit_price=precio,
                    discount_percentage=row.descuento_porcentaje,
                    vat_percentage=row.iva_porcentaje,
                )
                for cantidad, precio in row.tramos_precio()
                if cantidad > 0
            ]
        if timing == Budget.TIMING_DEFERRED:
            cantidad = row.cantidad_facturacion_diferida
        else:
            cantidad = row.cantidad_facturacion_inmediata
        if cantidad <= 0:
            return []
        return [
            compute_line_amounts(
                quantity=cantidad,
                unit_price=row.precio_neto_unitario,
                discount_percentage=row.descuento_porcentaje,
                vat_percentage=row.iva_porcentaje,
            )
        ]

    def totals_for_order_rows(
        self,
        order: LoadOrder,
        client: Client,
        *,
        timing: str = Budget.TIMING_IMMEDIATE,
        delivery_address=ANY_ADDRESS,
    ) -> BudgetTotals:
        """Totales derivados de los renglones de la orden, sin persistir.

        Usa la misma rutina de cálculo que la emisión del presupuesto para que
        ningún consumidor pueda obtener un importe por otra vía.
        """
        address = self._resolve_address(order, client, delivery_address)
        rows = self._load_order_rows_for_client(order, client, address)
        return compute_totals(
            amounts
            for row in rows
            for amounts in self._line_amounts_for_timing(row, timing)
        )

    def assert_monetary_integrity(self, budget: Budget) -> None:
        """Verifica que el detalle de un presupuesto sume su total general.

        Se invoca antes de emitir o imprimir. Si no coincide al centavo, lanza
        ``MonetaryIntegrityError`` con presupuesto, orden, cliente y ambos
        importes para que no se genere un documento con importes contradictorios.
        """
        items = list(budget.items)
        if not items:
            return
        assert_totals_match_items(
            items_totals=totals_from_persisted_items(items),
            header_totals=BudgetTotals(
                net_amount=quantize_money(budget.net_amount),
                discount_amount=quantize_money(budget.discount_amount),
                vat_amount=quantize_money(budget.vat_amount),
                total_amount=quantize_money(budget.total_amount),
            ),
            document_reference=f"{budget.budget_number:06d}",
            order_reference=budget.load_order_reference,
            client_name=budget.client.name if budget.client_id else None,
        )

    def _normalize_manual_item(self, item: dict) -> dict:
        product = item.get("product")
        if not isinstance(product, Product):
            raise ValueError("Producto inválido en presupuesto manual.")
        quantity = to_decimal(item.get("quantity"))
        if quantity <= 0:
            raise ValueError("La cantidad del presupuesto debe ser mayor a cero.")
        unit_price = to_decimal(
            item.get("unit_price", item.get("precio_neto_unitario"))
        )
        if unit_price < 0:
            raise ValueError("El precio unitario no puede ser negativo.")
        discount_percentage = to_decimal(
            item.get("discount_percentage", item.get("descuento_porcentaje"))
        )
        vat_percentage = item.get(
            "vat_percentage", item.get("iva_porcentaje", 21)
        )
        amounts = compute_line_amounts(
            quantity=quantity,
            unit_price=unit_price,
            discount_percentage=discount_percentage,
            vat_percentage=vat_percentage,
        )
        return {
            "product": product,
            "source_order_product": None,
            "quantity": money_to_float(amounts.quantity),
            "unit": str(item.get("unit") or "UN"),
            "unit_price": money_to_float(amounts.unit_price),
            "discount_percentage": money_to_float(amounts.discount_percentage),
            "net_subtotal": money_to_float(amounts.net_subtotal),
            "discount_amount": money_to_float(amounts.discount_amount),
            "net_taxable": money_to_float(amounts.net_taxable),
            "vat_percentage": money_to_float(amounts.vat_percentage),
            "vat_amount": money_to_float(amounts.vat_amount),
            "total": money_to_float(amounts.total),
            "observations": item.get("observations"),
        }

    @staticmethod
    def _totals_from_normalized_items(items: list[dict]) -> BudgetTotals:
        """Totales de cabecera derivados de los renglones ya calculados."""
        return compute_totals(
            LineAmounts(
                quantity=to_decimal(item["quantity"]),
                unit_price=to_decimal(item["unit_price"]),
                discount_percentage=to_decimal(item["discount_percentage"]),
                net_subtotal=to_decimal(item["net_subtotal"]),
                discount_amount=to_decimal(item["discount_amount"]),
                net_taxable=to_decimal(item["net_taxable"]),
                vat_percentage=to_decimal(item["vat_percentage"]),
                vat_amount=to_decimal(item["vat_amount"]),
                total=to_decimal(item["total"]),
            )
            for item in items
        )

    def _record(
        self,
        action: str,
        budget: Budget,
        movement=None,
        reason: str | None = None,
    ) -> None:
        self.audit_service.record(
            user=self.current_user,
            module="Presupuestos",
            action=action,
            record_ref=f"Budget:{budget.id}",
            new_value={
                "budget_number": budget.budget_number,
                "client_id": budget.client_id,
                "load_order_id": budget.load_order_id,
                "delivery_address_id": budget.delivery_address_id,
                "origin": budget.origin,
                "status": budget.status,
                "total_amount": budget.total_amount,
                "movement_id": movement.id if movement is not None else None,
                "reason": reason,
            },
            observation=reason,
        )
