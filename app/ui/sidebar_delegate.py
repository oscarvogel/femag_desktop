"""Delegado de dibujo del menu lateral por tareas.

Dibuja el menu con sangria, flecha de grupo y texto en hasta dos lineas.
El ``item.text()`` queda con el titulo limpio: la sangria y la flecha son
presentacion, no texto. Asi el buscador y los tests siguen comparando
nombres y no espacios ni glifos agregados.
"""

from PyQt5.QtCore import QPointF, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPolygonF, QTextLayout, QTextOption
from PyQt5.QtWidgets import QApplication, QStyledItemDelegate, QStyleOptionViewItem, QStyle


class SidebarItemDelegate(QStyledItemDelegate):
    GROUP_OPEN_ROLE = Qt.UserRole + 1
    CHILD_ROLE = Qt.UserRole + 2
    LEFT_PADDING = 12
    RIGHT_PADDING = 0
    GROUP_ARROW_SPACE = 16
    CHILD_INDENT = 12
    BASE_HEIGHT = 42

    def _is_group(self, index) -> bool:
        return str(index.data(Qt.UserRole) or "").startswith("group:")

    def _text_left(self, index, rect) -> int:
        left = self.LEFT_PADDING
        if not self._is_group(index) and bool(index.data(self.CHILD_ROLE)):
            left += self.CHILD_INDENT
        return rect.left() + left

    def _text_width(self, index, rect_width: int) -> int:
        left = self.LEFT_PADDING
        right = self.RIGHT_PADDING
        if self._is_group(index):
            right += self.GROUP_ARROW_SPACE
        elif bool(index.data(self.CHILD_ROLE)):
            left += self.CHILD_INDENT
        return max(1, int(rect_width) - left - right)

    def _layout(self, text: str, font: QFont, width: int) -> QTextLayout:
        layout = QTextLayout(text, font)
        text_option = QTextOption()
        text_option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(text_option)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1.0, float(width)))
        layout.endLayout()
        return layout

    def _available_rect_width(self, option, index) -> int:
        width = option.rect.width()
        if width <= 0 and option.widget is not None:
            viewport = getattr(option.widget, "viewport", None)
            width = viewport().width() if callable(viewport) else option.widget.width()
        return int(width) if width > 0 else 220

    def _measure_font(self, option) -> QFont:
        # La fila seleccionada se dibuja en negrita. Si se midiera con la
        # fuente normal, el texto podria pasar a dos lineas al seleccionarlo
        # y el alto del item no alcanzaria.
        font = QFont(option.font)
        font.setBold(True)
        return font

    def sizeHint(self, option, index):
        text = str(index.data(Qt.DisplayRole) or "")
        width = self._text_width(index, self._available_rect_width(option, index))
        font = self._measure_font(option)
        layout = self._layout(text, font, width)
        line_count = max(1, layout.lineCount())
        line_spacing = max(1, QFontMetrics(font).lineSpacing())
        text_height = line_count * line_spacing
        height = max(self.BASE_HEIGHT, text_height + 10)
        return QSize(
            max(option.rect.width(), int(width) + self.LEFT_PADDING + self.RIGHT_PADDING),
            height,
        )

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        if not text:
            return

        widget = opt.widget
        theme = getattr(widget.window(), "theme", None) if widget is not None else None
        dark = getattr(theme, "value", None) == "dark"
        is_group = self._is_group(index)
        selected = bool(opt.state & QStyle.State_Selected)

        foreground = index.data(Qt.ForegroundRole)
        if foreground is not None and hasattr(foreground, "color"):
            color = foreground.color().name()
        elif selected:
            color = "#5fa8f5" if dark else "#0b63c7"
        else:
            color = "#a8c0da" if dark else "#385778"
        arrow_color = "#8d9cb2" if dark else "#6c7f98"

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        if is_group:
            open_group = bool(index.data(self.GROUP_OPEN_ROLE))
            x = option.rect.right() - self.RIGHT_PADDING - 12
            y = option.rect.center().y()
            if open_group:
                points = [
                    QPointF(x, y - 3),
                    QPointF(x + 8, y - 3),
                    QPointF(x + 4, y + 4),
                ]
            else:
                points = [
                    QPointF(x + 1, y - 4),
                    QPointF(x + 8, y),
                    QPointF(x + 1, y + 4),
                ]
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(arrow_color))
            painter.drawPolygon(QPolygonF(points))

        font = QFont(opt.font)
        if selected:
            font.setBold(True)
        text_left = self._text_left(index, option.rect)
        text_width = self._text_width(index, option.rect.width())
        layout = self._layout(text, font, text_width)
        line_count = max(1, layout.lineCount())
        text_height = line_count * max(1, QFontMetrics(font).lineSpacing())
        top = option.rect.top() + max(0.0, (option.rect.height() - text_height) / 2.0)
        painter.setPen(QColor(color))
        layout.draw(painter, QPointF(text_left, top))
        painter.restore()
