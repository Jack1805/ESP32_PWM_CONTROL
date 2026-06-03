"""PyQt6 BLE controller for the ESP32-C3 PWM firmware."""

import asyncio
import csv
import struct
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QThread, QTimer, pyqtSignal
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
    QLayoutItem,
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

from ble_client import BLEClient, CHAR_UUID
from serial_client import SerialClient

PWM_PINS = (5, 6, 7)
GPIO_OUTPUT_PINS = (1, 3, 4, 10)
MIN_FREQUENCY = 80
MAX_FREQUENCY = 120
MIN_DUTY = 0.0
MAX_DUTY = 100.0
DUTY_STEP = 0.1
PWM_FLAG_OUTPUT_INVERT = 0x01
GPIO_CMD_TYPE = 0x30

TRANSPORT_BLE = "ble"
TRANSPORT_USB = "usb"

AUTO_APPLY_DEBOUNCE_MS = 350
USB_HANDSHAKE_TIMEOUT_MS = 4000
USB_HANDSHAKE_RETRY_MS = 500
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


class FlowLayout(QLayout):
    """A lightweight wrapping layout for responsive button rows."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        margin: int = 0,
        horizontal_spacing: int = 8,
        vertical_spacing: int = 8,
    ):
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._horizontal_spacing = horizontal_spacing
        self._vertical_spacing = vertical_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def __del__(self):
        while self.takeAt(0) is not None:
            pass

    def addItem(self, item: QLayoutItem):
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())

        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective_rect = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = effective_rect.x()
        y = effective_rect.y()
        line_height = 0

        for item in self._items:
            hint = item.sizeHint()
            space_x = self._horizontal_spacing
            space_y = self._vertical_spacing
            next_x = x + hint.width() + space_x

            if line_height > 0 and next_x - space_x > effective_rect.right() + 1:
                x = effective_rect.x()
                y += line_height + space_y
                next_x = x + hint.width() + space_x
                line_height = 0

            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))

            x = next_x
            line_height = max(line_height, hint.height())

        used_height = y + line_height - rect.y() + margins.bottom()
        return max(0, used_height)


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


class ToggleSwitch(QCheckBox):
    """A compact, painted ON/OFF switch for latched GPIO output control."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setText("")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(64, 34)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def hitButton(self, pos: QPoint) -> bool:
        return self.contentsRect().contains(pos)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        track_rect = QRectF(self.rect()).adjusted(1.5, 4.0, -1.5, -4.0)
        radius = track_rect.height() / 2.0
        checked = self.isChecked()
        enabled = self.isEnabled()

        if enabled and checked:
            track_color = QColor(COLOR_SUCCESS)
            border_color = QColor(COLOR_SUCCESS)
            handle_color = QColor("#ffffff")
        elif enabled:
            track_color = QColor("#253346")
            border_color = QColor("#3a4a60")
            handle_color = QColor("#dbe7f4")
        else:
            track_color = QColor("#2b3442")
            border_color = QColor("#475569")
            handle_color = QColor("#94a3b8")

        painter.setPen(QPen(border_color, 1.4))
        painter.setBrush(track_color)
        painter.drawRoundedRect(track_rect, radius, radius)

        handle_margin = 4.0
        handle_size = track_rect.height() - handle_margin * 2.0
        handle_x = (
            track_rect.right() - handle_margin - handle_size
            if checked
            else track_rect.left() + handle_margin
        )
        handle_rect = QRectF(handle_x, track_rect.top() + handle_margin, handle_size, handle_size)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(handle_color)
        painter.drawEllipse(handle_rect)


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
        self._default_quick_presets = (0.0, 50.0, 100.0)
        self._custom_quick_presets: list[float] = []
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
        self.duty_spin.setKeyboardTracking(False)
        self.duty_spin.setMinimumWidth(104)
        self.duty_spin.valueChanged.connect(self._on_spin_changed)
        duty_row.addWidget(self.duty_spin)
        layout.addLayout(duty_row)

        quick_label = QLabel("Quick Apply")
        layout.addWidget(quick_label)

        quick_actions_widget = QWidget()
        quick_actions = FlowLayout(quick_actions_widget, margin=0, horizontal_spacing=8, vertical_spacing=8)
        self.add_preset_btn = QPushButton("Add Current")
        self.add_preset_btn.setProperty("compact", True)
        self.add_preset_btn.clicked.connect(self.add_current_preset)
        quick_actions.addWidget(self.add_preset_btn)

        self.remove_preset_btn = QPushButton("Remove Current")
        self.remove_preset_btn.setProperty("compact", True)
        self.remove_preset_btn.clicked.connect(self.remove_current_preset)
        quick_actions.addWidget(self.remove_preset_btn)

        self.clear_presets_btn = QPushButton("Clear Added")
        self.clear_presets_btn.setProperty("compact", True)
        self.clear_presets_btn.clicked.connect(self.clear_custom_presets)
        quick_actions.addWidget(self.clear_presets_btn)
        layout.addWidget(quick_actions_widget)

        self.quick_preset_widget = QWidget()
        self.quick_preset_layout = FlowLayout(self.quick_preset_widget, margin=0, horizontal_spacing=8, vertical_spacing=8)
        layout.addWidget(self.quick_preset_widget)
        self._rebuild_quick_presets()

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

    def _clear_layout(self, layout: QLayout):
        while layout.count():
            item = layout.takeAt(0)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    @staticmethod
    def _format_preset_label(duty: float) -> str:
        return f"{int(duty)}%" if float(duty).is_integer() else f"{duty:.1f}%"

    def _create_quick_preset_button(self, duty: float):
        button = QPushButton(self._format_preset_label(duty))
        button.setProperty("compact", True)
        button.clicked.connect(lambda _checked=False, value=duty: self.set_duty(value, emit_change=True))
        self.quick_preset_layout.addWidget(button)

    def _rebuild_quick_presets(self):
        self._clear_layout(self.quick_preset_layout)
        all_presets = sorted(set(self._default_quick_presets).union(self._custom_quick_presets))
        for duty in all_presets:
            self._create_quick_preset_button(duty)
        self._sync_preset_action_buttons()

    def commit_pending_text(self):
        self.duty_spin.interpretText()

    def _current_duty_value(self) -> float:
        self.commit_pending_text()
        return round(self.duty_spin.value(), 1)

    def _sync_preset_action_buttons(self):
        current_value = self._current_duty_value()
        can_remove = current_value in self._custom_quick_presets
        self.remove_preset_btn.setEnabled(can_remove)
        self.clear_presets_btn.setEnabled(bool(self._custom_quick_presets))

    def add_current_preset(self):
        duty = self._current_duty_value()
        if duty in self._default_quick_presets or duty in self._custom_quick_presets:
            self._sync_preset_action_buttons()
            return
        self._custom_quick_presets.append(duty)
        self._custom_quick_presets.sort()
        self._rebuild_quick_presets()

    def remove_current_preset(self):
        duty = self._current_duty_value()
        if duty not in self._custom_quick_presets:
            self._sync_preset_action_buttons()
            return
        self._custom_quick_presets.remove(duty)
        self._rebuild_quick_presets()

    def clear_custom_presets(self):
        if not self._custom_quick_presets:
            self._sync_preset_action_buttons()
            return
        self._custom_quick_presets.clear()
        self._rebuild_quick_presets()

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
        self._sync_preset_action_buttons()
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

    def config(self, *, commit_pending_text: bool = False) -> ChannelConfig:
        if commit_pending_text:
            self.commit_pending_text()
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


