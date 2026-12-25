from io import BytesIO

import pytest
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from atlasrag.parsing import ParseFailure, Parsers, normalize


def test_text_and_markdown_preserve_boundaries() -> None:
    parsers = Parsers(1000, 5)
    text = parsers.parse(BytesIO(" نخست\r\n\r\nSecond  line".encode()), "txt")
    assert text.segments[0].text == "نخست\n\nSecond line"
    assert normalize("e\u0301 \t\r\n\r\n") == "é"
    markdown = parsers.parse(BytesIO(b"# Title\nFirst paragraph\n\n## Next\nSecond"), "md")
    assert [segment.section for segment in markdown.segments] == ["Title", "Next"]
    assert markdown.segments[1].text.endswith("Second")


def test_docx_preserves_heading_and_order() -> None:
    document = Document()
    document.add_heading("Heading one", level=1)
    document.add_paragraph("First ordered paragraph.")
    document.add_heading("Heading two", level=2)
    document.add_paragraph("Second ordered paragraph.")
    content = BytesIO()
    document.save(content)
    content.seek(0)
    parsed = Parsers(1000, 5).parse(content, "docx")
    assert [segment.section for segment in parsed.segments] == ["Heading one", "Heading two"]
    assert parsed.segments[0].text == "Heading one\n\nFirst ordered paragraph."


def pdf_with_text() -> BytesIO:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    page = writer.add_blank_page(width=200, height=200)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 30 50 Td (Source on page two) Tj ET")
    page.replace_contents(stream)
    content = BytesIO()
    writer.write(content)
    content.seek(0)
    return content


def test_pdf_preserves_page_and_reports_empty_page() -> None:
    parsed = Parsers(1000, 5).parse(pdf_with_text(), "pdf")
    assert parsed.page_count == 2
    assert parsed.segments[0].page == 2
    assert "Source on page two" in parsed.segments[0].text
    assert parsed.warnings == ("some_pages_have_no_text",)


def test_parser_reports_corrupt_scanned_encrypted_and_extraction_limit() -> None:
    parsers = Parsers(1000, 5)
    for stream, extension, code in (
        (BytesIO(b"%PDF-1.7\n"), "pdf", "invalid_pdf"),
        (BytesIO(b" " * 1001), "txt", "extraction_limit"),
    ):
        with pytest.raises(ParseFailure) as caught:
            parsers.parse(stream, extension)
        assert caught.value.code == code
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    for encrypted, code in ((False, "no_text"), (True, "encrypted_pdf")):
        if encrypted:
            writer.encrypt("testing")
        output = BytesIO()
        writer.write(output)
        output.seek(0)
        with pytest.raises(ParseFailure) as caught:
            parsers.parse(output, "pdf")
        assert caught.value.code == code
