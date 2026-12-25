import math

import pytest
from pydantic import ValidationError

from atlasrag.chunking import chunk_document
from atlasrag.config import Settings
from atlasrag.embeddings import DIMENSIONS, EmbeddingFailure, HashingEmbedder, validate_vector
from atlasrag.parsing import ParseFailure, Segment


def test_fixed_chunks_preserve_offsets_and_overlap() -> None:
    text = "one two red four پنج six"
    segment = Segment(text, page=2, section="Example")
    chunks = chunk_document((segment, segment), size=4, overlap=1, strategy="fixed")
    assert [chunk.text for chunk in chunks] == ["one two red four", "four پنج six"]
    assert all(chunk.text == text[chunk.start : chunk.end] for chunk in chunks)
    assert all((chunk.page, chunk.section, chunk.segment) == (2, "Example", 0) for chunk in chunks)


def test_structure_chunks_stop_at_paragraph_boundary() -> None:
    source = (Segment("one two three\n\nfour five six seven"),)
    fixed = chunk_document(source, size=5, overlap=0, strategy="fixed")
    structured = chunk_document(source, size=5, overlap=0, strategy="structure")
    assert fixed[0].text.endswith("four")
    assert structured[0].text == "one two three"
    with pytest.raises(ParseFailure, match="single source word"):
        chunk_document((Segment("x" * 100),), size=5, overlap=0, strategy="fixed")
    with pytest.raises(ValidationError, match="overlap"):
        Settings(chunk_tokens=40, chunk_overlap=40)


def test_local_hash_vectors_are_stable_and_validated() -> None:
    embedder = HashingEmbedder()
    query = embedder.embed_query("Hello اطلس")
    assert query == embedder.embed_documents(["Hello اطلس"])[0]
    assert validate_vector(query) == query
    for vector in ([math.nan] * DIMENSIONS, [0.0] * DIMENSIONS, [1.0]):
        with pytest.raises(EmbeddingFailure):
            validate_vector(vector)