class GpioPinEditor(QFrame):
    """One row of latched switch controls for a managed GPIO output."""

    level_change_requested = pyqtSignal(int, bool)

    def __init__(self, pin: int, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.pin = pin
        self._level: Optional[bool] = None
        self._pending = False
        self._transport_enabled = False
        self.setObjectName(f"channelEditorGpio{pin}")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        self.pin_label = QLabel(f"GPIO{pin}")
        self.pin_label.setStyleSheet("font-size: 15px; font-weight: 700;")
        layout.addWidget(self.pin_label)

        self.state_label = QLabel("Unknown")
        self.state_label.setMinimumWidth(112)
        self.state_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-weight: 700;")
        layout.addWidget(self.state_label)

        self.note_label = QLabel("Latched digital output. Holds the last commanded state.")
        self.note_label.setWordWrap(True)
        self.note_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        layout.addWidget(self.note_label, 1)

        self.switch = ToggleSwitch(self)
        self.switch.toggled.connect(self._on_switch_toggled)
        layout.addWidget(self.switch, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.set_transport_enabled(False)
        self.set_level(None)

    def _on_switch_toggled(self, checked: bool):
        self.level_change_requested.emit(self.pin, checked)

    def set_transport_enabled(self, enabled: bool):
        self._transport_enabled = enabled
        self.switch.setEnabled(enabled and not self._pending)

    def set_pending(self, pending: bool):
        self._pending = pending
        self.switch.setEnabled(self._transport_enabled and not pending)
        self._refresh_state_label()

    def set_level(self, level: Optional[bool]):
        self._level = level
        self.switch.blockSignals(True)
        self.switch.setChecked(bool(level))
        self.switch.blockSignals(False)
        self._refresh_state_label()

    def _refresh_state_label(self):
        if self._pending:
            target_state = "ON" if self.switch.isChecked() else "OFF"
            self.state_label.setText(f"Applying {target_state}")
            self.state_label.setStyleSheet(f"color: {COLOR_WARNING}; font-weight: 800;")
            return

        if self._level is None:
            self.state_label.setText("Unknown")
            self.state_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-weight: 700;")
        elif self._level:
            self.state_label.setText("ON")
            self.state_label.setStyleSheet(f"color: {COLOR_SUCCESS}; font-weight: 800;")
        else:
            self.state_label.setText("OFF")
            self.state_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-weight: 700;")


class BLEControllerApp(QMainWindow):
    """Main window for scanning, connecting, and controlling PWM."""

    notification_received = pyqtSignal(str, bytes)

    def __init__(self):
        super().__init__()
        self.ble_client = BLEClient()
        self.serial_client = SerialClient()
        self.scan_thread: Optional[BLEScanThread] = None
        self._workers = set()
        self._scan_results: list[dict] = []
        self._selected_device_info: Optional[dict] = None
        self._serial_scan_results: list[dict] = []
        self._selected_serial_info: Optional[dict] = None
        self.connected_characteristics: list[dict] = []
        self._default_pwm_endpoint_available = True
        self.active_transport: Optional[str] = None
        self._usb_handshake_confirmed = False

        self._suspend_pwm_change_events = False
        self.last_applied_state: Optional[PwmState] = None
        self.last_applied_at: Optional[datetime] = None
        self._apply_in_flight = False
        self._apply_retry_requested = False
        self.gpio_levels: dict[int, Optional[bool]] = {pin: None for pin in GPIO_OUTPUT_PINS}

        self._auto_apply_timer = QTimer(self)
        self._auto_apply_timer.setSingleShot(True)
        self._auto_apply_timer.timeout.connect(self._auto_apply_if_needed)
        self._usb_handshake_timer = QTimer(self)
        self._usb_handshake_timer.setSingleShot(True)
        self._usb_handshake_timer.timeout.connect(self._on_usb_handshake_timeout)
        self._usb_handshake_retry_timer = QTimer(self)
        self._usb_handshake_retry_timer.setInterval(USB_HANDSHAKE_RETRY_MS)
        self._usb_handshake_retry_timer.timeout.connect(self._send_usb_handshake_commands)

        self.script_steps: list[ScriptStep] = []
        self.script_running = False
        self.script_stop_requested = False
        self.script_current_index = 0
        self.script_loops_remaining = 0
        self._script_apply_in_progress = False
        self._script_timer = QTimer(self)
        self._script_timer.setSingleShot(True)
        self._script_timer.timeout.connect(self._advance_script_step)

        self.setWindowTitle("BLE Command + PWM Studio")
        self.resize(1480, 900)

        self.notification_received.connect(self._on_notification_received)

        self.init_ui()
        self._apply_styles()
        self._set_connected_state(False)
        self._refresh_pwm_ui()
        self._renumber_script_rows()
        self._update_command_ui()
        self._update_responsive_layouts()
        self.on_refresh_usb_ports()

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
                margin-top: 18px;
                padding-top: 8px;
                font-weight: 700;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 14px;
                top: -2px;
                background: {COLOR_PANEL};
                padding: 2px 8px;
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

    def _wrap_in_scroll_area(self, content: QWidget, *, min_width: int = 0, min_height: int = 0) -> QScrollArea:
        content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        if min_width > 0:
            content.setMinimumWidth(min_width)
        if min_height > 0:
            content.setMinimumHeight(min_height)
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
        title = QLabel("BLE Command + PWM Studio")
        title.setStyleSheet("font-size: 22px; font-weight: 800;")
        subtitle = QLabel("PWM tuning, GPIO control, scripted playback, and raw command tools over BLE or USB.")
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
        hint = QLabel("Use this panel to connect over BLE or the ESP32-C3 Type-C USB Serial/JTAG link before controlling PWM or GPIO.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        info_layout.addWidget(title)
        info_layout.addWidget(hint)
        top_row.addLayout(info_layout, 1)
        top_row.addStretch()
        layout.addLayout(top_row)

        ble_group = QGroupBox("BLE Peripheral")
        ble_layout = QVBoxLayout(ble_group)

        ble_top_row = QHBoxLayout()
        self.scan_btn = QPushButton("Scan BLE Devices")
        self.scan_btn.clicked.connect(self.on_scan_devices)
        ble_top_row.addWidget(self.scan_btn)

        self.connect_btn = QPushButton("Connect BLE")
        self.connect_btn.clicked.connect(self.on_connect)
        self.connect_btn.setEnabled(False)
        ble_top_row.addWidget(self.connect_btn)
        ble_top_row.addStretch()
        ble_layout.addLayout(ble_top_row)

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
        ble_layout.addWidget(self.devices_table)

        self.device_hint_label = QLabel("Scan nearby BLE peripherals when you want wireless control.")
        self.device_hint_label.setWordWrap(True)
        self.device_hint_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        ble_layout.addWidget(self.device_hint_label)
        layout.addWidget(ble_group)

        usb_group = QGroupBox("USB Serial/JTAG")
        usb_layout = QVBoxLayout(usb_group)

        usb_top_row = QHBoxLayout()
        self.refresh_usb_btn = QPushButton("Refresh USB Ports")
        self.refresh_usb_btn.clicked.connect(self.on_refresh_usb_ports)
        usb_top_row.addWidget(self.refresh_usb_btn)

        self.connect_usb_btn = QPushButton("Connect USB")
        self.connect_usb_btn.clicked.connect(self.on_connect_usb)
        self.connect_usb_btn.setEnabled(False)
        usb_top_row.addWidget(self.connect_usb_btn)
        usb_top_row.addStretch()
        usb_layout.addLayout(usb_top_row)

        self.usb_ports_table = QTableWidget()
        self.usb_ports_table.setColumnCount(3)
        self.usb_ports_table.setHorizontalHeaderLabels(["Port", "Description", "VID/PID"])
        self.usb_ports_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.usb_ports_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.usb_ports_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.usb_ports_table.setMinimumHeight(180)
        self.usb_ports_table.verticalHeader().setDefaultSectionSize(34)
        self.usb_ports_table.itemSelectionChanged.connect(self.on_usb_port_selected)
        usb_header = self.usb_ports_table.horizontalHeader()
        usb_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        usb_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        usb_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        usb_layout.addWidget(self.usb_ports_table)

        self.usb_hint_label = QLabel("Connect the ESP32-C3 Type-C cable, then refresh serial ports and choose the USB Serial/JTAG device.")
        self.usb_hint_label.setWordWrap(True)
        self.usb_hint_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        usb_layout.addWidget(self.usb_hint_label)
        layout.addWidget(usb_group)

        return drawer

    def _build_main_tabs(self) -> QWidget:
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.addTab(self._wrap_in_scroll_area(self._build_pwm_tab()), "PWM Studio")
        tabs.addTab(self._wrap_in_scroll_area(self._build_gpio_tab()), "GPIO Control")
        tabs.addTab(self._wrap_in_scroll_area(self._build_script_tab()), "Script Runner")
        tabs.addTab(self._wrap_in_scroll_area(self._build_command_tab()), "Command Console")
        tabs.addTab(self._wrap_in_scroll_area(self._build_developer_tab()), "Developer")
        return tabs

    def _build_pwm_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        self.pwm_top_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.pwm_top_splitter.setChildrenCollapsible(False)
        self.pwm_global_group = self._build_pwm_global_group()
        self.pwm_state_group = self._build_pwm_state_group()
        self.pwm_top_splitter.addWidget(self.pwm_global_group)
        self.pwm_top_splitter.addWidget(self.pwm_state_group)
        self.pwm_top_splitter.setStretchFactor(0, 3)
        self.pwm_top_splitter.setStretchFactor(1, 2)
        layout.addWidget(self.pwm_top_splitter)

        layout.addWidget(self._build_pwm_tools_group())

        self.pwm_content_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.pwm_content_splitter.setChildrenCollapsible(False)
        self.pwm_channels_group = self._build_pwm_channels_group()
        preview_group = self._build_pwm_preview_group()
        self.pwm_content_splitter.addWidget(self.pwm_channels_group)
        self.pwm_content_splitter.addWidget(preview_group)
        self.pwm_content_splitter.setStretchFactor(0, 3)
        self.pwm_content_splitter.setStretchFactor(1, 2)
        layout.addWidget(self.pwm_content_splitter, 1)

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
        self.pwm_freq_spin.setKeyboardTracking(False)
        self.pwm_freq_spin.valueChanged.connect(self._on_pwm_controls_changed)
        frequency_row.addWidget(self.pwm_freq_spin)
        frequency_row.addStretch()
        layout.addLayout(frequency_row)

        presets_widget = QWidget()
        presets_row = FlowLayout(presets_widget, margin=0, horizontal_spacing=8, vertical_spacing=8)
        for freq in (80, 100, 120):
            button = QPushButton(f"{freq} Hz")
            button.setProperty("compact", True)
            button.clicked.connect(lambda _checked=False, value=freq: self._set_frequency_preset(value))
            presets_row.addWidget(button)
        layout.addWidget(presets_widget)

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
        outer_layout = QVBoxLayout(self.pwm_tools_group)
        tools_widget = QWidget()
        layout = FlowLayout(tools_widget, margin=0, horizontal_spacing=10, vertical_spacing=10)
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
            layout.addWidget(button)

        outer_layout.addWidget(tools_widget)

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

    def _build_gpio_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        status_group = QGroupBox("GPIO Output Status")
        status_layout = QVBoxLayout(status_group)
        self.gpio_status_label = QLabel("Connect over BLE or USB to drive managed GPIO outputs.")
        self.gpio_status_label.setWordWrap(True)
        self.gpio_status_label.setStyleSheet("font-size: 16px; font-weight: 800;")
        status_layout.addWidget(self.gpio_status_label)

        self.gpio_hint_label = QLabel(
            "Managed outputs are fixed to GPIO1, GPIO3, GPIO4, and GPIO10. Each switch is latched, so the pin holds its last commanded ON/OFF state until you change it again."
        )
        self.gpio_hint_label.setWordWrap(True)
        self.gpio_hint_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        status_layout.addWidget(self.gpio_hint_label)
        layout.addWidget(status_group)

        tools_group = QGroupBox("GPIO Tools")
        tools_layout = QVBoxLayout(tools_group)
        tools_widget = QWidget()
        tools_flow = FlowLayout(tools_widget, margin=0, horizontal_spacing=8, vertical_spacing=8)

        all_off_btn = QPushButton("All OFF")
        all_off_btn.clicked.connect(self.set_all_gpio_off)
        tools_flow.addWidget(all_off_btn)

        clear_gpio_btn = QPushButton("Clear UI State")
        clear_gpio_btn.setProperty("compact", True)
        clear_gpio_btn.clicked.connect(lambda: self._set_all_gpio_levels(None))
        tools_flow.addWidget(clear_gpio_btn)

        self.usb_query_pins_btn = QPushButton("USB Query Pins")
        self.usb_query_pins_btn.setProperty("compact", True)
        self.usb_query_pins_btn.clicked.connect(self.query_usb_supported_pins)
        tools_flow.addWidget(self.usb_query_pins_btn)

        tools_layout.addWidget(tools_widget)
        layout.addWidget(tools_group)

        outputs_group = QGroupBox("Managed GPIO Outputs")
        outputs_layout = QVBoxLayout(outputs_group)
        outputs_layout.setSpacing(12)
        self.gpio_editors = []
        for pin in GPIO_OUTPUT_PINS:
            editor = GpioPinEditor(pin, self)
            editor.level_change_requested.connect(self.on_gpio_level_change_requested)
            self.gpio_editors.append(editor)
            outputs_layout.addWidget(editor)
        outputs_layout.addStretch()
        layout.addWidget(outputs_group, 1)

        log_group = QGroupBox("GPIO Activity")
        log_layout = QVBoxLayout(log_group)
        self.gpio_log = QTextEdit()
        self.gpio_log.setReadOnly(True)
        self.gpio_log.setMinimumHeight(140)
        self.gpio_log.setMaximumHeight(160)
        log_layout.addWidget(self.gpio_log)
        layout.addWidget(log_group)

        return tab

    def _build_script_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        self.script_top_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.script_top_splitter.setChildrenCollapsible(False)

        script_group = QGroupBox("Script Editor")
        script_layout = QVBoxLayout(script_group)

        button_panel = QWidget()
        button_grid = FlowLayout(button_panel, margin=0, horizontal_spacing=10, vertical_spacing=10)
        script_buttons = [
            ("Add Blank Step", self.add_blank_script_step),
            ("Capture Current PWM", self.add_current_state_script_step),
            ("Duplicate Selected", self.duplicate_selected_script_step),
            ("Move Up", lambda: self.move_selected_script_step(-1)),
            ("Move Down", lambda: self.move_selected_script_step(1)),
            ("Delete Selected", self.remove_selected_script_step),
            ("Clear Script", self.clear_script_steps),
        ]
        for label, handler in script_buttons:
            button = QPushButton(label)
            button.clicked.connect(handler)
            button.setMinimumHeight(38)
            button_grid.addWidget(button)
        script_layout.addWidget(button_panel)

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

        self.script_top_splitter.addWidget(script_group)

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

        self.script_top_splitter.addWidget(runner_group)
        self.script_top_splitter.setStretchFactor(0, 3)
        self.script_top_splitter.setStretchFactor(1, 2)
        layout.addWidget(self.script_top_splitter, 1)

        return tab

    def _build_command_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        target_group = QGroupBox("Command Target")
        target_layout = QVBoxLayout(target_group)
        target_hint = QLabel(
            "Choose the GATT characteristic you want to write, read, or subscribe to. This works with the connected ESP32-C3 and other BLE peripherals."
        )
        target_hint.setWordWrap(True)
        target_hint.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        target_layout.addWidget(target_hint)

        endpoint_grid = QGridLayout()
        endpoint_grid.setHorizontalSpacing(10)
        endpoint_grid.setVerticalSpacing(10)
        endpoint_grid.setColumnStretch(1, 1)

        endpoint_grid.addWidget(QLabel("Write UUID"), 0, 0)
        self.command_write_uuid_input = QLineEdit(CHAR_UUID)
        self.command_write_uuid_input.setPlaceholderText("Characteristic UUID used for write commands")
        self.command_write_uuid_input.setMinimumWidth(420)
        self.command_write_uuid_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.command_write_uuid_input.textChanged.connect(self._update_command_ui)
        endpoint_grid.addWidget(self.command_write_uuid_input, 0, 1)

        endpoint_grid.addWidget(QLabel("Read UUID"), 1, 0)
        self.command_read_uuid_input = QLineEdit(CHAR_UUID)
        self.command_read_uuid_input.setPlaceholderText("Characteristic UUID used for reads")
        self.command_read_uuid_input.setMinimumWidth(420)
        self.command_read_uuid_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.command_read_uuid_input.textChanged.connect(self._update_command_ui)
        endpoint_grid.addWidget(self.command_read_uuid_input, 1, 1)

        endpoint_grid.addWidget(QLabel("Notify UUID"), 2, 0)
        self.command_notify_uuid_input = QLineEdit(CHAR_UUID)
        self.command_notify_uuid_input.setPlaceholderText("Optional characteristic UUID used for notifications")
        self.command_notify_uuid_input.setMinimumWidth(420)
        self.command_notify_uuid_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.command_notify_uuid_input.textChanged.connect(self._update_command_ui)
        endpoint_grid.addWidget(self.command_notify_uuid_input, 2, 1)

        target_layout.addLayout(endpoint_grid)

        endpoint_buttons_widget = QWidget()
        endpoint_buttons_layout = FlowLayout(
            endpoint_buttons_widget,
            margin=0,
            horizontal_spacing=8,
            vertical_spacing=8,
        )

        self.command_refresh_btn = QPushButton("Refresh GATT Map")
        self.command_refresh_btn.clicked.connect(self.refresh_command_characteristics)
        endpoint_buttons_layout.addWidget(self.command_refresh_btn)

        self.command_use_selected_write_btn = QPushButton("Use Selected As Write")
        self.command_use_selected_write_btn.setProperty("compact", True)
        self.command_use_selected_write_btn.clicked.connect(lambda: self._assign_selected_command_uuid("write"))
        endpoint_buttons_layout.addWidget(self.command_use_selected_write_btn)

        self.command_use_selected_read_btn = QPushButton("Use Selected As Read")
        self.command_use_selected_read_btn.setProperty("compact", True)
        self.command_use_selected_read_btn.clicked.connect(lambda: self._assign_selected_command_uuid("read"))
        endpoint_buttons_layout.addWidget(self.command_use_selected_read_btn)

        self.command_use_selected_notify_btn = QPushButton("Use Selected As Notify")
        self.command_use_selected_notify_btn.setProperty("compact", True)
        self.command_use_selected_notify_btn.clicked.connect(lambda: self._assign_selected_command_uuid("notify"))
        endpoint_buttons_layout.addWidget(self.command_use_selected_notify_btn)

        self.command_restore_defaults_btn = QPushButton("Restore PWM UUIDs")
        self.command_restore_defaults_btn.setProperty("compact", True)
        self.command_restore_defaults_btn.clicked.connect(self.restore_command_defaults)
        endpoint_buttons_layout.addWidget(self.command_restore_defaults_btn)

        self.command_clear_notify_btn = QPushButton("Clear Notify UUID")
        self.command_clear_notify_btn.setProperty("compact", True)
        self.command_clear_notify_btn.clicked.connect(lambda: self.command_notify_uuid_input.clear())
        endpoint_buttons_layout.addWidget(self.command_clear_notify_btn)

        target_layout.addWidget(endpoint_buttons_widget)

        self.command_target_status_label = QLabel("Connect to a BLE device, then refresh the GATT map to pick a target characteristic.")
        self.command_target_status_label.setWordWrap(True)
        self.command_target_status_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        target_layout.addWidget(self.command_target_status_label)

        self.command_char_table = QTableWidget()
        self.command_char_table.setColumnCount(4)
        self.command_char_table.setHorizontalHeaderLabels(["Service UUID", "Characteristic UUID", "Properties", "Description"])
        self.command_char_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.command_char_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.command_char_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.command_char_table.setMinimumHeight(220)
        self.command_char_table.verticalHeader().setVisible(False)
        self.command_char_table.verticalHeader().setDefaultSectionSize(34)
        self.command_char_table.itemSelectionChanged.connect(self._update_command_ui)
        command_header = self.command_char_table.horizontalHeader()
        command_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        command_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        command_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        command_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        target_layout.addWidget(self.command_char_table)

        layout.addWidget(target_group)

        self.command_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.command_splitter.setChildrenCollapsible(False)

        compose_group = QGroupBox("Compose Command")
        compose_layout = QVBoxLayout(compose_group)

        command_mode_row = QHBoxLayout()
        command_mode_row.addWidget(QLabel("Payload Format"))
        self.command_payload_mode_combo = QComboBox()
        self.command_payload_mode_combo.addItem("Hex bytes", "hex")
        self.command_payload_mode_combo.addItem("UTF-8 text", "utf8")
        self.command_payload_mode_combo.currentIndexChanged.connect(self._update_command_input_placeholder)
        command_mode_row.addWidget(self.command_payload_mode_combo)

        self.command_append_lf_checkbox = QCheckBox("Append LF")
        command_mode_row.addWidget(self.command_append_lf_checkbox)
        command_mode_row.addStretch()
        compose_layout.addLayout(command_mode_row)

        self.command_payload_input = QLineEdit()
        self.command_payload_input.setMinimumWidth(420)
        self.command_payload_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.command_payload_input.returnPressed.connect(self.on_send_command)
        compose_layout.addWidget(self.command_payload_input)

        action_buttons_widget = QWidget()
        action_buttons_layout = FlowLayout(action_buttons_widget, margin=0, horizontal_spacing=8, vertical_spacing=8)

        self.command_send_btn = QPushButton("Send Command")
        self.command_send_btn.clicked.connect(self.on_send_command)
        action_buttons_layout.addWidget(self.command_send_btn)

        self.command_read_btn = QPushButton("Read From UUID")
        self.command_read_btn.clicked.connect(self.on_command_read)
        action_buttons_layout.addWidget(self.command_read_btn)

        self.command_start_notify_btn = QPushButton("Start Notify")
        self.command_start_notify_btn.clicked.connect(self.on_command_start_notify)
        action_buttons_layout.addWidget(self.command_start_notify_btn)

        self.command_stop_notify_btn = QPushButton("Stop Notify")
        self.command_stop_notify_btn.clicked.connect(self.on_command_stop_notify)
        action_buttons_layout.addWidget(self.command_stop_notify_btn)

        compose_layout.addWidget(action_buttons_widget)

        self.command_send_status_label = QLabel("Use the selected write UUID to send raw hex or plain text commands.")
        self.command_send_status_label.setWordWrap(True)
        self.command_send_status_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED};")
        compose_layout.addWidget(self.command_send_status_label)
        compose_layout.addStretch()

        self.command_splitter.addWidget(compose_group)

        command_log_group = QGroupBox("Command Log")
        command_log_layout = QVBoxLayout(command_log_group)
        self.command_log = QTextEdit()
        self.command_log.setReadOnly(True)
        command_log_layout.addWidget(self.command_log, 1)

        clear_command_log_btn = QPushButton("Clear Command Log")
        clear_command_log_btn.clicked.connect(self.command_log.clear)
        command_log_layout.addWidget(clear_command_log_btn)
        self.command_splitter.addWidget(command_log_group)
        self.command_splitter.setStretchFactor(0, 2)
        self.command_splitter.setStretchFactor(1, 3)
        layout.addWidget(self.command_splitter, 1)

        self._update_command_input_placeholder()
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
        self.custom_data_input.setMinimumWidth(420)
        self.custom_data_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        custom_row.addWidget(self.custom_data_input, 1)

        self.send_btn = QPushButton("Send Raw")
        self.send_btn.clicked.connect(self.on_send_custom_data)
        custom_row.addWidget(self.send_btn)
        dev_layout.addLayout(custom_row)

        self.sensor_display = QLabel("Value: --")
        self.sensor_display.setWordWrap(True)
        self.sensor_display.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 14px; font-weight: 700;")
        dev_layout.addWidget(self.sensor_display)

        layout.addWidget(dev_group)

        usb_dev_group = QGroupBox("USB Serial/JTAG Tools")
        usb_dev_layout = QVBoxLayout(usb_dev_group)

        usb_button_row = QHBoxLayout()
        self.usb_ping_btn = QPushButton("Send PING")
        self.usb_ping_btn.clicked.connect(lambda: self.send_usb_text_command("PING"))
        usb_button_row.addWidget(self.usb_ping_btn)

        self.usb_pins_btn = QPushButton("Query PINS")
        self.usb_pins_btn.clicked.connect(lambda: self.send_usb_text_command("PINS"))
        usb_button_row.addWidget(self.usb_pins_btn)
        usb_button_row.addStretch()
        usb_dev_layout.addLayout(usb_button_row)

        usb_input_row = QHBoxLayout()
        self.usb_command_input = QLineEdit()
        self.usb_command_input.setPlaceholderText("Enter USB command, for example: GPIO 4 1 or PWM 5 100 50.0 0")
        self.usb_command_input.setMinimumWidth(420)
        self.usb_command_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.usb_command_input.returnPressed.connect(self.on_send_usb_custom_command)
        usb_input_row.addWidget(self.usb_command_input, 1)

        self.usb_send_btn = QPushButton("Send USB Command")
        self.usb_send_btn.clicked.connect(self.on_send_usb_custom_command)
        usb_input_row.addWidget(self.usb_send_btn)
        usb_dev_layout.addLayout(usb_input_row)

        self.usb_status_label = QLabel("Use this section for raw Type-C USB Serial/JTAG commands.")
        self.usb_status_label.setWordWrap(True)
        self.usb_status_label.setStyleSheet(f"color: {COLOR_TEXT_MUTED}; font-size: 14px; font-weight: 700;")
        usb_dev_layout.addWidget(self.usb_status_label)

        layout.addWidget(usb_dev_group)

        self.developer_logs_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.developer_logs_splitter.setChildrenCollapsible(False)

        notify_group = QGroupBox("Notification Log")
        notify_layout = QVBoxLayout(notify_group)
        self.notify_log = QTextEdit()
        self.notify_log.setReadOnly(True)
        notify_layout.addWidget(self.notify_log)
        self.developer_logs_splitter.addWidget(notify_group)

        raw_group = QGroupBox("Raw Data")
        raw_layout = QVBoxLayout(raw_group)
        self.raw_data_display = QTextEdit()
        self.raw_data_display.setReadOnly(True)
        raw_layout.addWidget(self.raw_data_display)
        self.developer_logs_splitter.addWidget(raw_group)

        self.developer_logs_splitter.setStretchFactor(0, 1)
        self.developer_logs_splitter.setStretchFactor(1, 1)
        layout.addWidget(self.developer_logs_splitter, 1)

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

    def _is_control_connected(self) -> bool:
        if self.active_transport == TRANSPORT_BLE:
            return self.ble_client.is_connected()
        if self.active_transport == TRANSPORT_USB:
            return self.serial_client.is_connected()
        return False

    def _using_ble_transport(self) -> bool:
        return self.active_transport == TRANSPORT_BLE and self.ble_client.is_connected()

    def _using_usb_transport(self) -> bool:
        return self.active_transport == TRANSPORT_USB and self.serial_client.is_connected()

    def _is_usb_handshake_line(self, line: str) -> bool:
        return (
            line.startswith("RESP OK READY ")
            or line == "RESP OK PONG"
            or line.startswith("RESP OK PINS ")
            or line.startswith("RESP OK GPIO ")
        )

    def _mark_usb_handshake_confirmed(self):
        if not self._using_usb_transport() or self._usb_handshake_confirmed:
            return

        self._usb_handshake_confirmed = True
        self._usb_handshake_timer.stop()
        self._usb_handshake_retry_timer.stop()
        self.command_log.append("[USB] Firmware handshake confirmed")

    def _send_usb_handshake_commands(self):
        if not self._using_usb_transport() or self._usb_handshake_confirmed:
            self._usb_handshake_retry_timer.stop()
            return

        try:
            self.serial_client.write_line("PING")
            self.serial_client.write_line("PINS")
        except Exception as exc:
            self.command_log.append(f"[USB][Error] Handshake command failed: {exc}")

    def _selected_usb_port_looks_like_native_esp_jtag(self) -> bool:
        if self._selected_serial_info is None:
            return False

        vid_pid = (self._selected_serial_info.get("vid_pid") or "").upper()
        description = (self._selected_serial_info.get("description") or "").upper()
        return ("VID:303A" in vid_pid and "PID:1001" in vid_pid) or "USB SERIAL DEVICE" in description

    def _transport_display_name(self) -> str:
        if self.active_transport == TRANSPORT_BLE:
            return "BLE"
        if self.active_transport == TRANSPORT_USB:
            return "USB Serial/JTAG"
        return "None"

    def _transport_summary_text(self) -> str:
        if self._using_ble_transport() and self._selected_device_info is not None:
            return f"BLE | {self._selected_device_info['name']} | {self._selected_device_info['address']}"
        if self._using_usb_transport() and self._selected_serial_info is not None:
            return f"USB | {self._selected_serial_info['device']} | {self._selected_serial_info['description']}"
        return "No device connected"

    def _pwm_transport_ready(self) -> bool:
        if self._using_usb_transport():
            return True
        return self._using_ble_transport() and self._default_pwm_endpoint_available

    def _set_all_gpio_levels(self, level: Optional[bool]):
        for pin in GPIO_OUTPUT_PINS:
            self.gpio_levels[pin] = level
        for editor in getattr(self, "gpio_editors", []):
            editor.set_pending(False)
            editor.set_level(level)

    def _set_gpio_level_in_ui(self, pin: int, level: Optional[bool]):
        self.gpio_levels[pin] = level
        for editor in getattr(self, "gpio_editors", []):
            if editor.pin == pin:
                editor.set_pending(False)
                editor.set_level(level)
                break

    def _set_gpio_pending_in_ui(self, pin: int, pending: bool):
        for editor in getattr(self, "gpio_editors", []):
            if editor.pin == pin:
                editor.set_pending(pending)
                break

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_responsive_layouts()

    def _set_splitter_orientation(self, splitter: Optional[QSplitter], orientation: Qt.Orientation):
        if splitter is None or splitter.orientation() == orientation:
            return
        splitter.setOrientation(orientation)
        splitter.setSizes([1, 1])

    def _update_responsive_layouts(self):
        width = self.width()
        self._set_splitter_orientation(
            getattr(self, "pwm_top_splitter", None),
            Qt.Orientation.Vertical if width < 1200 else Qt.Orientation.Horizontal,
        )
        self._set_splitter_orientation(
            getattr(self, "pwm_content_splitter", None),
            Qt.Orientation.Vertical if width < 1380 else Qt.Orientation.Horizontal,
        )
        self._set_splitter_orientation(
            getattr(self, "script_top_splitter", None),
            Qt.Orientation.Vertical if width < 1180 else Qt.Orientation.Horizontal,
        )
        self._set_splitter_orientation(
            getattr(self, "command_splitter", None),
            Qt.Orientation.Vertical if width < 1180 else Qt.Orientation.Horizontal,
        )
        self._set_splitter_orientation(
            getattr(self, "developer_logs_splitter", None),
            Qt.Orientation.Vertical if width < 980 else Qt.Orientation.Horizontal,
        )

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

    def _current_pwm_state(self, *, commit_pending_text: bool = False) -> PwmState:
        if commit_pending_text:
            self.pwm_freq_spin.interpretText()
        return PwmState(
            frequency=self.pwm_freq_spin.value(),
            channels=tuple(editor.config(commit_pending_text=commit_pending_text) for editor in self.channel_editors),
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
        self.connect_usb_btn.setEnabled(not connected and self.usb_ports_table.currentRow() >= 0)
        self.disconnect_btn.setEnabled(connected)
        ble_tools_connected = self._using_ble_transport()
        self.toggle_btn.setEnabled(ble_tools_connected)
        self.send_btn.setEnabled(ble_tools_connected)
        self.read_btn.setEnabled(ble_tools_connected)
        usb_tools_connected = self._using_usb_transport()
        if hasattr(self, "usb_send_btn"):
            self.usb_send_btn.setEnabled(usb_tools_connected)
            self.usb_ping_btn.setEnabled(usb_tools_connected)
            self.usb_pins_btn.setEnabled(usb_tools_connected)
            self.usb_command_input.setEnabled(usb_tools_connected)
            self.usb_status_label.setText(
                "USB Serial/JTAG connected. Commands use the firmware text protocol."
                if usb_tools_connected
                else "Use this section for raw Type-C USB Serial/JTAG commands."
            )

        if connected:
            transport_name = self._transport_display_name()
            self.connection_chip.setText(f"{transport_name} Connected")
            self.connection_chip.setStyleSheet(
                f"background: #11271a; color: #86efac; border: 1px solid #1f5c33; border-radius: 12px; padding: 6px 12px; font-weight: 700;"
            )
            self.device_summary_label.setText(self._transport_summary_text())
            if self.connection_drawer.isVisible():
                self.connection_drawer.hide()
                self.toggle_connection_drawer_btn.setText("Devices")
        else:
            self.connected_characteristics = []
            self._default_pwm_endpoint_available = True
            self.connection_chip.setText("Disconnected")
            self.connection_chip.setStyleSheet(
                f"background: #2b1a1a; color: #fca5a5; border: 1px solid #5f2a2a; border-radius: 12px; padding: 6px 12px; font-weight: 700;"
            )
            self._selected_device_info = None
            self._selected_serial_info = None
            self.device_summary_label.setText("No device connected")
            self.pwm_connection_label.setText("Connect a device to push manual PWM updates.")
            self._auto_apply_timer.stop()
            self._clear_command_characteristics()
            self._set_all_gpio_levels(None)

        self._update_command_ui()
        self._refresh_pwm_ui()
        self._refresh_gpio_ui()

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
        self.period_label.setText(f"Period: {period_ms:.2f} ms | 3 transport writes per full PWM snapshot")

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
        pwm_ready = self._pwm_transport_ready()
        if self.script_running:
            self.pwm_sync_label.setText("Script is driving output")
            self.pwm_sync_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_WARNING};")
        elif self._apply_in_flight:
            self.pwm_sync_label.setText("Applying...")
            self.pwm_sync_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_WARNING};")
        elif self._using_ble_transport() and not self._default_pwm_endpoint_available:
            self.pwm_sync_label.setText("PWM endpoint not found")
            self.pwm_sync_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_DANGER};")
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

        if not self._is_control_connected():
            self.pwm_connection_label.setText("Connect over BLE or USB to push manual PWM updates.")
        elif self._using_ble_transport() and not self._default_pwm_endpoint_available:
            self.pwm_connection_label.setText(
                "Connected, but this device does not expose the default PWM characteristic. Use Command Console or connect to the PWM firmware."
            )
        elif self._using_usb_transport():
            self.pwm_connection_label.setText("Connected over USB Serial/JTAG. Live PWM edits can now be pushed to the device.")
        else:
            self.pwm_connection_label.setText("Connected over BLE. Live PWM edits can now be pushed to the device.")

        self.pwm_restore_btn.setEnabled(
            self.last_applied_state is not None
            and dirty
            and not self._apply_in_flight
            and not self.script_running
        )
        self.pwm_apply_btn.setEnabled(pwm_ready and not self._apply_in_flight and not self.script_running)
        self.pwm_apply_btn.setText("Apply To Device" if not self._apply_in_flight else "Applying...")

    def _refresh_gpio_ui(self):
        if not hasattr(self, "gpio_status_label"):
            return

        gpio_interactive = self._is_control_connected()
        if not self._is_control_connected():
            self.gpio_status_label.setText("Connect over BLE or USB to drive managed GPIO outputs.")
            self.gpio_status_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_TEXT};")
        elif self._using_usb_transport():
            self.gpio_status_label.setText("USB Serial/JTAG connected")
            self.gpio_status_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_SUCCESS};")
        elif self._using_ble_transport():
            self.gpio_status_label.setText("BLE connected")
            self.gpio_status_label.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_SUCCESS};")

        self.usb_query_pins_btn.setEnabled(self._using_usb_transport())
        for editor in getattr(self, "gpio_editors", []):
            editor.set_transport_enabled(gpio_interactive)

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
        if (
            self.auto_apply_checkbox.isChecked()
            and self._pwm_transport_ready()
            and not self.script_running
        ):
            self._auto_apply_timer.start(AUTO_APPLY_DEBOUNCE_MS)

    def _auto_apply_if_needed(self):
        if self.script_running:
            return
        if self._using_ble_transport() and not self._default_pwm_endpoint_available:
            return
        if not self._is_control_connected() or self._apply_in_flight:
            if self._apply_in_flight:
                self._apply_retry_requested = True
            return
        if self._state_equals(self._current_pwm_state(), self.last_applied_state):
            return
        self.on_pwm_apply(silent=True)

    def _notification_bridge(self, sender, data):
        self.notification_received.emit(str(sender), bytes(data))

    def restore_command_defaults(self):
        self.command_write_uuid_input.setText(CHAR_UUID)
        self.command_read_uuid_input.setText(CHAR_UUID)
        self.command_notify_uuid_input.setText(CHAR_UUID)

    def _clear_command_characteristics(self):
        if hasattr(self, "command_char_table"):
            self.command_char_table.setRowCount(0)
        self.connected_characteristics = []

    def _selected_command_characteristic(self) -> Optional[dict]:
        row = self.command_char_table.currentRow()
        if 0 <= row < len(self.connected_characteristics):
            return self.connected_characteristics[row]
        return None

    def _select_command_characteristic_by_uuid(self, char_uuid: str):
        target_uuid = char_uuid.strip().lower()
        for row, entry in enumerate(self.connected_characteristics):
            if entry["char_uuid"].strip().lower() == target_uuid:
                self.command_char_table.selectRow(row)
                return

    def _populate_command_characteristics(self, entries: list[dict]):
        self.connected_characteristics = entries
        self.command_char_table.setRowCount(0)

        for entry in entries:
            row = self.command_char_table.rowCount()
            self.command_char_table.insertRow(row)

            service_item = QTableWidgetItem(entry["service_uuid"])
            service_item.setData(Qt.ItemDataRole.UserRole, entry)
            self.command_char_table.setItem(row, 0, service_item)
            self.command_char_table.setItem(row, 1, QTableWidgetItem(entry["char_uuid"]))
            self.command_char_table.setItem(row, 2, QTableWidgetItem(", ".join(entry["properties"])))
            description = entry["char_description"] or entry["service_description"] or "--"
            self.command_char_table.setItem(row, 3, QTableWidgetItem(description))

    def _assign_selected_command_uuid(self, target: str):
        entry = self._selected_command_characteristic()
        if entry is None:
            return

        capabilities = {
            "write": entry["writable"],
            "read": entry["readable"],
            "notify": entry["notifiable"],
        }
        if not capabilities[target]:
            QMessageBox.warning(
                self,
                "Unsupported Characteristic",
                f"The selected characteristic does not advertise {target} support.",
            )
            return

        inputs = {
            "write": self.command_write_uuid_input,
            "read": self.command_read_uuid_input,
            "notify": self.command_notify_uuid_input,
        }
        inputs[target].setText(entry["char_uuid"])
        self._update_command_ui()

    def _command_uuid_from_input(self, input_widget: QLineEdit, label: str, *, allow_empty: bool = False) -> Optional[str]:
        value = input_widget.text().strip()
        if value:
            return value
        if allow_empty:
            return None
        raise ValueError(f"{label} UUID is empty")

    def _update_command_input_placeholder(self):
        mode = self.command_payload_mode_combo.currentData()
        if mode == "utf8":
            self.command_payload_input.setPlaceholderText("Enter a plain-text command, for example: AT+STATUS?")
        else:
            self.command_payload_input.setPlaceholderText("Enter raw hex bytes, for example: 20 05 64 F4 01 01")

    def _format_ascii_preview(self, payload: bytes) -> str:
        preview = payload.decode("utf-8", errors="replace").replace("\r", "\\r").replace("\n", "\\n")
        return preview if preview else "<binary>"

    def _format_payload_log(self, payload: bytes) -> str:
        return f"hex={payload.hex(' ')} | text={self._format_ascii_preview(payload)}"

    def _build_command_payload(self) -> bytes:
        raw_text = self.command_payload_input.text()
        if not raw_text.strip():
            raise ValueError("command payload is empty")

        if self.command_payload_mode_combo.currentData() == "utf8":
            payload = raw_text.encode("utf-8")
        else:
            payload = self._parse_hex_input(raw_text)

        if self.command_append_lf_checkbox.isChecked():
            payload += b"\n"

        if not payload:
            raise ValueError("command payload is empty")
        return payload

    def _update_command_ui(self):
        connected = self._using_ble_transport()
        selected = self._selected_command_characteristic()

        if hasattr(self, "command_refresh_btn"):
            self.command_refresh_btn.setEnabled(connected)
            self.command_use_selected_write_btn.setEnabled(connected and selected is not None and selected["writable"])
            self.command_use_selected_read_btn.setEnabled(connected and selected is not None and selected["readable"])
            self.command_use_selected_notify_btn.setEnabled(connected and selected is not None and selected["notifiable"])

            has_write_uuid = bool(self.command_write_uuid_input.text().strip())
            has_read_uuid = bool(self.command_read_uuid_input.text().strip())
            has_notify_uuid = bool(self.command_notify_uuid_input.text().strip())

            self.command_send_btn.setEnabled(connected and has_write_uuid)
            self.command_read_btn.setEnabled(connected and has_read_uuid)
            self.command_start_notify_btn.setEnabled(connected and has_notify_uuid)
            self.command_stop_notify_btn.setEnabled(connected and self.ble_client.active_notify_uuid is not None)

            if not connected:
                if self._using_usb_transport():
                    self.command_target_status_label.setText("BLE GATT tools are unavailable while USB Serial/JTAG is the active transport.")
                else:
                    self.command_target_status_label.setText(
                        "Connect to a BLE device, then refresh the GATT map to pick a target characteristic."
                    )
            elif not self.connected_characteristics:
                self.command_target_status_label.setText(
                    "Connected. Refresh the GATT map to inspect services and choose command endpoints."
                )
            elif selected is not None:
                self.command_target_status_label.setText(
                    f"Selected {selected['char_uuid']} | Properties: {', '.join(selected['properties'])}"
                )
            else:
                self.command_target_status_label.setText(
                    f"Loaded {len(self.connected_characteristics)} characteristics from the connected device."
                )

            active_notify = self.ble_client.active_notify_uuid or "--"
            self.command_send_status_label.setText(
                " | ".join(
                    [
                        f"Write {self.command_write_uuid_input.text().strip() or '--'}",
                        f"Read {self.command_read_uuid_input.text().strip() or '--'}",
                        f"Notify {self.command_notify_uuid_input.text().strip() or '--'}",
                        f"Active {active_notify}",
                    ]
                )
            )

    def refresh_command_characteristics(self):
        if not self._using_ble_transport():
            QMessageBox.warning(self, "Not Connected", "Connect to a device before refreshing the GATT map.")
            return

        self.command_refresh_btn.setEnabled(False)
        self.command_refresh_btn.setText("Refreshing...")
        self.command_target_status_label.setText("Reading GATT services and characteristics...")

        worker = self.run_async(self.ble_client.discover_characteristics())
        worker.result.connect(self._on_command_characteristics_loaded)
        worker.error.connect(self._on_command_characteristics_error)
        worker.finished.connect(self._on_command_characteristics_finished)
        worker.start()

    def _on_command_characteristics_loaded(self, entries: list[dict]):
        self._populate_command_characteristics(entries)
        self._default_pwm_endpoint_available = any(
            entry["char_uuid"].strip().lower() == CHAR_UUID.lower() and entry["writable"] for entry in entries
        )
        if not self._default_pwm_endpoint_available:
            self._auto_apply_timer.stop()

        preferred_uuid = CHAR_UUID if self._default_pwm_endpoint_available else None
        if preferred_uuid is not None:
            self._select_command_characteristic_by_uuid(preferred_uuid)
        elif entries:
            writable_index = next((index for index, entry in enumerate(entries) if entry["writable"]), 0)
            self.command_char_table.selectRow(writable_index)

        if entries:
            self.command_log.append(f"[Command] Loaded {len(entries)} GATT characteristics")
        else:
            self.command_log.append("[Command] Connected device returned no characteristics")

        self._refresh_pwm_ui()
        self._update_command_ui()

    def _on_command_characteristics_error(self, error: str):
        self.command_log.append(f"[Command][Error] Failed to load GATT map: {error}")
        self.command_target_status_label.setText(f"GATT discovery failed: {error}")

    def _on_command_characteristics_finished(self):
        self.command_refresh_btn.setText("Refresh GATT Map")
        self._update_command_ui()

    def on_send_command(self):
        if not self._using_ble_transport():
            QMessageBox.warning(self, "Not Connected", "Connect to a device before sending commands.")
            return

        try:
            write_uuid = self._command_uuid_from_input(self.command_write_uuid_input, "Write")
            payload = self._build_command_payload()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Command", str(exc))
            return

        worker = self.run_async(self.ble_client.write_characteristic(payload, write_uuid))
        worker.result.connect(lambda _result=None, uuid=write_uuid, sent_payload=payload: self._on_command_write_result(uuid, sent_payload))
        worker.error.connect(lambda error, uuid=write_uuid: self.command_log.append(f"[Command][Error][Write {uuid}] {error}"))
        worker.start()

    def _on_command_write_result(self, char_uuid: str, payload: bytes):
        self.command_log.append(f"[Command][Sent][{char_uuid}] {self._format_payload_log(payload)}")

    def on_command_read(self):
        if not self._using_ble_transport():
            QMessageBox.warning(self, "Not Connected", "Connect to a device before reading.")
            return

        try:
            read_uuid = self._command_uuid_from_input(self.command_read_uuid_input, "Read")
        except ValueError as exc:
            QMessageBox.warning(self, "Missing UUID", str(exc))
            return

        worker = self.run_async(self.ble_client.read_characteristic(read_uuid))
        worker.result.connect(lambda data, uuid=read_uuid: self._on_command_read_result(uuid, data))
        worker.error.connect(lambda error, uuid=read_uuid: self.command_log.append(f"[Command][Error][Read {uuid}] {error}"))
        worker.start()

    def _on_command_read_result(self, char_uuid: str, data: bytes):
        self.command_log.append(f"[Command][Read][{char_uuid}] {self._format_payload_log(data)}")

    def on_command_start_notify(self):
        if not self._using_ble_transport():
            QMessageBox.warning(self, "Not Connected", "Connect to a device before starting notifications.")
            return

        try:
            notify_uuid = self._command_uuid_from_input(self.command_notify_uuid_input, "Notify")
        except ValueError as exc:
            QMessageBox.warning(self, "Missing UUID", str(exc))
            return

        worker = self.run_async(self.ble_client.start_notifications(notify_uuid, self._notification_bridge))
        worker.result.connect(self._on_command_notify_started)
        worker.error.connect(lambda error, uuid=notify_uuid: self.command_log.append(f"[Command][Error][Notify {uuid}] {error}"))
        worker.finished.connect(self._update_command_ui)
        worker.start()

    def _on_command_notify_started(self, active_uuid: str):
        self.command_log.append(f"[Command][Notify] Listening on {active_uuid}")
        self._update_command_ui()

    def on_command_stop_notify(self):
        if not self._using_ble_transport() or self.ble_client.active_notify_uuid is None:
            return

        active_uuid = self.ble_client.active_notify_uuid
        worker = self.run_async(self.ble_client.stop_notifications(active_uuid))
        worker.result.connect(lambda _result=None, uuid=active_uuid: self._on_command_notify_stopped(uuid))
        worker.error.connect(lambda error, uuid=active_uuid: self.command_log.append(f"[Command][Error][Stop Notify {uuid}] {error}"))
        worker.finished.connect(self._update_command_ui)
        worker.start()

    def _on_command_notify_stopped(self, char_uuid: str):
        self.command_log.append(f"[Command][Notify] Stopped listening on {char_uuid}")
        self._update_command_ui()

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
        can_connect = not self._is_control_connected() and row >= 0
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

    def on_refresh_usb_ports(self):
        self._serial_scan_results = self.serial_client.list_ports()
        self.usb_ports_table.setRowCount(0)

        for port in self._serial_scan_results:
            row = self.usb_ports_table.rowCount()
            self.usb_ports_table.insertRow(row)
            self.usb_ports_table.setItem(row, 0, QTableWidgetItem(port["device"]))
            self.usb_ports_table.setItem(row, 1, QTableWidgetItem(port["description"]))
            self.usb_ports_table.setItem(row, 2, QTableWidgetItem(port["vid_pid"]))

        if self._serial_scan_results:
            self.usb_ports_table.selectRow(0)
            top = self._serial_scan_results[0]
            self.usb_hint_label.setText(
                f"Found {len(self._serial_scan_results)} serial ports. Top candidate: {top['device']} | {top['description']}"
            )
        else:
            self.usb_hint_label.setText("No serial ports found. Plug the ESP32-C3 Type-C cable in and refresh again.")

    def on_usb_port_selected(self):
        row = self.usb_ports_table.currentRow()
        can_connect = not self._is_control_connected() and row >= 0
        self.connect_usb_btn.setEnabled(can_connect)

        if row >= 0:
            info = {
                "device": self.usb_ports_table.item(row, 0).text(),
                "description": self.usb_ports_table.item(row, 1).text(),
                "vid_pid": self.usb_ports_table.item(row, 2).text(),
            }
            self._selected_serial_info = info
            self.usb_hint_label.setText(
                f"Selected: {info['device']} | {info['description']} | {info['vid_pid'] or 'No VID/PID'}"
            )

    def on_connect_usb(self):
        if self._is_control_connected():
            QMessageBox.warning(self, "Already Connected", "Disconnect the current transport before opening USB.")
            return

        row = self.usb_ports_table.currentRow()
        if row < 0:
            QMessageBox.warning(self, "No USB Port", "Please select a serial port")
            return

        port_item = self.usb_ports_table.item(row, 0)
        desc_item = self.usb_ports_table.item(row, 1)
        if port_item is None:
            QMessageBox.warning(self, "No USB Port", "Selected row has no serial port name")
            return

        self.connect_usb_btn.setEnabled(False)
        self.connect_usb_btn.setText("Connecting...")
        self.usb_hint_label.setText(f"Connecting to {port_item.text()} ({desc_item.text() if desc_item else ''})...")

        try:
            self.serial_client.connect(
                port_item.text(),
                on_line=self._on_usb_line_received,
                on_error=self._on_usb_error,
            )
        except Exception as exc:
            self.connect_usb_btn.setText("Connect USB")
            self.connect_usb_btn.setEnabled(True)
            QMessageBox.critical(self, "USB Connection Error", f"Failed to open serial port: {exc}")
            return

        self.active_transport = TRANSPORT_USB
        self._usb_handshake_confirmed = False
        self._default_pwm_endpoint_available = True
        self._clear_command_characteristics()
        self._set_connected_state(True)
        self.usb_hint_label.setText("USB port opened. Waiting for firmware handshake...")
        self.command_log.append("[USB] Port opened, validating firmware handshake")
        self.gpio_log.append("[GPIO] USB Serial/JTAG connected")
        self.connect_usb_btn.setText("Connect USB")
        self._usb_handshake_timer.start(USB_HANDSHAKE_TIMEOUT_MS)
        self._usb_handshake_retry_timer.start()
        self._queue_auto_apply()

    def _disconnect_usb_transport(self):
        self._usb_handshake_timer.stop()
        self._usb_handshake_retry_timer.stop()
        self._usb_handshake_confirmed = False
        self.serial_client.disconnect()

    def _on_usb_line_received(self, line: str):
        self.command_log.append(f"[USB] {line}")
        self.raw_data_display.setText(line)
        if self._is_usb_handshake_line(line):
            self._mark_usb_handshake_confirmed()
        if line.startswith("RESP OK PINS "):
            self.usb_status_label.setText(f"Firmware reported managed pins: {line.removeprefix('RESP OK PINS ')}")
        elif line.startswith("RESP OK GPIO "):
            self.usb_status_label.setText(line)
        elif line.startswith("RESP OK READY "):
            self.usb_status_label.setText("USB Serial/JTAG connected and ready.")
        elif line == "RESP OK PONG":
            self.usb_status_label.setText("USB firmware responded to PING.")

    def _on_usb_error(self, error: str):
        self.command_log.append(f"[USB][Error] {error}")
        if self._using_usb_transport():
            self._disconnect_usb_transport()
            self.active_transport = None
            self._set_connected_state(False)

    def _on_usb_handshake_timeout(self):
        if not self._using_usb_transport() or self._usb_handshake_confirmed:
            return

        port_name = self._selected_serial_info["device"] if self._selected_serial_info is not None else "selected port"
        self.command_log.append(f"[USB][Error] No firmware handshake received from {port_name}")
        self.usb_hint_label.setText("Opened COM port, but firmware handshake did not respond.")
        self._disconnect_usb_transport()
        self.active_transport = None
        self._set_connected_state(False)

        if self._selected_usb_port_looks_like_native_esp_jtag():
            details = (
                f"{port_name} is the ESP32-C3 native USB Serial/JTAG port, but the firmware command channel did not answer.\n\n"
                "In this situation the chip is often still sitting in ROM download mode after flashing, so BLE disappears and the app USB protocol never starts.\n\n"
                "Try this sequence:\n"
                "1. Close ESP-IDF Monitor and any serial terminal on that COM port.\n"
                "2. Press EN/RESET once, or unplug/replug power, so the chip boots the application.\n"
                "3. Wait 2-3 seconds, then connect from this app again.\n\n"
                "If the board repeatedly falls back into download mode, avoid using the Type-C USB Serial/JTAG transport for control on this setup and use BLE or an external USB-UART bridge instead."
            )
        else:
            details = (
                f"{port_name} opened successfully, but it did not respond to the PWM firmware USB protocol.\n\n"
                "Expected replies include RESP OK READY USB_SERIAL_JTAG, RESP OK PONG, or RESP OK PINS ...\n"
                "This usually means you selected the wrong COM port or the board is not running the latest firmware."
            )

        QMessageBox.warning(
            self,
            "USB Handshake Failed",
            details,
        )

    def on_connect(self):
        if self._is_control_connected():
            QMessageBox.warning(self, "Already Connected", "Disconnect the current transport before opening BLE.")
            return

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
        def on_notify(sender, data):
            self.notification_received.emit(str(sender), bytes(data))

        return await self.ble_client.connect(address, on_notify)

    def _on_connect_result(self, success: bool):
        if success:
            self.active_transport = TRANSPORT_BLE
            self._set_connected_state(True)
            if self._selected_device_info is not None:
                self.device_summary_label.setText(
                    f"BLE | {self._selected_device_info['name']} | {self._selected_device_info['address']}"
                )
            self.device_hint_label.setText(
                "Connected successfully. Refresh the Command Console GATT map to target any writable characteristic on this device."
            )
            self.notify_log.append("[Connected to device]")
            self.command_log.append("[Command] Connected to device")

            if self.ble_client.last_warning:
                self.notify_log.append(f"[Warning] {self.ble_client.last_warning}")
                self.command_log.append(f"[Command][Warning] {self.ble_client.last_warning}")

            self.refresh_command_characteristics()
            self._queue_auto_apply()
        else:
            self.active_transport = None
            self._set_connected_state(False)
            self.device_hint_label.setText("Connection failed.")
            self.notify_log.append("[Connection failed]")

    def _on_connect_finished(self):
        self.connect_btn.setText("Connect")
        if not self._is_control_connected():
            self.connect_btn.setEnabled(self.devices_table.currentRow() >= 0)

    def _on_connect_error(self, error: str):
        self.active_transport = None
        self._set_connected_state(False)
        self.device_hint_label.setText(f"Connection error: {error}")
        QMessageBox.critical(self, "Connection Error", f"Failed to connect: {error}")

    def on_disconnect(self):
        if self.script_running:
            self.stop_script_run()

        if self._using_usb_transport():
            self._disconnect_usb_transport()
            self._on_disconnect_finished()
            return

        if self._using_ble_transport():
            worker = self.run_async(self.ble_client.disconnect())
            worker.finished.connect(self._on_disconnect_finished)
            worker.start()

    def _on_disconnect_finished(self):
        self._usb_handshake_timer.stop()
        self._usb_handshake_retry_timer.stop()
        self._usb_handshake_confirmed = False
        self.active_transport = None
        self._set_connected_state(False)
        self.notify_log.append("[Disconnected from device]")
        self.command_log.append("[Command] Disconnected from device")

    def _on_notification_received(self, sender: str, data: bytes):
        hex_data = data.hex()
        dec_values = list(data)
        self.notify_log.append(f"[Notification][{sender}] {hex_data}")
        self.command_log.append(f"[Command][Notify][{sender}] {self._format_payload_log(data)}")
        self.raw_data_display.setText(f"Sender: {sender}\nHex: {hex_data}\nDec: {dec_values}")

    def on_toggle_device(self):
        if not self._using_ble_transport():
            QMessageBox.warning(self, "BLE Not Connected", "This tool sends a direct BLE write and is available only when BLE is the active transport.")
            return
        worker = self.run_async(self.async_toggle_device())
        worker.error.connect(lambda error: self.notify_log.append(f"[Error] {error}"))
        worker.start()

    async def async_toggle_device(self):
        await self.ble_client.write_characteristic(b"\x01")
        return "Toggle command sent"

    def on_send_custom_data(self):
        if not self._using_ble_transport():
            QMessageBox.warning(self, "BLE Not Connected", "Raw hex writes in this panel are available only when BLE is the active transport.")
            return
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
        if not self._using_ble_transport():
            QMessageBox.warning(self, "BLE Not Connected", "Characteristic reads in this panel are available only when BLE is the active transport.")
            return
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

    def send_usb_text_command(self, command: str):
        if not self._using_usb_transport():
            QMessageBox.warning(self, "USB Not Connected", "Connect over USB Serial/JTAG before sending USB commands.")
            return

        try:
            self.serial_client.write_line(command)
        except Exception as exc:
            QMessageBox.critical(self, "USB Write Error", f"Failed to send USB command: {exc}")
            return
        self.command_log.append(f"[USB][Sent] {command}")

    def on_send_usb_custom_command(self):
        command = self.usb_command_input.text().strip()
        if not command:
            QMessageBox.warning(self, "Empty Command", "Enter a USB command to send.")
            return
        self.send_usb_text_command(command)
        self.usb_command_input.clear()

    def set_all_gpio_off(self):
        if not self._is_control_connected():
            QMessageBox.warning(self, "Not Connected", "Connect over BLE or USB before changing GPIO outputs.")
            return

        for pin in GPIO_OUTPUT_PINS:
            self._set_gpio_pending_in_ui(pin, True)
        worker = self.run_async(self.async_set_all_gpio_levels(False))
        worker.result.connect(self._on_all_gpio_levels_result)
        worker.error.connect(self._on_all_gpio_levels_error)
        worker.start()

    def on_gpio_level_change_requested(self, pin: int, level: bool):
        if not self._is_control_connected():
            self._set_gpio_level_in_ui(pin, self.gpio_levels.get(pin))
            QMessageBox.warning(self, "Not Connected", "Connect over BLE or USB before changing GPIO outputs.")
            return

        previous_level = self.gpio_levels.get(pin)
        self._set_gpio_pending_in_ui(pin, True)
        worker = self.run_async(self.async_set_gpio_level(pin, level))
        worker.result.connect(self._on_gpio_level_result)
        worker.error.connect(
            lambda error, target_pin=pin, prior_level=previous_level: self._on_gpio_level_error(
                target_pin,
                prior_level,
                error,
            )
        )
        worker.start()

    async def async_set_gpio_level(self, pin: int, level: bool) -> tuple[int, bool]:
        if self._using_usb_transport():
            self.serial_client.write_line(f"GPIO {pin} {1 if level else 0}")
        else:
            payload = bytes((GPIO_CMD_TYPE, pin, 1 if level else 0))
            await self.ble_client.write_characteristic(payload, CHAR_UUID)
        return pin, level

    async def async_set_all_gpio_levels(self, level: bool) -> list[tuple[int, bool]]:
        results = []
        for pin in GPIO_OUTPUT_PINS:
            results.append(await self.async_set_gpio_level(pin, level))
        return results

    def _on_gpio_level_result(self, result: tuple[int, bool]):
        pin, level = result
        self._set_gpio_level_in_ui(pin, level)
        self.gpio_log.append(f"[GPIO] GPIO{pin} -> {'ON' if level else 'OFF'} via {self._transport_display_name()}")

    def _on_all_gpio_levels_result(self, results: list[tuple[int, bool]]):
        for pin, level in results:
            self._set_gpio_level_in_ui(pin, level)
        self.gpio_log.append(f"[GPIO] Set {len(results)} managed pins to OFF via {self._transport_display_name()}")

    def _on_gpio_level_error(self, pin: int, previous_level: Optional[bool], error: str):
        self._set_gpio_level_in_ui(pin, previous_level)
        self.gpio_log.append(f"[GPIO][Error] GPIO{pin}: {error}")

    def _on_all_gpio_levels_error(self, error: str):
        for pin in GPIO_OUTPUT_PINS:
            self._set_gpio_pending_in_ui(pin, False)
        self.gpio_log.append(f"[GPIO][Error] All OFF: {error}")

    def query_usb_supported_pins(self):
        if not self._using_usb_transport():
            QMessageBox.warning(self, "USB Not Active", "Connect over USB Serial/JTAG before querying firmware-supported pins.")
            return
        self.send_usb_text_command("PINS")

    def on_pwm_apply(self, silent: bool = False):
        if self.script_running:
            if not silent:
                QMessageBox.warning(self, "Script Running", "Stop the active script before applying manual PWM.")
            return

        if not self._is_control_connected():
            if not silent:
                QMessageBox.warning(self, "Not Connected", "Please connect to device first")
            return

        if self._using_ble_transport() and not self._default_pwm_endpoint_available:
            if not silent:
                QMessageBox.warning(
                    self,
                    "PWM Endpoint Missing",
                    "The connected device does not expose the default PWM characteristic. Use Command Console or connect to the PWM firmware.",
                )
            return

        if self._apply_in_flight:
            self._apply_retry_requested = True
            return

        state = self._current_pwm_state(commit_pending_text=True)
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
        if self._using_usb_transport():
            for channel in state.channels:
                command = f"PWM {channel.pin} {state.frequency} {channel.duty:.1f} {1 if channel.inverted else 0}"
                self.serial_client.write_line(command)
        else:
            for channel in state.channels:
                payload = self.generate_pwm_command(channel.pin, state.frequency, channel.duty, channel.inverted)
                await self.ble_client.write_pwm_command(payload)
        return state

    def _on_pwm_apply_result(self, state: PwmState):
        self.last_applied_state = state
        self.last_applied_at = datetime.now()
        for channel in state.channels:
            self.pwm_log.append(
                f"[OK][{self._transport_display_name()}] GPIO{channel.pin}: duty={channel.duty:.1f}%, polarity={'inverted' if channel.inverted else 'non-inverted'}, freq={state.frequency} Hz"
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
        state = self._current_pwm_state(commit_pending_text=True)
        self._append_script_row(ScriptStep(SCRIPT_DEFAULT_DURATION_MS, state, ""))
        self.script_log.append("[Script] Added blank step from current PWM state")

    def add_current_state_script_step(self):
        self._append_script_row(
            ScriptStep(
                SCRIPT_DEFAULT_DURATION_MS,
                self._current_pwm_state(commit_pending_text=True),
                "Captured current state",
            )
        )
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
        if not self._is_control_connected():
            QMessageBox.warning(self, "Not Connected", "Connect to a device before running a script.")
            return
        if self._using_ble_transport() and not self._default_pwm_endpoint_available:
            QMessageBox.warning(
                self,
                "PWM Endpoint Missing",
                "The connected device does not expose the default PWM characteristic required for PWM script playback.",
            )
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
