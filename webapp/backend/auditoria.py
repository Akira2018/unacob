"""Auditoria automática dos lançamentos e cadastros.

Só lê o banco: aponta o que parece erro de digitação ou lançamento e deixa a
correção para o usuário. Cada ocorrência é um dicionário (ver `_Achados.add`).
"""
import re
import statistics
import unicodedata
from collections import defaultdict
from datetime import date
from typing import Callable, Optional

from sqlalchemy.orm import Session

import models

ERRO = "erro"  # quase certo que está errado
CONFERIR = "conferir"  # fora do comum: pode estar certo, precisa de conferência
INCOMPLETO = "incompleto"  # falta informação
GRAVIDADES = {ERRO: "Provável erro", CONFERIR: "Conferir", INCOMPLETO: "Dado incompleto"}

MENSALIDADES = "Mensalidades"
DESPESAS = "Despesas"
RECEITAS = "Outras Receitas"
CONCILIACAO = "Conciliação"
APLICACOES = "Aplicações Financeiras"
SALDOS = "Saldo de Caixa"
CADASTRO = "Cadastro de Associados"
AREAS = [MENSALIDADES, DESPESAS, RECEITAS, CONCILIACAO, APLICACOES, SALDOS, CADASTRO]

ANO_MINIMO = 2015  # data de lançamento anterior a isso é digitação


def _reais(valor) -> str:
    valor = float(valor or 0)
    texto = f"{abs(valor):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{'-' if valor < 0 else ''}R$ {texto}"


def _data(d: Optional[date]) -> str:
    return d.strftime("%d/%m/%Y") if d else "sem data"


def _mes_br(mes: Optional[str]) -> str:
    return f"{mes[5:7]}/{mes[:4]}" if _mes_valido(mes) else (mes or "sem mês")


def _chave(texto: Optional[str]) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", sem_acento.lower()).strip()


def _digitos(texto: Optional[str]) -> str:
    return re.sub(r"\D", "", texto or "")


def _mes_valido(mes: Optional[str]) -> bool:
    return bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mes or ""))


def _mes_da_data(d: Optional[date]) -> Optional[str]:
    return d.strftime("%Y-%m") if d else None


def _indice_mes(mes: str) -> int:
    return int(mes[:4]) * 12 + int(mes[5:7]) - 1


def _mes_do_indice(indice: int) -> str:
    return f"{indice // 12:04d}-{indice % 12 + 1:02d}"


def cpf_valido(cpf: Optional[str]) -> bool:
    d = _digitos(cpf)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        soma = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        if (soma * 10 % 11) % 10 != int(d[n]):
            return False
    return True


class _Achados:
    def __init__(self, hoje: date):
        self.hoje = hoje
        self.itens: list[dict] = []

    def add(self, gravidade, area, tipo, registro, detalhe, sugestao, *, valor=None, data=None, meses=()):
        """`meses`: competência e mês de caixa, usados no filtro de período. Mês
        impossível (ex.: 2062) é descartado para a ocorrência não sumir do filtro."""
        limite = _mes_do_indice(_indice_mes(_mes_da_data(self.hoje)) + 12)
        self.itens.append({
            "gravidade": gravidade,
            "area": area,
            "tipo": tipo,
            "registro": registro or "(sem identificação)",
            "detalhe": detalhe,
            "sugestao": sugestao,
            "valor": round(float(valor), 2) if valor is not None else None,
            "data": data,
            "meses": sorted({m for m in meses if _mes_valido(m) and f"{ANO_MINIMO}-01" <= m <= limite}),
        })

    def data_do_lancamento(self, area, registro, d: Optional[date], *, valor, meses) -> bool:
        """Confere se a data é possível. Devolve False quando já apontou problema."""
        comum = {"valor": valor, "data": d, "meses": meses}
        if d is None:
            self.add(INCOMPLETO, area, "Lançamento sem data", registro, "O lançamento não tem data.",
                     "Informar a data do comprovante.", **comum)
        elif d.year < ANO_MINIMO:
            self.add(ERRO, area, "Ano da data improvável", registro, f"A data gravada é {_data(d)}.",
                     "Corrigir o ano da data.", **comum)
        elif d > self.hoje:
            self.add(ERRO, area, "Data no futuro", registro, f"A data gravada é {_data(d)}, depois de hoje.",
                     "Conferir dia, mês e ano no comprovante.", **comum)
        else:
            return True
        return False


