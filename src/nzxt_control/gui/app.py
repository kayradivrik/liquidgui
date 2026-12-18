"""PyQt6 application entry point and restrained, minimalist dark design system."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import QApplication

from ..config import load_config
from ..liquidctl_client import LiquidctlClient, MockLiquidctlClient
from .main_window import MainWindow

# Disciplined neutral charcoal palette with a single calm steel-blue accent (#4f8cff).
# Semantic colors (green/amber/red) are reserved strictly for live telemetry & alerts.
DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #111317;
    color: #e4e7ec;
    font-family: "Inter", "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 13px;
}

/* Header */
#titleLabel {
    font-size: 16px;
    font-weight: 600;
    color: #f3f5f8;
    letter-spacing: -0.2px;
}

#subtitleLabel {
    font-size: 12px;
    color: #828b99;
}

#sectionTitle {
    font-size: 13px;
    font-weight: 600;
    color: #dce1e9;
}

#subSectionTitle {
    font-size: 12px;
    font-weight: 600;
    color: #cfd5df;
}

#mutedLabel, #footerLabel {
    font-size: 11px;
    color: #7c8594;
}

/* Surfaces */
#panelCard {
    background-color: #171a20;
    border: 1px solid #242933;
    border-radius: 8px;
}

#subCard, #kpiCard {
    background-color: #13161b;
    border: 1px solid #222730;
    border-radius: 6px;
}

#kpiCaption {
    font-size: 11px;
    font-weight: 500;
    color: #7c8594;
}

#kpiValue {
    font-size: 20px;
    font-weight: 700;
    color: #f1f4f8;
}

#kpiSub {
    font-size: 11px;
    color: #7c8594;
}

#profileBadge {
    background-color: #1d222b;
    color: #b8c2d1;
    border: 1px solid #2a303c;
    border-radius: 4px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}

#channelTag {
    background-color: #1f242e;
    color: #a7b4c7;
    border: 1px solid #2d3340;
    border-radius: 4px;
    padding: 2px 7px;
    font-size: 11px;
    font-weight: 600;
}

#rpmBadge {
    color: #9aa5b5;
    font-size: 12px;
    font-weight: 600;
}

/* Clean Underline Tabs */
QTabWidget#studioTabs::pane {
    border: none;
    border-top: 1px solid #242933;
    background-color: transparent;
    padding-top: 10px;
}

QTabWidget#studioTabs QTabBar::tab {
    background-color: transparent;
    color: #828b99;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 7px 13px;
    margin-right: 4px;
    font-size: 12px;
    font-weight: 600;
}

QTabWidget#studioTabs QTabBar::tab:hover {
    color: #cfd6e0;
}

QTabWidget#studioTabs QTabBar::tab:selected {
    color: #f3f5f8;
    border-bottom: 2px solid #4f8cff;
}

/* Tables */
QTableWidget {
    background-color: #13161b;
    border: 1px solid #222730;
    border-radius: 6px;
    gridline-color: #1e222b;
    color: #e4e7ec;
}

QTableWidget::item {
    padding: 4px 8px;
}

QHeaderView::section {
    background-color: #181c22;
    color: #8b95a5;
    font-weight: 600;
    font-size: 11px;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid #242933;
}

/* Buttons — disciplined 3-tier hierarchy */
QPushButton {
    background-color: #1f232b;
    color: #dce1e9;
    border: 1px solid #2d333f;
    border-radius: 5px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #262b35;
    border-color: #3a4252;
}

QPushButton:pressed {
    background-color: #1a1e25;
}

QPushButton:disabled {
    background-color: #16191f;
    color: #535b68;
    border-color: #20242c;
}

QPushButton#primaryButton {
    background-color: #3b78e7;
    color: #ffffff;
    border: 1px solid #4f8cff;
    font-weight: 600;
    padding: 8px 14px;
}

QPushButton#primaryButton:hover {
    background-color: #4b86f0;
}

QPushButton#secondaryButton {
    background-color: #1c2028;
    color: #cfd5df;
    border: 1px solid #2b313d;
    padding: 8px 12px;
}

QPushButton#profileButton, QPushButton#channelTabButton, QPushButton#presetButton {
    background-color: #1a1e26;
    color: #aeb7c4;
    border: 1px solid #282e39;
    padding: 7px 10px;
    font-weight: 500;
}

QPushButton#profileButton:hover, QPushButton#channelTabButton:hover, QPushButton#presetButton:hover {
    background-color: #222731;
    color: #e4e7ec;
}

QPushButton#profileButton:checked, QPushButton#channelTabButton:checked {
    background-color: #1c2a42;
    color: #ffffff;
    border: 1px solid #4f8cff;
    font-weight: 600;
}

QPushButton#miniButton {
    padding: 4px 9px;
    font-size: 11px;
}

QPushButton#turboButton {
    background-color: #1c2028;
    color: #d6dce6;
    border: 1px solid #303744;
    border-radius: 5px;
    padding: 5px 11px;
    font-size: 12px;
    font-weight: 600;
}

QPushButton#turboButton:hover {
    background-color: #252b36;
    border-color: #4f8cff;
}

/* Inputs */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #111419;
    color: #e8ecf2;
    border: 1px solid #2a303c;
    border-radius: 5px;
    padding: 4px 8px;
    font-size: 12px;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #4f8cff;
}

QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    background-color: #15181e;
    color: #6c7583;
    border-color: #21252e;
}

QComboBox::drop-down {
    border: none;
    width: 20px;
}

QComboBox QAbstractItemView {
    background-color: #171a20;
    color: #e4e7ec;
    border: 1px solid #2d333f;
    selection-background-color: #24344d;
}

/* Checkboxes */
QCheckBox {
    color: #cfd5df;
    font-size: 12px;
    spacing: 7px;
}

QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 3px;
    border: 1px solid #3a4252;
    background-color: #111419;
}

QCheckBox::indicator:hover {
    border-color: #4f8cff;
}

QCheckBox::indicator:checked {
    background-color: #3b78e7;
    border-color: #4f8cff;
}

/* Sliders */
QSlider::groove:horizontal {
    height: 4px;
    background: #252a34;
    border-radius: 2px;
}

QSlider::sub-page:horizontal {
    background: #4f8cff;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    background: #e4e7ec;
    border: 1px solid #4f8cff;
    width: 13px;
    height: 13px;
    margin: -5px 0;
    border-radius: 7px;
}

/* Progress Bars */
QProgressBar#dutyBar, QProgressBar#pumpBar {
    background-color: #20242d;
    border: none;
    border-radius: 2px;
}

QProgressBar#dutyBar::chunk {
    background-color: #34c77b;
    border-radius: 2px;
}

QProgressBar#pumpBar::chunk {
    background-color: #4f8cff;
    border-radius: 2px;
}

/* Event List */
QListWidget#eventList {
    background-color: #13161b;
    color: #b8c2d1;
    border: 1px solid #222730;
    border-radius: 6px;
    font-size: 11px;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
    padding: 4px;
}

/* Subtle dark scrollbars */
QScrollArea {
    background-color: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #2c323e;
    border-radius: 3px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #3d4556;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QMenu {
    background-color: #171a20;
    color: #e4e7ec;
    border: 1px solid #2a303c;
    padding: 4px;
}

QMenu::item {
    padding: 5px 18px 5px 12px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #222b3a;
}

QMenu::separator {
    height: 1px;
    background: #252a34;
    margin: 4px 6px;
}
"""


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="NZXT Kraken X & Smart Device V2 İzleme ve Kontrol Arayüzü"
    )
    parser.add_argument("--config", type=Path, default=None, help="Yapılandırma JSON dosyası yolu")
    parser.add_argument("--state-path", type=Path, default=None, help="Daemon canlı durum JSON yolu")
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="Uygulamayı doğrudan sistem tepsisinde küçültülmüş olarak başlat",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Fiziksel NZXT donanımı olmadan simülasyon verileriyle aç",
    )
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    client: LiquidctlClient = (
        MockLiquidctlClient(
            kraken_match=cfg.kraken_match,
            smart_device_match=cfg.smart_device_match,
            smart_device_channel=cfg.smart_device_channel,
        )
        if args.mock
        else LiquidctlClient(
            kraken_match=cfg.kraken_match,
            smart_device_match=cfg.smart_device_match,
            smart_device_channel=cfg.smart_device_channel,
        )
    )

    app = QApplication(sys.argv)
    app.setApplicationName("NZXT Control")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(DARK_STYLESHEET)

    window = MainWindow(
        client=client,
        config_path=args.config,
        state_path=args.state_path,
        mock_mode=args.mock,
    )
    if args.minimized and window._tray is not None:
        window.hide()
    else:
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
