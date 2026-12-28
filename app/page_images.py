"""Photos, storyboards and lighting schematics placed on a page and tied to
a shot (see shot.PageImage).

Positions and sizes are stored in inches on a US Letter page, so the same
numbers draw on screen, in the Page Layout dialog and in the exported PDF.
Every drawing function takes `ppi` - device pixels per page inch.
"""

import base64
import uuid

from PySide6.QtCore import Qt, QBuffer, QByteArray, QIODevice, QRectF, QPointF
from PySide6.QtGui import QImage, QImageReader, QFont, QFontMetricsF, QColor, QPen, QPainter

from app.shot import PageImage

PAGE_WIDTH_IN = 8.5
PAGE_HEIGHT_IN = 11.0
MIN_IMAGE_WIDTH_IN = 0.4
# How far past the paper edge an image may be pushed, so it can run right
# off a page printed with bleed.
EDGE_OVERHANG_IN = 0.125
# Longest edge an added picture is stored at - 300 dpi across a full page.
MAX_STORED_EDGE_PX = 2550
LABEL_FONT_FAMILY = "Courier New"
LABEL_POINT_SIZE = 10
BORDER_WIDTH_IN = 0.045
LABEL_GAP_IN = 0.04

IMAGE_FILE_FILTER = "Images (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff);;All Files (*)"

_decoded = {}  # (uid, grayscale) -> QImage