# ── Mensalidades ──────────────────────────────────────────────────────────────
def _nome_membro(membro: Optional[models.Membro]) -> str:
    if not membro:
        return "(sem associado)"
    nome = membro.nome_completo or "(sem nome)"
    return f"{nome} (matr. {membro.matricula})" if membro.matricula else nome


def _auditar_mensalidades(db: Session, a: _Achados, membros: dict, valor_padrao: Callable[[str], float], taxa: float):
    por_competencia = defaultdict(list)
    for p in db.query(models.Pagamento).filter(models.Pagamento.status_pagamento == "pago").all():
        membro = membros.get(p.membro_id)
        nome = _nome_membro(membro)
        caixa = p.data_credito_banco or p.data_pagamento
        meses = (p.mes_referencia, _mes_da_data(caixa))
        comum = {"valor": p.valor_pago, "data": caixa, "meses": meses}

        if not membro:
            a.add(ERRO, MENSALIDADES, "Pagamento sem associado", nome,
                  f"Mensalidade de {_mes_br(p.mes_referencia)} não está ligada a nenhum associado.",
                  "Identificar o associado ou excluir o lançamento.", **comum)
        if not _mes_valido(p.mes_referencia):
            a.add(ERRO, MENSALIDADES, "Mês de referência inválido", nome,
                  f"O mês gravado é “{p.mes_referencia or 'vazio'}”.", "Corrigir o mês da mensalidade.", **comum)
        if float(p.valor_pago or 0) <= 0:
            a.add(ERRO, MENSALIDADES, "Valor zerado ou negativo", nome,
                  f"Mensalidade de {_mes_br(p.mes_referencia)} marcada como paga com {_reais(p.valor_pago)}.",
                  "Informar o valor do comprovante ou excluir o lançamento.", **comum)
        elif membro and _mes_valido(p.mes_referencia):
            por_competencia[(p.membro_id, p.mes_referencia)].append(p)

        data_ok = a.data_do_lancamento(MENSALIDADES, nome, p.data_pagamento, valor=p.valor_pago, meses=meses)
        credito_ok = p.data_credito_banco is None or a.data_do_lancamento(
            MENSALIDADES, nome, p.data_credito_banco, valor=p.valor_pago, meses=meses)
        if data_ok and credito_ok and p.data_credito_banco:
            dias = (p.data_credito_banco - p.data_pagamento).days
            if dias < 0:
                a.add(ERRO, MENSALIDADES, "Crédito no banco antes do pagamento", nome,
                      f"Pago em {_data(p.data_pagamento)} e creditado em {_data(p.data_credito_banco)}.",
                      "Conferir as duas datas no extrato.", **comum)
            elif dias > 31:
                a.add(CONFERIR, MENSALIDADES, "Crédito no banco muito depois do pagamento", nome,
                      f"Pago em {_data(p.data_pagamento)} e creditado {dias} dias depois, em "
                      f"{_data(p.data_credito_banco)}.", "Conferir as duas datas no extrato.", **comum)
        if data_ok and _mes_valido(p.mes_referencia):
            distancia = _indice_mes(p.mes_referencia) - _indice_mes(_mes_da_data(p.data_pagamento))
            if distancia > 12 or distancia < -24:
                a.add(CONFERIR, MENSALIDADES, "Mês muito distante da data do pagamento", nome,
                      f"Pagamento de {_data(p.data_pagamento)} quitando {_mes_br(p.mes_referencia)}.",
                      "Conferir o ano do mês de referência.", **comum)

    _conferir_valores_por_competencia(a, membros, por_competencia, valor_padrao, taxa)
    _conferir_meses_pulados(a, membros, por_competencia)


