import json
import re
from collections.abc import Sequence

from conftest import NameListModel, anon_check_xlsx
from workbooks import (
    dated_workbook,
    hand_written_workbook,
    opened,
    parts,
    synthetic_workbook,
    with_parts,
    workbook_of,
)

from anon_check.spans import Span

NAMES = NameListModel("Ján Novák", "Eva Malá")
EXPECTED_VALUES = ("Ján Novák", "Eva Malá", "Novák", "Malá")


def test_no_expected_value_is_in_any_part_of_the_masked_workbook():
    status, masked = anon_check_xlsx(synthetic_workbook(), "--mask", model=NAMES)
    assert status == 0
    for name, content in parts(masked).items():
        for value in EXPECTED_VALUES:
            assert value.encode() not in content, name


def test_styles_are_copied_byte_for_byte():
    data = synthetic_workbook()
    _, masked = anon_check_xlsx(data, "--mask", model=NAMES)
    assert parts(masked)["xl/styles.xml"] == parts(data)["xl/styles.xml"]


def test_a_formula_cell_keeps_its_formula_and_loses_its_value():
    _, masked = anon_check_xlsx(synthetic_workbook(), "--mask", model=NAMES)
    cell = re.search(rb'<c r="C3"[^>]*>.*?</c>', parts(masked)["xl/worksheets/sheet1.xml"]).group(0)
    assert b'<f>CONCATENATE("PERSON_1", " a spol.")</f>' in cell
    assert b"<v" not in cell
    assert b" t=" not in cell


def test_the_same_name_on_two_sheets_gets_the_same_token():
    _, masked = anon_check_xlsx(synthetic_workbook(), "--mask", model=NAMES)
    workbook = opened(masked)
    assert workbook["Zoznam"]["A2"].value == workbook["Stravné"]["A2"].value == "PERSON_1"


def test_openpyxl_opens_the_masked_workbook_and_reads_the_tokens():
    _, masked = anon_check_xlsx(synthetic_workbook(), "--mask", model=NAMES)
    sheet = opened(masked)["Zoznam"]
    assert [[cell.value for cell in row] for row in sheet.iter_rows(max_row=2)] == [
        ["Meno", "Číslo", "Poznámka"],
        ["PERSON_1", 1001, "volala PERSON_2"],
    ]


def test_a_workbook_with_a_chart_is_refused(capsys):
    data = with_parts(synthetic_workbook(), {"xl/charts/chart1.xml": b"<chartSpace/>"})
    assert anon_check_xlsx(data, "--mask") == (2, b"")
    assert capsys.readouterr().err == "anon-check: unsupported part xl/charts/chart1.xml\n"


def test_a_sheet_with_scenarios_is_refused(capsys):
    data = with_parts(
        synthetic_workbook(),
        {"xl/worksheets/sheet1.xml": lambda xml: xml.replace(b"</sheetData>", b'</sheetData><scenarios><scenario name="a" count="0"/></scenarios>')},
    )
    assert anon_check_xlsx(data, "--mask") == (2, b"")
    assert capsys.readouterr().err == "anon-check: unsupported element scenarios in sheet 1\n"


def test_a_part_with_a_doctype_is_refused(capsys):
    data = with_parts(
        synthetic_workbook(),
        {"xl/worksheets/sheet2.xml": lambda xml: xml.replace(b"<worksheet", b'<!DOCTYPE x [<!ENTITY e "x">]><worksheet', 1)},
    )
    assert anon_check_xlsx(data, "--mask") == (2, b"")
    assert capsys.readouterr().err == "anon-check: unsupported DOCTYPE in part xl/worksheets/sheet2.xml\n"


def test_a_hand_written_workbook_masks_clean_without_runs_folder_path_printer_settings_or_mailto():
    status, masked = anon_check_xlsx(hand_written_workbook(), "--mask", model=NAMES)
    assert status == 0
    contents = parts(masked)
    everything = b"".join(contents.values())
    assert b"<r>" not in contents["xl/sharedStrings.xml"]
    assert b"absPath" not in everything and b"novakj" not in everything
    assert not [name for name in contents if "printerSettings" in name]
    assert b"printerSettings" not in everything
    assert b"mailto" not in everything and b"hyperlink" not in everything
    assert "Ján".encode() not in everything and "Novák".encode() not in everything
    sheet = opened(masked).active
    assert (sheet["A2"].value, sheet["B2"].value) == ("PERSON_1", "napíšte")


