"""Botão de auditoria: aponta erros de digitação e de lançamento, sem alterar nada."""
import io
import uuid
from datetime import date, timedelta

import openpyxl
import pytest

import auditoria
import main
import models
from auth import create_access_token
from database import SessionLocal
from test_pagamento_mes_ja_pago import client

CPF_OK = "529.982.247-25"


@pytest.fixture(autouse=True)
def banco_limpo():
    db = SessionLocal()
    for tabela in (models.DabbRemessaItem, models.DabbRemessa, models.Conciliacao, models.Transacao,
                   models.Pagamento, models.Despesa, models.OutraRenda, models.SaldoMensal,
                   models.AplicacaoFinanceira, models.Membro, models.HistoricoConfiguracaoDabb):
        db.query(tabela).delete()
    db.commit()
    db.close()


def gravar(modelo, **campos):
    db = SessionLocal()
    item = modelo(id=str(uuid.uuid4()), **campos)
    db.add(item)
    db.commit()
    novo_id = item.id
    db.close()
    return novo_id


def membro(**campos):
    return gravar(models.Membro, **{"nome_completo": "Ana Lima", "cpf": CPF_OK, "status": "ativo",
                                    "data_nascimento": date(1950, 1, 1), **campos})


def pagar(membro_id, mes, valor=35, dia=date(2026, 3, 10), **campos):
    return gravar(models.Pagamento, membro_id=membro_id, mes_referencia=mes, valor_pago=valor,
                  data_pagamento=dia, status_pagamento="pago", **campos)


def conta(tipo="saida"):
    db = SessionLocal()
    achada = db.query(models.PlanoConta).filter(models.PlanoConta.tipo == tipo).first()
    achada = achada.id if achada else None
    db.close()
    return achada or gravar(models.PlanoConta, codigo="9.99", nome="Teste", tipo=tipo)


def despesa(**campos):
    return gravar(models.Despesa, **{"descricao": "Luz", "fornecedor": "CPFL", "valor": 100, "conta_id": conta(),
                                     "data_despesa": date(2026, 3, 10), "mes_referencia": "2026-03", **campos})


def auditar(periodo="2026"):
    r = client.get("/api/relatorios/auditoria", params={"periodo": periodo})
    assert r.status_code == 200, r.text
    return r.json()["itens"]


def tipos(periodo="2026"):
    return [i["tipo"] for i in auditar(periodo)]


def test_lancamentos_corretos_nao_geram_ocorrencia():
    m = membro()
    pagar(m, "2026-02")
    pagar(m, "2026-03", data_credito_banco=date(2026, 3, 11))
    despesa()
    despesa(data_despesa=date(2026, 4, 10), mes_referencia="2026-04")
    assert auditar() == []


@pytest.mark.parametrize("valor, tipo", [
    (350, "Valor com possível erro de vírgula"), (3.5, "Valor com possível erro de vírgula"),
    (0, "Valor zerado ou negativo"), (53, "Mensalidade paga a maior"), (30, "Mensalidade paga a menor"),
])
def test_valor_da_mensalidade(valor, tipo):
    pagar(membro(), "2026-03", valor)
    assert tipos() == [tipo]


def test_complemento_que_fecha_a_mensalidade_nao_e_erro():
    m = membro()
    pagar(m, "2026-03", 20)
    pagar(m, "2026-03", 15, date(2026, 3, 20))
    assert tipos() == []


def test_mensalidade_em_duplicidade_e_mes_pulado():
    m = membro()
    pagar(m, "2026-01")
    pagar(m, "2026-03")
    pagar(m, "2026-03")
    assert tipos() == ["Mensalidade lançada em duplicidade", "Mês sem pagamento entre meses pagos"]
    assert tipos("2026-02") == ["Mês sem pagamento entre meses pagos"]


def test_datas_impossiveis_aparecem_em_qualquer_periodo():
    m = membro()
    pagar(m, "2026-03", dia=date.today() + timedelta(days=400))
    despesa(data_despesa=date(2062, 3, 1), mes_referencia="2062-03")
    assert tipos("2026-03").count("Data no futuro") == 2
    assert tipos("2026-05") == ["Data no futuro"]


