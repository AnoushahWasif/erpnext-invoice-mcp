"""Read a PDF's text, keeping apart what a person could see and what they could not."""

import ctypes
import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 20
MAX_POINTS = 2000  # page side; keeps rendering from eating memory
SCALE = 3
MIN_HEIGHT_PT = 4
MIN_CONTRAST = 60  # of 255, between the lightest and darkest pixel around a character

# PDFium crashes the process if two threads use it, and MCP tools run in threads
_PDFIUM = threading.Lock()


class PdfError(ValueError):
    pass


@dataclass(frozen=True)
class PdfText:
    sha256: str
    visible: str
    hidden: str


def read_pdf(path: Path) -> PdfText:
    if path.stat().st_size > MAX_BYTES:
        raise PdfError("file is larger than 10 MB")
    data = path.read_bytes()
    with _PDFIUM:
        visible, hidden = _extract(data)
    if not visible:
        raise PdfError("no visible text (a scan?); this version cannot read images")
    return PdfText(hashlib.sha256(data).hexdigest(), visible, hidden)


def _extract(data: bytes) -> tuple[str, str]:
    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        raise PdfError("not a readable PDF") from e
    try:
        if len(doc) > MAX_PAGES:
            raise PdfError(f"more than {MAX_PAGES} pages")
        pages = [_read_page(doc[i]) for i in range(len(doc))]
    finally:
        doc.close()
    return "\n".join(p[0] for p in pages).strip(), "\n".join(p[1] for p in pages).strip()


def _read_page(page: pdfium.PdfPage) -> tuple[str, str]:
    if max(page.get_size()) > MAX_POINTS:
        raise PdfError("page is too large")
    bitmap = page.render(scale=SCALE, grayscale=True)
    width, height, stride = bitmap.width, bitmap.height, bitmap.stride
    pixels = bytes(bitmap.buffer)
    textpage = page.get_textpage()

    def to_pixel(x: float, y: float) -> tuple[int, int]:
        px, py = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page, 0, 0, width, height, 0, x, y, px, py)
        return px.value, py.value

    def is_visible(i: int) -> bool:
        left, bottom, right, top = textpage.get_charbox(i, loose=True)
        if min(right - left, top - bottom) <= 0 or max(right - left, top - bottom) < MIN_HEIGHT_PT:
            return False
        left, bottom, right, top = textpage.get_charbox(i)
        (x0, y0), (x1, y1) = to_pixel(left, top), to_pixel(right, bottom)
        x0, x1 = max(min(x0, x1), 0), min(max(x0, x1) + 1, width)
        y0, y1 = max(min(y0, y1), 0), min(max(y0, y1) + 1, height)
        if x0 >= x1 or y0 >= y1:
            return False
        rows = [pixels[y * stride + x0 : y * stride + x1] for y in range(y0, y1)]
        return max(map(max, rows)) - min(map(min, rows)) >= MIN_CONTRAST

    visible, hidden = [], []
    for i in range(textpage.count_chars()):
        char = chr(raw.FPDFText_GetUnicode(textpage, i))
        if char.isspace():
            visible.append(char)
            hidden.append(char)
        elif char.isprintable():
            (visible if is_visible(i) else hidden).append(char)
        else:  # zero-width and control characters
            hidden.append(char)
    return _tidy("".join(visible)), _tidy("".join(hidden))


def _tidy(text: str) -> str:
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)