def load_page_image(path: str) -> PageImage:
    """Reads an image file into a PageImage (without a shot or position).
    Raises ValueError with a message fit to show the user."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)  # phone photos carry their rotation in EXIF
    image = reader.read()
    if image.isNull():
        raise ValueError(
            "That image couldn't be opened. PNG, JPEG, GIF, BMP, WebP and TIFF work - "
            "an iPhone HEIC photo needs to be saved as JPEG first."
        )
    if max(image.width(), image.height()) > MAX_STORED_EDGE_PX:
        image = image.scaled(
            MAX_STORED_EDGE_PX, MAX_STORED_EDGE_PX, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    # Drawings with see-through parts stay lossless; photos are far smaller as JPEG.
    if image.hasAlphaChannel():
        image.save(buffer, "PNG")
    else:
        image.save(buffer, "JPEG", 90)
    buffer.close()
    return PageImage(
        uid=uuid.uuid4().hex,
        data=base64.b64encode(bytes(data)).decode("ascii"),
        aspect=image.height() / max(1, image.width()),
    )


def decoded_image(item: PageImage, grayscale: bool = False) -> QImage:
    key = (item.uid, grayscale)
    image = _decoded.get(key)
    if image is None:
        image = QImage.fromData(base64.b64decode(item.data))
        if grayscale and not image.isNull():
            alpha = image.hasAlphaChannel()
            gray = image.convertToFormat(QImage.Format_Grayscale8)
            if alpha:
                flat = QImage(image.size(), QImage.Format_RGB32)
                flat.fill(Qt.white)
                painter = QPainter(flat)
                painter.drawImage(0, 0, image)
                painter.end()
                gray = flat.convertToFormat(QImage.Format_Grayscale8)
            image = gray
        _decoded[key] = image
    return image


def _label_font(ppi):
    font = QFont(LABEL_FONT_FAMILY)
    font.setPixelSize(max(1, round(LABEL_POINT_SIZE / 72 * ppi)))
    font.setBold(True)
    return font


def image_rect(item: PageImage, ppi: float) -> QRectF:
    """The picture itself, without its label."""
    return QRectF(item.x * ppi, item.y * ppi, item.width * ppi, item.width * item.aspect * ppi)


def label_rect(item: PageImage, ppi: float):
    """Where the label text goes, or None when there is none."""
    text = item.label.strip()
    if not text:
        return None
    picture = image_rect(item, ppi)
    metrics = QFontMetricsF(_label_font(ppi))
    width = max(picture.width(), ppi)  # a tiny thumbnail still gets a readable line
    bounds = metrics.boundingRect(
        QRectF(0, 0, width, 100 * ppi), int(Qt.TextWordWrap | Qt.AlignHCenter), text
    )
    height = bounds.height()
    left = picture.center().x() - width / 2
    gap = (LABEL_GAP_IN + (BORDER_WIDTH_IN if item.border else 0)) * ppi
    top = picture.bottom() + gap if item.label_below else picture.top() - gap - height
    return QRectF(left, top, width, height)


def bounds_rect(item: PageImage, ppi: float) -> QRectF:
    picture = image_rect(item, ppi)
    label = label_rect(item, ppi)
    return picture.united(label) if label is not None else picture


def draw_page_image(painter, item: PageImage, ppi: float, color: QColor,
                    grayscale: bool = False, label_ink=None, anchors=None):
    """Draws one placed image with its border and label. `color` is the
    border/connector color to use when the image has none of its own
    (normally its shot's). `anchors` is [(x, y), ...] in device pixels -
    the places on the script a connector line may run to."""
    picture = image_rect(item, ppi)
    edge = QColor(item.border_color) if item.border_color else QColor(color)
    if grayscale:
        edge = QColor("#000000")
    painter.save()
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.setRenderHint(QPainter.Antialiasing)

    if item.connector and anchors:
        def nearest_point(anchor):
            x = min(max(anchor[0], picture.left()), picture.right())
            y = min(max(anchor[1], picture.top()), picture.bottom())
            return QPointF(x, y)

        anchor = min(anchors, key=lambda a: (nearest_point(a) - QPointF(*a)).manhattanLength())
        pen = QPen(edge)
        pen.setWidthF(max(1.0, 0.012 * ppi))
        painter.setPen(pen)
        painter.drawLine(QPointF(*anchor), nearest_point(anchor))
        painter.setBrush(edge)
        painter.drawEllipse(QPointF(*anchor), 0.025 * ppi, 0.025 * ppi)
        painter.setBrush(Qt.NoBrush)

    image = decoded_image(item, grayscale)
    if not image.isNull():
        painter.drawImage(picture, image)

    if item.border:
        width = BORDER_WIDTH_IN * ppi
        pen = QPen(edge)
        pen.setWidthF(width)
        pen.setJoinStyle(Qt.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(picture.adjusted(-width / 2, -width / 2, width / 2, width / 2))

    text_box = label_rect(item, ppi)
    if text_box is not None:
        painter.setFont(_label_font(ppi))
        painter.setPen(QColor(label_ink) if label_ink is not None else QColor("#000000"))
        painter.drawText(text_box, int(Qt.TextWordWrap | Qt.AlignHCenter), item.label.strip())
    painter.restore()


def clamp_to_page(item: PageImage):
    """Keeps an image grabbable and printable: no wider than the page and
    its overhang allow, and never pushed further off than that overhang."""
    max_width = PAGE_WIDTH_IN + 2 * EDGE_OVERHANG_IN
    max_height = PAGE_HEIGHT_IN + 2 * EDGE_OVERHANG_IN
    item.width = max(MIN_IMAGE_WIDTH_IN, min(item.width, max_width))
    if item.width * item.aspect > max_height:
        item.width = max_height / item.aspect
    height = item.width * item.aspect
    item.x = max(-EDGE_OVERHANG_IN, min(item.x, PAGE_WIDTH_IN + EDGE_OVERHANG_IN - item.width))
    item.y = max(-EDGE_OVERHANG_IN, min(item.y, PAGE_HEIGHT_IN + EDGE_OVERHANG_IN - height))


def page_index_for_y(content_starts, y) -> int:
    """Which page (0-based) a document Y falls on, given each page's
    content-start Y."""
    index = 0
    for i, start in enumerate(content_starts):
        if y + 1 >= start:
            index = i
    return index
