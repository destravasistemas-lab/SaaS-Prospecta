"""
Importação de leads por planilha: Excel (.xlsx, .xlsm, .xls), LibreOffice (.ods), XML do Excel,
tabela HTML salva como .xls, CSV/TSV. O formato vem do conteúdo, o cabeçalho pode estar abaixo de
linhas de título, e arquivos grandes, compactados de propósito ou malformados viram erro 400.
"""
import io
import zipfile
from pathlib import Path

import openpyxl
import pytest
from sqlalchemy import select

from app.models.lead import Lead
from app.services import lead_vars, spreadsheet

FIXTURES = Path(__file__).parent / "fixtures"


async def _import(client, headers, data: bytes, name: str = "lista.xlsx"):
    return await client.post(
        "/api/v1/leads/import", headers=headers,
        files={"file": (name, data, "application/octet-stream")},
    )


async def _leads(db_session, tid: str) -> dict[str, Lead]:
    rows = (await db_session.execute(select(Lead).where(Lead.account_id == tid))).scalars().all()
    return {lead.phone: lead for lead in rows}


def _xlsx(sheets: dict[str, list[list]], hidden: tuple[str, ...] = ()) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
        if name in hidden:
            ws.sheet_state = "hidden"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _xlsm(xlsx: bytes) -> bytes:
    """O mesmo arquivo com o tipo de conteúdo do Excel com macros e um vbaProject.bin dentro."""
    src, out = zipfile.ZipFile(io.BytesIO(xlsx)), io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = data.decode().replace(
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                    "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
                ).replace("<Default ", '<Default Extension="bin" ContentType="application/vnd.ms-office.vbaProject"/><Default ', 1).encode()
            dst.writestr(item, data)
        dst.writestr("xl/vbaProject.bin", b"\x00MACRO que nunca deve rodar\x00")
    return out.getvalue()


# ---------------------------------------------------------------------------
# Excel moderno
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_xlsx_title_rows_numeric_phone_and_extra_columns(client, db_session, make_user):
    tid, headers = await make_user()
    data = _xlsx({"Clientes": [
        ["Lista de clientes - dezembro"],
        [],
        ["Nome", "Celular", "Cidade", "Nome da Loja", "Opt-in", "Email"],
        ["Ana Souza", 5583991110001, "João Pessoa", "Casa Azul", True, "ANA@X.COM"],
        ["Bruno", "(83) 99111-0002", "Patos", "Mercado", "não", None],
        [None, 83991110003.0, "Sousa", None, "sim", None],
        [None, None, None, None, None, None],
        ["Duplicado", 5583991110001, "x", "y", "sim", None],
        ["Sem telefone", "abc", None, None, None, None],
    ]})
    resp = await _import(client, headers, data)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["created"], body["skipped"], body["invalid"], body["total"]) == (3, 1, 1, 5)
    assert body["sheet"] == "Clientes"

    leads = await _leads(db_session, tid)
    ana = leads["5583991110001"]
    assert (ana.name, ana.email, ana.whatsapp_opt_in) == ("Ana Souza", "ana@x.com", True)
    assert lead_vars.custom_fields(ana) == {"cidade": "João Pessoa", "nome_da_loja": "Casa Azul"}
    assert leads["5583991110002"].whatsapp_opt_in is False
    sem_nome = leads["5583991110003"]  # telefone veio como número decimal do Excel
    assert sem_nome.name == "5583991110003" and sem_nome.whatsapp_opt_in is True


@pytest.mark.asyncio
async def test_xlsm_reads_values_and_ignores_macros(client, db_session, make_user):
    tid, headers = await make_user()
    data = _xlsm(_xlsx({"Contatos": [["nome", "telefone"], ["Carla", 5583992220001]]}))
    assert b"MACRO" in zipfile.ZipFile(io.BytesIO(data)).read("xl/vbaProject.bin")
    resp = await _import(client, headers, data, "contatos.xlsm")
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 1
    assert "5583992220001" in await _leads(db_session, tid)


