import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from atlasrag.config import Settings
from atlasrag.parsing import ParsedDocument, ParseFailure, Parsers, Segment
from atlasrag.storage import FileStorage

ALLOWED_ENV = frozenset({"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"})


class ChildSegment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str
    page: int | None
    section: str | None


class ChildExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    segments: list[ChildSegment] = Field(min_length=1, max_length=20_000)
    parser_name: str = Field(max_length=50)
    parser_version: str = Field(max_length=40)
    page_count: int | None
    char_count: int = Field(ge=1)
    warnings: list[str] = Field(max_length=10)


ERRORS = {
    "encrypted_pdf": "Encrypted PDFs are not supported.",
    "extraction_limit": "Extracted content exceeds the document limits.",
    "invalid_docx": "DOCX could not be read.",
    "invalid_pdf": "PDF could not be read.",
    "invalid_text": "Document is not valid UTF-8.",
    "no_text": "No extractable text was found. Scanned PDFs require OCR.",
    "unsupported_file": "No parser is available for this document.",
}


def parse_original(
    storage: FileStorage,
    key: str,
    extension: str,
    settings: Settings,
) -> ParsedDocument:
    filtered = {name: value for name, value in os.environ.items() if name.upper() in ALLOWED_ENV}
    args = [
        sys.executable,
        "-m",
        "atlasrag.parser_process",
        extension,
        str(settings.max_extracted_chars),
        str(settings.max_pdf_pages),
        str(settings.parser_memory_mb),
    ]
    creation_flags = 0
    if sys.platform == "win32":
        creation_flags = subprocess.CREATE_NO_WINDOW
    with storage.materialize_for_parser(key) as source:
        try:
            result = subprocess.run(
                args,
                stdin=source,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=settings.parser_timeout_seconds,
                check=False,
                env=filtered,
                creationflags=creation_flags,
                cwd=str(Path(sys.executable).resolve().parent),
            )
        except subprocess.TimeoutExpired:
            raise ParseFailure(
                "parser_timeout", "Document parsing exceeded its time limit."
            ) from None
    if result.returncode == 2:
        code = result.stdout[:64].decode("ascii", errors="ignore").strip()
        raise ParseFailure(
            code if code in ERRORS else "parser_error",
            ERRORS.get(code, "Document could not be parsed."),
        )
    if result.returncode != 0 or len(result.stdout) > 14 * settings.max_extracted_chars + 5_000_000:
        raise ParseFailure("parser_error", "Document could not be parsed within resource limits.")
    try:
        extracted = ChildExtraction.model_validate_json(result.stdout)
    except ValidationError:
        raise ParseFailure("parser_error", "Document could not be parsed.") from None
    if sum(len(segment.text) for segment in extracted.segments) != extracted.char_count:
        raise ParseFailure("parser_error", "Document extraction was incomplete.")
    if extracted.char_count > settings.max_extracted_chars:
        raise ParseFailure("extraction_limit", ERRORS["extraction_limit"])
    return ParsedDocument(
        tuple(Segment(item.text, item.page, item.section) for item in extracted.segments),
        extracted.parser_name,
        extracted.parser_version,
        extracted.page_count,
        extracted.char_count,
        tuple(extracted.warnings),
    )


def apply_address_space_limit(megabytes: int) -> None:
    if sys.platform.startswith("linux"):
        import resource

        limit = megabytes * 1024**2
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def main() -> None:
    extension, chars, pages, memory = sys.argv[1:]
    apply_address_space_limit(int(memory))
    try:
        extraction = Parsers(int(chars), int(pages)).parse(sys.stdin.buffer, extension)
    except ParseFailure as exc:
        print(exc.code)
        raise SystemExit(2) from None
    print(json.dumps(asdict(extraction), ensure_ascii=True))


if __name__ == "__main__":
    main()
