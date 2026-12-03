from collections import Counter
from dataclasses import dataclass

from anon_check.spans import Span


@dataclass(frozen=True)
class ColumnCell:
    column: int
    text: str
    spans: list[Span]


def apply_majority_rule(cells: list[ColumnCell]) -> list[list[Span]]:
    majority = majority_types(cells)
    return [
        [Span(0, len(cell.text), majority[cell.column], 1.0)] if cell.column in majority else cell.spans
        for cell in cells
    ]


def majority_types(cells: list[ColumnCell]) -> dict[int, str]:
    filled = Counter(cell.column for cell in cells)
    found = Counter((cell.column, type) for cell in cells for type in {span.type for span in cell.spans})
    majority: dict[int, str] = {}
    for (column, type), count in found.most_common():
        if count * 2 > filled[column]:
            majority.setdefault(column, type)
    return majority