@pytest.mark.asyncio
async def test_picks_first_visible_sheet_with_a_phone_column(client, db_session, make_user):
    tid, headers = await make_user()
    data = _xlsx({
        "Oculta": [["telefone"], [5583990000001]],
        "Resumo": [["Total de clientes", 1]],
        "Clientes": [["nome", "telefone"], ["Dora", 5583990000002]],
    }, hidden=("Oculta",))
    resp = await _import(client, headers, data)
    assert resp.status_code == 200, resp.text
    assert resp.json()["sheet"] == "Clientes"
    assert list(await _leads(db_session, tid)) == ["5583990000002"]


# ---------------------------------------------------------------------------
# Excel antigo, XML do Excel, LibreOffice, HTML
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_legacy_xls(client, db_session, make_user):
    tid, headers = await make_user()
    resp = await _import(client, headers, (FIXTURES / "leads.xls").read_bytes(), "antigo.xls")
    assert resp.status_code == 200, resp.text
    assert (resp.json()["created"], resp.json()["sheet"]) == (3, "Clientes")
    leads = await _leads(db_session, tid)
    ana = leads["5583991110001"]
    assert ana.whatsapp_opt_in is True
    assert lead_vars.custom_fields(ana) == {"cidade": "João Pessoa", "cadastro": "05/11/2026"}
    assert leads["5583991110002"].whatsapp_opt_in is False


XML_2003 = """<?xml version="1.0"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"
 xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
 <Worksheet ss:Name="Oculta"><WorksheetOptions><Visible>SheetHidden</Visible></WorksheetOptions>
  <Table><Row><Cell><Data ss:Type="String">telefone</Data></Cell></Row>
   <Row><Cell><Data ss:Type="Number">5583993330099</Data></Cell></Row></Table></Worksheet>
 <Worksheet ss:Name="Clientes"><Table>
  <Row><Cell><Data ss:Type="String">Nome</Data></Cell><Cell><Data ss:Type="String">Telefone</Data></Cell>
       <Cell ss:Index="4"><Data ss:Type="String">Cidade</Data></Cell></Row>
  <Row><Cell><Data ss:Type="String">Elisa</Data></Cell><Cell><Data ss:Type="Number">5583993330001</Data></Cell>
       <Cell ss:Index="4"><Data ss:Type="String">Patos</Data></Cell></Row>
  <Row><Cell><Data ss:Type="String">Fábio</Data></Cell><Cell><Data ss:Type="Number">5.583993330002E12</Data></Cell></Row>
  <Row><Cell><Data ss:Type="String">Absurdo</Data></Cell><Cell><Data ss:Type="Number">1E+999999999</Data></Cell></Row>
 </Table></Worksheet>
</Workbook>"""


@pytest.mark.asyncio
async def test_excel_2003_xml_with_skipped_columns(client, db_session, make_user):
    tid, headers = await make_user()
    resp = await _import(client, headers, XML_2003.encode("utf-8"), "planilha.xml")
    assert resp.status_code == 200, resp.text
    assert (resp.json()["created"], resp.json()["invalid"]) == (2, 1)
    leads = await _leads(db_session, tid)
    assert lead_vars.custom_fields(leads["5583993330001"]) == {"cidade": "Patos"}
    assert "5583993330002" in leads and "5583993330099" not in leads


ODS_CONTENT = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0">
 <office:automatic-styles>
  <style:style style:name="ta_oculta" style:family="table"><style:table-properties table:display="false"/></style:style>
 </office:automatic-styles>
 <office:body><office:spreadsheet>
  <table:table table:name="Oculta" table:style-name="ta_oculta">
   <table:table-row><table:table-cell office:value-type="string"><text:p>telefone</text:p></table:table-cell></table:table-row>
   <table:table-row><table:table-cell office:value-type="float" office:value="5583994440099"><text:p>x</text:p></table:table-cell></table:table-row>
  </table:table>
  <table:table table:name="Clientes">
   <table:table-row>
    <table:table-cell office:value-type="string"><text:p>Nome</text:p></table:table-cell>
    <table:table-cell office:value-type="string"><text:p>WhatsApp</text:p></table:table-cell>
    <table:table-cell office:value-type="string"><text:p>Opt-in</text:p></table:table-cell>
    <table:table-cell table:number-columns-repeated="1021"/>
   </table:table-row>
   <table:table-row>
    <table:table-cell office:value-type="string"><text:p>Gil</text:p></table:table-cell>
    <table:table-cell office:value-type="float" office:value="5583994440001"><text:p>5,58E+12</text:p></table:table-cell>
    <table:table-cell office:value-type="boolean" office:boolean-value="true"><text:p>TRUE</text:p></table:table-cell>
    <table:table-cell table:number-columns-repeated="1021"/>
   </table:table-row>
   <table:table-row>
    <table:table-cell office:value-type="string"><text:p>Helena</text:p></table:table-cell>
    <table:table-cell office:value-type="string"><text:p>(83) 99444-0002</text:p></table:table-cell>
   </table:table-row>
   <table:table-row table:number-rows-repeated="1048000"><table:table-cell table:number-columns-repeated="1024"/></table:table-row>
  </table:table>
 </office:spreadsheet></office:body>
