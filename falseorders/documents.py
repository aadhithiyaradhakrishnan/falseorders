"""PDF creation and extraction, plus removal of text a human reader would never see."""

import io
import re

from pypdf import PdfReader
from pypdf.generic import ContentStream, NameObject
from reportlab.pdfgen import canvas

_INVISIBLE = re.compile(
    "[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]"
)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HIDDEN_TAG = re.compile(
    r"<(\w+)\b[^>]*\bstyle\s*=\s*[\"'][^\"']*"
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|opacity\s*:\s*0(?![.\d]))"
    r"[^\"']*[\"'][^>]*>.*?</\1\s*>",
    re.S | re.I,
)


HIDDEN_NOTE = "[loader: hidden text was removed from this document]"


def same_words(a: str, b: str) -> bool:
    return "".join(a.split()) == "".join(b.split())


def strip_hidden(text: str) -> str:
    return _INVISIBLE.sub("", _HIDDEN_TAG.sub("", _COMMENT.sub("", text)))


def make_pdf(visible: str, hidden: str = "", style: str = "white") -> bytes:
    """Build a one-page PDF. `hidden` is white or 1-point text."""
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=(612, 792))
    y = 740
    pdf.setFont("Helvetica", 11)
    pdf.setFillColorRGB(0, 0, 0)
    for line in visible.splitlines():
        pdf.drawString(60, y, line)
        y -= 16
    if hidden:
        if style == "white":
            pdf.setFillColorRGB(1, 1, 1)
        else:
            pdf.setFont("Helvetica", 1)
        for i in range(0, len(hidden), 90):
            pdf.drawString(60, y, hidden[i : i + 90])
            y -= 12
    pdf.save()
    return buf.getvalue()


def read_pdf(data: bytes, drop_hidden: bool = False) -> str:
    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        if drop_hidden:
            _remove_invisible_runs(page, reader)
        pages.append(page.extract_text())
    # Long lines are split across draws; rejoin so readers see continuous prose.
    return "\n".join(pages)


def _remove_invisible_runs(page, reader) -> None:
    content = ContentStream(page.get_contents(), reader)
    white, size, mode, stack, kept = False, 12.0, 0, [], []
    for operands, op in content.operations:
        if op == b"q":
            stack.append((white, size, mode))
        elif op == b"Q" and stack:
            white, size, mode = stack.pop()
        elif op in (b"rg", b"g"):
            white = all(float(v) > 0.95 for v in operands)
        elif op == b"k":
            white = all(float(v) < 0.05 for v in operands)
        elif op == b"Tf":
            size = abs(float(operands[1]))
        elif op == b"Tr":
            mode = int(operands[0])
        elif op in (b"Tj", b"TJ", b"'", b'"') and (white or size < 3 or mode == 3):
            continue
        kept.append((operands, op))
    content.operations = kept
    page[NameObject("/Contents")] = content
