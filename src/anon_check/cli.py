import argparse
import io
import json
import sys
from typing import BinaryIO, TextIO

from anon_check.columns import ColumnCell, apply_majority_rule
from anon_check.detect import Cell, find_in_cells, find_in_text
from anon_check.mask import Masker, outside_tokens
from anon_check.models import GLINER_LABELS, TOKEN_CLASSIFIER_TYPES, Model, load_model_from_env
from anon_check.rules import RULES
from anon_check.spans import Span
from anon_check.table import Position, Table, parse_table
from anon_check.workbook import Name, NotAWorkbook, Refused, Text, Workbook

CLEAN, FOUND, ERROR = 0, 1, 2
KNOWN_TYPES = frozenset(GLINER_LABELS.values()) | TOKEN_CLASSIFIER_TYPES | {rule.type for rule in RULES}


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(argv)
    if errors := argument_errors(args):
        for error in errors:
            fail(error)
        return ERROR
    stdin = sys.stdin.buffer.read()
    if args.xlsx:
        return run_guarded(lambda: run_on_workbook(args, stdin, load_model_from_env(), sys.stdout.buffer))
    try:
        text = stdin.decode("utf-8-sig")
    except UnicodeDecodeError:
        return fail("stdin is not UTF-8")
    return run_guarded(lambda: run(args, text, load_model_from_env(), sys.stdout))


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="anon-check", description="Report personal data in stdin by position, or mask it with typed tokens."
    )
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    parser.add_argument("--mask", action="store_true", help="print stdin with each finding replaced by a token")
    parser.add_argument("--csv", action="store_true", help="read stdin as CSV with a header row")
    parser.add_argument("--delimiter", choices=[",", ";"], help="CSV delimiter, read from the header row by default")
    parser.add_argument("--xlsx", action="store_true", help="read stdin as an Excel workbook with a header row per sheet")
    parser.add_argument("--only", type=types_list, help="report and mask only these types, separated by commas")
    return parser.parse_args(argv)


def types_list(value: str) -> frozenset[str]:
    return frozenset(type.strip() for type in value.split(","))


def argument_errors(args: argparse.Namespace) -> list[str]:
    errors = [f"unknown type {type}" for type in sorted((args.only or frozenset()) - KNOWN_TYPES)]
    if args.xlsx and (args.csv or args.delimiter):
        errors.append("--xlsx cannot be used with --csv or --delimiter")
    return errors


def run_guarded(run_command) -> int:
    try:
        return run_command()
    except Exception as error:
        return fail(f"failed with {type(error).__name__}")


def run(args: argparse.Namespace, text: str, model: Model, out: TextIO) -> int:
    if args.csv:
        return run_on_table(args, parse_table(text, args.delimiter), model, out)
    return run_on_text(args, text, model, out)


def run_on_text(args: argparse.Namespace, text: str, model: Model, out: TextIO) -> int:
    spans = find_in_text(text, model, args.only)
    if args.mask:
        return write_masked_text(text, spans, model, args.only, out)
    return report([text_finding(text, span) for span in spans], args.json, out)


def run_on_table(args: argparse.Namespace, table: Table, model: Model, out: TextIO) -> int:
    cells = table.cells()
    found = find_in_cells([cell for _, cell in cells], model, args.only)
    if args.mask:
        return write_masked_table(table, found, model, args.only, out)
    flagged_headers = {position.column for (position, _), spans in zip(cells, found) if position.row == 1 and spans}
    findings = [
        cell_finding(position, span, printable_header(position, flagged_headers))
        for (position, _), spans in zip(cells, found)
        for span in spans
    ]
    return report(findings, args.json, out)


def run_on_workbook(args: argparse.Namespace, data: bytes, model: Model, out: BinaryIO) -> int:
    try:
        workbook = Workbook.read(data)
    except NotAWorkbook:
        return fail("stdin is not an xlsx workbook")
    except Refused as refused:
        for line in refused.lines:
            fail(line)
        return ERROR
    names_found = names_with_findings(workbook.names, model, args.only)
    found = find_in_cells([text_cell(text) for text in workbook.texts], model, args.only)
    if args.mask:
        return FOUND if names_found else write_masked_workbook(workbook, found, model, args.only, out)
    text_out = io.StringIO()
    status = report(workbook_findings(workbook.texts, found), args.json, text_out)
    out.write(text_out.getvalue().encode())
    return FOUND if names_found else status


def names_with_findings(names: list[Name], model: Model, types: frozenset[str] | None) -> bool:
    found = find_in_cells([Cell(name.text, None) for name in names], model, types)
    for name, spans in zip(names, found):
        for span in spans:
            fail(f"{name.label} has {span.type}")
    return any(found)


def text_cell(text: Text) -> Cell:
    return Cell(text.text, text.header)


def printable_header(position: Position, flagged_headers: set[int]) -> str | None:
    return None if position.row == 1 or position.column in flagged_headers else position.header


def write_masked_text(text: str, spans: list[Span], model: Model, types: frozenset[str] | None, out: TextIO) -> int:
    masked, token_spans = Masker().mask(text, spans)
    left = outside_tokens(find_in_text(masked, model, types), token_spans)
    if left:
        return fail(f"--mask output still has {len(left)} findings", FOUND)
    out.write(masked)
    return CLEAN


