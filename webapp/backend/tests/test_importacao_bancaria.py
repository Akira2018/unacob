"""Importação do banco: só baixa o que foi debitado e nunca apaga mês já pago.

Rodar em webapp/backend:  python -m pytest tests
"""
import itertools
from datetime import date

import pytest

import main
import models
from database import SessionLocal
from test_pagamento_mes_ja_pago import client, lancar, pagamentos, recebido

_codigos = itertools.count(29900001)


def nome_de(codigo):
    """Nome só de letras e sem palavras repetidas entre associados (o OFX casa por nome)."""
    letras = "".join(chr(ord("A") + int(d)) for d in codigo)
    return f"Zul{letras} Qua{letras}"


@pytest.fixture
def associado():
    db = SessionLocal()
    codigo = str(next(_codigos))
    membro = models.Membro(
        id=codigo, nome_completo=nome_de(codigo), status="ativo", codigo_dabb=codigo
    )
    db.add(membro)
    db.commit()
    db.close()
    return codigo


def linha_ret(codigo, valor, retorno="00", debito="20260831", livre="0730971787053688"):
    return f"F{codigo:<25}188100000000016504{debito}{round(valor * 100):015d}{retorno}{livre}".ljust(149) + "0"


def importar(*linhas, credito="2026-09-02", nome="DBT.ret"):
    texto = "\r\n".join(["A212339".ljust(150), *linhas, "Z".ljust(150)])
    dados = {"data_lancamento": credito} if credito else {}
    return client.post("/api/conciliacao/importar/extrato", files={"file": (nome, texto.encode())}, data=dados)


def importar_ofx(nome, valor, data, doc):
    ofx = (
        f"<OFX><STMTTRN><TRNTYPE>CREDIT<DTPOSTED>{data}<TRNAMT>{valor}<FITID>{doc}<CHECKNUM>{doc}"
        f"<MEMO>PIX RECEBIDO {nome}</STMTTRN></OFX>"
    )
    r = client.post("/api/conciliacao/importar/extrato", files={"file": ("e.ofx", ofx.encode())})
    assert r.status_code == 200, r.text
    return r.json()


def test_debito_efetuado_quita_bimestre_no_mes_do_credito(associado):
    r = importar(linha_ret(associado, 71)).json()
    assert r["total_debitado"] == 71 and r["debitos_recusados"] == []
    assert {m: float(p.valor_pago) for m, p in pagamentos(associado).items()} == {"2026-07": 35, "2026-08": 35}
    assert recebido(associado, "2026-09") == 70


@pytest.mark.parametrize("retorno", ["01", "30", "99"])
def test_debito_recusado_nao_e_recebimento(associado, retorno):
    r = importar(linha_ret(associado, 71, retorno)).json()
    assert r["total_debitado"] == 0
    assert [x["codigo_dabb"] for x in r["debitos_recusados"]] == [associado]
    assert pagamentos(associado) == {}


def test_linha_com_letras_no_campo_livre_e_lida(associado):
    r = importar(linha_ret(associado, 71, livre="67E-417781637605250042671")).json()
    assert r["linhas_invalidas"] == 0 and len(pagamentos(associado)) == 2


def test_nao_apaga_mes_pago_por_fora(associado):
    for mes in ["2026-01", "2026-02", "2026-03", "2026-04", "2026-06"]:
        assert lancar(associado, 35, "2026-06-10", [mes]).status_code == 200
    assert lancar(associado, 35, "2026-07-22", ["2026-07"]).status_code == 200
    importar(linha_ret(associado, 71))
    pags = pagamentos(associado)
    assert pags["2026-07"].data_pagamento == date(2026, 7, 22)
    # O débito foi para os meses que estavam em aberto.
    assert {m for m, p in pags.items() if p.data_pagamento == date(2026, 9, 2)} == {"2026-05", "2026-08"}


def test_atraso_de_antes_do_reajuste_usa_o_valor_da_epoca(associado):
    importar(linha_ret(associado, 137, debito="20260227"), credito="2026-03-03")
    assert {m: float(p.valor_pago) for m, p in pagamentos(associado).items()} == {
        "2025-11": 33, "2025-12": 33, "2026-01": 35, "2026-02": 35,
    }


