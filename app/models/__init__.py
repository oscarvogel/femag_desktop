from app.models.agent import AgentUsage, AgentUsageDaily
from app.models.commercial_agent import (
    CommercialConversation,
    CommercialGatewayCheckpoint,
    CommercialMessage,
    CommercialOpportunity,
    CommercialPilotClient,
    CommercialSignal,
)
from app.models.audit import AuditLog
from app.models.client_agenda import ClientAgendaEntry
from app.models.payments import ClientPayment, ClientPaymentDetail, PaymentMethod
from app.models.budgets import Budget, BudgetItem
from app.models.accounting import ClientAccountMovement
from app.models.system import AppParameter, BackupLog, ImportBatch, NumberSequence, ManagerialSummaryDelivery
from app.models.masters import (
    Carrier,
    Client,
    ClientAddress,
    ClientEmail,
    ClientFiscalCertificate,
    Driver,
    OperationalService,
    PalletType,
    Product,
    ProductCostHistory,
    Salesperson,
    TipoIVA,
    Truck,
)
from app.models.load_orders import (
    LoadOrder,
    LoadOrderBudgetStatus,
    LoadOrderClosure,
    LoadOrderDestination,
    LoadOrderLooseAllocation,
    LoadOrderPallet,
    LoadOrderPalletAllocation,
    LoadOrderProduct,
    LoadOrderReturnLine,
    LoadOrderStatusHistory,
)
from app.models.remittances import Remittance, RemittanceItem, RemittanceSeries
from app.models.dgr import DgrCountry, DgrLocality, DgrProvince
from app.models.f150 import F150Batch, F150BatchRemittance
from app.models.exchange_rates import ExchangeRate
from app.models.notifications import AvisoLectura
from app.models.security import MenuItem, Permission, User, UserProfile
from app.models.whatsapp import WhatsAppEnvio
from app.models.production import (
    ProductionBag,
    ProductionConsumption,
    ProductionPart,
    RawMaterialIntake,
    RawMaterialIntakeLine,
    RawMaterialReceipt,
)
from app.models.stock import StockMovement
from app.models.stock_count import StockCount, StockCountLine
from app.models.suppliers import (
    Supplier,
    SupplierAccountMovement,
    SupplierCompensation,
    SupplierDiscount,
    SupplierDocument,
    SupplierDocumentExclusion,
    SupplierLegacyCode,
    SupplierPayment,
    SupplierPaymentAllocation,
)
from app.models.treasury import CashAccount, CashMovement, CashTransfer


ALL_MODELS = [
    UserProfile,
    User,
    MenuItem,
    Permission,
    AuditLog,
    PaymentMethod,
    ClientPayment,
    ClientPaymentDetail,
    ImportBatch,
    Salesperson,
    Client,
    ClientEmail,
    ClientFiscalCertificate,
    ClientAddress,
    ClientAgendaEntry,
    Product,
    ProductCostHistory,
    TipoIVA,
    Carrier,
    Truck,
    Driver,
    PalletType,
    OperationalService,
    DgrCountry,
    DgrProvince,
    DgrLocality,
    LoadOrder,
    LoadOrderDestination,
    LoadOrderProduct,
    LoadOrderLooseAllocation,
    LoadOrderPallet,
    LoadOrderPalletAllocation,
    LoadOrderStatusHistory,
    LoadOrderClosure,
    LoadOrderReturnLine,
    LoadOrderBudgetStatus,
    Budget,
    BudgetItem,
    ClientAccountMovement,
    RemittanceSeries,
    Remittance,
    RemittanceItem,
    F150Batch,
    F150BatchRemittance,
    ExchangeRate,
    AppParameter,
    NumberSequence,
    BackupLog,
    ManagerialSummaryDelivery,
    AvisoLectura,
    WhatsAppEnvio,
    RawMaterialReceipt,
    RawMaterialIntake,
    RawMaterialIntakeLine,
    ProductionPart,
    ProductionBag,
    ProductionConsumption,
    StockMovement,
    StockCount,
    StockCountLine,
    Supplier,
    SupplierLegacyCode,
    SupplierDocument,
    SupplierDocumentExclusion,
    SupplierPayment,
    SupplierPaymentAllocation,
    SupplierAccountMovement,
    SupplierCompensation,
    SupplierDiscount,
    CashAccount,
    CashTransfer,
    CashMovement,
]
from app.models.sync import (
    SyncConflict,
    SyncCursor,
    SyncEntityMap,
    SyncInbox,
    SyncOutbox,
    SyncProjection,
)


#: Tablas de sincronizacion (#804). No se exigen en la validacion del
#: escritorio para no bloquear puestos viejos antes de la migracion; se crean
#: con ``ensure_runtime_schema`` y las usa el agente/API de sync.
SYNC_MODELS = [
    SyncEntityMap,
    SyncOutbox,
    SyncInbox,
    SyncCursor,
    SyncConflict,
    SyncProjection,
]


#: Tablas del agente/IA (#1110). Igual que las de sync, no se exigen en la
#: validación del arranque para no bloquear puestos viejos antes de que el
#: administrador actualice la base; ``ensure_runtime_schema`` las crea.
AGENT_MODELS = [
    AgentUsage,
    AgentUsageDaily,
    CommercialOpportunity,
    CommercialConversation,
    CommercialMessage,
    CommercialSignal,
    CommercialGatewayCheckpoint,
    CommercialPilotClient,
]
