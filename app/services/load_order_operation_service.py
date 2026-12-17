from datetime import datetime
from pathlib import Path

from app.config.database import database_proxy
from app.models.audit import AuditLog
from app.models.budgets import Budget
from app.models.load_orders import LoadOrder
from app.services.account_ledger_service import AccountLedgerService
from app.services.audit_service import AuditService
from app.services.budget_print_service import BudgetPrintService
from app.services.client_credit_service import ClientCreditService
from app.services.envelope_print_service import (
    EnvelopeExportResult,
    EnvelopePrintService,
)
from app.services.load_order_pallet_excel_export_service import LoadOrderPalletExcelExportService
from app.services.load_order_stock_service import (
    LoadOrderStockService,
    StockShortfall,
)
from app.services.qr_load_order_print_service import ConsolidatedLoadOrderPrintService
from app.services.load_order_service import LoadOrderService


class LoadOrderStockShortfallError(ValueError):
    """La orden pide mas mercaderia de la que hay en stock (#732).

    Lleva el detalle del faltante para que la pantalla pueda mostrarlo y pedir
    el motivo con el que el operador decide emitir igual. Sin ese motivo la
    orden no se emite.
    """

    def __init__(self, message: str, *, faltantes: list[StockShortfall]):
        super().__init__(message)
        self.faltantes = list(faltantes)


