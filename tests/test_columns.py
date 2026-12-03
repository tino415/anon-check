from conftest import NameListModel, anon_check_xlsx
from workbooks import opened, workbook_of

NAMES = [
    "Ján Novák", "Eva Malá", "Peter Horák", "Zuzana Veselá", "Marek Tichý",
    "Lucia Krátka", "Tomáš Biely", "Anna Čierna", "Juraj Dlhý", "Mária Nová",
]


def masked_names(found: int) -> list[str]:
    data = workbook_of(["Meno"], *([name] for name in NAMES))
    status, masked = anon_check_xlsx(data, "--mask", model=NameListModel(*NAMES[:found]))
    assert status == 0
    return [row[0].value for row in opened(masked).active.iter_rows(min_row=2)]


def test_a_column_with_6_of_10_names_found_is_masked_whole():
    assert masked_names(6) == [f"PERSON_{n}" for n in range(1, 11)]


def test_a_column_with_5_of_10_names_found_masks_only_those_5():
    assert masked_names(5) == [f"PERSON_{n}" for n in range(1, 6)] + NAMES[5:]
