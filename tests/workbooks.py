import io
import zipfile
from collections.abc import Callable
from datetime import date

from openpyxl import Workbook, load_workbook


def synthetic_workbook() -> bytes:
    workbook = Workbook()
    first = workbook.active
    first.title = "Zoznam"
    first.append(["Meno", "Číslo", "Poznámka"])
    first.append(["Ján Novák", 1001, "volala Eva Malá"])
    first.append(["Eva Malá", 1002, '=CONCATENATE("Ján Novák", " a spol.")'])
    first.append(["Ján Novák", 1003, "bez poznámky"])
    first.append(["Eva Malá", 1004, "obed"])
    second = workbook.create_sheet("Stravné")
    second.append(["Meno", "Lístky"])
    second.append(["Ján Novák", 20])
    workbook.properties.creator = "Ján Novák"
    workbook.properties.lastModifiedBy = "Eva Malá"
    return saved(workbook)


def workbook_of(*rows: list) -> bytes:
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    return saved(workbook)


def dated_workbook() -> bytes:
    workbook = Workbook()
    workbook.active.append(["Meno", "Narodený"])
    workbook.active.append(["Ján Novák", date(1985, 3, 15)])
    return saved(workbook)


def saved(workbook: Workbook) -> bytes:
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def opened(data: bytes) -> Workbook:
    return load_workbook(io.BytesIO(data))


def parts(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def with_parts(data: bytes, changes: dict[str, bytes | Callable[[bytes], bytes]]) -> bytes:
    contents = parts(data)
    for name, change in changes.items():
        contents[name] = change(contents[name]) if callable(change) else change
    return zipped(contents)


def zipped(contents: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in contents.items():
            archive.writestr(name, content)
    return out.getvalue()


MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
RELATIONSHIPS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
PACKAGE = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DECLARATION = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def hand_written_workbook() -> bytes:
    return zipped(
        {
            "[Content_Types].xml": xml(
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Default Extension="bin" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.printerSettings"/>'
                '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
                "</Types>"
            ),
            "_rels/.rels": xml(
                f'<Relationships {PACKAGE}><Relationship Id="rId1" Type="{TYPE}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
            ),
            "xl/workbook.xml": xml(
                f'<workbook {MAIN} {RELATIONSHIPS} xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
                ' xmlns:x15ac="http://schemas.microsoft.com/office/spreadsheetml/2010/11/ac" mc:Ignorable="x15ac">'
                '<mc:AlternateContent><mc:Choice Requires="x15">'
                '<x15ac:absPath url="C:\\Users\\novakj\\Dokumenty\\"/></mc:Choice></mc:AlternateContent>'
                '<sheets><sheet name="Hárok1" sheetId="1" r:id="rId1"/></sheets></workbook>'
            ),
            "xl/_rels/workbook.xml.rels": xml(
                f'<Relationships {PACKAGE}>'
                f'<Relationship Id="rId1" Type="{TYPE}/worksheet" Target="worksheets/sheet1.xml"/>'
                f'<Relationship Id="rId2" Type="{TYPE}/sharedStrings" Target="sharedStrings.xml"/>'
                "</Relationships>"
            ),
            "xl/worksheets/sheet1.xml": xml(
                f"<worksheet {MAIN} {RELATIONSHIPS}><sheetData>"
                '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>2</v></c></row>'
                '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2" t="s"><v>3</v></c></row>'
                "</sheetData>"
                '<hyperlinks><hyperlink ref="B2" r:id="rId2"/></hyperlinks>'
                '<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/>'
                '<pageSetup paperSize="9" orientation="portrait" r:id="rId1"/>'
                "</worksheet>"
            ),
            "xl/worksheets/_rels/sheet1.xml.rels": xml(
                f'<Relationships {PACKAGE}>'
                f'<Relationship Id="rId1" Type="{TYPE}/printerSettings" Target="../printerSettings/printerSettings1.bin"/>'
                f'<Relationship Id="rId2" Type="{TYPE}/hyperlink" Target="mailto:jan.novak@example.com" TargetMode="External"/>'
                "</Relationships>"
            ),
            "xl/printerSettings/printerSettings1.bin": b"\x00printer of novakj\x00",
            "xl/sharedStrings.xml": xml(
                f'<sst {MAIN} count="4" uniqueCount="4">'
                "<si><t>Meno</t></si>"
                '<si><r><rPr><b/></rPr><t>Ján</t></r><r><t xml:space="preserve"> Novák</t></r></si>'
                "<si><t>E-mail</t></si>"
                "<si><t>napíšte</t></si>"
                "</sst>"
            ),
        }
    )


def xml(text: str) -> bytes:
    return (DECLARATION + text).encode()