class LoadOrderOperationService:
    def __init__(
        self,
        current_user: str,
        *,
        prints_dir: str | Path = Path("outputs") / "load_orders",
        audit_service: AuditService | None = None,
    ):
        self.current_user = current_user
        self.prints_dir = Path(prints_dir)
        self.audit_service = audit_service or AuditService()
        self.load_orders = LoadOrderService(current_user=current_user, audit_service=self.audit_service)
        self.prints = ConsolidatedLoadOrderPrintService(current_user=current_user, audit_service=self.audit_service)
        self.budget_prints = BudgetPrintService(current_user=current_user, audit_service=self.audit_service)
        self.envelopes = EnvelopePrintService(
            current_user=current_user, audit_service=self.audit_service
        )
        self.pallet_excel = LoadOrderPalletExcelExportService(
            current_user=current_user,
            audit_service=self.audit_service,
        )
        self.account_ledger = AccountLedgerService(current_user=current_user, audit_service=self.audit_service)
        self.stock = LoadOrderStockService(
            current_user=current_user, audit_service=self.audit_service
        )

    def issue(self, order: LoadOrder, *, stock_override_reason: str = "") -> LoadOrder:
        """Emite la orden: cambia el estado, genera el presupuesto y descuenta stock.

        Si la orden pide mas mercaderia de la que hay en stock, no se emite en
        silencio: se levanta :class:`LoadOrderStockShortfallError` con el
        detalle del faltante. La pantalla lo muestra y pide un motivo; con ese
        motivo se vuelve a llamar con ``stock_override_reason``, y la decision
        queda asentada en la auditoria y en los movimientos del libro (#732).
        """
        order = LoadOrder.get_by_id(order.id)
        if order.status == LoadOrder.STATUS_ANNULLED:
            raise ValueError("No se puede emitir una orden anulada.")
        if order.status == LoadOrder.STATUS_CLOSED:
            raise ValueError("No se puede emitir una orden cerrada.")
        if order.status == LoadOrder.STATUS_ISSUED:
            raise ValueError("La orden ya esta emitida.")
        composition = self.load_orders.composition(order)
        if not composition.can_issue:
            details = " ".join(issue.message for issue in composition.issues)
            raise ValueError(f"No se puede emitir la orden: {details}")
        ClientCreditService.assert_can_issue(order)
        # Se valida el descuento ANTES de tocar el estado. `_change_status` no
        # abre transaccion, asi que fallar despues dejaria la orden emitida con
        # presupuesto y sin salida de stock.
        self.stock.plan_dispatch(order)
        # Y se avisa el faltante antes de emitir: el operador tiene que ver
        # cuanto falta y decidir, no descubrirlo despues en el saldo.
        faltantes = self.stock.stock_shortfall(order)
        motivo = (stock_override_reason or "").strip()
        if faltantes and not motivo:
            detalle = "; ".join(faltante.describe() for faltante in faltantes)
            raise LoadOrderStockShortfallError(
                f"No hay stock suficiente para emitir la orden: {detalle}",
                faltantes=faltantes,
            )
        # Emitir es UNA operacion: estado, cuenta corriente y salida de stock.
        # Van en la misma transaccion para que no quede una orden "Emitida" sin
        # registrar en los libros: si el presupuesto o el movimiento fallan, la
        # orden vuelve a "Pendiente" y se puede reintentar (#726).
        with database_proxy.atomic():
            issued = self.load_orders.change_status(
                order, LoadOrder.STATUS_ISSUED, reason="Emitida desde pantalla"
            )
            self.account_ledger.generate_for_load_order(issued)
            # La mercaderia sale de la planta cuando se emite la orden, no cuando se
            # cierra la entrega: emitir es el hecho operativo que produce el
            # presupuesto. Va aca y no en el cierre, que es un paso administrativo.
            self.stock.register_dispatch(issued, override_reason=motivo)
        return issued

    def print_order(self, order: LoadOrder) -> Path:
        order = self._require_printable(order)
        return self.prints.export_pdf(order, self.prints_dir)

    def export_pallet_layout_xlsx(self, order: LoadOrder) -> Path:
        order = self._require_printable(order)
        return self.pallet_excel.export(order, self.prints_dir)

    def reprint_order(self, order: LoadOrder, *, can_reprint: bool) -> Path:
        if not can_reprint:
            raise PermissionError("No tiene permiso para reimprimir órdenes de carga.")
        order = LoadOrder.get_by_id(order.id)
        record_ref = f"LoadOrder:{order.id}"
        original_exists = (
            AuditLog.select()
            .where(
                AuditLog.module == "Ordenes de carga",
                AuditLog.action == "imprimir",
                AuditLog.record_ref == record_ref,
            )
            .exists()
        )
        if not original_exists:
            raise ValueError("Primero debe imprimir la orden original.")
        copy_number = (
            AuditLog.select()
            .where(
                AuditLog.module == "Ordenes de carga",
                AuditLog.action == "reimprimir",
                AuditLog.record_ref == record_ref,
            )
            .count()
            + 1
        )
        return self.prints.export_reprint(
            order,
            self.prints_dir,
            copy_number=copy_number,
            reprinted_at=datetime.now(),
        )

    def annul(self, order: LoadOrder, *, reason: str | None = None) -> LoadOrder:
        # Anular es UNA operación (#1078): estado, reverso contable y reverso
        # de stock van en la misma transacción. Si cualquier paso falla, se
        # revierte todo —incluidos historial, auditoría y chofer— y la
        # excepción llega a la pantalla sin capturarla.
        with database_proxy.atomic():
            order = LoadOrder.get_by_id(order.id)
            if order.status == LoadOrder.STATUS_ANNULLED:
                raise ValueError("La orden ya esta anulada.")
            if order.status == LoadOrder.STATUS_CLOSED:
                raise ValueError("No se puede anular una orden cerrada.")
            reason = (reason or "").strip()
            if not reason:
                raise ValueError("Debe indicar el motivo de la anulación.")
            annulled = self.load_orders.annul_order(order, reason=reason)
            self.account_ledger.reverse_for_load_order(annulled)
            # Anular una orden emitida devuelve la mercaderia: la mercaderia nunca
            # llego a salir, asi que el stock tiene que volver. No borra nada: deja
            # el movimiento de salida y su contrario, con el motivo de la anulacion.
            self.stock.reverse_dispatch(annulled, reason=f"Anulación de OC-{annulled.order_number:06d}: {reason}")
        return annulled

    def budget_timings_for_order(self, order: LoadOrder) -> list[str]:
        """Momentos de facturacion que tienen presupuesto en esta orden.

        Una orden sin reparto tiene una sola parte, y en ese caso no hay nada
        que elegir al enviar.
        """
        order = LoadOrder.get_by_id(order.id)
        budgets = self.budget_prints.budget_service.ensure_for_load_order(order)
        timings: list[str] = []
        for budget in budgets:
            if budget.timing not in timings:
                timings.append(budget.timing)
        return timings

    def export_budgets(self, order: LoadOrder, timing: str | None = None) -> list[Path]:
        """Generate one persistent, numbered budget PDF per client in the load order.

        ``timing`` filtra por la parte de facturacion, para poder enviar una sola
        de las dos sin generar la otra.
        """
        order = LoadOrder.get_by_id(order.id)
        return self.budget_prints.export_for_load_order(
            order, self.prints_dir, timing=timing
        )

    def export_envelopes(
        self, order: LoadOrder, timing: str | None = None
    ) -> EnvelopeExportResult:
        """Genera solo los sobres de los presupuestos de la orden (#740).

        Es la parte de sobres de la exportacion: no toca los presupuestos ni
        sus estados, solo escribe los PDF de sobre. Se puede usar sola (para
        reimprimir) o junto a ``export_budgets`` en la misma operacion.

        Solo usa los presupuestos que ya existen: pedir un sobre no crea
        presupuestos nuevos.
        """
        order = LoadOrder.get_by_id(order.id)
        budgets = list(
            Budget.select()
            .where(Budget.load_order == order)
            .where(Budget.status == Budget.STATUS_ACTIVE)
            .order_by(Budget.budget_number)
        )
        if timing is not None:
            budgets = [budget for budget in budgets if budget.timing == timing]
        return self.envelopes.export_envelopes(budgets, self.prints_dir)

    def export_combined_budget(self, order: LoadOrder) -> Path:
        """UI-compatible printable bundle: one numbered budget per client/page."""
        order = LoadOrder.get_by_id(order.id)
        return self.budget_prints.export_bundle_for_load_order(order, self.prints_dir)

    def _require_printable(self, order: LoadOrder) -> LoadOrder:
        order = LoadOrder.get_by_id(order.id)
        if order.status == LoadOrder.STATUS_CLOSED:
            raise ValueError("No se puede imprimir una orden cerrada.")
        return order