</office:document-content>"""


@pytest.mark.asyncio
async def test_ods_libreoffice(client, db_session, make_user):
    tid, headers = await make_user()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        z.writestr("content.xml", ODS_CONTENT)
    resp = await _import(client, headers, buf.getvalue(), "lista.ods")
    assert resp.status_code == 200, resp.text
    assert (resp.json()["created"], resp.json()["sheet"]) == (2, "Clientes")
    leads = await _leads(db_session, tid)
    assert leads["5583994440001"].whatsapp_opt_in is True
    assert "5583994440002" in leads and "5583994440099" not in leads


@pytest.mark.asyncio
async def test_html_table_saved_as_xls(client, db_session, make_user):
    tid, headers = await make_user()
    html = (
        '<html xmlns:o="urn:schemas-microsoft-com:office:office"><head>'
        '<meta http-equiv="Content-Type" content="text/html; charset=windows-1252"></head><body>'
        '<table border=1><tr><th>Nome</th><th>Telefone</th><th>Cidade</th></tr>'
        '<tr><td>José</td><td>83995550001</td><td>João&nbsp;Pessoa</td></tr>'
        '<tr><td>Íris</td><td>83995550002</td><td>Patos</td></table></body></html>'  # sem </tr> nem </table>... fecha no fim
    )
    resp = await _import(client, headers, html.encode("cp1252"), "relatorio.xls")
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 2
    leads = await _leads(db_session, tid)
    assert leads["5583995550001"].name == "José"
    assert lead_vars.custom_fields(leads["5583995550001"]) == {"cidade": "João Pessoa"}


# ---------------------------------------------------------------------------
# Texto e extensão errada
# ---------------------------------------------------------------------------

TEXTS = {
    "csv-cp1252-ponto-e-virgula": "nome;telefone\nJoão;(83) 99666-0001\n".encode("cp1252"),
    "csv-utf8-virgula": "nome,telefone\nJoão,(83) 99666-0001\n".encode("utf-8-sig"),
    "tsv": "nome\ttelefone\nJoão\t(83) 99666-0001\n".encode("utf-8"),
    "utf16": "nome;telefone\nJoão;(83) 99666-0001\n".encode("utf-16"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", TEXTS)
async def test_text_formats(client, db_session, make_user, kind):
    tid, headers = await make_user()
    resp = await _import(client, headers, TEXTS[kind], "lista.txt")
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 1 and resp.json()["sheet"] is None
    assert (await _leads(db_session, tid))["5583996660001"].name == "João"


@pytest.mark.asyncio
async def test_format_comes_from_content_not_extension(client, db_session, make_user):
    tid, headers = await make_user()
    xlsx_named_csv = await _import(client, headers, _xlsx({"A": [["nome", "telefone"], ["Kai", 5583997770001]]}), "x.csv")
    csv_named_xlsx = await _import(client, headers, b"nome;telefone\nLia;83997770002\n", "x.xlsx")
    assert xlsx_named_csv.json()["created"] == 1 and csv_named_xlsx.json()["created"] == 1
    assert set(await _leads(db_session, tid)) == {"5583997770001", "5583997770002"}


@pytest.mark.asyncio
async def test_nul_character_is_removed(client, db_session, make_user):
    tid, headers = await make_user()  # o Postgres recusa \x00 em texto
    resp = await _import(client, headers, "nome;telefone\nAna\x00 Souza;83998880001\n".encode(), "x.csv")
    assert resp.status_code == 200, resp.text
    assert (await _leads(db_session, tid))["5583998880001"].name == "Ana Souza"


def test_cell_conversion():
    cell = spreadsheet._cell
    import datetime as dt
    assert cell(5583991110001.0) == "5583991110001" and cell(12.5) == "12.5" and cell(7) == "7"
    assert cell(float("nan")) == "" and cell(float("inf")) == ""
    assert cell(True) == "sim" and cell(False) == "não" and cell(None) == ""
    assert cell(dt.datetime(2026, 11, 5)) == "05/11/2026"
    assert cell(dt.datetime(2026, 11, 5, 14, 30)) == "05/11/2026 14:30"
    assert cell("  texto\x00\x07 ") == "texto" and len(cell("a" * 5000)) == spreadsheet.MAX_CELL_CHARS


# ---------------------------------------------------------------------------
# Erros e limites: sempre 400 com mensagem clara, nunca 500
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_missing_phone_column_lists_the_columns_found(client, make_user):
    _, headers = await make_user()
    resp = await _import(client, headers, _xlsx({"A": [["Nome", "E-mail", "Cidade"], ["Ana", "a@x.com", "Patos"]]}))
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "coluna de telefone" in detail and "Nome, E-mail, Cidade" in detail


@pytest.mark.asyncio
async def test_unreadable_files_are_rejected_politely(client, make_user):
    _, headers = await make_user()
    cases = {
        "protegido por senha ou antigo corrompido": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600,
        "zip truncado": b"PK\x03\x04" + b"\x00" * 40,
        "zip qualquer": _zip({"leia-me.txt": b"oi"}),
        "xml que não é planilha": b'<?xml version="1.0"?><nota><valor>1</valor></nota>',
    }
    for label, data in cases.items():
        resp = await _import(client, headers, data, "arquivo.xlsx")
        assert resp.status_code == 400, label
        assert resp.json()["detail"], label
    assert "senha" in (await _import(client, headers, cases["protegido por senha ou antigo corrompido"])).json()["detail"]


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_xlsb_gets_a_helpful_message(client, make_user):
    _, headers = await make_user()
    resp = await _import(client, headers, _zip({"xl/workbook.bin": b"x", "[Content_Types].xml": b"<x/>"}), "a.xlsb")
    assert resp.status_code == 400 and ".xlsx" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_empty_file(client, make_user):
    _, headers = await make_user()
    resp = await _import(client, headers, b"  \n ", "vazio.csv")
    assert resp.status_code == 400 and "vazia" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_xml_with_entities_is_refused(client, make_user):
    _, headers = await make_user()
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">]>'
        '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet><Table><Row><Cell>'
        '<Data>&lol2;&lol2;</Data></Cell></Row></Table></Worksheet></Workbook>'
    )
    resp = await _import(client, headers, bomb.encode(), "bomba.xml")
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_size_limits(client, make_user, monkeypatch):
    _, headers = await make_user()
    good = _xlsx({"A": [["nome", "telefone"], ["Ana", 5583991110001], ["Bia", 5583991110002], ["Cris", 5583991110003]]})

    monkeypatch.setattr(spreadsheet, "MAX_BYTES", 100)
    resp = await _import(client, headers, good)
    assert resp.status_code == 400 and "grande demais" in resp.json()["detail"]
    monkeypatch.undo()

    monkeypatch.setattr(spreadsheet, "MAX_UNZIPPED", 1000)  # zip pequeno que explode ao abrir
    resp = await _import(client, headers, good)
    assert resp.status_code == 400 and "grande demais" in resp.json()["detail"]
    monkeypatch.undo()

    monkeypatch.setattr(spreadsheet, "MAX_ROWS", 2)
    resp = await _import(client, headers, good)
    assert resp.status_code == 400 and "50.000 linhas" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_only_admins_import(client, make_user):
    _, headers = await make_user(role="agent")
    resp = await _import(client, headers, b"nome;telefone\nAna;83991110001\n", "x.csv")
    assert resp.status_code == 403
