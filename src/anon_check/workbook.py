import io
import posixpath
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum
from functools import partial

from lxml import etree

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELATIONSHIPS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MARKUP_COMPATIBILITY = "http://schemas.openxmlformats.org/markup-compatibility/2006"
REVISION = "http://schemas.microsoft.com/office/spreadsheetml/2014/revision"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
RELATIONSHIP_ID = f"{{{RELATIONSHIPS}}}id"

CONTENT_TYPES = "[Content_Types].xml"
ROOT_RELATIONSHIPS = "_rels/.rels"
WORKBOOK = "xl/workbook.xml"
WORKBOOK_RELATIONSHIPS = "xl/_rels/workbook.xml.rels"
STYLES = "xl/styles.xml"

COPIED_PARTS = re.compile(r"xl/styles\.xml|xl/theme/[^/]+\.xml|xl/calcChain\.xml")
REMOVED_PARTS = re.compile(r"xl/printerSettings/.+|customXml/.+")
VOCABULARY_TYPES = 'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"'
EMPTY_PROPERTIES = {
    "docProps/core.xml": '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"'
    ' xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"'
    ' xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"/>',
    "docProps/app.xml": '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"'
    f" {VOCABULARY_TYPES}/>",
    "docProps/custom.xml": '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"'
    f" {VOCABULARY_TYPES}/>",
}

KEPT_WORKBOOK_ELEMENTS = {
    "fileVersion", "workbookPr", "workbookProtection", "bookViews", "sheets", "definedNames", "calcPr", "fileRecoveryPr",
}
KEPT_SHEET_ELEMENTS = {
    "sheetPr", "dimension", "sheetViews", "sheetFormatPr", "cols", "sheetCalcPr", "sheetProtection", "mergeCells",
    "phoneticPr", "printOptions", "pageMargins", "rowBreaks", "colBreaks", "ignoredErrors",
}
REMOVED_SHEET_ELEMENTS = {"hyperlinks", "sortState"}
REMOVED_SHEET_RELATIONSHIPS = {"printerSettings", "hyperlink"}
DATA_VALIDATION_TEXTS = ("promptTitle", "prompt", "errorTitle", "error")
DEFINED_NAME_TEXTS = ("comment", "description", "help", "statusBar")
CALC_PR_FOLLOWS = ("sheets", "functionGroups", "externalReferences", "definedNames")

DATE_FORMATS = {14, 15, 16, 17, 22}
FORMAT_LITERALS = re.compile(r'"[^"]*"|\\.|\[[^\]]*\]')
STRING_LITERAL = re.compile(r'"((?:[^"]|"")*)"')
CELL_REFERENCE = re.compile(r"\$?([A-Z]+)\$?(\d+)")

PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, remove_comments=True, remove_pis=True)


def main(name: str) -> str:
    return f"{{{MAIN}}}{name}"


class NotAWorkbook(Exception):
    pass


class Refused(Exception):
    def __init__(self, lines: list[str]):
        super().__init__(f"{len(lines)} unsupported parts or elements")
        self.lines = lines


class Kind(Enum):
    VALUE = "value"
    FORMULA = "formula"
    SETTING = "setting"


@dataclass(frozen=True)
class Location:
    sheet: int
    row: int
    column: int


@dataclass(frozen=True)
class Text:
    key: tuple
    location: Location
    kind: Kind
    text: str
    header: str | None
    write: Callable[[str], None]

    @property
    def in_header_row(self) -> bool:
        return self.kind is not Kind.SETTING and self.location.row == 1

    @property
    def counts_for_columns(self) -> bool:
        return self.kind is Kind.VALUE and self.location.row > 1


@dataclass(frozen=True)
class Name:
    label: str
    text: str


@dataclass(frozen=True)
class Sheet:
    position: int
    part: str
    relationships: str


