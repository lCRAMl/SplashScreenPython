"""Mehrzeiliger Text mit Kontur, einmal als QPainterPath vorberechnet.

Der Block hat ein eigenes Koordinatensystem: Der Ursprung (0, 0) ist der
Ankerpunkt, den ``alignment`` festlegt (z. B. oben mittig). Der Aufrufer setzt
die Painter-Transformation dorthin, wo der Anker im Bild liegen soll. Dadurch
kann der Text frei verschoben und skaliert werden, ohne neu gelayoutet zu werden.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen

from .config import SplashConfig


@dataclass(frozen=True)
class TextLine:
    text: str
    font: QFont
    color: QColor
    is_link: bool = False


def build_text_lines(
    config: SplashConfig,
    program_name: str,
    *,
    version: str | None = None,
    lines: Sequence[str] = (),
    link_text: str | None = None,
    message: str = "",
) -> list[TextLine]:
    """Zeilen in Splash-Reihenfolge: Name, Version, Zusatzzeilen, Link, Statuszeile."""
    base = QFont(config.font_family) if config.font_family else QFont(QGuiApplication.font())
    base.setPointSizeF(config.font_size_pt)
    base.setBold(config.bold)
    title = QFont(base)
    title.setPointSizeF(config.font_size_pt * config.title_scale)
    small = QFont(base)
    small.setPointSizeF(config.font_size_pt * config.message_scale)
    small.setBold(False)
    color = QColor(config.text_color)

    result = [TextLine(program_name, title, color)]
    if version:
        result.append(TextLine(config.version_format.format(version=version), base, color))
    result += [TextLine(text, base, color) for text in lines]
    if link_text:
        result.append(TextLine(link_text, base, QColor(config.link_color), is_link=True))
    if message:
        result.append(TextLine(message, small, color))
    return result


@dataclass(frozen=True)
class _LaidOutLine:
    line: TextLine
    path: QPainterPath
    rect: QRectF                # Zeilenbox (Breite = Textbreite, Höhe = Schrifthöhe)
    hover_path: QPainterPath    # Link: Text + Unterstreichung; sonst identisch mit path


class OutlinedTextBlock:
    _LINK_PADDING = 4.0  # zusätzliche Klickfläche um den Link-Text (px)

    @classmethod
    def from_config(cls, config: SplashConfig) -> OutlinedTextBlock:
        return cls(config.text_alignment, QColor(config.outline_color), config.outline_px)

    def __init__(self, alignment: Qt.AlignmentFlag, outline_color: QColor, outline_px: float) -> None:
        self._alignment = alignment
        self._outline_pen = QPen(outline_color, outline_px * 2)
        self._outline_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self._draw_outline = outline_px > 0
        self._lines: list[_LaidOutLine] = []

    def set_lines(self, lines: Sequence[TextLine]) -> None:
        metrics = [QFontMetricsF(line.font) for line in lines]
        total_height = sum(fm.lineSpacing() for fm in metrics)

        if self._alignment & Qt.AlignmentFlag.AlignVCenter:
            y = -total_height / 2
        elif self._alignment & Qt.AlignmentFlag.AlignBottom:
            y = -total_height
        else:
            y = 0.0

        laid_out = []
        for line, fm in zip(lines, metrics):
            width = fm.horizontalAdvance(line.text)
            if self._alignment & Qt.AlignmentFlag.AlignHCenter:
                x = -width / 2
            elif self._alignment & Qt.AlignmentFlag.AlignRight:
                x = -width
            else:
                x = 0.0
            baseline = y + fm.ascent()

            path = QPainterPath()
            path.addText(x, baseline, line.font, line.text)
            hover_path = path
            if line.is_link:
                underline = QPainterPath()
                underline.addRect(QRectF(x, baseline + fm.underlinePos(), width, max(1.0, fm.lineWidth())))
                hover_path = path.united(underline)

            laid_out.append(_LaidOutLine(line, path, QRectF(x, y, width, fm.height()), hover_path))
            y += fm.lineSpacing()
        self._lines = laid_out

    def bounding_rect(self) -> QRectF:
        rect = QRectF()
        for item in self._lines:
            rect = rect.united(item.rect)
        return rect

    def link_rect(self) -> QRectF | None:
        """Klickfläche des Links in Block-Koordinaten, oder None ohne Link."""
        for item in self._lines:
            if item.line.is_link:
                pad = self._LINK_PADDING
                return item.rect.adjusted(-pad, -pad / 2, pad, pad / 2)
        return None

    def paint(self, painter: QPainter, *, link_hovered: bool = False) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        shapes = [
            (item.hover_path if link_hovered else item.path, item.line.color)
            for item in self._lines
        ]
        # Erst alle Konturen, dann alle Füllungen: Konturen überdecken nie die Nachbarzeile.
        if self._draw_outline:
            for path, _ in shapes:
                painter.strokePath(path, self._outline_pen)
        for path, color in shapes:
            painter.fillPath(path, color)