def _conferir_valores_por_competencia(a, membros, por_competencia, valor_padrao, taxa):
    padrao_do_mes = {}
    for (membro_id, mes), pagamentos in por_competencia.items():
        membro = membros[membro_id]
        nome = _nome_membro(membro)
        if mes not in padrao_do_mes:
            padrao_do_mes[mes] = valor_padrao(mes)
        padrao = padrao_do_mes[mes]
        total = round(sum(float(p.valor_pago) for p in pagamentos), 2)
        datas = [p.data_credito_banco or p.data_pagamento for p in pagamentos]
        comum = {"valor": total, "data": max((d for d in datas if d), default=None),
                 "meses": [mes, *(_mes_da_data(d) for d in datas)]}

        repetidos = defaultdict(int)
        for p, d in zip(pagamentos, datas):
            repetidos[(d, float(p.valor_pago))] += 1
        (d, valor), vezes = max(repetidos.items(), key=lambda item: item[1])
        if vezes > 1 and total > padrao + 0.01:
            a.add(ERRO, MENSALIDADES, "Mensalidade lançada em duplicidade", nome,
                  f"{_mes_br(mes)} tem {vezes} lançamentos iguais de {_reais(valor)} em {_data(d)}.",
                  "Conferir no extrato se houve mais de um depósito; se não, excluir o repetido.", **comum)
            continue

        aceitos = {padrao, padrao + taxa}
        proprio = float(membro.dabb_valor_mensalidade or 0)
        if proprio > 0:
            aceitos |= {proprio, proprio + taxa}
        if padrao <= 0 or any(abs(total - v) <= 0.01 for v in aceitos):
            continue
        soma = f" (soma de {len(pagamentos)} lançamentos)" if len(pagamentos) > 1 else ""
        base = f"{_mes_br(mes)}: pago {_reais(total)}{soma}; a mensalidade do mês é {_reais(padrao)}."
        if total >= padrao * 3 or total <= padrao / 5:
            a.add(ERRO, MENSALIDADES, "Valor com possível erro de vírgula", nome, base,
                  "Conferir o valor no comprovante (vírgula ou zero a mais).", **comum)
        elif total > padrao:
            a.add(CONFERIR, MENSALIDADES, "Mensalidade paga a maior", nome,
                  f"{base} Diferença de {_reais(total - padrao)}.",
                  "Ver se o valor cobre outro mês ou se foi digitado errado.", **comum)
        else:
            a.add(CONFERIR, MENSALIDADES, "Mensalidade paga a menor", nome,
                  f"{base} Faltam {_reais(padrao - total)}.",
                  "Conferir o comprovante; se faltou mesmo, cobrar ou lançar o complemento.", **comum)