def test_credito_antes_do_pagamento():
    pagar(membro(), "2026-03", data_credito_banco=date(2026, 2, 10))
    assert tipos() == ["Crédito no banco antes do pagamento"]


def test_despesas():
    for mes in range(1, 6):
        despesa(data_despesa=date(2026, mes, 10), mes_referencia=f"2026-{mes:02d}")
    despesa(data_despesa=date(2026, 6, 10), mes_referencia="2026-06", valor=1000)
    despesa(data_despesa=date(2026, 5, 10), mes_referencia="2026-05")
    despesa(descricao="Papel", data_despesa=date(2026, 7, 1), mes_referencia="2026-06", conta_id=None)
    assert sorted(tipos()) == sorted([
        "Lançamento em duplicidade", "Data fora do mês de referência",
        "Valor muito diferente do habitual", "Lançamento sem código de conta",
    ])


def test_conciliacao_com_valor_diferente_e_vinculo_quebrado():
    comum = {"data_extrato": date(2026, 3, 10), "mes_referencia": "2026-03", "tipo": "debito", "conciliado": True}
    gravar(models.Conciliacao, despesa_id=despesa(), valor_extrato=-110, descricao_extrato="CPFL", **comum)
    gravar(models.Conciliacao, despesa_id="nao-existe", valor_extrato=5, descricao_extrato="Tarifa", **comum)
    assert sorted(tipos()) == ["Ligado a um lançamento que não existe mais", "Valor do extrato diferente do lançamento"]


def test_saldo_digitado_diferente_do_calculado():
    gravar(models.SaldoMensal, mes_referencia="2026-02", valor_saldo_inicial=1000)
    despesa(data_despesa=date(2026, 2, 5), mes_referencia="2026-02")
    gravar(models.SaldoMensal, mes_referencia="2026-03", valor_saldo_inicial=950)
    (achado,) = auditar()
    assert achado["tipo"] == "Saldo inicial digitado diferente do calculado"
    assert "R$ 900,00" in achado["detalhe"]


def test_aplicacao_que_nao_fecha():
    gravar(models.AplicacaoFinanceira, produto="CDB", mes_referencia="2026-03", saldo_anterior=100,
           rendimento_bruto=10, impostos=1, saldo_atual=190)
    assert tipos() == ["Saldo da aplicação não fecha"]


def test_cadastro():
    membro(nome_completo="Beto", cpf="529.982.247-26", data_nascimento=date(2054, 1, 20), email="beto@hotmailcom")
    membro(nome_completo="Caio", email="não tem")
    membro(nome_completo="Caio Souza", status="inativo")
    achados = auditar("2026-03")
    assert sorted(i["tipo"] for i in achados) == [
        "CPF inválido", "Data de nascimento improvável", "E-mail inválido", "Mesmo CPF em mais de um cadastro"]
    assert any("1954" in i["sugestao"] for i in achados)


def test_cpf_valido():
    assert auditoria.cpf_valido(CPF_OK)
    assert not auditoria.cpf_valido("111.111.111-11")
    assert not auditoria.cpf_valido(None)


def test_relatorio_em_excel_e_texto_com_igual_nao_vira_formula():
    despesa(descricao="=1+1", conta_id=None)
    r = client.get("/api/relatorios/auditoria.xlsx", params={"periodo": "2026-03"})
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Resumo", "Ocorrências"]
    assert wb["Resumo"]["F5"].value == 1
    assert wb["Ocorrências"]["D4"].value == "=1+1"
    assert wb["Ocorrências"]["D4"].data_type == "s"


def test_periodo_invalido_e_perfil_assistente():
    assert client.get("/api/relatorios/auditoria", params={"periodo": "2026-13"}).status_code == 400
    uid = gravar(models.User, email=f"{uuid.uuid4()}@teste", role="assistente", ativo=True)
    cabecalho = {"Authorization": f"Bearer {create_access_token({'sub': uid})}"}
    for caminho in ("auditoria", "auditoria.xlsx", "auditoria-pagamentos"):
        r = client.get(f"/api/relatorios/{caminho}", params={"periodo": "2026"}, headers=cabecalho)
        assert r.status_code == 403
    assert main._is_finance_path("/api/relatorios/auditoria")