class Workbook:
    @classmethod
    def read(cls, data: bytes) -> "Workbook":
        try:
            workbook = cls(zipfile.ZipFile(io.BytesIO(data)))
            workbook.load()
        except (zipfile.BadZipFile, KeyError, IndexError, ValueError, AttributeError, etree.XMLSyntaxError) as error:
            raise NotAWorkbook from error
        if workbook.refusals:
            raise Refused(workbook.refusals)
        return workbook

    def __init__(self, archive: zipfile.ZipFile):
        self.archive = archive
        self.part_names = [info.filename for info in archive.infolist() if not info.is_dir()]
        self.trees: dict[str, etree._ElementTree] = {}
        self.changed: set[str] = set()
        self.removed: set[str] = set()
        self.refusals: list[str] = []
        self.notices: list[str] = []
        self.names: list[Name] = []
        self.texts: list[Text] = []
        self.shared: list[etree._Element] = []

    def load(self) -> None:
        self.parse(CONTENT_TYPES)
        self.parse(ROOT_RELATIONSHIPS)
        workbook = self.parse(WORKBOOK)
        self.parse(WORKBOOK_RELATIONSHIPS)
        self.require_main_namespace(WORKBOOK)
        self.sheets = self.read_sheets(workbook)
        self.names += self.defined_names(workbook)
        self.numbers = NumberStyles.read(self.archive, self.part_names, date_1904(workbook))
        self.shared_strings_part = shared_strings_part(self.trees[WORKBOOK_RELATIONSHIPS].getroot())
        self.load_shared_strings()
        self.clean_workbook(workbook)
        for sheet in self.sheets:
            self.load_sheet(sheet)
        self.sort_parts()
        self.drop_references_to_removed_parts()

    def parse(self, name: str) -> etree._Element:
        tree = etree.parse(io.BytesIO(self.archive.read(name)), PARSER)
        if tree.docinfo.doctype:
            self.refusals.append(f"unsupported DOCTYPE in part {name}")
        self.trees[name] = tree
        return tree.getroot()

    def require_main_namespace(self, name: str) -> None:
        if etree.QName(self.trees[name].getroot()).namespace != MAIN:
            self.refusals.append(f"unsupported namespace in part {name}")

    def read_sheets(self, workbook: etree._Element) -> list[Sheet]:
        targets = relationship_targets(self.trees[WORKBOOK_RELATIONSHIPS].getroot(), WORKBOOK)
        sheets = []
        for position, sheet in enumerate(workbook.iterfind(f"{main('sheets')}/{main('sheet')}"), 1):
            part = targets[sheet.get(RELATIONSHIP_ID)]
            sheets.append(Sheet(position, part, relationships_part_of(part)))
            self.names.append(Name(f"sheet name {position}", sheet.get("name", "")))
        return sheets

    def defined_names(self, workbook: etree._Element) -> list[Name]:
        names = []
        for position, defined in enumerate(workbook.iterfind(f"{main('definedNames')}/{main('definedName')}"), 1):
            label = f"defined name {position}"
            names.append(Name(label, defined.get("name", "")))
            names += [Name(f"{label} {attribute}", defined.get(attribute, "")) for attribute in DEFINED_NAME_TEXTS]
            names += [Name(f"{label} formula", literal) for literal in literals_of(defined.text or "")]
        return [name for name in names if name.text.strip()]

    def load_shared_strings(self) -> None:
        self.has_shared_strings = self.shared_strings_part is not None
        if self.has_shared_strings:
            strings = self.parse(self.shared_strings_part)
            drop_phonetic_runs(strings)
            self.shared = strings.findall(main("si"))

    def clean_workbook(self, workbook: etree._Element) -> None:
        for child in list(workbook):
            name = etree.QName(child)
            if (name.namespace, name.localname) == (MARKUP_COMPATIBILITY, "AlternateContent"):
                workbook.remove(child)
            elif (name.namespace, name.localname) == (MAIN, "extLst"):
                workbook.remove(child)
                self.notices.append("removed extLst of the workbook")
            elif not (name.namespace == MAIN and name.localname in KEPT_WORKBOOK_ELEMENTS or name.namespace == REVISION):
                self.refusals.append(f"unsupported element {element_name(child)} in the workbook")
        calculate_on_load(workbook)

    def load_sheet(self, sheet: Sheet) -> None:
        worksheet = self.parse(sheet.part)
        self.require_main_namespace(sheet.part)
        if sheet.relationships in self.part_names:
            self.clean_sheet_relationships(sheet)
        settings = SettingCounter(sheet.position)
        for child in list(worksheet):
            name = etree.QName(child)
            local = name.localname if name.namespace == MAIN else None
            if local in KEPT_SHEET_ELEMENTS:
                continue
            if local in REMOVED_SHEET_ELEMENTS:
                worksheet.remove(child)
            elif local == "extLst":
                worksheet.remove(child)
                self.notices.append(f"removed extLst of sheet {sheet.position}")
            elif local == "pageSetup":
                child.attrib.pop(RELATIONSHIP_ID, None)
            elif local == "autoFilter":
                child[:] = []
            elif local == "sheetData":
                self.texts += self.cell_texts(sheet.position, child)
            elif local == "conditionalFormatting":
                self.texts += conditional_formatting_texts(child, settings)
            elif local == "dataValidations":
                self.texts += data_validation_texts(child, settings)
            elif local == "headerFooter":
                self.texts += header_footer_texts(child, settings)
            else:
                self.refusals.append(f"unsupported element {element_name(child)} in sheet {sheet.position}")

    def clean_sheet_relationships(self, sheet: Sheet) -> None:
        relationships = self.parse(sheet.relationships)
        for relationship in list(relationships):
            kind = relationship.get("Type", "").rsplit("/", 1)[-1]
            if kind in REMOVED_SHEET_RELATIONSHIPS:
                relationships.remove(relationship)
            else:
                self.refusals.append(f"unsupported relationship {kind} in sheet {sheet.position}")
        if len(relationships) == 0:
            self.removed.add(sheet.relationships)

    def cell_texts(self, sheet: int, sheet_data: etree._Element) -> list[Text]:
        drop_phonetic_runs(sheet_data)
        cells = list(cells_of(sheet_data))
        headers = {column: self.value_text(cell) for row, column, cell in cells if row == 1}
        texts = []
        for row, column, cell in cells:
            location = Location(sheet, row, column)
            header = None if row == 1 else (headers.get(column) or None)
            formula = cell.find(main("f"))
            if formula is not None:
                drop_cached_value(cell)
                texts += formula_texts(formula, (sheet, row, column), location, Kind.FORMULA, header)
            elif (text := self.value_text(cell)) and text.strip():
                texts.append(Text((sheet, row, column), location, Kind.VALUE, text, header, self.value_writer(cell)))
        return texts

    def value_text(self, cell: etree._Element) -> str | None:
        type = cell.get("t", "n")
        if cell.find(main("f")) is not None:
            return None
        if type == "inlineStr":
            inline = cell.find(main("is"))
            return None if inline is None else string_text(inline)
        value = cell.find(main("v"))
        if value is None or value.text is None:
            return None
        if type == "s":
            return string_text(self.shared[int(value.text)])
        if type in ("str", "d"):
            return value.text
        if type == "n":
            return self.numbers.text(value.text, int(cell.get("s", "0")))
        return None

    def value_writer(self, cell: etree._Element) -> Callable[[str], None]:
        type = cell.get("t", "n")
        if type == "inlineStr":
            return partial(set_inline_string, cell)
        if type == "str":
            return partial(set_value, cell)
        return partial(self.set_string, cell)

    def set_string(self, cell: etree._Element, text: str) -> None:
        if not self.has_shared_strings:
            set_inline_string(cell, text)
            return
        strings = self.trees[self.shared_strings_part].getroot()
        shared = etree.SubElement(strings, main("si"))
        set_text(etree.SubElement(shared, main("t")), text)
        self.shared.append(shared)
        cell.set("t", "s")
        set_value(cell, str(len(self.shared) - 1))

    def sort_parts(self) -> None:
        for name in self.part_names:
            if name in self.trees or COPIED_PARTS.fullmatch(name) or name in EMPTY_PROPERTIES:
                continue
            if REMOVED_PARTS.fullmatch(name):
                self.removed.add(name)
            else:
                self.refusals.append(f"unsupported part {name}")

    def drop_references_to_removed_parts(self) -> None:
        for relationships, source in ((ROOT_RELATIONSHIPS, ""), (WORKBOOK_RELATIONSHIPS, WORKBOOK)):
            root = self.trees[relationships].getroot()
            for relationship in list(root):
                if relationship.get("TargetMode") != "External" and resolve(source, relationship.get("Target", "")) in self.removed:
                    root.remove(relationship)
                    self.changed.add(relationships)
        types = self.trees[CONTENT_TYPES].getroot()
        extensions = {posixpath.splitext(name)[1][1:].lower() for name in self.part_names if name not in self.removed}
        for content_type in list(types):
            removed_part = content_type.get("PartName", "").removeprefix("/") in self.removed
            unused_extension = content_type.get("Extension") is not None and content_type.get("Extension").lower() not in extensions
            if removed_part or unused_extension:
                types.remove(content_type)
                self.changed.add(CONTENT_TYPES)

    def write(self) -> bytes:
        if self.has_shared_strings:
            self.renumber_shared_strings()
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as written:
            for info in self.archive.infolist():
                if info.is_dir() or info.filename in self.removed:
                    continue
                part = zipfile.ZipInfo(info.filename, info.date_time)
                part.compress_type = info.compress_type
                written.writestr(part, self.part_bytes(info.filename))
        return out.getvalue()

    def part_bytes(self, name: str) -> bytes:
        if name in EMPTY_PROPERTIES:
            return xml_declaration() + EMPTY_PROPERTIES[name].encode()
        if name in self.trees and (name in self.changed or name not in (CONTENT_TYPES, ROOT_RELATIONSHIPS, WORKBOOK_RELATIONSHIPS)):
            return etree.tostring(self.trees[name], xml_declaration=True, encoding="UTF-8", standalone=True)
        return self.archive.read(name)

    def renumber_shared_strings(self) -> None:
        used: dict[int, int] = {}
        string_cells = [
            cell for sheet in self.sheets for cell in self.trees[sheet.part].iter(main("c")) if cell.get("t") == "s"
        ]
        for cell in string_cells:
            value = cell.find(main("v"))
            value.text = str(used.setdefault(int(value.text), len(used)))
        strings = self.trees[self.shared_strings_part].getroot()
        for shared in strings.findall(main("si")):
            strings.remove(shared)
        for position, index in enumerate(used):
            strings.insert(position, self.shared[index])
        strings.set("count", str(len(string_cells)))
        strings.set("uniqueCount", str(len(used)))


