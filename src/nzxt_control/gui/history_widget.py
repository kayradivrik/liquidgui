"""Minimalist QPainter live scrolling multi-series history chart with smooth fill."""

from __future__ import annotations

from typing import List, Optional, Sequence

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from ..health import HistorySample


class HistoryChartWidget(QWidget):
    """Renders smooth rolling time-series lines for Liquid °C, CPU °C, GPU °C, and Fan %."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._samples: List[HistorySample] = []
        self.setMinimumHeight(175)

    def set_samples(self, samples: Sequence[HistorySample]) -> None:
        self._samples = list(samples)
        self.update()

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        painter.setPen(QPen(QColor("#212630"), 1))
        painter.setBrush(QBrush(QColor("#12151a")))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 7, 7)

        margin_l, margin_r, margin_t, margin_b = 36, 14, 28, 16
        plot = QRectF(
            margin_l,
            margin_t,
            max(10, rect.width() - margin_l - margin_r),
            max(10, rect.height() - margin_t - margin_b),
        )

        grid_pen = QPen(QColor("#1d212a"), 1, Qt.PenStyle.SolidLine)
        painter.setFont(QFont("Sans Serif", 8))
        for val in (0, 25, 40, 50, 75, 100):
            y = plot.bottom() - (val / 100.0) * plot.height()
            if val == 40:
                painter.setPen(QPen(QColor("#692a2e"), 1, Qt.PenStyle.DashLine))
            else:
                painter.setPen(grid_pen)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            if val != 40:
                painter.setPen(QColor("#788292"))
                painter.drawText(
                    QRectF(2, y - 8, margin_l - 6, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    str(val),
                )

        painter.setPen(QPen(QColor("#252a34"), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(plot)

        self._draw_legend(painter, margin_l, 7)

        if len(self._samples) < 2:
            painter.setPen(QColor("#6c7583"))
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter, "Veri toplanıyor...")
            return

        self._draw_series(painter, plot, [s.fan_duty_pct for s in self._samples], QColor("#34c77b"), 1.4, False)
        self._draw_series(painter, plot, [s.gpu_temp_c for s in self._samples], QColor("#9d7ff2"), 1.5, False)
        self._draw_series(painter, plot, [s.cpu_temp_c for s in self._samples], QColor("#e5a039"), 1.6, False)
        self._draw_series(painter, plot, [s.liquid_temp_c for s in self._samples], QColor("#4f8cff"), 2.2, True)

    def _draw_series(
        self,
        painter: QPainter,
        plot: QRectF,
        values: List[Optional[float]],
        color: QColor,
        width: float,
        fill_area: bool,
    ) -> None:
        count = len(values)
        if count < 2:
            return

        segments: List[List[QPointF]] = []
        current: List[QPointF] = []
        for idx, val in enumerate(values):
            if val is None:
                if len(current) >= 2:
                    segments.append(current)
                current = []
                continue
            x = plot.left() + (idx / (count - 1)) * plot.width()
            clamped = max(0.0, min(100.0, float(val)))
            y = plot.bottom() - (clamped / 100.0) * plot.height()
            current.append(QPointF(x, y))
        if len(current) >= 2:
            segments.append(current)

        for seg in segments:
            path = QPainterPath()
            path.moveTo(seg[0])
            for i in range(len(seg) - 1):
                p0, p1 = seg[i], seg[i + 1]
                mid_x = (p0.x() + p1.x()) * 0.5
                path.cubicTo(QPointF(mid_x, p0.y()), QPointF(mid_x, p1.y()), p1)

            if fill_area:
                fill = QPainterPath(path)
                fill.lineTo(QPointF(seg[-1].x(), plot.bottom()))
                fill.lineTo(QPointF(seg[0].x(), plot.bottom()))
                fill.closeSubpath()
                grad = QLinearGradient(plot.left(), plot.top(), plot.left(), plot.bottom())
                top_c = QColor(color)
                top_c.setAlpha(36)
                bot_c = QColor(color)
                bot_c.setAlpha(0)
                grad.setColorAt(0.0, top_c)
                grad.setColorAt(1.0, bot_c)
                painter.fillPath(fill, QBrush(grad))

            painter.setPen(QPen(color, width))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

    def _draw_legend(self, painter: QPainter, x: float, y: float) -> None:
        painter.setFont(QFont("Sans Serif", 8))
        items = [
            ("#4f8cff", "Sıvı °C"),
            ("#e5a039", "CPU °C"),
            ("#9d7ff2", "GPU °C"),
            ("#34c77b", "Fan %"),
        ]
        cx = x
        for hx, label in items:
            painter.setBrush(QBrush(QColor(hx)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(cx, y + 4, 8, 8), 2, 2)
            painter.setPen(QColor("#9ba5b5"))
            painter.drawText(QRectF(cx + 12, y, 56, 15), Qt.AlignmentFlag.AlignVCenter, label)
            cx += 68
