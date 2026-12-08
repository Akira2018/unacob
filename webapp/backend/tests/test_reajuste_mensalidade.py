"""Reajuste: o valor novo só vale a partir do mês escolhido; meses antigos não mudam.

Usa meses fixos e congela "hoje" em 10/12/2026 (antes da vigência).
"""
import io
from datetime import date

import openpyxl
import pytest

import main
import models
from database import SessionLocal
from test_importacao_bancaria import associado, importar, linha_ret  # noqa: F401 (fixture)
from test_pagamento_mes_ja_pago import client, lancar, pagamentos


def congelar(monkeypatch, *ymd):
    class Hoje(date):
        @classmethod
        def today(cls):
            return date(*ymd)
    monkeypatch.setattr(main, "date", Hoje)


@pytest.fixture(autouse=True)
def dezembro(monkeypatch):
    congelar(monkeypatch, 2026, 12, 10)
    yield
    db = SessionLocal()
    db.query(models.HistoricoConfiguracaoDabb).delete()
    db.query(models.ConfiguracaoSistema).delete()
    db.commit()
    db.close()


def reajustar(valor, vigencia):
    return client.put("/api/configuracoes/dabb", json={"valor_mensal_padrao": valor, "vigencia": vigencia})


def valor_em(*meses):
    db = SessionLocal()
    try:
        return [main._get_dabb_valor_mensal_padrao_para_mes(db, m) for m in meses]
    finally:
        db.close()


def config():
    return client.get("/api/configuracoes/dabb").json()


def valores(membro_id):
    return {m: float(p.valor_pago) for m, p in sorted(pagamentos(membro_id).items())}


def test_salvar_em_dezembro_para_janeiro_nao_muda_dezembro():
    assert reajustar(40, "2027-01").status_code == 200
    assert valor_em("2025-12", "2026-11", "2026-12", "2027-01", "2027-12") == [33, 35, 35, 40, 40]
    assert config()["valor_mensal_padrao"] == 35
    assert config()["reajuste_agendado"] == {"valor": 40, "vigencia": "2027-01"}


def test_valor_novo_passa_a_valer_sozinho(monkeypatch):
    reajustar(40, "2027-01")
    congelar(monkeypatch, 2027, 1, 1)
    assert config()["valor_mensal_padrao"] == 40 and config()["reajuste_agendado"] is None


def test_exige_o_mes_de_inicio():
    for vigencia in (None, "", "2027-13", "2025-06"):
        assert reajustar(40, vigencia).status_code == 400
    assert valor_em("2027-01") == [35]


def test_remarcar_substitui_e_cancelar_volta_ao_valor_atual():
    reajustar(40, "2027-01")
    reajustar(42, "2027-03")
    assert valor_em("2027-01", "2027-02", "2027-03") == [35, 35, 42]
    assert client.delete("/api/configuracoes/dabb/reajuste-agendado").status_code == 200
    assert valor_em("2026-12", "2027-03") == [35, 35]


def test_corrigir_valor_errado_ja_em_vigor(monkeypatch):
    reajustar(40, "2027-01")
    congelar(monkeypatch, 2027, 2, 5)
    reajustar(38, "2027-01")
    assert valor_em("2026-12", "2027-01", "2027-02") == [35, 38, 38]
    reajustar(35, "2027-01")
    assert valor_em("2026-12", "2027-01", "2027-02") == [35, 35, 35]


def test_segundo_reajuste_preserva_o_primeiro(monkeypatch):
    reajustar(40, "2027-01")
    congelar(monkeypatch, 2027, 12, 10)
    reajustar(44, "2028-01")
    assert valor_em("2026-12", "2027-06", "2027-12", "2028-01") == [35, 40, 40, 44]


def test_mudar_so_a_taxa_nao_mexe_no_reajuste_agendado():
    reajustar(40, "2027-01")
    r = client.put("/api/configuracoes/dabb", json={"valor_mensal_padrao": 35, "taxa_bancaria_bimestral": 1.5})
    assert r.status_code == 200 and config()["taxa_bancaria_bimestral"] == 1.5
    assert valor_em("2026-12", "2027-01") == [35, 40]


def test_limpar_historico_nao_apaga_o_valor_de_cada_epoca(monkeypatch):
    reajustar(40, "2027-01")
    congelar(monkeypatch, 2027, 2, 5)
    client.delete("/api/configuracoes/dabb/historico")
    assert valor_em("2026-12", "2027-01") == [35, 40]


def test_debito_com_atraso_de_antes_do_reajuste(associado, monkeypatch):  # noqa: F811
    reajustar(40, "2027-01")
    congelar(monkeypatch, 2027, 3, 2)
    importar(linha_ret(associado, 151, debito="20270226"), credito="2027-03-02")
    assert valores(associado) == {"2026-11": 35, "2026-12": 35, "2027-01": 40, "2027-02": 40}


def test_debito_de_nov_dez_depois_de_agendar(associado):  # noqa: F811
    reajustar(40, "2027-01")
    importar(linha_ret(associado, 71, debito="20261230"), credito="2027-01-04")
    assert valores(associado) == {"2026-11": 35, "2026-12": 35}


def test_lancamento_manual_com_meses_dos_dois_valores(associado):  # noqa: F811
    reajustar(40, "2027-01")
    assert lancar(associado, 75, "2026-12-09", ["2026-12", "2027-01"]).status_code == 200
    assert valores(associado) == {"2026-12": 35, "2027-01": 40}


def previa(associado, mes):
    r = client.get("/api/relatorios/dabb-remessa-bimestral/previa", params={"mes_referencia": mes})
    return next(i for i in r.json()["itens"] if i["membro_id"] == associado)


def test_remessa_cobra_cada_mes_pelo_seu_valor(associado, monkeypatch):  # noqa: F811
    for mes in range(1, 11):
        lancar(associado, 35, "2026-10-05", [f"2026-{mes:02d}"])
    reajustar(40, "2027-01")
    assert previa(associado, "2026-12")["valor_total"] == 71
    congelar(monkeypatch, 2027, 2, 10)
    item = previa(associado, "2027-02")
    assert item["competencias"] == ["2026-11", "2026-12", "2027-01", "2027-02"] and item["valor_total"] == 151


def test_devedores_cobra_atraso_pelo_valor_da_epoca(associado, monkeypatch):  # noqa: F811
    for mes in range(1, 11):
        lancar(associado, 35, "2026-10-05", [f"2026-{mes:02d}"])
    reajustar(40, "2027-01")
    congelar(monkeypatch, 2027, 1, 15)
    params = {"mes_referencia": "2027-01", "formato": "json"}
    dev = next(
        d for d in client.get("/api/relatorios/devedores", params=params).json()["devedores"]
        if d["membro_id"] == associado
    )
    assert dev["total_devedor"] == 110 and dev["detalhe_valores"] == "2 x R$ 35,00 + 1 x R$ 40,00"
    excel = client.get("/api/relatorios/devedores", params={**params, "formato": "excel"})
    ws = openpyxl.load_workbook(io.BytesIO(excel.content)).active
    assert ws["H3"].value == "Cálculo" and any(c.value == dev["detalhe_valores"] for c in ws["H"])


def test_valor_proprio_aparece_no_aviso(associado):  # noqa: F811
    db = SessionLocal()
    db.get(models.Membro, associado).dabb_valor_mensalidade = 35
    db.commit()
    nome = db.get(models.Membro, associado).nome_completo
    db.close()
    assert {"nome": nome, "valor": 35} in config()["associados_valor_proprio"]