class SettingCounter:
    def __init__(self, sheet: int):
        self.sheet = sheet
        self.count = 0

    def next_key(self) -> tuple:
        self.count += 1
        return (self.sheet, "setting", self.count)


@dataclass(frozen=True)
class NumberStyles:
    date_styles: frozenset[int]
    is_1904: bool

    @classmethod
    def read(cls, archive: zipfile.ZipFile, part_names: list[str], is_1904: bool) -> "NumberStyles":
        if STYLES not in part_names:
            return cls(frozenset(), is_1904)
        styles = etree.parse(io.BytesIO(archive.read(STYLES)), PARSER).getroot()
        codes = {
            int(number_format.get("numFmtId")): number_format.get("formatCode", "")
            for number_format in styles.iterfind(f"{main('numFmts')}/{main('numFmt')}")
        }
        formats = [int(xf.get("numFmtId", "0")) for xf in styles.iterfind(f"{main('cellXfs')}/{main('xf')}")]
        return cls(frozenset(i for i, id in enumerate(formats) if is_date_format(id, codes.get(id))), is_1904)

    def text(self, stored: str, style: int) -> str:
        if style not in self.date_styles:
            return stored
        try:
            serial = float(stored)
        except ValueError:
            return stored
        day = serial_date(int(serial), self.is_1904)
        return f"{day.day}.{day.month}.{day.year}"