def _conferir_meses_pulados(a, membros, por_competencia):
    """Mês sem pagamento entre dois meses pagos: sinal de competência digitada errada."""
    pagos = defaultdict(set)
    for membro_id, mes in por_competencia:
        pagos[membro_id].add(_indice_mes(mes))
    for membro_id, indices in pagos.items():
        if membros[membro_id].status != "ativo":
            continue
        por_ano = defaultdict(list)
        for i in range(min(indices), max(indices)):
            if i not in indices:
                por_ano[i // 12].append(_mes_do_indice(i))
        for meses in por_ano.values():
            a.add(CONFERIR, MENSALIDADES, "Mês sem pagamento entre meses pagos", _nome_membro(membros[membro_id]),
                  f"Sem pagamento em {', '.join(_mes_br(m) for m in meses)}, mas há meses pagos antes e depois.",
                  "Ver se o depósito foi lançado em outro mês, se falta importar o retorno do banco "
                  "ou se o mês está mesmo em aberto.", meses=meses)


# ── Despesas e outras receitas ────────────────────────────────────────────────
def _auditar_movimentos(db: Session, a: _Achados, modelo, area: str, campo_data: str, campo_origem: str, tipo_conta: str):
    contas = {c.id: c for c in db.query(models.PlanoConta).all()}
    iguais, notas, habituais = defaultdict(list), defaultdict(list), defaultdict(list)

    def info(item):
        d = getattr(item, campo_data)
        return {"valor": item.valor, "data": d, "meses": (item.mes_referencia, _mes_da_data(d))}

    for item in db.query(modelo).all():
        d = getattr(item, campo_data)
        nome = item.descricao or getattr(item, campo_origem)
        valor = float(item.valor or 0)
        if valor <= 0:
            a.add(ERRO, area, "Valor zerado ou negativo", nome, f"O valor gravado é {_reais(valor)}.",
                  "Informar o valor do comprovante.", **info(item))
        data_ok = a.data_do_lancamento(area, nome, d, valor=item.valor, meses=info(item)["meses"])
        if not _mes_valido(item.mes_referencia):
            a.add(ERRO, area, "Mês de referência inválido", nome,
                  f"O mês gravado é “{item.mes_referencia or 'vazio'}”.",
                  "Corrigir o mês; sem ele o lançamento não entra no balancete.", **info(item))
        elif data_ok and _mes_da_data(d) != item.mes_referencia:
            a.add(CONFERIR, area, "Data fora do mês de referência", nome,
                  f"Data {_data(d)}, mas lançado no balancete de {_mes_br(item.mes_referencia)}.",
                  "Conferir se a data ou o mês foi digitado errado.", **info(item))

        conta = contas.get(item.conta_id)
        if not conta:
            a.add(INCOMPLETO, area, "Lançamento sem código de conta", nome,
                  "Não está ligado a nenhuma conta do Código de Contas.", "Escolher a conta correta.", **info(item))
        elif conta.tipo and conta.tipo != tipo_conta:
            a.add(ERRO, area, "Conta do tipo errado", nome,
                  f"Usa a conta {conta.codigo} {conta.nome}, que é de {'entrada' if conta.tipo == 'entrada' else 'saída'}.",
                  "Trocar a conta.", **info(item))

        origem = _chave(getattr(item, campo_origem))
        iguais[(d, round(valor, 2), _chave(item.descricao), origem)].append(item)
        nota = _chave(getattr(item, "nota_fiscal", None))
        if re.search(r"[1-9]", nota) and origem:
            notas[(nota, origem)].append(item)
        if valor > 0:
            habituais[(item.conta_id, _chave(item.descricao))].append(item)

    repetidos = set()
    for grupo in iguais.values():
        if len(grupo) > 1:
            repetidos.update(i.id for i in grupo)
            i = grupo[0]
            a.add(ERRO, area, "Lançamento em duplicidade", i.descricao,
                  f"{len(grupo)} lançamentos iguais de {_reais(i.valor)} em {_data(getattr(i, campo_data))}.",
                  "Conferir os comprovantes e excluir o repetido.", **info(i))
    for grupo in notas.values():
        if len(grupo) > 1 and not all(i.id in repetidos for i in grupo):
            i = grupo[-1]
            lista = "; ".join(f"{_data(getattr(x, campo_data))} {_reais(x.valor)}" for x in grupo)
            a.add(CONFERIR, area, "Mesma nota fiscal em mais de um lançamento", i.descricao,
                  f"Nota {i.nota_fiscal} aparece em: {lista}.",
                  "Ver se é parcela ou lançamento repetido.", **info(i))
    for grupo in habituais.values():
        if len(grupo) < 4:
            continue
        mediana = statistics.median(float(i.valor) for i in grupo)
        for i in grupo:
            if float(i.valor) >= mediana * 8 or float(i.valor) <= mediana / 8:
                a.add(CONFERIR, area, "Valor muito diferente do habitual", i.descricao,
                      f"Valor de {_reais(i.valor)}; os lançamentos com a mesma descrição ficam em torno de "
                      f"{_reais(mediana)}.", "Conferir a vírgula e os zeros no comprovante.", **info(i))


# ── Conciliação bancária ──────────────────────────────────────────────────────
def _auditar_conciliacao(db: Session, a: _Achados):
    vinculos = {
        "despesa_id": ("despesa", {d.id: d.valor for d in db.query(models.Despesa).all()}),
        "outra_renda_id": ("receita", {r.id: r.valor for r in db.query(models.OutraRenda).all()}),
        # Um crédito pode quitar vários meses: o valor não se compara com o de um pagamento só.
        "pagamento_id": ("mensalidade", {p.id: None for p in db.query(models.Pagamento).all()}),
    }
    pendentes, sem_vinculo, iguais = defaultdict(list), defaultdict(list), defaultdict(list)
    for c in db.query(models.Conciliacao).all():
        nome = (c.descricao_extrato or "Lançamento do extrato").strip()
        mes_data = _mes_da_data(c.data_extrato)
        comum = {"valor": c.valor_extrato, "data": c.data_extrato, "meses": (c.mes_referencia, mes_data)}
        a.data_do_lancamento(CONCILIACAO, nome, c.data_extrato, valor=c.valor_extrato, meses=comum["meses"])
        ligados = [(campo, getattr(c, campo)) for campo in vinculos if getattr(c, campo)]
        if not c.conciliado:
            pendentes[(mes_data or c.mes_referencia, c.tipo)].append(c)
        elif not ligados:
            sem_vinculo[(mes_data or c.mes_referencia, c.tipo)].append(c)
        for campo, alvo in ligados:
            rotulo, valores = vinculos[campo]
            if alvo not in valores:
                a.add(ERRO, CONCILIACAO, "Ligado a um lançamento que não existe mais", nome,
                      f"Estava conciliado com uma {rotulo} que foi excluída.", "Conciliar de novo.", **comum)
            elif valores[alvo] is not None and abs(abs(float(c.valor_extrato or 0)) - abs(float(valores[alvo]))) > 0.01:
                a.add(ERRO, CONCILIACAO, "Valor do extrato diferente do lançamento", nome,
                      f"Extrato: {_reais(c.valor_extrato)}; {rotulo} lançada: {_reais(valores[alvo])}.",
                      f"Corrigir o valor da {rotulo} conforme o extrato.", **comum)
        if c.numero_documento:
            iguais[(c.data_extrato, float(c.valor_extrato or 0), c.tipo, _chave(nome), c.numero_documento)].append(c)

    for grupo in iguais.values():
        if len(grupo) > 1:
            c = grupo[0]
            a.add(CONFERIR, CONCILIACAO, "Lançamento do extrato repetido", c.descricao_extrato,
                  f"{len(grupo)} registros iguais (documento {c.numero_documento}) em {_data(c.data_extrato)}.",
                  "Ver se o extrato foi importado duas vezes.", valor=c.valor_extrato, data=c.data_extrato,
                  meses=(c.mes_referencia, _mes_da_data(c.data_extrato)))
    resumos = (
        (pendentes, "Extrato sem conciliar", "ainda sem conciliar",
         "Abrir a Conciliação do mês e tratar os pendentes."),
        (sem_vinculo, "Conciliado sem lançamento correspondente",
         "marcado(s) como conciliado(s), mas sem mensalidade, despesa ou receita ligada",
         "Ver se o dinheiro foi lançado; se não, reprocessar o arquivo do banco."),
    )
    for grupos, tipo, texto, sugestao in resumos:
        for (mes, tipo_mov), grupo in grupos.items():
            total = sum(abs(float(c.valor_extrato or 0)) for c in grupo)
            rotulo = "Créditos" if tipo_mov == "credito" else "Débitos"
            a.add(CONFERIR, CONCILIACAO, tipo, f"{rotulo} do extrato de {_mes_br(mes)}",
                  f"{len(grupo)} lançamento(s) {texto}, somando {_reais(total)}.", sugestao,
                  valor=total, meses=(mes, *(c.mes_referencia for c in grupo)))


# ── Aplicações financeiras e saldo de caixa ───────────────────────────────────
def _auditar_aplicacoes(db: Session, a: _Achados):
    por_produto = defaultdict(list)
    for ap in db.query(models.AplicacaoFinanceira).all():
        nome = " - ".join(x for x in (ap.instituicao, ap.produto) if x) or "Aplicação"
        entradas = sum(float(v or 0) for v in (ap.saldo_anterior, ap.aplicacoes, ap.rendimento_bruto))
        calculado = round(entradas - float(ap.impostos or 0) - float(ap.resgate or 0), 2)
        if abs(calculado - float(ap.saldo_atual or 0)) > 0.01:
            a.add(ERRO, APLICACOES, "Saldo da aplicação não fecha", nome,
                  f"{_mes_br(ap.mes_referencia)}: saldo gravado {_reais(ap.saldo_atual)}; "
                  f"pela conta seria {_reais(calculado)}.", "Conferir os valores no extrato da aplicação.",
                  valor=ap.saldo_atual, data=ap.data_aplicacao, meses=(ap.mes_referencia,))
        if _mes_valido(ap.mes_referencia):
            chave = (_chave(ap.instituicao), _chave(ap.produto), _chave(ap.conta_origem))
            por_produto[chave].append((ap.mes_referencia, nome, ap))
    for lista in por_produto.values():
        lista.sort(key=lambda x: x[0])
        for (mes_ant, _, anterior), (mes, nome, atual) in zip(lista, lista[1:]):
            seguidos = _indice_mes(mes) - _indice_mes(mes_ant) == 1
            if seguidos and abs(float(atual.saldo_anterior or 0) - float(anterior.saldo_atual or 0)) > 0.01:
                a.add(ERRO, APLICACOES, "Saldo anterior diferente do mês passado", nome,
                      f"{_mes_br(mes)} começa com {_reais(atual.saldo_anterior)}, mas {_mes_br(mes_ant)} "
                      f"terminou com {_reais(anterior.saldo_atual)}.", "Conferir o saldo no extrato da aplicação.",
                      valor=atual.saldo_anterior, data=atual.data_aplicacao, meses=(mes,))


def _auditar_saldos(db: Session, a: _Achados, saldo_calculado: Callable[[str], float]):
    """`saldo_calculado(mes)`: saldo que chega dos meses anteriores, sem usar o digitado no próprio mês."""
    manuais = {s.mes_referencia: float(s.valor_saldo_inicial or 0) for s in db.query(models.SaldoMensal).all()
               if _mes_valido(s.mes_referencia)}
    if not manuais:
        return
    primeiro = min(manuais)
    for mes, digitado in manuais.items():
        calculado = digitado if mes == primeiro else saldo_calculado(mes)
        if abs(calculado - digitado) > 0.01:
            a.add(CONFERIR, SALDOS, "Saldo inicial digitado diferente do calculado", f"Saldo inicial de {_mes_br(mes)}",
                  f"Digitado {_reais(digitado)}; pelos lançamentos seria {_reais(calculado)} "
                  f"(diferença de {_reais(digitado - calculado)}).",
                  "Procurar lançamento faltando ou errado no mês anterior.", valor=digitado, meses=(mes,))
    for i in range(_indice_mes(primeiro), _indice_mes(_mes_da_data(a.hoje)) + 1):
        final = saldo_calculado(_mes_do_indice(i + 1))
        if final < -0.01:
            mes = _mes_do_indice(i)
            a.add(CONFERIR, SALDOS, "Saldo final negativo", f"Balancete de {_mes_br(mes)}",
                  f"O mês termina com {_reais(final)}.",
                  "Ver se falta importar o débito automático ou lançar alguma receita.", valor=final, meses=(mes,))


# ── Cadastro ──────────────────────────────────────────────────────────────────
def _auditar_cadastro(a: _Achados, membros: dict):
    def add(gravidade, tipo, nome, detalhe, sugestao):
        a.add(gravidade, CADASTRO, tipo, nome, detalhe, sugestao)

    por_cpf, por_nome, por_dabb = defaultdict(list), defaultdict(list), defaultdict(list)
    sem_nascimento = 0
    for m in membros.values():
        cpf = _digitos(m.cpf)
        if cpf:
            por_cpf[cpf].append(m)
        if m.status == "removido":
            continue
        nome = _nome_membro(m)
        por_nome[_chave(m.nome_completo)].append(m)
        codigo = _digitos(m.codigo_dabb).lstrip("0")
        if m.status == "ativo" and codigo:
            por_dabb[codigo].append(m)
        if not _chave(m.nome_completo):
            add(ERRO, "Associado sem nome", nome, "O nome está vazio.", "Completar o cadastro.")
        if not cpf:
            add(INCOMPLETO, "Associado sem CPF", nome, "O CPF não foi informado.", "Completar o cadastro.")
        elif not cpf_valido(cpf):
            add(ERRO, "CPF inválido", nome, f"O CPF gravado, {m.cpf}, não é válido (dígitos não conferem).",
                "Conferir o CPF no documento.")
        nasc, fil = m.data_nascimento, m.data_filiacao
        if not nasc:
            sem_nascimento += 1
        elif not 18 <= (a.hoje - nasc).days / 365.25 <= 110:
            # Ano digitado com dois números vira 20xx: 54 -> 2054.
            seculo = f" O certo deve ser {nasc.year - 100}." if nasc.year >= 2000 else ""
            add(ERRO, "Data de nascimento improvável", nome, f"A data gravada é {_data(nasc)}.",
                f"Corrigir o ano de nascimento.{seculo}")
        if fil and (fil > a.hoje or (nasc and nasc <= a.hoje and fil <= nasc)):
            add(ERRO, "Data de filiação improvável", nome, f"A data gravada é {_data(fil)}.",
                "Conferir a ficha de filiação.")
        email = (m.email or "").strip()
        if email.strip("-") and not _chave(email).startswith("nao ") and not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}", email):
            add(ERRO, "E-mail inválido", nome, f"O e-mail gravado é “{email}”.", "Corrigir o e-mail.")
        cep = (m.cep or "").strip()
        if cep.strip("-") and len(_digitos(cep)) != 8:
            add(ERRO, "CEP inválido", nome, f"O CEP gravado é “{cep}” (precisa ter 8 números).", "Corrigir o CEP.")

    for grupo in por_cpf.values():
        if len(grupo) > 1:
            em_uso = sum(m.status != "removido" for m in grupo)
            add(ERRO if em_uso > 1 else CONFERIR, "Mesmo CPF em mais de um cadastro", _nome_membro(grupo[0]),
                "Cadastros: " + "; ".join(f"{_nome_membro(m)} - {m.status}" for m in grupo) + ".",
                "Manter um cadastro só e conferir em qual estão os pagamentos.")
    for chave, grupo in por_nome.items():
        if chave and len(grupo) > 1 and len({_digitos(m.cpf) for m in grupo}) > 1:
            add(CONFERIR, "Nome repetido com CPF diferente", _nome_membro(grupo[0]),
                "Cadastros: " + "; ".join(_nome_membro(m) for m in grupo) + ".",
                "Confirmar se são pessoas diferentes; atenção ao lançar pagamentos.")
    for codigo, grupo in por_dabb.items():
        if len(grupo) > 1:
            add(ERRO, "Mesmo código DABB em mais de um associado", _nome_membro(grupo[0]),
                f"Código {codigo}: " + "; ".join(_nome_membro(m) for m in grupo) + ".",
                "Corrigir o código; o débito pode ser baixado no associado errado.")
    if sem_nascimento:
        add(INCOMPLETO, "Associados sem data de nascimento", f"{sem_nascimento} associado(s)",
            "Não aparecem na lista de aniversariantes.", "Completar aos poucos no Cadastro de Associados.")


