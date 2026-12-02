"""
Leitura de planilhas enviadas pelo usuário (importação de leads).

Aceita Excel (.xlsx, .xlsm e o .xls antigo), LibreOffice (.ods), o XML do Excel 2003, a "planilha"
que alguns sistemas exportam como .xls mas que na verdade é uma tabela HTML, e texto (CSV/TSV).
O formato é descoberto pelo conteúdo, não pela extensão: arquivo renomeado também funciona.

Só os valores são lidos. Macros (.xlsm) nunca são executadas, fórmulas entram com o último
resultado salvo pelo Excel, e arquivo protegido por senha é recusado. Os limites de tamanho e de
linhas protegem a API contra arquivo gigante ou compactado de propósito (zip bomb), e o XML é
lido com defusedxml, que recusa entidades externas e expansão maliciosa.
"""
import csv
import io
import logging
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Iterable, Iterator

from defusedxml import ElementTree as SafeET

from app.core.i18n import t

logger = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024        # arquivo enviado
MAX_UNZIPPED = 100 * 1024 * 1024    # soma do conteúdo depois de descompactar (xlsx/xlsm/ods)
MAX_ROWS = 50_000                   # linhas de dados
MAX_COLS = 256
HEADER_SCAN_ROWS = 30               # o cabeçalho pode ter linhas de título acima
MAX_CELL_CHARS = 1000

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # o Postgres recusa \x00 em texto
_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"                  # .xls antigo (e arquivo protegido por senha)


class SpreadsheetError(ValueError):
    """Mensagem já pronta (e traduzida) para mostrar ao usuário."""


@dataclass
class Table:
    fieldnames: list[str]
    rows: list[dict[str, str]]
    sheet: str | None      # aba lida (None em CSV)
    header_row: int        # linha do cabeçalho, contando a partir de 1


def _too_big() -> SpreadsheetError:
    return SpreadsheetError(t(
        "A planilha é grande demais (limite de 10 MB). Divida em arquivos menores.",
        "The spreadsheet is too large (10 MB limit). Split it into smaller files.",
    ))


def _cant_open() -> SpreadsheetError:
    return SpreadsheetError(t(
        "Não consegui abrir a planilha. Confira se o arquivo não está corrompido nem protegido por "
        "senha (salve uma cópia sem senha e tente de novo).",
        "Could not open the spreadsheet. Check that the file isn't corrupted or password-protected "
        "(save a copy without a password and try again).",
    ))


# ---------------------------------------------------------------------------
# Valores das células -> texto
# ---------------------------------------------------------------------------

def _number_text(value: Decimal) -> str:
    # Telefone vem como número no Excel: 5583999998888.0 deve virar 5583999998888.
    # Expoente absurdo (1E+999999999 num XML) não é dado de ninguém e travaria a conversão.
    if not value.is_finite() or abs(value.adjusted()) > 40:
        return ""
    return str(int(value)) if value == value.to_integral_value() else format(value.normalize(), "f")


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "sim" if value else "não"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _number_text(Decimal(repr(value))) if value == value else ""
    if isinstance(value, Decimal):
        return _number_text(value)
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y" if value.time() == time(0) else "%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, time):
        return value.strftime("%H:%M")
    return _CONTROL.sub("", str(value)).strip()[:MAX_CELL_CHARS]


def _decimal(text: str | None):
    """Número guardado como texto (XML/ODS): inteiro vira int, o resto continua texto."""
    if text is None:
        return None
    try:
        return Decimal(text.strip())
    except InvalidOperation:
        return text


# ---------------------------------------------------------------------------
# Leitores por formato. Cada um devolve (nome_da_aba, linhas) de forma preguiçosa:
# a leitura para na primeira aba que tem a coluna de telefone.
# ---------------------------------------------------------------------------

Sheets = Iterator[tuple[str | None, Iterable[list]]]


