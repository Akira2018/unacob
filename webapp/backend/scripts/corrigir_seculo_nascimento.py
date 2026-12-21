"""Corrige datas de nascimento importadas com 100 anos a mais (2043 -> 1943).

A importação leu anos com dois dígitos como 20xx. Só são alteradas as datas de
nascimento posteriores a hoje, que são impossíveis: o ano volta 100 e o dia e o
mês ficam iguais. As demais datas não são tocadas, então rodar de novo não faz mal.

    python scripts/corrigir_seculo_nascimento.py --db data/associacao.db
    python scripts/corrigir_seculo_nascimento.py --db data/associacao.db --apply

Sem --apply é só simulação. Com --apply faz backup ao lado do banco antes.
Usa só a biblioteca padrão do Python (roda dentro do container do backend).
"""
import argparse
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path


def classificar(registros, hoje):
    """Separa em (a corrigir, a conferir à mão)."""
    corrigir, conferir = [], []
    for membro_id, nome, texto in registros:
        try:
            atual = date.fromisoformat(str(texto)[:10])
        except ValueError:
            conferir.append((nome, texto, "data ilegível"))
            continue
        if atual <= hoje:
            if (hoje - atual).days < 18 * 365.25:
                conferir.append((nome, texto, "menor de 18 anos"))
            continue
        try:
            nova = atual.replace(year=atual.year - 100)
        except ValueError:  # 29/02 de ano bissexto cujo século anterior não é
            conferir.append((nome, texto, "29/02 inexistente 100 anos antes"))
            continue
        if (hoje - nova).days < 18 * 365.25:
            conferir.append((nome, texto, "menor de 18 anos mesmo com 100 anos a menos"))
            continue
        corrigir.append((membro_id, nome, texto, nova))
    return corrigir, conferir


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        sys.exit(f"Banco não encontrado: {db}")
    con = sqlite3.connect(db)
    registros = con.execute(
        "SELECT id, nome_completo, data_nascimento FROM membros "
        "WHERE coalesce(data_nascimento, '') <> '' ORDER BY nome_completo"
    ).fetchall()
    corrigir, conferir = classificar(registros, date.today())

    for _id, nome, texto, nova in corrigir:
        antiga = date.fromisoformat(str(texto)[:10])
        print(f"{nome}: {antiga:%d/%m/%Y} -> {nova:%d/%m/%Y}")
    for nome, texto, motivo in conferir:
        print(f"[CONFERIR À MÃO] {nome}: {texto} ({motivo})")
    print(f"\n{len(registros)} datas de nascimento; {len(corrigir)} a corrigir; {len(conferir)} a conferir à mão.")

    if not args.apply:
        print("Simulação: nada foi gravado. Use --apply para gravar.")
        return
    if not corrigir:
        print("Nada a gravar.")
        return
    backup = db.with_name(f"{db.stem}_antes_seculo_nascimento_{datetime.now():%Y%m%d_%H%M%S}{db.suffix}")
    destino = sqlite3.connect(backup)
    con.backup(destino)
    destino.close()
    print(f"Backup: {backup}")
    agora = datetime.utcnow().isoformat(sep=" ")
    gravados = 0
    with con:
        for membro_id, _nome, texto, nova in corrigir:
            # A data antiga no WHERE evita sobrescrever uma edição feita agora na tela
            gravados += con.execute(
                "UPDATE membros SET data_nascimento = ?, updated_at = ? WHERE id = ? AND data_nascimento = ?",
                (nova.isoformat(), agora, membro_id, texto),
            ).rowcount
    print(f"Gravado: {gravados} associado(s).")


if __name__ == "__main__":
    main()
