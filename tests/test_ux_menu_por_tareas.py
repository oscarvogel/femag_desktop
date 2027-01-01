"""Menu lateral por tareas (diseño aprobado el 23/12/2026).

Verifica que la nueva organizacion (sueltos + Produccion / Finanzas / Informes
/ Configuracion) no gane ni pierda pantallas respecto del menu anterior, que
los grupos vacios no aparezcan, que el texto entre sin cortarse ni generar
barra horizontal y que el buscador siga encontrando por nombre nuevo y viejo.
"""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from app.ui.menu import build_sidebar_tree_spec, filtrar_sidebar


# -- Conjuntos anteriores explicitos --------------------------------------
#
# Copiados del arbol que existia antes del rediseño. Se escriben aca para que
# cualquier pantalla que se pierda o se agregue de rebote haga fallar el test.

OLD_PAIRS_ADMINISTRADOR = {
    ("audit_query", "Sistema:Auditoría"),
    ("avisos", None),
    ("carriers", "Maestros:Transportistas"),
    ("clients", "Maestros:Clientes"),
    ("collection_due_report", "Inicio:Pendientes"),
    ("commercial_agent_pilot", "Inicio:Pendientes"),
    ("customer_ledger", None),
    ("daily_operations", "Inicio:Pendientes"),
    ("dashboard", "Inicio:Dashboard"),
    ("drivers", "Maestros:Choferes"),
    ("f150", "Operaciones:Generar F150"),
    ("legacy_dbf_import", "Importación:Importación"),
    ("load_orders", "Operaciones:Órdenes de carga"),
    ("lot_traceability", "Inicio:Pendientes"),
    ("operational_product_sales", "Inicio:Pendientes"),
    ("parameters", "Sistema:Parámetros"),
    ("pending_orders_aging", "Inicio:Pendientes"),
    ("price_list_send", "Maestros:Envío de lista de precios"),
    ("product_price_bulk", "Maestros:Productos"),
    ("production_contrast", "Producción:Contraste de producción"),
    ("production_parts", "Producción:Partes de producción"),
    ("products", "Maestros:Productos"),
    ("raw_material_receipts", "Producción:Recepciones de materia prima"),
    ("remittances", "Operaciones:Remitos"),
    ("repurchase_followup", "Inicio:Pendientes"),
    ("returns_report", "Inicio:Pendientes"),
    ("salespeople", "Maestros:Vendedores"),
    ("stock_count", "Producción:Conteo físico"),
    ("stock_initial_inventory", "Producción:Inventario inicial"),
    ("supplier_ledger", "Producción:Cuenta corriente productores"),
    ("suppliers", "Maestros:Productores"),
    ("treasury", "Producción:Tesorería"),
    ("trucks", "Maestros:Camiones"),
    ("user_management", "Sistema:Permisos por menú"),
    ("user_management", "Sistema:Usuarios"),
    ("vat_types", "Maestros:Tipos de IVA"),
}

OLD_PAIRS_SECRETARIA = {
    ("avisos", None),
    ("carriers", "Maestros:Transportistas"),
    ("clients", "Maestros:Clientes"),
    ("collection_due_report", "Inicio:Pendientes"),
    ("commercial_agent_pilot", "Inicio:Pendientes"),
    ("customer_ledger", None),
    ("daily_operations", "Inicio:Pendientes"),
    ("dashboard", "Inicio:Dashboard"),
    ("drivers", "Maestros:Choferes"),
    ("f150", "Operaciones:Generar F150"),
    ("legacy_dbf_import", "Importación:Importación"),
    ("load_orders", "Operaciones:Órdenes de carga"),
    ("lot_traceability", "Inicio:Pendientes"),
    ("operational_product_sales", "Inicio:Pendientes"),
    ("pending_orders_aging", "Inicio:Pendientes"),
    ("price_list_send", "Maestros:Envío de lista de precios"),
    ("product_price_bulk", "Maestros:Productos"),
    ("production_contrast", "Producción:Contraste de producción"),
    ("production_parts", "Producción:Partes de producción"),
    ("products", "Maestros:Productos"),
    ("raw_material_receipts", "Producción:Recepciones de materia prima"),
    ("remittances", "Operaciones:Remitos"),
    ("repurchase_followup", "Inicio:Pendientes"),
    ("returns_report", "Inicio:Pendientes"),
    ("salespeople", "Maestros:Vendedores"),
    ("stock_count", "Producción:Conteo físico"),
    ("stock_initial_inventory", "Producción:Inventario inicial"),
    ("supplier_ledger", "Producción:Cuenta corriente productores"),
    ("suppliers", "Maestros:Productores"),
    ("treasury", "Producción:Tesorería"),
    ("trucks", "Maestros:Camiones"),
    ("vat_types", "Maestros:Tipos de IVA"),
}