def _open(content: bytes) -> Sheets:
    if content.startswith(b"PK\x03\x04"):
        return _open_zip(content)
    if content.startswith(_OLE2):
        return _open_xls(content)
    probe = content[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if probe.startswith((b"<?xml", b"<workbook")):
        return _open_spreadsheet_xml(content)
    if probe.startswith((b"<html", b"<!doctype html", b"<table", b"<head", b"<body", b"<meta")) or b"<table" in probe:
        return _open_html(content)
    return _open_text(content)


def _open_zip(content: bytes) -> Sheets:
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
        infos = zf.infolist()
    except zipfile.BadZipFile:
        raise _cant_open()
    if sum(i.file_size for i in infos) > MAX_UNZIPPED:
        raise _too_big()
    names = {i.filename for i in infos}
    if "xl/workbook.xml" in names:
        return _open_xlsx(content)
    if "xl/workbook.bin" in names:
        raise SpreadsheetError(t(
            "O formato .xlsb não é aceito. No Excel, use Salvar como e escolha Pasta de Trabalho do Excel (.xlsx).",
            "The .xlsb format isn't supported. In Excel, use Save As and choose Excel Workbook (.xlsx).",
        ))
    if "content.xml" in names and "mimetype" in names:
        return _open_ods(zf)
    raise _cant_open()


def _open_xlsx(content: bytes) -> Sheets:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_vba=False)
    except Exception:
        raise _cant_open()

    def sheets() -> Sheets:
        try:
            for ws in wb.worksheets:
                if getattr(ws, "sheet_state", "visible") != "visible":
                    continue
                try:
                    ws.reset_dimensions()  # arquivos que declaram o tamanho errado leriam uma célula só
                except Exception:
                    pass
                yield ws.title, ws.iter_rows(values_only=True, max_col=MAX_COLS)
        finally:
            wb.close()

    return sheets()


def _open_xls(content: bytes) -> Sheets:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=content, on_demand=True)
    except Exception:
        raise _cant_open()

    def rows(sheet) -> Iterator[list]:
        for r in range(sheet.nrows):
            out: list = []
            for cell in sheet.row(r)[:MAX_COLS]:
                kind, value = cell.ctype, cell.value
                if kind in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                    out.append(None)
                elif kind == xlrd.XL_CELL_DATE:
                    try:
                        out.append(xlrd.xldate_as_datetime(value, book.datemode))
                    except Exception:
                        out.append(None)
                elif kind == xlrd.XL_CELL_BOOLEAN:
                    out.append(bool(value))
                else:
                    out.append(value)
            yield out

    def sheets() -> Sheets:
        try:
            for i in range(book.nsheets):
                sheet = book.sheet_by_index(i)
                if sheet.visibility == 0:
                    yield sheet.name, rows(sheet)
        finally:
            book.release_resources()

    return sheets()


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _attr(element, name: str) -> str | None:
    for key, value in element.attrib.items():
        if _local(key) == name:
            return value
    return None


def _children(element, name: str):
    return [c for c in element if _local(c.tag) == name]


def _parse_xml(content: bytes):
    try:
        return SafeET.fromstring(content)
    except Exception:  # XML malformado ou com entidades/DOCTYPE recusados pelo defusedxml
        raise _cant_open()


def _open_spreadsheet_xml(content: bytes) -> Sheets:
    """XML do Excel 2003 (SpreadsheetML): <Workbook><Worksheet><Table><Row><Cell ss:Index><Data>."""
    root = _parse_xml(content)
    if _local(root.tag) != "Workbook":
        raise SpreadsheetError(t(
            "Esse XML não é uma planilha do Excel. Salve a planilha como .xlsx ou .csv.",
            "That XML isn't an Excel spreadsheet. Save the spreadsheet as .xlsx or .csv.",
        ))

    def value(data) -> object:
        text = data.text
        kind = _attr(data, "Type")
        if text is None:
            return None
        if kind == "Number":
            return _decimal(text)
        if kind == "Boolean":
            return text.strip() == "1"
        if kind == "DateTime":
            try:
                return datetime.fromisoformat(text.strip()[:19])
            except ValueError:
                return text
        return text

    def rows(table) -> Iterator[list]:
        for row in _children(table, "Row"):
            out: list = []
            for cell in _children(row, "Cell"):
                index = _attr(cell, "Index")  # colunas puladas
                if index and index.isdigit():
                    out.extend([None] * (min(int(index) - 1, MAX_COLS) - len(out)))
                data = _children(cell, "Data")
                out.append(value(data[0]) if data else None)
                if len(out) >= MAX_COLS:
                    break
            yield out

    for sheet in _children(root, "Worksheet"):
        hidden = any(
            (opt.text or "").strip() in ("SheetHidden", "SheetVeryHidden")
            for options in _children(sheet, "WorksheetOptions") for opt in _children(options, "Visible")
        )
        if hidden:
            continue
        for table in _children(sheet, "Table"):
            yield _attr(sheet, "Name"), rows(table)


