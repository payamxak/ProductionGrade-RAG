import re
import unicodedata
from dataclasses import dataclass
from io import TextIOWrapper
from pathlib import PurePosixPath
from typing import BinaryIO
from zipfile import BadZipFile, ZipFile

from atlasrag.api.errors import ApiError

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CONTENT_TYPES = {
    "pdf": frozenset({"application/pdf"}),
    "docx": frozenset({DOCX}),
    "txt": frozenset({"text/plain"}),
    "md": frozenset({"text/markdown", "text/plain", "text/x-markdown"}),
    "markdown": frozenset({"text/markdown", "text/plain", "text/x-markdown"}),
}
BINARY_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")


@dataclass(frozen=True)
class FileIdentity:
    original: str
    safe: str
    extension: str
    mime: str


def identify_file(filename: str | None, content_type: str | None) -> FileIdentity:
    original = unicodedata.normalize("NFC", filename or "")
    if (
        not original
        or len(original) > 255
        or any(unicodedata.category(char).startswith("C") for char in original)
    ):
        raise ApiError(422, "invalid_filename", "Provide a valid display filename.")
    leaf = original.replace("\\", "/").rsplit("/", 1)[-1]
    suffix = PurePosixPath(leaf).suffix.lower().removeprefix(".")
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if suffix not in CONTENT_TYPES or mime not in CONTENT_TYPES[suffix]:
        raise ApiError(
            415, "unsupported_file", "Use PDF, DOCX, TXT, or Markdown with matching MIME."
        )
    stem = re.sub(r"[^0-9A-Za-z_-]+", "-", PurePosixPath(leaf).stem).strip("-_")
    return FileIdentity(original, f"{stem[:100] or 'document'}.{suffix}", suffix, mime)


def invalid_content() -> ApiError:
    return ApiError(422, "invalid_file", "File content does not match a supported format.")


def check_docx(stream: BinaryIO) -> None:
    with ZipFile(stream) as archive:
        members = archive.infolist()
        names = {member.filename for member in members}
        if (
            len(members) > 1500
            or len(members) != len(names)
            or not {"[Content_Types].xml", "word/document.xml"} <= names
            or sum(member.file_size for member in members) > 64 * 1024**2
            or any(
                member.flag_bits & 0x1
                or member.file_size > 12 * 1024**2
                or member.filename.lower().endswith(("vbaproject.bin", ".exe"))
                or member.filename.lower().startswith("word/embeddings/")
                for member in members
            )
        ):
            raise invalid_content()


def check_content(stream: BinaryIO, extension: str, size: int) -> None:
    if not size:
        raise invalid_content()
    signature = stream.read(8)
    stream.seek(0)
    if extension == "pdf":
        if not re.match(rb"%PDF-[12]\.[0-9]", signature):
            raise invalid_content()
    elif extension == "docx":
        if not signature.startswith(b"PK\x03\x04"):
            raise invalid_content()
        try:
            check_docx(stream)
        except (BadZipFile, OSError, ValueError) as exc:
            raise invalid_content() from exc
    else:
        wrapper = TextIOWrapper(stream, encoding="utf-8-sig")
        try:
            nonempty = False
            while block := wrapper.read(64 * 1024):
                if BINARY_CONTROL.search(block):
                    raise invalid_content()
                nonempty = nonempty or bool(block.strip())
            if not nonempty:
                raise invalid_content()
        except UnicodeError as exc:
            raise invalid_content() from exc
        finally:
            wrapper.detach()