def test_importar_duas_vezes_nao_duplica(associado):
    importar(linha_ret(associado, 71))
    r = importar(linha_ret(associado, 71), credito="2026-09-03").json()
    assert r["linhas_duplicadas"] == 1
    assert len(pagamentos(associado)) == 2 and recebido(associado, "2026-09") == 70


def test_reimportar_recupera_debito_que_ficou_sem_baixa(associado):
    importar(linha_ret(associado, 71))
    db = SessionLocal()
    db.query(models.Conciliacao).filter(
        models.Conciliacao.descricao_extrato.like(f"%{associado}")
    ).update({"pagamento_id": None}, synchronize_session=False)
    db.query(models.Pagamento).filter(models.Pagamento.membro_id == associado).delete()
    db.commit()
    db.close()
    r = importar(linha_ret(associado, 71)).json()
    assert r["total_baixas_automaticas"] == 1 and recebido(associado, "2026-09") == 70


@pytest.mark.parametrize("credito", [None, "2026-08-30", "2026-12-08"])
def test_ret_exige_data_de_credito_coerente(associado, credito):
    assert importar(linha_ret(associado, 71), credito=credito).status_code == 400
    assert pagamentos(associado) == {}


def test_remessa_rem_e_recusada(associado):
    r = importar(linha_ret(associado, 71).replace("F", "E", 1), nome="DBT.rem")
    assert r.status_code == 400 and "REM" in r.json()["detail"]


def test_pdf_identifica_debito_recusado():
    bloco = (
        "Nome..................: FULANO\nIdentificador P/Débito: 29800001\nBanco.................: 001\n"
        "Data..................: 27/02/2026 Valor: 71,00\nSituação..............: {}\n"
    )
    texto = bloco.format("Débito Efetuado") + bloco.format("Débito não efetuado - Sem contrato de débito automático")
    assert [(t["codigo_dabb"], t["valor"], t["motivo_recusa"]) for t in main._iterar_transacoes_pdf_bb(texto)] == [
        ("29800001", 71, None), ("29800001", 71, "Sem contrato de débito automático"),
    ]


def test_ofx_liga_ao_pagamento_ja_digitado(associado):
    nome = nome_de(associado)
    lancar(associado, 70, "2026-08-03", ["2026-06", "2026-07"])
    r = importar_ofx(nome, "70.00", "20260804", f"a{associado}")
    assert r["total_baixas_automaticas"] == 1
    assert set(pagamentos(associado)) == {"2026-06", "2026-07"} and recebido(associado, "2026-08") == 70


def test_ofx_nao_grava_sobre_mes_pago_nem_adivinha_valor(associado):
    nome = nome_de(associado)
    lancar(associado, 35, "2026-07-10", ["2026-08"])
    assert importar_ofx(nome, "35.00", "20260820", f"b{associado}")["total_a_conferir"] == 1
    assert importar_ofx(nome, "300.00", "20260920", f"c{associado}")["total_baixas_automaticas"] == 0
    assert set(pagamentos(associado)) == {"2026-08"} and recebido(associado, "2026-07") == 35


def test_remessa_com_mes_pago_por_fora_depois_de_gerada(associado):
    db = SessionLocal()
    db.add(models.DabbRemessa(
        id=f"r{associado}", arquivo_nome="x.rem", sequencial_arquivo=1, mes_inicio="2026-07", mes_fim="2026-08",
        data_debito=date(2026, 8, 31), valor_total=71, quantidade_registros=1,
    ))
    db.add(models.DabbRemessaItem(
        id=f"i{associado}", remessa_id=f"r{associado}", membro_id=associado, codigo_dabb=associado,
        valor_competencias=70, taxa_bancaria=1, valor_total=71, quantidade_competencias=2,
        competencias_json='["2026-07", "2026-08"]', status="gerada",
    ))
    db.commit()
    db.close()
    lancar(associado, 35, "2026-08-10", ["2026-07"])
    importar(linha_ret(associado, 71))
    assert recebido(associado, "2026-08") == 35 and recebido(associado, "2026-09") == 70
    db = SessionLocal()
    assert db.get(models.DabbRemessaItem, f"i{associado}").status == "baixada"
    db.close()