_ODS_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_ODS_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_ODS_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_ODS_STYLE = "{urn:oasis:names:tc:opendocument:xmlns:style:1.0}"


def _open_ods(zf: zipfile.ZipFile) -> Sheets:
    root = _parse_xml(zf.read("content.xml"))
    body = root.find(f"{_ODS_OFFICE}body/{_ODS_OFFICE}spreadsheet")
    if body is None:
        raise _cant_open()

    hidden_styles = {
        style.get(f"{_ODS_STYLE}name")
        for style in root.iter(f"{_ODS_STYLE}style")
        if style.get(f"{_ODS_STYLE}family") == "table"
        and any(p.get(f"{_ODS_TABLE}display") == "false" for p in style.iter(f"{_ODS_STYLE}table-properties"))
    }

    def cell_value(cell):
        kind = cell.get(f"{_ODS_OFFICE}value-type")
        if kind is None:
            return None
        if kind in ("float", "percentage", "currency"):
            return _decimal(cell.get(f"{_ODS_OFFICE}value"))
        if kind == "boolean":
            return cell.get(f"{_ODS_OFFICE}boolean-value") == "true"
        if kind == "date":
            raw = (cell.get(f"{_ODS_OFFICE}date-value") or "").strip()
            try:
                return datetime.fromisoformat(raw[:19]) if len(raw) > 10 else date.fromisoformat(raw)
            except ValueError:
                return raw
        text = cell.get(f"{_ODS_OFFICE}string-value")
        if text is None:
            text = "\n".join("".join(p.itertext()) for p in cell.findall(f"{_ODS_TEXT}p"))
        return text

    def rows(table) -> Iterator[list]:
        for row in table.iter(f"{_ODS_TABLE}table-row"):
            repeat = int(row.get(f"{_ODS_TABLE}number-rows-repeated", "1") or 1)
            out: list = []
            for cell in row:
                if cell.tag not in (f"{_ODS_TABLE}table-cell", f"{_ODS_TABLE}covered-table-cell"):
                    continue
                n = int(cell.get(f"{_ODS_TABLE}number-columns-repeated", "1") or 1)
                value = cell_value(cell)
                out.extend([value] * min(n, MAX_COLS - len(out)))  # o LibreOffice repete células vazias até o fim
            while out and out[-1] is None:
                out.pop()
            for _ in range(min(repeat, MAX_ROWS + 1) if out else 1):
                yield out

    for table in body.findall(f"{_ODS_TABLE}table"):
        if table.get(f"{_ODS_TABLE}style-name") in hidden_styles:
            continue
        yield table.get(f"{_ODS_TABLE}name"), rows(table)


