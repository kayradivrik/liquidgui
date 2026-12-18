"""PyQt6 application entry point and refined matte dark design system for Arch Linux."""

from __future__ import annotations

import argparse
import signal
import sys
from pathlib import Path
from typing import Optional

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication

from ..config import load_config
from ..liquidctl_client import LiquidctlClient, MockLiquidctlClient
from .main_window import MainWindow

# Disciplined neutral charcoal design system with a single calm steel-blue accent (#4f8cff).
# Fusion style + explicit QSS guarantees identical crisp visuals across KDE, Hyprland, GNOME & i3.
DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #101216;
    color: #e6e9ef;
    font-family: "Inter", "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 13px;
}

/* Header Typography */
#titleLabel {
    font-size: 16px;
    font-weight: 700;
    color: #f4f6fa;
    letter-spacing: -0.2px;
}

#subtitleLabel {
    font-size: 11px;
    color: #7c8696;
}

#sectionTitle {
    font-size: 13px;
    font-weight: 600;
    color: #e1e5ed;
    letter-spacing: 0.1px;
}

#subSectionTitle {
    font-size: 12px;
    font-weight: 600;
    color: #d2d8e2;
}

#mutedLabel, #footerLabel {
    font-size: 11px;
    color: #788292;
}

/* Elevated Surfaces */
#panelCard {
    background-color: #16191f;
    border: 1px solid #232832;
    border-radius: 10px;
}

#subCard {
    background-color: #12151a;
    border: 1px solid #212630;
    border-radius: 7px;
}

#kpiCard {
    background-color: #12151a;
    border: 1px solid #222731;
    border-radius: 7px;
}

#kpiCardPrimary {
    background-color: #12161e;
    border: 1px solid #26334a;
    border-radius: 7px;
}

#kpiCaption {
    font-size: 11px;
    font-weight: 500;
    color: #7c8696;
}

#kpiValue {
    font-size: 21px;
    font-weight: 700;
    color: #f3f5f9;
}

#kpiSub {
    font-size: 11px;
    color: #747e8e;
}

#profileBadge {
    background-color: #1b2029;
    color: #aeb8c7;
    border: 1px solid #29303d;
    border-radius: 5px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}

#channelTag {
    background-color: #1c212b;
    color: #a6b3c6;
    border: 1px solid #2b3240;
    border-radius: 4px;
    padding: 2px 7px;
    font-size: 11px;
    font-weight: 600;
}

#rpmBadge {
    color: #9ba6b7;
    font-size: 12px;
    font-weight: 600;
}

/* Crisp Underline Tabs */
QTabWidget#studioTabs::pane {
    border: none;
    border-top: 1px solid #232832;
    background-color: transparent;
    padding-top: 12px;
}

QTabWidget#studioTabs QTabBar::tab {
    background-color: transparent;
    color: #7e8796;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 14px;
    margin-right: 2px;
    font-size: 12px;
    font-weight: 600;
}

QTabWidget#studioTabs QTabBar::tab:hover {
    color: #cfd6e2;
}

QTabWidget#studioTabs QTabBar::tab:selected {
    color: #f4f6fa;
    border-bottom: 2px solid #4f8cff;
}

/* Tables */
QTableWidget {
    background-color: #12151a;
    border: 1px solid #212630;
    border-radius: 7px;
    gridline-color: #1b1f28;
    color: #e4e7ec;
    outline: none;
}

QTableWidget::item {
    padding: 5px 10px;
    border-bottom: 1px solid #1a1e26;
}

QHeaderView::section {
    background-color: #161a21;
    color: #848e9e;
    font-weight: 600;
    font-size: 11px;
    padding: 7px 10px;
    border: none;
    border-bottom: 1px solid #232832;
}

/* Buttons — Clean Hierarchy */
QPushButton {
    background-color: #1c2028;
    color: #dce1ea;
    border: 1px solid #2a303c;
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #242934;
    border-color: #384050;
}

QPushButton:pressed {
    background-color: #181c23;
}

QPushButton:disabled {
    background-color: #14171d;
    color: #505866;
    border-color: #1e222a;
}

QPushButton#primaryButton {
    background-color: #3a76e5;
    color: #ffffff;
    border: 1px solid #4f8cff;
    font-weight: 600;
    padding: 8px 16px;
    border-radius: 6px;
}

QPushButton#primaryButton:hover {
    background-color: #4984f0;
}

QPushButton#primaryButton:pressed {
    background-color: #3168cf;
}

QPushButton#secondaryButton {
    background-color: #191d25;
    color: #cfd6e0;
    border: 1px solid #2a303c;
    padding: 8px 14px;
    border-radius: 6px;
}

QPushButton#secondaryButton:hover {
    background-color: #222731;
    border-color: #384050;
}

