"""Inconformidades apontadas pela tesouraria em 12/2026 (saldo, dois depósitos no
mesmo mês, conta em entrada e saída, impressão do balancete, quadro de inativos).

Rodar em webapp/backend:  python -m pytest tests
"""
import io
import uuid
from datetime import date

import openpyxl
import pytest

import main
import models
from database import SessionLocal
from test_pagamento_mes_ja_pago import client, lancar, membro_id  # noqa: F401 (fixture)


@pytest.fixture(autouse=True)
def banco_limpo():
    db = SessionLocal()
    for tabela in (models.DabbRemessaItem, models.DabbRemessa, models.Conciliacao, models.Transacao,
                   models.Pagamento, models.Despesa, models.OutraRenda, models.SaldoMensal):
        db.query(tabela).delete()
    db.commit()
    db.close()


def lancamentos(membro_id, competencia):
    db = SessionLocal()
    try:
        return db.query(models.Pagamento).filter(
            models.Pagamento.membro_id == membro_id, models.Pagamento.mes_referencia == competencia
        ).all()
    finally:
        db.close()


def balancete(mes):
    r = client.get("/api/financeiro/balancete", params={"mes_referencia": mes})
    assert r.status_code == 200, r.text
    return r.json()


# ── 1. Saldo que passa para o mês seguinte é o saldo final ────────────────────
def test_saldo_anterior_e_o_saldo_final_do_mes_anterior(membro_id):
    assert client.put("/api/saldo-inicial", json={"mes_referencia": "2026-01", "valor_saldo_inicial": 1000}).status_code == 200
    lancar(membro_id, 35, "2026-01-10", ["2026-01"])
    db = SessionLocal()
    db.add(models.Despesa(id=str(uuid.uuid4()), descricao="Luz", valor=100, mes_referencia="2026-01",
                          data_despesa=date(2026, 1, 15)))
    db.add(models.Despesa(id=str(uuid.uuid4()), descricao="Água", valor=10, mes_referencia="2026-02",
                          data_despesa=date(2026, 2, 15)))
    db.commit()
    db.close()

    jan = balancete("2026-01")
    assert jan["saldo_final"] == 935
    fev = balancete("2026-02")
    assert fev["saldo_anterior"] == 935
    assert balancete("2026-03")["saldo_anterior"] == 925


# ── 2/3. Dois depósitos no mesmo mês, nada de mês anterior é apagado ──────────
def test_dois_depositos_no_mesmo_mes_para_meses_diferentes(membro_id):
    # Pedro Orestes, março/2026: dia 01 paga fevereiro, dia 30 paga março.
    assert lancar(membro_id, 33, "2026-03-01", ["2026-02"]).status_code == 200
    assert lancar(membro_id, 39, "2026-03-30", ["2026-03"]).status_code == 200
    assert balancete("2026-03")["total_mensalidades"] == 72
    assert balancete("2026-03")["qtd_pagantes"] == 1


def test_complemento_no_mesmo_mes_soma_sem_apagar(membro_id):
    # Edino, junho/2026: R$ 105 de abr–jun e depois R$ 6 de diferença de junho.
    lancar(membro_id, 105, "2026-06-06", ["2026-04", "2026-05", "2026-06"])
    r = lancar(membro_id, 6, "2026-06-15", ["2026-06"])
    assert r.status_code == 409
    assert lancar(membro_id, 6, "2026-06-15", ["2026-06"], complemento=True).status_code == 200

    junho = lancamentos(membro_id, "2026-06")
    assert sorted(float(p.valor_pago) for p in junho) == [6, 35]
    assert balancete("2026-06")["total_mensalidades"] == 111

    painel = client.get("/api/pagamentos/painel", params={"mes_referencia": "2026-06"}).json()
    linha = next(i for i in painel if i["membro_id"] == membro_id)
    assert (linha["status"], linha["valor_pago"]) == ("pago", 41)


