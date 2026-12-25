"""
Export a finished research report to PDF or DOCX.

Both functions take the same markdown-ish report text (headings marked with
'# ' / '## ', plain paragraphs) and return raw bytes ready for a download button.
"""

import io
import re


def _split_blocks(report_text: str) -> list[tuple[str, str]]:
    """Split into (kind, text) blocks: kind is 'h1', 'h2', or 'p'."""
    blocks = []
    for raw_line in report_text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        if line.startswith("# "):
            blocks.append(("h1", line[2:].strip()))
        elif line.startswith("## "):
            blocks.append(("h2", line[3:].strip()))
        elif re.match(r"^\[\d+\]", line.strip()):
            blocks.append(("citation", line.strip()))
        elif line.strip().startswith("- "):
            blocks.append(("bullet", line.strip()[2:]))
        else:
            blocks.append(("p", line.strip()))
    return blocks


def to_pdf_bytes(title: str, report_text: str) -> bytes:
    """Render the report as a simple, clean PDF. Returns raw PDF bytes."""
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()

    def cell(h, text, ln_before=0):
        if ln_before:
            pdf.ln(ln_before)
        pdf.multi_cell(0, h, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.set_font("Helvetica", "B", 18)
    cell(10, title)
    pdf.ln(2)

    for kind, text in _split_blocks(report_text):
        safe_text = text.encode("latin-1", "replace").decode("latin-1")
        if kind == "h1":
            pdf.set_font("Helvetica", "B", 15)
            cell(9, safe_text, ln_before=4)
        elif kind == "h2":
            pdf.set_font("Helvetica", "B", 12)
            cell(8, safe_text, ln_before=3)
        elif kind == "citation":
            pdf.set_font("Helvetica", "", 9)
            cell(6, safe_text)
        elif kind == "bullet":
            pdf.set_font("Helvetica", "", 10.5)
            cell(6, f"-  {safe_text}")
        else:
            pdf.set_font("Helvetica", "", 10.5)
            cell(6, safe_text)

    output = pdf.output()
    return bytes(output)


def to_docx_bytes(title: str, report_text: str) -> bytes:
    """Render the report as a .docx document. Returns raw DOCX bytes."""
    from docx import Document
    from docx.shared import Pt

    document = Document()
    document.add_heading(title, level=0)

    for kind, text in _split_blocks(report_text):
        if kind == "h1":
            document.add_heading(text, level=1)
        elif kind == "h2":
            document.add_heading(text, level=2)
        elif kind == "citation":
            p = document.add_paragraph(text)
            p.runs[0].font.size = Pt(9)
        elif kind == "bullet":
            document.add_paragraph(text, style="List Bullet")
        else:
            document.add_paragraph(text)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