/* Connected Segmented Controls (Profiles & RGB Channels) */
QPushButton#segLeft, QPushButton#segMid, QPushButton#segRight {
    background-color: #181c23;
    color: #9ba5b5;
    border: 1px solid #262c37;
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 500;
}

QPushButton#segLeft {
    border-top-left-radius: 6px;
    border-bottom-left-radius: 6px;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    border-right: none;
}

QPushButton#segMid {
    border-radius: 0px;
    border-right: none;
}

QPushButton#segRight {
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
}

QPushButton#segLeft:hover, QPushButton#segMid:hover, QPushButton#segRight:hover {
    background-color: #20252f;
    color: #e4e7ec;
}

QPushButton#segLeft:checked, QPushButton#segMid:checked, QPushButton#segRight:checked {
    background-color: #1b2940;
    color: #ffffff;
    border: 1px solid #4f8cff;
    font-weight: 600;
}

QPushButton#presetButton {
    background-color: #171b22;
    color: #aab4c3;
    border: 1px solid #252b36;
    border-radius: 5px;
    padding: 6px 10px;
    font-size: 12px;
    font-weight: 500;
}

QPushButton#presetButton:hover {
    background-color: #202631;
    color: #f1f4f8;
    border-color: #364052;
}

QPushButton#miniButton {
    background-color: #1a1e26;
    color: #c5cdd9;
    border: 1px solid #29303c;
    border-radius: 5px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 500;
}

QPushButton#miniButton:hover {
    background-color: #232833;
    border-color: #3a4354;
}

QPushButton#turboButton {
    background-color: #191d25;
    color: #d3d9e3;
    border: 1px solid #2c3340;
    border-radius: 6px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
}

QPushButton#turboButton:hover {
    background-color: #222833;
    border-color: #4f8cff;
}

/* Inputs & Bespoke Spinboxes */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #101318;
    color: #e8ecf2;
    border: 1px solid #272d38;
    border-radius: 5px;
    padding: 4px 8px;
    font-size: 12px;
    selection-background-color: #28416b;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #4f8cff;
}

QSpinBox, QDoubleSpinBox {
    padding-right: 22px;
}

QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 18px;
    background-color: #181c24;
    border-left: 1px solid #252b36;
    border-top-right-radius: 4px;
}

QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 18px;
    background-color: #181c24;
    border-left: 1px solid #252b36;
    border-top: 1px solid #212630;
    border-bottom-right-radius: 4px;
}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
    background-color: #242a36;
}

QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    background-color: #14171d;
    color: #67707e;
    border-color: #1e222a;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QComboBox QAbstractItemView {
    background-color: #16191f;
    color: #e4e7ec;
    border: 1px solid #2c3340;
    border-radius: 6px;
    padding: 4px;
    selection-background-color: #22324d;
}

/* Checkboxes */
QCheckBox {
    color: #cfd6e0;
    font-size: 12px;
    spacing: 8px;
}

QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #374050;
    background-color: #101318;
}

QCheckBox::indicator:hover {
    border-color: #4f8cff;
}

QCheckBox::indicator:checked {
    background-color: #3a76e5;
    border-color: #4f8cff;
}

/* Sliders */
QSlider::groove:horizontal {
    height: 4px;
    background: #232832;
    border-radius: 2px;
}

QSlider::sub-page:horizontal {
    background: #4f8cff;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    background: #f1f4f8;
    border: 2px solid #4f8cff;
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 7px;
}

QSlider::handle:horizontal:hover {
    background: #ffffff;
}

/* Progress Bars */
QProgressBar#dutyBar, QProgressBar#pumpBar {
    background-color: #1e232c;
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
    background-color: #111419;
    color: #b4becd;
    border: 1px solid #212630;
    border-radius: 6px;
    font-size: 11px;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
    padding: 5px;
    outline: none;
}

QListWidget#eventList::item {
    padding: 3px 4px;
    border-radius: 3px;
}

QListWidget#eventList::item:selected {
    background-color: #1d2a40;
    color: #f3f5f8;
}

/* Subtle dark scrollbars */
QScrollArea {
    background-color: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 6px;
    margin: 2px 0;
}

QScrollBar::handle:vertical {
    background: #2a303c;
    border-radius: 3px;
    min-height: 28px;
}

QScrollBar::handle:vertical:hover {
    background: #3d4657;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QMenu {
    background-color: #16191f;
    color: #e4e7ec;
    border: 1px solid #2a303c;
    border-radius: 6px;
    padding: 4px;
}

QMenu::item {
    padding: 6px 20px 6px 12px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #1f2b3f;
}

QMenu::separator {
    height: 1px;
    background: #232832;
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

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("NZXT Control")
    app.setQuitOnLastWindowClosed(False)
    font = app.font()
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)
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
