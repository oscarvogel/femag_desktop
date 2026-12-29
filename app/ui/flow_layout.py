from __future__ import annotations

from PyQt5.QtCore import QEvent, QMargins, QPoint, QRect, QSize, Qt
from PyQt5.QtWidgets import QLayout, QSizePolicy, QSpacerItem, QWidget, QWidgetItem


class FlowLayout(QLayout):
    """Layout que acomoda los elementos en una o más líneas.

    A diferencia de ``QHBoxLayout``, no impone como ancho mínimo la suma de
    todos los elementos: el mínimo real es el del elemento más ancho. Cuando
    no hay lugar, los elementos que no entran bajan a la línea siguiente.
    ``heightForWidth`` informa el alto necesario para cada ancho, así los
    contenedores pueden recalcular su altura al cambiar el tamaño (#925).
    """

    def __init__(
        self,
        parent=None,
        spacing: int | None = None,
        *,
        horizontal_spacing: int | None = None,
        vertical_spacing: int | None = None,
    ):
        super().__init__(parent)
        self._items: list = []
        self._horizontal_spacing = (
            spacing if spacing is not None else horizontal_spacing
        )
        self._vertical_spacing = (
            spacing if spacing is not None else vertical_spacing
        )

    # ------------------------------------------------------------------ QLayout
    def addItem(self, item) -> None:  # noqa: N802 - API de Qt
        if item is None:
            return
        self._items.append(item)
        widget = item.widget()
        if widget is not None:
            widget.installEventFilter(self)
        self.invalidate()

    def addLayout(self, layout) -> None:  # noqa: N802 - API de Qt
        if layout is None:
            return
        layout.setParent(self)
        self.addItem(layout)

    def insertWidget(self, index: int, widget: QWidget) -> None:  # noqa: N802 - API de Qt
        """Inserta un widget en una posición, como QBoxLayout.

        El topbar usa FlowLayout desde #925 y la extensión de actualización
        inserta su botón con ``insertWidget``: sin este método la aplicación
        instalada fallaba al iniciar.
        """
        if widget is None:
            return
        self.addChildWidget(widget)
        item = QWidgetItem(widget)
        position = max(0, min(int(index), len(self._items)))
        self._items.insert(position, item)
        widget.installEventFilter(self)
        self.invalidate()

    def addStretch(self, stretch: int = 0) -> None:  # noqa: N802 - API de Qt
        del stretch
        self.addItem(
            QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Minimum)
        )

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802 - API de Qt
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):  # noqa: N802 - API de Qt
        if not 0 <= index < len(self._items):
            return None
        item = self._items.pop(index)
        widget = item.widget()
        if widget is not None:
            try:
                widget.removeEventFilter(self)
            except RuntimeError:
                pass
        self.invalidate()
        return item

    def expandingDirections(self):  # noqa: N802 - API de Qt
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - API de Qt
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - API de Qt
        return self._arrange(width, apply_geometry=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802 - API de Qt
        super().setGeometry(rect)
        self._arrange(rect.width(), apply_geometry=True, origin=rect.topLeft())

    def sizeHint(self) -> QSize:  # noqa: N802 - API de Qt
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802 - API de Qt
        size = QSize(0, 0)
        for item in self._visible_items():
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(
            margins.left() + margins.right(),
            margins.top() + margins.bottom(),
        )
        return size

    def isEmpty(self) -> bool:  # noqa: N802 - API de Qt
        return not self._visible_items()

    # ------------------------------------------------------------------ spacing
    def spacing(self) -> int:
        return self.horizontalSpacing()

    def setSpacing(self, spacing: int) -> None:  # noqa: N802 - API de Qt
        self._horizontal_spacing = spacing
        self._vertical_spacing = spacing
        self.invalidate()

    def horizontalSpacing(self) -> int:  # noqa: N802 - API de Qt
        if self._horizontal_spacing is not None:
            return max(0, int(self._horizontal_spacing))
        return self._style_spacing(Qt.Horizontal)

    def verticalSpacing(self) -> int:  # noqa: N802 - API de Qt
        if self._vertical_spacing is not None:
            return max(0, int(self._vertical_spacing))
        return self._style_spacing(Qt.Vertical)

    def setHorizontalSpacing(self, spacing: int) -> None:  # noqa: N802 - API de Qt
        self._horizontal_spacing = spacing
        self.invalidate()

    def setVerticalSpacing(self, spacing: int) -> None:  # noqa: N802 - API de Qt
        self._vertical_spacing = spacing
        self.invalidate()

    def _style_spacing(self, orientation) -> int:
        parent = self.parentWidget()
        if parent is not None:
            try:
                spacing = parent.style().layoutSpacing(
                    QSizePolicy.PushButton,
                    QSizePolicy.PushButton,
                    orientation,
                )
                if spacing >= 0:
                    return spacing
            except RuntimeError:
                pass
        return 6

    # ------------------------------------------------------------------ events
    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - API de Qt
        if event.type() in (QEvent.Show, QEvent.Hide):
            self.invalidate()
            parent = self.parentWidget()
            if parent is not None:
                parent.updateGeometry()
        return super().eventFilter(watched, event)

    # ------------------------------------------------------------------ internal
    def _visible_items(self) -> list:
        visible = []
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            visible.append(item)
        return visible

    def _item_size(self, item) -> QSize:
        size = item.sizeHint()
        minimum = item.minimumSize()
        width = max(0, size.width(), minimum.width())
        height = max(0, size.height(), minimum.height())
        maximum = item.maximumSize()
        if maximum.width() < 16777215:
            width = min(width, max(0, maximum.width()))
        if maximum.height() < 16777215:
            height = min(height, max(0, maximum.height()))
        return QSize(width, height)

    def _arrange(
        self, width: int, *, apply_geometry: bool, origin: QPoint | None = None
    ) -> int:
        margins = self.contentsMargins()
        left = margins.left()
        top = margins.top()
        available = max(0, width - left - margins.right())
        h_spacing = self.horizontalSpacing()
        v_spacing = self.verticalSpacing()

        cursor_x = left
        cursor_y = top
        line_height = 0
        line_has_items = False
        lines: list[list[tuple]] = []
        current_line: list[tuple] = []

        for item in self._visible_items():
            size = self._item_size(item)
            item_width = size.width()
            item_height = size.height()
            is_spacer = item.spacerItem() is not None
            if is_spacer:
                item_width = 0
                item_height = 0
            if (
                line_has_items
                and item_width > 0
                and cursor_x + item_width > left + available
            ):
                lines.append(current_line)
                current_line = []
                cursor_y += line_height + v_spacing
                cursor_x = left
                line_height = 0
                line_has_items = False
            current_line.append(
                (item, cursor_x, cursor_y, item_width, item_height, is_spacer)
            )
            if item_width > 0 or not is_spacer:
                line_has_items = True
            cursor_x += item_width + h_spacing
            line_height = max(line_height, item_height)
        if current_line:
            lines.append(current_line)

        total_height = (cursor_y - top) + line_height
        if origin is not None:
            ox, oy = origin.x(), origin.y()
        else:
            ox, oy = 0, 0

        placement_y = top
        for line in lines:
            line_height = max((entry[4] for entry in line), default=0)
            natural_used = 0
            visible_entries = [entry for entry in line if not entry[0].isEmpty()]
            for index, entry in enumerate(visible_entries):
                natural_used += entry[3]
            if len(visible_entries) > 1:
                natural_used += h_spacing * (len(visible_entries) - 1)
            leftover = max(0, available - natural_used)

            expandable_spacers = []
            expandable_widgets = []
            for entry in line:
                item, _x, _y, _w, _h, is_spacer = entry
                if is_spacer:
                    spacer = item.spacerItem()
                    if spacer is not None and (
                        spacer.expandingDirections() & Qt.Horizontal
                    ):
                        expandable_spacers.append(entry)
                else:
                    widget = item.widget()
                    if widget is not None and (
                        widget.sizePolicy().horizontalPolicy()
                        & QSizePolicy.ExpandFlag
                    ):
                        expandable_widgets.append(entry)

            extra_by_entry: dict[int, int] = {}
            if leftover > 0:
                if expandable_spacers:
                    share = leftover // len(expandable_spacers)
                    remainder = leftover - share * len(expandable_spacers)
                    for index, entry in enumerate(expandable_spacers):
                        extra_by_entry[id(entry)] = share + (
                            1 if index == remainder else 0
                        )
                elif expandable_widgets:
                    remaining = leftover
                    for entry in expandable_widgets:
                        item = entry[0]
                        maximum = item.maximumSize().width()
                        current_w = entry[3]
                        cap = (
                            16777215
                            if maximum >= 16777215
                            else max(0, maximum - current_w)
                        )
                        extra = min(remaining, cap)
                        extra_by_entry[id(entry)] = extra
                        remaining -= extra
                        if remaining <= 0:
                            break

            cursor_x = left
            for entry in line:
                item, _x, _y, item_width, item_height, is_spacer = entry
                extra = extra_by_entry.get(id(entry), 0)
                final_width = item_width + extra
                if is_spacer:
                    final_height = 0
                    y = placement_y
                else:
                    final_height = item_height
                    y = placement_y
                if apply_geometry:
                    item.setGeometry(
                        QRect(
                            ox + cursor_x,
                            oy + y,
                            max(0, final_width),
                            max(0, final_height),
                        )
                    )
                cursor_x += final_width
                if not item.isEmpty():
                    cursor_x += h_spacing
            placement_y += line_height + v_spacing

        total = total_height + margins.top() + margins.bottom()
        return max(0, total)
