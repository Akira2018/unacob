"""Confere os depósitos de mensalidade (fora do débito automático) da planilha
"Controle Mensal 2026" da tesouraria com os lançamentos do sistema.

Só lê: não altera o banco. Para cada associado e mês do caixa compara os
depósitos da planilha (data, valor, "pago até") com os do sistema (lançamentos
que não são débito automático, agrupados por data do crédito/pagamento).

    python scripts/conferir_controle_mensal_2026.py --db data/associacao.db \
        --planilha "D:/Arquivos da Unacob/Arquivos_2026/Controle Mensal _ 2026.xlsx" \
        --saida ../../Recebimento_mensalidades/conferencia_controle_mensal_2026.xlsx

Situações:
  OK           mesmos depósitos (datas e valores)
  FUNDIDO      mesmo total no mês, mas os depósitos foram juntados/separados de outro jeito
  DATA         mesmos valores, datas diferentes dentro do mês
  VALOR        total do mês diferente
  SO_PLANILHA  depósito na planilha sem nada no sistema naquele mês
  SO_SISTEMA   lançamento no sistema sem depósito na planilha naquele mês
"""
import argparse
import difflib
import re
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from datetime import date, datetime

import openpyxl
from openpyxl.styles import Font, PatternFill

MESES_ABA = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}
DABB = "debito_automatico_bimestral"
IGNORAR_PALAVRAS = {"da", "de", "do", "das", "dos", "e"}
EQUIVALENTES = {"jr": "junior", "suely": "sueli", "carls": "carlos", "benedto": "benedito"}
# Depósito de mais de um associado numa linha só (casal/família): nome na
# planilha -> nomes no cadastro. Também grafias que a comparação não resolve.
APELIDOS = {
    "dalva e osvaldo crepaldi": ["Dalva Espinosa Crepaldi", "Osvaldo Rodrigues Crepaldi"],
    "sara dias ieda maria": ["Sara Rodrigues Dias"],  # Ieda não tem cadastro
    "mariuzad santana": ["Mariuza Dávila Santana"],
    "oripedesserafim morais": ["Oripedes Serafim Morais"],
    "claudemira santos silva": ["Claudemira Silva Santos"],
    "vaelco ferreira lima": ["Vaelço Ferreira Pinto"],
    "suely aparecida": ["Sueli Aparecida Dias Aranha da Cunha"],
    "oripedes serafim morae": ["Oripedes Serafim Morais"],
    "luiza maria s sanntos": ["Luiza Maria Santos Pereira Silva"],
    # há dois cadastros (Castro e Catro); o pagamento foi lançado em "Catro"
    "trinidad castro": ["Trinidad Catro"],
}


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", texto.replace(".", ". ")).split()


def palavras(nome):
    return [EQUIVALENTES.get(p, p) for p in normalizar(nome) if p not in IGNORAR_PALAVRAS]


def parecida(abreviada, palavra):
    """Abreviação (prefixo) ou mesma palavra com erro de grafia."""
    if palavra.startswith(abreviada):
        return True
    return len(abreviada) >= 4 and difflib.SequenceMatcher(None, abreviada, palavra).ratio() >= 0.75


def casa_nome(abreviado, completo):
    """Cada palavra da planilha (pode ser abreviada) precisa casar, em ordem, com
    uma palavra do cadastro; a primeira tem de ser o primeiro nome."""
    a, c = palavras(abreviado), palavras(completo)
    if not a or not c or not (c[0] == a[0] or parecida(a[0], c[0])):
        return 0
    pos = 1
    acertos = 1
    for p in a[1:]:
        while pos < len(c) and not parecida(p, c[pos]):
            pos += 1
        if pos == len(c):
            return 0
        acertos += 1
        pos += 1
    return acertos


def achar_membros(nome, membros):
    """Lista de associados do depósito (mais de um quando é de casal/família)."""
    apelido = APELIDOS.get(" ".join(normalizar(nome)))
    if apelido:
        achados = [achar_membro(n, membros) for n in apelido]
        if all(m for m, _ in achados):
            return [m for m, _ in achados], ""
        return [], "apelido sem cadastro: " + "; ".join(n for n, (m, _) in zip(apelido, achados) if not m)
    m, motivo = achar_membro(nome, membros)
    return ([m] if m else []), motivo


def achar_membro(nome, membros):
    candidatos = sorted(
        ((casa_nome(nome, m["nome"]), m) for m in membros), key=lambda x: -x[0]
    )
    candidatos = [c for c in candidatos if c[0] >= 2]
    if not candidatos:
        return None, "nenhum"
    if len(candidatos) > 1 and candidatos[0][0] == candidatos[1][0]:
        return None, "ambíguo: " + " / ".join(c[1]["nome"] for c in candidatos[:3])
    return candidatos[0][1], ""


