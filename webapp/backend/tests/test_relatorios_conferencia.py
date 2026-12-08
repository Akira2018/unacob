"""Relatórios de conferência: depósitos sem débito automático e quadro de meses pagos."""
import io

import openpyxl
import pytest

import models
from database import SessionLocal
from test_importacao_bancaria import associado, importar, linha_ret  # noqa: F401 (fixture)
from test_pagamento_mes_ja_pago import client, lancar, membro_id  # noqa: F401 (fixture)


@pytest.fixture(autouse=True)
def banco_limpo():
    db = SessionLocal()
    for tabela in (models.DabbRemessaItem, models.DabbRemessa, models.Conciliacao, models.Transacao, models.Pagamento, models.Membro):
        db.query(tabela).delete()
    db.commit()
    db.close()


def planilha(caminho, **params):
    r = client.get(f"/api/relatorios/{caminho}", params=params)
    assert r.status_code == 200, r.text
    return openpyxl.load_workbook(io.BytesIO(r.content))


def linhas(ws):
    return [list(r) for r in ws.iter_rows(min_row=4, values_only=True)]


def test_deposito_de_varios_meses_sai_em_uma_linha_com_o_valor_total(membro_id):
    lancar(membro_id, 107, "2026-03-12", ["2026-01", "2026-02", "2026-03"], forma_pagamento="pix")
    deposito, total = linhas(planilha("pagamentos-manuais", mes_referencia="2026-03").active)
    assert deposito[4:] == [None, 107, 107, None]
    assert total[4:7] == [0, 107, 107]
    assert len(linhas(planilha("pagamentos-manuais", mes_referencia="2026-01").active)) == 1


def test_dinheiro_vai_para_tesouraria_e_mes_segue_o_credito_no_banco(membro_id):
    lancar(membro_id, 35, "2026-03-03", ["2026-01"], forma_pagamento="dinheiro")
    lancar(membro_id, 35, "2026-03-31", ["2026-02"], data_credito_banco="2026-04-01")
    assert linhas(planilha("pagamentos-manuais", mes_referencia="2026-03").active)[-1][4:7] == [35, 0, 35]
    assert linhas(planilha("pagamentos-manuais", mes_referencia="2026-04").active)[-1][4:7] == [0, 35, 35]


def test_debito_automatico_fica_fora_dos_depositos_e_entra_no_quadro(associado):
    assert importar(linha_ret(associado, 71)).status_code == 200
    assert len(linhas(planilha("pagamentos-manuais", mes_referencia="2026-09").active)) == 1
    assert linhas(planilha("pagamentos-quadro", ano=2026).active)[0][15] == 2


def test_avisa_quando_parte_do_deposito_foi_substituida(membro_id):
    lancar(membro_id, 175, "2026-06-23", [f"2026-0{n}" for n in range(1, 6)])
    assert linhas(planilha("pagamentos-manuais", mes_referencia="2026-06").active)[0][7] is None
    lancar(membro_id, 35, "2026-03-12", ["2026-01"], substituir_pagos=True)
    deposito = linhas(planilha("pagamentos-manuais", mes_referencia="2026-06").active)[0]
    assert deposito[6] == 140
    assert "175,00" in deposito[7]
    lancar(membro_id, 35, "2026-06-23", ["2026-06"])
    assert linhas(planilha("pagamentos-manuais", mes_referencia="2026-06").active)[0][6:] == [175, None]


def test_ano_completo_traz_resumo_e_uma_aba_por_mes(membro_id):
    lancar(membro_id, 70, "2026-02-05", ["2026-01", "2026-02"])
    wb = planilha("pagamentos-manuais", mes_referencia="2026-anual")
    assert len(wb.sheetnames) == 13
    resumo = linhas(wb["Resumo"])
    assert resumo[1] == ["Fevereiro/2026", 1, 0, 70, 70]
    assert resumo[-1] == ["TOTAL", 1, 0, 70, 70]


def test_quadro_marca_x_so_nos_meses_pagos(membro_id):
    db = SessionLocal()
    db.get(models.Membro, membro_id).cpf = "12345678909"
    db.add(models.Membro(id="saiu-sem-pagar", nome_completo="Zeca", status="inativo"))
    db.commit()
    db.close()
    lancar(membro_id, 70, "2026-03-05", ["2025-12", "2026-02"])
    lancar(membro_id, 35, "2026-03-05", ["2026-04"], status_pagamento="pendente")
    pessoa, total = linhas(planilha("pagamentos-quadro", ano=2026).active)
    assert pessoa[1:3] == ["Associado Teste", "123.456.789-09"]
    assert [i for i, v in enumerate(pessoa[3:15], 1) if v == "X"] == [2]
    assert total[3:15] == [0, 1] + [0] * 10


@pytest.mark.parametrize("mes", ["2026-13", "abc", "x-anual"])
def test_periodo_invalido(mes):
    assert client.get("/api/relatorios/pagamentos-manuais", params={"mes_referencia": mes}).status_code == 400
