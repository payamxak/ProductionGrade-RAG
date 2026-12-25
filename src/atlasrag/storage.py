import os
import re
import tempfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO, Protocol

BLOCK_SIZE = 64 * 1024
KEY_PATTERN = re.compile(r"[0-9a-f]{32}/[0-9a-f]{32}\Z")


class FileTooLarge(ValueError):
    pass


@dataclass(frozen=True)
class StoredObject:
    size: int
    sha256: str


class FileStorage(Protocol):
    def save(self, stream: BinaryIO, key: str, *, limit: int) -> StoredObject: ...
    def open(self, key: str) -> BinaryIO: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def size(self, key: str) -> int: ...
    def materialize_for_parser(self, key: str) -> BinaryIO: ...


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        if not KEY_PATTERN.fullmatch(key):
            raise ValueError("Invalid storage key")
        resolved = (self.root / key).resolve()
        if not resolved.is_relative_to(self.root) or resolved != self.root / key:
            raise ValueError("Invalid storage path")
        return resolved

    def save(self, stream: BinaryIO, key: str, *, limit: int) -> StoredObject:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        digest = sha256()
        size = 0
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as output:
                temporary = Path(output.name)
                while block := stream.read(BLOCK_SIZE):
                    size += len(block)
                    if size > limit:
                        raise FileTooLarge
                    digest.update(block)
                    output.write(block)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return StoredObject(size, digest.hexdigest())

    def open(self, key: str) -> BinaryIO:
        return self._path(key).open("rb")

    def materialize_for_parser(self, key: str) -> BinaryIO:
        return self.open(key)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def size(self, key: str) -> int:
        return self._path(key).stat().st_size