def data_linha(valor, ano, mes):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    m = re.match(r"\s*(\d{1,2})/(\d{1,2})", str(valor or ""))
    if m:
        return date(ano, int(m.group(2)), int(m.group(1)))
    return None


def numero(valor):
    if isinstance(valor, (int, float)):
        return float(valor)
    m = re.match(r"\s*([\d.,]+)\s*$", str(valor or ""))
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else 0.0


def pago_ate(valor):
    if isinstance(valor, datetime):
        return valor.strftime("%m/%y")
    return str(valor or "").strip()


def ler_planilha(caminho, ano):
    wb = openpyxl.load_workbook(caminho, data_only=True)
    depositos = []
    for ws in wb.worksheets:
        chave = normalizar(ws.title)
        mes = MESES_ABA.get(chave[0]) if chave else None
        titulo = " ".join(str(c or "") for r in ws.iter_rows(max_row=3, values_only=True) for c in r)
        if not mes or str(ano) not in titulo:
            continue  # ex.: aba "Dezembro" de 2025
        for r in ws.iter_rows(values_only=True):
            if not isinstance(r[0], int) or len(r) < 6 or not r[5]:
                continue
            valor = round(numero(r[3]) + numero(r[4]), 2)
            if valor <= 0:
                continue
            depositos.append({
                "mes": f"{ano}-{mes:02d}", "aba": ws.title, "ordem": r[0],
                "data": data_linha(r[1], ano, mes), "pago_ate": pago_ate(r[2]),
                "valor": valor, "nome": str(r[5]).strip(),
                "obs": str(r[6]).strip() if len(r) > 6 and r[6] else "",
                "caixa": "Tesouraria" if numero(r[3]) else "Banco",
            })
    return depositos


def ler_sistema(con, ano):
    rows = con.execute(
        "SELECT p.membro_id, p.mes_referencia, p.valor_pago, "
        "coalesce(p.data_credito_banco, p.data_pagamento), p.forma_pagamento "
        "FROM pagamentos p WHERE p.status_pagamento = 'pago' AND coalesce(p.forma_pagamento,'') <> ? "
        "AND substr(coalesce(p.data_credito_banco, p.data_pagamento), 1, 4) = ?",
        (DABB, str(ano)),
    ).fetchall()
    # depósito = mesmo associado e mesma data de caixa
    grupos = defaultdict(lambda: {"valor": 0.0, "competencias": []})
    for membro_id, comp, valor, data_caixa, _forma in rows:
        data_caixa = str(data_caixa)[:10]
        g = grupos[(membro_id, data_caixa)]
        g["valor"] = round(g["valor"] + float(valor or 0), 2)
        g["competencias"].append(comp)
    por_mes = defaultdict(list)
    for (membro_id, data_caixa), g in grupos.items():
        por_mes[(membro_id, data_caixa[:7])].append({
            "data": data_caixa, "valor": g["valor"], "competencias": sorted(g["competencias"]),
        })
    return por_mes


