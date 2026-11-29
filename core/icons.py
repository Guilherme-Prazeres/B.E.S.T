"""Monochrome outline icons rendered from inline SVG, so nothing extra has to be bundled."""
import os
import tempfile

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from core.theme import COLORS

_PATHS = {
    "activity": '<path d="M3 12h4l3 8 4-16 3 8h4"/>',
    "refresh": '<path d="M20 11a8.1 8.1 0 0 0-15.5-2M4 5v4h4"/><path d="M4 13a8.1 8.1 0 0 0 15.5 2M20 19v-4h-4"/>',
    "pause": '<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>',
    "play": '<path d="M7 4v16l13-8z"/>',
    "scale": '<path d="M7 20h10M6 6l6-1 6 1M12 3v17"/><path d="M9 12 6 6l-3 6a3 3 0 0 0 6 0M21 12l-3-6-3 6a3 3 0 0 0 6 0"/>',
    "eraser": '<path d="M19 20H8.5l-4.2-4.3a1 1 0 0 1 0-1.4l10-10a1 1 0 0 1 1.4 0l5 5a1 1 0 0 1 0 1.4L11 20"/><path d="m18 13.3-6.3-6.3"/>',
    "wave": '<path d="M3 12c2.5-7 5.5-7 9 0s6.5 7 9 0"/>',
    "terminal": '<path d="m5 7 5 5-5 5M12 19h7"/>',
    "chevron": '<path d="m6 9 6 6 6-6"/>',
    "download": '<path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2M7 11l5 5 5-5M12 4v12"/>',
}

_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
    'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">{path}</svg>'
)


def _pixmap(name, color, size):
    scale = 3  # oversample so the icon stays sharp at 125-200% scaling
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(_SVG.format(color=color, path=_PATHS[name]).encode()))
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def icon(name, size=16):
    result = QIcon()
    result.addPixmap(_pixmap(name, COLORS["text_primary"], size), QIcon.Mode.Normal)
    result.addPixmap(_pixmap(name, COLORS["text_disabled"], size), QIcon.Mode.Disabled)
    return result


def pixmap(name, color, size):
    return _pixmap(name, color, size)


def chevron_file():
    """QSS can only take an image by path, so the combo box arrow is written to a temp file."""
    path = os.path.join(tempfile.gettempdir(), "best_daq_chevron.png")
    _pixmap("chevron", COLORS["text_secondary"], 14).save(path, "PNG")
    return path.replace("\\", "/")
