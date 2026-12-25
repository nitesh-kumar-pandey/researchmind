from export import to_docx_bytes, to_pdf_bytes

REPORT = "# Introduction\n\nA useful report.\n\n# Sources\n\n[1] Example — https://example.com"


def test_pdf_export_returns_pdf_bytes():
    pdf = to_pdf_bytes("Example Report", REPORT)
    assert pdf.startswith(b"%PDF")


def test_docx_export_returns_docx_bytes():
    docx = to_docx_bytes("Example Report", REPORT)
    assert docx.startswith(b"PK")
