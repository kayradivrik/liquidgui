"""Interactive QPainter curve editor with smooth Bezier splines, gradient fills, hover & drag-and-drop."""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QLinearGradient, QMouseEvent, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from ..safety import (
    CurvePoint,
    EMERGENCY_LIQUID_TEMP_C,
    MAX_DUTY,
    MIN_FAN_DUTY,
    MIN_PUMP_DUTY,
    clamp_fan_duty,
    clamp_pump_duty,
)


def _build_smooth_path(pts: Sequence[QPointF]) -> QPainterPath:
    """Build a smooth horizontal-tangent cubic Bezier spline passing through all points."""
    path = QPainterPath()
    if not pts:
        return path
    path.moveTo(pts[0])
    for i in range(len(pts) - 1):
        p0 = pts[i]
        p1 = pts[i + 1]
        mid_x = (p0.x() + p1.x()) * 0.5
        path.cubicTo(QPointF(mid_x, p0.y()), QPointF(mid_x, p1.y()), p1)
    return path


class CurvePreviewWidget(QWidget):
    """Interactive pump & fan curve chart supporting mouse drag-and-drop on control nodes."""

    # Emits (kind="pump"|"fan", temp_c, new_duty_pct) when user drags a node on the chart
    point_dragged = pyqtSignal(str, int, int)

    TEMP_MIN = 20.0
    TEMP_MAX = 45.0
    HIT_RADIUS = 11.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pump_curve: List[CurvePoint] = []
        self._fan_curve: List[CurvePoint] = []
        self._current_liquid_temp: Optional[float] = None
        self._emergency_temp: float = EMERGENCY_LIQUID_TEMP_C
        self._dragging: Optional[Tuple[str, int]] = None  # ("pump"|"fan", temp_c)
        self._hovered: Optional[Tuple[str, int, int]] = None  # ("pump"|"fan", temp_c, duty)
        self.setMouseTracking(True)
        self.setMinimumHeight(218)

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

    def _plot_rect(self) -> QRectF:
        rect = self.rect()
        margin_l, margin_r, margin_t, margin_b = 42, 16, 30, 28
        return QRectF(
            margin_l,
            margin_t,
            max(10, rect.width() - margin_l - margin_r),
            max(10, rect.height() - margin_t - margin_b),
        )

    def _map_point(self, temp_c: float, duty_pct: float, plot_rect: QRectF) -> QPointF:
        t_clamped = max(self.TEMP_MIN, min(self.TEMP_MAX, temp_c))
        d_clamped = max(0.0, min(100.0, duty_pct))
        x = plot_rect.left() + ((t_clamped - self.TEMP_MIN) / (self.TEMP_MAX - self.TEMP_MIN)) * plot_rect.width()
        y = plot_rect.bottom() - (d_clamped / 100.0) * plot_rect.height()
        return QPointF(x, y)

    def _y_to_duty(self, y: float, plot_rect: QRectF) -> int:
        ratio = (plot_rect.bottom() - y) / max(1.0, plot_rect.height())
        return int(round(max(0.0, min(100.0, ratio * 100.0))))

    def _hit_test(self, pos: QPointF) -> Optional[Tuple[str, int, int]]:
        plot = self._plot_rect()
        best: Optional[Tuple[str, int, int]] = None
        best_dist = self.HIT_RADIUS

        for kind, curve in (("pump", self._pump_curve), ("fan", self._fan_curve)):
            for temp, duty in curve:
                pt = self._map_point(temp, duty, plot)
                dist = math.hypot(pos.x() - pt.x(), pos.y() - pt.y())
                if dist <= best_dist:
                    best_dist = dist
                    best = (kind, temp, duty)
        return best

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_test(event.position())
            if hit is not None:
                kind, temp, _duty = hit
                if temp < int(EMERGENCY_LIQUID_TEMP_C):
                    self._dragging = (kind, temp)
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._dragging is not None:
            kind, temp = self._dragging
            plot = self._plot_rect()
            raw_duty = self._y_to_duty(pos.y(), plot)
            safe_duty = clamp_pump_duty(raw_duty) if kind == "pump" else clamp_fan_duty(raw_duty)
            self._hovered = (kind, temp, safe_duty)
            self.point_dragged.emit(kind, temp, safe_duty)
            self.update()
            event.accept()
            return

        hit = self._hit_test(pos)
        if hit != self._hovered:
            self._hovered = hit
            if hit is not None and hit[1] < int(EMERGENCY_LIQUID_TEMP_C):
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging is not None:
            self._dragging = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event: object) -> None:
        if self._dragging is None and self._hovered is not None:
            self._hovered = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)  # type: ignore[arg-type]

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        painter.setPen(QPen(QColor("#212630"), 1))
        painter.setBrush(QBrush(QColor("#12151a")))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 7, 7)

        plot = self._plot_rect()

        # Subtle shaded floor (<30% fan) and emergency zone (>40°C)
        floor_y = self._map_point(self.TEMP_MIN, MIN_FAN_DUTY, plot).y()
        painter.fillRect(
            QRectF(plot.left(), floor_y, plot.width(), plot.bottom() - floor_y),
            QColor(224, 82, 82, 12),
        )

        emerg_x = self._map_point(self._emergency_temp, 0, plot).x()
        emerg_rect = QRectF(emerg_x, plot.top(), plot.right() - emerg_x, plot.height())
        painter.fillRect(emerg_rect, QColor(224, 82, 82, 22))

        grid_pen = QPen(QColor("#1d212a"), 1, Qt.PenStyle.SolidLine)
        painter.setFont(QFont("Sans Serif", 8))

        for duty in (0, 25, 50, 75, 100):
            y = self._map_point(self.TEMP_MIN, duty, plot).y()
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor("#788292"))
            painter.drawText(
                QRectF(4, y - 8, plot.left() - 8, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"%{duty}",
            )

        for temp in (20, 25, 30, 35, 40, 45):
            x = self._map_point(temp, 0, plot).x()
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QColor("#e05252") if temp == int(self._emergency_temp) else QColor("#788292"))
            painter.drawText(
                QRectF(x - 18, plot.bottom() + 6, 36, 16),
                Qt.AlignmentFlag.AlignCenter,
                f"{temp}°C",
            )

        # Clean "Acil Bölge" label inside >40°C danger region
        if emerg_rect.width() >= 48:
            painter.setPen(QColor(224, 82, 82, 175))
            painter.drawText(emerg_rect, Qt.AlignmentFlag.AlignCenter, "Acil\n%100")

        painter.setPen(QPen(QColor("#252a34"), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(plot)

        # Emergency threshold dashed line
        painter.setPen(QPen(QColor("#e05252"), 1.3, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(emerg_x, plot.top()), QPointF(emerg_x, plot.bottom()))

        # Smooth Bezier curves with translucent vertical gradient fill
        self._draw_curve(painter, plot, "fan", self._fan_curve, QColor("#34c77b"))
        self._draw_curve(painter, plot, "pump", self._pump_curve, QColor("#4f8cff"))

        # Live liquid temperature vertical marker
        if self._current_liquid_temp is not None:
            lx = self._map_point(self._current_liquid_temp, 0, plot).x()
            painter.setPen(QPen(QColor("#e5a039"), 1.5, Qt.PenStyle.SolidLine))
            painter.drawLine(QPointF(lx, plot.top()), QPointF(lx, plot.bottom()))

            badge = f"{self._current_liquid_temp:.1f} °C"
            badge_x = min(max(plot.left() + 4, lx - 27), plot.right() - 56)
            painter.setBrush(QBrush(QColor("#1c2029")))
            painter.setPen(QPen(QColor("#e5a039"), 1))
            painter.drawRoundedRect(QRectF(badge_x, plot.top() + 5, 52, 18), 4, 4)
            painter.setPen(QColor("#f3f5f8"))
            painter.drawText(QRectF(badge_x, plot.top() + 5, 52, 18), Qt.AlignmentFlag.AlignCenter, badge)

        # Interactive hover / drag tooltip pill
        if self._hovered is not None:
            kind, temp, duty = self._hovered
            pt = self._map_point(temp, duty, plot)
            lbl = f"{'Pompa' if kind == 'pump' else 'Fan'} {temp}°C • %{duty}"
            tw = 112.0
            tx = min(max(plot.left() + 4, pt.x() - tw / 2.0), plot.right() - tw - 4)
            ty = max(plot.top() + 4, pt.y() - 28.0)
            painter.setBrush(QBrush(QColor("#181c24")))
            painter.setPen(QPen(QColor("#4f8cff" if kind == "pump" else "#34c77b"), 1))
            painter.drawRoundedRect(QRectF(tx, ty, tw, 20), 4, 4)
            painter.setPen(QColor("#f3f5f8"))
            painter.drawText(QRectF(tx, ty, tw, 20), Qt.AlignmentFlag.AlignCenter, lbl)

        self._draw_legend(painter, plot.left(), 7)

    def _draw_curve(
        self,
        painter: QPainter,
        plot: QRectF,
        kind: str,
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

        line_path = _build_smooth_path(pts)

        # Subtle area gradient fill beneath curve
        fill_path = QPainterPath(line_path)
        fill_path.lineTo(QPointF(pts[-1].x(), plot.bottom()))
        fill_path.lineTo(QPointF(pts[0].x(), plot.bottom()))
        fill_path.closeSubpath()

        fill_grad = QLinearGradient(plot.left(), plot.top(), plot.left(), plot.bottom())
        top_c = QColor(color)
        top_c.setAlpha(32)
        bot_c = QColor(color)
        bot_c.setAlpha(0)
        fill_grad.setColorAt(0.0, top_c)
        fill_grad.setColorAt(1.0, bot_c)
        painter.fillPath(fill_path, QBrush(fill_grad))

        painter.setPen(QPen(color, 2.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line_path)

        # Control nodes (highlight when hovered/dragged)
        for temp, duty in curve:
            pt = self._map_point(temp, duty, plot)
            is_active = self._hovered is not None and self._hovered[0] == kind and self._hovered[1] == temp
            r = 5.4 if is_active else 4.0
            if is_active:
                halo = QColor(color)
                halo.setAlpha(60)
                painter.setBrush(QBrush(halo))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(pt, 9.5, 9.5)
            painter.setBrush(QBrush(color))
            painter.setPen(QPen(QColor("#12151a"), 1.6))
            painter.drawEllipse(pt, r, r)

    def _draw_legend(self, painter: QPainter, x: float, y: float) -> None:
        painter.setFont(QFont("Sans Serif", 8))
        items = [
            ("#4f8cff", f"Pompa (min %{MIN_PUMP_DUTY})"),
            ("#34c77b", f"Fan (min %{MIN_FAN_DUTY})"),
            ("#788292", "Noktaları sürükleyip ayarla"),
        ]
        cursor_x = x
        for idx, (hex_color, label) in enumerate(items):
            if idx < 2:
                painter.setBrush(QBrush(QColor(hex_color)))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(QRectF(cursor_x, y + 4, 8, 8), 2, 2)
                painter.setPen(QColor("#9ba5b5"))
                painter.drawText(QRectF(cursor_x + 12, y, 114, 16), Qt.AlignmentFlag.AlignVCenter, label)
                cursor_x += 116
            else:
                painter.setPen(QColor("#697383"))
                painter.drawText(QRectF(cursor_x + 6, y, 160, 16), Qt.AlignmentFlag.AlignVCenter, label)
