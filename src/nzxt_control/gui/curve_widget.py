"""Minimalist QPainter widget to visualize liquid-temperature fan & pump curves."""

from __future__ import annotations

from typing import List, Optional, Sequence

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from ..safety import (
    CurvePoint,
    EMERGENCY_LIQUID_TEMP_C,
    MIN_FAN_DUTY,
    MIN_PUMP_DUTY,
)


class CurvePreviewWidget(QWidget):
    """Renders pump & fan curves against liquid temperature with live marker and failsafe line."""

    TEMP_MIN = 20.0
    TEMP_MAX = 45.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pump_curve: List[CurvePoint] = []
        self._fan_curve: List[CurvePoint] = []
        self._current_liquid_temp: Optional[float] = None
        self._emergency_temp: float = EMERGENCY_LIQUID_TEMP_C
        self.setMinimumHeight(205)

    def set_curves(
        self,
        pump_curve: Sequence[CurvePoint],
        fan_curve: Sequence[CurvePoint],
        emergency_temp: float = EMERGENCY_LIQUID_TEMP_C,
    ) -> None:
        self._pump_curve = list(pump_curve)
        self._fan_curve = list(fan_curve)
        self._emergency_temp = emergency_temp
        self.update()

    def set_current_liquid_temp(self, temp_c: Optional[float]) -> None:
        self._current_liquid_temp = temp_c
        self.update()

    def _map_point(self, temp_c: float, duty_pct: float, plot_rect: QRectF) -> QPointF:
        t_clamped = max(self.TEMP_MIN, min(self.TEMP_MAX, temp_c))
        d_clamped = max(0.0, min(100.0, duty_pct))
        x = plot_rect.left() + ((t_clamped - self.TEMP_MIN) / (self.TEMP_MAX - self.TEMP_MIN)) * plot_rect.width()
        y = plot_rect.bottom() - (d_clamped / 100.0) * plot_rect.height()
        return QPointF(x, y)

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        painter.setPen(QPen(QColor("#222730"), 1))
        painter.setBrush(QBrush(QColor("#13161b")))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)

        margin_l, margin_r, margin_t, margin_b = 42, 16, 28, 28
        plot = QRectF(
            margin_l,
            margin_t,
            max(10, rect.width() - margin_l - margin_r),
            max(10, rect.height() - margin_t - margin_b),
        )

        # Subtle shaded floor (<30% fan) and emergency zone (>40°C)
        floor_y = self._map_point(self.TEMP_MIN, MIN_FAN_DUTY, plot).y()
        painter.fillRect(
            QRectF(plot.left(), floor_y, plot.width(), plot.bottom() - floor_y),
            QColor(224, 82, 82, 14),
        )

        emerg_x = self._map_point(self._emergency_temp, 0, plot).x()
        painter.fillRect(
            QRectF(emerg_x, plot.top(), plot.right() - emerg_x, plot.height()),
            QColor(224, 82, 82, 20),
        )

        grid_pen = QPen(QColor("#1f232c"), 1, Qt.PenStyle.SolidLine)
        painter.setFont(QFont("Sans Serif", 8))

        for duty in (0, 25, 50, 75, 100):
            y = self._map_point(self.TEMP_MIN, duty, plot).y()
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor("#7c8594"))
            painter.drawText(
                QRectF(4, y - 8, margin_l - 8, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"%{duty}",
            )

        for temp in (20, 25, 30, 35, 40, 45):
            x = self._map_point(temp, 0, plot).x()
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QColor("#e05252") if temp == int(self._emergency_temp) else QColor("#7c8594"))
            painter.drawText(
                QRectF(x - 18, plot.bottom() + 5, 36, 16),
                Qt.AlignmentFlag.AlignCenter,
                f"{temp}°C",
            )

        painter.setPen(QPen(QColor("#262b35"), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(plot)

        # Emergency threshold line
        painter.setPen(QPen(QColor("#e05252"), 1.2, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(emerg_x, plot.top()), QPointF(emerg_x, plot.bottom()))

        # Curves: muted emerald (fan) and calm steel blue (pump)
        self._draw_curve(painter, plot, self._fan_curve, QColor("#34c77b"))
        self._draw_curve(painter, plot, self._pump_curve, QColor("#4f8cff"))

        # Live liquid temperature indicator
        if self._current_liquid_temp is not None:
            lx = self._map_point(self._current_liquid_temp, 0, plot).x()
            painter.setPen(QPen(QColor("#e5a039"), 1.5, Qt.PenStyle.SolidLine))
            painter.drawLine(QPointF(lx, plot.top()), QPointF(lx, plot.bottom()))

            badge = f"{self._current_liquid_temp:.1f}°C"
            badge_x = min(max(plot.left() + 4, lx - 24), plot.right() - 52)
            painter.setBrush(QBrush(QColor("#222731")))
            painter.setPen(QPen(QColor("#e5a039"), 1))
            painter.drawRoundedRect(QRectF(badge_x, plot.top() + 5, 48, 17), 3, 3)
            painter.setPen(QColor("#f3f5f8"))
            painter.drawText(QRectF(badge_x, plot.top() + 5, 48, 17), Qt.AlignmentFlag.AlignCenter, badge)

        self._draw_legend(painter, margin_l, 7)

    def _draw_curve(
        self,
        painter: QPainter,
        plot: QRectF,
        curve: Sequence[CurvePoint],
        color: QColor,
    ) -> None:
        if not curve:
            return

        pts: List[QPointF] = []
        first_t, first_d = curve[0]
        if first_t > self.TEMP_MIN:
            pts.append(self._map_point(self.TEMP_MIN, first_d, plot))
        for temp, duty in curve:
            pts.append(self._map_point(temp, duty, plot))
        last_t, last_d = curve[-1]
        if last_t < self.TEMP_MAX:
            pts.append(self._map_point(self.TEMP_MAX, last_d, plot))

        path = QPainterPath()
        path.moveTo(pts[0])
        for p in pts[1:]:
            path.lineTo(p)

        painter.setPen(QPen(color, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        painter.setBrush(QBrush(color))
        painter.setPen(QPen(QColor("#13161b"), 1.5))
        for temp, duty in curve:
            painter.drawEllipse(self._map_point(temp, duty, plot), 3.6, 3.6)

    def _draw_legend(self, painter: QPainter, x: float, y: float) -> None:
        painter.setFont(QFont("Sans Serif", 8))
        items = [
            ("#4f8cff", f"Pompa (min %{MIN_PUMP_DUTY})"),
            ("#34c77b", f"Fan (min %{MIN_FAN_DUTY})"),
            ("#e05252", f"Acil %100 (>{int(self._emergency_temp)}°C)"),
        ]
        cursor_x = x
        for hex_color, label in items:
            painter.setBrush(QBrush(QColor(hex_color)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(cursor_x, y + 4, 8, 8), 2, 2)
            painter.setPen(QColor("#9aa5b5"))
            painter.drawText(QRectF(cursor_x + 12, y, 118, 16), Qt.AlignmentFlag.AlignVCenter, label)
            cursor_x += 116