def test_document_properties_have_no_creator_and_no_last_editor():
    _, masked = anon_check_xlsx(synthetic_workbook(), "--mask", model=NAMES)
    core = parts(masked)["docProps/core.xml"]
    assert b"creator" not in core
    assert b"lastModifiedBy" not in core


def test_a_header_found_as_a_person_is_kept_with_a_stderr_line(capsys):
    data = workbook_of(["Meno", "Číslo", "Ján Novák"], ["Eva", 1, "nič"])
    status, masked = anon_check_xlsx(data, "--mask")
    assert status == 0
    assert opened(masked).active["C1"].value == "Ján Novák"
    assert capsys.readouterr().err == "anon-check: header 1:1:3 kept, PERSON\n"


def test_report_prints_sheet_row_column_and_col():
    assert anon_check_xlsx(synthetic_workbook(), model=NAMES) == (
        1,
        b"1:2:1:1 9 PERSON 0.90\n1:2:3:8 8 PERSON 0.90\n1:3:1:1 8 PERSON 0.90\n1:3:3:1 9 PERSON 0.90\n"
        b"1:4:1:1 9 PERSON 0.90\n1:5:1:1 8 PERSON 0.90\n2:2:1:1 9 PERSON 0.90\n",
    )


def test_json_carries_the_sheet():
    _, out = anon_check_xlsx(synthetic_workbook(), "--json", model=NAMES)
    assert [(f["sheet"], f["row"], f["column"], f["header"]) for f in json.loads(out)][-1] == (2, 2, 1, "Meno")


def test_a_found_date_cell_becomes_a_text_cell_with_its_style():
    status, masked = anon_check_xlsx(dated_workbook(), "--mask", model=NameListModel("15.3.1985"))
    assert status == 0
    cell = opened(masked).active["B2"]
    assert (cell.value, cell.number_format) == ("PERSON_1", "yyyy-mm-dd")


def test_a_name_in_a_sheet_name_exits_1_with_nothing_written(capsys):
    data = with_parts(synthetic_workbook(), {"xl/workbook.xml": lambda xml: xml.replace("Stravné".encode(), "Ján Novák".encode())})
    assert anon_check_xlsx(data, "--mask") == (1, b"")
    assert capsys.readouterr().err == "anon-check: sheet name 2 has PERSON\n"


def test_an_extension_list_of_a_sheet_is_removed_with_a_stderr_line(capsys):
    data = with_parts(
        synthetic_workbook(),
        {"xl/worksheets/sheet1.xml": lambda xml: xml.replace(b"</worksheet>", b'<extLst><ext uri="x"/></extLst></worksheet>')},
    )
    status, masked = anon_check_xlsx(data, "--mask", model=NAMES)
    assert status == 0
    assert b"extLst" not in parts(masked)["xl/worksheets/sheet1.xml"]
    assert capsys.readouterr().err == "anon-check: removed extLst of sheet 1\n"


class LateFindingModel:
    def __init__(self):
        self.calls = 0

    def find(self, texts: Sequence[str]) -> list[list[Span]]:
        self.calls += 1
        if self.calls <= 2:
            return [[Span(6, 9, "PERSON", 0.9)] if text.startswith("Meno: Ján") else [] for text in texts]
        return [[Span(0, len(text), "PERSON", 0.9)] for text in texts]


def test_mask_writes_nothing_and_exits_1_when_its_output_still_has_findings():
    assert anon_check_xlsx(workbook_of(["Meno"], ["Ján Novák"], ["obed"], ["večera"]), "--mask", model=LateFindingModel()) == (1, b"")


def test_a_name_in_a_defined_name_formula_exits_1_with_nothing_written(capsys):
    defined = '</sheets><definedNames><definedName name="Owner">"Ján Novák"</definedName></definedNames>'.encode()
    data = with_parts(synthetic_workbook(), {"xl/workbook.xml": lambda xml: xml.replace(b"</sheets>", defined)})
    assert anon_check_xlsx(data, "--mask") == (1, b"")
    assert capsys.readouterr().err == "anon-check: defined name 1 formula has PERSON\n"


def test_a_masked_formula_literal_keeps_its_doubled_quotes():
    data = workbook_of(["Poznámka"], ['=CONCATENATE("said ""Ján Novák""", "x")'], ["obed"], ["večera"])
    status, masked = anon_check_xlsx(data, "--mask")
    assert status == 0
    assert opened(masked).active["A2"].value == '=CONCATENATE("said ""PERSON_1""", "x")'
