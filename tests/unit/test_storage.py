from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest

from atlasrag.api.errors import ApiError
from atlasrag.file_validation import check_content, identify_file
from atlasrag.storage import FileTooLarge, LocalStorage

KEY = "a" * 32 + "/" + "b" * 32


def test_storage_atomic_cleanup_and_idempotent_delete(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    with pytest.raises(FileTooLarge):
        storage.save(BytesIO(b"too big"), KEY, limit=3)
    assert not storage.exists(KEY)
    assert not any(path.is_file() for path in tmp_path.rglob("*"))
    stored = storage.save(BytesIO(b"bytes"), KEY, limit=5)
    assert (stored.size, stored.sha256) == (5, sha256(b"bytes").hexdigest())
    assert storage.size(KEY) == 5
    with storage.open(KEY) as stream:
        assert stream.read() == b"bytes"
    storage.delete(KEY)
    storage.delete(KEY)
    assert not storage.exists(KEY)


@pytest.mark.parametrize("key", ["../private", "C:/windows/file", "/file", "..\\private"])
def test_store_rejects_path_traversal(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="storage key"):
        LocalStorage(tmp_path).save(BytesIO(b"payload"), key, limit=20)


@pytest.mark.parametrize("data", [b"", b"\x00", b"\xff", b" \n \t"])
def test_text_filename_and_signature_checks(data: bytes) -> None:
    entry = identify_file("../..\\اطلس.txt", "text/plain")
    assert entry.safe == "document.txt"
    with pytest.raises(ApiError) as caught:
        check_content(BytesIO(data), "txt", len(data))
    assert caught.value.code == "invalid_file"