def auditar(db: Session, *, periodo: str, valor_padrao: Callable[[str], float], taxa: float,
            saldo_calculado: Callable[[str], float], hoje: Optional[date] = None) -> list[dict]:
    """Todas as ocorrências do período (`AAAA` ou `AAAA-MM`), das mais graves para as
    mais leves. As que não têm mês (cadastro, data impossível) entram sempre."""
    a = _Achados(hoje or date.today())
    membros = {m.id: m for m in db.query(models.Membro).all()}
    _auditar_mensalidades(db, a, membros, valor_padrao, taxa)
    _auditar_movimentos(db, a, models.Despesa, DESPESAS, "data_despesa", "fornecedor", "saida")
    _auditar_movimentos(db, a, models.OutraRenda, RECEITAS, "data_recebimento", "fonte", "entrada")
    _auditar_conciliacao(db, a)
    _auditar_aplicacoes(db, a)
    _auditar_saldos(db, a, saldo_calculado)
    _auditar_cadastro(a, membros)

    itens = [i for i in a.itens if not i["meses"] or any(m.startswith(periodo) for m in i["meses"])]
    ordem = list(GRAVIDADES)
    itens.sort(key=lambda i: (ordem.index(i["gravidade"]), AREAS.index(i["area"]), i["tipo"],
                              i["meses"][:1], _chave(i["registro"])))
    return itens
