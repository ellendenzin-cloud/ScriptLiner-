"""Page Layout: place photos, storyboards and lighting schematics anywhere on
a script page or its shot-notes page, each tied to a shot.

The page behind the images is a real export of the project (without them),
so what is arranged here is what prints.
"""

import copy
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QPointF, QRectF, QSize, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.page_images import (
    EDGE_OVERHANG_IN,
    IMAGE_FILE_FILTER,
    MIN_IMAGE_WIDTH_IN,
    PAGE_HEIGHT_IN,
    PAGE_WIDTH_IN,
    bounds_rect,
    clamp_to_page,
    draw_page_image,
    image_rect,
    load_page_image,
)

CANVAS_MARGIN_IN = 0.25
HANDLE_PX = 11


class PageCanvas(QWidget):
    """One side of paper with its images, which can be dragged and resized."""

    selection_changed = Signal()
    image_moved = Signal()
    delete_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.background = lambda width, height: None  # -> QImage of the page
        self.entries = []      # [(PageImage, QColor, anchors_in or None)]
        self.selected = None
        self._drag = None      # (mode, start_pos, start_x, start_y, start_width)
        self.setMinimumSize(420, 540)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)

    # --- geometry ------------------------------------------------------------

    def _ppi(self):
        return max(1.0, min(
            self.width() / (PAGE_WIDTH_IN + 2 * CANVAS_MARGIN_IN),
            self.height() / (PAGE_HEIGHT_IN + 2 * CANVAS_MARGIN_IN),
        ))

    def _origin(self):
        ppi = self._ppi()
        return QPointF((self.width() - PAGE_WIDTH_IN * ppi) / 2, (self.height() - PAGE_HEIGHT_IN * ppi) / 2)

    def _page_point(self, event_pos):
        return QPointF(event_pos) - self._origin()

    def _handle_rect(self, item):
        corner = image_rect(item, self._ppi()).bottomRight()
        return QRectF(corner.x() - HANDLE_PX / 2, corner.y() - HANDLE_PX / 2, HANDLE_PX, HANDLE_PX)

    def _item_at(self, point):
        for item, _color, _anchors in reversed(self.entries):
            if bounds_rect(item, self._ppi()).contains(point):
                return item
        return None

    # --- painting ------------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#777777"))
        ppi = self._ppi()
        painter.translate(self._origin())
        page = QRectF(0, 0, PAGE_WIDTH_IN * ppi, PAGE_HEIGHT_IN * ppi)
        painter.fillRect(page, QColor("#ffffff"))
        ratio = self.devicePixelRatioF()
        image = self.background(round(page.width() * ratio), round(page.height() * ratio))
        if image is not None:
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(page, image)

        bleed = EDGE_OVERHANG_IN * ppi
        pen = QPen(QColor("#cccccc"))
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(page.adjusted(-bleed, -bleed, bleed, bleed))

        for item, color, anchors in self.entries:
            points = [(x * ppi, y * ppi) for x, y in anchors] if anchors else None
            draw_page_image(painter, item, ppi, color, anchors=points)

        if self.selected is not None:
            outline = QPen(QColor("#1e90ff"))
            outline.setStyle(Qt.DashLine)
            outline.setWidth(2)
            painter.setPen(outline)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(bounds_rect(self.selected, ppi).adjusted(-3, -3, 3, 3))
            painter.fillRect(self._handle_rect(self.selected), QColor("#1e90ff"))

    # --- mouse and keys ------------------------------------------------------

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        point = self._page_point(event.position())
        if self.selected is not None and self._handle_rect(self.selected).contains(point):
            mode, item = "resize", self.selected
        else:
            mode, item = "move", self._item_at(point)
        if item is not self.selected:
            self.selected = item
            self.selection_changed.emit()
        if item is not None:
            self._drag = (mode, point, item.x, item.y, item.width)
        self.update()

    def mouseMoveEvent(self, event):
        point = self._page_point(event.position())
        if self._drag is None:
            if self.selected is not None and self._handle_rect(self.selected).contains(point):
                self.setCursor(Qt.SizeFDiagCursor)
            elif self._item_at(point) is not None:
                self.setCursor(Qt.SizeAllCursor)
            else:
                self.unsetCursor()
            return
        mode, start, x, y, width = self._drag
        delta = (point - start) / self._ppi()
        item = self.selected
        if mode == "move":
            item.x, item.y = x + delta.x(), y + delta.y()
        else:
            # Proportions stay locked; follow whichever way was pulled more.
            grow = max(delta.x(), delta.y() / item.aspect, key=abs)
            item.width = max(MIN_IMAGE_WIDTH_IN, width + grow)
        clamp_to_page(item)
        self.image_moved.emit()
        self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None

    def keyPressEvent(self, event):
        item = self.selected
        steps = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
        if item is not None and event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_requested.emit()
        elif item is not None and event.key() in steps:
            dx, dy = steps[event.key()]
            item.x += dx * 0.02
            item.y += dy * 0.02
            clamp_to_page(item)
            self.image_moved.emit()
            self.update()
        else:
            super().keyPressEvent(event)