def is_date_format(id: int, code: str | None) -> bool:
    if code is None:
        return id in DATE_FORMATS
    return re.search(r"[dDyY]", FORMAT_LITERALS.sub("", code)) is not None


def serial_date(serial: int, is_1904: bool) -> date:
    if is_1904:
        return date(1904, 1, 1) + timedelta(days=serial)
    return (date(1899, 12, 30) if serial >= 61 else date(1899, 12, 31)) + timedelta(days=serial)


def date_1904(workbook: etree._Element) -> bool:
    properties = workbook.find(main("workbookPr"))
    return properties is not None and properties.get("date1904") in ("1", "true")


def calculate_on_load(workbook: etree._Element) -> None:
    calculation = workbook.find(main("calcPr"))
    if calculation is None:
        calculation = etree.SubElement(workbook, main("calcPr"))
        preceding = [child for child in workbook if etree.QName(child).localname in CALC_PR_FOLLOWS]
        preceding[-1].addnext(calculation)
    calculation.set("fullCalcOnLoad", "1")


def cells_of(sheet_data: etree._Element) -> Iterator[tuple[int, int, etree._Element]]:
    row_number = 0
    for row in sheet_data.iterfind(main("row")):
        row_number = int(row.get("r", row_number + 1))
        column = 0
        for cell in row.iterfind(main("c")):
            column = column_of(cell.get("r")) if cell.get("r") else column + 1
            yield row_number, column, cell


