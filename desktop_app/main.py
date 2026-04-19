"""PyQt6 BLE controller for the ESP32-C3 PWM firmware."""

import asyncio
import csv
import struct
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QLayout,
    QVBoxLayout,
    QWidget,
)

from ble_client import BLEClient

PWM_PINS = (5, 6, 7)
MIN_FREQUENCY = 80
MAX_FREQUENCY = 120
MIN_DUTY = 0.0
MAX_DUTY = 100.0
DUTY_STEP = 0.1
PWM_FLAG_OUTPUT_INVERT = 0x01

AUTO_APPLY_DEBOUNCE_MS = 350
SCRIPT_DEFAULT_DURATION_MS = 1000
SCRIPT_MAX_LOOP_COUNT = 999

COLOR_BG = "#0b1220"
COLOR_PANEL = "#111827"
COLOR_PANEL_ALT = "#0f172a"
COLOR_BORDER = "#223045"
COLOR_TEXT = "#e6edf5"
COLOR_TEXT_MUTED = "#97a6ba"
COLOR_ACCENT = "#38bdf8"
COLOR_ACCENT_ALT = "#0ea5e9"
COLOR_WARNING = "#f59e0b"
COLOR_DANGER = "#ef4444"
COLOR_SUCCESS = "#22c55e"

CHANNEL_COLORS = {
    5: QColor("#2dd4bf"),
    6: QColor("#fb923c"),
    7: QColor("#f87171"),
}


@dataclass(frozen=True)
class ChannelConfig:
    pin: int
    duty: float
    inverted: bool


@dataclass(frozen=True)
class PwmState:
    frequency: int
    channels: tuple[ChannelConfig, ...]


@dataclass(frozen=True)
class ScriptStep:
    duration_ms: int
    state: PwmState
    note: str = ""


class AsyncWorker(QThread):
    """Run one coroutine in its own event loop."""

    error = pyqtSignal(str)
    result = pyqtSignal(object)

    def __init__(self, coro):
        super().__init__()
        self._coro = coro

    def run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            result = loop.run_until_complete(self._coro)
        except Exception as exc:
            self.error.emit(str(exc))
        else:
            self.result.emit(result)
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            asyncio.set_event_loop(None)
            loop.close()


class BLEScanThread(QThread):
    """Scan BLE devices without blocking the Qt main thread."""

    devices_found = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, ble_client: BLEClient):
        super().__init__()
        self._ble_client = ble_client

    def run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            devices = loop.run_until_complete(self._ble_client.scan_devices())
        except Exception as exc:
            self.error.emit(str(exc))
        else:
            self.devices_found.emit(devices)
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            asyncio.set_event_loop(None)
            loop.close()


