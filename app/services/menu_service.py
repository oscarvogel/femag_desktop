from dataclasses import dataclass, field

from app.models.security import MenuItem, Permission, User
from app.services.permission_service import MENU


PLACEHOLDER_MESSAGE = "Funcionalidad prevista para una próxima entrega."
_MANAGERIAL_DASHBOARD_MENU_ENABLED = False

REAL_MODULES = {
    "Dashboard": "dashboard",
    "Dashboard Gerencial": "managerial_dashboard",
    "Rentabilidad por producto": "product_profitability",
    "Pendientes": "pending",
    "Órdenes de carga": "load_orders",
    "Remitos": "remittances",
    "Generar F150": "f150",
    "Recepciones de materia prima": "raw_material_receipts",
    "Ingreso de materia prima": "raw_material_intake",
    "Partes de producción": "production_parts",
    "Contraste de producción": "production_contrast",
    "Inventario inicial": "stock_initial_inventory",
    "Conteo físico": "stock_count",
    "Cuenta corriente productores": "supplier_ledger",
    "Tesorería": "treasury",
    "Cuenta corriente": "customer_ledger",
    "Clientes": "clients",
    "Vendedores": "salespeople",
    "Domicilios": "addresses",
    "Productos": "products",
    "Precios por lista": "product_price_bulk",
    "Tipos de IVA": "vat_types",
    "Choferes": "drivers",
    "Transportistas": "carriers",
    "Camiones": "trucks",
    "Productores": "suppliers",
    "Envío de lista de precios": "price_list_send",
    "Tipos de pallets": "pallet_types",
    "Pallets / tipos de pallet": "pallet_types",
    "Usuarios": "user_management",
    "Perfiles": "user_management",
    "Permisos": "user_management",
    "Permisos por menú": "user_management",
    "Parámetros": "settings",
    "Backups": "backups",
    "Auditoría": "audit",
    "Importación": "imports",
    "Accesos rápidos": "quick_actions",
}


def set_managerial_dashboard_menu_enabled(enabled: bool = True) -> None:
    global _MANAGERIAL_DASHBOARD_MENU_ENABLED
    _MANAGERIAL_DASHBOARD_MENU_ENABLED = bool(enabled)


def managerial_dashboard_menu_enabled() -> bool:
    return _MANAGERIAL_DASHBOARD_MENU_ENABLED


@dataclass(frozen=True)
class MenuNode:
    title: str
    route_key: str | None = None
    action_key: str | None = None
    is_placeholder: bool = False
    disabled_reason: str | None = None
    children: list["MenuNode"] = field(default_factory=list)


class MenuService:
    def get_menu_tree_for_user(self, user: User) -> list[MenuNode]:
        sections: list[MenuNode] = []
        for section, titles in MENU.items():
            children = [
                self._build_child(user, section, title)
                for title in titles
                if self._can_view(user, section, title)
            ]
            if children:
                sections.append(MenuNode(title=section, children=children))
        return sections

    def _build_child(self, user: User, section: str, title: str) -> MenuNode:
        route_key = REAL_MODULES.get(title)
        is_placeholder = route_key is None
        return MenuNode(
            title=title,
            route_key=route_key,
            action_key=f"{section}:{title}",
            is_placeholder=is_placeholder,
            disabled_reason=PLACEHOLDER_MESSAGE if is_placeholder else None,
        )

    def _can_view(self, user: User, section: str, title: str) -> bool:
        if title == "Rentabilidad por producto":
            from app.services.permission_service import PermissionService
            return PermissionService().is_administrator(user)
        if title == "Dashboard Gerencial" and not managerial_dashboard_menu_enabled():
            return False
        return (
            Permission.select()
            .join(MenuItem)
            .where(
                Permission.profile == user.profile,
                MenuItem.section == section,
                MenuItem.title == title,
                Permission.action == "ver",
                Permission.allowed == True,  # noqa: E712
            )
            .exists()
        )