def situacao(planilha, sistema):
    if not sistema:
        return "SO_PLANILHA"
    if not planilha:
        return "SO_SISTEMA"
    tot_p = round(sum(d["valor"] for d in planilha), 2)
    tot_s = round(sum(d["valor"] for d in sistema), 2)
    if abs(tot_p - tot_s) >= 0.01:
        return "VALOR"
    par_p = sorted((str(d["data"]), d["valor"]) for d in planilha)
    par_s = sorted((d["data"], d["valor"]) for d in sistema)
    if par_p == par_s:
        return "OK"
    if sorted(v for _, v in par_p) == sorted(v for _, v in par_s):
        return "DATA"
    return "FUNDIDO"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--planilha", required=True)
    ap.add_argument("--ano", type=int, default=2026)
    ap.add_argument("--saida", help="grava a conferência em Excel")
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    membros = [{"id": i, "nome": n, "status": s} for i, n, s in
               con.execute("SELECT id, nome_completo, status FROM membros")]
    nomes_ind = {m["id"]: m["nome"] for m in membros}
    nomes = defaultdict(str)

    depositos = ler_planilha(args.planilha, args.ano)
    sem_cadastro = []
    planilha = defaultdict(list)
    grupos = {}  # id do associado -> ids do grupo (casal) a que pertence
    for d in depositos:
        achados, motivo = achar_membros(d["nome"], membros)
        if not achados:
            sem_cadastro.append((d, motivo))
            continue
        ids = tuple(sorted(m["id"] for m in achados))
        for i in ids:
            grupos[i] = ids if len(ids) > 1 else grupos.get(i, ids)
        planilha[(ids, d["mes"])].append(d)

    sistema_ind = ler_sistema(con, args.ano)
    sistema = defaultdict(list)
    for (membro_id, mes), deps in sistema_ind.items():
        sistema[(grupos.get(membro_id, (membro_id,)), mes)].extend(deps)
    # lançamentos do casal no mesmo dia viram um depósito só
    for chave, deps in sistema.items():
        if len(chave[0]) > 1:
            juntos = defaultdict(lambda: {"valor": 0.0, "competencias": []})
            for d in deps:
                juntos[d["data"]]["valor"] = round(juntos[d["data"]]["valor"] + d["valor"], 2)
                juntos[d["data"]]["competencias"] += d["competencias"]
            sistema[chave] = [{"data": k, **v} for k, v in juntos.items()]
    # planilha agrupada pelo casal também junta lançamentos individuais do mesmo casal
    for (ids, mes) in list(planilha):
        if len(ids) == 1 and grupos.get(ids[0], ids) != ids:
            planilha[(grupos[ids[0]], mes)].extend(planilha.pop((ids, mes)))
    meses_planilha = {d["mes"] for d in depositos}
    for ids, _ in set(planilha) | set(sistema):
        nomes[ids] = " + ".join(nomes_ind.get(i, i) for i in ids)
    linhas = []
    for chave in sorted(set(planilha) | {k for k in sistema if k[1] in meses_planilha},
                        key=lambda k: (k[1], nomes.get(k[0], ""))):
        p, s = planilha.get(chave, []), sistema.get(chave, [])
        linhas.append({
            "mes": chave[1], "associado": nomes.get(chave[0], chave[0]), "situacao": situacao(p, s),
            "planilha": "; ".join(f"{d['data'].strftime('%d/%m') if d['data'] else '?'} R$ {d['valor']:.2f} até {d['pago_ate']}"
                                  + (f" ({d['obs']})" if d["obs"] else "") for d in sorted(p, key=lambda d: str(d["data"]))),
            "sistema": "; ".join(f"{d['data'][8:10]}/{d['data'][5:7]} R$ {d['valor']:.2f} [{', '.join(d['competencias'])}]"
                                 for d in sorted(s, key=lambda d: d["data"])),
            "total_planilha": round(sum(d["valor"] for d in p), 2),
            "total_sistema": round(sum(d["valor"] for d in s), 2),
        })

    contagem = defaultdict(int)
    for linha in linhas:
        contagem[linha["situacao"]] += 1
    print(f"Planilha: {len(depositos)} depósitos de {len(meses_planilha)} meses; sem associado identificado: {len(sem_cadastro)}")
    print("Situações:", dict(sorted(contagem.items())))
    for mes in sorted(meses_planilha):
        tp = sum(l["total_planilha"] for l in linhas if l["mes"] == mes)
        ts = sum(l["total_sistema"] for l in linhas if l["mes"] == mes)
        tn = sum(d["valor"] for d, _ in sem_cadastro if d["mes"] == mes)
        print(f"  {mes}: planilha R$ {tp + tn:9.2f} (sem associado R$ {tn:7.2f})  sistema R$ {ts:9.2f}")
    for linha in linhas:
        if linha["situacao"] != "OK":
            print(f"{linha['mes']} {linha['situacao']:<11} {linha['associado']}\n    planilha: {linha['planilha'] or '-'}\n    sistema:  {linha['sistema'] or '-'}")
    for d, motivo in sem_cadastro:
        print(f"{d['mes']} SEM_ASSOCIADO {d['nome']!r} R$ {d['valor']:.2f} em {d['data']} ({motivo})")

    if args.saida:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Conferência"
        cab = ["Mês", "Associado", "Situação", "Planilha (depósitos)", "Sistema (depósitos [meses])", "Total planilha", "Total sistema"]
        ws.append(cab)
        cores = {"OK": "C6EFCE", "FUNDIDO": "FFEB9C", "DATA": "FFEB9C", "VALOR": "FFC7CE",
                 "SO_PLANILHA": "FFC7CE", "SO_SISTEMA": "FFC7CE"}
        for linha in linhas:
            ws.append([linha["mes"], linha["associado"], linha["situacao"], linha["planilha"], linha["sistema"],
                       linha["total_planilha"], linha["total_sistema"]])
            ws.cell(ws.max_row, 3).fill = PatternFill("solid", fgColor=cores[linha["situacao"]])
        for d, motivo in sem_cadastro:
            ws.append([d["mes"], d["nome"], "SEM_ASSOCIADO", f"{d['data']} R$ {d['valor']:.2f} até {d['pago_ate']}",
                       motivo, d["valor"], 0])
        for c in ws[1]:
            c.font = Font(bold=True)
        for col, larg in zip("ABCDEFG", (9, 38, 14, 60, 60, 13, 13)):
            ws.column_dimensions[col].width = larg
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        wb.save(args.saida)
        print("Gravado:", args.saida)


if __name__ == "__main__":
    sys.exit(main())