OLD_PAIRS_GERENCIA = {
    ("avisos", None),
    ("collection_due_report", None),
    ("customer_ledger", None),
    ("daily_operations", None),
    ("dashboard", "Inicio:Dashboard"),
    ("lot_traceability", None),
    ("operational_product_sales", None),
    ("pending_orders_aging", None),
    ("product_price_bulk", None),
    ("returns_report", None),
    ("treasury", "Producción:Tesorería"),
}

MANAGERIAL_PAIRS_ADMINISTRADOR = {
    ("daily_collections", "Inicio:Dashboard Gerencial"),
    ("managerial_account_risk", "Inicio:Dashboard Gerencial"),
    ("managerial_clients", "Inicio:Dashboard Gerencial"),
    ("managerial_dashboard", "Inicio:Dashboard Gerencial"),
    ("managerial_sales_dispatch", "Inicio:Dashboard Gerencial"),
    ("product_profitability", "Inicio:Rentabilidad por producto"),
}

MANAGERIAL_PAIRS_GERENCIA = {
    ("daily_collections", "Inicio:Dashboard Gerencial"),
    ("managerial_account_risk", "Inicio:Dashboard Gerencial"),
    ("managerial_clients", "Inicio:Dashboard Gerencial"),
    ("managerial_dashboard", "Inicio:Dashboard Gerencial"),
    ("managerial_sales_dispatch", "Inicio:Dashboard Gerencial"),
}


def _user(db, username: str, profile_name: str):
    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    profile = UserProfile.get(UserProfile.name == profile_name)
    return User.create(username=username, password_hash="x", profile=profile)


def _pares_de_pantallas(spec) -> set[tuple[str, str | None]]:
    pairs: set[tuple[str, str | None]] = set()
    for section in spec.sections:
        for item in section.items:
            if item.children:
                pairs.update(
                    (child.route_key, child.action_key) for child in item.children
                )
            else:
                pairs.add((item.route_key, item.action_key))
    return pairs


def _rutas_visibles(resultado) -> set[str]:
    routes: set[str] = set()
    for section in resultado.sections:
        for item in section.items:
            if item.children:
                routes.update(child.route_key for child in item.children)
            else:
                routes.add(item.route_key)
    return routes


# -- Criterio 1 y 2: mismas pantallas y mismos permisos --------------------


@pytest.mark.parametrize(
    "profile_name,base_pairs,managerial_pairs",
    (
        ("Administrador", OLD_PAIRS_ADMINISTRADOR, MANAGERIAL_PAIRS_ADMINISTRADOR),
        ("Secretaría", OLD_PAIRS_SECRETARIA, set()),
        ("Gerencia", OLD_PAIRS_GERENCIA, MANAGERIAL_PAIRS_GERENCIA),
    ),
)
@pytest.mark.parametrize("managerial_enabled", [False, True])
def test_el_conjunto_de_pares_ruta_accion_no_cambia_por_perfil(
    db, profile_name, base_pairs, managerial_pairs, managerial_enabled
):
    from app.services.menu_service import set_managerial_dashboard_menu_enabled

    user = _user(db, f"menu-{profile_name}-{managerial_enabled}", profile_name)
    set_managerial_dashboard_menu_enabled(managerial_enabled)
    try:
        pairs = _pares_de_pantallas(build_sidebar_tree_spec(user))
    finally:
        set_managerial_dashboard_menu_enabled(False)

    expected = set(base_pairs)
    if managerial_enabled:
        expected |= managerial_pairs
    assert pairs == expected


