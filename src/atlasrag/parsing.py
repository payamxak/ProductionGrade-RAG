import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from importlib.metadata import version
from io import TextIOWrapper
from typing import BinaryIO, Protocol
from zipfile import BadZipFile

from docx import Document as open_docx
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from atlasrag.api.errors import ApiError
from atlasrag.file_validation import check_docx

HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)\s*#*\s*$")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class ParseFailure(ValueError):
    def __init__(self, code: str, safe_message: str) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message


@dataclass(frozen=True)
class Segment:
    text: str
    page: int | None = None
    section: str | None = None


@dataclass(frozen=True)
class ParsedDocument:
    segments: tuple[Segment, ...]
    parser_name: str
    parser_version: str
    page_count: int | None
    char_count: int
    warnings: tuple[str, ...] = ()


class Parser(Protocol):
    def supports(self, extension: str) -> bool: ...
    def parse(self, stream: BinaryIO, extension: str) -> ParsedDocument: ...


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFC", text)
    return re.sub(
        r"\n{3,}",
        "\n\n",
        "\n".join(
            re.sub(r"[ \t]+", " ", CONTROL.sub("", line)).strip() for line in text.split("\n")
        ),
    ).strip()


def bounded_document(
    entries: Iterable[Segment],
    *,
    name: str,
    parser_version: str,
    char_limit: int,
    page_count: int | None = None,
    warnings: tuple[str, ...] = (),
) -> ParsedDocument:
    segments: list[Segment] = []
    count = 0
    for entry in entries:
        text = normalize(entry.text)
        if not text:
            continue
        count += len(text)
        if count > char_limit or len(segments) >= 20_000:
            raise ParseFailure("extraction_limit", "Extracted content exceeds the document limits.")
        segments.append(Segment(text, entry.page, entry.section))
    if not segments:
        raise ParseFailure("no_text", "No extractable text was found. Scanned PDFs require OCR.")
    return ParsedDocument(tuple(segments), name, parser_version, page_count, count, warnings)


class PlainTextParser:
    def __init__(self, char_limit: int) -> None:
        self.char_limit = char_limit

    def supports(self, extension: str) -> bool:
        return extension in {"txt", "md", "markdown"}

    def parse(self, stream: BinaryIO, extension: str) -> ParsedDocument:
        wrapper = TextIOWrapper(stream, encoding="utf-8-sig")
        try:
            text = wrapper.read(self.char_limit + 1)
        except UnicodeError as exc:
            raise ParseFailure("invalid_text", "Document is not valid UTF-8.") from exc
        finally:
            wrapper.detach()
        if len(text) > self.char_limit:
            raise ParseFailure("extraction_limit", "Extracted content exceeds the document limits.")
        return bounded_document(
            self.sections(text, extension != "txt"),
            name="markdown" if extension != "txt" else "text",
            parser_version="1",
            char_limit=self.char_limit,
        )

    @staticmethod
    def sections(text: str, markdown: bool) -> Iterator[Segment]:
        title = None
        lines: list[str] = []
        fence = None
        for line in text.splitlines():
            stripped = line.lstrip()
            if markdown and stripped.startswith(("```", "~~~")):
                marker = stripped[:3]
                if fence is None:
                    fence = marker
                elif fence == marker:
                    fence = None
            heading = HEADING.match(line) if markdown and fence is None else None
            if heading:
                if lines:
                    yield Segment("\n".join(lines), section=title)
                title = normalize(heading[1])[:240]
                lines = [line]
            else:
                lines.append(line)
        if lines:
            yield Segment("\n".join(lines), section=title)


class PdfParser:
    def __init__(self, char_limit: int, page_limit: int) -> None:
        self.char_limit = char_limit
        self.page_limit = page_limit

    def supports(self, extension: str) -> bool:
        return extension == "pdf"

    def parse(self, stream: BinaryIO, extension: str) -> ParsedDocument:
        try:
            reader = PdfReader(stream)
            if reader.is_encrypted:
                raise ParseFailure("encrypted_pdf", "Encrypted PDFs are not supported.")
            pages = len(reader.pages)
            if pages > self.page_limit:
                raise ParseFailure("extraction_limit", "PDF exceeds the configured page limit.")
            parsed = bounded_document(
                (
                    Segment(page.extract_text() or "", page=number)
                    for number, page in enumerate(reader.pages, start=1)
                ),
                name="pypdf",
                parser_version=version("pypdf"),
                char_limit=self.char_limit,
                page_count=pages,
            )
            if len(parsed.segments) != pages:
                return ParsedDocument(
                    parsed.segments,
                    parsed.parser_name,
                    parsed.parser_version,
                    pages,
                    parsed.char_count,
                    ("some_pages_have_no_text",),
                )
            return parsed
        except ParseFailure:
            raise
        except (PdfReadError, ValueError, KeyError, TypeError, RecursionError, IndexError) as exc:
            raise ParseFailure("invalid_pdf", "PDF could not be read.") from exc


class DocxParser:
    def __init__(self, char_limit: int) -> None:
        self.char_limit = char_limit

    def supports(self, extension: str) -> bool:
        return extension == "docx"

    def parse(self, stream: BinaryIO, extension: str) -> ParsedDocument:
        try:
            check_docx(stream)
            stream.seek(0)
            document = open_docx(stream)
            sections = []
            title = None
            body: list[str] = []
            for paragraph in document.paragraphs:
                if paragraph.style and paragraph.style.name.startswith(("Heading", "Title")):
                    if body:
                        sections.append(Segment("\n\n".join(body), section=title))
                    title = normalize(paragraph.text)[:240] or None
                    body = []
                body.append(paragraph.text)
            if body:
                sections.append(Segment("\n\n".join(body), section=title))
            return bounded_document(
                sections,
                name="python-docx",
                parser_version=version("python-docx"),
                char_limit=self.char_limit,
                warnings=("tables_not_extracted",) if document.tables else (),
            )
        except ParseFailure:
            raise
        except (ApiError, BadZipFile, ValueError, KeyError, TypeError, RuntimeError) as exc:
            raise ParseFailure("invalid_docx", "DOCX could not be read.") from exc


class Parsers:
    def __init__(self, char_limit: int, pdf_limit: int) -> None:
        self.adapters: tuple[Parser, ...] = (
            PlainTextParser(char_limit),
            PdfParser(char_limit, pdf_limit),
            DocxParser(char_limit),
        )

    def parse(self, stream: BinaryIO, extension: str) -> ParsedDocument:
        for parser in self.adapters:
            if parser.supports(extension):
                return parser.parse(stream, extension)
        raise ParseFailure("unsupported_file", "No parser is available for this document.")
