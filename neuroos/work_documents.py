"""Optional real office-format generators with read-back validation."""
from __future__ import annotations
import io
import math
import textwrap
from xml.sax.saxutils import escape


def make_document(ext, title, sections):
    if ext not in {".pdf", ".docx", ".pptx"} or not isinstance(title, str) or not 1 <= len(title) <= 160:
        raise ValueError("Invalid document format or title")
    if not isinstance(sections, list) or not 1 <= len(sections) <= 30:
        raise ValueError("Provide 1–30 sections")
    for part in sections:
        if not isinstance(part, dict) or set(part) != {"heading", "text"} or any(not isinstance(v, str) for v in part.values()):
            raise ValueError("Invalid section")
        if len(part["heading"]) > 160 or len(part["text"]) > 6000:
            raise ValueError("Section exceeds text limits")
    buf = io.BytesIO()
    try:
        if ext == ".docx":
            from docx import Document
            doc = Document()
            doc.add_heading(title, 0)
            for part in sections:
                doc.add_heading(part["heading"], 1)
                doc.add_paragraph(part["text"])
            doc.save(buf)
            reopened = Document(io.BytesIO(buf.getvalue()))
            if reopened.paragraphs[0].text != title:
                raise ValueError("DOCX verification failed")
        elif ext == ".pdf":
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
            from pypdf import PdfReader
            # Built-in fonts do not reliably support all Unicode scripts.
            if any(not c.isascii() for c in title + "".join(p["heading"] + p["text"] for p in sections)):
                raise ValueError("PDF currently supports ASCII text; use DOCX for other scripts")
            styles = getSampleStyleSheet()
            story = [Paragraph(escape(title), styles["Title"])]
            for part in sections:
                story.append(Paragraph(escape(part["heading"]), styles["Heading2"]))
                for line in part["text"].splitlines():
                    story.append(Paragraph(escape(line), styles["BodyText"]))
                story.append(Spacer(1, 10))
            SimpleDocTemplate(buf).build(story)
            if not PdfReader(io.BytesIO(buf.getvalue())).pages:
                raise ValueError("PDF verification failed")
        else:
            from pptx import Presentation
            from pptx.util import Pt
            deck = Presentation()
            cover = deck.slides.add_slide(deck.slide_layouts[0])
            cover.shapes.title.text = title
            cover.placeholders[1].text = ""
            for part in sections:
                lines = [line for paragraph in part["text"].splitlines() for line in textwrap.wrap(paragraph, width=65)] or [""]
                for i in range(0, len(lines), 10):
                    slide = deck.slides.add_slide(deck.slide_layouts[1])
                    heading = part["heading"]
                    if len(heading) > 70:
                        raise ValueError("Presentation headings must be 70 characters or less")
                    slide.shapes.title.text = heading + (" (continued)" if i else "")
                    frame = slide.placeholders[1].text_frame
                    frame.clear()
                    for j, line in enumerate(lines[i:i+10]):
                        p = frame.paragraphs[0] if j == 0 else frame.add_paragraph()
                        p.text = line
                        p.font.size = Pt(19)
            deck.save(buf)
            if len(Presentation(io.BytesIO(buf.getvalue())).slides) != len(deck.slides):
                raise ValueError("PPTX verification failed")
    except ImportError as exc:
        raise RuntimeError("Office tools require pip install 'neuroos-agent[documents]'") from exc
    return buf.getvalue()


def make_spreadsheet(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500 or not isinstance(rows[0], list) or not 1 <= len(rows[0]) <= 40:
        raise ValueError("Workbook supports 1–500 rows and 1–40 columns")
    width = len(rows[0])
    try:
        from openpyxl import Workbook, load_workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError as exc:
        raise RuntimeError("Spreadsheet tool requires pip install 'neuroos-agent[documents]'") from exc
    book = Workbook()
    sheet = book.active
    sheet.title = "Data"
    for i, row in enumerate(rows, 1):
        if not isinstance(row, list) or len(row) != width:
            raise ValueError("Rows must have equal widths")
        for j, val in enumerate(row, 1):
            if type(val) not in (str, int, float, bool, type(None)) or (type(val) in (int, float) and (not math.isfinite(val) or abs(val) > 1e15)) or (isinstance(val, str) and len(val) > 2000):
                raise ValueError("Invalid cell")
            cell = sheet.cell(i, j, val)
            if isinstance(val, str):
                cell.data_type = "s"  # Prevent model-generated formulas from executing.
            if i == 1:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="143D50")
    sheet.freeze_panes = "A2"
    for col in sheet.columns:
        sheet.column_dimensions[col[0].column_letter].width = min(55, max(12, max(len(str(c.value or "")) for c in col) + 2))
    buf = io.BytesIO()
    book.save(buf)
    verified = load_workbook(io.BytesIO(buf.getvalue()), read_only=True)
    try:
        if verified.active.max_row != len(rows) or verified.active.max_column != width:
            raise ValueError("XLSX verification failed")
        if any(cell.data_type == "f" for row in verified.active.iter_rows() for cell in row):
            raise ValueError("Unexpected executable formula")
    finally:
        verified.close()
    return buf.getvalue()
