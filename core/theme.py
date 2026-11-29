"""Design tokens and the single app-level stylesheet (see docs/ui-handoff-spec.md)."""
from PyQt6.QtGui import QFontDatabase

COLORS = {
    "bg_app": "#07090D",
    "bg_bar": "#0B0E13",
    "bg_surface": "#0E1218",
    "bg_raised": "#151B24",
    "bg_raised_hover": "#1B2330",
    "border": "#222B38",
    "border_control": "#56657A",
    "grid": "#1A212C",
    "text_primary": "#E6EAF2",
    "text_secondary": "#9AA6B8",
    "text_disabled": "#6B7A90",
    "primary": "#1F6FEB",
    "primary_hover": "#1A5FD0",
    "primary_pressed": "#154FB0",
    "primary_subtle": "#102A52",
    "primary_text": "#8DBBFF",
    "series_torque": "#4C9AFF",
    "series_current": "#22D3EE",
    "series_voltage": "#A5B4FC",
    "success": "#6FDBA0",
    "success_bg": "#0F2A1D",
    "warning": "#F5C56B",
    "warning_bg": "#2E2208",
    "danger": "#FF8F8C",
    "danger_bg": "#34110F",
}

SPACE_XS, SPACE_SM, SPACE_MD, SPACE_LG, SPACE_XL = 4, 8, 12, 16, 24
CONTROL_H = 36
CONTROL_LG_H = 44

UI_FONT = "Segoe UI"

# Single source of truth for labels, units and decimals.
UNITS = {
    "torque": ("Torque", "kgf·cm", 2),
    "current": ("Corrente", "A", 2),
    "voltage": ("Tensão", "V", 2),
    "max_torque": ("Torque", "kgf·cm", 2),
    "max_current": ("Corrente", "A", 2),
    "test_voltage": ("Tensão", "V", 2),
    "resistance": ("Resistência (est.)", "Ω", 2),
    "kt": ("Kt", "kgf·cm/A", 2),
    "kv": ("Kv (est.)", "RPM/V", 0),
    "power": ("Potência", "W", 2),
}
RESULT_KEYS = ["max_torque", "max_current", "test_voltage", "resistance", "kt", "kv", "power"]
SERIES_KEYS = ["torque", "current", "voltage"]

# Shown when hovering a result row: how the number is obtained and how far to trust it.
RESULT_TIPS = {
    "max_torque": "Média do trecho estável de cada tração (sem os primeiros 0,5 s). "
                  "O valor após ± é o desvio padrão entre as trações.",
    "max_current": "Média do trecho estável de cada tração, nas mesmas amostras do torque.",
    "test_voltage": "Tensão média sob carga, nas mesmas amostras do torque e da corrente.",
    "resistance": "Estimativa grosseira: tensão ÷ corrente no travamento. "
                  "Inclui a fiação e a eletrônica do servo, não só o motor.",
    "kt": "Inclinação da reta torque × corrente, ajustada com os pontos em carga e em repouso. "
          "Não é afetada por erro de zero dos sensores.",
    "kv": "Estimativa grosseira: calculado a partir de Kt como se o servo fosse um motor ideal. "
          "A redução e a eletrônica do servo não entram na conta.",
    "power": "Potência elétrica: tensão × corrente no trecho estável de cada tração.",
}

EMPTY_VALUE = "—"


def format_value(key, value):
    """Formats a number for display; None becomes an em dash."""
    if value is None:
        return EMPTY_VALUE
    return f"{value:.{UNITS[key][2]}f}"


def format_result(key, result):
    """Formats (mean, std) as "4.82 ± 0.05"; the ± part is left out when std is None."""
    if result is None:
        return EMPTY_VALUE
    mean, std = result
    text = format_value(key, mean)
    return text if std is None else f"{text} ± {format_value(key, std)}"


def mono_font_family():
    """First available fixed-width family, so digits do not jitter."""
    available = set(QFontDatabase.families())
    for family in ("Cascadia Mono", "Consolas", "Courier New"):
        if family in available:
            return family
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()


