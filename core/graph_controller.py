import csv
import os

import numpy as np
import pyqtgraph as pg
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QFileDialog, QFrame, QLabel, QVBoxLayout

from core.analysis import rolling_median
from core.state_controller import REPORT_INTERVAL_MS
from core.theme import COLORS, SERIES_KEYS, SPACE_MD, SPACE_SM, UI_FONT, UNITS

# Default Y range per series; the axis expands when live data exceeds it
Y_RANGE = {"torque": (0, 6), "current": (0, 5), "voltage": (0, 8)}
CSV_HEADER = {"torque": "Torque [kgf.cm]", "current": "Corrente [A]", "voltage": "Tensão [V]"}
# Extra columns sent by firmware v3: timestamp and unfiltered readings. Not plotted, only exported.
EXTRA_KEYS = ["time_ms", "raw_current", "raw_voltage"]


class GraphController:
    def __init__(self, ui, state_controller):
        self.ui = ui
        self.state_controller = state_controller

        self.ui.clearButton.clicked.connect(self.reset_plots)
        self.ui.exportButton.clicked.connect(self.export_csv)
        # Disabled together with the "Suavizar" button in MainWindow
        # self.ui.smoothButton.toggled.connect(self.set_smoothing)

        # Display-only smoothing. self.data always holds the raw samples.
        self.smoothing = False

        # Rolling buffer: the newest sample is always at the right edge.
        self.data_len = 1200
        self.sample_count = 0  # valid samples in the buffer (<= data_len)
        self.x_data = np.arange(self.data_len)
        self.data = {key: np.zeros(self.data_len) for key in SERIES_KEYS}
        # NaN where the firmware did not send the value (v1 / v2)
        self.extra = {key: np.full(self.data_len, np.nan) for key in EXTRA_KEYS}

        self.plots, self.curves, self.crosshairs = {}, {}, {}
        tick_font = QFont(UI_FONT)
        tick_font.setPixelSize(11)

        for key in SERIES_KEYS:
            plot = self._build_plot(key, tick_font)
            self.plots[key] = plot
            self.curves[key] = plot.plot(pen=pg.mkPen(COLORS["series_" + key], width=2))
            self.crosshairs[key] = self._add_crosshair(plot)
            self.ui.chartsLayout.addWidget(self._wrap_in_card(key, plot), 1)

        # One shared X axis; only the bottom chart shows tick labels
        self.plots["current"].setXLink(self.plots["torque"])
        self.plots["voltage"].setXLink(self.plots["torque"])
        for key in ("torque", "current"):
            self.plots[key].getAxis("bottom").setStyle(showValues=False)

        # Proxies kept as attributes so they aren't garbage collected
        self._proxies = [
            pg.SignalProxy(plot.scene().sigMouseMoved, rateLimit=60, slot=self._make_mouse_slot(plot))
            for plot in self.plots.values()
        ]
        for plot in self.plots.values():
            plot.scene().sigMouseClicked.connect(self._on_click)

        self.state_controller.state_changed.connect(self._on_state_changed)
        self.reset_plots()

    # ------------------------------------------------------------------ #
    def _build_plot(self, key, tick_font):
        plot = pg.PlotWidget()
        plot.setBackground(COLORS["bg_surface"])
        plot.setMinimumHeight(100)
        plot.showGrid(x=True, y=True, alpha=0.18)
        plot.hideButtons()
        plot.setMenuEnabled(False)
        plot.setXRange(0, self.data_len, padding=0)
        plot.setYRange(*Y_RANGE[key], padding=0.05)

        for name in ("left", "bottom"):
            axis = plot.getAxis(name)
            axis.setPen(pg.mkPen(COLORS["border"]))
            axis.setTextPen(pg.mkPen(COLORS["text_secondary"]))
            axis.setTickFont(tick_font)
        # Same width on all three so the plot areas line up
        plot.getAxis("left").setWidth(44)
        return plot

    def _wrap_in_card(self, key, plot):
        name, unit, _ = UNITS[key]
        card = QFrame()
        card.setProperty("class", "chartCard")
        card.setMinimumHeight(140)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACE_MD, SPACE_SM, SPACE_MD, SPACE_SM)
        layout.setSpacing(2)
        title = QLabel(f"{name} ({unit})")
        title.setProperty("class", "sectionTitle")
        layout.addWidget(title)
        layout.addWidget(plot, 1)
        return card

    def _add_crosshair(self, plot):
        line = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(COLORS["border_control"], width=1))
        label = pg.TextItem(anchor=(0, 1), color=COLORS["text_primary"], fill=pg.mkBrush(COLORS["bg_raised"]))
        for item in (line, label):
            item.setVisible(False)
            item.setZValue(10)
            plot.addItem(item, ignoreBounds=True)
        return line, label

    def _make_mouse_slot(self, plot):
        def mouse_moved(evt):
            pos = evt[0]
            inside = plot.sceneBoundingRect().contains(pos)
            if not inside or self.sample_count == 0 or self.state_controller.current_state == "DISCONNECTED":
                # Only the plot the mouse just left may hide the crosshair
                if not inside and not any(p.underMouse() for p in self.plots.values()):
                    self._hide_crosshair()
                return
            x = plot.getViewBox().mapSceneToView(pos).x()
            first_valid = self.data_len - self.sample_count
            index = int(np.clip(round(x), first_valid, self.data_len - 1))
            for key in SERIES_KEYS:
                line, label = self.crosshairs[key]
                # Read the value off the curve as drawn, so the label matches the line
                value = self._displayed(key)[index - first_valid]
                _, unit, decimals = UNITS[key]
                line.setPos(index)
                label.setText(f"{value:.{decimals}f} {unit}")
                # Flip the label to the left of the line near the right edge
                view_range = self.plots[key].getViewBox().viewRange()[0]
                label.setAnchor((1, 1) if index > (view_range[0] + view_range[1]) / 2 else (0, 1))
                label.setPos(index, value)
                line.setVisible(True)
                label.setVisible(True)
        return mouse_moved

    def set_smoothing(self, enabled):
        self.smoothing = enabled
        self._hide_crosshair()
        self._redraw()

    def _displayed(self, key):
        """What is drawn for a series: the raw valid samples, or their rolling median."""
        valid = self.data[key][self.data_len - self.sample_count:]
        return rolling_median(valid) if self.smoothing else valid

    def _hide_crosshair(self):
        for line, label in self.crosshairs.values():
            line.setVisible(False)
            label.setVisible(False)

    def _on_click(self, event):
        """Double-click resets zoom and pan."""
        if event.double():
            self.plots["torque"].setXRange(0, self.data_len, padding=0)
            for key in SERIES_KEYS:
                self._update_y_axis(key)

    def _on_state_changed(self, new_state):
        if new_state == "DISCONNECTED":
            self._hide_crosshair()

    # ------------------------------------------------------------------ #
    def export_csv(self):
        """Opens a file dialog to choose save location and exports the valid samples to CSV."""
        if self.sample_count == 0:
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self.ui,
            "Exportar dados como CSV",
            os.path.expanduser("~/dados_sensores.csv"),
            "CSV Files (*.csv);;All Files (*)"
        )
        if not file_path:
            return  # User cancelled

        if not file_path.lower().endswith(".csv"):
            file_path += ".csv"

        start = self.data_len - self.sample_count
        # Time and raw columns only exist with firmware v3
        has_extras = not np.all(np.isnan(self.extra["time_ms"][start:]))
        seconds = self._elapsed_seconds()

        def cell(value, decimals=5):
            return "" if np.isnan(value) else round(float(value), decimals)

        header = ["#"] + [CSV_HEADER[key] for key in SERIES_KEYS]
        if has_extras:
            header = ["#", "Tempo [s]"] + header[1:] + ["Corrente bruta [A]", "Tensão bruta [V]"]
        try:
            with open(file_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(header)
                for n, i in enumerate(range(start, self.data_len), start=1):
                    row = [round(float(self.data[key][i]), 5) for key in SERIES_KEYS]
                    if has_extras:
                        row = [cell(seconds[i], 3)] + row + [
                            cell(self.extra["raw_current"][i]), cell(self.extra["raw_voltage"][i])
                        ]
                    writer.writerow([n] + row)
        except OSError:
            self.state_controller.notify(
                "Não foi possível salvar o arquivo. Verifique a pasta e tente de novo.", error=True
            )
            return
        self.state_controller.notify(f"Dados exportados para {os.path.basename(file_path)}")

    def _elapsed_seconds(self):
        """Firmware timestamps as seconds since the first timestamped sample in the buffer.

        If the board restarts its clock goes back to zero; time then carries on
        from the previous sample instead of jumping backwards.
        """
        seconds = np.full(self.data_len, np.nan)
        offset = previous = None
        for i in range(self.data_len - self.sample_count, self.data_len):
            t = self.extra["time_ms"][i]
            if np.isnan(t):
                continue
            if offset is None:
                offset = -t
            elif t < previous:
                offset += previous - t + REPORT_INTERVAL_MS
            previous = t
            seconds[i] = (t + offset) / 1000.0
        return seconds

    # ------------------------------------------------------------------ #
    def _update_y_axis(self, key):
        """
        Keeps the Y axis at the configured [min, max] unless the live data
        exceeds it — then it expands. Snaps back as soon as data fits again.
        """
        low, high = Y_RANGE[key]
        if self.sample_count:
            valid = self._displayed(key)  # scale to what is drawn
            low, high = min(low, valid.min()), max(high, valid.max())
        # Small headroom (5 %) so the line never touches the top edge
        self.plots[key].setYRange(low, high + (high - low) * 0.05, padding=0)

    def _redraw(self):
        n = self.sample_count
        for key in SERIES_KEYS:
            if n:
                self.curves[key].setData(self.x_data[-n:], self._displayed(key))
            else:
                self.curves[key].setData([], [])
            self._update_y_axis(key)
        self.ui.set_has_samples(n)

    def update_plots(self, torque, current, voltage, time_ms=None, raw_current=None, raw_voltage=None):
        for key, value in zip(SERIES_KEYS, (torque, current, voltage)):
            self.data[key] = np.roll(self.data[key], -1)
            self.data[key][-1] = value
        for key, value in zip(EXTRA_KEYS, (time_ms, raw_current, raw_voltage)):
            self.extra[key] = np.roll(self.extra[key], -1)
            self.extra[key][-1] = np.nan if value is None else value
        self.sample_count = min(self.sample_count + 1, self.data_len)
        self._redraw()

    def reset_plots(self):
        for key in SERIES_KEYS:
            self.data[key].fill(0.0)
        for key in EXTRA_KEYS:
            self.extra[key].fill(np.nan)
        self.sample_count = 0
        self._hide_crosshair()
        self._redraw()
