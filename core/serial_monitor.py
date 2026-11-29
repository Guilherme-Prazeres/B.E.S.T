"""Debug window: firmware parameters on the left, raw serial traffic on the right."""
from datetime import datetime
from html import escape

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from core.theme import COLORS, CONTROL_H, SPACE_LG, SPACE_MD, SPACE_SM, SPACE_XS

MAX_LOG_LINES = 3000
PARAMS_WIDTH = 360

NO_PARAMS_DISCONNECTED = "Conecte a bancada para ver os parâmetros"
NO_PARAMS_WAITING = "Aguardando os parâmetros do firmware…"
NO_PARAMS_OLD_FIRMWARE = "Este firmware não envia parâmetros (requer v3 ou mais novo)"


def _label(text="", css_class=None):
    label = QLabel(text)
    if css_class:
        label.setProperty("class", css_class)
    return label


def _card(title):
    card = QFrame()
    card.setProperty("class", "card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
    layout.setSpacing(SPACE_MD)
    return card, layout, _label(title, "sectionTitle")


class SerialMonitorWindow(QWidget):
    def __init__(self, parent, state_controller):
        # A separate top-level window that still belongs to the main one
        super().__init__(parent, Qt.WindowType.Window)
        self.state_controller = state_controller
        self.setObjectName("central")
        self.setWindowTitle("Monitor serial")
        self.resize(1000, 640)
        self.setMinimumSize(760, 420)

        root = QHBoxLayout(self)
        root.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        root.setSpacing(SPACE_LG)
        root.addWidget(self._build_params_card())
        root.addWidget(self._build_log_card(), 1)

        self._param_rows = {}  # name -> (value label, unit label)

        state_controller.line_received.connect(self.on_line_received)
        state_controller.line_sent.connect(self.on_line_sent)
        state_controller.param_received.connect(self.on_param)
        state_controller.state_changed.connect(self.on_state_changed)

    # ------------------------------------------------------------------ build
    def _build_params_card(self):
        card, layout, title = _card("Parâmetros do firmware")
        card.setFixedWidth(PARAMS_WIDTH)
        layout.addWidget(title)

        self.paramsPlaceholder = _label(NO_PARAMS_DISCONNECTED, "caption")
        self.paramsPlaceholder.setWordWrap(True)
        layout.addWidget(self.paramsPlaceholder)

        content = QWidget()
        content.setObjectName("paramsContent")
        self.paramsGrid = QGridLayout(content)
        self.paramsGrid.setContentsMargins(0, 0, SPACE_SM, 0)
        self.paramsGrid.setHorizontalSpacing(SPACE_SM)
        self.paramsGrid.setVerticalSpacing(0)
        self.paramsGrid.setColumnStretch(0, 1)
        self.paramsGrid.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.paramsScroll = QScrollArea()
        self.paramsScroll.setObjectName("paramsScroll")
        self.paramsScroll.setWidgetResizable(True)
        self.paramsScroll.setFrameShape(QFrame.Shape.NoFrame)
        self.paramsScroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.paramsScroll.setWidget(content)
        self.paramsScroll.hide()
        layout.addWidget(self.paramsScroll, 1)
        layout.addStretch(0)
        return card

    def _build_log_card(self):
        card, layout, title = _card("Monitor serial")

        header = QHBoxLayout()
        header.setSpacing(SPACE_SM)
        header.addWidget(title)
        header.addStretch(1)
        self.telemetryButton = QPushButton("Mostrar telemetria")
        self.telemetryButton.setCheckable(True)
        self.telemetryButton.setChecked(True)
        self.telemetryButton.setFixedHeight(CONTROL_H)
        self.telemetryButton.setToolTip(
            "Desligue para esconder as linhas de medição (20 por segundo) e ver só o resto"
        )
        self.clearLogButton = QPushButton("Limpar")
        self.clearLogButton.setFixedHeight(CONTROL_H)
        header.addWidget(self.telemetryButton)
        header.addWidget(self.clearLogButton)
        layout.addLayout(header)

        self.log = QPlainTextEdit()
        self.log.setObjectName("serialLog")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(MAX_LOG_LINES)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log.setPlaceholderText("Nada recebido ainda")
        self.log.setAccessibleName("Linhas trocadas com a bancada")
        layout.addWidget(self.log, 1)

        legend = QHBoxLayout()
        legend.setSpacing(SPACE_XS)
        legend.addWidget(_label("RX = recebido da bancada · TX = enviado pelo computador", "caption"))
        legend.addStretch(1)
        layout.addLayout(legend)

        self.clearLogButton.clicked.connect(self.log.clear)
        return card

    # -------------------------------------------------------------------- log
    def _append(self, direction, text, color):
        bar = self.log.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4  # only follow if already at the bottom
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        self.log.appendHtml(
            f'<span style="color:{COLORS["text_disabled"]}">{stamp}&nbsp;&nbsp;{direction}&nbsp;&nbsp;</span>'
            f'<span style="color:{color}">{escape(text)}</span>'
        )
        if follow:
            bar.setValue(bar.maximum())

    def on_line_received(self, line):
        fields = line.split(",")
        is_param = fields[0] == "PARAM"
        is_telemetry = not is_param and len(fields) in (4, 7)
        if is_telemetry and not self.telemetryButton.isChecked():
            return
        if is_telemetry:
            color = COLORS["text_secondary"]
        elif is_param:
            color = COLORS["series_voltage"]
        else:
            color = COLORS["text_primary"]  # state changes stand out
        self._append("RX", line, color)

    def on_line_sent(self, line):
        self._append("TX", line, COLORS["series_current"])

    # ----------------------------------------------------------------- params
    def on_param(self, name, value, unit):
        if name in self._param_rows:
            value_label, unit_label = self._param_rows[name]
            value_label.setText(value)
            unit_label.setText(unit)
            return

        row = len(self._param_rows)
        divider = QFrame()
        divider.setProperty("class", "divider")
        name_label = _label(name, "paramName")
        name_label.setToolTip(name)
        value_label = _label(value, "valueSm")
        value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        unit_label = _label(unit, "caption")
        if row > 0:
            self.paramsGrid.addWidget(divider, row * 2, 0, 1, 3)
        self.paramsGrid.addWidget(name_label, row * 2 + 1, 0)
        self.paramsGrid.addWidget(value_label, row * 2 + 1, 1, Qt.AlignmentFlag.AlignRight)
        self.paramsGrid.addWidget(unit_label, row * 2 + 1, 2)
        self.paramsGrid.setRowMinimumHeight(row * 2 + 1, 28)
        self._param_rows[name] = (value_label, unit_label)

        self.paramsPlaceholder.hide()
        self.paramsScroll.show()

    def _clear_params(self, placeholder):
        while self.paramsGrid.count():
            item = self.paramsGrid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._param_rows = {}
        self.paramsScroll.hide()
        self.paramsPlaceholder.setText(placeholder)
        self.paramsPlaceholder.show()

    def on_state_changed(self, state):
        if state == "CONNECTING":
            self._clear_params(NO_PARAMS_WAITING)
        elif state == "DISCONNECTED" and not self._param_rows:
            self.paramsPlaceholder.setText(NO_PARAMS_DISCONNECTED)
        elif state == "INIT_COMPLETE" and not self._param_rows:
            # Initialisation finished and nothing was announced: firmware older than v3
            self.paramsPlaceholder.setText(NO_PARAMS_OLD_FIRMWARE)

    def open(self):
        self.show()
        self.raise_()
        self.activateWindow()