def column_of(reference: str) -> int:
    letters = CELL_REFERENCE.fullmatch(reference).group(1)
    column = 0
    for letter in letters:
        column = column * 26 + ord(letter) - ord("A") + 1
    return column


def first_cell(ranges: str) -> tuple[int, int]:
    match = CELL_REFERENCE.match(ranges.split(":")[0].split(" ")[0])
    return (int(match.group(2)), column_of(match.group(0))) if match else (0, 0)


def formula_texts(
    formula: etree._Element, key: tuple, location: Location, kind: Kind, header: str | None
) -> list[Text]:
    literals = FormulaLiterals(formula)
    return [
        Text((*key, index), location, kind, literal, header, partial(literals.replace, index))
        for index, literal in enumerate(literals.values)
        if literal.strip()
    ]


class FormulaLiterals:
    def __init__(self, formula: etree._Element):
        text = formula.text or ""
        matches = list(STRING_LITERAL.finditer(text))
        starts = [0] + [match.end() for match in matches]
        ends = [match.start() for match in matches] + [len(text)]
        self.formula = formula
        self.between = [text[start:end] for start, end in zip(starts, ends)]
        self.values = literals_of(text)

    def replace(self, index: int, text: str) -> None:
        self.values[index] = text
        quoted = ['"' + value.replace('"', '""') + '"' for value in self.values]
        self.formula.text = self.between[0] + "".join(value + after for value, after in zip(quoted, self.between[1:]))


def literals_of(formula: str) -> list[str]:
    return [match.group(1).replace('""', '"') for match in STRING_LITERAL.finditer(formula)]


def conditional_formatting_texts(formatting: etree._Element, settings: SettingCounter) -> list[Text]:
    location = Location(settings.sheet, *first_cell(formatting.get("sqref", "")))
    texts = []
    for rule in formatting.iterfind(main("cfRule")):
        texts += attribute_texts(rule, ("text",), location, settings)
        for formula in rule.iterfind(main("formula")):
            texts += formula_texts(formula, settings.next_key(), location, Kind.SETTING, None)
    return texts


