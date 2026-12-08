"""Lançamento manual de mensalidade não pode apagar, sem aviso, um mês já pago.

Rodar em webapp/backend:  python -m pytest tests
"""
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
import models
from auth import get_current_user
from database import SessionLocal, engine

assert "teste.db" in str(engine.url)
models.Base.metadata.create_all(engine)
main.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
    id="teste", role="administrador", full_name="Teste"
)
client = TestClient(main.app)


@pytest.fixture
def membro_id():
    db = SessionLocal()
    membro = models.Membro(id=str(uuid.uuid4()), nome_completo="Associado Teste", status="ativo")
    db.add(membro)
    db.commit()
    mid = membro.id
    db.close()
    return mid


def lancar(membro_id, valor, data, competencias, **extra):
    return client.post("/api/pagamentos", json={
        "membro_id": membro_id, "valor_pago": valor, "data_pagamento": data,
        "mes_referencia": competencias[-1], "competencias": competencias,
        "status_pagamento": "pago", "forma_pagamento": "transferencia", **extra,
    })


def pagamentos(membro_id):
    db = SessionLocal()
    try:
        return {
            p.mes_referencia: p
            for p in db.query(models.Pagamento).filter(models.Pagamento.membro_id == membro_id)
        }
    finally:
        db.close()


def recebido(membro_id, mes):
    return round(sum(
        float(p.valor_pago) for p in pagamentos(membro_id).values()
        if str(p.data_credito_banco or p.data_pagamento).startswith(mes) and p.status_pagamento == "pago"
    ), 2)


def test_segundo_deposito_no_mesmo_mes_e_bloqueado(membro_id):
    assert lancar(membro_id, 35, "2026-08-03", ["2026-08"]).status_code == 200
    r = lancar(membro_id, 35, "2026-09-03", ["2026-08"])
    assert r.status_code == 409
    detalhe = r.json()["detail"]
    assert detalhe["codigo"] == "mes_ja_pago"
    assert [c["mes_referencia"] for c in detalhe["conflitos"]] == ["2026-08"]
    assert recebido(membro_id, "2026-08") == 35
    assert recebido(membro_id, "2026-09") == 0


def test_bloqueio_nao_grava_parte_dos_meses(membro_id):
    lancar(membro_id, 101, "2026-01-17", ["2025-11", "2025-12", "2026-01"])
    r = lancar(membro_id, 140, "2026-04-13", ["2026-01", "2026-02", "2026-03", "2026-04"])
    assert r.status_code == 409
    assert set(pagamentos(membro_id)) == {"2025-11", "2025-12", "2026-01"}
    assert recebido(membro_id, "2026-01") == 101


def test_correcao_confirmada_substitui_e_guarda_historico(membro_id):
    lancar(membro_id, 35, "2026-08-03", ["2026-08"], data_credito_banco="2026-08-04")
    r = lancar(membro_id, 37, "2026-08-05", ["2026-08"], data_credito_banco=None, substituir_pagos=True)
    assert r.status_code == 200
    p = pagamentos(membro_id)["2026-08"]
    assert (float(p.valor_pago), p.data_pagamento, p.data_credito_banco) == (37, date(2026, 8, 5), None)
    assert "R$ 35.00 em 04/08/2026" in p.observacoes

    lancar(membro_id, 36, "2026-08-06", ["2026-08"], substituir_pagos=True)
    obs = pagamentos(membro_id)["2026-08"].observacoes
    assert "R$ 35.00" in obs and "R$ 37.00" in obs


def test_marcar_pago_como_pendente_tambem_exige_confirmacao(membro_id):
    lancar(membro_id, 35, "2026-08-03", ["2026-08"])
    assert lancar(membro_id, 35, "2026-08-03", ["2026-08"], status_pagamento="pendente").status_code == 409
    assert pagamentos(membro_id)["2026-08"].status_pagamento == "pago"


def test_salvar_de_novo_igual_nao_bloqueia(membro_id):
    assert lancar(membro_id, 35, "2026-08-03", ["2026-08"]).status_code == 200
    assert lancar(membro_id, 35, "2026-08-03", ["2026-08"]).status_code == 200


def test_pendente_pode_ser_pago_sem_confirmacao(membro_id):
    assert lancar(membro_id, 35, "2026-08-03", ["2026-08"], status_pagamento="pendente").status_code == 200
    assert lancar(membro_id, 35, "2026-08-10", ["2026-08"]).status_code == 200


def test_sem_lista_de_competencias_tambem_bloqueia(membro_id):
    base = {"membro_id": membro_id, "valor_pago": 35, "mes_referencia": "2026-08"}
    assert client.post("/api/pagamentos", json={**base, "data_pagamento": "2026-08-03"}).status_code == 200
    assert client.post("/api/pagamentos", json={**base, "data_pagamento": "2026-09-03"}).status_code == 409


def test_excedente_acrescenta_so_os_meses_que_cabem(membro_id):
    # Caso real: R$ 286 com 7 meses marcados (R$ 241) cobre 1 mês a mais, não 3.
    marcados = ["2025-11", "2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05"]
    assert lancar(membro_id, 286, "2026-03-12", marcados).status_code == 200
    assert sorted(pagamentos(membro_id)) == marcados + ["2026-06"]
    assert recebido(membro_id, "2026-03") == 286


def test_excedente_pula_mes_futuro_ja_pago(membro_id):
    lancar(membro_id, 35, "2026-02-10", ["2026-03"])
    assert lancar(membro_id, 105, "2026-02-20", ["2026-01"]).status_code == 200
    assert sorted(pagamentos(membro_id)) == ["2026-01", "2026-02", "2026-03", "2026-04"]
    assert recebido(membro_id, "2026-02") == 140