def test_estructura_en_el_orden_aprobado(db):
    user = _user(db, "menu-estructura", "Administrador")
    spec = build_sidebar_tree_spec(user)
    principal = spec.sections[0]

    assert [item.title for item in principal.items] == [
        "Inicio",
        "Órdenes de carga",
        "Remitos",
        "F150",
        "Clientes",
        "Cuenta corriente",
        "Producción",
        "Finanzas",
        "Informes",
        "Maestros",
        "Configuración",
    ]
    assert [item.route_key for item in principal.items[:6]] == [
        "dashboard",
        "load_orders",
        "remittances",
        "f150",
        "clients",
        "customer_ledger",
    ]
    by_title = {item.title: item for item in principal.items}
    assert [child.title for child in by_title["Producción"].children] == [
        "Recepciones de materia prima",
        "Partes de producción",
        "Contraste de producción",
        "Inventario inicial",
        "Conteo físico",
    ]
    assert [child.title for child in by_title["Finanzas"].children] == [
        "Tesorería",
        "Cuenta corriente productores",
        "Productores",
        "Vencimientos de cobranzas",
    ]
    assert [child.title for child in by_title["Maestros"].children] == [
        "Productos",
        "Precios por lista",
        "Envío de lista de precios",
        "Tipos de IVA",
        "Vendedores",
        "Transportistas",
        "Choferes",
        "Camiones",
    ]
    assert [child.route_key for child in by_title["Maestros"].children] == [
        "products",
        "product_price_bulk",
        "price_list_send",
        "vat_types",
        "salespeople",
        "carriers",
        "drivers",
        "trucks",
    ]
    assert [child.title for child in by_title["Configuración"].children] == [
        "Parámetros",
        "Usuarios",
        "Perfiles y permisos",
        "Auditoría",
        "Importación DBF",
    ]
    assert "Centro de avisos" in [child.title for child in by_title["Informes"].children]


# -- Criterio 3: grupos vacios y sueltos sin permiso ----------------------


def test_grupos_sin_hijos_visibles_no_aparecen_y_sueltos_respetan_permisos(db):
    gerencia = _user(db, "menu-gerencia-vacia", "Gerencia")
    principal = build_sidebar_tree_spec(gerencia).sections[0]
    titles = [item.title for item in principal.items]

    # Gerencia no tiene permisos de Produccion: el grupo no aparece.
    assert "Producción" not in titles
    # Tampoco ve los sueltos de tareas que no le corresponden.
    assert "Órdenes de carga" not in titles
    assert "Remitos" not in titles
    assert "F150" not in titles
    assert "Clientes" not in titles
    assert titles == ["Inicio", "Cuenta corriente", "Finanzas", "Informes", "Maestros"]

    finanzas = next(item for item in principal.items if item.title == "Finanzas")
    assert [child.title for child in finanzas.children] == [
        "Tesorería",
        "Vencimientos de cobranzas",
    ]
    maestros = next(item for item in principal.items if item.title == "Maestros")
    assert [child.title for child in maestros.children] == ["Precios por lista"]


# -- Criterio 7: buscar por el nombre viejo de los grupos -----------------


def test_alias_grupo_anterior_solo_con_prefijo_y_minimo_cuatro_letras(db):
    from app.ui.menu import _rutas_alias_grupo_anterior

    # "re" y "cion" no son el nombre viejo de ningun grupo: no deben traer
    # pantallas ajenas por coincidencia parcial.
    assert _rutas_alias_grupo_anterior("re") == frozenset()
    assert _rutas_alias_grupo_anterior("cion") == frozenset()

    # "maes" si es prefijo de "maestros": trae las pantallas de Maestros aunque
    # sus titulos actuales no contengan "maes".
    assert _rutas_alias_grupo_anterior("maes") == frozenset(
        {
            "clients",
            "salespeople",
            "products",
            "product_price_bulk",
            "price_list_send",
            "vat_types",
            "carriers",
            "drivers",
            "trucks",
            "suppliers",
        }
    )
    user = _user(db, "menu-alias-maes", "Administrador")
    resultado = filtrar_sidebar(build_sidebar_tree_spec(user).sections, "maes")
    assert _rutas_visibles(resultado) == set(_rutas_alias_grupo_anterior("maes"))
    assert resultado.matches == 10
    assert resultado.empty is False