def data_validation_texts(validations: etree._Element, settings: SettingCounter) -> list[Text]:
    texts = []
    for validation in validations.iterfind(main("dataValidation")):
        location = Location(settings.sheet, *first_cell(validation.get("sqref", "")))
        texts += attribute_texts(validation, DATA_VALIDATION_TEXTS, location, settings)
        for formula in (*validation.iterfind(main("formula1")), *validation.iterfind(main("formula2"))):
            texts += formula_texts(formula, settings.next_key(), location, Kind.SETTING, None)
    return texts


def attribute_texts(
    element: etree._Element, attributes: tuple[str, ...], location: Location, settings: SettingCounter
) -> list[Text]:
    return [
        Text(settings.next_key(), location, Kind.SETTING, text, None, partial(element.set, attribute))
        for attribute in attributes
        if (text := element.get(attribute, "")).strip()
    ]


def header_footer_texts(header_footer: etree._Element, settings: SettingCounter) -> list[Text]:
    location = Location(settings.sheet, 0, 0)
    return [
        Text(settings.next_key(), location, Kind.SETTING, part.text, None, partial(set_text, part))
        for part in header_footer
        if part.text and part.text.strip()
    ]


def string_text(string: etree._Element) -> str:
    texts = []
    for child in string:
        if child.tag == main("t"):
            texts.append(child.text or "")
        elif child.tag == main("r"):
            texts += [run.text or "" for run in child.iterfind(main("t"))]
    return "".join(texts)


def drop_phonetic_runs(element: etree._Element) -> None:
    for phonetic in list(element.iter(main("rPh"))):
        phonetic.getparent().remove(phonetic)


def drop_cached_value(cell: etree._Element) -> None:
    for cached in (*cell.findall(main("v")), *cell.findall(main("is"))):
        cell.remove(cached)
    cell.attrib.pop("t", None)


def set_value(cell: etree._Element, text: str) -> None:
    value = cell.find(main("v"))
    if value is None:
        value = etree.SubElement(cell, main("v"))
        place_before_extension(cell, value)
    value.text = text


def set_inline_string(cell: etree._Element, text: str) -> None:
    for old in (*cell.findall(main("v")), *cell.findall(main("is"))):
        cell.remove(old)
    cell.set("t", "inlineStr")
    inline = etree.SubElement(cell, main("is"))
    set_text(etree.SubElement(inline, main("t")), text)
    place_before_extension(cell, inline)


def place_before_extension(cell: etree._Element, element: etree._Element) -> None:
    extension = cell.find(main("extLst"))
    if extension is not None:
        extension.addprevious(element)


def set_text(element: etree._Element, text: str) -> None:
    element.text = text
    if element.tag == main("t"):
        element.set(XML_SPACE, "preserve")


def element_name(element: etree._Element) -> str:
    name = etree.QName(element)
    return name.localname if name.namespace == MAIN or not element.prefix else f"{element.prefix}:{name.localname}"


def relationship_targets(relationships: etree._Element, source: str) -> dict[str, str]:
    return {relationship.get("Id"): resolve(source, relationship.get("Target", "")) for relationship in relationships}


def shared_strings_part(relationships: etree._Element) -> str | None:
    targets = [
        resolve(WORKBOOK, relationship.get("Target", ""))
        for relationship in relationships
        if relationship.get("Type", "").endswith("/sharedStrings")
    ]
    return targets[0] if targets else None


def relationships_part_of(part: str) -> str:
    return posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")


def resolve(source: str, target: str) -> str:
    if target.startswith("/"):
        return target[1:]
    return posixpath.normpath(posixpath.join(posixpath.dirname(source), target))


def xml_declaration() -> bytes:
    return b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
