from __future__ import annotations

import time

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication, QPushButton

from app.services.data_fingerprint_service import ROUTE_MODELS, route_fingerprint
from app.ui import desktop_app
from app.ui.form_feedback import FormFeedback


_REFRESH_INTERVAL_MS = 10_000
_SAFETY_REFRESH_SECONDS = 120
_installed = False
_monotonic_clock = time.monotonic
_FINGERPRINT_ERROR = object()


def _refresh_blocked_by_popup() -> bool:
    """True si hay un modal o popup abierto que no hay que refrescar por atrás."""
    app = QApplication.instance()
    if app is None:
        return False
    return (
        app.activeModalWidget() is not None
        or app.activePopupWidget() is not None
    )


def _route_state(window) -> dict:
    state = getattr(window, "_multi_station_route_state", None)
    if state is None:
        state = {}
        setattr(window, "_multi_station_route_state", state)
    return state


def _compute_fingerprint(route: str):
    try:
        return route_fingerprint(route)
    except Exception:
        return _FINGERPRINT_ERROR


def install_multi_station_refresh_extension() -> None:
    """Install a centralized refresh policy for multi-workstation FEMAG sessions.

    Screens that expose ``refresh()`` are reloaded when the user navigates to them
    and periodically while they are visible. Legacy screens that already refresh
    internally (notably load orders) are adapted without duplicating their data
    rendering logic.
    """

    global _installed
    if _installed:
        return
    _installed = True

    window_class = desktop_app.FemagDesktopWindow
    original_init = window_class.__init__
    original_load_order_page = window_class._load_order_page
    original_refresh_route = window_class._refresh_route

    def _safe_refresh_route(self, route: str) -> None:
        pending = getattr(self, "_multi_station_pending_fingerprint", None)
        if pending is not None and pending[0] == route:
            # El tick automático ya calculó la huella ANTES de decidir refrescar.
            _, fingerprint, refreshed_at = pending
            self._multi_station_pending_fingerprint = None
        elif route in ROUTE_MODELS:
            # Navegación (o un refresco directo): se toma la huella ANTES de
            # refrescar para no perder cambios ocurridos durante el refresco.
            refreshed_at = _monotonic_clock()
            fingerprint = _compute_fingerprint(route)
        else:
            fingerprint = None
            refreshed_at = _monotonic_clock()
        try:
            original_refresh_route(self, route)
        except Exception as exc:
            if route in ROUTE_MODELS:
                _route_state(self).pop(route, None)
            page_index = self._route_indexes.get(route)
            page = self.stack.widget(page_index) if page_index is not None else None
            feedback = page.findChild(FormFeedback) if page is not None else None
            if feedback is not None:
                feedback.show_error(
                    f"No se pudo actualizar la información desde la base de datos: {exc}"
                )
            return
        if route not in ROUTE_MODELS:
            return
        state = _route_state(self)
        if fingerprint is _FINGERPRINT_ERROR:
            # Sin huella confiable no se guarda estado: el próximo tick vuelve
            # a intentar el refresco normal.
            state.pop(route, None)
        elif fingerprint is not None:
            state[route] = (fingerprint, refreshed_at)

    def _load_order_page(self):
        page = original_load_order_page(self)
        search_button = page.findChild(QPushButton, "searchLoadOrderButton")

        def refresh() -> None:
            # The load-order page owns a local refresh closure. Triggering the
            # existing search action with the current text reuses that closure,
            # preserves the filter/selection and forces a fresh MySQL query.
            if search_button is not None and search_button.isEnabled():
                search_button.click()

        page.refresh = refresh
        return page

    def _init(self, *args, **kwargs) -> None:
        original_init(self, *args, **kwargs)
        timer = QTimer(self)
        timer.setInterval(_REFRESH_INTERVAL_MS)
        timer.timeout.connect(lambda: _refresh_visible_route(self))
        timer.start()
        self._multi_station_refresh_timer = timer

    window_class.__init__ = _init
    window_class._load_order_page = _load_order_page
    window_class._refresh_route = _safe_refresh_route


def _refresh_visible_route(window) -> None:
    if not window.isVisible():
        return
    route = getattr(window, "_current_route", None)
    if not route:
        return
    page_index = window._route_indexes.get(route)
    if page_index is None:
        return
    page = window.stack.widget(page_index)
    if page is None or not page.isVisible():
        return
    if _refresh_blocked_by_popup():
        # No se toca la huella ni el último refresco: se reintenta en el tick
        # siguiente cuando el modal/popup ya no esté abierto.
        return
    mapped = route in ROUTE_MODELS
    pending = None
    if mapped:
        now = _monotonic_clock()
        fingerprint = _compute_fingerprint(route)
        if fingerprint is not _FINGERPRINT_ERROR:
            state = getattr(window, "_multi_station_route_state", None) or {}
            entry = state.get(route)
            if entry is not None:
                last_fingerprint, last_refreshed_at = entry
                elapsed = now - last_refreshed_at
                if (
                    last_fingerprint == fingerprint
                    and elapsed < _SAFETY_REFRESH_SECONDS
                ):
                    return
        pending = (route, fingerprint, now)
        window._multi_station_pending_fingerprint = pending
    try:
        window._refresh_route(route)
        # Una ventana real consume el pendiente en ``_safe_refresh_route``; si
        # no lo hizo (por ejemplo una ventana mínima de prueba), el timer deja
        # igual la huella para no refrescar dos veces lo mismo.
        consumed = pending is not None and getattr(
            window, "_multi_station_pending_fingerprint", None
        ) is not pending
        if pending is not None and not consumed:
            state = _route_state(window)
            if pending[1] is _FINGERPRINT_ERROR:
                state.pop(route, None)
            elif pending[1] is not None:
                state[route] = (pending[1], pending[2])
    finally:
        if mapped:
            try:
                del window._multi_station_pending_fingerprint
            except AttributeError:
                pass
