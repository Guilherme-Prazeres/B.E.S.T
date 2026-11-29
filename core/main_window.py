"""Main window: builds every widget in code and maps the machine state onto the UI.

Controllers own the actions (serial, servo, test, charts); this module owns layout
and which controls are enabled in each state.
"""
from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PyQt6.QtWidgets import (
    QAbstractButton, QButtonGroup, QComboBox, QFrame, QGraphicsOpacityEffect, QGridLayout,
    QHBoxLayout, QLabel, QMainWindow, QPushButton, QScrollArea, QSlider,
    QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from core import icons
from core.theme import (
    COLORS, CONTROL_H, EMPTY_VALUE, RESULT_KEYS, RESULT_TIPS, SERIES_KEYS, SPACE_LG, SPACE_MD,
    SPACE_SM, SPACE_XL, SPACE_XS, UNITS, format_result, format_value,
)

APP_NAME = "B.E.S.T."
BAUD_RATE = 115200

TEST_STATES = ("DIRECTION_CHECK", "STARTING", "PULLING", "COOLDOWN")

REASON_DISCONNECTED = "Conecte a bancada primeiro"
REASON_TESTING = "Indisponível durante o ensaio"
REASON_BUSY = "Aguarde a bancada ficar pronta"

# state -> pill text, tone, connect label, manual, start, pause, pause label, tare, reason when disabled
_ROW_TEST = ("Ensaio em andamento", "success", "Desconectar", False, False, False, "Pausar", False, REASON_TESTING)
_ROW_INIT = ("Inicializando…", "warning", "Cancelar", False, False, False, "Pausar", False, REASON_BUSY)
_ROW_READY = ("Pronto", "success", "Desconectar", True, True, True, "Pausar", True, "")
STATE_UI = {
    "DISCONNECTED": ("Desconectado", "neutral", "Conectar", False, False, False, "Pausar", False, REASON_DISCONNECTED),
    "CONNECTING": ("Conectando…", "warning", "Cancelar", False, False, False, "Pausar", False, REASON_BUSY),
    "ACK_CONNECT": _ROW_INIT,
    "INIT_BEGIN": _ROW_INIT,
    "INIT_COMPLETE": _ROW_READY,
    "RUNNING": _ROW_READY,
    "IDLE": ("Pausado", "neutral", "Desconectar", True, True, True, "Retomar", False, "Retome a medição para tarar"),
    "TARE": ("Tarando…", "warning", "Desconectar", False, False, False, "Pausar", False, REASON_BUSY),
    "ERROR": ("Erro na bancada", "danger", "Desconectar", False, False, False, "Pausar", False, "Bancada em erro"),
}
for _state in TEST_STATES:
    STATE_UI[_state] = _ROW_TEST


def _label(text="", css_class=None):
    label = QLabel(text)
    if css_class:
        label.setProperty("class", css_class)
    return label


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class StatusPill(QFrame):
    """Dot + text. The only place the machine state is shown."""

    def __init__(self):
        super().__init__()
        self.setObjectName("statusPill")
        self.setFixedHeight(28)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(SPACE_SM)

        self.dot = QLabel()
        self.dot.setObjectName("statusDot")
        self.dot.setFixedSize(8, 8)
        self.text = QLabel()
        self.text.setObjectName("statusText")
        layout.addWidget(self.dot)
        layout.addWidget(self.text)

        self._opacity = QGraphicsOpacityEffect(self.dot)
        self.dot.setGraphicsEffect(self._opacity)
        self._pulse = QPropertyAnimation(self._opacity, b"opacity", self)
        self._pulse.setDuration(1000)
        self._pulse.setKeyValueAt(0.0, 1.0)
        self._pulse.setKeyValueAt(0.5, 0.4)
        self._pulse.setKeyValueAt(1.0, 1.0)
        self._pulse.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._pulse.setLoopCount(-1)

    def set_status(self, text, tone):
        self.text.setText(text)
        self.setAccessibleName(f"Estado da bancada: {text}")
        self.setProperty("tone", tone)
        for widget in (self, self.dot, self.text):
            _repolish(widget)
        if tone == "warning":
            self._pulse.start()
        else:
            self._pulse.stop()
            self._opacity.setOpacity(1.0)


class PhaseProgress(QWidget):
    """Four segments: Verificação, Estabilização, Tração, Resfriamento."""

    SEGMENTS = 4

    def __init__(self):
        super().__init__()
        self.setFixedHeight(4)
        self._active = -1
        self._done = False

    def set_active(self, index):
        self._active, self._done = index, False
        self.update()

    def set_done(self):
        self._done = True
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        gap = 4
        width = (self.width() - gap * (self.SEGMENTS - 1)) / self.SEGMENTS
        for i in range(self.SEGMENTS):
            if self._done or i < self._active:
                color = COLORS["primary"]
            elif i == self._active:
                color = COLORS["series_torque"]
            else:
                color = COLORS["border"]
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(int(i * (width + gap)), 0, int(width), self.height(), 2, 2)
        painter.end()


class MainWindow(QMainWindow):
    def __init__(self, version):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} — Servo Test Bench")
        self.resize(1440, 860)
        self.setMinimumSize(1280, 720)

        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_top_bar())

        body = QHBoxLayout()
        body.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        body.setSpacing(SPACE_LG)
        body.addWidget(self._build_sidebar())
        body.addLayout(self._build_main(), 1)
        root.addLayout(body, 1)

        self._build_status_bar(version)
        self._build_shortcuts()
        self._set_tab_order()

        self._state = "DISCONNECTED"
        self._stop_pending = False
        self.apply_state("DISCONNECTED")

    # ------------------------------------------------------------------ build
    def _build_top_bar(self):
        bar = QFrame()
        bar.setObjectName("topBar")
        bar.setFixedHeight(56)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(SPACE_XL, 0, SPACE_XL, 0)
        layout.setSpacing(SPACE_SM)

        logo = QLabel()
        logo.setPixmap(icons.pixmap("activity", COLORS["series_torque"], 24))
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        layout.addWidget(logo)
        layout.addWidget(title)
        layout.addStretch(1)

        self.portCombo = QComboBox()
        self.portCombo.setFixedSize(240, CONTROL_H)
        self.portCombo.setAccessibleName("Porta serial")
        self.refreshPortsButton = QToolButton()
        self.refreshPortsButton.setIcon(icons.icon("refresh"))
        self.refreshPortsButton.setIconSize(QSize(16, 16))
        self.refreshPortsButton.setFixedSize(CONTROL_H, CONTROL_H)
        self.refreshPortsButton.setToolTip("Atualizar portas (F5)")
        self.refreshPortsButton.setAccessibleName("Atualizar portas")
        self.connectButton = QPushButton("Conectar")
        self.connectButton.setFixedHeight(CONTROL_H)
        self.connectButton.setMinimumWidth(120)
        self.statusPill = StatusPill()

        layout.addWidget(self.portCombo)
        layout.addWidget(self.refreshPortsButton)
        layout.addWidget(self.connectButton)
        layout.addSpacing(SPACE_SM)
        layout.addWidget(self.statusPill)

        # Debug: opens the serial monitor window
        self.monitorButton = QToolButton()
        self.monitorButton.setIcon(icons.icon("terminal"))
        self.monitorButton.setIconSize(QSize(16, 16))
        self.monitorButton.setFixedSize(CONTROL_H, CONTROL_H)
        self.monitorButton.setToolTip("Monitor serial e parâmetros do firmware (Ctrl+M)")
        self.monitorButton.setAccessibleName("Abrir monitor serial")
        layout.addWidget(self.monitorButton)
        return bar

    def _card(self, title):
        card = QFrame()
        card.setProperty("class", "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACE_LG, SPACE_LG, SPACE_LG, SPACE_LG)
        layout.setSpacing(SPACE_MD)
        layout.addWidget(_label(title, "sectionTitle"))
        return card, layout

    def _build_sidebar(self):
        content = QWidget()
        content.setObjectName("sidebarContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_MD)
        layout.addWidget(self._build_manual_card())
        layout.addWidget(self._build_test_card(), 1)

        self.sidebar = QScrollArea()
        self.sidebar.setWidgetResizable(True)
        self.sidebar.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar.setWidget(content)
        self.sidebar.setFixedWidth(320)
        return self.sidebar

    def _build_manual_card(self):
        self.manualCard, layout = self._card("Controle manual")

        row = QHBoxLayout()
        self.servoValueLabel = _label("0 %", "valueMd")
        self.servoPulseLabel = _label("", "caption")
        row.addWidget(self.servoValueLabel)
        row.addStretch(1)
        row.addWidget(self.servoPulseLabel, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(row)

        self.servoSlider = QSlider(Qt.Orientation.Horizontal)
        self.servoSlider.setRange(0, 100)
        self.servoSlider.setSingleStep(1)
        self.servoSlider.setPageStep(10)
        self.servoSlider.setAccessibleName("Posição do servo, em porcento")
        layout.addWidget(self.servoSlider)

        presets = QHBoxLayout()
        presets.setSpacing(SPACE_SM)
        self.presetGroup = QButtonGroup(self)
        self.presetGroup.setExclusive(False)
        self.presetButtons = {}
        for value in (0, 50, 100):
            button = QPushButton(f"{value}%")
            button.setObjectName(f"preset{value}Button")
            button.setCheckable(True)
            button.setFixedHeight(CONTROL_H)
            self.presetGroup.addButton(button, value)
            self.presetButtons[value] = button
            presets.addWidget(button)
        layout.addLayout(presets)
        return self.manualCard

    def _build_test_card(self):
        self.testCard, layout = self._card("Ensaio automático")

        self.testCombo = QComboBox()
        self.testCombo.setFixedHeight(CONTROL_H)
        self.testCombo.setAccessibleName("Tipo de ensaio")
        layout.addWidget(self.testCombo)

        self.startTestButton = QPushButton("Iniciar ensaio")
        self.startTestButton.setObjectName("startTestButton")
        self.startTestButton.setProperty("variant", "primary")
        layout.addWidget(self.startTestButton)

        self.phaseBox = QWidget()
        phase_layout = QVBoxLayout(self.phaseBox)
        phase_layout.setContentsMargins(0, SPACE_XS, 0, 0)
        phase_layout.setSpacing(6)
        self.phaseProgress = PhaseProgress()
        caption_row = QHBoxLayout()
        self.phaseCaption = QLabel()
        self.phaseCaption.setObjectName("phaseCaption")
        self.phaseTimeLabel = _label("", "caption")
        caption_row.addWidget(self.phaseCaption)
        caption_row.addStretch(1)
        caption_row.addWidget(self.phaseTimeLabel)
        phase_layout.addWidget(self.phaseProgress)
        phase_layout.addLayout(caption_row)
        self.phaseBox.hide()
        layout.addWidget(self.phaseBox)

        self.resultsList = QFrame()
        grid = QGridLayout(self.resultsList)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE_XS)
        grid.setVerticalSpacing(0)
        grid.setColumnStretch(0, 1)
        self.resultLabels = {}
        for i, key in enumerate(RESULT_KEYS):
            name, unit, _ = UNITS[key]
            divider = QFrame()
            divider.setProperty("class", "divider")
            grid.addWidget(divider, i * 2, 0, 1, 3)
            value = _label(EMPTY_VALUE, "valueSm")
            name_label = _label(name, "fieldLabel")
            unit_label = _label(unit, "caption")
            for widget in (name_label, value, unit_label):
                widget.setToolTip(RESULT_TIPS[key])
            grid.addWidget(name_label, i * 2 + 1, 0)
            grid.addWidget(value, i * 2 + 1, 1, Qt.AlignmentFlag.AlignRight)
            grid.addWidget(unit_label, i * 2 + 1, 2)
            grid.setRowMinimumHeight(i * 2 + 1, 32)
            self.resultLabels[key] = value
        layout.addWidget(self.resultsList)

        # How the numbers above were obtained (pulls used, Kt method, outliers removed)
        self.resultsNote = QLabel()
        self.resultsNote.setObjectName("resultsNote")
        self.resultsNote.setWordWrap(True)
        self.resultsNote.hide()
        layout.addWidget(self.resultsNote)
        layout.addStretch(1)
        return self.testCard

    def _build_main(self):
        layout = QVBoxLayout()
        layout.setSpacing(SPACE_MD)

        cards = QHBoxLayout()
        cards.setSpacing(SPACE_MD)
        self.readingCards = {}
        self.readingLabels = {}
        for key in SERIES_KEYS:
            name, unit, _ = UNITS[key]
            card = QFrame()
            card.setProperty("class", "readingCard")
            card.setFixedHeight(88)
            box = QVBoxLayout(card)
            box.setContentsMargins(SPACE_LG, SPACE_MD, SPACE_LG, SPACE_MD)
            box.setSpacing(2)
            head = QHBoxLayout()
            head.setSpacing(6)
            marker = QFrame()
            marker.setFixedSize(10, 2)
            marker.setStyleSheet(f"background: {COLORS['series_' + key]}; border: none;")
            head.addWidget(marker)
            head.addWidget(_label(name, "sectionTitle"))
            head.addStretch(1)
            value_row = QHBoxLayout()
            value_row.setSpacing(6)
            value = _label(EMPTY_VALUE, "valueLg")
            value_row.addWidget(value)
            unit_label = _label(unit, "caption")
            unit_label.setContentsMargins(0, 0, 0, 6)  # sit on the value's baseline
            value_row.addWidget(unit_label, 0, Qt.AlignmentFlag.AlignBottom)
            value_row.addStretch(1)
            box.addLayout(head)
            box.addLayout(value_row)
            cards.addWidget(card, 1)
            self.readingCards[key] = card
            self.readingLabels[key] = value
        layout.addLayout(cards)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(SPACE_SM)
        self.pauseButton = self._tool_button("Pausar", "pause", "Pausar a medição (Espaço)")
        self.tareButton = self._tool_button("Tarar", "scale", "Zerar a célula de carga (Ctrl+T)")
        self.clearButton = self._tool_button("Limpar", "eraser", "Limpar os gráficos")
        self.exportButton = self._tool_button("Exportar CSV", "download", "Exportar os dados (Ctrl+E)")
        toolbar.addWidget(self.pauseButton)
        toolbar.addWidget(self.tareButton)
        # "Suavizar" (display-only smoothing) is disabled for now. To bring it back,
        # uncomment these lines, the one in _set_tab_order and the one in GraphController.
        # self.smoothButton = self._tool_button(
        #     "Suavizar", "wave",
        #     "Suaviza apenas o desenho dos gráficos. Os dados, os resultados e o CSV continuam brutos.",
        # )
        # self.smoothButton.setCheckable(True)
        toolbar.addWidget(self.clearButton)
        # toolbar.addWidget(self.smoothButton)
        toolbar.addStretch(1)
        toolbar.addWidget(self.exportButton)
        layout.addLayout(toolbar)

        # Page 0: empty state. Page 1: the charts (filled in by GraphController).
        self.chartStack = QStackedWidget()
        placeholder = QFrame()
        placeholder.setProperty("class", "chartCard")
        placeholder_layout = QVBoxLayout(placeholder)
        placeholder_layout.addWidget(
            _label("Conecte a bancada para ver os dados", "placeholder"), 0, Qt.AlignmentFlag.AlignCenter
        )
        charts = QWidget()
        self.chartsLayout = QVBoxLayout(charts)
        self.chartsLayout.setContentsMargins(0, 0, 0, 0)
        self.chartsLayout.setSpacing(SPACE_MD)
        self.chartStack.addWidget(placeholder)
        self.chartStack.addWidget(charts)
        layout.addWidget(self.chartStack, 1)
        return layout

    def _tool_button(self, text, icon_name, tooltip):
        button = QPushButton(text)
        button.setIcon(icons.icon(icon_name))
        button.setIconSize(QSize(16, 16))
        button.setFixedHeight(CONTROL_H)
        button.setProperty("baseTip", tooltip)
        button.setToolTip(tooltip)
        return button

    def _build_status_bar(self, version):
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        self.messageLabel = QLabel()
        self.portInfoLabel = QLabel()
        self.samplesLabel = QLabel("0 amostras")
        bar.addWidget(self.messageLabel, 1)
        bar.addPermanentWidget(self.portInfoLabel)
        bar.addPermanentWidget(self.samplesLabel)
        self.lostLabel = QLabel()
        self.lostLabel.setProperty("error", True)
        self.lostLabel.setToolTip("Linhas de telemetria que a bancada enviou e não chegaram ao computador")
        self.lostLabel.hide()
        bar.addPermanentWidget(self.lostLabel)
        bar.addPermanentWidget(QLabel(f"v{version}"))
        self._message_timer = QTimer(self)
        self._message_timer.setSingleShot(True)
        self._message_timer.timeout.connect(self.messageLabel.clear)

    def _build_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+E"), self, activated=self.exportButton.click)
        QShortcut(QKeySequence("Ctrl+T"), self, activated=self.tareButton.click)
        QShortcut(QKeySequence("F5"), self, activated=self.refreshPortsButton.click)
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self.monitorButton.click)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, activated=self._on_space)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self._on_escape)

    def _on_space(self):
        """Space pauses/resumes, unless a button or combo has focus (then it acts on that)."""
        focused = self.focusWidget()
        if isinstance(focused, QAbstractButton):
            focused.click()
        elif isinstance(focused, QComboBox):
            focused.showPopup()
        else:
            self.pauseButton.click()

    def _on_escape(self):
        """Esc stops a running test; it never starts one."""
        if self._state in TEST_STATES:
            self.startTestButton.click()

    def _set_tab_order(self):
        order = [
            self.portCombo, self.refreshPortsButton, self.connectButton, self.servoSlider,
            self.presetButtons[0], self.presetButtons[50], self.presetButtons[100],
            self.testCombo, self.startTestButton,
            self.pauseButton, self.tareButton, self.clearButton,
            # self.smoothButton,
            self.exportButton, self.monitorButton,
        ]
        for first, second in zip(order, order[1:]):
            QWidget.setTabOrder(first, second)

    # ------------------------------------------------------------------ state
    def apply_state(self, state):
        """The one place that maps a machine state onto enabled/disabled controls."""
        # Unknown firmware states: show the raw string and behave like IDLE.
        row = STATE_UI.get(state)
        if row is None:
            row = (state, "neutral") + STATE_UI["IDLE"][2:]
        text, tone, connect_label, manual, start, pause, pause_label, tare, reason = row
        disconnected = state == "DISCONNECTED"
        testing = state in TEST_STATES
        self._state = state
        if not testing:
            self._stop_pending = False

        self.statusPill.set_status(text, tone)

        self.connectButton.setText(connect_label)
        self.connectButton.setProperty("variant", "primary" if disconnected else "")
        _repolish(self.connectButton)
        self.portCombo.setEnabled(disconnected and self.portCombo.property("hasPorts") is True)
        self.refreshPortsButton.setEnabled(disconnected)

        for widget in (self.servoSlider, *self.presetButtons.values()):
            widget.setEnabled(manual)
            widget.setToolTip("" if manual else reason)

        self.testCombo.setEnabled(start)
        # During a test the same button stops it
        if testing:
            self.startTestButton.setEnabled(not self._stop_pending)
            self.startTestButton.setText("Parando…" if self._stop_pending else "Parar ensaio")
            self.startTestButton.setToolTip("Parar o ensaio e soltar a carga (Esc)")
        else:
            self.startTestButton.setEnabled(start)
            self.startTestButton.setText("Iniciar ensaio")
            self.startTestButton.setToolTip("" if start else reason)
        variant = "danger" if testing else "primary"
        if self.startTestButton.property("variant") != variant:
            self.startTestButton.setProperty("variant", variant)
            _repolish(self.startTestButton)

        self.pauseButton.setEnabled(pause)
        self.pauseButton.setText(pause_label)
        self.pauseButton.setIcon(icons.icon("play" if pause_label == "Retomar" else "pause"))
        self.pauseButton.setToolTip(self.pauseButton.property("baseTip") if pause else reason)
        self.tareButton.setEnabled(tare)
        self.tareButton.setToolTip(self.tareButton.property("baseTip") if tare else reason)

        if not disconnected:
            self.chartStack.setCurrentIndex(1)
        else:
            self.portInfoLabel.clear()

    def set_stop_pending(self):
        """Stop was sent; lock the button until the firmware leaves the test."""
        self._stop_pending = True
        self.apply_state(self._state)

    def set_lost_samples(self, count):
        """Telemetry lines that never arrived, counted from the firmware timestamps."""
        self.lostLabel.setText("" if count == 0 else f"{count:,} perdidas".replace(",", " "))
        self.lostLabel.setVisible(count > 0)

    def set_has_samples(self, count):
        self.samplesLabel.setText(f"{count:,} amostras".replace(",", " "))
        has_samples = count > 0
        self.exportButton.setEnabled(has_samples)
        self.clearButton.setEnabled(has_samples)
        self.exportButton.setToolTip(
            self.exportButton.property("baseTip") if has_samples else "Ainda não há dados para exportar"
        )

    def set_port_info(self, port):
        self.portInfoLabel.setText(f"{port} · {BAUD_RATE} baud")

    def show_message(self, text, error=False):
        """Transient status bar message. Errors stay until the next message."""
        self.messageLabel.setProperty("error", error)
        _repolish(self.messageLabel)
        self.messageLabel.setText(text)
        self._message_timer.stop()
        if not error:
            self._message_timer.start(5000)

    def flag_port_error(self):
        self.portCombo.setProperty("error", True)
        _repolish(self.portCombo)
        QTimer.singleShot(2000, self._clear_port_error)

    def _clear_port_error(self):
        self.portCombo.setProperty("error", False)
        _repolish(self.portCombo)

    # ----------------------------------------------------------------- values
    def set_readings(self, values):
        """values: dict key -> float, or None to show the empty state."""
        for key in SERIES_KEYS:
            value = None if values is None else values[key]
            text = format_value(key, value)
            self.readingLabels[key].setText(text)
            name, unit, _ = UNITS[key]
            self.readingCards[key].setAccessibleName(f"{name}: {text} {unit}")

    def set_results(self, values, note=""):
        """values: dict key -> (mean, std) or None (None shows an em dash)."""
        for key in RESULT_KEYS:
            self.resultLabels[key].setText(format_result(key, values.get(key) if values else None))
        self.resultsNote.setText(note)
        self.resultsNote.setVisible(bool(note))

    # ----------------------------------------------------------------- resize
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sidebar.setFixedWidth(360 if self.width() >= 1600 else 320)
        compact = self.height() < 800
        for key in SERIES_KEYS:
            card, label = self.readingCards[key], self.readingLabels[key]
            if label.property("compact") != compact:
                card.setFixedHeight(72 if compact else 88)
                label.setProperty("compact", compact)
                _repolish(label)