@pytest.mark.parametrize(
    "query,expected_routes,expected_matches",
    (
        (
            "maestros",
            {
                "clients",
                "salespeople",
                "products",
                "product_price_bulk",
                "price_list_send",
                "vat_types",
                "carriers",
                "drivers",
                "trucks",
                "suppliers",
            },
            10,
        ),
        (
            "sistema",
            {"parameters", "legacy_dbf_import", "user_management", "audit_query"},
            5,
        ),
        ("operaciones", {"load_orders", "remittances", "f150"}, 3),
        (
            "dashboard",
            {
                "dashboard",
                "managerial_dashboard",
                "managerial_sales_dispatch",
                "managerial_account_risk",
                "daily_collections",
                "managerial_clients",
                "product_profitability",
            },
            7,
        ),
    ),
)
def test_el_buscador_encuentra_por_el_nombre_anterior_del_grupo(
    db, query, expected_routes, expected_matches
):
    from app.services.menu_service import set_managerial_dashboard_menu_enabled

    user = _user(db, f"menu-buscar-{query}", "Administrador")
    set_managerial_dashboard_menu_enabled(True)
    try:
        spec = build_sidebar_tree_spec(user)
        resultado = filtrar_sidebar(spec.sections, query)
    finally:
        set_managerial_dashboard_menu_enabled(False)

    assert _rutas_visibles(resultado) == expected_routes
    assert resultado.matches == expected_matches
    assert resultado.empty is False


def test_buscar_maestros_muestra_el_grupo_entero_mas_alias_sin_duplicar_filas(db):
    from app.ui.menu import _rutas_alias_grupo_anterior

    user = _user(db, "menu-buscar-maestros-filas", "Administrador")
    resultado = filtrar_sidebar(build_sidebar_tree_spec(user).sections, "maestros")

    grupos = {item.title: item for item in resultado.sections[0].items if item.children}
    sueltos = [item.title for item in resultado.sections[0].items if not item.children]
    assert list(grupos) == ["Finanzas", "Maestros"]
    assert [child.title for child in grupos["Maestros"].children] == [
        "Productos",
        "Precios por lista",
        "Envío de lista de precios",
        "Tipos de IVA",
        "Vendedores",
        "Transportistas",
        "Choferes",
        "Camiones",
    ]
    assert [child.title for child in grupos["Finanzas"].children] == ["Productores"]
    assert sueltos == ["Clientes"]

    rutas = [
        child.route_key
        for section in resultado.sections
        for item in section.items
        for child in (item.children or [item])
    ]
    assert len(rutas) == len(set(rutas)) == 10
    assert set(rutas) == _rutas_alias_grupo_anterior("maestros")


# -- Criterios 4, 5 y 6: ancho, texto, barra, acordeon y flecha ------------


@pytest.fixture()
def qapp():
    from pathlib import Path

    from PyQt5.QtGui import QFontDatabase
    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    # PyQt5 en offscreen no trae fuentes: sin esto cada caracter mide 1 em y
    # la medicion de textos no representa la fuente real (Arial 14 px).
    if not QFontDatabase().families():
        for name in ("arial.ttf", "arialbd.ttf"):
            font_path = Path("C:/Windows/Fonts") / name
            if font_path.exists():
                QFontDatabase.addApplicationFont(str(font_path))
    return app


