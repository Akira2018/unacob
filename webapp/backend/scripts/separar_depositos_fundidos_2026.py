"""Separa depósitos de mensalidade de 2026 que foram lançados juntos.

Até 08/12/2026 o sistema não aceitava dois depósitos para o mesmo associado no
mesmo mês: o segundo era somado ao primeiro, com uma data só. Aqui cada caso
volta a ter os depósitos da planilha "Controle Mensal 2026" da tesouraria
(data e valor). O total do mês não muda; muda a data de cada mês quitado e,
em alguns casos, o valor de cada competência.

Cada caso só é aplicado se os lançamentos atuais (fora do débito automático)
forem exatamente os esperados; se alguém já corrigiu à mão, o caso é pulado.

    python scripts/separar_depositos_fundidos_2026.py --db data/associacao.db
    python scripts/separar_depositos_fundidos_2026.py --db data/associacao.db --apply

Sem --apply é só simulação. Com --apply faz backup ao lado do banco antes.
--incluir-a-confirmar acrescenta os casos cuja divisão por mês depende da tesouraria.
Usa só a biblioteca padrão do Python (roda dentro do container do backend).
"""
import argparse
import shutil
import sqlite3
import sys
import uuid
from datetime import datetime
from pathlib import Path

OBS = "Correção 12/2026: depósitos separados conforme Controle Mensal da tesouraria"
DABB = "debito_automatico_bimestral"


def em(data, **valores):
    """{competência: [(data, valor)]} para competências quitadas num depósito."""
    return {c: [(data, v)] for c, v in valores.items()}


def junta(*partes):
    out = {}
    for parte in partes:
        for comp, lista in parte.items():
            out.setdefault(comp, []).extend(lista)
    return out


def c(ano_mes):
    """Atalho para os nomes de argumento: c202603 -> 2026-03."""
    return f"{ano_mes[1:5]}-{ano_mes[5:7]}"


def casos_de(antes, depois):
    return ({c(k): v for k, v in antes.items()}, {c(k): v for k, v in depois.items()})


# (associado, antes, depois, a_confirmar). Para cada competência, a lista de
# lançamentos (data do caixa, valor). Competência só em `antes` é removida.
CASOS = [
    ("Mauro Duarte Pires Junior", *casos_de(
        em("2026-03-11", c202602=35, c202603=35),
        junta(em("2026-03-11", c202602=35), em("2026-03-31", c202603=35))), False),
    ("Pedro Orestes Toledo", *casos_de(
        em("2026-03-01", c202602=35, c202603=37),
        junta(em("2026-03-01", c202602=33), em("2026-03-30", c202603=39))), False),
    ("Pedro Orestes Toledo", *casos_de(
        em("2026-08-01", c202607=35, c202608=35),
        junta(em("2026-08-01", c202607=35), em("2026-08-30", c202608=35))), False),
    ("Luiza Maria Santos Pereira Silva", *casos_de(
        em("2026-04-01", c202603=35, c202604=35),
        junta(em("2026-04-01", c202603=35), em("2026-04-30", c202604=35))), False),
    # 01/04 R$ 67 "pago até 03/26" (fevereiro com R$ 2 de diferença + março); 30/04 R$ 35 abril
    ("Marco Antonio Pereira da Silva", *casos_de(
        em("2026-04-01", c202602=34, c202603=34, c202604=34),
        junta(em("2026-04-01", c202602=32, c202603=35), em("2026-04-30", c202604=35))), False),
    # 06/06 R$ 105 abril a junho; 15/06 R$ 6 da diferença de jan–mar (lançado em junho)
    ("Edino Guimarães", *casos_de(
        em("2026-06-06", c202604=35, c202605=35, c202606=41),
        junta(em("2026-06-06", c202604=35, c202605=35, c202606=35), em("2026-06-15", c202606=6))), False),
    # 07/05 R$ 60 "10 e 11/25"; 22/05 R$ 90 "até 01/26" com débito de R$ 14 — divisão a confirmar
    ("Ernesto Alves Machado", *casos_de(
        em("2026-05-07", c202510=33, c202511=33, c202512=33, c202601=51),
        junta(em("2026-05-07", c202510=30, c202511=30), em("2026-05-22", c202512=33, c202601=57))), True),
    # 12/03 R$ 136 "até 02/26"; 26/03 R$ 150 "até 06/26" (crédito de R$ 10) — divisão a confirmar
    ("Sara Rodrigues Dias", *casos_de(
        em("2026-03-12", c202511=27.28, c202512=27.28, c202601=28.93, c202602=28.93, c202603=28.93,
           c202604=28.93, c202605=28.93, c202606=28.93, c202607=28.93, c202608=28.93),
        junta(em("2026-03-12", c202511=33, c202512=33, c202601=35, c202602=35),
              em("2026-03-26", c202603=35, c202604=35, c202605=35, c202606=45))), True),
]


