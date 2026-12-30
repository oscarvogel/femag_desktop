"""Registro de la pantalla "Envío de lista de precios" (#705, Fase B, etapa 3).

Se registra como extensión, igual que la rentabilidad por producto: así la ventana principal
no crece con cada pantalla nueva.

La página desplaza su contenido internamente y mantiene las acciones visibles.
"""

_INSTALLED = False
_ORIGINAL = None


def install_price_list_send_extension() -> None:
    global _INSTALLED, _ORIGINAL
    if _INSTALLED:
        return
    from app.ui.desktop_app import FemagDesktopWindow
    from app.ui.price_list_send_page import PriceListSendPage

    _ORIGINAL = FemagDesktopWindow._add_master_pages

    def wrapped(window):
        _ORIGINAL(window)
        if "price_list_send" not in window._route_indexes:
            window._add_page(
                "price_list_send",
                PriceListSendPage(
                    user=window.user,
                    current_user=window.shell.username,
                    parent=window,
                ),
            )

    FemagDesktopWindow._add_master_pages = wrapped
    _INSTALLED = True