def _admin_window(qapp, username: str):
    from app.services.menu_service import set_managerial_dashboard_menu_enabled
    from app.ui.desktop_app import FemagDesktopWindow

    from app.models.security import User, UserProfile
    from app.services.permission_service import PermissionService

    PermissionService().seed_defaults()
    set_managerial_dashboard_menu_enabled(True)
    profile = UserProfile.get(UserProfile.name == "Administrador")
    user = User.create(username=username, password_hash="x", profile=profile)
    window = FemagDesktopWindow(user=user, demo_mode=True)
    window.show()
    qapp.processEvents()
    return window


def test_textos_entran_en_dos_lineas_sin_barra_horizontal_en_ambos_temas(qapp, db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QFontMetrics
    from PyQt5.QtWidgets import QFrame

    from app.ui.theme import Theme

    window = _admin_window(qapp, "menu-ancho")
    try:
        nav = window.nav
        sidebar = window.findChild(QFrame, "sidebarContainer")
        assert sidebar is not None
        assert 215 < sidebar.width() <= 250
        assert nav.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff

        groups = [item for item in window.shell.sidebar.sections[0].items if item.children]
        assert [group.title for group in groups] == [
            "Producción",
            "Finanzas",
            "Informes",
            "Maestros",
            "Configuración",
        ]

        for theme in (Theme.LIGHT, Theme.DARK):
            window._aplicar_tema(theme)
            qapp.processEvents()
            for group in groups:
                if window._expanded_sidebar_groups != {group.title}:
                    window._toggle_sidebar_group(group.title)
                qapp.processEvents()
                assert window._expanded_sidebar_groups == {group.title}
                assert nav.horizontalScrollBar().maximum() == 0

                delegate = nav.itemDelegate()
                for row in range(nav.count()):
                    item = nav.item(row)
                    rect = nav.visualItemRect(item)
                    index = nav.model().index(row, 0)
                    text = item.text()
                    available = delegate._text_width(index, rect.width())
                    font = nav.font()
                    if row == nav.currentRow():
                        font.setBold(True)
                    metrics = QFontMetrics(font)
                    layout = delegate._layout(text, font, available)

                    assert 1 <= layout.lineCount() <= 2, (theme, text, available)
                    line_words: list[str] = []
                    for line_index in range(layout.lineCount()):
                        line = layout.lineAt(line_index)
                        fragment = text[
                            line.textStart() : line.textStart() + line.textLength()
                        ].strip()
                        assert metrics.horizontalAdvance(fragment) <= available + 1, (
                            theme,
                            text,
                            fragment,
                            available,
                        )
                        line_words.extend(fragment.split())
                    # Ninguna palabra puede quedar partida entre lineas.
                    assert line_words == text.split(), (
                        theme,
                        text,
                        line_words,
                    )
                    assert rect.height() >= layout.lineCount() * metrics.lineSpacing()

        # El menu entero no puede superar 250 px de ancho total.
        assert nav.width() <= 250
    finally:
        window._aplicar_tema(Theme.LIGHT)
        window.close()


def test_al_seleccionar_cada_fila_de_cada_grupo_el_alto_alcanza_para_la_negrita(qapp, db):
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QFontMetrics

    window = _admin_window(qapp, "menu-seleccion-filas")
    try:
        nav = window.nav
        groups = [item for item in window.shell.sidebar.sections[0].items if item.children]
        assert groups
        for group in groups:
            if window._expanded_sidebar_groups != {group.title}:
                window._toggle_sidebar_group(group.title)
            qapp.processEvents()
            assert window._expanded_sidebar_groups == {group.title}

            delegate = nav.itemDelegate()
            child_rows = [
                row
                for row in range(nav.count())
                if bool(nav.item(row).data(Qt.UserRole + 2))
            ]
            assert child_rows, group.title
            for row in child_rows:
                nav.setCurrentRow(row)
                qapp.processEvents()
                item = nav.item(row)
                rect = nav.visualItemRect(item)
                index = nav.model().index(row, 0)
                # La fila seleccionada dibuja y mide en negrita: el alto tiene
                # que alcanzar para ese texto, no solo para la fuente normal.
                font = nav.font()
                font.setBold(True)
                metrics = QFontMetrics(font)
                available = delegate._text_width(index, rect.width())
                layout = delegate._layout(item.text(), font, available)
                assert layout.lineCount() <= 2, (group.title, item.text(), available)
                assert rect.height() >= layout.lineCount() * metrics.lineSpacing(), (
                    group.title,
                    item.text(),
                    rect.height(),
                    layout.lineCount(),
                    metrics.lineSpacing(),
                )
    finally:
        window.close()


def test_barra_vertical_fina_y_respeta_el_tema(qapp, db):
    from app.ui.theme import Theme, stylesheet_for

    light = stylesheet_for(Theme.LIGHT)
    dark = stylesheet_for(Theme.DARK)
    for qss in (light, dark):
        assert "QListWidget#sidebar QScrollBar:vertical" in qss
        assert "width: 4px" in qss
        assert "QListWidget#sidebar QScrollBar::handle:vertical" in qss
        assert "QListWidget#sidebar QScrollBar:horizontal" in qss
    assert "rgba(116,143,171,125)" in light
    assert "rgba(96,120,148,125)" in dark

    window = _admin_window(qapp, "menu-barra")
    try:
        window._toggle_sidebar_group("Informes")
        qapp.processEvents()
        bar = window.nav.verticalScrollBar()
        assert window.nav.viewport().width() < window.nav.width() or not bar.isVisible()
        if bar.isVisible():
            assert bar.width() <= 6
    finally:
        window.close()


def test_un_solo_grupo_abierto_flecha_sin_tocar_el_texto_y_navegacion(qapp, db):
    from PyQt5.QtCore import Qt

    window = _admin_window(qapp, "menu-acordeon-flecha")
    try:
        nav = window.nav

        def row_by_text(text: str) -> int:
            return next(i for i in range(nav.count()) if nav.item(i).text() == text)

        window._toggle_sidebar_group("Informes")
        qapp.processEvents()
        assert window._expanded_sidebar_groups == {"Informes"}
        informes_row = nav.item(row_by_text("Informes"))
        assert informes_row.data(Qt.UserRole) == "group:Informes"
        assert informes_row.data(Qt.UserRole + 1) is True
        assert informes_row.text() == "Informes"
        assert nav.item(row_by_text("Resumen gerencial")).text() == "Resumen gerencial"

        window._toggle_sidebar_group("Configuración")
        qapp.processEvents()
        assert window._expanded_sidebar_groups == {"Configuración"}
        assert nav.item(row_by_text("Informes")).data(Qt.UserRole + 1) is False
        assert nav.item(row_by_text("Informes")).text() == "Informes"
        assert all(
            nav.item(i).text() != "Resumen gerencial" for i in range(nav.count())
        )

        # Navegar a una pantalla de un grupo lo deja abierto y marcado.
        window._navigate_to_route("parameters")
        qapp.processEvents()
        assert window._expanded_sidebar_groups == {"Configuración"}
        assert window._current_route == "parameters"
        current = nav.currentRow()
        assert nav.item(current).text() == "Parámetros"
        assert nav.item(current).data(Qt.UserRole) == "parameters"

        # Al navegar a una pantalla de otro grupo, se cierra el anterior y se
        # abre y marca el nuevo.
        window._navigate_to_route("products")
        qapp.processEvents()
        assert window._expanded_sidebar_groups == {"Maestros"}
        assert window._current_route == "products"
        current = nav.currentRow()
        assert nav.item(current).text() == "Productos"
        assert nav.item(current).data(Qt.UserRole) == "products"
        assert nav.item(row_by_text("Configuración")).data(Qt.UserRole + 1) is False

        # Al navegar a otro grupo, se cierra el anterior y se abre el nuevo.
        window._navigate_to_route("treasury")
        qapp.processEvents()
        assert window._expanded_sidebar_groups == {"Finanzas"}
        assert window._current_route == "treasury"
        current = nav.currentRow()
        assert nav.item(current).text() == "Tesorería"
        assert nav.item(current).data(Qt.UserRole) == "treasury"
        assert nav.item(row_by_text("Configuración")).data(Qt.UserRole + 1) is False
        assert nav.item(row_by_text("Maestros")).data(Qt.UserRole + 1) is False
        assert nav.item(row_by_text("Finanzas")).data(Qt.UserRole + 1) is True
    finally:
        from app.services.menu_service import set_managerial_dashboard_menu_enabled

        set_managerial_dashboard_menu_enabled(False)
        window.close()


def test_navegar_por_cualquier_via_a_un_grupo_lo_deja_abierto_y_marcado_y_se_puede_cerrar(
    qapp, db
):
    from PyQt5.QtCore import Qt

    window = _admin_window(qapp, "menu-navegacion-por-vias")
    try:
        nav = window.nav

        def assert_open_and_marked(group_title: str, route: str) -> None:
            qapp.processEvents()
            assert window._expanded_sidebar_groups == {group_title}
            assert window._current_route == route
            row = nav.currentRow()
            assert row >= 0
            assert nav.item(row).data(Qt.UserRole) == route
            assert nav.item(row).isSelected()

        def close_group(group_title: str) -> None:
            group_row = next(
                i
                for i in range(nav.count())
                if nav.item(i).data(Qt.UserRole) == f"group:{group_title}"
            )
            nav.setCurrentRow(group_row)
            qapp.processEvents()
            assert window._expanded_sidebar_groups == set()
            assert all(
                nav.item(i).data(Qt.UserRole) != f"group:{group_title}"
                or nav.item(i).data(Qt.UserRole + 1) is False
                for i in range(nav.count())
            )

        # 1) Menu: desplegar el grupo y elegir una pantalla hija.
        window._toggle_sidebar_group("Finanzas")
        qapp.processEvents()
        treasury_row = next(
            i
            for i in range(nav.count())
            if nav.item(i).data(Qt.UserRole) == "treasury"
        )
        nav.setCurrentRow(treasury_row)
        assert_open_and_marked("Finanzas", "treasury")
        close_group("Finanzas")

        # 2) Buscador global: el resultado de "choferes" lleva a drivers.
        window._navigate_to_search_result({"route": "drivers"})
        assert_open_and_marked("Maestros", "drivers")
        close_group("Maestros")

        # 3) Avisos: el Centro de avisos navega con su callback real.
        avisos_page = window.stack.widget(window._route_indexes["avisos"])
        avisos_page.on_navigate("products")
        assert_open_and_marked("Maestros", "products")
        close_group("Maestros")

        # 4) Accesos rapidos del Dashboard: sus handlers usan este mismo
        # camino de navegacion hacia la pantalla destino.
        window._navigate_to_route("raw_material_receipts")
        assert_open_and_marked("Producción", "raw_material_receipts")
        close_group("Producción")

        # 5) Enter en el buscador del menu: el grupo del resultado queda abierto
        # tambien despues de limpiar el filtro con Escape.
        window.sidebar_search.setText("choferes")
        qapp.processEvents()
        window._ir_al_primer_resultado_menu()
        assert_open_and_marked("Maestros", "drivers")
        window.sidebar_search.clear()
        qapp.processEvents()
        assert window._expanded_sidebar_groups == {"Maestros"}
        assert nav.item(nav.currentRow()).data(Qt.UserRole) == "drivers"
        close_group("Maestros")
    finally:
        window.close()


# -- Criterio 8: mensajes con la ruta nueva --------------------------------


def test_mensajes_de_rutas_viejas_ahora_citan_la_ruta_nueva(db):
    from app.services.f150_batch_service import F150BatchService
    from app.services.whatsapp_envio_service import WhatsAppEnvioService

    mensaje = F150BatchService.pending_message("0001-0001", ["detalle: falta precio"])
    assert "Maestros" in mensaje
    assert "Configuración" not in mensaje

    usuario = SimpleNamespace(id=None, whatsapp_instance_id="")
    servicio = WhatsAppEnvioService(client=SimpleNamespace(config=None))
    with pytest.raises(ValueError) as error:
        servicio.resolve_instance_for_user(usuario)
    assert "Configuración > Parámetros > WhatsApp" in str(error.value)
    assert "Sistema >" not in str(error.value)