class PwmWaveformPreview(QWidget):
    """Draw a one-period preview of the three PWM outputs."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._state = PwmState(
            frequency=100,
            channels=tuple(ChannelConfig(pin, 50.0, False) for pin in PWM_PINS),
        )
        self.setMinimumHeight(320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def minimumSizeHint(self) -> QSize:
        return QSize(360, 320)

    def set_pwm_state(self, state: PwmState):
        self._state = state
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.fillRect(self.rect(), QColor(COLOR_PANEL))
        canvas = self.rect().adjusted(14, 14, -14, -14)
        metrics = painter.fontMetrics()
        header_height = metrics.height() + 4
        title_rect = QRectF(canvas.left(), canvas.top(), canvas.width(), header_height)

        painter.setPen(QPen(QColor(COLOR_TEXT), 1.0))
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Waveform Preview")
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"1 period = {1000.0 / self._state.frequency:.2f} ms",
        )

        graph_rect = QRectF(
            canvas.left(),
            title_rect.bottom() + 10,
            canvas.width(),
            max(20.0, canvas.height() - header_height - 18.0),
        )
        row_height = graph_rect.height() / max(1, len(self._state.channels))

        for index, channel in enumerate(self._state.channels):
            row_rect = QRectF(
                graph_rect.left(),
                graph_rect.top() + index * row_height + 4,
                graph_rect.width(),
                row_height - 8,
            )
            self._draw_channel(painter, row_rect, channel)

    def _draw_channel(self, painter: QPainter, row_rect: QRectF, channel: ChannelConfig):
        metrics = painter.fontMetrics()
        line_height = metrics.height()
        label_width = min(168.0, max(106.0, row_rect.width() * 0.30))
        graph_left = row_rect.left() + label_width
        graph_right = row_rect.right() - 14.0
        graph_width = max(72.0, graph_right - graph_left)
        graph_top = row_rect.top() + 16.0
        graph_bottom = row_rect.bottom() - 18.0

        painter.setPen(QPen(QColor(COLOR_BORDER), 1.0))
        painter.setBrush(QColor(COLOR_PANEL_ALT))
        painter.drawRoundedRect(row_rect, 14.0, 14.0)

        color = CHANNEL_COLORS.get(channel.pin, QColor(COLOR_ACCENT))
        painter.setPen(QPen(color, 1.0))
        label_rect = QRectF(row_rect.left() + 12.0, row_rect.top() + 8.0, label_width - 18.0, line_height + 2.0)
        painter.drawText(
            label_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"GPIO{channel.pin}",
        )

        painter.setPen(QPen(QColor(COLOR_TEXT_MUTED), 1.0))
        mode_text = metrics.elidedText(
            f"{channel.duty:.1f}% | {'INV' if channel.inverted else 'NOR'}",
            Qt.TextElideMode.ElideRight,
            int(label_width - 18.0),
        )
        painter.drawText(
            QRectF(row_rect.left() + 12.0, label_rect.bottom() + 2.0, label_width - 18.0, line_height + 2.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            mode_text,
        )

        actual_high_pct = 100.0 - channel.duty if channel.inverted else channel.duty
        high_ms = (1000.0 / self._state.frequency) * actual_high_pct / 100.0
        high_text = metrics.elidedText(
            f"High {high_ms:.2f} ms",
            Qt.TextElideMode.ElideRight,
            int(label_width - 18.0),
        )
        painter.drawText(
            QRectF(row_rect.left() + 12.0, row_rect.top() + 12.0 + 2.0 * (line_height + 2.0), label_width - 18.0, line_height + 2.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            high_text,
        )

        transition_x = graph_left + graph_width * (channel.duty / 100.0)
        end_x = graph_left + graph_width
        start_y = graph_top if not channel.inverted else graph_bottom
        end_y = graph_bottom if not channel.inverted else graph_top

        painter.setPen(QPen(QColor("#31445f"), 1.0, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(graph_left, graph_top), QPointF(end_x, graph_top))
        painter.drawLine(QPointF(graph_left, graph_bottom), QPointF(end_x, graph_bottom))

        waveform = QPainterPath(QPointF(graph_left, start_y))
        waveform.lineTo(QPointF(transition_x, start_y))
        waveform.lineTo(QPointF(transition_x, end_y))
        waveform.lineTo(QPointF(end_x, end_y))

        painter.setPen(QPen(color, 3.0))
        painter.drawPath(waveform)

        painter.setPen(QPen(QColor(COLOR_TEXT_MUTED), 1.0))
        time_label_height = line_height + 2.0
        painter.drawText(
            QRectF(graph_left, row_rect.bottom() - time_label_height - 4.0, 50.0, time_label_height),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "0 ms",
        )
        painter.drawText(
            QRectF(end_x - 92.0, row_rect.bottom() - time_label_height - 4.0, 92.0, time_label_height),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{1000.0 / self._state.frequency:.2f} ms",
        )


class PwmChannelEditor(QFrame):
    """One row of PWM controls for a GPIO pin."""

    changed = pyqtSignal()

    def __init__(self, pin: int, color: QColor, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.pin = pin
        self._color = color
        self._frequency = 100
        self._build_ui()
        self._update_metrics()

    def _build_ui(self):
        self.setObjectName(f"channelEditor{self.pin}")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel(f"GPIO{self.pin}")
        title.setStyleSheet(f"color: {self._color.name()}; font-size: 16px; font-weight: 700;")
        header.addWidget(title)

        self.polarity_combo = QComboBox()
        self.polarity_combo.addItem("Non-inverted", False)
        self.polarity_combo.addItem("Inverted", True)
        self.polarity_combo.setMinimumWidth(138)
        self.polarity_combo.currentIndexChanged.connect(self._emit_changed)
        header.addWidget(self.polarity_combo)

        header.addStretch()
        layout.addLayout(header)

        duty_row = QHBoxLayout()
        duty_row.addWidget(QLabel("Duty"))

        self.duty_slider = QSlider(Qt.Orientation.Horizontal)
        self.duty_slider.setRange(0, 1000)
        self.duty_slider.setSingleStep(1)
        self.duty_slider.setPageStep(25)
        self.duty_slider.valueChanged.connect(self._on_slider_changed)
        duty_row.addWidget(self.duty_slider, 1)

        self.duty_spin = QDoubleSpinBox()
        self.duty_spin.setRange(MIN_DUTY, MAX_DUTY)
        self.duty_spin.setSingleStep(DUTY_STEP)
        self.duty_spin.setDecimals(1)
        self.duty_spin.setMinimumWidth(88)
        self.duty_spin.valueChanged.connect(self._on_spin_changed)
        duty_row.addWidget(self.duty_spin)
        layout.addLayout(duty_row)

        quick_row = QHBoxLayout()
        for label, duty in (("0%", 0.0), ("50%", 50.0), ("100%", 100.0)):
            button = QPushButton(label)
            button.setProperty("compact", True)
            button.clicked.connect(lambda _checked=False, value=duty: self.set_duty(value, emit_change=True))
            quick_row.addWidget(button)
        quick_row.addStretch()
        layout.addLayout(quick_row)

        self.metrics_label = QLabel()
        self.metrics_label.setWordWrap(True)
        self.metrics_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.metrics_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        layout.addWidget(self.metrics_label)

        self.set_duty(50.0, emit_change=False)

    def _on_slider_changed(self, value: int):
        self.set_duty(value / 10.0, emit_change=True)

    def _on_spin_changed(self, value: float):
        self.set_duty(float(value), emit_change=True)

    def _emit_changed(self):
        self._update_metrics()
        self.changed.emit()

    def set_frequency(self, frequency: int):
        self._frequency = frequency
        self._update_metrics()

    def set_duty(self, duty: float, emit_change: bool):
        normalized = round(max(MIN_DUTY, min(MAX_DUTY, duty)), 1)
        slider_value = int(round(normalized * 10.0))

        if self.duty_slider.value() != slider_value:
            self.duty_slider.blockSignals(True)
            self.duty_slider.setValue(slider_value)
            self.duty_slider.blockSignals(False)

        if abs(self.duty_spin.value() - normalized) > 1e-9:
            self.duty_spin.blockSignals(True)
            self.duty_spin.setValue(normalized)
            self.duty_spin.blockSignals(False)

        self._update_metrics()
        if emit_change:
            self.changed.emit()

    def set_inverted(self, inverted: bool, emit_change: bool):
        index = self.polarity_combo.findData(inverted)
        if index >= 0 and self.polarity_combo.currentIndex() != index:
            self.polarity_combo.blockSignals(True)
            self.polarity_combo.setCurrentIndex(index)
            self.polarity_combo.blockSignals(False)
        self._update_metrics()
        if emit_change:
            self.changed.emit()

    def set_config(self, duty: float, inverted: bool):
        self.set_duty(duty, emit_change=False)
        self.set_inverted(inverted, emit_change=False)

    def config(self) -> ChannelConfig:
        return ChannelConfig(
            pin=self.pin,
            duty=round(self.duty_spin.value(), 1),
            inverted=bool(self.polarity_combo.currentData()),
        )

    def _update_metrics(self):
        period_ms = 1000.0 / self._frequency
        duty = self.duty_spin.value()
        inverted = bool(self.polarity_combo.currentData())
        actual_high_pct = 100.0 - duty if inverted else duty
        high_ms = period_ms * actual_high_pct / 100.0
        low_ms = period_ms - high_ms
        self.metrics_label.setText(
            f"Output high {high_ms:.2f} ms | Output low {low_ms:.2f} ms | Period {period_ms:.2f} ms"
        )


class BLEControllerApp(QMainWindow):
    """Main window for scanning, connecting, and controlling PWM."""

    notification_received = pyqtSignal(bytes)

    def __init__(self):
        super().__init__()
        self.ble_client = BLEClient()
        self.scan_thread: Optional[BLEScanThread] = None
        self._workers = set()
        self._scan_results: list[dict] = []
        self._selected_device_info: Optional[dict] = None

        self._suspend_pwm_change_events = False
        self.last_applied_state: Optional[PwmState] = None
        self.last_applied_at: Optional[datetime] = None
        self._apply_in_flight = False
        self._apply_retry_requested = False

        self._auto_apply_timer = QTimer(self)
        self._auto_apply_timer.setSingleShot(True)
        self._auto_apply_timer.timeout.connect(self._auto_apply_if_needed)

        self.script_steps: list[ScriptStep] = []
        self.script_running = False
        self.script_stop_requested = False
        self.script_current_index = 0
        self.script_loops_remaining = 0
        self._script_apply_in_progress = False
        self._script_timer = QTimer(self)
        self._script_timer.setSingleShot(True)
        self._script_timer.timeout.connect(self._advance_script_step)

        self.setWindowTitle("ESP32-C3 PWM Studio")
        self.resize(1480, 900)

        self.notification_received.connect(self._on_notification_received)

        self.init_ui()
        self._apply_styles()
        self._set_connected_state(False)
        self._refresh_pwm_ui()
        self._renumber_script_rows()

    def _apply_styles(self):
        self.setStyleSheet(
            f"""
            QMainWindow {{
                background: {COLOR_BG};
            }}
            QWidget {{
                color: {COLOR_TEXT};
                font-family: 'Segoe UI';
                font-size: 13px;
            }}
            QLabel {{
                background: transparent;
            }}
            QGroupBox {{
                background: {COLOR_PANEL};
                border: 1px solid {COLOR_BORDER};
                border-radius: 16px;
                margin-top: 14px;
                font-weight: 700;
            }}
            QGroupBox::title {{
                left: 12px;
                padding: 0 6px;
                color: {COLOR_TEXT};
            }}
            QFrame#AppHeader, QFrame#ConnectionDrawer, QFrame[id^="channelEditor"] {{
                background: {COLOR_PANEL};
                border: 1px solid {COLOR_BORDER};
                border-radius: 16px;
            }}
            QPushButton {{
                background: {COLOR_ACCENT_ALT};
                border: none;
                border-radius: 10px;
                color: {COLOR_TEXT};
                min-height: 36px;
                padding: 8px 14px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background: {COLOR_ACCENT};
            }}
            QPushButton:disabled {{
                background: #344154;
                color: #7a8697;
            }}
            QPushButton[compact="true"] {{
                background: #1f2f46;
                min-height: 30px;
                padding: 5px 10px;
                border-radius: 9px;
            }}
            QPushButton[compact="true"]:hover {{
                background: #26405f;
            }}
            QLineEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTableWidget {{
                background: {COLOR_PANEL_ALT};
                border: 1px solid {COLOR_BORDER};
                border-radius: 10px;
                padding: 6px 8px;
                color: {COLOR_TEXT};
                selection-background-color: {COLOR_ACCENT_ALT};
            }}
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
                min-height: 34px;
            }}
            QTextEdit {{
                font-family: Consolas;
                font-size: 12px;
            }}
            QHeaderView::section {{
                background: #172132;
                color: {COLOR_TEXT};
                border: none;
                border-bottom: 1px solid {COLOR_BORDER};
                padding: 8px;
                font-weight: 700;
            }}
            QTableWidget {{
                gridline-color: #1d2b3f;
            }}
            QSlider::groove:horizontal {{
                background: #26364d;
                height: 8px;
                border-radius: 4px;
            }}
            QSlider::handle:horizontal {{
                background: {COLOR_ACCENT};
                width: 18px;
                margin: -6px 0;
                border-radius: 9px;
            }}
            QCheckBox {{
                spacing: 8px;
                font-weight: 600;
            }}
            QCheckBox::indicator {{
                width: 16px;
                height: 16px;
            }}
            QCheckBox::indicator:unchecked {{
                border: 1px solid {COLOR_BORDER};
                background: {COLOR_PANEL_ALT};
            }}
            QCheckBox::indicator:checked {{
                border: 1px solid {COLOR_ACCENT};
                background: {COLOR_ACCENT};
            }}
            QTabWidget::pane {{
                border: none;
            }}
            QTabBar::tab {{
                background: #0f1728;
                color: {COLOR_TEXT_MUTED};
                border: 1px solid {COLOR_BORDER};
                padding: 8px 14px;
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
                margin-right: 4px;
            }}
            QTabBar::tab:selected {{
                background: {COLOR_PANEL};
                color: {COLOR_TEXT};
            }}
            """
        )

    def _wrap_in_scroll_area(self, content: QWidget, *, min_width: int, min_height: int = 0) -> QScrollArea:
        layout = content.layout()
        if layout is not None:
            layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        content.adjustSize()
        hint = content.sizeHint()
        content.setMinimumWidth(max(min_width, hint.width()))
        if min_height > 0:
            content.setMinimumHeight(max(min_height, hint.height()))
        else:
            content.setMinimumHeight(hint.height())

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(content)
        return scroll

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(14)

        main_layout.addWidget(self._build_header())
        self.connection_drawer_frame = self._build_connection_drawer()
        main_layout.addWidget(self.connection_drawer_frame)
        self.connection_drawer_frame.hide()
        self.tabs = self._build_main_tabs()
        main_layout.addWidget(self.tabs, 1)

        central_widget.setLayout(main_layout)

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("AppHeader")
        layout = QVBoxLayout(header)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(12)
        title_layout = QVBoxLayout()
        title_layout.setSpacing(2)
        title = QLabel("ESP32-C3 PWM Studio")
        title.setStyleSheet("font-size: 22px; font-weight: 800;")
        subtitle = QLabel("PWM workspace for live tuning, scripted playback, and BLE debugging.")
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        title_layout.addWidget(title)
        title_layout.addWidget(subtitle)
        top_row.addLayout(title_layout, 1)
        top_row.addStretch()

        self.connection_chip = QLabel("Disconnected")
        self.connection_chip.setStyleSheet(
            f"background: #2b1a1a; color: #fca5a5; border: 1px solid #5f2a2a; border-radius: 12px; padding: 6px 12px; font-weight: 700;"
        )
        top_row.addWidget(self.connection_chip, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top_row)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(12)
        self.device_summary_label = QLabel("No device connected")
        self.device_summary_label.setWordWrap(True)
        self.device_summary_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.device_summary_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        bottom_row.addWidget(self.device_summary_label, 1)
        bottom_row.addStretch()

        self.toggle_connection_drawer_btn = QPushButton("Devices")
        self.toggle_connection_drawer_btn.clicked.connect(self.toggle_connection_drawer)
        bottom_row.addWidget(self.toggle_connection_drawer_btn)

        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.clicked.connect(self.on_disconnect)
        self.disconnect_btn.setEnabled(False)
        bottom_row.addWidget(self.disconnect_btn)
        layout.addLayout(bottom_row)

        return header

    def _build_connection_drawer(self) -> QWidget:
        drawer = QFrame()
        drawer.setObjectName("ConnectionDrawer")
        self.connection_drawer_frame = drawer
        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        top_row = QHBoxLayout()
        info_layout = QVBoxLayout()
        info_layout.setSpacing(2)
        title = QLabel("Device Setup")
        title.setStyleSheet("font-size: 18px; font-weight: 800;")
        hint = QLabel("Use this only when you need to scan, connect, or switch peripherals.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        info_layout.addWidget(title)
        info_layout.addWidget(hint)
        top_row.addLayout(info_layout, 1)
        top_row.addStretch()

        self.scan_btn = QPushButton("Scan Devices")
        self.scan_btn.clicked.connect(self.on_scan_devices)
        top_row.addWidget(self.scan_btn)

        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self.on_connect)
        self.connect_btn.setEnabled(False)
        top_row.addWidget(self.connect_btn)
        layout.addLayout(top_row)

        self.devices_table = QTableWidget()
        self.devices_table.setColumnCount(3)
        self.devices_table.setHorizontalHeaderLabels(["Device Name", "Address", "RSSI"])
        self.devices_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.devices_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.devices_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.devices_table.setMinimumHeight(220)
        self.devices_table.verticalHeader().setDefaultSectionSize(34)
        self.devices_table.itemSelectionChanged.connect(self.on_device_selected)
        header = self.devices_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.devices_table)

        self.device_hint_label = QLabel("Open this panel when you want to discover or switch devices.")
        self.device_hint_label.setWordWrap(True)
        self.device_hint_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        layout.addWidget(self.device_hint_label)

        return drawer

    def _build_main_tabs(self) -> QWidget:
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.addTab(self._wrap_in_scroll_area(self._build_pwm_tab(), min_width=1180), "PWM Studio")
        tabs.addTab(self._wrap_in_scroll_area(self._build_script_tab(), min_width=980), "Script Runner")
        tabs.addTab(self._wrap_in_scroll_area(self._build_developer_tab(), min_width=860), "Developer")
        return tabs

    def _build_pwm_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        top_splitter = QSplitter(Qt.Orientation.Horizontal)
        top_splitter.setChildrenCollapsible(False)
        self.pwm_global_group = self._build_pwm_global_group()
        self.pwm_state_group = self._build_pwm_state_group()
        self.pwm_global_group.setMinimumWidth(430)
        self.pwm_state_group.setMinimumWidth(320)
        top_splitter.addWidget(self.pwm_global_group)
        top_splitter.addWidget(self.pwm_state_group)
        top_splitter.setStretchFactor(0, 3)
        top_splitter.setStretchFactor(1, 2)
        layout.addWidget(top_splitter)

        layout.addWidget(self._build_pwm_tools_group())

        content_splitter = QSplitter(Qt.Orientation.Horizontal)
        content_splitter.setChildrenCollapsible(False)
        self.pwm_channels_group = self._build_pwm_channels_group()
        preview_group = self._build_pwm_preview_group()
        self.pwm_channels_group.setMinimumWidth(620)
        preview_group.setMinimumWidth(380)
        content_splitter.addWidget(self.pwm_channels_group)
        content_splitter.addWidget(preview_group)
        content_splitter.setStretchFactor(0, 3)
        content_splitter.setStretchFactor(1, 2)
        layout.addWidget(content_splitter, 1)

        activity_group = QGroupBox("PWM Activity")
        activity_layout = QVBoxLayout(activity_group)
        self.pwm_log = QTextEdit()
        self.pwm_log.setReadOnly(True)
        self.pwm_log.setMinimumHeight(140)
        self.pwm_log.setMaximumHeight(160)
        activity_layout.addWidget(self.pwm_log)
        layout.addWidget(activity_group)

        return tab

    def _build_pwm_global_group(self) -> QWidget:
        group = QGroupBox("Global Timing")
        layout = QVBoxLayout(group)
        layout.setSpacing(12)

        frequency_row = QHBoxLayout()
        frequency_row.addWidget(QLabel("Frequency (Hz)"))
        self.pwm_freq_spin = QSpinBox()
        self.pwm_freq_spin.setRange(MIN_FREQUENCY, MAX_FREQUENCY)
        self.pwm_freq_spin.setValue(100)
        self.pwm_freq_spin.valueChanged.connect(self._on_pwm_controls_changed)
        frequency_row.addWidget(self.pwm_freq_spin)
        frequency_row.addStretch()
        layout.addLayout(frequency_row)

        presets_row = QHBoxLayout()
        for freq in (80, 100, 120):
            button = QPushButton(f"{freq} Hz")
            button.setProperty("compact", True)
            button.clicked.connect(lambda _checked=False, value=freq: self._set_frequency_preset(value))
            presets_row.addWidget(button)
        presets_row.addStretch()
        layout.addLayout(presets_row)

        self.period_label = QLabel()
        self.period_label.setWordWrap(True)
        self.period_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        layout.addWidget(self.period_label)

        self.auto_apply_checkbox = QCheckBox("Auto apply after adjustments")
        self.auto_apply_checkbox.toggled.connect(self._on_auto_apply_toggled)
        layout.addWidget(self.auto_apply_checkbox)

        buttons_row = QHBoxLayout()
        self.pwm_apply_btn = QPushButton("Apply To Device")
        self.pwm_apply_btn.clicked.connect(self.on_pwm_apply)
        self.pwm_apply_btn.setMinimumHeight(44)
        self.pwm_apply_btn.setStyleSheet(
            f"background: {COLOR_WARNING}; color: #111827; font-weight: 800; border-radius: 11px;"
        )
        buttons_row.addWidget(self.pwm_apply_btn)

        self.pwm_restore_btn = QPushButton("Restore Applied")
        self.pwm_restore_btn.clicked.connect(self.restore_last_applied_state)
        buttons_row.addWidget(self.pwm_restore_btn)
        layout.addLayout(buttons_row)

        return group

    def _build_pwm_state_group(self) -> QWidget:
        group = QGroupBox("Studio State")
        layout = QVBoxLayout(group)

        self.pwm_sync_label = QLabel()
        self.pwm_sync_label.setWordWrap(True)
        self.pwm_sync_label.setStyleSheet("font-size: 16px; font-weight: 800;")
        layout.addWidget(self.pwm_sync_label)

        self.pwm_summary_label = QLabel()
        self.pwm_summary_label.setWordWrap(True)
        self.pwm_summary_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        layout.addWidget(self.pwm_summary_label)

        self.pwm_last_applied_label = QLabel("Last applied: Never")
        self.pwm_last_applied_label.setWordWrap(True)
        self.pwm_last_applied_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        layout.addWidget(self.pwm_last_applied_label)

        self.pwm_connection_label = QLabel("Connect a device to push manual PWM updates.")
        self.pwm_connection_label.setWordWrap(True)
        self.pwm_connection_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        layout.addWidget(self.pwm_connection_label)

        layout.addStretch()
        return group

    def _build_pwm_tools_group(self) -> QWidget:
        self.pwm_tools_group = QGroupBox("PWM Tools")
        layout = QGridLayout(self.pwm_tools_group)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(12)
        tools = [
            ("All Off", lambda: self._set_all_duties(0.0)),
            ("All 50%", lambda: self._set_all_duties(50.0)),
            ("Ramp 25/50/75", lambda: self._set_duty_profile((25.0, 50.0, 75.0))),
            ("Ramp 75/50/25", lambda: self._set_duty_profile((75.0, 50.0, 25.0))),
            ("Copy GPIO5 To All", self.copy_first_channel_to_all),
            ("Invert Duty Profile", self.invert_duty_profile),
            ("Toggle All Polarity", self.toggle_all_polarity),
            ("Set All Non-inverted", lambda: self._set_all_polarities(False)),
        ]

        for index, (label, handler) in enumerate(tools):
            button = QPushButton(label)
            button.clicked.connect(handler)
            button.setMinimumHeight(36)
            layout.addWidget(button, index // 4, index % 4)

        for column in range(4):
            layout.setColumnStretch(column, 1)

        return self.pwm_tools_group

    def _build_pwm_channels_group(self) -> QWidget:
        group = QGroupBox("Per-Channel Controls")
        layout = QVBoxLayout(group)
        layout.setSpacing(12)

        self.channel_editors = []
        for pin in PWM_PINS:
            editor = PwmChannelEditor(pin, CHANNEL_COLORS[pin], self)
            editor.changed.connect(self._on_pwm_controls_changed)
            self.channel_editors.append(editor)
            layout.addWidget(editor)

        layout.addStretch()
        return group

    def _build_pwm_preview_group(self) -> QWidget:
        group = QGroupBox("Preview")
        layout = QVBoxLayout(group)

        self.waveform_preview = PwmWaveformPreview(self)
        layout.addWidget(self.waveform_preview, 1)

        self.waveform_caption_label = QLabel()
        self.waveform_caption_label.setWordWrap(True)
        self.waveform_caption_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        layout.addWidget(self.waveform_caption_label)

        return group

    def _build_script_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        top_splitter = QSplitter(Qt.Orientation.Horizontal)
        top_splitter.setChildrenCollapsible(False)

        script_group = QGroupBox("Script Editor")
        script_layout = QVBoxLayout(script_group)

        button_grid = QGridLayout()
        button_grid.setHorizontalSpacing(10)
        button_grid.setVerticalSpacing(10)
        script_buttons = [
            ("Add Blank Step", self.add_blank_script_step),
            ("Capture Current PWM", self.add_current_state_script_step),
            ("Duplicate Selected", self.duplicate_selected_script_step),
            ("Move Up", lambda: self.move_selected_script_step(-1)),
            ("Move Down", lambda: self.move_selected_script_step(1)),
            ("Delete Selected", self.remove_selected_script_step),
            ("Clear Script", self.clear_script_steps),
        ]
        for index, (label, handler) in enumerate(script_buttons):
            button = QPushButton(label)
            button.clicked.connect(handler)
            button.setMinimumHeight(38)
            button_grid.addWidget(button, index // 4, index % 4)
        for column in range(4):
            button_grid.setColumnStretch(column, 1)
        script_layout.addLayout(button_grid)

        self.script_table = QTableWidget()
        self.script_table.setColumnCount(10)
        self.script_table.setHorizontalHeaderLabels(
            ["Step", "Duration ms", "Freq", "Duty5", "Pol5", "Duty6", "Pol6", "Duty7", "Pol7", "Note"]
        )
        self.script_table.setMinimumHeight(340)
        self.script_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.script_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.script_table.verticalHeader().setVisible(False)
        self.script_table.verticalHeader().setDefaultSectionSize(36)
        header = self.script_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(9, QHeaderView.ResizeMode.Stretch)
        script_layout.addWidget(self.script_table, 1)

        file_row = QHBoxLayout()
        save_btn = QPushButton("Save Script")
        save_btn.clicked.connect(self.save_script_to_file)
        file_row.addWidget(save_btn)

        load_btn = QPushButton("Load Script")
        load_btn.clicked.connect(self.load_script_from_file)
        file_row.addWidget(load_btn)

        preview_btn = QPushButton("Load Selected Into Studio")
        preview_btn.clicked.connect(self.load_selected_script_step_into_studio)
        file_row.addWidget(preview_btn)
        file_row.addStretch()
        script_layout.addLayout(file_row)

        script_group.setMinimumWidth(820)
        top_splitter.addWidget(script_group)

        runner_group = QGroupBox("Script Runner")
        runner_layout = QVBoxLayout(runner_group)

        loops_row = QHBoxLayout()
        loops_row.addWidget(QLabel("Loop Count"))
        self.script_loop_spin = QSpinBox()
        self.script_loop_spin.setRange(1, SCRIPT_MAX_LOOP_COUNT)
        self.script_loop_spin.setValue(1)
        loops_row.addWidget(self.script_loop_spin)
        loops_row.addStretch()
        runner_layout.addLayout(loops_row)

        self.script_status_label = QLabel("Script idle")
        self.script_status_label.setWordWrap(True)
        self.script_status_label.setStyleSheet("font-size: 16px; font-weight: 800;")
        runner_layout.addWidget(self.script_status_label)

        self.script_progress_label = QLabel("Build a sequence, save it, then run it against the connected device.")
        self.script_progress_label.setWordWrap(True)
        self.script_progress_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        runner_layout.addWidget(self.script_progress_label)

        run_row = QHBoxLayout()
        self.script_run_btn = QPushButton("Run Script")
        self.script_run_btn.clicked.connect(self.start_script_run)
        self.script_run_btn.setMinimumHeight(42)
        self.script_run_btn.setStyleSheet(
            f"background: {COLOR_SUCCESS}; color: #04110a; font-weight: 800; border-radius: 11px;"
        )
        run_row.addWidget(self.script_run_btn)

        self.script_stop_btn = QPushButton("Stop Script")
        self.script_stop_btn.clicked.connect(self.stop_script_run)
        self.script_stop_btn.setEnabled(False)
        self.script_stop_btn.setStyleSheet(
            f"background: {COLOR_DANGER}; color: #1b0606; font-weight: 800; border-radius: 11px;"
        )
        run_row.addWidget(self.script_stop_btn)
        runner_layout.addLayout(run_row)

        self.script_log = QTextEdit()
        self.script_log.setReadOnly(True)
        self.script_log.setMinimumHeight(180)
        runner_layout.addWidget(self.script_log)

        runner_group.setMinimumWidth(360)
        top_splitter.addWidget(runner_group)
        top_splitter.setStretchFactor(0, 3)
        top_splitter.setStretchFactor(1, 2)
        layout.addWidget(top_splitter, 1)

        return tab

    def _build_developer_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        dev_group = QGroupBox("Manual BLE Tools")
        dev_layout = QVBoxLayout(dev_group)

        toggle_row = QHBoxLayout()
        self.toggle_btn = QPushButton("Toggle Device (Send 0x01)")
        self.toggle_btn.clicked.connect(self.on_toggle_device)
        toggle_row.addWidget(self.toggle_btn)

        self.read_btn = QPushButton("Read Characteristic")
        self.read_btn.clicked.connect(self.on_read_value)
        toggle_row.addWidget(self.read_btn)
        dev_layout.addLayout(toggle_row)

        custom_row = QHBoxLayout()
        self.custom_data_input = QLineEdit()
        self.custom_data_input.setPlaceholderText("Enter raw hex bytes, for example: 20 05 64 F4 01 01")
        custom_row.addWidget(self.custom_data_input)

        self.send_btn = QPushButton("Send Raw")
        self.send_btn.clicked.connect(self.on_send_custom_data)
        custom_row.addWidget(self.send_btn)
        dev_layout.addLayout(custom_row)

        self.sensor_display = QLabel("Value: --")
        self.sensor_display.setWordWrap(True)
        self.sensor_display.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 14px; font-weight: 700;")
        dev_layout.addWidget(self.sensor_display)

        layout.addWidget(dev_group)

        logs_splitter = QSplitter(Qt.Orientation.Horizontal)
        logs_splitter.setChildrenCollapsible(False)

        notify_group = QGroupBox("Notification Log")
        notify_layout = QVBoxLayout(notify_group)
        self.notify_log = QTextEdit()
        self.notify_log.setReadOnly(True)
        notify_layout.addWidget(self.notify_log)
        notify_group.setMinimumWidth(340)
        logs_splitter.addWidget(notify_group)

        raw_group = QGroupBox("Raw Data")
        raw_layout = QVBoxLayout(raw_group)
        self.raw_data_display = QTextEdit()
        self.raw_data_display.setReadOnly(True)
        raw_layout.addWidget(self.raw_data_display)
        raw_group.setMinimumWidth(340)
        logs_splitter.addWidget(raw_group)

        logs_splitter.setStretchFactor(0, 1)
        logs_splitter.setStretchFactor(1, 1)
        layout.addWidget(logs_splitter, 1)

        clear_btn = QPushButton("Clear Developer Log")
        clear_btn.clicked.connect(self.on_clear_log)
        layout.addWidget(clear_btn)

        return tab

    def _track_worker(self, worker: QThread):
        self._workers.add(worker)
        worker.finished.connect(lambda: self._cleanup_worker(worker))

    def _cleanup_worker(self, worker: QThread):
        self._workers.discard(worker)
        worker.deleteLater()

    def run_async(self, coro) -> AsyncWorker:
        worker = AsyncWorker(coro)
        self._track_worker(worker)
        return worker

    def toggle_connection_drawer(self):
        visible = not self.connection_drawer.isVisible()
        if visible:
            self.connection_drawer.show()
            self.toggle_connection_drawer_btn.setText("Hide Devices")
        else:
            self.connection_drawer.hide()
            self.toggle_connection_drawer_btn.setText("Devices")

    @property
    def connection_drawer(self) -> QFrame:
        return self.connection_drawer_frame

    def _current_pwm_state(self) -> PwmState:
        return PwmState(
            frequency=self.pwm_freq_spin.value(),
            channels=tuple(editor.config() for editor in self.channel_editors),
        )

    def _state_equals(self, left: Optional[PwmState], right: Optional[PwmState]) -> bool:
        return left == right

    def _apply_state_to_studio(self, state: PwmState):
        self._suspend_pwm_change_events = True
        self.pwm_freq_spin.blockSignals(True)
        self.pwm_freq_spin.setValue(state.frequency)
        self.pwm_freq_spin.blockSignals(False)

        for editor, channel in zip(self.channel_editors, state.channels):
            editor.set_frequency(state.frequency)
            editor.set_config(channel.duty, channel.inverted)

        self._suspend_pwm_change_events = False
        self._refresh_pwm_ui()

    def _set_connected_state(self, connected: bool):
        self.connect_btn.setEnabled(not connected and self.devices_table.currentRow() >= 0)
        self.disconnect_btn.setEnabled(connected)
        self.toggle_btn.setEnabled(connected)
        self.send_btn.setEnabled(connected)
        self.read_btn.setEnabled(connected)
        self.pwm_apply_btn.setEnabled(connected and not self._apply_in_flight and not self.script_running)

        if connected:
            self.connection_chip.setText("Connected")
            self.connection_chip.setStyleSheet(
                f"background: #11271a; color: #86efac; border: 1px solid #1f5c33; border-radius: 12px; padding: 6px 12px; font-weight: 700;"
            )
            if self.device_summary_label.text().strip() == "No device connected":
                self.device_summary_label.setText("Connected to BLE peripheral")
            if self.connection_drawer.isVisible():
                self.connection_drawer.hide()
                self.toggle_connection_drawer_btn.setText("Devices")
        else:
            self.connection_chip.setText("Disconnected")
            self.connection_chip.setStyleSheet(
                f"background: #2b1a1a; color: #fca5a5; border: 1px solid #5f2a2a; border-radius: 12px; padding: 6px 12px; font-weight: 700;"
            )
            self._selected_device_info = None
            self.device_summary_label.setText("No device connected")
            self.pwm_connection_label.setText("Connect a device to push manual PWM updates.")
            self._auto_apply_timer.stop()

        self._refresh_pwm_ui()

    def _set_pwm_controls_enabled(self, enabled: bool):
        self.pwm_global_group.setEnabled(enabled)
        self.pwm_tools_group.setEnabled(enabled)
        self.pwm_channels_group.setEnabled(enabled)

    def _refresh_pwm_ui(self):
        state = self._current_pwm_state()
        for editor in self.channel_editors:
            editor.set_frequency(state.frequency)

        self.waveform_preview.set_pwm_state(state)

        period_ms = 1000.0 / state.frequency
        self.period_label.setText(f"Period: {period_ms:.2f} ms | 3 BLE writes per full PWM snapshot")

        actual_highs = []
        for channel in state.channels:
            actual_highs.append(100.0 - channel.duty if channel.inverted else channel.duty)
        self.waveform_caption_label.setText(
            " | ".join(
                f"GPIO{channel.pin}: {actual_highs[index]:.1f}% high"
                for index, channel in enumerate(state.channels)
            )
        )

        dirty = not self._state_equals(state, self.last_applied_state)
        if self.script_running:
            self.pwm_sync_label.setText("Script is driving output")
            self.pwm_sync_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_WARNING};")
        elif self._apply_in_flight:
            self.pwm_sync_label.setText("Applying...")
            self.pwm_sync_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_WARNING};")
        elif dirty:
            self.pwm_sync_label.setText("Pending changes")
            self.pwm_sync_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_WARNING};")
        else:
            self.pwm_sync_label.setText("In sync with live state")
            self.pwm_sync_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_SUCCESS};")

        average_high = sum(actual_highs) / len(actual_highs)
        inverted_count = sum(1 for channel in state.channels if channel.inverted)
        self.pwm_summary_label.setText(
            f"Average output high time: {average_high:.1f}% | Inverted channels: {inverted_count}/{len(state.channels)}"
        )

        if self.last_applied_at is None:
            self.pwm_last_applied_label.setText("Last applied: Never")
        else:
            self.pwm_last_applied_label.setText(self.last_applied_at.strftime("Last applied: %Y-%m-%d %H:%M:%S"))

        self.pwm_restore_btn.setEnabled(
            self.last_applied_state is not None
            and dirty
            and not self._apply_in_flight
            and not self.script_running
        )
        self.pwm_apply_btn.setEnabled(self.ble_client.is_connected() and not self._apply_in_flight and not self.script_running)
        self.pwm_apply_btn.setText("Apply To Device" if not self._apply_in_flight else "Applying...")

    def _set_frequency_preset(self, frequency: int):
        self.pwm_freq_spin.setValue(frequency)

    def _set_all_duties(self, duty: float):
        for editor in self.channel_editors:
            editor.set_duty(duty, emit_change=False)
        self._on_pwm_controls_changed()

    def _set_duty_profile(self, duties: tuple[float, float, float]):
        for editor, duty in zip(self.channel_editors, duties):
            editor.set_duty(duty, emit_change=False)
        self._on_pwm_controls_changed()

    def _set_all_polarities(self, inverted: bool):
        for editor in self.channel_editors:
            editor.set_inverted(inverted, emit_change=False)
        self._on_pwm_controls_changed()

    def copy_first_channel_to_all(self):
        source = self.channel_editors[0].config()
        for editor in self.channel_editors[1:]:
            editor.set_config(source.duty, source.inverted)
        self._on_pwm_controls_changed()

    def invert_duty_profile(self):
        for editor in self.channel_editors:
            editor.set_duty(100.0 - editor.config().duty, emit_change=False)
        self._on_pwm_controls_changed()

    def toggle_all_polarity(self):
        for editor in self.channel_editors:
            editor.set_inverted(not editor.config().inverted, emit_change=False)
        self._on_pwm_controls_changed()

    def restore_last_applied_state(self):
        if self.last_applied_state is None:
            return

        self._apply_state_to_studio(self.last_applied_state)
        self.pwm_log.append("[PWM] Restored last applied state to the editor")

    def _on_auto_apply_toggled(self, enabled: bool):
        if enabled:
            self.pwm_log.append("[PWM] Auto-apply enabled")
            self._queue_auto_apply()
        else:
            self._auto_apply_timer.stop()
            self.pwm_log.append("[PWM] Auto-apply disabled")

    def _on_pwm_controls_changed(self):
        if self._suspend_pwm_change_events:
            return
        self._refresh_pwm_ui()
        self._queue_auto_apply()

    def _queue_auto_apply(self):
        if self.auto_apply_checkbox.isChecked() and self.ble_client.is_connected() and not self.script_running:
            self._auto_apply_timer.start(AUTO_APPLY_DEBOUNCE_MS)

    def _auto_apply_if_needed(self):
        if self.script_running:
            return
        if not self.ble_client.is_connected() or self._apply_in_flight:
            if self._apply_in_flight:
                self._apply_retry_requested = True
            return
        if self._state_equals(self._current_pwm_state(), self.last_applied_state):
            return
        self.on_pwm_apply(silent=True)

    def on_scan_devices(self):
        if self.scan_thread is not None and self.scan_thread.isRunning():
            return

        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("Scanning...")
        self.device_hint_label.setText("Scanning nearby BLE devices...")

        self.scan_thread = BLEScanThread(self.ble_client)
        self.scan_thread.devices_found.connect(self.on_devices_found)
        self.scan_thread.error.connect(self.on_scan_error)
        self.scan_thread.finished.connect(self._on_scan_finished)
        self.scan_thread.start()

    def _on_scan_finished(self):
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("Scan Devices")
        if self.scan_thread is not None:
            self.scan_thread.deleteLater()
            self.scan_thread = None

    def on_devices_found(self, devices: list):
        def sort_key(device: dict):
            name = (device["name"] or "").lower()
            likely_pwm = 0 if any(token in name for token in ("pwm", "bleprph", "esp32")) else 1
            rssi = device["rssi"] if isinstance(device["rssi"], (int, float)) else -999
            return (likely_pwm, -rssi, name)

        self._scan_results = sorted(devices, key=sort_key)
        self.devices_table.setRowCount(0)

        for device in self._scan_results:
            row = self.devices_table.rowCount()
            self.devices_table.insertRow(row)
            self.devices_table.setItem(row, 0, QTableWidgetItem(device["name"]))
            self.devices_table.setItem(row, 1, QTableWidgetItem(device["address"]))
            self.devices_table.setItem(row, 2, QTableWidgetItem(str(device["rssi"])))

        if self._scan_results:
            self.devices_table.selectRow(0)
            top = self._scan_results[0]
            self.device_hint_label.setText(
                f"Found {len(self._scan_results)} devices. Top candidate: {top['name']} ({top['address']})."
            )
        else:
            self.device_hint_label.setText("No BLE devices found. Ensure the ESP32-C3 is advertising.")

    def on_scan_error(self, error: str):
        QMessageBox.warning(self, "Scan Error", f"Scan failed: {error}")
        self.device_hint_label.setText("Scan failed. Check Bluetooth permissions and try again.")

    def on_device_selected(self):
        row = self.devices_table.currentRow()
        can_connect = not self.ble_client.is_connected() and row >= 0
        self.connect_btn.setEnabled(can_connect)

        if row >= 0:
            info = {
                "name": self.devices_table.item(row, 0).text(),
                "address": self.devices_table.item(row, 1).text(),
                "rssi": self.devices_table.item(row, 2).text(),
            }
            self._selected_device_info = info
            self.device_hint_label.setText(
                f"Selected: {info['name']} | {info['address']} | RSSI {info['rssi']}"
            )

    def on_connect(self):
        row = self.devices_table.currentRow()
        if row < 0:
            QMessageBox.warning(self, "Error", "Please select a device")
            return

        address_item = self.devices_table.item(row, 1)
        name_item = self.devices_table.item(row, 0)
        if address_item is None:
            QMessageBox.warning(self, "Error", "Selected row has no BLE address")
            return

        self.connect_btn.setEnabled(False)
        self.connect_btn.setText("Connecting...")
        self.device_hint_label.setText(f"Connecting to {name_item.text()} ({address_item.text()})...")

        worker = self.run_async(self.async_connect(address_item.text()))
        worker.result.connect(self._on_connect_result)
        worker.error.connect(self._on_connect_error)
        worker.finished.connect(self._on_connect_finished)
        worker.start()

    async def async_connect(self, address: str) -> bool:
        def on_notify(_sender, data):
            self.notification_received.emit(bytes(data))

        return await self.ble_client.connect(address, on_notify)

    def _on_connect_result(self, success: bool):
        if success:
            self._set_connected_state(True)
            if self._selected_device_info is not None:
                self.device_summary_label.setText(
                    f"{self._selected_device_info['name']} | {self._selected_device_info['address']}"
                )
            self.pwm_connection_label.setText("Connected. Live PWM edits can now be pushed to the device.")
            self.device_hint_label.setText("Connected successfully. You can hide this drawer and work in the PWM tabs.")
            self.notify_log.append("[Connected to device]")
            self._queue_auto_apply()
        else:
            self._set_connected_state(False)
            self.device_hint_label.setText("Connection failed.")
            self.notify_log.append("[Connection failed]")

    def _on_connect_finished(self):
        self.connect_btn.setText("Connect")
        if not self.ble_client.is_connected():
            self.connect_btn.setEnabled(self.devices_table.currentRow() >= 0)

    def _on_connect_error(self, error: str):
        self._set_connected_state(False)
        self.device_hint_label.setText(f"Connection error: {error}")
        QMessageBox.critical(self, "Connection Error", f"Failed to connect: {error}")

    def on_disconnect(self):
        if self.script_running:
            self.stop_script_run()

        worker = self.run_async(self.ble_client.disconnect())
        worker.finished.connect(self._on_disconnect_finished)
        worker.start()

    def _on_disconnect_finished(self):
        self._set_connected_state(False)
        self.notify_log.append("[Disconnected from device]")

    def _on_notification_received(self, data: bytes):
        hex_data = data.hex()
        dec_values = list(data)
        self.notify_log.append(f"[Notification] {hex_data}")
        self.raw_data_display.setText(f"Hex: {hex_data}\nDec: {dec_values}")

    def on_toggle_device(self):
        worker = self.run_async(self.async_toggle_device())
        worker.error.connect(lambda error: self.notify_log.append(f"[Error] {error}"))
        worker.start()

    async def async_toggle_device(self):
        await self.ble_client.write_characteristic(b"\x01")
        return "Toggle command sent"

    def on_send_custom_data(self):
        raw_text = self.custom_data_input.text().strip()
        if not raw_text:
            QMessageBox.warning(self, "Error", "Please enter data to send")
            return

        try:
            payload = self._parse_hex_input(raw_text)
        except ValueError as exc:
            QMessageBox.critical(self, "Error", f"Invalid data format: {exc}")
            return

        worker = self.run_async(self.ble_client.write_characteristic(payload))
        worker.finished.connect(lambda: self.notify_log.append(f"[Sent] {payload.hex()}"))
        worker.error.connect(lambda error: self.notify_log.append(f"[Error] {error}"))
        worker.start()
        self.custom_data_input.clear()

    def _parse_hex_input(self, raw_text: str) -> bytes:
        normalized = raw_text.replace(",", " ").replace("0x", "").replace("0X", "")
        payload = bytes.fromhex(normalized)
        if not payload:
            raise ValueError("no bytes were parsed")
        return payload

    def on_read_value(self):
        worker = self.run_async(self.ble_client.read_characteristic())
        worker.result.connect(self._on_read_result)
        worker.error.connect(lambda error: self.notify_log.append(f"[Error] Failed to read: {error}"))
        worker.start()

    def _on_read_result(self, data: bytes):
        if not data:
            return
        hex_data = data.hex()
        dec_values = list(data)
        self.sensor_display.setText(f"Value: {hex_data} (Dec: {dec_values})")
        self.raw_data_display.setText(f"Hex: {hex_data}\nDec: {dec_values}")
        self.notify_log.append(f"[Read] {hex_data}")

    def on_clear_log(self):
        self.notify_log.clear()
        self.raw_data_display.clear()

    def on_pwm_apply(self, silent: bool = False):
        if self.script_running:
            if not silent:
                QMessageBox.warning(self, "Script Running", "Stop the active script before applying manual PWM.")
            return

        if not self.ble_client.is_connected():
            if not silent:
                QMessageBox.warning(self, "Not Connected", "Please connect to device first")
            return

        if self._apply_in_flight:
            self._apply_retry_requested = True
            return

        state = self._current_pwm_state()
        if self._state_equals(state, self.last_applied_state):
            return

        self._apply_in_flight = True
        self._refresh_pwm_ui()
        self._auto_apply_timer.stop()

        channel_text = ", ".join(
            f"GPIO{channel.pin}={channel.duty:.1f}%/{'INV' if channel.inverted else 'NOR'}"
            for channel in state.channels
        )
        self.pwm_log.append(f"[PWM] Applying {state.frequency} Hz | {channel_text}")

        worker = self.run_async(self.async_apply_pwm_state(state))
        worker.result.connect(self._on_pwm_apply_result)
        worker.error.connect(self._on_pwm_apply_error)
        worker.finished.connect(self._on_pwm_apply_finished)
        worker.start()

    async def async_apply_pwm_state(self, state: PwmState) -> PwmState:
        for channel in state.channels:
            payload = self.generate_pwm_command(channel.pin, state.frequency, channel.duty, channel.inverted)
            await self.ble_client.write_pwm_command(payload)
        return state

    def _on_pwm_apply_result(self, state: PwmState):
        self.last_applied_state = state
        self.last_applied_at = datetime.now()
        for channel in state.channels:
            self.pwm_log.append(
                f"[OK] GPIO{channel.pin}: duty={channel.duty:.1f}%, polarity={'inverted' if channel.inverted else 'non-inverted'}, freq={state.frequency} Hz"
            )

    def _on_pwm_apply_error(self, error: str):
        self.pwm_log.append(f"[Error] PWM apply failed: {error}")

    def _on_pwm_apply_finished(self):
        self._apply_in_flight = False
        self._refresh_pwm_ui()
        current_state = self._current_pwm_state()
        if self._apply_retry_requested:
            self._apply_retry_requested = False
            self._queue_auto_apply()
        elif self.auto_apply_checkbox.isChecked() and not self._state_equals(current_state, self.last_applied_state):
            self._queue_auto_apply()

    def _create_script_polarity_combo(self, inverted: bool) -> QComboBox:
        combo = QComboBox()
        combo.addItem("NOR", False)
        combo.addItem("INV", True)
        combo.setCurrentIndex(combo.findData(inverted))
        combo.setProperty("compact", True)
        return combo

    def _set_script_cell(self, row: int, column: int, value: str, editable: bool = True):
        item = QTableWidgetItem(value)
        if not editable:
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.script_table.setItem(row, column, item)

    def _append_script_row(self, step: ScriptStep):
        row = self.script_table.rowCount()
        self.script_table.insertRow(row)
        self._set_script_cell(row, 0, str(row + 1), editable=False)
        self._set_script_cell(row, 1, str(step.duration_ms))
        self._set_script_cell(row, 2, str(step.state.frequency))
        self._set_script_cell(row, 3, f"{step.state.channels[0].duty:.1f}")
        self.script_table.setCellWidget(row, 4, self._create_script_polarity_combo(step.state.channels[0].inverted))
        self._set_script_cell(row, 5, f"{step.state.channels[1].duty:.1f}")
        self.script_table.setCellWidget(row, 6, self._create_script_polarity_combo(step.state.channels[1].inverted))
        self._set_script_cell(row, 7, f"{step.state.channels[2].duty:.1f}")
        self.script_table.setCellWidget(row, 8, self._create_script_polarity_combo(step.state.channels[2].inverted))
        self._set_script_cell(row, 9, step.note)
        self._renumber_script_rows()

    def _renumber_script_rows(self):
        for row in range(self.script_table.rowCount()):
            self._set_script_cell(row, 0, str(row + 1), editable=False)

    def _rebuild_script_table(self, steps: list[ScriptStep], selected_row: Optional[int] = None):
        self.script_table.setRowCount(0)
        for step in steps:
            self._append_script_row(step)
        self._renumber_script_rows()

        if selected_row is not None and 0 <= selected_row < self.script_table.rowCount():
            self.script_table.selectRow(selected_row)

    def _table_item_text(self, row: int, column: int) -> str:
        item = self.script_table.item(row, column)
        return item.text().strip() if item is not None else ""

    def _table_polarity(self, row: int, column: int) -> bool:
        combo = self.script_table.cellWidget(row, column)
        if isinstance(combo, QComboBox):
            return bool(combo.currentData())
        return False

    def _row_to_script_step(self, row: int) -> ScriptStep:
        try:
            duration_ms = int(self._table_item_text(row, 1))
            frequency = int(self._table_item_text(row, 2))
            duty5 = float(self._table_item_text(row, 3))
            duty6 = float(self._table_item_text(row, 5))
            duty7 = float(self._table_item_text(row, 7))
        except ValueError as exc:
            raise ValueError(f"Row {row + 1}: invalid numeric value ({exc})") from exc

        if duration_ms < 0:
            raise ValueError(f"Row {row + 1}: duration must be >= 0 ms")
        if not (MIN_FREQUENCY <= frequency <= MAX_FREQUENCY):
            raise ValueError(f"Row {row + 1}: frequency must be {MIN_FREQUENCY}-{MAX_FREQUENCY} Hz")

        duties = (duty5, duty6, duty7)
        for index, duty in enumerate(duties, start=5):
            if not (MIN_DUTY <= duty <= MAX_DUTY):
                raise ValueError(f"Row {row + 1}: GPIO{index} duty must be {MIN_DUTY}-{MAX_DUTY}%")

        state = PwmState(
            frequency=frequency,
            channels=(
                ChannelConfig(5, round(duty5, 1), self._table_polarity(row, 4)),
                ChannelConfig(6, round(duty6, 1), self._table_polarity(row, 6)),
                ChannelConfig(7, round(duty7, 1), self._table_polarity(row, 8)),
            ),
        )

        return ScriptStep(duration_ms=duration_ms, state=state, note=self._table_item_text(row, 9))

    def collect_script_steps(self) -> list[ScriptStep]:
        steps = []
        for row in range(self.script_table.rowCount()):
            steps.append(self._row_to_script_step(row))
        return steps

    def add_blank_script_step(self):
        state = self._current_pwm_state()
        self._append_script_row(ScriptStep(SCRIPT_DEFAULT_DURATION_MS, state, ""))
        self.script_log.append("[Script] Added blank step from current PWM state")

    def add_current_state_script_step(self):
        self._append_script_row(ScriptStep(SCRIPT_DEFAULT_DURATION_MS, self._current_pwm_state(), "Captured current state"))
        self.script_log.append("[Script] Captured current studio state into script")

    def duplicate_selected_script_step(self):
        row = self.script_table.currentRow()
        if row < 0:
            QMessageBox.warning(self, "No Selection", "Select a script step to duplicate.")
            return
        step = self._row_to_script_step(row)
        self._append_script_row(step)
        self.script_log.append(f"[Script] Duplicated step {row + 1}")

    def move_selected_script_step(self, offset: int):
        row = self.script_table.currentRow()
        if row < 0:
            QMessageBox.warning(self, "No Selection", "Select a script step to move.")
            return

        target_row = row + offset
        if target_row < 0 or target_row >= self.script_table.rowCount():
            return

        steps = self.collect_script_steps()
        steps[row], steps[target_row] = steps[target_row], steps[row]
        self._rebuild_script_table(steps, selected_row=target_row)
        self.script_log.append(f"[Script] Moved step {row + 1} to position {target_row + 1}")

    def remove_selected_script_step(self):
        row = self.script_table.currentRow()
        if row < 0:
            QMessageBox.warning(self, "No Selection", "Select a script step to delete.")
            return
        self.script_table.removeRow(row)
        self._renumber_script_rows()
        self.script_log.append(f"[Script] Deleted step {row + 1}")

    def clear_script_steps(self):
        if self.script_running:
            QMessageBox.warning(self, "Script Running", "Stop the script before clearing it.")
            return
        self.script_table.setRowCount(0)
        self._renumber_script_rows()
        self.script_log.append("[Script] Cleared script table")

    def load_selected_script_step_into_studio(self):
        row = self.script_table.currentRow()
        if row < 0:
            QMessageBox.warning(self, "No Selection", "Select a script step to load into the studio.")
            return
        step = self._row_to_script_step(row)
        self._apply_state_to_studio(step.state)
        self.script_log.append(f"[Script] Loaded step {row + 1} into PWM Studio")

    def save_script_to_file(self):
        if self.script_running:
            QMessageBox.warning(self, "Script Running", "Stop the script before saving.")
            return

        try:
            steps = self.collect_script_steps()
        except ValueError as exc:
            QMessageBox.critical(self, "Invalid Script", str(exc))
            return

        if not steps:
            QMessageBox.warning(self, "Empty Script", "There are no steps to save.")
            return

        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Save PWM Script",
            str(Path.cwd() / "pwm_script.csv"),
            "CSV Files (*.csv);;Text Files (*.txt)",
        )
        if not path_str:
            return

        path = Path(path_str)
        try:
            with path.open("w", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                writer.writerow(
                    [
                        "duration_ms",
                        "frequency_hz",
                        "duty5",
                        "invert5",
                        "duty6",
                        "invert6",
                        "duty7",
                        "invert7",
                        "note",
                    ]
                )
                for step in steps:
                    writer.writerow(
                        [
                            step.duration_ms,
                            step.state.frequency,
                            f"{step.state.channels[0].duty:.1f}",
                            int(step.state.channels[0].inverted),
                            f"{step.state.channels[1].duty:.1f}",
                            int(step.state.channels[1].inverted),
                            f"{step.state.channels[2].duty:.1f}",
                            int(step.state.channels[2].inverted),
                            step.note,
                        ]
                    )
        except OSError as exc:
            QMessageBox.critical(self, "Save Failed", f"Could not save script: {exc}")
            return

        self.script_log.append(f"[Script] Saved script to {path}")

    def load_script_from_file(self):
        if self.script_running:
            QMessageBox.warning(self, "Script Running", "Stop the script before loading another one.")
            return

        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Load PWM Script",
            str(Path.cwd()),
            "CSV Files (*.csv);;Text Files (*.txt)",
        )
        if not path_str:
            return

        path = Path(path_str)
        try:
            steps = self._read_script_steps_from_path(path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Load Failed", f"Could not load script: {exc}")
            return

        self._rebuild_script_table(steps, selected_row=0 if steps else None)
        self.script_log.append(f"[Script] Loaded script from {path}")

    def _read_script_steps_from_path(self, path: Path) -> list[ScriptStep]:
        required_headers = {
            "duration_ms",
            "frequency_hz",
            "duty5",
            "invert5",
            "duty6",
            "invert6",
            "duty7",
            "invert7",
        }

        with path.open("r", newline="", encoding="utf-8") as file:
            sample = file.read(2048)
            file.seek(0)

            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel

            reader = csv.DictReader(file, dialect=dialect)
            if not reader.fieldnames:
                raise ValueError("file is missing a header row")

            normalized_headers = {name.strip().lower() for name in reader.fieldnames if name}
            missing_headers = sorted(required_headers - normalized_headers)
            if missing_headers:
                raise ValueError(f"missing required columns: {', '.join(missing_headers)}")

            steps = []
            for row_index, raw_row in enumerate(reader, start=2):
                row = {
                    (key.strip().lower() if key else ""): (value.strip() if isinstance(value, str) else value)
                    for key, value in raw_row.items()
                }

                step = ScriptStep(
                    duration_ms=int(row["duration_ms"]),
                    state=PwmState(
                        frequency=int(row["frequency_hz"]),
                        channels=(
                            ChannelConfig(5, float(row["duty5"]), self._parse_script_bool(row["invert5"], row_index, "invert5")),
                            ChannelConfig(6, float(row["duty6"]), self._parse_script_bool(row["invert6"], row_index, "invert6")),
                            ChannelConfig(7, float(row["duty7"]), self._parse_script_bool(row["invert7"], row_index, "invert7")),
                        ),
                    ),
                    note=row.get("note", ""),
                )
                self._validate_script_step(step, row_index)
                steps.append(step)

        return steps

    def _parse_script_bool(self, raw_value: str, row_index: int, field_name: str) -> bool:
        normalized = str(raw_value).strip().lower()
        if normalized in {"1", "true", "yes", "inv", "inverted"}:
            return True
        if normalized in {"0", "false", "no", "nor", "normal", "non-inverted"}:
            return False
        raise ValueError(f"row {row_index}: {field_name} must be one of 0/1, true/false, inv/nor")

    def _validate_script_step(self, step: ScriptStep, row_index: int):
        if step.duration_ms < 0:
            raise ValueError(f"row {row_index}: duration_ms must be >= 0")
        if not (MIN_FREQUENCY <= step.state.frequency <= MAX_FREQUENCY):
            raise ValueError(
                f"row {row_index}: frequency_hz must be between {MIN_FREQUENCY} and {MAX_FREQUENCY}"
            )

        for channel in step.state.channels:
            if not (MIN_DUTY <= channel.duty <= MAX_DUTY):
                raise ValueError(
                    f"row {row_index}: GPIO{channel.pin} duty must be between {MIN_DUTY} and {MAX_DUTY}"
                )

    def _set_script_status(self, title: str, detail: str, color: str):
        self.script_status_label.setText(title)
        self.script_status_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {color};")
        self.script_progress_label.setText(detail)

    def start_script_run(self):
        if self.script_running:
            return
        if not self.ble_client.is_connected():
            QMessageBox.warning(self, "Not Connected", "Connect to a device before running a script.")
            return

        try:
            self.script_steps = self.collect_script_steps()
        except ValueError as exc:
            QMessageBox.critical(self, "Invalid Script", str(exc))
            return

        if not self.script_steps:
            QMessageBox.warning(self, "Empty Script", "Add at least one step to the script.")
            return

        self.script_running = True
        self.script_stop_requested = False
        self.script_current_index = 0
        self.script_loops_remaining = self.script_loop_spin.value()
        self._script_apply_in_progress = False
        self._auto_apply_timer.stop()
        self._set_pwm_controls_enabled(False)
        self.script_run_btn.setEnabled(False)
        self.script_stop_btn.setEnabled(True)
        self._set_script_status(
            "Running script",
            f"Executing {len(self.script_steps)} steps for {self.script_loops_remaining} loop(s).",
            COLOR_SUCCESS,
        )
        self.script_log.append(
            f"[Script] Starting script with {len(self.script_steps)} steps, loop count {self.script_loops_remaining}"
        )
        self._run_next_script_step()

    def stop_script_run(self):
        if not self.script_running:
            return

        self.script_stop_requested = True
        self._script_timer.stop()

        if not self._script_apply_in_progress:
            self._finish_script_run("Script stopped", "Playback stopped by user.", COLOR_WARNING)
        else:
            self._set_script_status("Stopping script", "Will stop after the current step finishes.", COLOR_WARNING)
            self.script_log.append("[Script] Stop requested")

    def _run_next_script_step(self):
        if not self.script_running:
            return

        if self.script_current_index >= len(self.script_steps):
            self.script_loops_remaining -= 1
            if self.script_loops_remaining > 0:
                self.script_current_index = 0
            else:
                self._finish_script_run("Script complete", "Finished all loops successfully.", COLOR_SUCCESS)
                return

        step = self.script_steps[self.script_current_index]
        self.script_table.selectRow(self.script_current_index)
        self._apply_state_to_studio(step.state)
        self._script_apply_in_progress = True

        step_label = (
            f"Step {self.script_current_index + 1}/{len(self.script_steps)} | "
            f"Loop {self.script_loop_spin.value() - self.script_loops_remaining + 1}/{self.script_loop_spin.value()}"
        )
        detail = (
            f"{step_label} | Hold {step.duration_ms} ms | "
            f"Freq {step.state.frequency} Hz | "
            f"G5 {step.state.channels[0].duty:.1f}% | "
            f"G6 {step.state.channels[1].duty:.1f}% | "
            f"G7 {step.state.channels[2].duty:.1f}%"
        )
        self._set_script_status("Running script", detail, COLOR_SUCCESS)
        self.script_log.append(f"[Script] {detail}")

        worker = self.run_async(self.async_apply_pwm_state(step.state))
        worker.result.connect(lambda state, active_step=step: self._on_script_step_applied(active_step, state))
        worker.error.connect(self._on_script_step_error)
        worker.start()

    def _on_script_step_applied(self, step: ScriptStep, state: PwmState):
        self._script_apply_in_progress = False
        self.last_applied_state = state
        self.last_applied_at = datetime.now()
        self._refresh_pwm_ui()

        if self.script_stop_requested:
            self._finish_script_run("Script stopped", "Playback stopped by user.", COLOR_WARNING)
            return

        self._script_timer.start(max(0, step.duration_ms))

    def _on_script_step_error(self, error: str):
        self._script_apply_in_progress = False
        self.script_log.append(f"[Script][Error] {error}")
        self._finish_script_run("Script failed", error, COLOR_DANGER)

    def _advance_script_step(self):
        self.script_current_index += 1
        self._run_next_script_step()

    def _finish_script_run(self, title: str, detail: str, color: str):
        self.script_running = False
        self.script_stop_requested = False
        self._script_apply_in_progress = False
        self._script_timer.stop()
        self.script_run_btn.setEnabled(True)
        self.script_stop_btn.setEnabled(False)
        self._set_pwm_controls_enabled(True)
        self._set_script_status(title, detail, color)
        self.script_log.append(f"[Script] {detail}")
        self._refresh_pwm_ui()

    @staticmethod
    def generate_pwm_command(pin: int, frequency: int, duty_cycle: float, output_invert: bool) -> bytes:
        duty_scaled = int(round(duty_cycle * 10.0))
        cmd = bytearray(6)
        cmd[0] = 0x20
        cmd[1] = pin
        cmd[2] = frequency
        cmd[3:5] = struct.pack("<H", duty_scaled)
        cmd[5] = PWM_FLAG_OUTPUT_INVERT if output_invert else 0x00
        return bytes(cmd)


def main():
    app = QApplication(sys.argv)
    window = BLEControllerApp()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