def write_masked_table(
    table: Table, found: list[list[Span]], model: Model, types: frozenset[str] | None, out: TextIO
) -> int:
    masker = Masker()
    masked_cells = [masker.mask(cell.text, spans) for (_, cell), spans in zip(table.cells(), found)]
    masked = table.with_cells([text for text, _ in masked_cells]).write()
    reparsed = [cell for _, cell in parse_table(masked, table.delimiter).cells()]
    if len(reparsed) != len(masked_cells):
        return fail("--mask output does not read back as the same cells")
    rechecked = find_in_cells(reparsed, model, types)
    left = [span for (_, tokens), spans in zip(masked_cells, rechecked) for span in outside_tokens(spans, tokens)]
    if left:
        return fail(f"--mask output still has {len(left)} findings", FOUND)
    out.write(masked)
    return CLEAN


def write_masked_workbook(
    workbook: Workbook, found: list[list[Span]], model: Model, types: frozenset[str] | None, out: BinaryIO
) -> int:
    report_kept_headers(workbook.texts, found)
    masker = Masker()
    tokens_by_key: dict[tuple, list[Span]] = {}
    for text, spans in zip(workbook.texts, with_majority_rule(workbook.texts, found)):
        if spans and not text.in_header_row:
            masked, tokens = masker.mask(text.text, spans)
            text.write(masked)
            tokens_by_key[text.key] = tokens
    written = workbook.write()
    rechecked = [text for text in Workbook.read(written).texts if text.key in tokens_by_key]
    if len(rechecked) != len(tokens_by_key):
        return fail("--mask output does not read back as the same cells")
    found_again = find_in_cells([text_cell(text) for text in rechecked], model, types)
    left = [
        span for text, spans in zip(rechecked, found_again) for span in outside_tokens(spans, tokens_by_key[text.key])
    ]
    if left:
        return fail(f"--mask output still has {len(left)} findings", FOUND)
    for notice in workbook.notices:
        fail(notice)
    out.write(written)
    return CLEAN


def report_kept_headers(texts: list[Text], found: list[list[Span]]) -> None:
    for text, spans in zip(texts, found):
        if text.in_header_row:
            for span in spans:
                fail(f"header {location_of(text)} kept, {span.type}")


def with_majority_rule(texts: list[Text], found: list[list[Span]]) -> list[list[Span]]:
    result = list(found)
    for sheet in sorted({text.location.sheet for text in texts}):
        indexes = [i for i, text in enumerate(texts) if text.location.sheet == sheet and text.counts_for_columns]
        cells = [ColumnCell(texts[i].location.column, texts[i].text, found[i]) for i in indexes]
        for i, spans in zip(indexes, apply_majority_rule(cells)):
            result[i] = spans
    return result


def workbook_findings(texts: list[Text], found: list[list[Span]]) -> list[dict]:
    flagged_headers = {
        (text.location.sheet, text.location.column) for text, spans in zip(texts, found) if text.in_header_row and spans
    }
    return [
        workbook_finding(text, span, None if (text.location.sheet, text.location.column) in flagged_headers else text.header)
        for text, spans in zip(texts, found)
        for span in spans
    ]


def workbook_finding(text: Text, span: Span, header: str | None) -> dict:
    return {
        "sheet": text.location.sheet,
        "row": text.location.row,
        "column": text.location.column,
        "header": header,
        "col": span.start + 1,
        **span_fields(span),
    }


def location_of(text: Text) -> str:
    return f"{text.location.sheet}:{text.location.row}:{text.location.column}"


def text_finding(text: str, span: Span) -> dict:
    line_start = text.rfind("\n", 0, span.start) + 1
    return {
        "line": text.count("\n", 0, span.start) + 1,
        "col": span.start - line_start + 1,
        **span_fields(span),
    }


def cell_finding(position: Position, span: Span, header: str | None) -> dict:
    return {
        "row": position.row,
        "column": position.column,
        "header": header,
        "col": span.start + 1,
        **span_fields(span),
    }


def span_fields(span: Span) -> dict:
    return {"len": span.length, "type": span.type, "score": round(span.score, 2)}


def report(findings: list[dict], as_json: bool, out: TextIO) -> int:
    if as_json:
        out.write(json.dumps(findings, ensure_ascii=False) + "\n")
    else:
        out.writelines(finding_line(finding) + "\n" for finding in findings)
    return FOUND if findings else CLEAN


def finding_line(finding: dict) -> str:
    return f"{finding_location(finding)} {finding['len']} {finding['type']} {finding['score']:.2f}"


def finding_location(finding: dict) -> str:
    if "sheet" in finding:
        return f"{finding['sheet']}:{finding['row']}:{finding['column']}:{finding['col']}"
    if "row" in finding:
        return f"{finding['row']}:{finding['column']}:{finding['col']}"
    return f"{finding['line']}:{finding['col']}"


def fail(message: str, code: int = ERROR) -> int:
    print(f"anon-check: {message}", file=sys.stderr)
    return code