def buscar(con, membro_id, competencia):
    return con.execute(
        "SELECT id, coalesce(data_credito_banco, data_pagamento), valor_pago FROM pagamentos "
        "WHERE membro_id = ? AND mes_referencia = ? AND status_pagamento = 'pago' "
        "AND coalesce(forma_pagamento, '') <> ? ORDER BY coalesce(data_credito_banco, data_pagamento), id",
        (membro_id, competencia, DABB),
    ).fetchall()


def confere(registros, esperado):
    atual = sorted((str(d)[:10], round(float(v or 0), 2)) for _, d, v in registros)
    return atual == sorted((d, round(v, 2)) for d, v in esperado)


def aplicar_competencia(con, membro_id, competencia, registros, novos):
    agora = datetime.utcnow().isoformat(sep=" ")
    novos = sorted(novos)
    for (pid, _d, _v), (data, valor) in zip(registros, novos):
        con.execute(
            "UPDATE pagamentos SET data_pagamento = ?, data_credito_banco = NULL, valor_pago = ?, "
            "observacoes = trim(coalesce(observacoes, '') || char(10) || ?), updated_at = ? WHERE id = ?",
            (data, valor, OBS, agora, pid),
        )
    for pid, _d, _v in registros[len(novos):]:
        con.execute("DELETE FROM pagamentos WHERE id = ?", (pid,))
    for data, valor in novos[len(registros):]:
        con.execute(
            "INSERT INTO pagamentos (id, membro_id, valor_pago, mes_referencia, data_pagamento, "
            "status_pagamento, forma_pagamento, observacoes, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 'pago', 'transferencia', ?, ?, ?)",
            (str(uuid.uuid4()), membro_id, valor, competencia, data, OBS, agora, agora),
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--incluir-a-confirmar", action="store_true")
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        sys.exit(f"Banco não encontrado: {db}")
    con = sqlite3.connect(db)
    aplicaveis = []
    for nome, antes, depois, a_confirmar in CASOS:
        if a_confirmar and not args.incluir_a_confirmar:
            print(f"[a confirmar, não incluído] {nome}")
            continue
        membro = con.execute(
            "SELECT id FROM membros WHERE nome_completo = ? ORDER BY status = 'ativo' DESC", (nome,)
        ).fetchall()
        if len(membro) != 1:
            print(f"[PULADO] {nome}: {len(membro)} cadastros com esse nome")
            continue
        membro_id = membro[0][0]
        comps = sorted(set(antes) | set(depois))
        atuais = {comp: buscar(con, membro_id, comp) for comp in comps}
        divergentes = [comp for comp in comps if not confere(atuais[comp], antes.get(comp, []))]
        total_antes = round(sum(v for lista in antes.values() for _, v in lista), 2)
        total_depois = round(sum(v for lista in depois.values() for _, v in lista), 2)
        if divergentes:
            print(f"[PULADO] {nome}: o banco não está como esperado em {', '.join(divergentes)}")
            for comp in divergentes:
                print(f"           {comp}: atual {[(str(d)[:10], v) for _, d, v in atuais[comp]]} esperado {antes.get(comp, [])}")
            continue
        print(f"[OK] {nome}: R$ {total_antes:.2f} -> R$ {total_depois:.2f}")
        for comp in comps:
            print(f"       {comp}: {antes.get(comp, [])} -> {depois.get(comp, [])}")
        aplicaveis.append((membro_id, atuais, depois))

    if not args.apply:
        print(f"\nSimulação: {len(aplicaveis)} caso(s) aplicável(is). Use --apply para gravar.")
        return
    if not aplicaveis:
        print("\nNada a gravar.")
        return
    backup = db.with_name(f"{db.stem}_antes_separar_depositos_{datetime.now():%Y%m%d_%H%M%S}{db.suffix}")
    con.execute("PRAGMA wal_checkpoint(FULL)")
    shutil.copy2(db, backup)
    print(f"\nBackup: {backup}")
    with con:
        for membro_id, atuais, depois in aplicaveis:
            for comp, registros in atuais.items():
                aplicar_competencia(con, membro_id, comp, registros, depois.get(comp, []))
    print(f"Gravado: {len(aplicaveis)} caso(s).")


if __name__ == "__main__":
    main()