def build_qss(arrow_path):
    c = dict(COLORS)
    c["arrow"] = arrow_path
    c["mono"] = mono_font_family()
    c["ui"] = UI_FONT
    return """
* {{ font-family: "{ui}"; font-size: 13px; color: {text_primary}; }}
QMainWindow, QWidget#central, QWidget#central:window, QScrollArea, QWidget#sidebarContent {{ background: {bg_app}; }}
QScrollArea {{ border: none; }}
QToolTip {{ background: {bg_raised}; color: {text_primary}; border: 1px solid {border_control}; padding: 4px 6px; }}

QFrame#topBar {{ background: {bg_bar}; border: none; border-bottom: 1px solid {border}; }}
QLabel#appTitle {{ font-size: 15px; font-weight: 600; }}

QFrame[class="card"], QFrame[class="readingCard"], QFrame[class="chartCard"] {{
    background: {bg_surface}; border: 1px solid {border}; border-radius: 10px;
}}
QLabel {{ background: transparent; border: none; }}
QLabel[class="sectionTitle"] {{ font-size: 12px; font-weight: 600; color: {text_secondary}; }}
QLabel[class="caption"] {{ font-size: 11px; color: {text_secondary}; }}
QLabel[class="fieldLabel"] {{ color: {text_secondary}; }}
QLabel[class="valueLg"] {{ font-family: "{mono}"; font-size: 28px; font-weight: 600; }}
QLabel[class="valueLg"][compact="true"] {{ font-size: 24px; }}
QLabel[class="valueMd"] {{ font-family: "{mono}"; font-size: 22px; font-weight: 600; }}
QLabel[class="valueSm"] {{ font-family: "{mono}"; font-size: 14px; font-weight: 500; }}
QLabel[class="placeholder"] {{ color: {text_secondary}; font-size: 14px; }}
QLabel[class="paramName"] {{ font-family: "{mono}"; font-size: 12px; color: {text_secondary}; }}
QScrollArea#paramsScroll, QWidget#paramsContent {{ background: {bg_surface}; }}
QPlainTextEdit#serialLog {{
    background: {bg_app}; border: 1px solid {border}; border-radius: 6px; padding: 6px;
    font-family: "{mono}"; font-size: 12px; color: {text_primary};
    selection-background-color: {primary_subtle}; selection-color: {text_primary};
}}
QPlainTextEdit#serialLog:focus {{ border: 1px solid {border_control}; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {border}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QLabel#resultsNote {{ font-size: 11px; color: {text_secondary}; }}
QLabel#phaseCaption {{ font-size: 11px; color: {primary_text}; }}
QFrame[class="divider"] {{ background: {grid}; border: none; max-height: 1px; min-height: 1px; }}

QPushButton, QToolButton {{
    background: {bg_raised}; border: 1px solid {border_control}; border-radius: 6px;
    padding: 0 12px; min-height: 34px;
}}
QToolButton {{ padding: 0; }}
QPushButton:hover, QToolButton:hover {{ background: {bg_raised_hover}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {border}; }}
QPushButton:disabled, QToolButton:disabled {{ border-color: {border}; color: {text_disabled}; }}
QPushButton:checked {{ background: {primary_subtle}; border-color: {primary}; color: {primary_text}; }}
QPushButton:checked:disabled {{ background: {bg_raised}; border-color: {border_control}; color: {text_disabled}; }}
QPushButton:focus, QToolButton:focus, QComboBox:focus {{ border: 2px solid {primary}; }}

QPushButton[variant="primary"] {{ background: {primary}; border: 1px solid {primary}; color: #FFFFFF; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {primary_hover}; border-color: {primary_hover}; }}
QPushButton[variant="primary"]:pressed {{ background: {primary_pressed}; border-color: {primary_pressed}; }}
QPushButton[variant="primary"]:focus {{ border: 2px solid {text_primary}; }}
QPushButton[variant="primary"]:disabled {{ background: {bg_raised}; border-color: {border}; color: {text_disabled}; }}
QPushButton[variant="danger"] {{ background: {danger_bg}; border: 1px solid {danger}; color: {danger}; font-weight: 600; }}
QPushButton[variant="danger"]:hover {{ background: #47201D; }}
QPushButton[variant="danger"]:pressed {{ background: #5A2A26; }}
QPushButton[variant="danger"]:focus {{ border: 2px solid {danger}; }}
QPushButton[variant="danger"]:disabled {{ background: {bg_raised}; border-color: {border}; color: {text_disabled}; }}
QPushButton#startTestButton {{ min-height: 42px; }}

QComboBox {{
    background: {bg_raised}; border: 1px solid {border_control}; border-radius: 6px;
    padding: 0 10px; min-height: 34px;
}}
QComboBox:hover {{ background: {bg_raised_hover}; }}
QComboBox:disabled {{ border-color: {border}; color: {text_disabled}; }}
QComboBox[error="true"] {{ border: 1px solid {danger}; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url("{arrow}"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{
    background: {bg_raised}; border: 1px solid {border_control}; outline: none;
    selection-background-color: {primary_subtle}; selection-color: {text_primary};
}}
QComboBox QAbstractItemView::item {{ min-height: 30px; padding-left: 8px; }}
QComboBox QAbstractItemView::item:disabled {{ color: {text_disabled}; }}

QSlider::groove:horizontal {{ height: 4px; background: {border}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {primary}; border-radius: 2px; }}
QSlider::sub-page:horizontal:disabled {{ background: {border_control}; }}
QSlider::handle:horizontal {{
    width: 12px; height: 12px; margin: -6px 0; border-radius: 8px;
    background: {text_primary}; border: 2px solid {primary};
}}
QSlider::handle:horizontal:disabled {{ background: {text_disabled}; border-color: {border_control}; }}
QSlider::handle:horizontal:focus {{ border-color: {primary_text}; }}
QSlider {{ min-height: 24px; }}

QFrame#statusPill {{ border-radius: 14px; background: {bg_raised}; border: none; }}
QFrame#statusPill QLabel#statusText {{ font-size: 12px; color: {text_secondary}; }}
QFrame#statusPill QLabel#statusDot {{ border-radius: 4px; background: {text_secondary}; }}
QFrame#statusPill[tone="success"] {{ background: {success_bg}; }}
QFrame#statusPill[tone="success"] QLabel#statusText {{ color: {success}; }}
QFrame#statusPill[tone="success"] QLabel#statusDot {{ background: {success}; }}
QFrame#statusPill[tone="warning"] {{ background: {warning_bg}; }}
QFrame#statusPill[tone="warning"] QLabel#statusText {{ color: {warning}; }}
QFrame#statusPill[tone="warning"] QLabel#statusDot {{ background: {warning}; }}
QFrame#statusPill[tone="danger"] {{ background: {danger_bg}; }}
QFrame#statusPill[tone="danger"] QLabel#statusText {{ color: {danger}; }}
QFrame#statusPill[tone="danger"] QLabel#statusDot {{ background: {danger}; }}

QStatusBar {{ background: {bg_bar}; border-top: 1px solid {border}; min-height: 27px; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ font-size: 11px; color: {text_secondary}; padding: 0 8px; }}
QStatusBar QLabel[error="true"] {{ color: {danger}; }}

QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
""".format(**c)
