"""The shot-notes page printed beside a lined script page: a table with one
row per shot - its number, description, blank take boxes to fill in on set,
and notes.

In "facing" placement it is printed on the back of the PREVIOUS sheet, so an
open binder shows it opposite the lined page it belongs to.
"""

from html import escape

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QFont, QColor, QPen, QTextDocument

# Column title, share of the table width.
COLUMNS = (("SHOT", 0.12), ("DESCRIPTION", 0.38), ("TAKES / TIME (circle prints)", 0.30), ("NOTES", 0.20))
TAKES_PER_ROW = 3
TAKE_ROWS = 2
CELL_PAD_IN = 0.06
# (text size, shortest row in inches), tried in order until a page's shots
# fit on one side - the notes have to face their script page.
FIT_STEPS = ((0.80, 0.82), (0.72, 0.70), (0.66, 0.58), (0.60, 0.50))


def _description_html(shot):
    def block(text):
        return escape(text.strip()).replace("\n", "<br>")

    parts = []
    details = " / ".join(
        part.strip() for part in (shot.shot_type, shot.lens, shot.camera_movement) if part and part.strip()
    )
    if details:
        parts.append(f"<b>{escape(details)}</b>")
    if shot.description and shot.description.strip():
        parts.append(block(shot.description))
    excerpt = " ".join((shot.text or "").split())
    if excerpt:
        if len(excerpt) > 70:
            excerpt = excerpt[:67].rstrip() + "..."
        parts.append(f'<span style="color:#888888"><i>\u201c{escape(excerpt)}\u201d</i></span>')
    return "<p style='margin:0'>" + "<br>".join(parts) + "</p>"


def _notes_html(shot):
    parts = []
    for text in (shot.page_note, shot.notes):
        if text and text.strip():
            parts.append(escape(text.strip()).replace("\n", "<br>"))
    return "<p style='margin:0'>" + "<br>".join(parts) + "</p>"


class NotesLayout:
    """Lays one script page's shots out into as many notes sides as they
    need (normally one). `px` is device pixels per inch."""

    def __init__(self, shots, px, width_in, height_in, scale):
        from app.window import BASE_FONT_PX, BASE_FONT_FAMILY, _points_for_pixels

        self.px = px
        self.width = width_in * px
        self.height = height_in * px
        self.header_height = 0.32 * px
        self.widths = [share * self.width for _title, share in COLUMNS]

        room = self.height - self.header_height
        for step, (text_scale, min_row) in enumerate(FIT_STEPS):
            self.font = QFont(BASE_FONT_FAMILY)
            self.font.setPointSizeF(_points_for_pixels(BASE_FONT_PX * text_scale * scale))
            self.small_font = QFont(BASE_FONT_FAMILY)
            self.small_font.setPixelSize(max(1, round(8 / 72 * px)))
            rows = [self._build_row(shot, min_row * px) for shot in shots]
            if sum(row["height"] for row in rows) <= room or step == len(FIT_STEPS) - 1:
                break

        self.pages = [[]]
        used = 0.0
        for row in rows:
            # A row taller than a whole side is cut into side-sized pieces
            # rather than losing the end of its text.
            offset = 0.0
            while True:
                left = room - used
                if row["height"] - offset > left and self.pages[-1] and row["height"] <= room:
                    self.pages.append([])
                    used, left = 0.0, room
                chunk = min(row["height"] - offset, left)
                self.pages[-1].append((row, offset, chunk))
                used += chunk
                offset += chunk
                if offset >= row["height"] - 0.5:
                    break
                self.pages.append([])
                used = 0.0

    def _document(self, html, width):
        doc = QTextDocument()
        doc.setDefaultFont(self.font)
        doc.setDocumentMargin(0)
        doc.setTextWidth(max(1.0, width - 2 * CELL_PAD_IN * self.px))
        doc.setHtml(html)
        return doc

    def _build_row(self, shot, min_height):
        documents = [
            self._document(f"<p style='margin:0'><b>{escape(shot.shot_id)}</b></p>", self.widths[0]),
            self._document(_description_html(shot), self.widths[1]),
            None,
            self._document(_notes_html(shot), self.widths[3]),
        ]
        tallest = max(doc.size().height() for doc in documents if doc is not None)
        return {
            "shot": shot,
            "documents": documents,
            "height": max(min_height, tallest + 2 * CELL_PAD_IN * self.px),
        }

    def draw(self, painter, page_number, x, y):
        """Draws one side's table with its top-left corner at (x, y)."""
        from app.window import _draw_document_in_ink

        px = self.px
        pad = CELL_PAD_IN * px
        rows = self.pages[page_number]
        grid = QPen(QColor("#000000"))
        grid.setWidthF(0.008 * px)
        faint = QPen(QColor("#999999"))
        faint.setWidthF(0.006 * px)

        painter.save()
        painter.setPen(grid)
        header_font = QFont(self.small_font)
        header_font.setBold(True)
        painter.setFont(header_font)
        left = x
        for (title, _share), width in zip(COLUMNS, self.widths):
            cell = QRectF(left, y, width, self.header_height)
            painter.drawRect(cell)
            painter.drawText(cell, int(Qt.AlignCenter | Qt.TextWordWrap), title)
            left += width

        top = y + self.header_height
        for row, offset, chunk in rows:
            left = x
            for column, width in enumerate(self.widths):
                painter.setPen(grid)
                painter.drawRect(QRectF(left, top, width, chunk))
                doc = row["documents"][column]
                if doc is not None:
                    painter.save()
                    painter.setClipRect(QRectF(left, top, width, chunk))
                    painter.translate(left + pad, top + pad - offset)
                    height = doc.size().height()
                    _draw_document_in_ink(painter, doc, QRectF(0, 0, width, height))
                    painter.restore()
                elif offset == 0:
                    # Blank boxes to write each take's time in.
                    box_width = width / TAKES_PER_ROW
                    box_height = chunk / TAKE_ROWS
                    painter.setPen(faint)
                    painter.setFont(self.small_font)
                    for take in range(TAKES_PER_ROW * TAKE_ROWS):
                        box = QRectF(
                            left + (take % TAKES_PER_ROW) * box_width,
                            top + (take // TAKES_PER_ROW) * box_height,
                            box_width, box_height,
                        )
                        painter.drawRect(box)
                        painter.drawText(
                            box.adjusted(0.03 * px, 0.01 * px, 0, 0),
                            int(Qt.AlignLeft | Qt.AlignTop), str(take + 1),
                        )
                left += width
            top += chunk
        painter.restore()