class _HtmlTables(HTMLParser):
    """Tabelas HTML (<table><tr><td>) em listas de linhas de texto."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._stack: list[dict] = []

    def _end_cell(self):
        top = self._stack[-1]
        if top["cell"] is not None and top["row"] is not None:
            top["row"].append(" ".join("".join(top["cell"]).split()))
        top["cell"] = None

    def _end_row(self):
        self._end_cell()
        top = self._stack[-1]
        if top["row"] is not None:
            top["rows"].append(top["row"])
        top["row"] = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if len(self._stack) >= 20:
                raise _cant_open()
            self._stack.append({"rows": [], "row": None, "cell": None})
        elif not self._stack:
            return
        elif tag == "tr":
            self._end_row()
            self._stack[-1]["row"] = []
        elif tag in ("td", "th"):
            self._end_cell()
            self._stack[-1]["cell"] = []
        elif tag == "br" and self._stack[-1]["cell"] is not None:
            self._stack[-1]["cell"].append(" ")

    def handle_endtag(self, tag):
        if not self._stack:
            return
        if tag in ("td", "th"):
            self._end_cell()
        elif tag == "tr":
            self._end_row()
        elif tag == "table":
            self._end_row()
            self.tables.append(self._stack.pop()["rows"])

    def handle_data(self, data):
        if self._stack and self._stack[-1]["cell"] is not None:
            self._stack[-1]["cell"].append(data)

    def flush(self):
        """Tabelas que o arquivo esqueceu de fechar."""
        while self._stack:
            self._end_row()
            self.tables.append(self._stack.pop()["rows"])


def _decode(content: bytes) -> str:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = content.decode("utf-16", errors="replace")
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", errors="replace")  # CSV salvo pelo Excel no Windows
    return text.replace("\x00", "")


def _open_html(content: bytes) -> Sheets:
    parser = _HtmlTables()
    try:
        parser.feed(_decode(content))
        parser.close()
        parser.flush()
    except SpreadsheetError:
        raise
    except Exception:
        raise _cant_open()
    for number, table in enumerate(parser.tables, 1):
        yield f"Tabela {number}", table


def _open_text(content: bytes) -> Sheets:
    text = _decode(content)
    sample = text[:2000]
    delimiter = max((";", "\t", ","), key=lambda d: (sample.count(d), d == ","))
    yield None, csv.reader(io.StringIO(text), delimiter=delimiter)


# ---------------------------------------------------------------------------
# Escolha da aba e do cabeçalho
# ---------------------------------------------------------------------------

def _find_table(name: str | None, rows: Iterable[list], want: set[str], seen: list[str]) -> Table | None:
    it = iter(rows)
    for number, raw in enumerate(it, 1):
        cells = [_cell(v) for v in raw[:MAX_COLS]]
        if not any(cells):
            continue
        if number > HEADER_SCAN_ROWS:
            return None
        if not seen:
            seen.extend(c for c in cells if c)
        if not any(c.strip().lower() in want for c in cells):
            continue

        columns: list[tuple[int, str]] = []
        for i, header in enumerate(cells):
            header = header.strip()
            if header and header not in (h for _, h in columns):
                columns.append((i, header))
        data: list[dict[str, str]] = []
        for raw_row in it:
            values = [_cell(v) for v in raw_row[:MAX_COLS]]
            if not any(values):
                continue
            if len(data) >= MAX_ROWS:
                raise SpreadsheetError(t(
                    "A planilha tem mais de 50.000 linhas. Divida em arquivos menores.",
                    "The spreadsheet has more than 50,000 rows. Split it into smaller files.",
                ))
            data.append({h: (values[i] if i < len(values) else "") for i, h in columns})
        return Table([h for _, h in columns], data, name, number)
    return None


def read_table(content: bytes, want: set[str]) -> Table:
    """
    Lê a primeira aba (visível) que tenha, nas primeiras linhas, um cabeçalho com algum dos
    nomes de `want` (em minúsculas). Levanta SpreadsheetError com mensagem pronta para o usuário.
    """
    if len(content) > MAX_BYTES:
        raise _too_big()
    if not content.strip():
        raise SpreadsheetError(t("A planilha está vazia.", "The spreadsheet is empty."))

    seen: list[str] = []
    sheets = None
    try:
        sheets = _open(content)
        for name, rows in sheets:
            table = _find_table(name, rows, want, seen)
            if table:
                return table
    except SpreadsheetError:
        raise
    except Exception:
        logger.warning("Falha ao ler a planilha enviada", exc_info=True)
        raise _cant_open()
    finally:
        close = getattr(sheets, "close", None)
        if close:
            close()

    found = ", ".join(c[:40] for c in seen[:10]) or "-"
    raise SpreadsheetError(t(
        f"Não encontrei uma coluna de telefone na planilha. Use um cabeçalho como 'telefone', 'celular' "
        f"ou 'whatsapp'. Colunas encontradas: {found}.",
        f"I couldn't find a phone column in the spreadsheet. Use a header such as 'telefone', 'celular' "
        f"or 'whatsapp'. Columns found: {found}.",
    ))
