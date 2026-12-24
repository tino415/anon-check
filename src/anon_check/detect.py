import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from anon_check.models import Model
from anon_check.rules import find_rule_spans
from anon_check.spans import Span, merge

CHUNK_CHARS = 800
OVERLAP_CHARS = 100
BATCH_SIZE = 8
WHITESPACE = re.compile(r"\s")
TYPES_WRITTEN_WITH_DIGITS = frozenset({"IBAN", "PHONE", "ID_NUMBER"})
FIELD_NAME = re.compile(r'"[\w.:-]+\\*"\s*:|</?[\w.:-]+(?=[\s/>])|\b(?i:iban)\b')


@dataclass(frozen=True)
class Cell:
    text: str
    header: str | None


@dataclass(frozen=True)
class Chunk:
    cell: int
    start: int
    text: str


def find_in_text(text: str, model: Model, types: frozenset[str] | None = None) -> list[Span]:
    return find_in_cells([Cell(text, None)], model, types)[0]


def find_in_cells(cells: Sequence[Cell], model: Model, types: frozenset[str] | None = None) -> list[list[Span]]:
    chunks = [Chunk(i, start, text) for i, cell in enumerate(cells) for start, text in split_into_chunks(cell.text)]
    inputs = [model_input(cells[c.cell].header, c.text) for c in chunks]
    found = find_once_each(model, inputs)
    model_spans: list[list[Span]] = [[] for _ in cells]
    for chunk, text in zip(chunks, inputs):
        context = len(text) - len(chunk.text)
        model_spans[chunk.cell] += [span.shifted(chunk.start) for span in inside_cell(found[text], context)]
    return [
        merge(
            cell.text,
            of_types(find_rule_spans(cell.text), types),
            of_types(without_field_names(cell.text, spans), types),
        )
        for cell, spans in zip(cells, model_spans)
    ]


def of_types(spans: list[Span], types: frozenset[str] | None) -> list[Span]:
    return spans if types is None else [span for span in spans if span.type in types]


def without_field_names(text: str, spans: list[Span]) -> list[Span]:
    names = [match.span() for match in FIELD_NAME.finditer(text)]
    return [
        span
        for span in spans
        if written_as_its_type(text, span) or not any(start <= span.start and span.end <= end for start, end in names)
    ]


def written_as_its_type(text: str, span: Span) -> bool:
    return span.type not in TYPES_WRITTEN_WITH_DIGITS or has_a_digit(text[span.start : span.end])


def has_a_digit(value: str) -> bool:
    return any(character.isdigit() for character in value)


def find_once_each(model: Model, texts: Sequence[str]) -> dict[str, list[Span]]:
    distinct = list(dict.fromkeys(texts))
    return dict(zip(distinct, find_in_batches(model, distinct)))


def model_input(header: str | None, text: str) -> str:
    return text if header is None else f"{header}: {text}"


def inside_cell(spans: list[Span], context: int) -> list[Span]:
    return [replace(span, start=max(span.start, context)).shifted(-context) for span in spans if span.end > context]


def find_in_batches(model: Model, texts: Sequence[str]) -> list[list[Span]]:
    return [
        spans
        for batch_start in range(0, len(texts), BATCH_SIZE)
        for spans in model.find(texts[batch_start : batch_start + BATCH_SIZE])
    ]


def split_into_chunks(text: str) -> list[tuple[int, str]]:
    chunks = []
    start = end = 0
    while end < len(text):
        start = overlap_start(text, start, end)
        end = chunk_end(text, start, end)
        chunks.append((start, text[start:end]))
    return chunks


def overlap_start(text: str, previous_start: int, previous_end: int) -> int:
    if previous_end == 0:
        return 0
    space = WHITESPACE.search(text, max(previous_start + 1, previous_end - OVERLAP_CHARS), previous_end)
    return space.end() if space else previous_end


def chunk_end(text: str, start: int, previous_end: int) -> int:
    limit = start + CHUNK_CHARS
    if limit >= len(text):
        return len(text)
    for separator in ("\n", " "):
        cut = text.rfind(separator, max(start, previous_end), limit)
        if cut > start:
            return cut + 1
    return limit
