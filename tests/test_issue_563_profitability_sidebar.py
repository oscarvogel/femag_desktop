from app.models.security import User, UserProfile
from app.services.permission_service import PermissionService
from app.services.menu_service import set_managerial_dashboard_menu_enabled
from app.ui.menu import build_sidebar_tree_spec


def _user(name, profile_name):
    profile, _ = UserProfile.get_or_create(name=profile_name)
    return User.create(username=name, password_hash="x", profile=profile, active=True)


def _managerial_children(spec):
    informes = next(item for item in spec.sections[0].items if item.title == "Informes")
    return {child.title: child.route_key for child in informes.children}


def test_admin_sidebar_contains_profitability_route(db):
    admin = _user("admin-sidebar-profit", "Administrador")
    PermissionService().seed_defaults()
    set_managerial_dashboard_menu_enabled(True)
    children = _managerial_children(build_sidebar_tree_spec(admin))
    assert children["Rentabilidad por producto"] == "product_profitability"


def test_non_admin_sidebar_does_not_contain_profitability(db):
    operator = _user("operator-sidebar-profit", "Administración")
    PermissionService().seed_defaults()
    set_managerial_dashboard_menu_enabled(True)
    spec = build_sidebar_tree_spec(operator)
    informes = next(item for item in spec.sections[0].items if item.title == "Informes")
    assert "Rentabilidad por producto" not in [child.title for child in informes.children]