class PageLayoutDialog(QDialog):
    def __init__(self, window, shot_id=None):
        super().__init__(window)
        self.setWindowTitle("Page Layout - Photos, Storyboards & Schematics")
        self.resize(1000, 820)
        self._window = window
        self.shots = list(window.shots)
        # Edited here and only copied onto the shots on OK.
        self.images = {shot.shot_id: [copy.copy(i) for i in shot.images] for shot in self.shots}
        self._loading = False
        self._cache = {}
        self._render_background_pages()

        self.side_combo = QComboBox()
        for index in range(self.page_count):
            self.side_combo.addItem(f"Page {index + 1} \u2014 script", ("script", index))
            self.side_combo.addItem(f"Page {index + 1} \u2014 shot notes", ("notes", index))
        previous_button = QPushButton("\u25c0")
        next_button = QPushButton("\u25b6")
        for button, step in ((previous_button, -1), (next_button, 1)):
            button.setFixedWidth(36)
            button.setAutoDefault(False)
            button.clicked.connect(
                lambda _=False, step=step: self.side_combo.setCurrentIndex(
                    max(0, min(self.side_combo.count() - 1, self.side_combo.currentIndex() + step))
                )
            )
        navigation = QHBoxLayout()
        navigation.addWidget(previous_button)
        navigation.addWidget(self.side_combo, 1)
        navigation.addWidget(next_button)

        self.canvas = PageCanvas()
        self.canvas.background = self._background_image
        left = QVBoxLayout()
        left.addLayout(navigation)
        left.addWidget(self.canvas, 1)

        self.shot_combo = QComboBox()
        for shot in self.shots:
            self.shot_combo.addItem(shot.shot_id, shot.shot_id)
        self.add_button = QPushButton("Add Image\u2026")
        self.add_button.setAutoDefault(False)
        self.label_field = QLineEdit()
        self.label_field.setPlaceholderText("Optional text")
        self.label_position = QComboBox()
        self.label_position.addItem("Below the image", True)
        self.label_position.addItem("Above the image", False)
        self.border_check = QCheckBox("Color-coded border")
        self.color_button = QPushButton("Border color\u2026")
        self.color_button.setAutoDefault(False)
        self.shot_color_button = QPushButton("Use shot's color")
        self.shot_color_button.setAutoDefault(False)
        self.connector_check = QCheckBox("Line from image to the shot")
        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(MIN_IMAGE_WIDTH_IN, PAGE_WIDTH_IN + 2 * EDGE_OVERHANG_IN)
        self.width_spin.setSingleStep(0.1)
        self.width_spin.setSuffix(" in")
        self.remove_button = QPushButton("Remove Image")
        self.remove_button.setAutoDefault(False)

        form = QFormLayout()
        form.addRow("Shot", self.shot_combo)
        form.addRow(self.add_button)
        form.addRow("Label", self.label_field)
        form.addRow("Label goes", self.label_position)
        form.addRow("Width", self.width_spin)
        form.addRow(self.border_check)
        form.addRow(self.color_button)
        form.addRow(self.shot_color_button)
        form.addRow(self.connector_check)
        form.addRow(self.remove_button)

        hint = QLabel(
            "Drag an image to move it, drag its blue corner to resize, arrow keys nudge.\n\n"
            "If you print with bleed, run edge-to-edge images out to the dashed line."
        )
        hint.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        # Enter in the label field shouldn't close the whole dialog.
        ok_button = buttons.button(QDialogButtonBox.Ok)
        ok_button.setAutoDefault(False)
        ok_button.setDefault(False)
        buttons.button(QDialogButtonBox.Cancel).setAutoDefault(False)

        right_widget = QWidget()
        right_widget.setFixedWidth(280)
        right = QVBoxLayout(right_widget)
        right.addLayout(form)
        right.addWidget(hint)
        right.addStretch()
        right.addWidget(buttons)

        layout = QHBoxLayout(self)
        layout.addLayout(left, 1)
        layout.addWidget(right_widget)

        self.side_combo.currentIndexChanged.connect(self._show_side)
        self.canvas.selection_changed.connect(self._load_selection)
        self.canvas.image_moved.connect(self._on_image_moved)
        self.canvas.delete_requested.connect(self.remove_selected)
        self.add_button.clicked.connect(lambda _=False: self.add_images())
        self.remove_button.clicked.connect(lambda _=False: self.remove_selected())
        self.shot_combo.currentIndexChanged.connect(self._on_shot_changed)
        self.label_field.textChanged.connect(lambda text: self._edit("label", text))
        self.label_position.currentIndexChanged.connect(
            lambda _i: self._edit("label_below", self.label_position.currentData())
        )
        self.border_check.toggled.connect(lambda on: self._edit("border", on))
        self.connector_check.toggled.connect(lambda on: self._edit("connector", on))
        self.width_spin.valueChanged.connect(lambda value: self._edit("width", value))
        self.color_button.clicked.connect(self._pick_color)
        self.shot_color_button.clicked.connect(lambda _=False: self._edit("border_color", ""))

        start = 0
        if shot_id is not None and self.shot_combo.findData(shot_id) >= 0:
            self.shot_combo.setCurrentIndex(self.shot_combo.findData(shot_id))
            start = 2 * self.start_page(shot_id)
        self.side_combo.setCurrentIndex(start)
        self._show_side()

    def keyPressEvent(self, event):
        # Enter finishes typing a label or width; it must not close the dialog.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            return
        super().keyPressEvent(event)

    # --- the pages behind the images -------------------------------------------

    def _render_background_pages(self):
        self._folder = tempfile.TemporaryDirectory()
        path = Path(self._folder.name) / "layout.pdf"
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._window._write_lined_pdf(
                str(path), {"back_notes": True, "notes_placement": "facing", "omit_images": True}
            )
            self._pdf = QPdfDocument(self)
            self._pdf.load(str(path))
        finally:
            QApplication.restoreOverrideCursor()
        # (kind, page_index) -> PDF page. A page with several notes sides
        # keeps the last one, which is the side images print on.
        self._pdf_pages = {side: number for number, side in enumerate(self._window._last_export_sides)}
        self._anchors = dict(self._window._last_export_anchors)
        self.page_count = 1 + max(index for _kind, index in self._pdf_pages)

    def _background_image(self, width, height):
        side = self.side_combo.currentData()
        number = self._pdf_pages.get(side)
        if number is None or width <= 0 or height <= 0:
            return None
        key = (number, width, height)
        if key not in self._cache:
            rendered = self._pdf.render(number, QSize(width, height))
            flat = QImage(rendered.size(), QImage.Format_RGB32)
            flat.fill(Qt.white)
            painter = QPainter(flat)
            painter.drawImage(0, 0, rendered)
            painter.end()
            self._cache = {key: flat}
        return self._cache[key]

    def done(self, result):
        self._pdf.close()
        try:
            self._folder.cleanup()
        except OSError:
            pass
        super().done(result)

    # --- which images are on the shown side ------------------------------------

    def start_page(self, shot_id):
        located = self._anchors.get(shot_id)
        return located[0] if located else 0

    def _page_of(self, shot_id, item):
        return max(0, min(self.page_count - 1, self.start_page(shot_id) + item.page_offset))

    def _shot(self, shot_id):
        return next(shot for shot in self.shots if shot.shot_id == shot_id)

    def _owner_of(self, item):
        return next(sid for sid, items in self.images.items() if any(i is item for i in items))

    def _show_side(self, *_args):
        kind, index = self.side_combo.currentData()
        entries = []
        for shot in self.shots:
            for item in self.images[shot.shot_id]:
                if item.place != kind or self._page_of(shot.shot_id, item) != index:
                    continue
                anchors = None
                located = self._anchors.get(shot.shot_id)
                if kind == "script" and located and located[0] == index:
                    anchors = located[1]
                entries.append((item, QColor(shot.color), anchors))
        self.canvas.entries = entries
        if not any(item is self.canvas.selected for item, _c, _a in entries):
            self.canvas.selected = None
        self._load_selection()
        self.canvas.update()

    # --- editing -------------------------------------------------------------

    def add_images(self, paths=None):
        if paths is None:
            paths, _ = QFileDialog.getOpenFileNames(self, "Add Images", "", IMAGE_FILE_FILTER)
        shot_id = self.shot_combo.currentData()
        if not paths or shot_id is None:
            return
        kind, index = self.side_combo.currentData()
        problems = []
        for path in paths:
            try:
                item = load_page_image(path)
            except ValueError as exc:
                problems.append(f"{Path(path).name}: {exc}")
                continue
            item.place = kind
            item.page_offset = index - self.start_page(shot_id)
            # Start in the right margin of a script page, or the lower part
            # of a notes page, stepping down so several don't pile up.
            step = 0.3 * len(self.canvas.entries)
            if kind == "script":
                item.x, item.y, item.width = 6.4, 1.2 + step * 4, 1.9
            else:
                item.x, item.y, item.width = 0.8 + step, 6.6 + step, 2.8
            clamp_to_page(item)
            self.images[shot_id].append(item)
            self.canvas.selected = item
            self._show_side()
        if problems:
            QMessageBox.warning(self, "Couldn't add some images", "\n\n".join(problems))

    def remove_selected(self):
        item = self.canvas.selected
        if item is None:
            return
        items = self.images[self._owner_of(item)]
        items[:] = [other for other in items if other is not item]
        self.canvas.selected = None
        self._show_side()

    def _load_selection(self):
        item = self.canvas.selected
        self._loading = True
        for widget in (
            self.label_field, self.label_position, self.width_spin, self.border_check,
            self.color_button, self.shot_color_button, self.connector_check, self.remove_button,
        ):
            widget.setEnabled(item is not None)
        self.add_button.setEnabled(bool(self.shots))
        if item is not None:
            self.shot_combo.setCurrentIndex(self.shot_combo.findData(self._owner_of(item)))
            if self.label_field.text() != item.label:
                self.label_field.setText(item.label)
            self.label_position.setCurrentIndex(0 if item.label_below else 1)
            self.width_spin.setValue(item.width)
            self.border_check.setChecked(item.border)
            self.color_button.setEnabled(item.border or item.connector)
            self.shot_color_button.setEnabled(bool(item.border_color))
            self.connector_check.setChecked(item.connector)
            self.connector_check.setEnabled(item.place == "script")
        else:
            self.label_field.clear()
        self._loading = False

    def _edit(self, field_name, value):
        item = self.canvas.selected
        if self._loading or item is None:
            return
        setattr(item, field_name, value)
        clamp_to_page(item)
        self._load_selection()
        self.canvas.update()

    def _on_image_moved(self):
        self._loading = True
        self.width_spin.setValue(self.canvas.selected.width)
        self._loading = False

    def _on_shot_changed(self, _index):
        """Ties the selected image to another shot, keeping it where it is."""
        item = self.canvas.selected
        new_id = self.shot_combo.currentData()
        if self._loading or item is None or new_id is None:
            return
        old_id = self._owner_of(item)
        if new_id == old_id:
            return
        index = self._page_of(old_id, item)
        self.images[old_id] = [other for other in self.images[old_id] if other is not item]
        self.images[new_id].append(item)
        item.page_offset = index - self.start_page(new_id)
        self._show_side()

    def _pick_color(self):
        item = self.canvas.selected
        if item is None:
            return
        current = QColor(item.border_color or self._shot(self._owner_of(item)).color)
        color = QColorDialog.getColor(current, self, "Border Color")
        if color.isValid():
            self._edit("border_color", color.name())

    def result_images(self):
        """{shot_id: [PageImage, ...]}"""
        return self.images