def test_complemento_em_outro_mes_fica_no_mes_do_deposito(membro_id):
    lancar(membro_id, 30, "2026-05-07", ["2026-01"])
    lancar(membro_id, 5, "2026-07-02", ["2026-01"], complemento=True)
    assert balancete("2026-05")["total_mensalidades"] == 30
    assert balancete("2026-07")["total_mensalidades"] == 5


def test_correcao_apaga_o_complemento_do_mes(membro_id):
    lancar(membro_id, 33, "2026-06-06", ["2026-06"])
    lancar(membro_id, 2, "2026-06-15", ["2026-06"], complemento=True)
    assert lancar(membro_id, 35, "2026-06-06", ["2026-06"], substituir_pagos=True).status_code == 200
    assert [float(p.valor_pago) for p in lancamentos(membro_id, "2026-06")] == [35]


def test_saldo_acumulado_conta_o_complemento(membro_id):
    lancar(membro_id, 33, "2026-06-06", ["2026-06"])
    lancar(membro_id, 2, "2026-06-15", ["2026-06"], complemento=True)
    assert balancete("2026-07")["saldo_anterior"] == 35


# ── 4. Mesma conta em entrada e em saída ─────────────────────────────────────
def test_mesma_conta_em_entrada_e_saida():
    codigo = f"9.{uuid.uuid4().int % 100000}"
    r1 = client.post("/api/contas", json={"codigo": codigo, "nome": "Festa", "tipo": "entrada"})
    r2 = client.post("/api/contas", json={"codigo": codigo, "nome": "Festa", "tipo": "saida"})
    assert (r1.status_code, r2.status_code) == (200, 200), r2.text
    assert client.post("/api/contas", json={"codigo": codigo, "nome": "Festa", "tipo": "saida"}).status_code == 400

    # a rotina de inicialização não junta as duas
    main._ensure_financeiro_columns_and_seed_contas()
    db = SessionLocal()
    tipos = sorted(t for (t,) in db.query(models.PlanoConta.tipo).filter(models.PlanoConta.codigo == codigo))
    db.close()
    assert tipos == ["entrada", "saida"]

    # trocar o tipo para um que já existe com o mesmo código é recusado
    assert client.put(f"/api/contas/{r1.json()['id']}", json={"tipo": "saida"}).status_code == 400


# ── 5. Balancete impresso em uma página A4 retrato ───────────────────────────
def test_balancete_excel_cabe_em_uma_pagina_retrato():
    r = client.get("/api/relatorios/balancete", params={"mes_referencia": "2026-03"})
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    assert ws.page_setup.orientation == "portrait"
    assert ws.sheet_properties.pageSetUpPr.fitToPage
    assert (ws.page_setup.fitToWidth, ws.page_setup.fitToHeight) == (1, 1)


# ── 7. Quadro de mensalidades com filtro de situação ─────────────────────────
def test_quadro_filtra_ativos_e_inativos(membro_id):
    db = SessionLocal()
    inativo = models.Membro(id=str(uuid.uuid4()), nome_completo="Zé Inativo Teste", status="inativo")
    db.add(inativo)
    db.commit()
    inativo_id = inativo.id
    db.close()
    lancar(membro_id, 35, "2026-03-05", ["2026-03"])
    lancar(inativo_id, 70, "2026-02-05", ["2026-01", "2026-02"])

    def nomes(situacao):
        r = client.get("/api/relatorios/pagamentos-quadro", params={"ano": 2026, "situacao": situacao})
        assert r.status_code == 200, r.text
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        return {row[1]: row for row in ws.iter_rows(min_row=4, values_only=True) if row[1] and row[0]}

    assert "Zé Inativo Teste" in nomes("todos")
    so_inativos = nomes("inativos")
    assert set(so_inativos) == {"Zé Inativo Teste"}
    assert so_inativos["Zé Inativo Teste"][3:6] == ("X", "X", None)
    assert "Zé Inativo Teste" not in nomes("ativos")
    assert "Associado Teste" in nomes("ativos")
