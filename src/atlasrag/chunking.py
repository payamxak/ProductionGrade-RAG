import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from atlasrag.parsing import ParseFailure, Segment

CHUNKER_VERSION = "1"
WORDS = re.compile(r"\S+")
BREAKS = re.compile(r"\n{2,}")


def word_cost(word: str) -> int:
    return max(1, (len(word.encode("utf-8")) + 3) // 4)


def estimate_tokens(text: str) -> int:
    return sum(word_cost(word.group()) for word in WORDS.finditer(text))


@dataclass(frozen=True)
class ChunkText:
    text: str
    tokens: int
    page: int | None
    section: str | None
    segment: int
    start: int
    end: int
    digest: str


def chunk_document(
    segments: tuple[Segment, ...],
    *,
    size: int,
    overlap: int,
    strategy: Literal["fixed", "structure"],
) -> list[ChunkText]:
    output: list[ChunkText] = []
    seen: set[str] = set()
    for segment_index, segment in enumerate(segments):
        words = list(WORDS.finditer(segment.text))
        costs = [word_cost(word.group()) for word in words]
        first = 0
        while first < len(words):
            end, tokens, paragraph_end, paragraph_tokens = first, 0, first, 0
            while end < len(words) and tokens + costs[end] <= size:
                tokens += costs[end]
                end += 1
                if end < len(words) and BREAKS.search(
                    segment.text, words[end - 1].end(), words[end].start()
                ):
                    paragraph_end, paragraph_tokens = end, tokens
            if end == first:
                raise ParseFailure("word_limit", "A single source word exceeds the chunk size.")
            if (
                strategy == "structure"
                and end < len(words)
                and paragraph_tokens >= max(size // 2, overlap + 1)
            ):
                end, tokens = paragraph_end, paragraph_tokens
            start_offset, end_offset = words[first].start(), words[end - 1].end()
            text = segment.text[start_offset:end_offset]
            digest = sha256(text.encode("utf-8")).hexdigest()
            if digest not in seen:
                seen.add(digest)
                output.append(
                    ChunkText(
                        text,
                        tokens,
                        segment.page,
                        segment.section,
                        segment_index,
                        start_offset,
                        end_offset,
                        digest,
                    )
                )
            if end == len(words):
                break
            next_first, repeated = end, 0
            while next_first > first + 1 and repeated + costs[next_first - 1] <= overlap:
                next_first -= 1
                repeated += costs[next_first]
            first = next_first
    return output
