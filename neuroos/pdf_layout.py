"""Bounded report and writing PDF output with embedded fonts and text readback."""
from __future__ import annotations

import io
from pathlib import Path
import threading
import unicodedata
from xml.sax.saxutils import escape

# ReportLab shares a font registry and dynamically subsets each document.
_render_lock = threading.Lock()


def _styles(strings):
    import reportlab
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    chars = set("".join(strings)) - set("\n\t\r")
    # Scripts requiring contextual shaping or bidi layout need a different renderer.
    if any(not c.isprintable() or ord(c) > 65535 or unicodedata.combining(c)
           or unicodedata.bidirectional(c) in ("R","AL","AN") for c in chars):
        raise ValueError("PDF layout cannot verify this script. Use DOCX.")
    fonts = Path(reportlab.__file__).parent / "fonts"
    dejavu = Path("/usr/share/fonts/truetype/dejavu")
    for family, regular, bold in (
        ("FlokiVera",fonts/"Vera.ttf",fonts/"VeraBd.ttf"),
        ("FlokiDejaVu",dejavu/"DejaVuSans.ttf",dejavu/"DejaVuSans-Bold.ttf"),
    ):
        if not regular.is_file() or not bold.is_file():
            continue
        for suffix, file in (("",regular), ("Bold",bold)):
            name = family + suffix
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, str(file)))
        available = [pdfmetrics.getFont(family + suffix).face.charToGlyph for suffix in ("","Bold")]
        if all(mapping.get(ord(c)) for c in chars for mapping in available):
            styles = getSampleStyleSheet()
            for key in ("Title","Heading2","BodyText"):
                style = styles[key]
                style.fontName = family if key == "BodyText" else family + "Bold"
                style.leading = round(style.fontSize * 1.45, 1)
            return styles
    raise ValueError("Missing glyph in approved PDF fonts. Use DOCX for this text.")


def render_pdf(title, blocks):
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from pypdf import PdfReader

    expected = [title]
    for block in blocks:
        expected.append(block["heading"])
        if block["type"] == "paragraph":
            expected.append(block["text"])
        else:
            expected.extend(v for row in [block["columns"], *block["rows"]] for v in row)
    def normalize(text):
        return unicodedata.normalize("NFC", text).replace("\u00a0"," ").replace("\r\n","\n").replace("\r","\n")
    expected = [normalize(text) for text in expected]
    buf = io.BytesIO()
    with _render_lock:
        styles = _styles(expected)
        def paragraph(text, key="BodyText"):
            return Paragraph(escape(normalize(text)).replace("\n","<br/>"), styles[key])
        story = [paragraph(title,"Title")]
        for block in blocks:
            if block["heading"]:
                story.append(paragraph(block["heading"],"Heading2"))
            if block["type"] == "paragraph":
                story.extend(paragraph(line) for line in normalize(block["text"]).splitlines())
            else:
                rows = [block["columns"], *block["rows"]]
                table = Table([[paragraph(v) for v in row] for row in rows],
                              colWidths=[445/len(rows[0])]*len(rows[0]), repeatRows=1)
                table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#dcefeb")),
                    ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f2f7f8")]),
                    ("GRID",(0,0),(-1,-1),.35,colors.HexColor("#aac2c7")),("VALIGN",(0,0),(-1,-1),"TOP")]))
                story.append(table)
            story.append(Spacer(1,12))
        SimpleDocTemplate(buf,title=normalize(title)).build(story)

    reader = PdfReader(io.BytesIO(buf.getvalue()), strict=True)
    text = " ".join(" ".join((page.extract_text() or "").split()) for page in reader.pages)
    if not reader.pages or any(" ".join(v.split()) not in text for v in expected if v.strip()):
        raise ValueError("PDF text verification failed. Reduce long cells or words.")
    return buf.getvalue()
