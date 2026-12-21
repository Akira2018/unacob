from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, Body, Request, Query
from fastapi.responses import StreamingResponse, FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

import auditoria
import models
import schemas

from database import engine, get_db, Base, SessionLocal
from auth import get_current_user, verify_password, get_password_hash, create_access_token, SECRET_KEY, ALGORITHM
from jose import jwt, JWTError
from typing import Optional, List
import os
import io
import re
import json
import secrets
import shutil
import sqlite3
import tempfile
import unicodedata
import smtplib
import threading
import time
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from dotenv import load_dotenv
from sqlalchemy import or_, cast, String, inspect, text
from sqlalchemy import func as sql_func
from sqlalchemy.exc import IntegrityError
from collections import defaultdict
import calendar
import uuid
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None

load_dotenv(Path(__file__).resolve().parent / ".env")

BACKUP_RETENTION_COUNT = max(1, int(os.getenv("BACKUP_RETENTION_COUNT", "10")))
AUTO_BACKUP_ON_STARTUP = os.getenv("AUTO_BACKUP_ON_STARTUP", "true").strip().lower() not in {"0", "false", "no"}
SCHEDULED_BACKUP_ENABLED = os.getenv("SCHEDULED_BACKUP_ENABLED", "true").strip().lower() not in {"0", "false", "no"}
SCHEDULED_BACKUP_HOUR = min(23, max(0, int(os.getenv("SCHEDULED_BACKUP_HOUR", "20"))))
SCHEDULED_BACKUP_INTERVAL_SECONDS = max(300, int(os.getenv("SCHEDULED_BACKUP_INTERVAL_SECONDS", "900")))
BACKUP_TIMEZONE = os.getenv("BACKUP_TIMEZONE", "America/Sao_Paulo").strip() or "America/Sao_Paulo"
DABB_TAXA_BIMESTRAL = round(float(os.getenv("DABB_TAXA_BIMESTRAL", "1.00")), 2)
DABB_VALOR_MENSAL_PADRAO = round(float(os.getenv("DABB_VALOR_MENSAL_PADRAO", "35.00")), 2)
DABB_EMPRESA = (os.getenv("DABB_EMPRESA", "UNIAO DOS APOSENTADO").strip() or "UNIAO DOS APOSENTADO")[:18]
DABB_CONVENIO = re.sub(r"\D", "", os.getenv("DABB_CONVENIO", "112339"))[:6].rjust(6, "0")
DABB_ARQUIVO_PREFIXO = (os.getenv("DABB_ARQUIVO_PREFIXO", "DBT").strip() or "DBT")[:3].upper()
DABB_LAYOUT = (os.getenv("DABB_LAYOUT", "10006").strip() or "10006")[:5].rjust(5, "0")
DABB_ARQUIVO_CONVENIO_NOME = re.sub(r"\D", "", os.getenv("DABB_ARQUIVO_CONVENIO_NOME", DABB_CONVENIO[-5:])) or DABB_CONVENIO[-5:]

try:
    BACKUP_TZINFO = ZoneInfo(BACKUP_TIMEZONE)
except ZoneInfoNotFoundError:
    BACKUP_TIMEZONE = "UTC"
    BACKUP_TZINFO = timezone.utc

# Create tables
Base.metadata.create_all(bind=engine)


# Códigos alinhados ao "Plano de Contas Referencial" (ITG 2002 - entidades sem fins
# lucrativos): contas de entrada usam a hierarquia de Receitas (4.01.x) e as de saída
# a hierarquia de Despesas (4.02.x). Quando várias contas práticas da UNACOB caem sob a
# mesma conta sintética do referencial, um sufixo extra as mantém únicas e rastreáveis
# até a conta oficial (ex.: 4.02.02.01.08 "Despesas com Viagens, Diárias e Ajuda de
# Custo" vira 4.02.02.01.08.01, .02, .03... para cada conta específica da UNACOB).
PLANO_CONTAS_PADRAO = [
    {"codigo": "4.01.01.09.03", "nome": "Mensalidades", "tipo": "entrada", "ordem": 110},
    {"codigo": "4.01.01.09.02", "nome": "Fundo social", "tipo": "entrada", "ordem": 120},
    {"codigo": "4.01.01.09.09", "nome": "Fundo para ações jurídicas", "tipo": "entrada", "ordem": 130},
    {"codigo": "4.01.05.01.01", "nome": "Resgate da conta de investimentos", "tipo": "entrada", "ordem": 140},
    {"codigo": "4.01.09.01.09", "nome": "Outras arrecadações", "tipo": "entrada", "ordem": 150},
    {"codigo": "4.01.05.01.09", "nome": "Estorno de tarifa bancária", "tipo": "entrada", "ordem": 160},
    {"codigo": "4.02.09.01.09.01", "nome": "Auxílio funeral emergencial", "tipo": "saida", "ordem": 210},
    {"codigo": "4.02.02.01.08.01", "nome": "Diárias/Alimentação", "tipo": "saida", "ordem": 220},
    {"codigo": "4.02.02.01.08.02", "nome": "Hospedagens", "tipo": "saida", "ordem": 230},
    {"codigo": "4.02.02.01.08.03", "nome": "Passagens aéreas e terrestres", "tipo": "saida", "ordem": 240},
    {"codigo": "4.02.02.01.04", "nome": "Combustível, pedágio, taxi, uber", "tipo": "saida", "ordem": 250},
    {"codigo": "4.02.02.01.08.04", "nome": "Ajuda de custo - Estacionamento/área azul", "tipo": "saida", "ordem": 260},
    {"codigo": "4.02.02.01.01.01", "nome": "Contribuição Assoc. de Classe (FAACO)", "tipo": "saida", "ordem": 270},
    {"codigo": "4.02.02.01.02.01", "nome": "Xerox/serviços gráficos", "tipo": "saida", "ordem": 280},
    {"codigo": "4.02.03.02.09", "nome": "Impostos e Taxas (IPTU, ISS, Cartórios)", "tipo": "saida", "ordem": 290},
    {"codigo": "4.02.02.01.19.01", "nome": "Comemorações e eventos", "tipo": "saida", "ordem": 300},
    {"codigo": "4.02.02.01.07.01", "nome": "Conservação, manutenção e limpeza", "tipo": "saida", "ordem": 310},
    {"codigo": "4.02.02.01.07.02", "nome": "Obras e reparos", "tipo": "saida", "ordem": 320},
    {"codigo": "4.02.02.01.19.02", "nome": "Despesas postais", "tipo": "saida", "ordem": 330},
    {"codigo": "4.02.02.01.19.03", "nome": "Custas processuais/consig.a terceiros - JANOT", "tipo": "saida", "ordem": 340},
    {"codigo": "4.02.02.01.02.02", "nome": "Honorários Contábeis", "tipo": "saida", "ordem": 350},
    {"codigo": "4.02.02.01.19.04", "nome": "Seguros", "tipo": "saida", "ordem": 360},
    {"codigo": "4.02.02.01.19.05", "nome": "Máquinas, Aparelhos e Equipamentos", "tipo": "saida", "ordem": 370},
    {"codigo": "4.02.02.01.06.01", "nome": "Materiais para Escritório", "tipo": "saida", "ordem": 380},
    {"codigo": "4.02.02.01.06.02", "nome": "Copa e cozinha - insumos", "tipo": "saida", "ordem": 390},
    {"codigo": "4.02.02.01.19.06", "nome": "Móveis e Utensílios", "tipo": "saida", "ordem": 400},
    {"codigo": "4.02.02.01.05.01", "nome": "Energia elétrica - CPFL", "tipo": "saida", "ordem": 410},
    {"codigo": "4.02.02.01.05.02", "nome": "Consumo de água - DAE", "tipo": "saida", "ordem": 420},
    {"codigo": "4.02.03.01.09", "nome": "Despesas bancárias", "tipo": "saida", "ordem": 430},
    {"codigo": "4.02.02.01.05.03", "nome": "Telefone e Internet", "tipo": "saida", "ordem": 440},
    {"codigo": "4.02.02.01.01.02", "nome": "Repasse fundo ações judiciais", "tipo": "saida", "ordem": 450},
    {"codigo": "4.02.02.01.01.03", "nome": "Repasse fundo ações sociais", "tipo": "saida", "ordem": 460},
    {"codigo": "4.02.02.01.09", "nome": "Sorteios e brindes", "tipo": "saida", "ordem": 470},
    {"codigo": "4.02.09.01.09.02", "nome": "Perda de associados", "tipo": "saida", "ordem": 480},
    {"codigo": "4.02.03.02.05", "nome": "Provisão para impostos e taxas (ISS)", "tipo": "saida", "ordem": 490},
    {"codigo": "4.02.09.01.09.03", "nome": "Aplicação investimentos", "tipo": "saida", "ordem": 500},
    {"codigo": "4.02.09.01.09.04", "nome": "Resgate para suprimento do caixa", "tipo": "saida", "ordem": 510},
    {"codigo": "4.02.03.01.02", "nome": "Estorno de Mensalidade", "tipo": "saida", "ordem": 520},
    {"codigo": "4.02.09.01.09.05", "nome": "Outras despesas diversas", "tipo": "saida", "ordem": 530},
]

PLANO_CONTAS_PADRAO_POR_CODIGO = {c["codigo"]: c for c in PLANO_CONTAS_PADRAO}

# Códigos de contas referenciados diretamente pelo código (fora do CRUD de plano de
# contas), usados por relatórios e pela categorização automática de importações OFX.
# Mantidos como constantes para não ficarem desatualizados numa próxima renumeração.
CODIGO_CONTA_MENSALIDADES = "4.01.01.09.03"
CODIGO_CONTA_OUTRAS_ARRECADACOES = "4.01.09.01.09"
CODIGO_CONTA_ENERGIA_ELETRICA = "4.02.02.01.05.01"
CODIGO_CONTA_CONSUMO_AGUA = "4.02.02.01.05.02"
CODIGO_CONTA_DESPESAS_BANCARIAS = "4.02.03.01.09"
CODIGO_CONTA_TELEFONE_INTERNET = "4.02.02.01.05.03"

# Migração única: mapeia os códigos antigos (numeração interna 1.x/2.x) para os novos
# códigos do plano referencial acima, preservando o mesmo registro (mesmo id) para não
# quebrar despesas/receitas já lançadas. Roda uma vez por conta; depois que o código é
# migrado ele deixa de bater com este dicionário e a linha correspondente é ignorada.
# Contas duplicadas pré-existentes (desde 2026-03): mesmo nome, código numérico avulso
# (provavelmente de uma importação antiga) coexistindo com a conta "canônica" 1.x/2.x.
# Mapeia o código legado -> código novo (referencial) da conta canônica correspondente,
# para reatribuir despesas/rendas vinculadas e remover a linha duplicada.
PLANO_CONTAS_DUPLICATAS_LEGADAS_PARA_NOVO = {
    "10008": "4.01.01.09.03",
    "10013": "4.01.09.01.09",
    "558": "4.02.09.01.09.01",
    "569": "4.02.02.01.08.01",
    "316": "4.02.02.01.08.03",
    "565": "4.02.02.01.08.04",
    "562": "4.02.02.01.01.01",
    "573": "4.02.03.02.09",
    "559": "4.02.02.01.19.01",
    "323": "4.02.02.01.19.02",
    "365": "4.02.02.01.19.03",
    "361": "4.02.02.01.02.02",
    "326": "4.02.02.01.19.04",
    "119": "4.02.02.01.19.05",
    "359": "4.02.02.01.06.01",
    "10003": "4.02.02.01.06.02",
    "116": "4.02.02.01.19.06",
    "354": "4.02.02.01.05.01",
    "355": "4.02.02.01.05.02",
    "535": "4.02.03.01.09",
    "322": "4.02.02.01.05.03",
}

PLANO_CONTAS_MIGRACAO_CODIGO_ANTIGO_PARA_NOVO = {
    "1.1": "4.01.01.09.03",
    "1.2": "4.01.01.09.02",
    "1.3": "4.01.01.09.09",
    "1.4": "4.01.05.01.01",
    "1.5": "4.01.09.01.09",
    "1.6": "4.01.05.01.09",
    "2.1": "4.02.09.01.09.01",
    "2.2": "4.02.02.01.08.01",
    "2.3": "4.02.02.01.08.02",
    "2.4": "4.02.02.01.08.03",
    "2.5": "4.02.02.01.04",
    "2.6": "4.02.02.01.08.04",
    "2.7": "4.02.02.01.01.01",
    "2.8": "4.02.02.01.02.01",
    "2.9": "4.02.03.02.09",
    "2.10": "4.02.02.01.19.01",
    "2.11": "4.02.02.01.07.01",
    "2.12": "4.02.02.01.07.02",
    "2.13": "4.02.02.01.19.02",
    "2.14": "4.02.02.01.19.03",
    "2.15": "4.02.02.01.02.02",
    "2.16": "4.02.02.01.19.04",
    "2.17": "4.02.02.01.19.05",
    "2.18": "4.02.02.01.06.01",
    "2.19": "4.02.02.01.06.02",
    "2.20": "4.02.02.01.19.06",
    "2.21": "4.02.02.01.05.01",
    "2.22": "4.02.02.01.05.02",
    "2.23": "4.02.03.01.09",
    "2.24": "4.02.02.01.05.03",
    "2.25": "4.02.02.01.01.02",
    "2.26": "4.02.02.01.01.03",
    "2.27": "4.02.02.01.09",
    "2.28": "4.02.09.01.09.02",
    "2.29": "4.02.03.02.05",
    "2.30": "4.02.09.01.09.03",
    "2.31": "4.02.09.01.09.04",
    "2.32": "4.02.03.01.02",
    "2.33": "4.02.09.01.09.05",
}


def _normalizar_codigo_conta_seed(codigo: Optional[str]) -> str:
    return (codigo or "").strip().replace(",", ".")


def _normalizar_tipo_conta_seed(tipo: Optional[str]) -> str:
    tipo_norm = unicodedata.normalize("NFKD", (tipo or "")).encode("ascii", "ignore").decode().strip().lower()
    if tipo_norm in {"entrada", "entradas"}:
        return "entrada"
    if tipo_norm in {"saida", "saidas"}:
        return "saida"
    return ""


def _tipo_conta_por_codigo(codigo: str) -> str:
    if codigo.startswith("1."):
        return "entrada"
    if codigo.startswith("2."):
        return "saida"
    return "saida"


def _cidade_corrompida(valor: Optional[str]) -> bool:
    cidade = (valor or "").strip()
    if not cidade or cidade == "-":
        return False

    if len(cidade) > 60:
        return True
    if "\n" in cidade:
        return True

    possui_pontuacao_frase = any(ch in cidade for ch in [".", ";", "!", "?"])
    palavras = [p for p in cidade.split() if p]
    if possui_pontuacao_frase and len(palavras) >= 6:
        return True

    cidade_norm = unicodedata.normalize("NFKD", cidade).encode("ascii", "ignore").decode().lower()
    marcadores = [
        "as vezes",
        "isso acontece",
        "sao apresentados",
        "sistema de classificacao",
        "estao sendo construidos",
    ]
    return any(marker in cidade_norm for marker in marcadores)


def _normalizar_chave_alfabetica(valor: Optional[str]) -> str:
    texto = unicodedata.normalize("NFKD", (valor or "")).encode("ascii", "ignore").decode()
    texto = re.sub(r"[^A-Za-z0-9]+", " ", texto).strip().lower()
    return re.sub(r"\s+", " ", texto)


def _ordenar_membros_por_nome(membros: list[models.Membro]) -> list[models.Membro]:
    return sorted(
        membros,
        key=lambda m: (_normalizar_chave_alfabetica(m.nome_completo), m.matricula or "", m.id or ""),
    )


def _normalizar_texto_cadastro(valor: Optional[str]) -> Optional[str]:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _normalizar_payload_membro(payload: dict) -> dict:
    campos_texto = [
        "matricula", "inscricao", "nome_completo", "cpf", "cpf2", "codigo_dabb",
        "codigo_barras_dabb", "email", "telefone", "celular", "ddd", "endereco",
        "numero", "complemento", "bairro", "cidade", "estado", "cep", "ect",
        "status", "sexo", "cat", "beneficio", "observacoes",
    ]
    for campo in campos_texto:
        if campo in payload:
            payload[campo] = _normalizar_texto_cadastro(payload[campo])

    if _cidade_corrompida(payload.get("cidade")):
        observacoes = payload.get("observacoes") or ""
        cidade = payload.get("cidade") or ""
        if cidade and cidade not in observacoes:
            payload["observacoes"] = f"{observacoes}\n{cidade}".strip() if observacoes else cidade
        payload["cidade"] = None

    return payload


def _cidade_para_relatorio(membro: models.Membro) -> Optional[str]:
    cidade = _normalizar_texto_cadastro(membro.cidade)
    if not cidade or _cidade_corrompida(cidade):
        return None
    return cidade


def _arquivar_membro_removido(membro: models.Membro) -> None:
    membro.status = "removido"
    membro.dabb_habilitado = False
    obs = (membro.observacoes or "").strip()
    nota = f"Associado removido do cadastro em {datetime.utcnow().date().isoformat()}."
    if nota not in obs:
        membro.observacoes = f"{obs}\n{nota}".strip() if obs else nota
    membro.updated_at = datetime.utcnow()


def _ensure_financeiro_columns_and_seed_contas():
    inspector = inspect(engine)

    def _has_column(table_name: str, column_name: str) -> bool:
        try:
            cols = inspector.get_columns(table_name)
        except Exception:
            return False
        return any(c.get("name") == column_name for c in cols)

    def _ensure_column(table_name: str, column_name: str, ddl_type: str) -> None:
        if _has_column(table_name, column_name) is False:
            conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {ddl_type}"))

    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS configuracoes_sistema (chave VARCHAR(100) PRIMARY KEY, valor TEXT, updated_at TIMESTAMP)"))
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS historico_configuracao_dabb ("
            "id VARCHAR(36) PRIMARY KEY, "
            "user_id VARCHAR(36), "
            "tipo_evento VARCHAR(50), "
            "valor_mensal_anterior NUMERIC(12,2), "
            "valor_mensal_novo NUMERIC(12,2), "
            "taxa_anterior NUMERIC(12,2), "
            "taxa_nova NUMERIC(12,2), "
            "aplicar_reajuste_todos BOOLEAN, "
            "somente_habilitados_dabb BOOLEAN, "
            "quantidade_membros_afetados INTEGER, "
            "observacoes TEXT, "
            "created_at TIMESTAMP)"
        ))
        _ensure_column("historico_configuracao_dabb", "vigencia", "VARCHAR(7)")
        _ensure_column("membros", "codigo_barras_dabb", "VARCHAR(50)")
        _ensure_column("membros", "dabb_habilitado", "BOOLEAN")
        _ensure_column("membros", "dabb_valor_mensalidade", "NUMERIC(12,2)")
        _ensure_column("despesas", "conta_id", "VARCHAR(36)")
        _ensure_column("despesas", "conta_codigo", "VARCHAR(20)")
        _ensure_column("despesas", "conta_nome", "VARCHAR(255)")

        _ensure_column("outras_rendas", "conta_id", "VARCHAR(36)")
        _ensure_column("outras_rendas", "conta_codigo", "VARCHAR(20)")
        _ensure_column("outras_rendas", "conta_nome", "VARCHAR(255)")

        _ensure_column("aplicacoes_financeiras", "data_aplicacao", "DATE")
        _ensure_column("aplicacoes_financeiras", "origem_registro", "VARCHAR(50)")
        _ensure_column("aplicacoes_financeiras", "conta_origem", "VARCHAR(150)")
        _ensure_column("aplicacoes_financeiras", "arquivo_origem", "VARCHAR(255)")
        _ensure_column("aplicacoes_financeiras", "imposto_renda", "FLOAT")
        _ensure_column("aplicacoes_financeiras", "iof", "FLOAT")
        _ensure_column("aplicacoes_financeiras", "rendimento_liquido", "FLOAT")
        _ensure_column("aplicacoes_financeiras", "updated_at", "TIMESTAMP")
        _ensure_column("conciliacoes", "despesa_id", "VARCHAR(36)")
        _ensure_column("conciliacoes", "outra_renda_id", "VARCHAR(36)")
        _ensure_column("pagamentos", "data_credito_banco", "DATE")

        # A mesma conta (código) pode existir como entrada E como saída: o índice
        # único antigo era só pelo código. Passa a ser único por (código, tipo).
        indices = conn.execute(text("PRAGMA index_list('plano_contas')")).fetchall()
        if any(row[1] == "ix_plano_contas_codigo" and row[2] for row in indices):
            conn.execute(text("DROP INDEX ix_plano_contas_codigo"))
            conn.execute(text("CREATE INDEX ix_plano_contas_codigo ON plano_contas (codigo)"))

    from database import SessionLocal
    db = SessionLocal()
    try:
        for codigo_antigo, codigo_novo in PLANO_CONTAS_MIGRACAO_CODIGO_ANTIGO_PARA_NOVO.items():
            conta_antiga = db.query(models.PlanoConta).filter(models.PlanoConta.codigo == codigo_antigo).first()
            if not conta_antiga:
                continue
            ja_existe_novo = db.query(models.PlanoConta).filter(
                models.PlanoConta.codigo == codigo_novo,
                models.PlanoConta.id != conta_antiga.id,
            ).first()
            if ja_existe_novo:
                continue

            conta_antiga.codigo = codigo_novo
            conta_antiga.updated_at = datetime.utcnow()

            db.query(models.Despesa).filter(models.Despesa.conta_id == conta_antiga.id).update(
                {models.Despesa.conta_codigo: codigo_novo}, synchronize_session=False,
            )
            db.query(models.OutraRenda).filter(models.OutraRenda.conta_id == conta_antiga.id).update(
                {models.OutraRenda.conta_codigo: codigo_novo}, synchronize_session=False,
            )
        db.commit()

        for codigo_legado, codigo_novo in PLANO_CONTAS_DUPLICATAS_LEGADAS_PARA_NOVO.items():
            legada = db.query(models.PlanoConta).filter(models.PlanoConta.codigo == codigo_legado).first()
            canonica = db.query(models.PlanoConta).filter(models.PlanoConta.codigo == codigo_novo).first()
            if not legada or not canonica or legada.id == canonica.id:
                continue

            db.query(models.Despesa).filter(models.Despesa.conta_id == legada.id).update(
                {
                    models.Despesa.conta_id: canonica.id,
                    models.Despesa.conta_codigo: canonica.codigo,
                    models.Despesa.conta_nome: canonica.nome,
                },
                synchronize_session=False,
            )
            db.query(models.OutraRenda).filter(models.OutraRenda.conta_id == legada.id).update(
                {
                    models.OutraRenda.conta_id: canonica.id,
                    models.OutraRenda.conta_codigo: canonica.codigo,
                    models.OutraRenda.conta_nome: canonica.nome,
                },
                synchronize_session=False,
            )

            for previsao in db.query(models.PrevisaoOrcamentaria).filter(models.PrevisaoOrcamentaria.conta_id == legada.id).all():
                conflito = db.query(models.PrevisaoOrcamentaria).filter(
                    models.PrevisaoOrcamentaria.conta_id == canonica.id,
                    models.PrevisaoOrcamentaria.ano == previsao.ano,
                    models.PrevisaoOrcamentaria.mes == previsao.mes,
                ).first()
                if conflito:
                    db.delete(previsao)
                else:
                    previsao.conta_id = canonica.id

            for previsao_anual in db.query(models.PrevisaoOrcamentariaAnual).filter(models.PrevisaoOrcamentariaAnual.conta_id == legada.id).all():
                conflito = db.query(models.PrevisaoOrcamentariaAnual).filter(
                    models.PrevisaoOrcamentariaAnual.conta_id == canonica.id,
                    models.PrevisaoOrcamentariaAnual.ano == previsao_anual.ano,
                ).first()
                if conflito:
                    db.delete(previsao_anual)
                else:
                    previsao_anual.conta_id = canonica.id

            db.flush()
            db.delete(legada)
        db.commit()

        contas_existentes = db.query(models.PlanoConta).order_by(models.PlanoConta.created_at.asc()).all()
        existentes = {}

        for conta in contas_existentes:
            codigo_norm = _normalizar_codigo_conta_seed(conta.codigo)
            if not codigo_norm:
                continue

            conta.codigo = codigo_norm
            tipo_norm = _normalizar_tipo_conta_seed(conta.tipo)
            conta.tipo = tipo_norm or _tipo_conta_por_codigo(codigo_norm)

            # Duplicata = mesmo código E mesmo tipo; entrada e saída com o mesmo
            # código são contas diferentes e convivem.
            chave = (codigo_norm, conta.tipo)
            principal = existentes.get(chave)
            if not principal:
                existentes[chave] = conta
                continue

            db.query(models.Despesa).filter(models.Despesa.conta_id == conta.id).update(
                {
                    models.Despesa.conta_id: principal.id,
                    models.Despesa.conta_codigo: principal.codigo,
                    models.Despesa.conta_nome: principal.nome,
                },
                synchronize_session=False,
            )
            db.query(models.OutraRenda).filter(models.OutraRenda.conta_id == conta.id).update(
                {
                    models.OutraRenda.conta_id: principal.id,
                    models.OutraRenda.conta_codigo: principal.codigo,
                    models.OutraRenda.conta_nome: principal.nome,
                },
                synchronize_session=False,
            )
            db.delete(conta)

        for conta in existentes.values():
            padrao = PLANO_CONTAS_PADRAO_POR_CODIGO.get(conta.codigo)
            if padrao and padrao["tipo"] == conta.tipo:
                conta.nome = padrao["nome"]
                conta.ordem = padrao["ordem"]

            if conta.ativo is None:
                conta.ativo = True
            conta.updated_at = datetime.utcnow()

        for conta in PLANO_CONTAS_PADRAO:
            atual = existentes.get((conta["codigo"], conta["tipo"]))
            if atual:
                atual.nome = conta["nome"]
                atual.tipo = conta["tipo"]
                atual.ordem = conta["ordem"]
                if atual.ativo is None:
                    atual.ativo = True
                atual.updated_at = datetime.utcnow()
            else:
                db.add(models.PlanoConta(
                    id=str(uuid.uuid4()),
                    codigo=conta["codigo"],
                    nome=conta["nome"],
                    tipo=conta["tipo"],
                    ordem=conta["ordem"],
                    ativo=True,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                ))

        membros = db.query(models.Membro).all()
        for membro in membros:
            if membro.dabb_habilitado is None:
                membro.dabb_habilitado = True
            cidade_atual = (membro.cidade or "").strip()
            if not cidade_atual:
                continue

            if _cidade_corrompida(cidade_atual):
                obs_atual = (membro.observacoes or "").strip()
                if cidade_atual not in obs_atual:
                    membro.observacoes = f"{obs_atual}\n{cidade_atual}".strip() if obs_atual else cidade_atual
                membro.cidade = None
                membro.updated_at = datetime.utcnow()

        db.commit()
    finally:
        db.close()


_ensure_financeiro_columns_and_seed_contas()


def _get_config(db: Session, chave: str, default: Optional[str] = None) -> Optional[str]:
    item = db.query(models.ConfiguracaoSistema).filter(models.ConfiguracaoSistema.chave == chave).first()
    if not item or item.valor in (None, ""):
        return default
    return item.valor


def _set_config(db: Session, chave: str, valor: Optional[str]) -> None:
    item = db.query(models.ConfiguracaoSistema).filter(models.ConfiguracaoSistema.chave == chave).first()
    if not item:
        item = models.ConfiguracaoSistema(chave=chave, valor=valor, updated_at=datetime.utcnow())
        db.add(item)
    else:
        item.valor = valor
        item.updated_at = datetime.utcnow()


def _get_dabb_taxa_bimestral(db: Session) -> float:
    return round(float(_get_config(db, "dabb_taxa_bimestral", str(DABB_TAXA_BIMESTRAL)) or DABB_TAXA_BIMESTRAL), 2)


MES_INICIO_VALOR_CONFIGURAVEL = "2026-01"  # antes disso a mensalidade era R$ 33,00
REAJUSTE_CANCELADO = "reajuste_cancelado"


def _vigencia_reajuste(reajuste: models.HistoricoConfiguracaoDabb) -> str:
    return reajuste.vigencia or reajuste.created_at.strftime("%Y-%m")


def _reajustes_mensalidade(db: Session) -> list[models.HistoricoConfiguracaoDabb]:
    """Mudanças de valor da mensalidade em vigor ou agendadas, na ordem em que foram salvas."""
    itens = db.query(models.HistoricoConfiguracaoDabb).filter(
        models.HistoricoConfiguracaoDabb.valor_mensal_novo.isnot(None),
        models.HistoricoConfiguracaoDabb.valor_mensal_anterior.isnot(None),
        models.HistoricoConfiguracaoDabb.created_at.isnot(None),
    ).order_by(models.HistoricoConfiguracaoDabb.created_at.asc()).all()
    return [
        r for r in itens
        if r.tipo_evento != REAJUSTE_CANCELADO
        # valores iguais: só mudou a taxa bancária
        and round(float(r.valor_mensal_anterior), 2) != round(float(r.valor_mensal_novo), 2)
    ]


def _reajustes_agendados(db: Session) -> list[models.HistoricoConfiguracaoDabb]:
    mes_atual = date.today().strftime("%Y-%m")
    return [r for r in _reajustes_mensalidade(db) if _vigencia_reajuste(r) > mes_atual]


def _get_dabb_valor_mensal_padrao(db: Session) -> float:
    """Valor da mensalidade em vigor hoje."""
    return _get_dabb_valor_mensal_padrao_para_mes(db, date.today().strftime("%Y-%m"))


def _get_dabb_valor_mensal_padrao_para_mes(db: Session, mes_referencia: Optional[str] = None) -> float:
    """Valor da mensalidade na competência (AAAA-MM), respeitando a vigência dos reajustes."""
    if not mes_referencia:
        return _get_dabb_valor_mensal_padrao(db)

    mes_norm = str(mes_referencia).strip()[:7]
    if mes_norm < MES_INICIO_VALOR_CONFIGURAVEL:
        return 33.00

    reajustes = _reajustes_mensalidade(db)
    # O último salvo prevalece (permite corrigir um valor digitado errado).
    for reajuste in reversed(reajustes):
        if _vigencia_reajuste(reajuste) <= mes_norm:
            return round(float(reajuste.valor_mensal_novo), 2)
    if reajustes:
        return round(float(reajustes[0].valor_mensal_anterior), 2)

    padrao = str(DABB_VALOR_MENSAL_PADRAO)
    return round(float(_get_config(db, "dabb_valor_mensal_padrao", padrao) or padrao), 2)


def _registrar_historico_configuracao_dabb(
    db: Session,
    current_user,
    tipo_evento: str,
    valor_mensal_anterior: Optional[float],
    valor_mensal_novo: Optional[float],
    taxa_anterior: Optional[float],
    taxa_nova: Optional[float],
    vigencia: Optional[str] = None,
    observacoes: Optional[str] = None,
):
    db.add(models.HistoricoConfiguracaoDabb(
        id=str(uuid.uuid4()),
        user_id=getattr(current_user, "id", None),
        tipo_evento=tipo_evento,
        valor_mensal_anterior=valor_mensal_anterior,
        valor_mensal_novo=valor_mensal_novo,
        taxa_anterior=taxa_anterior,
        taxa_nova=taxa_nova,
        vigencia=vigencia,
        observacoes=observacoes,
        created_at=datetime.utcnow(),
    ))


app = FastAPI(title="UNACOB - União dos aposentados dos correios em Bauru - SP API", version="1.0.0")

# Endpoint para upload e processamento do PDF do Banco do Brasil
import pdfplumber
import os
from fastapi import UploadFile, File

@app.post("/api/conciliacao/importar/pdf-bb")
async def importar_pdf_bb(
    file: UploadFile = File(...),
    data_lancamento: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    nome_arquivo = (file.filename or "").strip() or "extrato_bb.pdf"
    if not nome_arquivo.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Arquivo deve ser PDF")

    temp_path = None
    banco = "DABB"

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            temp_path = tmp.name
            tmp.write(await file.read())

        with pdfplumber.open(temp_path) as pdf:
            texto = "\n".join((page.extract_text() or "") for page in pdf.pages).strip()

        if not texto:
            raise HTTPException(status_code=400, detail="Nao foi possivel extrair texto do PDF")

        if re.search(r"para Remessa", texto[:500], flags=re.IGNORECASE):
            raise HTTPException(
                status_code=400,
                detail="Este PDF é a REMESSA (cobrança enviada ao banco), não o que foi recebido. Importe o Relatório de Retorno.",
            )
        # Blocos sem data e valor são cadastros/exclusões de autorização, não débitos.
        transacoes = [tx for tx in _iterar_transacoes_pdf_bb(texto) if tx.get("data") or tx.get("valor")]
        data_credito = _data_credito_dabb_or_400(data_lancamento, [tx["data"] for tx in transacoes if tx.get("data")])
        conciliacoes_dabb = _indexar_conciliacoes_dabb(db)
        debitos_recusados = []
        total_debitado = 0.0

        membros_por_codigo_dabb = _indexar_membros_por_codigo_dabb(db)
        importados = []
        linhas_lidas = 0
        linhas_duplicadas = 0
        linhas_invalidas = 0
        total_baixas_automaticas = 0
        total_sem_membro = 0
        total_codigos_ambiguos = 0
        meses_lidos = set()
        codigos_sem_membro = {}
        codigos_ambiguos = {}
        diagnostico_dabb = {
            "linhas_detalhe_encontradas": 0,
            "linhas_detalhe_validas": 0,
            "motivos_invalidos": {},
            "exemplos_invalidos": [],
        }

        for indice, tx in enumerate(transacoes, start=1):
            diagnostico_dabb["linhas_detalhe_encontradas"] += 1
            codigo_dabb = tx.get("codigo_dabb")
            data = tx.get("data")
            valor = tx.get("valor")

            if not codigo_dabb or not data or valor is None:
                linhas_invalidas += 1
                diagnostico_dabb["motivos_invalidos"]["bloco_invalido"] = diagnostico_dabb["motivos_invalidos"].get("bloco_invalido", 0) + 1
                if len(diagnostico_dabb["exemplos_invalidos"]) < 5:
                    diagnostico_dabb["exemplos_invalidos"].append({
                        "linha": indice,
                        "motivo": "bloco_invalido",
                        "conteudo": (tx.get("bloco_original") or "")[:160],
                    })
                continue

            diagnostico_dabb["linhas_detalhe_validas"] += 1
            linhas_lidas += 1
            tipo = tx["tipo"]
            descricao = tx["descricao"]
            numero_doc = tx.get("numero_documento")
            nome_pagador = tx.get("nome")
            mes_ref = data.strftime("%Y-%m")
            meses_lidos.add(mes_ref)

            chave = (codigo_dabb, data, round(valor, 2))
            existe = conciliacoes_dabb.get(chave)
            if tx["motivo_recusa"]:
                _registrar_debito_recusado(db, debitos_recusados, existe, codigo_dabb, data, valor, tx["motivo_recusa"])
                continue

            total_debitado += valor
            if existe and _conciliacao_tem_baixa(db, existe):
                linhas_duplicadas += 1
                continue

            if existe:
                # Importado antes, mas sem baixa: refaz a baixa no mesmo registro.
                c = existe
                c.data_extrato = data_credito
                c.conciliado = False
            else:
                observacoes = [
                    f"Arquivo PDF BB: {nome_arquivo}",
                    f"codigo_dabb={codigo_dabb}",
                    f"data_debito={data.isoformat()}",
                ]
                if nome_pagador:
                    observacoes.append(f"nome={nome_pagador}")

                c = models.Conciliacao(
                    id=str(uuid.uuid4()),
                    user_id=current_user.id,
                    data_extrato=data_credito,
                    descricao_extrato=descricao,
                    valor_extrato=valor,
                    tipo=tipo,
                    mes_referencia=mes_ref,
                    banco=banco,
                    numero_documento=numero_doc,
                    conciliado=False,
                    observacoes=" | ".join(observacoes),
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.add(c)
                conciliacoes_dabb[chave] = c
            db.flush()

            remessa_item = _localizar_item_remessa_dabb(db, codigo_dabb, valor, data)
            if remessa_item:
                _baixar_pagamentos_por_remessa_item(
                    db=db,
                    conciliacao=c,
                    remessa_item=remessa_item,
                    user_id=current_user.id,
                    observacao_origem=(
                        f"Baixa automática via PDF Banco do Brasil ({mes_ref}) - "
                        f"codigo_dabb {codigo_dabb}"
                    ),
                )
                total_baixas_automaticas += 1
            else:
                membros_match = {}
                for variante in _variantes_codigo_dabb(codigo_dabb):
                    for membro in membros_por_codigo_dabb.get(variante, []):
                        membros_match[membro.id] = membro

                if len(membros_match) == 1:
                    membro = next(iter(membros_match.values()))
                    competencias_inferidas = _inferir_competencias_dabb_por_conciliacao(
                        db=db,
                        conciliacao=c,
                        membro=membro,
                    )
                    if competencias_inferidas:
                        _baixar_pagamentos_dabb_por_competencias_inferidas(
                            db=db,
                            conciliacao=c,
                            membro=membro,
                            competencias=competencias_inferidas,
                            user_id=current_user.id,
                            observacao_origem=(
                                f"Baixa automática via PDF Banco do Brasil ({mes_ref}) - "
                                f"codigo_dabb {codigo_dabb}"
                            ),
                        )
                    else:
                        _baixar_pagamento_mensalidade_por_conciliacao(
                            db=db,
                            conciliacao=c,
                            membro=membro,
                            user_id=current_user.id,
                            observacao_origem=(
                                f"Baixa automática via PDF Banco do Brasil ({mes_ref}) - "
                                f"codigo_dabb {codigo_dabb}"
                            ),
                        )
                    total_baixas_automaticas += 1
                elif len(membros_match) > 1:
                    total_codigos_ambiguos += 1
                    item = codigos_ambiguos.setdefault(codigo_dabb, {
                        "codigo_dabb": codigo_dabb,
                        "quantidade": 0,
                        "valores": set(),
                        "meses": set(),
                        "registros": set(),
                    })
                    item["quantidade"] += 1
                    item["valores"].add(round(float(valor or 0), 2))
                    item["meses"].add(mes_ref)
                    item["registros"].add("PDF")
                    c.observacoes = (
                        (c.observacoes + "\n") if c.observacoes else ""
                    ) + "Codigo DABB encontrado em mais de um membro ativo; baixa nao realizada automaticamente."
                else:
                    total_sem_membro += 1
                    item = codigos_sem_membro.setdefault(codigo_dabb, {
                        "codigo_dabb": codigo_dabb,
                        "quantidade": 0,
                        "valores": set(),
                        "meses": set(),
                        "registros": set(),
                    })
                    item["quantidade"] += 1
                    item["valores"].add(round(float(valor or 0), 2))
                    item["meses"].add(mes_ref)
                    item["registros"].add("PDF")
                    c.observacoes = (
                        (c.observacoes + "\n") if c.observacoes else ""
                    ) + "Nenhum membro ativo encontrado para o codigo DABB; baixa nao realizada automaticamente."

            importados.append({
                "data": data.strftime("%Y-%m-%d"),
                "descricao": descricao,
                "valor": valor,
                "tipo": tipo,
                "numero_doc": numero_doc,
                "codigo_dabb": codigo_dabb,
                "nome": nome_pagador,
                "conciliado": c.conciliado,
            })

        db.commit()
        meses_importados = sorted({item.get("data", "")[:7] for item in importados if item.get("data")})
        codigos_sem_membro_lista = [
            {
                "codigo_dabb": item["codigo_dabb"],
                "quantidade": item["quantidade"],
                "valores": sorted(item["valores"]),
                "meses": sorted(item["meses"]),
                "registros": sorted(item["registros"]),
            }
            for item in sorted(codigos_sem_membro.values(), key=lambda x: x["codigo_dabb"])
        ]
        codigos_ambiguos_lista = [
            {
                "codigo_dabb": item["codigo_dabb"],
                "quantidade": item["quantidade"],
                "valores": sorted(item["valores"]),
                "meses": sorted(item["meses"]),
                "registros": sorted(item["registros"]),
            }
            for item in sorted(codigos_ambiguos.values(), key=lambda x: x["codigo_dabb"])
        ]

        return {
            "ok": True,
            "mensagem": (
                f"PDF processado com sucesso: {len(importados)} lançamento(s) importado(s), "
                f"{total_baixas_automaticas} baixa(s) automática(s)."
            ),
            "total_importados": len(importados),
            "linhas_lidas": linhas_lidas,
            "linhas_duplicadas": linhas_duplicadas,
            "linhas_invalidas": linhas_invalidas,
            "total_baixas_automaticas": total_baixas_automaticas,
            "total_debitado": round(total_debitado, 2),
            "debitos_recusados": debitos_recusados,
            "total_despesas_automaticas": 0,
            "total_sem_membro": total_sem_membro,
            "total_codigos_ambiguos": total_codigos_ambiguos,
            "codigos_sem_membro": codigos_sem_membro_lista,
            "codigos_ambiguos": codigos_ambiguos_lista,
            "diagnostico_dabb": diagnostico_dabb,
            "meses_importados": meses_importados,
            "meses_lidos": sorted(meses_lidos),
            "registros": importados,
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao processar PDF do Banco do Brasil: {str(e)}")
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def create_startup_backup_if_needed():
    try:
        _ensure_daily_startup_backup()
    except Exception:
        # Falha de backup automático não deve impedir a API de iniciar.
        pass

    try:
        _start_backup_scheduler()
    except Exception:
        pass


@app.on_event("shutdown")
def stop_backup_scheduler():
    _backup_scheduler_stop_event.set()


FINANCE_API_PREFIXES = (
    "/api/pagamentos",
    "/api/contas",
    "/api/previsoes-orcamentarias",
    "/api/despesas",
    "/api/outras-rendas",
    "/api/aplicacoes-financeiras",
    "/api/transacoes",
    "/api/saldo-inicial",
    "/api/fluxo-caixa",
    "/api/financeiro",
    "/api/conciliacao",
)

FINANCE_REPORT_PREFIXES = (
    "/api/relatorios/pagamentos",
    "/api/relatorios/auditoria",
    "/api/relatorios/caixa",
    "/api/relatorios/balancete",
    "/api/relatorios/livro-diario",
    "/api/relatorios/conciliacao",
    "/api/relatorios/aplicacoes-financeiras",
    "/api/relatorios/consolidado-financeiro",
    "/api/relatorios/previsao-orcamentaria",
    "/api/relatorios/dabb-remessa-bimestral",
    "/api/relatorios/orcamento-anual",
    "/api/relatorios/festas",
)



def _is_finance_path(path: str) -> bool:
    if any(path.startswith(prefix) for prefix in FINANCE_API_PREFIXES):
        return True
    if any(path.startswith(prefix) for prefix in FINANCE_REPORT_PREFIXES):
        return True
    return False


def _validate_password_strength(password: str):
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="A senha deve ter no mínimo 8 caracteres")
    if not re.search(r"[A-Z]", password):
        raise HTTPException(status_code=400, detail="A senha deve conter pelo menos 1 letra maiúscula")
    if not re.search(r"[a-z]", password):
        raise HTTPException(status_code=400, detail="A senha deve conter pelo menos 1 letra minúscula")
    if not re.search(r"\d", password):
        raise HTTPException(status_code=400, detail="A senha deve conter pelo menos 1 número")
    if not re.search(r"[^A-Za-z0-9]", password):
        raise HTTPException(status_code=400, detail="A senha deve conter pelo menos 1 caractere especial")


@app.middleware("http")
async def role_access_middleware(request: Request, call_next):
    path = request.url.path or ""

    if path.startswith("/api/auth") or path == "/api/health":
        return await call_next(request)

    users_path = path.startswith("/api/users")
    users_self_path = path == "/api/users/me"
    users_list_path = path == "/api/users"
    finance_path = _is_finance_path(path)
    if not users_path and not finance_path:
        return await call_next(request)

    auth_header = request.headers.get("authorization") or ""
    if not auth_header.lower().startswith("bearer "):
        return await call_next(request)

    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return await call_next(request)

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
    except JWTError:
        return await call_next(request)

    if not user_id:
        return await call_next(request)

    db = SessionLocal()
    try:
        user = db.query(models.User).filter(models.User.id == user_id).first()
        role = (user.role or "").lower() if user else ""

        if users_path and not users_self_path and not users_list_path and role != "administrador":
            return JSONResponse(status_code=403, content={"detail": "Acesso restrito a administradores"})

        if finance_path and role == "assistente":
            return JSONResponse(status_code=403, content={"detail": "Perfil assistente sem acesso ao módulo financeiro"})
    finally:
        db.close()

    return await call_next(request)

# ─── Seed initial admin user ───────────────────────────────────────────────────
def seed_admin():
    from database import SessionLocal
    db = SessionLocal()
    try:
        admin = db.query(models.User).filter(models.User.email == "admin@associacao.com").first()

        if not admin:
            outro_admin_ativo = db.query(models.User).filter(
                models.User.role == "administrador",
                models.User.ativo == True,
            ).first()
            if outro_admin_ativo:
                # Já existe um admin de verdade (ex.: a conta padrão foi
                # intencionalmente removida) - não recria a conta fantasma.
                return

        configured_password = os.getenv("ADMIN_INITIAL_PASSWORD")
        if not admin:
            initial_password = configured_password or secrets.token_urlsafe(12)
            admin = models.User(
                id=str(uuid.uuid4()),
                email="admin@associacao.com",
                nome_completo="Administrador",
                role="administrador",
                password=get_password_hash(initial_password),
                ativo=True,
                created_at=datetime.utcnow()
            )
            db.add(admin)
            db.commit()
            if not configured_password:
                print(
                    f"[seed_admin] Usuário admin@associacao.com criado com senha "
                    f"gerada automaticamente: {initial_password} — troque-a no "
                    f"primeiro login. Defina ADMIN_INITIAL_PASSWORD para controlar "
                    f"essa senha explicitamente."
                )
        elif verify_password("admin123", admin.password):
            new_password = configured_password or secrets.token_urlsafe(12)
            admin.password = get_password_hash(new_password)
            db.commit()
            print(
                f"[seed_admin] ALERTA DE SEGURANÇA: a conta admin@associacao.com "
                f"ainda usava a senha padrão 'admin123' e foi rotacionada "
                f"automaticamente. Nova senha: {new_password} — troque-a e "
                f"guarde-a em local seguro."
            )
    finally:
        db.close()

seed_admin()


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "unacob-backend"}


def _assert_admin(current_user: models.User):
    if (current_user.role or "").lower() != "administrador":
        raise HTTPException(status_code=403, detail="Acesso restrito a administradores")


def _sqlite_db_path_or_400() -> Path:
    db_url = str(engine.url)
    if not db_url.startswith("sqlite:///"):
        raise HTTPException(status_code=400, detail="Backup/restauração disponível apenas para SQLite")

    db_file = engine.url.database
    if not db_file:
        raise HTTPException(status_code=400, detail="Arquivo do banco SQLite não identificado")

    db_path = Path(db_file)
    if not db_path.is_absolute():
        db_path = (Path(__file__).resolve().parent / db_path).resolve()
    return db_path


def _sqlite_backup_dir_or_400() -> Path:
    db_path = _sqlite_db_path_or_400()
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def _cleanup_old_backups(backup_dir: Path, keep_count: int = BACKUP_RETENTION_COUNT) -> None:
    if keep_count <= 0:
        return

    backup_files = sorted(
        backup_dir.glob("*.db"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )

    for old_file in backup_files[keep_count:]:
        try:
            old_file.unlink(missing_ok=True)
        except Exception:
            pass


def _backup_now() -> datetime:
    return datetime.now(BACKUP_TZINFO)


def _create_sqlite_backup_file(source_db_path: Path, prefix: str = "unacob_backup") -> Path:
    backup_dir = _sqlite_backup_dir_or_400()
    ts = _backup_now().strftime("%Y%m%d_%H%M%S")
    backup_file = backup_dir / f"{prefix}_{ts}.db"

    with sqlite3.connect(str(source_db_path)) as source_conn:
        with sqlite3.connect(str(backup_file)) as dest_conn:
            source_conn.backup(dest_conn)

    _cleanup_old_backups(backup_dir)
    return backup_file


def _ensure_daily_startup_backup() -> Optional[Path]:
    if not AUTO_BACKUP_ON_STARTUP:
        return None

    db_path = _sqlite_db_path_or_400()
    if not db_path.exists():
        return None

    backup_dir = _sqlite_backup_dir_or_400()
    today_stamp = _backup_now().strftime("%Y%m%d")
    existing_daily_backup = next(
        (item for item in backup_dir.glob(f"startup_backup_{today_stamp}_*.db")),
        None,
    )

    if existing_daily_backup:
        _cleanup_old_backups(backup_dir)
        return existing_daily_backup

    return _create_sqlite_backup_file(db_path, prefix="startup_backup")


def _resolve_backup_file_or_404(filename: str) -> Path:
    backup_dir = _sqlite_backup_dir_or_400()
    safe_name = Path(filename or "").name
    if not safe_name or safe_name != filename or not safe_name.lower().endswith(".db"):
        raise HTTPException(status_code=400, detail="Nome de arquivo de backup inválido")

    backup_file = (backup_dir / safe_name).resolve()
    if backup_file.parent != backup_dir.resolve() or not backup_file.exists():
        raise HTTPException(status_code=404, detail="Arquivo de backup não encontrado")

    return backup_file


def _get_backup_type(filename: str) -> str:
    name = (filename or "").lower()
    if name.startswith("startup_backup_"):
      return "startup"
    if name.startswith("scheduled_backup_"):
      return "agendado"
    if name.startswith("before_restore_"):
      return "pre_restauracao"
    if name.startswith("unacob_backup_"):
      return "manual"
    return "outro"


_backup_scheduler_stop_event = threading.Event()
_backup_scheduler_thread = None


def _ensure_scheduled_backup() -> Optional[Path]:
    if not SCHEDULED_BACKUP_ENABLED:
        return None

    db_path = _sqlite_db_path_or_400()
    if not db_path.exists():
        return None

    backup_dir = _sqlite_backup_dir_or_400()
    now = _backup_now()
    today_stamp = now.strftime("%Y%m%d")
    existing_scheduled_backup = next(
        (item for item in backup_dir.glob(f"scheduled_backup_{today_stamp}_*.db")),
        None,
    )

    if existing_scheduled_backup:
        _cleanup_old_backups(backup_dir)
        return existing_scheduled_backup

    if now.hour < SCHEDULED_BACKUP_HOUR:
        return None

    return _create_sqlite_backup_file(db_path, prefix="scheduled_backup")


def _backup_scheduler_loop() -> None:
    while not _backup_scheduler_stop_event.is_set():
        try:
            _ensure_scheduled_backup()
        except Exception:
            pass
        _backup_scheduler_stop_event.wait(SCHEDULED_BACKUP_INTERVAL_SECONDS)


def _start_backup_scheduler() -> None:
    global _backup_scheduler_thread

    if not SCHEDULED_BACKUP_ENABLED:
        return

    if _backup_scheduler_thread and _backup_scheduler_thread.is_alive():
        return

    _backup_scheduler_stop_event.clear()
    _backup_scheduler_thread = threading.Thread(
        target=_backup_scheduler_loop,
        name="backup-scheduler",
        daemon=True,
    )
    _backup_scheduler_thread.start()


@app.get("/api/admin/system/schema")
def schema_diagnostic(current_user=Depends(get_current_user)):
    _assert_admin(current_user)

    inspector = inspect(engine)
    required_columns = {
        "aplicacoes_financeiras": [
            "id",
            "user_id",
            "mes_referencia",
            "data_aplicacao",
            "instituicao",
            "produto",
            "origem_registro",
            "conta_origem",
            "arquivo_origem",
            "saldo_anterior",
            "aplicacoes",
            "rendimento_bruto",
            "imposto_renda",
            "iof",
            "impostos",
            "rendimento_liquido",
            "resgate",
            "saldo_atual",
            "observacoes",
            "created_at",
            "updated_at",
        ]
    }

    tables = {}
    has_any_issue = False

    for table_name, expected in required_columns.items():
        try:
            columns = [c.get("name") for c in inspector.get_columns(table_name)]
            missing = [c for c in expected if c not in columns]
            tables[table_name] = {
                "exists": True,
                "missing_columns": missing,
                "column_count": len(columns),
            }
            if missing:
                has_any_issue = True
        except Exception as exc:
            has_any_issue = True
            tables[table_name] = {
                "exists": False,
                "missing_columns": expected,
                "error": str(exc),
            }

    db_backend = engine.url.get_backend_name()
    response = {
        "status": "error" if has_any_issue else "ok",
        "database": {
            "backend": db_backend,
            "database": engine.url.database if db_backend == "sqlite" else None,
        },
        "tables": tables,
    }
    return response


@app.get("/api/admin/system/backup")
def backup_database(current_user=Depends(get_current_user)):
    _assert_admin(current_user)

    db_path = _sqlite_db_path_or_400()
    if not db_path.exists():
        raise HTTPException(status_code=404, detail="Banco de dados não encontrado")

    backup_file = _create_sqlite_backup_file(db_path)

    return FileResponse(
        path=str(backup_file),
        media_type="application/octet-stream",
        filename=backup_file.name,
    )


@app.get("/api/admin/system/backups")
def list_backups(current_user=Depends(get_current_user)):
    _assert_admin(current_user)

    backup_dir = _sqlite_backup_dir_or_400()
    backups = []
    for backup_file in sorted(backup_dir.glob("*.db"), key=lambda item: item.stat().st_mtime, reverse=True):
        stat = backup_file.stat()
        backups.append({
            "filename": backup_file.name,
            "type": _get_backup_type(backup_file.name),
            "size_bytes": stat.st_size,
            "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
        })

    return {
        "items": backups,
        "total": len(backups),
        "max_count": BACKUP_RETENTION_COUNT,
        "directory": str(backup_dir),
    }


@app.get("/api/admin/system/sqlite-status")
def get_sqlite_status(current_user=Depends(get_current_user)):
    _assert_admin(current_user)

    db_backend = engine.url.get_backend_name()
    if db_backend != "sqlite":
        return {
            "backend": db_backend,
            "is_sqlite": False,
        }

    db_path = _sqlite_db_path_or_400()
    info = {
        "backend": db_backend,
        "is_sqlite": True,
        "database_path": str(db_path),
        "database_exists": db_path.exists(),
        "database_size_bytes": db_path.stat().st_size if db_path.exists() else 0,
    }

    with engine.connect() as conn:
        info["journal_mode"] = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
        info["synchronous"] = conn.exec_driver_sql("PRAGMA synchronous").scalar()
        info["foreign_keys"] = bool(conn.exec_driver_sql("PRAGMA foreign_keys").scalar())
        info["busy_timeout"] = int(conn.exec_driver_sql("PRAGMA busy_timeout").scalar() or 0)
        info["page_size"] = int(conn.exec_driver_sql("PRAGMA page_size").scalar() or 0)
        info["page_count"] = int(conn.exec_driver_sql("PRAGMA page_count").scalar() or 0)
        info["freelist_count"] = int(conn.exec_driver_sql("PRAGMA freelist_count").scalar() or 0)
        integrity = conn.exec_driver_sql("PRAGMA integrity_check").scalar()
        info["integrity_check"] = str(integrity or "")

    return info


@app.get("/api/admin/system/backups/{filename}")
def download_saved_backup(filename: str, current_user=Depends(get_current_user)):
    _assert_admin(current_user)
    backup_file = _resolve_backup_file_or_404(filename)
    return FileResponse(
        path=str(backup_file),
        media_type="application/octet-stream",
        filename=backup_file.name,
    )


@app.post("/api/admin/system/backups/{filename}/restore")
def restore_saved_backup(
    filename: str,
    confirmar_senha: str = Body(..., embed=True),
    current_user=Depends(get_current_user),
):
    _assert_admin(current_user)
    if not verify_password(confirmar_senha, current_user.password):
        raise HTTPException(status_code=400, detail="Senha atual inválida — restauração cancelada")

    db_path = _sqlite_db_path_or_400()
    if not db_path.exists():
        raise HTTPException(status_code=404, detail="Banco de dados atual não encontrado")

    backup_file = _resolve_backup_file_or_404(filename)

    try:
        with sqlite3.connect(str(backup_file)) as conn_test:
            integrity = conn_test.execute("PRAGMA integrity_check;").fetchone()
            if not integrity or str(integrity[0]).lower() != "ok":
                raise HTTPException(status_code=400, detail="Arquivo de backup inválido (integridade SQLite falhou)")

        backup_before_restore = _create_sqlite_backup_file(db_path, prefix="before_restore")

        try:
            engine.dispose()
            shutil.copy2(str(backup_file), str(db_path))

            with sqlite3.connect(str(db_path)) as conn_new:
                conn_new.execute("SELECT name FROM sqlite_master LIMIT 1;")

            _ensure_financeiro_columns_and_seed_contas()
        except Exception as restore_error:
            shutil.copy2(str(backup_before_restore), str(db_path))
            engine.dispose()
            raise HTTPException(status_code=500, detail=f"Falha ao restaurar backup: {str(restore_error)}")

        return {
            "ok": True,
            "detail": "Backup restaurado com sucesso",
            "backup_restaurado": backup_file.name,
            "backup_anterior": backup_before_restore.name,
        }
    finally:
        engine.dispose()


@app.delete("/api/admin/system/backups/{filename}")
def delete_saved_backup(filename: str, current_user=Depends(get_current_user)):
    _assert_admin(current_user)
    backup_file = _resolve_backup_file_or_404(filename)
    backup_file.unlink(missing_ok=True)
    return {"ok": True, "detail": "Backup removido com sucesso"}


REQUIRED_RESTORE_TABLES = ("users", "membros", "pagamentos", "conciliacoes", "plano_contas")


@app.post("/api/admin/system/restore")
async def restore_database(
    file: UploadFile = File(...),
    confirmar_senha: str = Form(...),
    current_user=Depends(get_current_user)
):
    _assert_admin(current_user)
    if not verify_password(confirmar_senha, current_user.password):
        raise HTTPException(status_code=400, detail="Senha atual inválida — restauração cancelada")

    db_path = _sqlite_db_path_or_400()
    if not db_path.exists():
        raise HTTPException(status_code=404, detail="Banco de dados atual não encontrado")

    nome_arquivo = (file.filename or "").lower()
    if not nome_arquivo.endswith(".db"):
        raise HTTPException(status_code=400, detail="Envie um arquivo .db válido")

    temp_upload = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as tmp:
            temp_upload = Path(tmp.name)
            content = await file.read()
            tmp.write(content)

        with sqlite3.connect(str(temp_upload)) as conn_test:
            integrity = conn_test.execute("PRAGMA integrity_check;").fetchone()
            if not integrity or str(integrity[0]).lower() != "ok":
                raise HTTPException(status_code=400, detail="Arquivo de backup inválido (integridade SQLite falhou)")

            tabelas = {
                row[0]
                for row in conn_test.execute(
                    "SELECT name FROM sqlite_master WHERE type='table';"
                ).fetchall()
            }
            faltantes = [t for t in REQUIRED_RESTORE_TABLES if t not in tabelas]
            if faltantes:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Arquivo não parece ser um backup válido deste sistema "
                        f"(tabelas ausentes: {', '.join(faltantes)})"
                    ),
                )

        backup_before_restore = _create_sqlite_backup_file(db_path, prefix="before_restore")

        try:
            engine.dispose()
            shutil.copy2(str(temp_upload), str(db_path))

            with sqlite3.connect(str(db_path)) as conn_new:
                conn_new.execute("SELECT name FROM sqlite_master LIMIT 1;")

            _ensure_financeiro_columns_and_seed_contas()
        except Exception as restore_error:
            shutil.copy2(str(backup_before_restore), str(db_path))
            engine.dispose()
            raise HTTPException(status_code=500, detail=f"Falha ao restaurar backup: {str(restore_error)}")

        return {
            "ok": True,
            "detail": "Backup restaurado com sucesso",
            "backup_anterior": backup_before_restore.name,
        }
    finally:
        try:
            if temp_upload and temp_upload.exists():
                temp_upload.unlink(missing_ok=True)
        except Exception:
            pass
        await file.close()

# ════════════════════════════════════════════════════════════════════════════════
# AUTH
# ════════════════════════════════════════════════════════════════════════════════
@app.post("/api/auth/login", response_model=schemas.TokenResponse)
def login(req: schemas.LoginRequest, db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.email == req.email).first()
    if not user or not verify_password(req.password, user.password):
        raise HTTPException(status_code=401, detail="Email ou senha incorretos")
    token = create_access_token({"sub": user.id})
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "nome_completo": user.nome_completo, "role": user.role}
    }

@app.get("/api/auth/me")
def me(current_user: models.User = Depends(get_current_user)):
    return {"id": current_user.id, "email": current_user.email,
            "nome_completo": current_user.nome_completo, "role": current_user.role}


@app.get("/api/users/me", response_model=schemas.UserResponse)
def get_own_user(current_user=Depends(get_current_user)):
    return current_user


@app.put("/api/users/me", response_model=schemas.UserResponse)
def update_own_user(req: schemas.UserSelfUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    payload = req.dict(exclude_none=True)
    if not payload:
        raise HTTPException(status_code=400, detail="Nenhum campo informado para atualização")

    if "nome_completo" in payload:
        nome = (payload.get("nome_completo") or "").strip()
        if not nome:
            raise HTTPException(status_code=400, detail="Nome completo é obrigatório")
        current_user.nome_completo = nome

    if "password" in payload:
        password = payload.get("password") or ""
        current_password = payload.get("current_password") or ""
        if not current_password:
            raise HTTPException(status_code=400, detail="Informe a senha atual para alterar a senha")
        if not verify_password(current_password, current_user.password):
            raise HTTPException(status_code=400, detail="Senha atual inválida")
        _validate_password_strength(password)
        if verify_password(password, current_user.password):
            raise HTTPException(status_code=400, detail="A nova senha deve ser diferente da senha atual")
        current_user.password = get_password_hash(password)

    db.commit()
    db.refresh(current_user)
    return current_user


# ════════════════════════════════════════════════════════════════════════════════
# USERS
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/users", response_model=List[schemas.UserResponse])
def list_users(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.role == "administrador":
        return db.query(models.User).all()
    return [current_user]

@app.post("/api/users", response_model=schemas.UserResponse)
def create_user(req: schemas.UserCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.role != "administrador":
        raise HTTPException(status_code=403, detail="Apenas administradores podem criar usuários")
    existing = db.query(models.User).filter(models.User.email == req.email).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email já cadastrado")
    _validate_password_strength(req.password)
    user = models.User(
        id=str(uuid.uuid4()),
        email=req.email,
        nome_completo=req.nome_completo,
        role=req.role,
        password=get_password_hash(req.password),
        ativo=True,
        created_at=datetime.utcnow()
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user

@app.put("/api/users/{user_id}", response_model=schemas.UserResponse)
def update_user(user_id: str, req: schemas.UserUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.role != "administrador":
        raise HTTPException(status_code=403, detail="Acesso restrito a administradores")
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    for k, v in req.dict(exclude_none=True).items():
        if k == "password":
            _validate_password_strength(v)
            setattr(user, k, get_password_hash(v))
        else:
            setattr(user, k, v)
    db.commit()
    db.refresh(user)
    return user

@app.delete("/api/users/{user_id}")
def delete_user(user_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.role != "administrador":
        raise HTTPException(status_code=403, detail="Acesso restrito a administradores")
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Você não pode remover seu próprio usuário")
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    db.delete(user)
    db.commit()
    return {"ok": True}


# ════════════════════════════════════════════════════════════════════════════════
# MEMBROS
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/membros", response_model=List[schemas.MembroResponse])
def list_membros(
    skip: int = 0, limit: int = 500,
    search: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.Membro)
    if not status:
        q = q.filter(or_(models.Membro.status.is_(None), models.Membro.status != "removido"))
    if search:
        q = q.filter(or_(
            models.Membro.nome_completo.ilike(f"%{search}%"),
            models.Membro.cpf.ilike(f"%{search}%"),
            models.Membro.matricula.ilike(f"%{search}%"),
            models.Membro.email.ilike(f"%{search}%"),
        ))
    if status:
        q = q.filter(models.Membro.status == status)
    membros = _ordenar_membros_por_nome(q.all())
    return membros[skip:skip + limit]

@app.post("/api/membros", response_model=schemas.MembroResponse)
def create_membro(req: schemas.MembroCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    payload = _normalizar_payload_membro(req.dict())
    membro = models.Membro(id=str(uuid.uuid4()), **payload, created_at=datetime.utcnow(), updated_at=datetime.utcnow())
    db.add(membro)
    db.commit()
    db.refresh(membro)
    return membro

@app.get("/api/membros/{membro_id}", response_model=schemas.MembroResponse)
def get_membro(membro_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    m = db.query(models.Membro).filter(models.Membro.id == membro_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Membro não encontrado")
    return m

@app.put("/api/membros/{membro_id}", response_model=schemas.MembroResponse)
def update_membro(membro_id: str, req: schemas.MembroUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    m = db.query(models.Membro).filter(models.Membro.id == membro_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Membro não encontrado")
    for k, v in _normalizar_payload_membro(req.dict(exclude_none=True)).items():
        setattr(m, k, v)
    m.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(m)
    return m

@app.delete("/api/membros/{membro_id}")
def delete_membro(membro_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    m = db.query(models.Membro).filter(models.Membro.id == membro_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Membro não encontrado")

    possui_historico = any([
        db.query(models.Pagamento.id).filter(models.Pagamento.membro_id == membro_id).first(),
        db.query(models.ParticipacaoFesta.id).filter(models.ParticipacaoFesta.membro_id == membro_id).first(),
        db.query(models.Aniversariante.id).filter(models.Aniversariante.membro_id == membro_id).first(),
        db.query(models.DabbRemessaItem.id).filter(models.DabbRemessaItem.membro_id == membro_id).first(),
    ])

    if possui_historico:
        _arquivar_membro_removido(m)
        db.commit()
        return {"ok": True, "archived": True}

    try:
        db.delete(m)
        db.commit()
        return {"ok": True, "archived": False}
    except IntegrityError:
        db.rollback()
        m = db.query(models.Membro).filter(models.Membro.id == membro_id).first()
        if not m:
            return {"ok": True, "archived": False}
        _arquivar_membro_removido(m)
        db.commit()
        return {"ok": True, "archived": True}


@app.get("/api/configuracoes/dabb")
def obter_configuracoes_dabb(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    agendados = _reajustes_agendados(db)
    com_valor_proprio = db.query(models.Membro).filter(
        models.Membro.status == "ativo", models.Membro.dabb_valor_mensalidade > 0
    ).order_by(models.Membro.nome_completo).all()
    return {
        "valor_mensal_padrao": _get_dabb_valor_mensal_padrao(db),
        "taxa_bancaria_bimestral": _get_dabb_taxa_bimestral(db),
        "reajuste_agendado": {
            "valor": float(agendados[-1].valor_mensal_novo),
            "vigencia": _vigencia_reajuste(agendados[-1]),
        } if agendados else None,
        # O valor próprio não acompanha o reajuste geral.
        "associados_valor_proprio": [
            {"nome": x.nome_completo, "valor": float(x.dabb_valor_mensalidade)} for x in com_valor_proprio
        ],
    }


@app.get("/api/configuracoes/dabb/historico")
def obter_historico_configuracoes_dabb(
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    itens = db.query(models.HistoricoConfiguracaoDabb).order_by(
        models.HistoricoConfiguracaoDabb.created_at.desc()
    ).limit(max(1, min(limit, 200))).all()

    return [
        {
            "id": item.id,
            "user_id": item.user_id,
            "tipo_evento": item.tipo_evento,
            "valor_mensal_anterior": float(item.valor_mensal_anterior) if item.valor_mensal_anterior is not None else None,
            "valor_mensal_novo": float(item.valor_mensal_novo) if item.valor_mensal_novo is not None else None,
            "vigencia": item.vigencia or (item.created_at.strftime("%Y-%m") if item.created_at else None),
            "taxa_anterior": float(item.taxa_anterior) if item.taxa_anterior is not None else None,
            "taxa_nova": float(item.taxa_nova) if item.taxa_nova is not None else None,
            "aplicar_reajuste_todos": bool(item.aplicar_reajuste_todos),
            "somente_habilitados_dabb": bool(item.somente_habilitados_dabb),
            "quantidade_membros_afetados": int(item.quantidade_membros_afetados or 0),
            "observacoes": item.observacoes,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in itens
    ]


@app.delete("/api/configuracoes/dabb/historico")
def limpar_historico_configuracoes_dabb(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Limpa só o que não define valor: apagar um reajuste faria os meses antigos
    passarem a valer a mensalidade nova."""
    manter = {r.id for r in _reajustes_mensalidade(db)}
    removidos = 0
    for item in db.query(models.HistoricoConfiguracaoDabb).all():
        if item.id not in manter:
            db.delete(item)
            removidos += 1
    db.commit()
    return {"ok": True, "removidos": removidos, "mantidos": len(manter)}


def _cancelar_reajustes_agendados(db: Session) -> int:
    agendados = _reajustes_agendados(db)
    for reajuste in agendados:
        reajuste.tipo_evento = REAJUSTE_CANCELADO
    db.flush()
    return len(agendados)


@app.delete("/api/configuracoes/dabb/reajuste-agendado")
def cancelar_reajuste_agendado(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _cancelar_reajustes_agendados(db):
        raise HTTPException(status_code=404, detail="Não há reajuste agendado")
    db.commit()
    return {"ok": True, "valor_mensal_padrao": _get_dabb_valor_mensal_padrao(db)}


@app.put("/api/configuracoes/dabb")
def atualizar_configuracoes_dabb(payload: dict = Body(...), db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Altera taxa bancária e mensalidade. O novo valor da mensalidade só vale a
    partir de `vigencia` (AAAA-MM); os meses anteriores ficam com o valor antigo."""
    valor_mensal_padrao = payload.get("valor_mensal_padrao")
    taxa_bancaria_bimestral = payload.get("taxa_bancaria_bimestral")
    valor_anterior = _get_dabb_valor_mensal_padrao(db)
    taxa_anterior = _get_dabb_taxa_bimestral(db)
    valor_novo = valor_anterior
    vigencia = None

    if valor_mensal_padrao is not None:
        valor_novo = round(float(valor_mensal_padrao), 2)
        if valor_novo <= 0:
            raise HTTPException(status_code=400, detail="valor_mensal_padrao deve ser maior que zero")
        if valor_novo != valor_anterior:
            vigencia = str(payload.get("vigencia") or "").strip()
            if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", vigencia):
                raise HTTPException(status_code=400, detail="Informe a partir de qual mês vale a nova mensalidade.")
            if vigencia < MES_INICIO_VALOR_CONFIGURAVEL:
                raise HTTPException(status_code=400, detail="A nova mensalidade não pode começar antes de janeiro de 2026.")

    if taxa_bancaria_bimestral is not None:
        taxa_bancaria_bimestral = round(float(taxa_bancaria_bimestral), 2)
        if taxa_bancaria_bimestral < 0:
            raise HTTPException(status_code=400, detail="taxa_bancaria_bimestral não pode ser negativa")
        _set_config(db, "dabb_taxa_bimestral", f"{taxa_bancaria_bimestral:.2f}")

    if vigencia:
        # Um agendamento novo substitui o que ainda não começou.
        _cancelar_reajustes_agendados(db)

    taxa_nova = _get_dabb_taxa_bimestral(db)
    if vigencia or taxa_nova != taxa_anterior:
        _registrar_historico_configuracao_dabb(
            db=db,
            current_user=current_user,
            tipo_evento="reajuste_dabb" if vigencia else "configuracao_dabb",
            valor_mensal_anterior=valor_anterior,
            valor_mensal_novo=valor_novo,
            taxa_anterior=taxa_anterior,
            taxa_nova=taxa_nova,
            vigencia=vigencia,
            observacoes="Atualização de configuração DABB",
        )

    db.commit()
    return {
        "ok": True,
        "valor_mensal_padrao": _get_dabb_valor_mensal_padrao(db),
        "taxa_bancaria_bimestral": taxa_nova,
        "vigencia": vigencia,
    }


# ════════════════════════════════════════════════════════════════════════════════
# PAGAMENTOS
# ════════════════════════════════════════════════════════════════════════════════
def _pagamentos_por_membro_no_mes(db: Session, mes_referencia: str):
    pagamentos = db.query(models.Pagamento).filter(
        models.Pagamento.mes_referencia == mes_referencia
    ).all()

    ultimo_por_membro = {}
    for pagamento in pagamentos:
        if not pagamento.membro_id:
            continue

        atual = ultimo_por_membro.get(pagamento.membro_id)
        if not atual:
            ultimo_por_membro[pagamento.membro_id] = pagamento
            continue

        dt_pagamento = pagamento.updated_at or pagamento.created_at or datetime.min
        dt_atual = atual.updated_at or atual.created_at or datetime.min
        if dt_pagamento >= dt_atual:
            ultimo_por_membro[pagamento.membro_id] = pagamento

    return ultimo_por_membro


def _pagamentos_pagos_membros_ativos_no_mes(db: Session, mes_referencia: str):
    membros_ativos_ids = {
        mid for (mid,) in db.query(models.Membro.id).filter(models.Membro.status == 'ativo').all()
    }
    pagamentos_mes = _pagamentos_por_membro_no_mes(db, mes_referencia)
    return [
        pagamento
        for membro_id, pagamento in pagamentos_mes.items()
        if membro_id in membros_ativos_ids and pagamento.status_pagamento == 'pago'
    ]


def _pagamentos_pagos_no_mes(db: Session, mes_referencia: str):
    """Mensalidades pagas no mês, de QUALQUER associado (inclusive removidos
    depois). Usada pelos relatórios financeiros (balancete, livro diário,
    previsão orçamentária, fluxo de caixa, consolidado) para que o "Total
    Entradas" de um mês passado não mude quando um associado é removido —
    o dinheiro entrou no caixa naquele mês independente do que aconteceu
    depois com o cadastro do associado. Mantém coerência com
    `_saldo_anterior_mes`, que já soma o histórico dessa mesma forma.
    Para telas operacionais (quem precisa pagar agora), use
    `_pagamentos_pagos_membros_ativos_no_mes`."""
    pagamentos_mes = _pagamentos_por_membro_no_mes(db, mes_referencia)
    return [
        pagamento
        for pagamento in pagamentos_mes.values()
        if pagamento.status_pagamento == 'pago'
    ]


def _pagamentos_recebidos_no_mes(db: Session, mes_referencia: str):
    """Mensalidades cujo DINHEIRO entrou no mês (regime de CAIXA): filtra por
    `data_pagamento` dentro do mês, não por `mes_referencia` (competência).

    Um débito bancário bimestral/multimês entra na conta como um único valor num
    único dia, mas é registrado como vários `pagamentos` (um por competência) só
    para marcar quais meses ficaram quitados. Para os relatórios de caixa
    (fluxo de caixa, balancete, livro diário, caixa, consolidado, saldo
    acumulado) o valor tem que aparecer inteiro no mês em que caiu — este helper
    soma todas essas parcelas no mês do recebimento.

    Quando `data_pagamento` é nulo (lançamento manual antigo), cai para
    `mes_referencia`. Cada registro é um depósito e conta: o mesmo mês pode ter
    mais de um lançamento (complemento), e o saldo acumulado
    (`_total_pagamentos_recebidos_antes_do_mes`) também soma todos.
    Para telas operacionais (quem precisa pagar agora) continue usando
    `_pagamentos_pagos_membros_ativos_no_mes` / `_pagamentos_pagos_no_mes`."""
    ano, mes = _parse_mes_referencia_or_400(mes_referencia)
    primeiro_dia = _primeiro_dia_mes(ano, mes)
    ultimo_dia = _ultimo_dia_mes(ano, mes)

    # Regime de caixa: a data que vale e a do credito no banco; se nao informada,
    # cai para a data em que o associado pagou; e so entao para a competencia.
    data_caixa = sql_func.coalesce(
        models.Pagamento.data_credito_banco, models.Pagamento.data_pagamento
    )
    rows = db.query(models.Pagamento).filter(
        models.Pagamento.status_pagamento == "pago",
        or_(
            data_caixa.between(primeiro_dia, ultimo_dia),
            (models.Pagamento.data_credito_banco.is_(None))
            & (models.Pagamento.data_pagamento.is_(None))
            & (models.Pagamento.mes_referencia == mes_referencia),
        ),
    ).all()
    return rows


def _total_pagamentos_recebidos_antes_do_mes(db: Session, mes_referencia: str) -> float:
    """Soma (regime de caixa) de todas as mensalidades pagas cujo dinheiro entrou
    ANTES do primeiro dia de `mes_referencia`. Espelha `_pagamentos_recebidos_no_mes`
    para o cálculo de saldo acumulado."""
    ano, mes = _parse_mes_referencia_or_400(mes_referencia)
    primeiro_dia = _primeiro_dia_mes(ano, mes)
    data_caixa = sql_func.coalesce(
        models.Pagamento.data_credito_banco, models.Pagamento.data_pagamento
    )
    total = db.query(sql_func.coalesce(sql_func.sum(models.Pagamento.valor_pago), 0)).filter(
        models.Pagamento.status_pagamento == "pago",
        or_(
            data_caixa < primeiro_dia,
            (models.Pagamento.data_credito_banco.is_(None))
            & (models.Pagamento.data_pagamento.is_(None))
            & (models.Pagamento.mes_referencia.isnot(None))
            & (models.Pagamento.mes_referencia < mes_referencia),
        ),
    ).scalar()
    return float(total or 0)


def _parse_mes_referencia_or_400(mes_referencia: str) -> tuple[int, int]:
    if not mes_referencia or not re.match(r"^\d{4}-\d{2}$", mes_referencia):
        raise HTTPException(status_code=400, detail="mes_referencia deve estar no formato YYYY-MM")

    ano, mes = mes_referencia.split("-")
    ano_int = int(ano)
    mes_int = int(mes)
    if mes_int < 1 or mes_int > 12:
        raise HTTPException(status_code=400, detail="Mês de referência inválido")
    return ano_int, mes_int


def _primeiro_dia_mes(ano: int, mes: int) -> date:
    return date(ano, mes, 1)


def _ultimo_dia_mes(ano: int, mes: int) -> date:
    return date(ano, mes, calendar.monthrange(ano, mes)[1])


def _parse_data_query_or_400(valor: Optional[str], campo: str = "data_debito") -> Optional[date]:
    texto = (valor or "").strip()
    if not texto:
        return None

    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texto, fmt).date()
        except ValueError:
            continue

    raise HTTPException(status_code=400, detail=f"{campo} deve estar no formato YYYY-MM-DD ou DD/MM/YYYY")


def _meses_entre(inicio: str, fim: str) -> list[str]:
    ano_inicio, mes_inicio = _parse_mes_referencia_or_400(inicio)
    ano_fim, mes_fim = _parse_mes_referencia_or_400(fim)

    cursor = _primeiro_dia_mes(ano_inicio, mes_inicio)
    limite = _primeiro_dia_mes(ano_fim, mes_fim)
    meses = []
    while cursor <= limite:
        meses.append(cursor.strftime("%Y-%m"))
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return meses


def _competencias_a_partir_do_mes(mes_referencia: str, quantidade: int) -> list[str]:
    ano, mes = _parse_mes_referencia_or_400(mes_referencia)
    cursor = _primeiro_dia_mes(ano, mes)
    competencias = []
    for _ in range(max(0, quantidade)):
        competencias.append(cursor.strftime("%Y-%m"))
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return competencias


def _competencias_para_cobrir(
    db: Session,
    membro: models.Membro,
    mes_referencia: str,
    quantidade: int,
    incluir_mes_pago: bool = True,
) -> list[str]:
    """Escolhe quais competências um pagamento de N meses deve cobrir.

    Prioriza meses já em aberto (atrasados) até o mês do extrato, do mais
    antigo para o mais novo - assim um associado que paga vários meses de
    vez em quando primeiro acerta o que já estava pendente. Só avança para
    meses futuros (adiantamento) se ainda faltar quantidade depois de
    cobrir todo o atraso. Meses futuros já pagos são pulados. O próprio
    `mes_referencia` entra mesmo se já pago, a menos que `incluir_mes_pago=False`.
    """
    pagas = {
        mes for (mes,) in db.query(models.Pagamento.mes_referencia).filter(
            models.Pagamento.membro_id == membro.id,
            models.Pagamento.status_pagamento == "pago",
        ).all()
    }
    abertas = _competencias_em_aberto_ate_mes(db, membro, mes_referencia)
    if mes_referencia not in abertas and (incluir_mes_pago or mes_referencia not in pagas):
        abertas = sorted(set(abertas) | {mes_referencia})

    if len(abertas) >= quantidade:
        return abertas[:quantidade]

    faltam = quantidade - len(abertas)
    ultimo_mes = abertas[-1] if abertas else mes_referencia
    # No pior caso todos os meses pagos são futuros: a folga garante `faltam` livres.
    candidatas = _competencias_a_partir_do_mes(max(ultimo_mes, mes_referencia), faltam + len(pagas) + 1)[1:]
    seguintes = [mes for mes in candidatas if mes not in pagas][:faltam]
    return abertas + seguintes


def _normalizar_inicio_bimestre(mes_referencia: str) -> tuple[str, str]:
    ano, mes = _parse_mes_referencia_or_400(mes_referencia)
    mes_inicio = mes if mes % 2 == 1 else mes - 1
    if mes_inicio < 1:
        mes_inicio = 1
    mes_fim = min(mes_inicio + 1, 12)
    return f"{ano}-{mes_inicio:02d}", f"{ano}-{mes_fim:02d}"


def _descricao_periodo_compacto(mes_inicio: str, mes_fim: str) -> str:
    nomes = [
        "jan", "fev", "mar", "abr", "mai", "jun",
        "jul", "ago", "set", "out", "nov", "dez",
    ]
    _, mes_i = _parse_mes_referencia_or_400(mes_inicio)
    ano_f, mes_f = _parse_mes_referencia_or_400(mes_fim)
    return f"{nomes[mes_i - 1]}-{nomes[mes_f - 1]}/{ano_f}"


def _somente_digitos_ou_none(valor: Optional[str]) -> Optional[str]:
    digits = re.sub(r"\D", "", (valor or "").strip())
    return digits or None


def _valor_mensalidade_dabb_membro(
    db: Session, membro: models.Membro, mes_referencia: Optional[str] = None
) -> float:
    """Mensalidade do associado no mês (sem mês, a de hoje): valor próprio do débito
    automático, se houver; senão o valor geral. `Membro.valor_mensalidade` não entra:
    não tem vigência e ficaria com o valor antigo depois de um reajuste."""
    return _mensalidades_dabb_por_competencia(db, membro, [mes_referencia or date.today().strftime("%Y-%m")])[0]


def _gerar_numero_documento_dabb(data_debito: date, sequencial_arquivo: int, sequencial_item: int) -> str:
    return f"{data_debito.strftime('%Y%m%d')}{sequencial_arquivo:06d}{sequencial_item:012d}"


def _formatar_valor_dabb_layout(valor: float) -> str:
    return f"{int(round(float(valor or 0) * 1000)):016d}"


def _montar_linha_dabb_detalhe(
    codigo_dabb: str,
    codigo_barras: str,
    data_debito: date,
    valor_total: float,
    numero_documento: str,
) -> str:
    codigo = re.sub(r"\D", "", codigo_dabb or "").zfill(8)[:8]
    barras = re.sub(r"\D", "", codigo_barras or "").zfill(18)[:18]
    numero_documento_digits = re.sub(r"\D", "", numero_documento or "")[:26].ljust(26, "0")
    payload = f"{barras}{data_debito.strftime('%Y%m%d')}{_formatar_valor_dabb_layout(valor_total)}{numero_documento_digits}"
    line = f"E{codigo}{' ' * 17}{payload}"
    return line.ljust(149) + "0"


def _montar_linha_dabb_header(data_geracao: date, sequencial_arquivo: int) -> str:
    line = (
        f"A{DABB_CONVENIO}"
        f"{' ' * 15}"
        f"{DABB_EMPRESA.ljust(18)}"
        f"001"
        f"{'BANCO DO BRASIL'.ljust(16)}"
        f"{' ' * 5}"
        f"{data_geracao.strftime('%Y%m%d')}"
        f"{sequencial_arquivo:08d}"
        f"{DABB_ARQUIVO_PREFIXO}{DABB_LAYOUT}"
    )
    return line.ljust(150)


def _montar_linha_dabb_trailer(total_linhas: int, valor_total: float) -> str:
    amount = f"{int(round(float(valor_total or 0) * 100)):016d}"
    return f"Z{total_linhas:06d}{amount}".ljust(150)


def _renderizar_arquivo_remessa_dabb(remessa: models.DabbRemessa) -> str:
    itens = remessa.itens.order_by(
        models.DabbRemessaItem.created_at.asc(),
        models.DabbRemessaItem.numero_documento.asc(),
    ).all()
    linhas_detalhe = [
        _montar_linha_dabb_detalhe(
            codigo_dabb=item.codigo_dabb or "",
            codigo_barras=item.codigo_barras or "",
            data_debito=remessa.data_debito,
            valor_total=float(item.valor_total or 0),
            numero_documento=item.numero_documento or "",
        )
        for item in itens
    ]
    data_geracao = remessa.created_at.date() if remessa.created_at else date.today()
    cabecalho = _montar_linha_dabb_header(data_geracao, int(remessa.sequencial_arquivo or 0))
    trailer = _montar_linha_dabb_trailer(len(linhas_detalhe) + 2, float(remessa.valor_total or 0))
    return "\n".join([cabecalho, *linhas_detalhe, trailer]) + "\n"


def _renderizar_arquivo_remessa_dabb_recalculada(db: Session, remessa: models.DabbRemessa) -> tuple[str, float, int]:
    itens = remessa.itens.order_by(
        models.DabbRemessaItem.created_at.asc(),
        models.DabbRemessaItem.numero_documento.asc(),
    ).all()
    linhas_detalhe = []
    valor_total_geral = 0.0

    for item in itens:
        membro = db.query(models.Membro).filter(models.Membro.id == item.membro_id).first()
        try:
            competencias = json.loads(item.competencias_json or "[]")
        except Exception:
            competencias = []
        valor_mensalidade = _valor_mensalidade_dabb_membro(db, membro) if membro else round(float(item.valor_competencias or 0) / max(1, len(competencias)), 2)
        valor_competencias = round(
            sum(_mensalidades_dabb_por_competencia(db, membro, competencias)) if membro
            else len(competencias) * valor_mensalidade, 2
        )
        taxa_bancaria = _get_dabb_taxa_bimestral(db)
        valor_total = round(valor_competencias + taxa_bancaria, 2)
        valor_total_geral += valor_total
        linhas_detalhe.append(
            _montar_linha_dabb_detalhe(
                codigo_dabb=item.codigo_dabb or "",
                codigo_barras=item.codigo_barras or "",
                data_debito=remessa.data_debito,
                valor_total=valor_total,
                numero_documento=item.numero_documento or "",
            )
        )

    data_geracao = remessa.created_at.date() if remessa.created_at else date.today()
    cabecalho = _montar_linha_dabb_header(data_geracao, int(remessa.sequencial_arquivo or 0))
    trailer = _montar_linha_dabb_trailer(len(linhas_detalhe) + 2, valor_total_geral)
    return "\n".join([cabecalho, *linhas_detalhe, trailer]) + "\n", round(valor_total_geral, 2), len(linhas_detalhe)


def _competencias_pagamento_pagas_no_ano(db: Session, membro_id: str, ano: int) -> set[str]:
    pagamentos = db.query(models.Pagamento).filter(
        models.Pagamento.membro_id == membro_id,
        models.Pagamento.status_pagamento == "pago",
        models.Pagamento.mes_referencia.isnot(None),
        models.Pagamento.mes_referencia >= f"{ano}-01",
        models.Pagamento.mes_referencia <= f"{ano}-12",
    ).all()
    return {p.mes_referencia for p in pagamentos if p.mes_referencia}


def _garantir_pagamento_pendente(db: Session, membro: models.Membro, mes_referencia: str) -> models.Pagamento:
    pagamento = db.query(models.Pagamento).filter(
        models.Pagamento.membro_id == membro.id,
        models.Pagamento.mes_referencia == mes_referencia
    ).order_by(models.Pagamento.updated_at.desc(), models.Pagamento.created_at.desc()).first()
    valor_mensalidade = _valor_mensalidade_dabb_membro(db, membro, mes_referencia)
    if pagamento:
        if _status_pagamento_pendente_ou_atrasado(pagamento.status_pagamento):
            pagamento.valor_pago = valor_mensalidade
            pagamento.updated_at = datetime.utcnow()
        return pagamento

    pagamento = models.Pagamento(
        id=str(uuid.uuid4()),
        membro_id=membro.id,
        valor_pago=valor_mensalidade,
        mes_referencia=mes_referencia,
        status_pagamento="pendente",
        forma_pagamento="debito_automatico_bimestral",
        observacoes=f"Cobrança prevista para remessa DABB ({mes_referencia})",
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(pagamento)
    db.flush()
    return pagamento


def _mensalidades_dabb_por_competencia(db: Session, membro: models.Membro, competencias: list[str]) -> list[float]:
    """Mensalidade de cada competência: valor DABB personalizado do associado, se
    houver; senão o valor configurado na Remessa DABB vigente naquele mês (meses
    antes de um reajuste ficam com o valor antigo)."""
    if membro.dabb_valor_mensalidade is not None and float(membro.dabb_valor_mensalidade or 0) > 0:
        valor = round(float(membro.dabb_valor_mensalidade), 2)
        return [valor for _ in competencias]
    return [_get_dabb_valor_mensal_padrao_para_mes(db, c) for c in competencias]


def _competencias_em_aberto_para_remessa(
    db: Session,
    membro: models.Membro,
    mes_inicio_bimestre: str,
    mes_fim_bimestre: str,
    incluir_atrasados: bool,
) -> list[str]:
    if incluir_atrasados:
        # Atrasados de qualquer ano (ex.: nov/dez não debitados por falta de saldo
        # entram na remessa de jan/fev do ano seguinte), respeitando filiação e
        # MES_INICIO_OPERACAO.
        return _competencias_em_aberto_ate_mes(db, membro, mes_fim_bimestre)

    ano, _ = _parse_mes_referencia_or_400(mes_inicio_bimestre)
    somente_bimestre = _meses_entre(mes_inicio_bimestre, mes_fim_bimestre)
    pagas = _competencias_pagamento_pagas_no_ano(db, membro.id, ano)
    em_aberto = [mes for mes in somente_bimestre if mes not in pagas]

    if membro.data_filiacao:
        limite_filiacao = membro.data_filiacao.strftime("%Y-%m")
        em_aberto = [mes for mes in em_aberto if mes >= limite_filiacao]

    return em_aberto


def _sequencial_arquivo_dabb(db: Session) -> int:
    ultimo_db = int(db.query(sql_func.max(models.DabbRemessa.sequencial_arquivo)).scalar() or 0)
    ultimo_arquivo = 0

    padrao = re.compile(
        rf"^{re.escape(DABB_ARQUIVO_PREFIXO)}_{re.escape(DABB_ARQUIVO_CONVENIO_NOME)}_(\d{{6}})\.rem$",
        re.IGNORECASE,
    )

    candidatos_dir = [
        Path(__file__).resolve().parent,
        Path.cwd(),
    ]
    vistos = set()

    for base_dir in candidatos_dir:
        if not base_dir or not base_dir.exists():
            continue
        base_key = str(base_dir.resolve()).lower()
        if base_key in vistos:
            continue
        vistos.add(base_key)

        for arquivo in base_dir.glob(f"{DABB_ARQUIVO_PREFIXO}_{DABB_ARQUIVO_CONVENIO_NOME}_*.rem"):
            match = padrao.match(arquivo.name)
            if not match:
                continue
            ultimo_arquivo = max(ultimo_arquivo, int(match.group(1)))

    return max(ultimo_db, ultimo_arquivo) + 1


def _arquivo_nome_dabb(sequencial_arquivo: int) -> str:
    return f"{DABB_ARQUIVO_PREFIXO}_{DABB_ARQUIVO_CONVENIO_NOME}_{sequencial_arquivo:06d}.rem"


def _registrar_remessa_dabb(
    db: Session,
    current_user,
    mes_referencia: str,
    data_debito: date,
    incluir_atrasados: bool,
) -> tuple[models.DabbRemessa, str, list[dict]]:
    mes_inicio_bimestre, mes_fim_bimestre = _normalizar_inicio_bimestre(mes_referencia)
    membros = db.query(models.Membro).filter(
        models.Membro.status == "ativo",
        models.Membro.codigo_dabb.isnot(None),
        models.Membro.codigo_dabb != "",
    ).order_by(models.Membro.nome_completo.asc()).all()

    sequencial_arquivo = _sequencial_arquivo_dabb(db)
    arquivo_nome = _arquivo_nome_dabb(sequencial_arquivo)
    remessa = models.DabbRemessa(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        arquivo_nome=arquivo_nome,
        sequencial_arquivo=sequencial_arquivo,
        mes_inicio=mes_inicio_bimestre,
        mes_fim=mes_fim_bimestre,
        data_debito=data_debito,
        incluir_atrasados=incluir_atrasados,
        valor_total=0,
        quantidade_registros=0,
        observacoes=f"Remessa bimestral DABB {_descricao_periodo_compacto(mes_inicio_bimestre, mes_fim_bimestre)}",
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(remessa)
    db.flush()

    detalhes = []
    linhas_detalhe = []
    valor_total_geral = 0.0

    for sequencial_item, membro in enumerate(membros, start=1):
        if membro.dabb_habilitado is False:
            continue

        valor_mensalidade = _valor_mensalidade_dabb_membro(db, membro, mes_fim_bimestre)
        if valor_mensalidade <= 0:
            continue

        competencias = _competencias_em_aberto_para_remessa(
            db=db,
            membro=membro,
            mes_inicio_bimestre=mes_inicio_bimestre,
            mes_fim_bimestre=mes_fim_bimestre,
            incluir_atrasados=incluir_atrasados,
        )
        if not competencias:
            continue

        for competencia in competencias:
            _garantir_pagamento_pendente(db, membro, competencia)

        valor_competencias = round(sum(_mensalidades_dabb_por_competencia(db, membro, competencias)), 2)
        taxa_bancaria = _get_dabb_taxa_bimestral(db)
        valor_total_item = round(valor_competencias + taxa_bancaria, 2)
        numero_documento = _gerar_numero_documento_dabb(data_debito, sequencial_arquivo, sequencial_item)
        codigo_barras = _somente_digitos_ou_none(membro.codigo_barras_dabb) or f"0000{_normalizar_codigo_dabb(membro.codigo_dabb).zfill(14)}"

        item = models.DabbRemessaItem(
            id=str(uuid.uuid4()),
            remessa_id=remessa.id,
            membro_id=membro.id,
            codigo_dabb=_normalizar_codigo_dabb(membro.codigo_dabb),
            codigo_barras=codigo_barras,
            numero_documento=numero_documento,
            valor_competencias=valor_competencias,
            taxa_bancaria=taxa_bancaria,
            valor_total=valor_total_item,
            quantidade_competencias=len(competencias),
            competencias_json=json.dumps(competencias, ensure_ascii=True),
            status="gerada",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(item)
        db.flush()

        linhas_detalhe.append(
            _montar_linha_dabb_detalhe(
                codigo_dabb=item.codigo_dabb or "",
                codigo_barras=item.codigo_barras or "",
                data_debito=data_debito,
                valor_total=valor_total_item,
                numero_documento=numero_documento,
            )
        )
        valor_total_geral += valor_total_item
        detalhes.append({
            "membro_id": membro.id,
            "nome": membro.nome_completo,
            "codigo_dabb": item.codigo_dabb,
            "valor_mensalidade": valor_mensalidade,
            "valor_competencias": valor_competencias,
            "taxa_bancaria": taxa_bancaria,
            "valor_total": valor_total_item,
            "competencias": competencias,
            "numero_documento": numero_documento,
        })

    remessa.quantidade_registros = len(linhas_detalhe)
    remessa.valor_total = round(valor_total_geral, 2)
    remessa.updated_at = datetime.utcnow()

    cabecalho = _montar_linha_dabb_header(date.today(), sequencial_arquivo)
    trailer = _montar_linha_dabb_trailer(len(linhas_detalhe) + 2, valor_total_geral)
    conteudo = "\n".join([cabecalho, *linhas_detalhe, trailer]) + "\n"
    return remessa, conteudo, detalhes


def _obter_ultima_remessa_dabb(
    db: Session,
    mes_referencia: str,
    data_debito: Optional[date] = None,
) -> Optional[models.DabbRemessa]:
    mes_inicio_bimestre, mes_fim_bimestre = _normalizar_inicio_bimestre(mes_referencia)
    q = db.query(models.DabbRemessa).filter(
        models.DabbRemessa.mes_inicio == mes_inicio_bimestre,
        models.DabbRemessa.mes_fim == mes_fim_bimestre,
    )
    if data_debito:
        q = q.filter(models.DabbRemessa.data_debito == data_debito)
    return q.order_by(
        models.DabbRemessa.created_at.desc(),
        models.DabbRemessa.sequencial_arquivo.desc(),
    ).first()


def _listar_remessas_dabb(
    db: Session,
    mes_referencia: str,
) -> list[models.DabbRemessa]:
    mes_inicio_bimestre, mes_fim_bimestre = _normalizar_inicio_bimestre(mes_referencia)
    return db.query(models.DabbRemessa).filter(
        models.DabbRemessa.mes_inicio == mes_inicio_bimestre,
        models.DabbRemessa.mes_fim == mes_fim_bimestre,
    ).order_by(
        models.DabbRemessa.created_at.desc(),
        models.DabbRemessa.sequencial_arquivo.desc(),
    ).all()


def _preview_remessa_dabb(
    db: Session,
    mes_referencia: str,
    data_debito: date,
    incluir_atrasados: bool,
) -> dict:
    mes_inicio_bimestre, mes_fim_bimestre = _normalizar_inicio_bimestre(mes_referencia)
    membros = db.query(models.Membro).filter(
        models.Membro.status == "ativo",
        models.Membro.codigo_dabb.isnot(None),
        models.Membro.codigo_dabb != "",
    ).order_by(models.Membro.nome_completo.asc()).all()

    itens = []
    total_geral = 0.0
    total_competencias = 0

    for membro in membros:
        if membro.dabb_habilitado is False:
            continue

        valor_mensalidade = _valor_mensalidade_dabb_membro(db, membro, mes_fim_bimestre)
        if valor_mensalidade <= 0:
            continue

        competencias = _competencias_em_aberto_para_remessa(
            db=db,
            membro=membro,
            mes_inicio_bimestre=mes_inicio_bimestre,
            mes_fim_bimestre=mes_fim_bimestre,
            incluir_atrasados=incluir_atrasados,
        )
        if not competencias:
            continue

        valor_competencias = round(
            sum(_mensalidades_dabb_por_competencia(db, membro, competencias)) if membro
            else len(competencias) * valor_mensalidade, 2
        )
        taxa_bancaria = _get_dabb_taxa_bimestral(db)
        valor_total = round(valor_competencias + taxa_bancaria, 2)
        total_geral += valor_total
        total_competencias += len(competencias)

        itens.append({
            "membro_id": membro.id,
            "nome": membro.nome_completo,
            "matricula": membro.matricula,
            "codigo_dabb": membro.codigo_dabb,
            "dabb_habilitado": membro.dabb_habilitado is not False,
            "valor_mensalidade_base": round(float(membro.valor_mensalidade or 0), 2),
            "valor_mensalidade_dabb": valor_mensalidade,
            "usa_valor_personalizado": membro.dabb_valor_mensalidade is not None,
            "competencias": competencias,
            "quantidade_competencias": len(competencias),
            "valor_competencias": valor_competencias,
            "taxa_bancaria": taxa_bancaria,
            "valor_total": valor_total,
        })

    return {
        "mes_inicio": mes_inicio_bimestre,
        "mes_fim": mes_fim_bimestre,
        "data_debito": data_debito.isoformat(),
        "incluir_atrasados": incluir_atrasados,
        "quantidade_associados": len(itens),
        "quantidade_competencias": total_competencias,
        "valor_total": round(total_geral, 2),
        "itens": itens,
    }


def _preview_remessa_dabb_salva(db: Session, remessa: models.DabbRemessa, recalcular: bool = True) -> dict:
    itens = []
    total_competencias = 0
    total_geral = 0.0

    for item in remessa.itens.order_by(
        models.DabbRemessaItem.created_at.asc(),
        models.DabbRemessaItem.numero_documento.asc(),
    ).all():
        membro = db.query(models.Membro).filter(models.Membro.id == item.membro_id).first()
        try:
            competencias = json.loads(item.competencias_json or "[]")
        except Exception:
            competencias = []

        total_competencias += len(competencias)
        if recalcular and membro:
            valor_mensalidade = _valor_mensalidade_dabb_membro(db, membro, remessa.mes_fim)
            valor_competencias = round(sum(_mensalidades_dabb_por_competencia(db, membro, competencias)), 2)
            taxa_bancaria = _get_dabb_taxa_bimestral(db)
            valor_total = round(valor_competencias + taxa_bancaria, 2)
        else:
            valor_competencias = round(float(item.valor_competencias or 0), 2)
            taxa_bancaria = round(float(item.taxa_bancaria or 0), 2)
            valor_total = round(float(item.valor_total or 0), 2)
            valor_mensalidade = round(valor_competencias / len(competencias), 2) if competencias else 0.0
        total_geral += valor_total

        itens.append({
            "membro_id": item.membro_id,
            "nome": getattr(membro, "nome_completo", None),
            "matricula": getattr(membro, "matricula", None),
            "codigo_dabb": item.codigo_dabb,
            "dabb_habilitado": getattr(membro, "dabb_habilitado", True) is not False,
            "valor_mensalidade_base": round(float(getattr(membro, "valor_mensalidade", 0) or 0), 2) if membro else valor_mensalidade,
            "valor_mensalidade_dabb": valor_mensalidade,
            "usa_valor_personalizado": bool(membro and membro.dabb_valor_mensalidade is not None),
            "competencias": competencias,
            "quantidade_competencias": len(competencias),
            "valor_competencias": valor_competencias,
            "taxa_bancaria": taxa_bancaria,
            "valor_total": valor_total,
            "numero_documento": item.numero_documento,
            "status_remessa": item.status,
        })

    return {
        "mes_inicio": remessa.mes_inicio,
        "mes_fim": remessa.mes_fim,
        "data_debito": remessa.data_debito.isoformat() if remessa.data_debito else None,
        "incluir_atrasados": bool(remessa.incluir_atrasados),
        "quantidade_associados": len(itens),
        "quantidade_competencias": total_competencias,
        "valor_total": round(total_geral if recalcular else float(remessa.valor_total or 0), 2),
        "itens": itens,
        "arquivo_nome": remessa.arquivo_nome,
        "created_at": remessa.created_at.isoformat() if remessa.created_at else None,
        "origem": "remessa_salva",
        "remessa_id": remessa.id,
        "recalculada": recalcular,
    }


def _baixar_pagamentos_por_remessa_item(
    db: Session,
    conciliacao: models.Conciliacao,
    remessa_item: models.DabbRemessaItem,
    user_id: str,
    observacao_origem: str,
):
    competencias = []
    try:
        competencias = json.loads(remessa_item.competencias_json or "[]")
    except Exception:
        competencias = []

    if not competencias:
        raise ValueError("Item da remessa sem competências vinculadas")

    valor_competencias = round(float(remessa_item.valor_competencias or 0), 2)
    membro_item = db.query(models.Membro).filter(models.Membro.id == remessa_item.membro_id).first()

    if membro_item and _meses_pagos(db, membro_item.id, conciliacao.pagamento_id) & set(competencias):
        # O associado pagou algum desses meses por fora depois da remessa.
        pagamentos = _baixar_pagamentos_dabb_por_competencias_inferidas(
            db=db,
            conciliacao=conciliacao,
            membro=membro_item,
            competencias=_inferir_competencias_dabb_por_conciliacao(db, conciliacao, membro_item),
            user_id=user_id,
            observacao_origem=observacao_origem,
        )
        remessa_item.conciliacao_id = conciliacao.id
        remessa_item.status = "baixada"
        remessa_item.updated_at = datetime.utcnow()
        return pagamentos

    if membro_item:
        # Cada mês recebe a mensalidade da sua época (meses antes/depois de reajuste).
        valores_rateio = _ratear_valor_por_mensalidades_do_mes(
            valor_competencias, _mensalidades_dabb_por_competencia(db, membro_item, competencias)
        )
    else:
        base = round(valor_competencias / max(1, len(competencias)), 2)
        valores_rateio = [base for _ in competencias]
        valores_rateio[-1] = round(valor_competencias - base * (len(competencias) - 1), 2)

    pagamentos_processados = []
    for idx, competencia in enumerate(competencias):
        pagamento = db.query(models.Pagamento).filter(
            models.Pagamento.membro_id == remessa_item.membro_id,
            models.Pagamento.mes_referencia == competencia
        ).order_by(models.Pagamento.updated_at.desc(), models.Pagamento.created_at.desc()).first()

        if not pagamento:
            pagamento = models.Pagamento(
                id=str(uuid.uuid4()),
                membro_id=remessa_item.membro_id,
                valor_pago=valores_rateio[idx],
                mes_referencia=competencia,
                data_pagamento=conciliacao.data_extrato,
                status_pagamento="pago",
                forma_pagamento="debito_automatico_bimestral",
                observacoes=observacao_origem,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            db.add(pagamento)
            db.flush()
        else:
            pagamento.valor_pago = valores_rateio[idx]
            pagamento.data_pagamento = conciliacao.data_extrato
            pagamento.status_pagamento = "pago"
            pagamento.forma_pagamento = "debito_automatico_bimestral"
            pagamento.observacoes = ((pagamento.observacoes + "\n") if pagamento.observacoes else "") + observacao_origem
            pagamento.updated_at = datetime.utcnow()

        _register_transaction(db, pagamento, user_id)
        pagamentos_processados.append(pagamento)

    conciliacao.conciliado = True
    conciliacao.pagamento_id = pagamentos_processados[-1].id
    conciliacao.updated_at = datetime.utcnow()

    remessa_item.conciliacao_id = conciliacao.id
    remessa_item.status = "baixada"
    remessa_item.updated_at = datetime.utcnow()
    return pagamentos_processados


def _localizar_item_remessa_dabb(db: Session, codigo_dabb: str, valor: float, data_tx: Optional[date]) -> Optional[models.DabbRemessaItem]:
    q = db.query(models.DabbRemessaItem).join(
        models.DabbRemessa,
        models.DabbRemessa.id == models.DabbRemessaItem.remessa_id,
    ).filter(
        models.DabbRemessaItem.codigo_dabb == _normalizar_codigo_dabb(codigo_dabb),
        models.DabbRemessaItem.status == "gerada",
    )
    itens = []
    for item in q.all():
        if abs(float(item.valor_total or 0) - float(valor or 0)) > 0.01:
            continue
        if data_tx and item.remessa and item.remessa.data_debito and item.remessa.data_debito != data_tx:
            continue
        itens.append(item)
    if len(itens) == 1:
        return itens[0]
    return None


def _normalizar_texto(texto: Optional[str]) -> str:
    if not texto:
        return ""

    sem_acentos = "".join(
        c for c in unicodedata.normalize("NFKD", str(texto)) if not unicodedata.combining(c)
    )
    return re.sub(r"\s+", " ", sem_acentos).strip().lower()


def _pontuacao_nome_no_extrato(nome: Optional[str], descricao_extrato: Optional[str]) -> int:
    nome_norm = _normalizar_texto(nome)
    desc_norm = _normalizar_texto(descricao_extrato)
    if not nome_norm or not desc_norm:
        return 0

    tokens = [token for token in re.split(r"\W+", nome_norm) if len(token) >= 3]
    if not tokens:
        return 0

    return sum(1 for token in tokens if token in desc_norm)


def _somente_digitos(texto: Optional[str]) -> str:
    if not texto:
        return ""
    return "".join(ch for ch in str(texto) if ch.isdigit())


def _pontuacao_match_membro_extrato(
    membro_nome: Optional[str],
    membro_cpf: Optional[str],
    membro_matricula: Optional[str],
    descricao_extrato: Optional[str]
) -> dict:
    descricao_norm = _normalizar_texto(descricao_extrato)
    descricao_digitos = _somente_digitos(descricao_extrato)

    cpf_digitos = _somente_digitos(membro_cpf)
    matricula_digitos = _somente_digitos(membro_matricula)

    score_nome_tokens = _pontuacao_nome_no_extrato(membro_nome, descricao_extrato)
    nome_norm = _normalizar_texto(membro_nome)
    nome_completo_match = bool(nome_norm and descricao_norm and nome_norm in descricao_norm)

    cpf_match = bool(cpf_digitos and len(cpf_digitos) == CPF_DIGITOS_LENGTH and cpf_digitos in descricao_digitos)
    matricula_match = bool(matricula_digitos and len(matricula_digitos) >= 4 and matricula_digitos in descricao_digitos)

    score = 0
    if cpf_match:
        score += 100
    if matricula_match:
        score += 80
    if nome_completo_match:
        score += 40
    score += min(score_nome_tokens, 4) * 10

    if cpf_match or matricula_match or (nome_completo_match and score_nome_tokens >= 2):
        confianca = "alta"
    elif score_nome_tokens >= 2:
        confianca = "media"
    else:
        confianca = "baixa"

    return {
        "score": score,
        "confianca": confianca,
        "score_nome_tokens": score_nome_tokens,
        "nome_completo_match": nome_completo_match,
        "cpf_match": cpf_match,
        "matricula_match": matricula_match
    }


CPF_DIGITOS_LENGTH = 11


def _buscar_membro_por_cpf_no_extrato(db: Session, descricao_extrato: Optional[str]) -> Optional[models.Membro]:
    descricao_digitos = _somente_digitos(descricao_extrato)
    if len(descricao_digitos) < CPF_DIGITOS_LENGTH:
        return None

    membros = db.query(models.Membro).filter(models.Membro.status == "ativo").all()
    encontrados = {}
    for membro in membros:
        for cpf_membro in (membro.cpf, membro.cpf2):
            cpf_digitos = _somente_digitos(cpf_membro)
            # Exige o CPF completo (11 dígitos) como substring - um prefixo/sufixo
            # parcial pode coincidir por acaso com número de documento ou valor.
            if len(cpf_digitos) == CPF_DIGITOS_LENGTH and cpf_digitos in descricao_digitos:
                encontrados[membro.id] = membro
                break

    if len(encontrados) == 1:
        return next(iter(encontrados.values()))
    return None


def _status_pagamento_pendente_ou_atrasado(status_pagamento: Optional[str]) -> bool:
    return status_pagamento in (None, "", "pendente", "atrasado")


@app.get("/api/pagamentos")
def list_pagamentos(
    mes_referencia: Optional[str] = None,
    membro_id: Optional[str] = None,
    status_pagamento: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.Pagamento)
    if mes_referencia:
        q = q.filter(models.Pagamento.mes_referencia == mes_referencia)
    if membro_id:
        q = q.filter(models.Pagamento.membro_id == membro_id)
    if status_pagamento:
        q = q.filter(models.Pagamento.status_pagamento == status_pagamento)
    pagamentos = q.all()
    result = []
    for p in pagamentos:
        pd = {
            "id": p.id, "membro_id": p.membro_id, "valor_pago": float(p.valor_pago) if p.valor_pago else 0,
            "mes_referencia": p.mes_referencia, "data_pagamento": str(p.data_pagamento) if p.data_pagamento else None,
            "data_credito_banco": str(p.data_credito_banco) if p.data_credito_banco else None,
            "status_pagamento": p.status_pagamento, "forma_pagamento": p.forma_pagamento,
            "observacoes": p.observacoes, "created_at": str(p.created_at) if p.created_at else None,
            "membro_nome": None
        }
        if p.membro_id:
            m = db.query(models.Membro).filter(models.Membro.id == p.membro_id).first()
            if m:
                pd["membro_nome"] = m.nome_completo
        result.append(pd)
    return result

def _mascarar_cpf(cpf: Optional[str]) -> Optional[str]:
    """Mostra só o miolo do CPF (***.456.789-**) - suficiente para distinguir homônimos."""
    digitos = re.sub(r"\D", "", cpf or "")
    if len(digitos) != 11:
        return None
    return f"***.{digitos[3:6]}.{digitos[6:9]}-**"


@app.get("/api/pagamentos/painel")
def painel_pagamentos(
    mes_referencia: str,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.Membro).filter(models.Membro.status == 'ativo')

    if search:
        q = q.filter(
            or_(
                models.Membro.nome_completo.ilike(f"%{search}%"),
                models.Membro.cpf.ilike(f"%{search}%"),
                models.Membro.email.ilike(f"%{search}%"),
                models.Membro.cidade.ilike(f"%{search}%"),
                models.Membro.matricula.ilike(f"%{search}%"),
            )
        )

    membros = q.all()
    pagamentos = _pagamentos_por_membro_no_mes(db, mes_referencia)
    total_pago_mes = defaultdict(float)
    for membro_id, valor in db.query(models.Pagamento.membro_id, models.Pagamento.valor_pago).filter(
        models.Pagamento.mes_referencia == mes_referencia, models.Pagamento.status_pagamento == "pago"
    ):
        total_pago_mes[membro_id] += float(valor or 0)
    # Mensalidade base = valor configurado na tela Remessa DABB ("Valor mensal por
    # associado"), respeitando o histórico de reajustes para a competência.
    valor_mensalidade_mes = _get_dabb_valor_mensal_padrao_para_mes(db, mes_referencia)
    result = []
    for m in membros:
        p = pagamentos.get(m.id)
        result.append({
            "membro_id": m.id,
            "nome": m.nome_completo,
            "matricula": m.matricula,
            "cpf_mascarado": _mascarar_cpf(m.cpf),
            "valor_mensalidade": valor_mensalidade_mes,
            "pagamento_id": p.id if p else None,
            "valor_pago": round(total_pago_mes[m.id], 2) if total_pago_mes.get(m.id) else (
                float(p.valor_pago) if p and p.valor_pago else 0
            ),
            "data_pagamento": str(p.data_pagamento) if p and p.data_pagamento else None,
            "data_credito_banco": str(p.data_credito_banco) if p and p.data_credito_banco else None,
            "status": "pago" if total_pago_mes.get(m.id) else (p.status_pagamento if p else "pendente"),
            "forma_pagamento": p.forma_pagamento if p else None,
        })
    return result


@app.get("/api/pagamentos/valores-mensalidade")
def valores_mensalidade_por_competencia(
    mes_referencia: str,
    meses_antes: int = 12,
    meses_depois: int = 12,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Valor da mensalidade (configuração DABB + histórico de reajustes) para cada
    competência da janela selecionável do modal de pagamento."""
    if not re.match(r"^\d{4}-\d{2}$", mes_referencia or ""):
        raise HTTPException(status_code=400, detail="mes_referencia deve estar no formato YYYY-MM")
    meses_antes = max(0, min(meses_antes, 36))
    meses_depois = max(0, min(meses_depois, 36))
    ano, mes = map(int, mes_referencia.split("-"))
    base = ano * 12 + (mes - 1)
    valores = {}
    for indice in range(base - meses_antes, base + meses_depois + 1):
        competencia = f"{indice // 12:04d}-{indice % 12 + 1:02d}"
        valores[competencia] = _get_dabb_valor_mensal_padrao_para_mes(db, competencia)
    return valores


@app.post("/api/pagamentos/baixa-automatica-banco")
def baixa_automatica_pagamentos_banco(
    mes_referencia: str,
    tolerancia_valor: float = 0.01,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    if not mes_referencia or not re.match(r"^\d{4}-\d{2}$", mes_referencia):
        raise HTTPException(status_code=400, detail="mes_referencia deve estar no formato YYYY-MM")

    pagamentos_mes = _pagamentos_por_membro_no_mes(db, mes_referencia)

    membros_ativos = db.query(models.Membro).filter(models.Membro.status == "ativo").all()
    membros_disponiveis = []
    for membro in membros_ativos:
        valor_mensalidade = float(membro.valor_mensalidade or 0)
        if valor_mensalidade <= 0:
            continue

        pagamento_atual = pagamentos_mes.get(membro.id)
        if pagamento_atual and pagamento_atual.status_pagamento == "pago":
            continue

        membros_disponiveis.append({
            "id": membro.id,
            "nome": membro.nome_completo,
            "cpf": membro.cpf,
            "matricula": membro.matricula,
            "valor_mensalidade": valor_mensalidade,
            "pagamento_atual": pagamento_atual
        })

    conciliacoes_abertas = db.query(models.Conciliacao).filter(
        models.Conciliacao.mes_referencia == mes_referencia,
        models.Conciliacao.tipo == "credito",
        models.Conciliacao.conciliado == False
    ).order_by(models.Conciliacao.data_extrato.asc()).all()

    total_analisados = len(conciliacoes_abertas)
    total_baixados = 0
    total_sem_match = 0
    total_ambiguos = 0
    detalhes = []
    membros_ja_baixados = set()

    for conciliacao in conciliacoes_abertas:
        valor_extrato = float(conciliacao.valor_extrato or 0)
        descricao_extrato = conciliacao.descricao_extrato or ""

        candidatos = []
        for membro in membros_disponiveis:
            if membro["id"] in membros_ja_baixados:
                continue

            qtd_meses = _quantidade_meses_cobertos_pelo_valor(valor_extrato, membro["valor_mensalidade"])
            if qtd_meses <= 0 and abs(valor_extrato - membro["valor_mensalidade"]) > tolerancia_valor:
                continue

            metrica = _pontuacao_match_membro_extrato(
                membro_nome=membro["nome"],
                membro_cpf=membro.get("cpf"),
                membro_matricula=membro.get("matricula"),
                descricao_extrato=descricao_extrato
            )

            if metrica["confianca"] == "baixa":
                continue

            candidatos.append((membro, metrica))

        if not candidatos:
            total_sem_match += 1
            continue

        candidatos.sort(key=lambda item: item[1]["score"], reverse=True)
        melhor_score = candidatos[0][1]["score"]
        melhores = [item for item in candidatos if item[1]["score"] == melhor_score]

        if len(melhores) != 1:
            total_sem_match += 1
            total_ambiguos += 1
            continue

        if len(candidatos) > 1:
            segundo_score = candidatos[1][1]["score"]
            gap = melhor_score - segundo_score
            if gap < 15 and not (
                melhores[0][1]["cpf_match"] or melhores[0][1]["matricula_match"]
            ):
                total_sem_match += 1
                total_ambiguos += 1
                continue

        if melhor_score < 20:
            total_sem_match += 1
            continue

        membro_match = melhores[0][0]
        metrica_match = melhores[0][1]
        membro_obj = db.query(models.Membro).filter(models.Membro.id == membro_match["id"]).first()

        pagamento = membro_obj and _baixar_pagamento_mensalidade_por_conciliacao(
            db=db,
            conciliacao=conciliacao,
            membro=membro_obj,
            user_id=current_user.id,
            observacao_origem=f"Baixa automática via extrato bancário ({mes_referencia}) - confiança {metrica_match['confianca']}",
            automatico=True,
        )
        if not pagamento:
            total_sem_match += 1
            continue

        membros_ja_baixados.add(membro_match["id"])
        total_baixados += 1
        detalhes.append({
            "conciliacao_id": conciliacao.id,
            "membro_id": membro_match["id"],
            "membro_nome": membro_match["nome"],
            "valor": valor_extrato,
            "data_extrato": str(conciliacao.data_extrato),
            "confianca": metrica_match["confianca"],
            "criterios": {
                "cpf_match": metrica_match["cpf_match"],
                "matricula_match": metrica_match["matricula_match"],
                "nome_completo_match": metrica_match["nome_completo_match"],
                "score_nome_tokens": metrica_match["score_nome_tokens"],
                "score_total": metrica_match["score"]
            }
        })

    db.commit()

    return {
        "ok": True,
        "mes_referencia": mes_referencia,
        "total_analisados": total_analisados,
        "total_baixados": total_baixados,
        "total_sem_match": total_sem_match,
        "total_ambiguos": total_ambiguos,
        "detalhes": detalhes
    }


@app.get("/api/pagamentos/pendencias-conciliacao-manual")
def listar_pendencias_conciliacao_manual(
    mes_referencia: str,
    tolerancia_valor: float = 0.01,
    limite_candidatos: int = 3,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    if not mes_referencia or not re.match(r"^\d{4}-\d{2}$", mes_referencia):
        raise HTTPException(status_code=400, detail="mes_referencia deve estar no formato YYYY-MM")

    pagamentos_mes = _pagamentos_por_membro_no_mes(db, mes_referencia)
    membros_ativos = db.query(models.Membro).filter(models.Membro.status == "ativo").all()

    membros_disponiveis = []
    for membro in membros_ativos:
        valor_mensalidade = float(membro.valor_mensalidade or 0)
        if valor_mensalidade <= 0:
            continue

        pagamento_atual = pagamentos_mes.get(membro.id)
        if pagamento_atual and pagamento_atual.status_pagamento == "pago":
            continue

        membros_disponiveis.append({
            "id": membro.id,
            "nome": membro.nome_completo,
            "cpf": membro.cpf,
            "matricula": membro.matricula,
            "valor_mensalidade": valor_mensalidade,
            "pagamento_atual": pagamento_atual
        })

    conciliacoes_abertas = db.query(models.Conciliacao).filter(
        models.Conciliacao.mes_referencia == mes_referencia,
        models.Conciliacao.tipo == "credito",
        models.Conciliacao.conciliado == False
    ).order_by(models.Conciliacao.data_extrato.asc()).all()

    pendencias = []

    for conciliacao in conciliacoes_abertas:
        valor_extrato = float(conciliacao.valor_extrato or 0)
        descricao_extrato = conciliacao.descricao_extrato or ""

        candidatos = []
        for membro in membros_disponiveis:
            qtd_meses = _quantidade_meses_cobertos_pelo_valor(valor_extrato, membro["valor_mensalidade"])
            if qtd_meses <= 0 and abs(valor_extrato - membro["valor_mensalidade"]) > tolerancia_valor:
                continue


            metrica = _pontuacao_match_membro_extrato(
                membro_nome=membro["nome"],
                membro_cpf=membro.get("cpf"),
                membro_matricula=membro.get("matricula"),
                descricao_extrato=descricao_extrato
            )

            pagamento_atual = membro.get("pagamento_atual")
            candidatos.append({
                "membro_id": membro["id"],
                "nome": membro["nome"],
                "matricula": membro.get("matricula"),
                "valor_mensalidade": membro["valor_mensalidade"],
                "pagamento_id": pagamento_atual.id if pagamento_atual else None,
                "status_pagamento": pagamento_atual.status_pagamento if pagamento_atual else "pendente",
                "score": metrica["score"],
                "confianca": metrica["confianca"],
                "cpf_match": metrica["cpf_match"],
                "matricula_match": metrica["matricula_match"],
                "nome_match": metrica["nome_completo_match"]
            })

        if not candidatos:
            continue

        candidatos.sort(
            key=lambda c: (
                c["score"],
                1 if c["cpf_match"] else 0,
                1 if c["matricula_match"] else 0,
                1 if c["nome_match"] else 0
            ),
            reverse=True
        )

        melhores = candidatos[:max(1, min(limite_candidatos, 10))]

        pendencias.append({
            "conciliacao_id": conciliacao.id,
            "data_extrato": str(conciliacao.data_extrato) if conciliacao.data_extrato else None,
            "descricao_extrato": conciliacao.descricao_extrato,
            "valor_extrato": valor_extrato,
            "banco": conciliacao.banco,
            "numero_documento": conciliacao.numero_documento,
            "candidatos": melhores
        })

    return {
        "ok": True,
        "mes_referencia": mes_referencia,
        "total_pendencias": len(pendencias),
        "pendencias": pendencias
    }


@app.post("/api/pagamentos/reprocessar-dabb")
def reprocessar_pendencias_dabb(
    mes_referencia: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    if not mes_referencia or not re.match(r"^\d{4}-\d{2}$", mes_referencia):
        raise HTTPException(status_code=400, detail="mes_referencia deve estar no formato YYYY-MM")

    membros_por_codigo_dabb = _indexar_membros_por_codigo_dabb(db)
    conciliacoes_abertas = db.query(models.Conciliacao).filter(
        models.Conciliacao.mes_referencia == mes_referencia,
        models.Conciliacao.tipo == "credito",
        models.Conciliacao.conciliado == False,
        models.Conciliacao.observacoes.isnot(None),
        models.Conciliacao.observacoes.like("Arquivo DABB%")
    ).order_by(models.Conciliacao.data_extrato.asc()).all()

    total_analisados = len(conciliacoes_abertas)
    total_reprocessados = 0
    total_sem_match = 0
    total_ambiguos = 0
    detalhes = []

    for conciliacao in conciliacoes_abertas:
        tx = _linha_dabb_das_observacoes(conciliacao.observacoes)
        if tx and _motivo_recusa_dabb(tx["codigo_retorno"]):
            total_sem_match += 1
            continue

        codigo_dabb = _extrair_codigo_dabb_das_observacoes(conciliacao.observacoes)
        if not codigo_dabb:
            total_sem_match += 1
            continue

        membros_match = {}
        for variante in _variantes_codigo_dabb(codigo_dabb):
            for membro in membros_por_codigo_dabb.get(variante, []):
                membros_match[membro.id] = membro

        if len(membros_match) == 1:
            membro = next(iter(membros_match.values()))
            competencias_inferidas = _inferir_competencias_dabb_por_conciliacao(
                db=db,
                conciliacao=conciliacao,
                membro=membro,
            )
            if competencias_inferidas:
                _baixar_pagamentos_dabb_por_competencias_inferidas(
                    db=db,
                    conciliacao=conciliacao,
                    membro=membro,
                    competencias=competencias_inferidas,
                    user_id=current_user.id,
                    observacao_origem=(
                        f"Baixa reprocessada via codigo DABB ({mes_referencia}) - "
                        f"codigo_dabb {codigo_dabb}"
                    ),
                )
            else:
                _baixar_pagamento_mensalidade_por_conciliacao(
                    db=db,
                    conciliacao=conciliacao,
                    membro=membro,
                    user_id=current_user.id,
                    observacao_origem=(
                        f"Baixa reprocessada via codigo DABB ({mes_referencia}) - "
                        f"codigo_dabb {codigo_dabb}"
                    ),
                )
            total_reprocessados += 1
            detalhes.append({
                "conciliacao_id": conciliacao.id,
                "membro_id": membro.id,
                "membro_nome": membro.nome_completo,
                "codigo_dabb": codigo_dabb,
                "valor": float(conciliacao.valor_extrato or 0),
                "data_extrato": str(conciliacao.data_extrato) if conciliacao.data_extrato else None,
            })
        elif len(membros_match) > 1:
            total_ambiguos += 1
        else:
            total_sem_match += 1

    db.commit()

    return {
        "ok": True,
        "mes_referencia": mes_referencia,
        "total_analisados": total_analisados,
        "total_reprocessados": total_reprocessados,
        "total_sem_match": total_sem_match,
        "total_ambiguos": total_ambiguos,
        "detalhes": detalhes,
    }


@app.post("/api/pagamentos/reparar-dabb-bimestral")
def reparar_pagamentos_dabb_bimestral(
    mes_referencia: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    if not mes_referencia or not re.match(r"^\d{4}-\d{2}$", mes_referencia):
        raise HTTPException(status_code=400, detail="mes_referencia deve estar no formato YYYY-MM")

    membros_por_codigo_dabb = _indexar_membros_por_codigo_dabb(db)
    conciliacoes_dabb = db.query(models.Conciliacao).filter(
        models.Conciliacao.mes_referencia == mes_referencia,
        models.Conciliacao.tipo == "credito",
        models.Conciliacao.observacoes.isnot(None),
        or_(
            models.Conciliacao.observacoes.like("Arquivo DABB%"),
            models.Conciliacao.observacoes.like("Arquivo PDF BB:%")
        )
    ).order_by(models.Conciliacao.data_extrato.asc()).all()

    total_analisados = len(conciliacoes_dabb)
    total_corrigidos = 0
    total_sem_match = 0
    total_ambiguos = 0
    total_sem_necessidade = 0
    detalhes = []

    for conciliacao in conciliacoes_dabb:
        # Só divide baixas antigas concentradas num mês. Já dividida: refazer criaria
        # outra baixa. Sem baixa: reimportar o RET, que pede a data do crédito.
        if (
            _competencias_snapshot_de_observacoes(conciliacao.observacoes)
            or not _conciliacao_tem_baixa(db, conciliacao)
        ):
            total_sem_necessidade += 1
            continue

        codigo_dabb = _extrair_codigo_dabb_das_observacoes(conciliacao.observacoes)
        if not codigo_dabb:
            total_sem_match += 1
            continue

        membros_match = {}
        for variante in _variantes_codigo_dabb(codigo_dabb):
            for membro in membros_por_codigo_dabb.get(variante, []):
                membros_match[membro.id] = membro

        if len(membros_match) > 1:
            total_ambiguos += 1
            continue

        if not membros_match:
            total_sem_match += 1
            continue

        membro = next(iter(membros_match.values()))
        competencias_inferidas = _inferir_competencias_dabb_por_conciliacao(
            db=db,
            conciliacao=conciliacao,
            membro=membro,
        )

        if len(competencias_inferidas) <= 1:
            total_sem_necessidade += 1
            continue

        _baixar_pagamentos_dabb_por_competencias_inferidas(
            db=db,
            conciliacao=conciliacao,
            membro=membro,
            competencias=competencias_inferidas,
            user_id=current_user.id,
            observacao_origem=(
                f"Correcao de baixa DABB por competencias ({mes_referencia}) - "
                f"codigo_dabb {codigo_dabb}"
            ),
        )
        total_corrigidos += 1
        detalhes.append({
            "conciliacao_id": conciliacao.id,
            "membro_id": membro.id,
            "membro_nome": membro.nome_completo,
            "codigo_dabb": codigo_dabb,
            "valor": float(conciliacao.valor_extrato or 0),
            "data_extrato": str(conciliacao.data_extrato) if conciliacao.data_extrato else None,
            "competencias": competencias_inferidas,
        })

    db.commit()
    return {
        "ok": True,
        "mes_referencia": mes_referencia,
        "total_analisados": total_analisados,
        "total_corrigidos": total_corrigidos,
        "total_sem_match": total_sem_match,
        "total_ambiguos": total_ambiguos,
        "total_sem_necessidade": total_sem_necessidade,
        "detalhes": detalhes,
    }


@app.post("/api/pagamentos/reparar-multimes")
def reparar_pagamentos_multimes_existentes(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Localiza pagamentos concentrados em um único mês (ex: R$ 450 em 2026-06) e redistribui pelas competências em aberto."""
    pagamentos_concentrados = db.query(models.Pagamento).filter(
        models.Pagamento.valor_pago >= 70.0,
        models.Pagamento.status_pagamento == "pago"
    ).all()

    total_analisados = len(pagamentos_concentrados)
    total_redistribuidos = 0
    detalhes = []

    for p in pagamentos_concentrados:
        membro = db.query(models.Membro).filter(models.Membro.id == p.membro_id).first()
        if not membro:
            continue

        valor_total = round(float(p.valor_pago or 0), 2)
        valor_mensalidade = _valor_mensalidade_dabb_membro(db, membro, p.mes_referencia)
        qtd_meses = _quantidade_meses_cobertos_pelo_valor(valor_total, valor_mensalidade)

        if qtd_meses <= 1:
            continue

        competencias = _competencias_para_cobrir(db, membro, p.mes_referencia or "2026-01", qtd_meses)
        if len(competencias) <= 1:
            continue

        valores_competencias, excedente = _ratear_valor_dabb_por_competencias(
            valor_total=valor_total,
            competencias=competencias,
            valor_mensalidade=valor_mensalidade,
            taxa_bancaria=0.0
        )

        for idx, comp in enumerate(competencias):
            pag_existente = db.query(models.Pagamento).filter(
                models.Pagamento.membro_id == membro.id,
                models.Pagamento.mes_referencia == comp
            ).order_by(models.Pagamento.updated_at.desc(), models.Pagamento.created_at.desc()).first()

            obs = f"Redistribuição multimeses (R$ {valor_total:.2f} referente a {len(competencias)} meses: {', '.join(competencias)})"
            if excedente > 0:
                obs += f" | Saldo excedente: R$ {excedente:.2f}"

            if pag_existente:
                pag_existente.valor_pago = valores_competencias[idx]
                pag_existente.status_pagamento = "pago"
                pag_existente.data_pagamento = p.data_pagamento
                pag_existente.forma_pagamento = p.forma_pagamento or "transferencia"
                pag_existente.observacoes = ((pag_existente.observacoes + "\n") if pag_existente.observacoes else "") + obs
                pag_existente.updated_at = datetime.utcnow()
                _register_transaction(db, pag_existente, current_user.id)
            else:
                novo_pag = models.Pagamento(
                    id=str(uuid.uuid4()),
                    membro_id=membro.id,
                    valor_pago=valores_competencias[idx],
                    mes_referencia=comp,
                    data_pagamento=p.data_pagamento,
                    status_pagamento="pago",
                    forma_pagamento=p.forma_pagamento or "transferencia",
                    observacoes=obs,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
                db.add(novo_pag)
                db.flush()
                _register_transaction(db, novo_pag, current_user.id)

        total_redistribuidos += 1
        detalhes.append({
            "membro_id": membro.id,
            "membro_nome": membro.nome_completo,
            "valor_total": valor_total,
            "competencias": competencias
        })

    db.commit()
    return {
        "ok": True,
        "total_analisados": total_analisados,
        "total_redistribuidos": total_redistribuidos,
        "detalhes": detalhes
    }


@app.post("/api/pagamentos/pendencias-conciliacao-manual/confirmar")
def confirmar_pendencia_conciliacao_manual(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    conciliacao_id = payload.get("conciliacao_id")
    membro_id = payload.get("membro_id")

    if not conciliacao_id or not membro_id:
        raise HTTPException(status_code=400, detail="conciliacao_id e membro_id são obrigatórios")

    conciliacao = db.query(models.Conciliacao).filter(models.Conciliacao.id == conciliacao_id).first()
    if not conciliacao:
        raise HTTPException(status_code=404, detail="Lançamento de conciliação não encontrado")

    if conciliacao.conciliado:
        raise HTTPException(status_code=400, detail="Este lançamento já está conciliado")

    if conciliacao.tipo != "credito":
        raise HTTPException(status_code=400, detail="Apenas lançamentos de crédito podem dar baixa em mensalidade")

    mes_ref = conciliacao.mes_referencia or (
        conciliacao.data_extrato.strftime("%Y-%m") if conciliacao.data_extrato else None
    )
    if not mes_ref:
        raise HTTPException(status_code=400, detail="Não foi possível identificar o mês de referência")

    membro = db.query(models.Membro).filter(models.Membro.id == membro_id).first()
    if not membro:
        raise HTTPException(status_code=404, detail="Membro não encontrado")

    pagamento = _baixar_pagamento_mensalidade_por_conciliacao(
        db=db,
        conciliacao=conciliacao,
        membro=membro,
        user_id=current_user.id,
        observacao_origem=f"Baixa manual via pendência de conciliação ({mes_ref})",
    )

    db.commit()

    return {
        "ok": True,
        "detail": "Baixa manual realizada com sucesso",
        "conciliacao_id": conciliacao.id,
        "pagamento_id": pagamento.id if pagamento else None,
        "membro_nome": membro.nome_completo if membro else None,
        "mes_referencia": mes_ref
    }


PREFIXO_HISTORICO_SUBSTITUICAO = "Substituiu lançamento anterior"


def _verificar_meses_ja_pagos(
    db: Session, req: schemas.PagamentoCreate, valores: dict[str, float]
) -> dict[str, str]:
    """Impede que um lançamento apague, sem aviso, o dinheiro de um mês já pago.

    Há um único registro por associado+competência; gravar por cima troca valor e
    data, e o recebimento original some do balancete. Se algum mês de `valores`
    já está pago com dados diferentes, recusa com 409, salvo `substituir_pagos`.
    Devolve, por competência, o histórico a manter nas observações."""
    nova_data = req.data_pagamento or date.today()
    conflitos = []
    historicos: dict[str, str] = {}
    existentes = db.query(models.Pagamento).filter(
        models.Pagamento.membro_id == req.membro_id,
        models.Pagamento.mes_referencia.in_(list(valores)),
    ).order_by(models.Pagamento.mes_referencia).all()

    for pag in existentes:
        linhas = [
            linha for linha in (pag.observacoes or "").splitlines()
            if linha.startswith(PREFIXO_HISTORICO_SUBSTITUICAO)
        ]
        valor_atual = round(float(pag.valor_pago or 0), 2)
        igual = (
            (req.status_pagamento or "pago") == "pago"
            and abs(valor_atual - round(float(valores[pag.mes_referencia] or 0), 2)) < 0.01
            and pag.data_pagamento == nova_data
            and pag.data_credito_banco == req.data_credito_banco
        )
        if pag.status_pagamento == "pago" and not igual:
            data_caixa = pag.data_credito_banco or pag.data_pagamento
            conflitos.append({
                "mes_referencia": pag.mes_referencia,
                "valor_pago": valor_atual,
                "data": str(data_caixa) if data_caixa else None,
            })
            data_texto = data_caixa.strftime("%d/%m/%Y") if data_caixa else "sem data"
            linhas.append(f"{PREFIXO_HISTORICO_SUBSTITUICAO}: R$ {valor_atual:.2f} em {data_texto}")
        if linhas:
            historicos[pag.mes_referencia] = "\n".join(linhas)

    if conflitos and not req.substituir_pagos:
        raise HTTPException(status_code=409, detail={
            "codigo": "mes_ja_pago",
            "mensagem": "Há mês já pago neste lançamento. Nada foi gravado.",
            "conflitos": conflitos,
        })
    return historicos


@app.post("/api/pagamentos", response_model=schemas.PagamentoResponse)
def create_pagamento(req: schemas.PagamentoCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    membro = db.query(models.Membro).filter(models.Membro.id == req.membro_id).first()
    if not membro:
        raise HTTPException(status_code=404, detail="Membro não encontrado")

    valor_pago = round(float(req.valor_pago or 0), 2)
    valor_mensalidade = _valor_mensalidade_dabb_membro(db, membro, req.mes_referencia)

    # Meses selecionados explicitamente pelo usuário têm prioridade sobre o
    # cálculo automático (que apenas estima a quantidade a partir do valor).
    competencias_informadas = sorted({c.strip() for c in (req.competencias or []) if c and c.strip()})
    qtd_meses_valor = _quantidade_meses_cobertos_pelo_valor(valor_pago, valor_mensalidade)
    if competencias_informadas:
        competencias = list(competencias_informadas)
        # Cada competência vale a mensalidade da sua época (antes/depois de um
        # reajuste). Quando o valor pago cobre mais meses do que os selecionados,
        # o excedente é distribuído para as demais competências em aberto
        # (atrasados primeiro, depois meses futuros) — nunca empilhado num mês só.
        total_informado = sum(_get_dabb_valor_mensal_padrao_para_mes(db, c) for c in competencias)
        meses_extras = _quantidade_meses_cobertos_pelo_valor(
            round(valor_pago - total_informado, 2), valor_mensalidade
        ) if valor_pago - total_informado >= valor_mensalidade - 2.00 else 0
        qtd_meses_valor = len(competencias) + meses_extras
        if qtd_meses_valor > len(competencias):
            base_mes = competencias[-1] or req.mes_referencia or date.today().strftime("%Y-%m")
            # A lista pode trazer meses em aberto que não foram marcados além dos
            # que cabem no valor: aproveita só `meses_extras` deles.
            extras = [
                c for c in _competencias_para_cobrir(
                    db, membro, base_mes, qtd_meses_valor, incluir_mes_pago=False
                )
                if c not in competencias
            ][:meses_extras]
            competencias = sorted(set(competencias) | set(extras))
    elif qtd_meses_valor > 1:
        competencias = _competencias_para_cobrir(
            db, membro, req.mes_referencia or date.today().strftime("%Y-%m"), qtd_meses_valor,
            incluir_mes_pago=False,
        )
    else:
        competencias = []

    if req.complemento:
        return _gravar_complemento(db, req, membro, competencias_informadas or [req.mes_referencia], valor_pago)

    if competencias:
        valores_competencias, _excedente = _ratear_valor_dabb_por_competencias(
            valor_total=valor_pago,
            competencias=competencias,
            valor_mensalidade=valor_mensalidade,
            taxa_bancaria=0.0,
            valores_mensalidade=[_get_dabb_valor_mensal_padrao_para_mes(db, c) for c in competencias],
        )
        historicos = _verificar_meses_ja_pagos(db, req, dict(zip(competencias, valores_competencias)))
        pagamentos_processados = []

        for idx, competencia in enumerate(competencias):
            pag = db.query(models.Pagamento).filter(
                models.Pagamento.membro_id == req.membro_id,
                models.Pagamento.mes_referencia == competencia
            ).order_by(models.Pagamento.updated_at.desc(), models.Pagamento.created_at.desc()).first()

            obs = req.observacoes or ""
            if len(competencias) > 1:
                obs_multimes = f"Pagamento acumulado de R$ {valor_pago:.2f} referente a {len(competencias)} meses ({', '.join(competencias)})"
                obs = f"{obs}\n{obs_multimes}".strip() if obs else obs_multimes
            if historicos.get(competencia):
                obs = f"{obs}\n{historicos[competencia]}".strip()

            if not pag:
                pag = models.Pagamento(
                    id=str(uuid.uuid4()),
                    membro_id=req.membro_id,
                    valor_pago=valores_competencias[idx],
                    mes_referencia=competencia,
                    data_pagamento=req.data_pagamento or date.today(),
                    data_credito_banco=req.data_credito_banco,
                    status_pagamento=req.status_pagamento or "pago",
                    forma_pagamento=req.forma_pagamento or "dinheiro",
                    comprovante=req.comprovante,
                    observacoes=obs,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
                db.add(pag)
                db.flush()
            else:
                # Corrigindo: o mês passa a ter só este lançamento (some o
                # complemento antigo, senão o valor contaria duas vezes).
                db.query(models.Pagamento).filter(
                    models.Pagamento.membro_id == req.membro_id,
                    models.Pagamento.mes_referencia == competencia,
                    models.Pagamento.id != pag.id,
                ).delete(synchronize_session=False)
                pag.valor_pago = valores_competencias[idx]
                pag.data_pagamento = req.data_pagamento or date.today()
                # Sempre a data informada agora (mesmo vazia): herdar o crédito do
                # lançamento anterior jogaria o valor no mês errado do balancete.
                pag.data_credito_banco = req.data_credito_banco
                pag.status_pagamento = req.status_pagamento or "pago"
                pag.forma_pagamento = req.forma_pagamento or pag.forma_pagamento
                if req.comprovante:
                    pag.comprovante = req.comprovante
                pag.observacoes = obs
                pag.updated_at = datetime.utcnow()

            _register_transaction(db, pag, current_user.id)
            pagamentos_processados.append(pag)

        db.commit()
        return pagamentos_processados[-1]

    historicos = _verificar_meses_ja_pagos(db, req, {req.mes_referencia: valor_pago})

    # Check if payment already exists for 1 single month
    existing = db.query(models.Pagamento).filter(
        models.Pagamento.membro_id == req.membro_id,
        models.Pagamento.mes_referencia == req.mes_referencia
    ).first()
    if existing:
        for k, v in req.dict(exclude_none=True, exclude={"competencias", "substituir_pagos", "complemento"}).items():
            setattr(existing, k, v)
        existing.data_credito_banco = req.data_credito_banco
        if historicos.get(req.mes_referencia):
            existing.observacoes = f"{req.observacoes or ''}\n{historicos[req.mes_referencia]}".strip()
        existing.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(existing)
        _register_transaction(db, existing, current_user.id)
        return existing
    
    p = models.Pagamento(
        id=str(uuid.uuid4()),
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
        **req.dict(exclude={"competencias", "substituir_pagos", "complemento"})
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    _register_transaction(db, p, current_user.id)
    return p


def _gravar_complemento(db: Session, req: schemas.PagamentoCreate, membro: models.Membro,
                        competencias: list[str], valor_pago: float) -> models.Pagamento:
    """Outro depósito para mês(es) que já podem ter pagamento: cria lançamentos
    novos, com a própria data, sem tocar nos existentes."""
    if (req.status_pagamento or "pago") != "pago" or valor_pago <= 0:
        raise HTTPException(status_code=400, detail="Complemento precisa de valor pago maior que zero")
    competencias = sorted(set(competencias))
    valores, _ = _ratear_valor_dabb_por_competencias(
        valor_total=valor_pago,
        competencias=competencias,
        valor_mensalidade=_valor_mensalidade_dabb_membro(db, membro, competencias[0]),
        taxa_bancaria=0.0,
        valores_mensalidade=[_get_dabb_valor_mensal_padrao_para_mes(db, c) for c in competencias],
    )
    nota = f"Complemento (outro depósito) de R$ {valor_pago:.2f}"
    if len(competencias) > 1:
        nota += f" referente a {len(competencias)} meses ({', '.join(competencias)})"
    obs = f"{req.observacoes}\n{nota}".strip() if req.observacoes else nota
    agora = datetime.utcnow()
    criados = []
    for competencia, valor in zip(competencias, valores):
        pag = models.Pagamento(
            id=str(uuid.uuid4()),
            membro_id=req.membro_id,
            valor_pago=valor,
            mes_referencia=competencia,
            data_pagamento=req.data_pagamento or date.today(),
            data_credito_banco=req.data_credito_banco,
            status_pagamento="pago",
            forma_pagamento=req.forma_pagamento or "dinheiro",
            comprovante=req.comprovante,
            observacoes=obs,
            created_at=agora,
            updated_at=agora,
        )
        db.add(pag)
        criados.append(pag)
    db.commit()
    db.refresh(criados[-1])
    return criados[-1]


def _register_transaction(db, pagamento, user_id):
    m = db.query(models.Membro).filter(models.Membro.id == pagamento.membro_id).first()
    nome = m.nome_completo if m else "Membro"
    # Check if transaction exists for this pagamento
    existing = db.query(models.Transacao).filter(
        models.Transacao.origem == "mensalidade",
        models.Transacao.membro_id == pagamento.membro_id,
        cast(models.Transacao.categoria, String).ilike(f"%{pagamento.mes_referencia}%")
    ).first()
    # Regime de caixa: a transação entra na data em que o dinheiro caiu no banco
    # (data_credito_banco); sem ela, usa a data em que o associado pagou.
    data_caixa = pagamento.data_credito_banco or pagamento.data_pagamento or date.today()
    if not existing:
        t = models.Transacao(
            id=str(uuid.uuid4()),
            user_id=user_id,
            descricao=f"Mensalidade {nome} - {pagamento.mes_referencia}",
            valor=pagamento.valor_pago,
            tipo="entrada",
            categoria=f"Mensalidade {pagamento.mes_referencia}",
            data_transacao=data_caixa,
            origem="mensalidade",
            membro_id=pagamento.membro_id,
            created_at=datetime.utcnow()
        )
        db.add(t)
        db.commit()
    else:
        existing.user_id = user_id
        existing.descricao = f"Mensalidade {nome} - {pagamento.mes_referencia}"
        existing.valor = pagamento.valor_pago
        existing.tipo = "entrada"
        existing.categoria = f"Mensalidade {pagamento.mes_referencia}"
        existing.data_transacao = data_caixa
        existing.origem = "mensalidade"
        existing.membro_id = pagamento.membro_id
        existing.updated_at = datetime.utcnow()
        db.commit()


def _delete_transacoes_despesa_por_payload(db: Session, payload: dict):
    transacoes = db.query(models.Transacao).filter(
        models.Transacao.tipo == "saida",
        models.Transacao.descricao == payload.get("descricao"),
        models.Transacao.categoria == payload.get("categoria"),
        models.Transacao.data_transacao == payload.get("data_despesa"),
        models.Transacao.valor == payload.get("valor"),
        models.Transacao.origem == "despesa"
    ).all()
    for t in transacoes:
        db.delete(t)


def _sync_transacao_despesa(db: Session, despesa, user_id: str):
    transacoes = db.query(models.Transacao).filter(
        models.Transacao.tipo == "saida",
        models.Transacao.descricao == despesa.descricao,
        models.Transacao.categoria == despesa.categoria,
        models.Transacao.data_transacao == despesa.data_despesa,
        models.Transacao.valor == despesa.valor,
        models.Transacao.origem == "despesa"
    ).all()

    if transacoes:
        principal = transacoes[0]
        principal.user_id = user_id
        principal.descricao = despesa.descricao
        principal.valor = despesa.valor
        principal.tipo = "saida"
        principal.categoria = despesa.categoria
        principal.data_transacao = despesa.data_despesa
        principal.origem = "despesa"
        principal.updated_at = datetime.utcnow()
        for duplicada in transacoes[1:]:
            db.delete(duplicada)
        return

    db.add(models.Transacao(
        id=str(uuid.uuid4()),
        user_id=user_id,
        descricao=despesa.descricao,
        valor=despesa.valor,
        tipo="saida",
        categoria=despesa.categoria,
        data_transacao=despesa.data_despesa,
        origem="despesa",
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow()
    ))


def _delete_transacoes_outra_renda_por_payload(db: Session, payload: dict):
    origens_possiveis = ["outra_renda"]
    if payload.get("categoria"):
        origens_possiveis.append(payload["categoria"])

    transacoes = db.query(models.Transacao).filter(
        models.Transacao.tipo == "entrada",
        models.Transacao.descricao == payload.get("descricao"),
        models.Transacao.categoria == payload.get("categoria"),
        models.Transacao.data_transacao == payload.get("data_recebimento"),
        models.Transacao.valor == payload.get("valor"),
        models.Transacao.origem.in_(origens_possiveis)
    ).all()
    for t in transacoes:
        db.delete(t)


def _sync_transacao_outra_renda(db: Session, renda, user_id: str):
    origens_possiveis = ["outra_renda"]
    if renda.categoria:
        origens_possiveis.append(renda.categoria)

    transacoes = db.query(models.Transacao).filter(
        models.Transacao.tipo == "entrada",
        models.Transacao.descricao == renda.descricao,
        models.Transacao.categoria == renda.categoria,
        models.Transacao.data_transacao == renda.data_recebimento,
        models.Transacao.valor == renda.valor,
        models.Transacao.origem.in_(origens_possiveis)
    ).all()

    if transacoes:
        principal = transacoes[0]
        principal.user_id = user_id
        principal.descricao = renda.descricao
        principal.valor = renda.valor
        principal.tipo = "entrada"
        principal.categoria = renda.categoria
        principal.data_transacao = renda.data_recebimento
        principal.origem = "outra_renda"
        principal.updated_at = datetime.utcnow()
        for duplicada in transacoes[1:]:
            db.delete(duplicada)
        return

    db.add(models.Transacao(
        id=str(uuid.uuid4()),
        user_id=user_id,
        descricao=renda.descricao,
        valor=renda.valor,
        tipo="entrada",
        categoria=renda.categoria,
        data_transacao=renda.data_recebimento,
        origem="outra_renda",
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow()
    ))

@app.put("/api/pagamentos/{pagamento_id}", response_model=schemas.PagamentoResponse)
def update_pagamento(pagamento_id: str, req: schemas.PagamentoUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    p = db.query(models.Pagamento).filter(models.Pagamento.id == pagamento_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Pagamento não encontrado")
    for k, v in req.dict(exclude_none=True).items():
        setattr(p, k, v)
    p.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(p)
    return p

@app.delete("/api/pagamentos/{pagamento_id}")
def delete_pagamento(pagamento_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    p = db.query(models.Pagamento).filter(models.Pagamento.id == pagamento_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Pagamento não encontrado")
    db.delete(p)
    db.commit()
    return {"ok": True}


def _get_conta_or_400(db: Session, conta_id: Optional[str], tipo: str) -> models.PlanoConta:
    if not conta_id:
        raise HTTPException(status_code=400, detail="Selecione uma conta")

    conta = db.query(models.PlanoConta).filter(models.PlanoConta.id == conta_id).first()
    if not conta:
        raise HTTPException(status_code=400, detail="Conta não encontrada")

    if (conta.tipo or "").lower() != (tipo or "").lower():
        raise HTTPException(status_code=400, detail=f"Conta inválida para {tipo}")

    if conta.ativo is False:
        raise HTTPException(status_code=400, detail="Conta inativa")

    return conta


@app.get("/api/contas", response_model=List[schemas.PlanoContaResponse])
def list_contas(
    tipo: Optional[str] = None,
    apenas_ativas: bool = True,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.PlanoConta)
    if tipo:
        q = q.filter(models.PlanoConta.tipo == tipo)
    if apenas_ativas:
        q = q.filter(models.PlanoConta.ativo == True)
    return q.order_by(models.PlanoConta.ordem.asc(), models.PlanoConta.codigo.asc()).all()


def _validar_tipo_conta(tipo: Optional[str]) -> str:
    tipo_norm = unicodedata.normalize("NFKD", (tipo or "")).encode("ascii", "ignore").decode().strip().lower()
    if tipo_norm in {"entrada", "entradas"}:
        return "entrada"
    if tipo_norm in {"saida", "saidas"}:
        return "saida"
    if tipo_norm not in {"entrada", "saida"}:
        raise HTTPException(status_code=400, detail="Tipo da conta deve ser 'entrada' ou 'saida'")
    return tipo_norm


def _ordenar_codigo_conta(codigo: Optional[str]):
    valor = (codigo or "").strip()
    if not valor:
        return (9999,)

    out = []
    for parte in valor.split("."):
        try:
            out.append(int(parte))
        except Exception:
            out.append(9999)
    return tuple(out)


@app.post("/api/contas", response_model=schemas.PlanoContaResponse)
def create_conta(req: schemas.PlanoContaCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    codigo = (req.codigo or "").strip()
    if not codigo:
        raise HTTPException(status_code=400, detail="Código é obrigatório")

    nome = (req.nome or "").strip()
    if not nome:
        raise HTTPException(status_code=400, detail="Nome é obrigatório")

    tipo = _validar_tipo_conta(req.tipo)
    existe_codigo = db.query(models.PlanoConta).filter(
        models.PlanoConta.codigo == codigo, models.PlanoConta.tipo == tipo
    ).first()
    if existe_codigo:
        raise HTTPException(status_code=400, detail=f"Já existe uma conta de {tipo} com este código")

    conta = models.PlanoConta(
        id=str(uuid.uuid4()),
        codigo=codigo,
        nome=nome,
        tipo=tipo,
        ordem=req.ordem or 0,
        ativo=True if req.ativo is None else bool(req.ativo),
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(conta)
    db.commit()
    db.refresh(conta)
    return conta


@app.put("/api/contas/{conta_id}", response_model=schemas.PlanoContaResponse)
def update_conta(conta_id: str, req: schemas.PlanoContaUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    conta = db.query(models.PlanoConta).filter(models.PlanoConta.id == conta_id).first()
    if not conta:
        raise HTTPException(status_code=404, detail="Conta não encontrada")

    novo_codigo = conta.codigo
    if req.codigo is not None:
        novo_codigo = req.codigo.strip()
        if not novo_codigo:
            raise HTTPException(status_code=400, detail="Código é obrigatório")
    novo_tipo = _validar_tipo_conta(req.tipo) if req.tipo is not None else conta.tipo
    existe_codigo = db.query(models.PlanoConta).filter(
        models.PlanoConta.codigo == novo_codigo,
        models.PlanoConta.tipo == novo_tipo,
        models.PlanoConta.id != conta_id
    ).first()
    if existe_codigo:
        raise HTTPException(status_code=400, detail=f"Já existe uma conta de {novo_tipo} com este código")
    conta.codigo = novo_codigo

    if req.nome is not None:
        novo_nome = req.nome.strip()
        if not novo_nome:
            raise HTTPException(status_code=400, detail="Nome é obrigatório")
        conta.nome = novo_nome

    conta.tipo = novo_tipo

    if req.ordem is not None:
        conta.ordem = req.ordem

    if req.ativo is not None:
        conta.ativo = bool(req.ativo)

    conta.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(conta)
    return conta


@app.delete("/api/contas/{conta_id}")
def delete_conta(conta_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    conta = db.query(models.PlanoConta).filter(models.PlanoConta.id == conta_id).first()
    if not conta:
        raise HTTPException(status_code=404, detail="Conta não encontrada")

    despesas_vinculadas = db.query(models.Despesa).filter(models.Despesa.conta_id == conta_id).count()
    rendas_vinculadas = db.query(models.OutraRenda).filter(models.OutraRenda.conta_id == conta_id).count()
    if despesas_vinculadas > 0 or rendas_vinculadas > 0:
        raise HTTPException(
            status_code=400,
            detail="Conta já possui lançamentos vinculados. Inative a conta em vez de excluir."
        )

    db.delete(conta)
    db.commit()
    return {"ok": True}


def _validar_ano_mes_previsao(ano: int, mes: int):
    if ano < 2000 or ano > 2100:
        raise HTTPException(status_code=400, detail="Ano inválido")
    if mes < 1 or mes > 12:
        raise HTTPException(status_code=400, detail="Mês inválido")


def _acao_previsao_orcamentaria(tipo: str, valor_previsto: float, valor_realizado: float, desvio: float) -> tuple[str, str]:
    tipo_norm = (tipo or "saida").strip().lower()
    previsto = round(float(valor_previsto or 0), 2)
    realizado = round(float(valor_realizado or 0), 2)
    diferenca = round(float(desvio or 0), 2)

    if previsto <= 0 and realizado <= 0:
        return ("sem_movimento", "Sem ação imediata; acompanhar a conta neste mês.")

    if previsto <= 0 < realizado:
        if tipo_norm == "entrada":
            return ("sem_previsao", "Classificar a receita e incluir previsão para os próximos meses.")
        return ("sem_previsao", "Registrar orçamento para a conta ou justificar a despesa extraordinária.")

    percentual_desvio = abs(diferenca) / previsto if previsto > 0 else 0

    if tipo_norm == "entrada":
        if realizado < previsto and percentual_desvio >= 0.1:
            return ("abaixo_do_previsto", "Reforçar cobrança e captação para recuperar a meta do mês.")
        if realizado > previsto and percentual_desvio >= 0.1:
            return ("acima_do_previsto", "Revisar a meta e direcionar o excedente para reserva ou investimento.")
        return ("no_previsto", "Manter o acompanhamento da arrecadação conforme planejado.")

    if realizado > previsto and percentual_desvio >= 0.1:
        return ("acima_do_previsto", "Conter gasto, revisar fornecedor ou solicitar suplementação orçamentária.")
    if realizado < previsto and percentual_desvio >= 0.1:
        return ("abaixo_do_previsto", "Reprogramar a verba disponível ou antecipar despesas pendentes.")
    return ("no_previsto", "Execução dentro do esperado; manter monitoramento.")


def _gerar_analise_previsao_orcamentaria(
    db: Session,
    ano: int,
    mes: int,
    tipo: Optional[str] = None,
):
    _validar_ano_mes_previsao(ano, mes)
    tipo_norm = (tipo or "").strip().lower() or None
    mes_ref = f"{ano}-{mes:02d}"

    q_contas = db.query(models.PlanoConta)
    if tipo_norm in {"entrada", "saida"}:
        q_contas = q_contas.filter(models.PlanoConta.tipo == tipo_norm)
    contas = q_contas.order_by(models.PlanoConta.ordem.asc(), models.PlanoConta.codigo.asc()).all()

    previsoes = db.query(models.PrevisaoOrcamentaria).filter(
        models.PrevisaoOrcamentaria.ano == ano,
        models.PrevisaoOrcamentaria.mes == mes,
    ).all()
    previsao_por_conta = {p.conta_id: p for p in previsoes}

    realizado_entradas = defaultdict(float)
    for pagamento in _pagamentos_recebidos_no_mes(db, mes_ref):
        if pagamento.valor_pago:
            realizado_entradas[CODIGO_CONTA_MENSALIDADES] += float(pagamento.valor_pago)

    for renda in db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_ref).all():
        codigo = (renda.conta_codigo or CODIGO_CONTA_OUTRAS_ARRECADACOES).strip()
        realizado_entradas[codigo] += float(renda.valor or 0)

    realizado_saidas = defaultdict(float)
    for despesa in db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_ref).all():
        codigo = (despesa.conta_codigo or "2.99").strip()
        realizado_saidas[codigo] += float(despesa.valor or 0)

    itens = []
    total_previsto = 0.0
    total_realizado = 0.0
    total_alertas = 0
    total_sem_previsao = 0

    for conta in contas:
        previsao = previsao_por_conta.get(conta.id)
        valor_previsto = round(float(previsao.valor_previsto or 0), 2) if previsao else 0.0
        if (conta.tipo or "saida") == "entrada":
            valor_realizado = round(float(realizado_entradas.get((conta.codigo or "").strip(), 0)), 2)
        else:
            valor_realizado = round(float(realizado_saidas.get((conta.codigo or "").strip(), 0)), 2)

        desvio = round(valor_realizado - valor_previsto, 2)
        percentual_execucao = round((valor_realizado / valor_previsto) * 100, 2) if valor_previsto > 0 else None
        status, acao_recomendada = _acao_previsao_orcamentaria(conta.tipo or "saida", valor_previsto, valor_realizado, desvio)

        if status in {"acima_do_previsto", "abaixo_do_previsto", "sem_previsao"}:
            total_alertas += 1
        if status == "sem_previsao":
            total_sem_previsao += 1

        total_previsto += valor_previsto
        total_realizado += valor_realizado

        itens.append({
            "conta_id": conta.id,
            "conta_codigo": conta.codigo,
            "conta_nome": conta.nome,
            "tipo": conta.tipo,
            "ano": ano,
            "mes": mes,
            "valor_previsto": valor_previsto,
            "valor_realizado": valor_realizado,
            "desvio": desvio,
            "percentual_execucao": percentual_execucao,
            "status": status,
            "acao_recomendada": acao_recomendada,
            "observacoes": previsao.observacoes if previsao else None,
        })

    itens.sort(key=lambda item: ((item.get("conta_codigo") or ""), (item.get("conta_nome") or "").lower()))

    return {
        "resumo": {
            "ano": ano,
            "mes": mes,
            "tipo": tipo_norm,
            "total_previsto": round(total_previsto, 2),
            "total_realizado": round(total_realizado, 2),
            "total_desvio": round(total_realizado - total_previsto, 2),
            "quantidade_itens": len(itens),
            "quantidade_alertas": total_alertas,
            "quantidade_sem_previsao": total_sem_previsao,
        },
        "itens": itens,
    }


@app.get("/api/previsoes-orcamentarias", response_model=List[schemas.PrevisaoOrcamentariaResponse])
def list_previsoes_orcamentarias(
    ano: int,
    mes: Optional[int] = None,
    tipo: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    if mes is not None:
        _validar_ano_mes_previsao(ano, mes)
    else:
        _validar_ano_mes_previsao(ano, 1)

    q = db.query(models.PrevisaoOrcamentaria)
    q = q.filter(models.PrevisaoOrcamentaria.ano == ano)
    if mes is not None:
        q = q.filter(models.PrevisaoOrcamentaria.mes == mes)

    previsoes = q.order_by(models.PrevisaoOrcamentaria.mes.asc()).all()
    conta_ids = [p.conta_id for p in previsoes]
    contas = {
        c.id: c for c in db.query(models.PlanoConta).filter(models.PlanoConta.id.in_(conta_ids)).all()
    } if conta_ids else {}

    result = []
    for p in previsoes:
        conta = contas.get(p.conta_id)
        if tipo and conta and (conta.tipo or "").lower() != tipo.lower():
            continue
        result.append({
            "id": p.id,
            "conta_id": p.conta_id,
            "conta_codigo": conta.codigo if conta else None,
            "conta_nome": conta.nome if conta else None,
            "ano": p.ano,
            "mes": p.mes,
            "valor_previsto": float(p.valor_previsto or 0),
            "observacoes": p.observacoes,
            "created_at": p.created_at,
        })
    return result


@app.get("/api/previsoes-orcamentarias/analise", response_model=schemas.PrevisaoOrcamentariaAnaliseResponse)
def analisar_previsoes_orcamentarias(
    ano: int,
    mes: int,
    tipo: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    return _gerar_analise_previsao_orcamentaria(db, ano, mes, tipo)


@app.post("/api/previsoes-orcamentarias", response_model=schemas.PrevisaoOrcamentariaResponse)
def create_previsao_orcamentaria(
    req: schemas.PrevisaoOrcamentariaCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    _validar_ano_mes_previsao(req.ano, req.mes)
    conta = db.query(models.PlanoConta).filter(models.PlanoConta.id == req.conta_id).first()
    if not conta:
        raise HTTPException(status_code=400, detail="Conta não encontrada")

    existente = db.query(models.PrevisaoOrcamentaria).filter(
        models.PrevisaoOrcamentaria.conta_id == req.conta_id,
        models.PrevisaoOrcamentaria.ano == req.ano,
        models.PrevisaoOrcamentaria.mes == req.mes,
    ).first()
    if existente:
        raise HTTPException(status_code=400, detail="Já existe previsão para esta conta no período")

    previsao = models.PrevisaoOrcamentaria(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        conta_id=req.conta_id,
        ano=req.ano,
        mes=req.mes,
        valor_previsto=float(req.valor_previsto or 0),
        observacoes=req.observacoes,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(previsao)
    db.commit()
    db.refresh(previsao)
    return {
        "id": previsao.id,
        "conta_id": previsao.conta_id,
        "conta_codigo": conta.codigo,
        "conta_nome": conta.nome,
        "ano": previsao.ano,
        "mes": previsao.mes,
        "valor_previsto": float(previsao.valor_previsto or 0),
        "observacoes": previsao.observacoes,
        "created_at": previsao.created_at,
    }


@app.put("/api/previsoes-orcamentarias/{previsao_id}", response_model=schemas.PrevisaoOrcamentariaResponse)
def update_previsao_orcamentaria(
    previsao_id: str,
    req: schemas.PrevisaoOrcamentariaUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    previsao = db.query(models.PrevisaoOrcamentaria).filter(models.PrevisaoOrcamentaria.id == previsao_id).first()
    if not previsao:
        raise HTTPException(status_code=404, detail="Previsão não encontrada")

    if req.valor_previsto is not None:
        previsao.valor_previsto = float(req.valor_previsto)
    if req.observacoes is not None:
        previsao.observacoes = req.observacoes
    previsao.updated_at = datetime.utcnow()

    db.commit()
    db.refresh(previsao)

    conta = db.query(models.PlanoConta).filter(models.PlanoConta.id == previsao.conta_id).first()
    return {
        "id": previsao.id,
        "conta_id": previsao.conta_id,
        "conta_codigo": conta.codigo if conta else None,
        "conta_nome": conta.nome if conta else None,
        "ano": previsao.ano,
        "mes": previsao.mes,
        "valor_previsto": float(previsao.valor_previsto or 0),
        "observacoes": previsao.observacoes,
        "created_at": previsao.created_at,
    }


@app.delete("/api/previsoes-orcamentarias/{previsao_id}")
def delete_previsao_orcamentaria(
    previsao_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    previsao = db.query(models.PrevisaoOrcamentaria).filter(models.PrevisaoOrcamentaria.id == previsao_id).first()
    if not previsao:
        raise HTTPException(status_code=404, detail="Previsão não encontrada")
    db.delete(previsao)
    db.commit()
    return {"ok": True}


@app.post("/api/previsoes-orcamentarias/upsert-lote")
def upsert_previsao_orcamentaria_lote(
    itens: List[schemas.PrevisaoOrcamentariaUpsertItem],
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    atualizados = 0
    criados = 0

    for item in itens:
        _validar_ano_mes_previsao(item.ano, item.mes)
        conta = db.query(models.PlanoConta).filter(models.PlanoConta.id == item.conta_id).first()
        if not conta:
            continue

        previsao = db.query(models.PrevisaoOrcamentaria).filter(
            models.PrevisaoOrcamentaria.conta_id == item.conta_id,
            models.PrevisaoOrcamentaria.ano == item.ano,
            models.PrevisaoOrcamentaria.mes == item.mes,
        ).first()

        if previsao:
            previsao.valor_previsto = float(item.valor_previsto or 0)
            previsao.observacoes = item.observacoes
            previsao.updated_at = datetime.utcnow()
            atualizados += 1
        else:
            db.add(models.PrevisaoOrcamentaria(
                id=str(uuid.uuid4()),
                user_id=current_user.id,
                conta_id=item.conta_id,
                ano=item.ano,
                mes=item.mes,
                valor_previsto=float(item.valor_previsto or 0),
                observacoes=item.observacoes,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            ))
            criados += 1

    db.commit()
    return {"ok": True, "criados": criados, "atualizados": atualizados}


@app.get("/api/previsoes-orcamentarias-anuais", response_model=List[schemas.PrevisaoOrcamentariaAnualResponse])
def list_previsoes_orcamentarias_anuais(
    ano: int,
    tipo: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    _validar_ano_mes_previsao(ano, 1)

    q = db.query(models.PrevisaoOrcamentariaAnual)
    q = q.filter(models.PrevisaoOrcamentariaAnual.ano == ano)
    previsoes = q.all()

    conta_ids = [p.conta_id for p in previsoes]
    contas = {
        c.id: c for c in db.query(models.PlanoConta).filter(models.PlanoConta.id.in_(conta_ids)).all()
    } if conta_ids else {}

    result = []
    for p in previsoes:
        conta = contas.get(p.conta_id)
        if tipo and conta and (conta.tipo or "").lower() != tipo.lower():
            continue
        result.append({
            "id": p.id,
            "conta_id": p.conta_id,
            "conta_codigo": conta.codigo if conta else None,
            "conta_nome": conta.nome if conta else None,
            "ano": p.ano,
            "valor_previsto_anual": float(p.valor_previsto_anual or 0),
            "observacoes": p.observacoes,
            "created_at": p.created_at,
        })
    return result


@app.post("/api/previsoes-orcamentarias-anuais/upsert-lote")
def upsert_previsao_orcamentaria_anual_lote(
    itens: List[schemas.PrevisaoOrcamentariaAnualUpsertItem],
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    atualizados = 0
    criados = 0
    removidos = 0

    for item in itens:
        _validar_ano_mes_previsao(item.ano, 1)
        conta = db.query(models.PlanoConta).filter(models.PlanoConta.id == item.conta_id).first()
        if not conta:
            continue

        previsao = db.query(models.PrevisaoOrcamentariaAnual).filter(
            models.PrevisaoOrcamentariaAnual.conta_id == item.conta_id,
            models.PrevisaoOrcamentariaAnual.ano == item.ano,
        ).first()

        valor = float(item.valor_previsto_anual or 0)
        if valor == 0 and previsao:
            db.delete(previsao)
            removidos += 1
            continue
        if valor == 0:
            continue

        if previsao:
            previsao.valor_previsto_anual = valor
            previsao.observacoes = item.observacoes
            previsao.updated_at = datetime.utcnow()
            atualizados += 1
        else:
            db.add(models.PrevisaoOrcamentariaAnual(
                id=str(uuid.uuid4()),
                user_id=current_user.id,
                conta_id=item.conta_id,
                ano=item.ano,
                valor_previsto_anual=valor,
                observacoes=item.observacoes,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            ))
            criados += 1

    db.commit()
    return {"ok": True, "criados": criados, "atualizados": atualizados, "removidos": removidos}


# ════════════════════════════════════════════════════════════════════════════════
# DESPESAS
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/despesas", response_model=List[schemas.DespesaResponse])
def list_despesas(
    mes_referencia: Optional[str] = None,
    categoria: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.Despesa)
    if mes_referencia:
        q = q.filter(models.Despesa.mes_referencia == mes_referencia)
    if categoria:
        q = q.filter(models.Despesa.categoria == categoria)
    return q.order_by(models.Despesa.data_despesa.desc()).all()

@app.post("/api/despesas", response_model=schemas.DespesaResponse)
def create_despesa(req: schemas.DespesaCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    mes_ref = req.mes_referencia or req.data_despesa.strftime("%Y-%m")
    descricao = (req.descricao or "").strip()
    conta = _get_conta_or_400(db, req.conta_id, "saida")
    categoria = (req.categoria or conta.nome or "Outros").strip()
    d = models.Despesa(id=str(uuid.uuid4()), user_id=current_user.id, mes_referencia=mes_ref,
                        created_at=datetime.utcnow(), **req.dict(exclude={"mes_referencia", "descricao", "categoria", "conta_id"}),
                        descricao=descricao, categoria=categoria,
                        conta_id=conta.id, conta_codigo=conta.codigo, conta_nome=conta.nome)
    d.mes_referencia = mes_ref
    db.add(d)
    _sync_transacao_despesa(db, d, current_user.id)
    db.commit()
    db.refresh(d)
    return d

@app.put("/api/despesas/{despesa_id}", response_model=schemas.DespesaResponse)
def update_despesa(despesa_id: str, req: schemas.DespesaUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    d = db.query(models.Despesa).filter(models.Despesa.id == despesa_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Despesa não encontrada")
    payload_antigo = {
        "descricao": d.descricao,
        "categoria": d.categoria,
        "data_despesa": d.data_despesa,
        "valor": d.valor,
    }
    for k, v in req.dict(exclude_none=True).items():
        if k == "conta_id":
            continue
        if k == "descricao" and isinstance(v, str):
            v = v.strip()
        setattr(d, k, v)

    if req.conta_id is not None:
        conta = _get_conta_or_400(db, req.conta_id, "saida")
        d.conta_id = conta.id
        d.conta_codigo = conta.codigo
        d.conta_nome = conta.nome
        if not d.categoria:
            d.categoria = conta.nome

    if d.conta_id is None:
        raise HTTPException(status_code=400, detail="Selecione uma conta")

    if not d.categoria:
        d.categoria = d.conta_nome or "Outros"

    _delete_transacoes_despesa_por_payload(db, payload_antigo)
    _sync_transacao_despesa(db, d, current_user.id)
    db.commit()
    db.refresh(d)
    return d

@app.delete("/api/despesas/{despesa_id}")
def delete_despesa(despesa_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    d = db.query(models.Despesa).filter(models.Despesa.id == despesa_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Despesa não encontrada")
    _delete_transacoes_despesa_por_payload(db, {
        "descricao": d.descricao,
        "categoria": d.categoria,
        "data_despesa": d.data_despesa,
        "valor": d.valor,
    })
    db.delete(d)
    db.commit()
    return {"ok": True}


# ════════════════════════════════════════════════════════════════════════════════
# OUTRAS RENDAS
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/outras-rendas", response_model=List[schemas.OutraRendaResponse])
def list_outras_rendas(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.OutraRenda)
    if mes_referencia:
        q = q.filter(models.OutraRenda.mes_referencia == mes_referencia)
    return q.order_by(models.OutraRenda.data_recebimento.desc()).all()

@app.post("/api/outras-rendas", response_model=schemas.OutraRendaResponse)
def create_outra_renda(req: schemas.OutraRendaCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    mes_ref = req.mes_referencia or req.data_recebimento.strftime("%Y-%m")
    conta = _get_conta_or_400(db, req.conta_id, "entrada")
    categoria = (req.categoria or conta.nome or "Outros").strip()
    r = models.OutraRenda(id=str(uuid.uuid4()), user_id=current_user.id, mes_referencia=mes_ref,
                           created_at=datetime.utcnow(), **req.dict(exclude={"mes_referencia", "categoria", "conta_id"}),
                           categoria=categoria,
                           conta_id=conta.id, conta_codigo=conta.codigo, conta_nome=conta.nome)
    r.mes_referencia = mes_ref
    db.add(r)
    _sync_transacao_outra_renda(db, r, current_user.id)
    db.commit()
    db.refresh(r)
    return r

@app.put("/api/outras-rendas/{renda_id}", response_model=schemas.OutraRendaResponse)
def update_outra_renda(renda_id: str, req: schemas.OutraRendaUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    r = db.query(models.OutraRenda).filter(models.OutraRenda.id == renda_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Renda não encontrada")
    payload_antigo = {
        "descricao": r.descricao,
        "categoria": r.categoria,
        "data_recebimento": r.data_recebimento,
        "valor": r.valor,
    }
    for k, v in req.dict(exclude_none=True).items():
        if k == "conta_id":
            continue
        setattr(r, k, v)

    if req.conta_id is not None:
        conta = _get_conta_or_400(db, req.conta_id, "entrada")
        r.conta_id = conta.id
        r.conta_codigo = conta.codigo
        r.conta_nome = conta.nome
        if not r.categoria:
            r.categoria = conta.nome

    if r.conta_id is None:
        raise HTTPException(status_code=400, detail="Selecione uma conta")

    if not r.categoria:
        r.categoria = r.conta_nome or "Outros"

    _delete_transacoes_outra_renda_por_payload(db, payload_antigo)
    _sync_transacao_outra_renda(db, r, current_user.id)
    db.commit()
    db.refresh(r)
    return r

@app.delete("/api/outras-rendas/{renda_id}")
def delete_outra_renda(renda_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    r = db.query(models.OutraRenda).filter(models.OutraRenda.id == renda_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Renda não encontrada")
    _delete_transacoes_outra_renda_por_payload(db, {
        "descricao": r.descricao,
        "categoria": r.categoria,
        "data_recebimento": r.data_recebimento,
        "valor": r.valor,
    })
    db.delete(r)
    db.commit()
    return {"ok": True}


# ════════════════════════════════════════════════════════════════════════════════
# APLICAÇÕES FINANCEIRAS
# ════════════════════════════════════════════════════════════════════════════════
def _calc_saldo_atual_aplicacao(
    saldo_anterior: Optional[float],
    aplicacoes: Optional[float],
    rendimento_bruto: Optional[float],
    impostos: Optional[float],
    resgate: Optional[float]
) -> float:
    saldo_anterior = float(saldo_anterior or 0)
    aplicacoes = float(aplicacoes or 0)
    rendimento_bruto = float(rendimento_bruto or 0)
    impostos = float(impostos or 0)
    resgate = float(resgate or 0)
    return round(saldo_anterior + aplicacoes + rendimento_bruto - impostos - resgate, 2)


def _calc_impostos_aplicacao(imposto_renda: Optional[float], iof: Optional[float], impostos: Optional[float]) -> float:
    total_detalhado = float(imposto_renda or 0) + float(iof or 0)
    if abs(total_detalhado) > 0.000001:
        return round(total_detalhado, 2)
    return round(float(impostos or 0), 2)


def _calc_rendimento_liquido_aplicacao(rendimento_bruto: Optional[float], impostos: Optional[float], rendimento_liquido: Optional[float]) -> float:
    if rendimento_liquido is not None and abs(float(rendimento_liquido or 0)) > 0.000001:
        return round(float(rendimento_liquido or 0), 2)
    return round(float(rendimento_bruto or 0) - float(impostos or 0), 2)


MESES_PT_BR = {
    "JANEIRO": "01",
    "FEVEREIRO": "02",
    "MARCO": "03",
    "MARÇO": "03",
    "ABRIL": "04",
    "MAIO": "05",
    "JUNHO": "06",
    "JULHO": "07",
    "AGOSTO": "08",
    "SETEMBRO": "09",
    "OUTUBRO": "10",
    "NOVEMBRO": "11",
    "DEZEMBRO": "12",
}


def _normalizar_texto_pdf(texto: str) -> str:
    return re.sub(r"\s+", " ", (texto or "")).strip()


def _valor_brl_para_float(valor: Optional[str]) -> float:
    bruto = str(valor or "").strip()
    if not bruto:
        return 0.0
    bruto = bruto.replace(".", "").replace(",", ".")
    try:
        return round(float(bruto), 2)
    except Exception:
        return 0.0


def _parse_data_br(data_str: Optional[str]) -> Optional[date]:
    texto = str(data_str or "").strip()
    if not texto:
        return None
    try:
        return datetime.strptime(texto, "%d/%m/%Y").date()
    except Exception:
        return None


def _extrair_texto_pdf_investimento(file_path: Path) -> str:
    if PdfReader is None:
        raise HTTPException(
            status_code=500,
            detail="Leitura de PDF indisponível no servidor. Instale a dependência 'pypdf'."
        )

    try:
        reader = PdfReader(str(file_path))
        paginas = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Não foi possível ler o PDF enviado: {str(exc)}")

    texto = "\n".join(paginas).strip()
    if not texto:
        raise HTTPException(status_code=400, detail="O PDF não possui texto legível. Pode ser um arquivo escaneado.")
    return texto


def _find_existing_aplicacao_importada(
    db: Session,
    mes_referencia: str,
    instituicao: str,
    produto: str,
    conta_origem: Optional[str] = None,
    arquivo_origem: Optional[str] = None,
):
    arquivo = (arquivo_origem or "").strip()
    if arquivo:
        by_file = db.query(models.AplicacaoFinanceira).filter(
            models.AplicacaoFinanceira.mes_referencia == mes_referencia,
            models.AplicacaoFinanceira.arquivo_origem == arquivo
        ).order_by(models.AplicacaoFinanceira.updated_at.desc(), models.AplicacaoFinanceira.created_at.desc()).first()
        if by_file:
            return by_file

    q = db.query(models.AplicacaoFinanceira).filter(
        models.AplicacaoFinanceira.mes_referencia == mes_referencia,
        models.AplicacaoFinanceira.instituicao.ilike(instituicao),
        models.AplicacaoFinanceira.produto.ilike(produto)
    )

    conta = (conta_origem or "").strip()
    if conta:
        q = q.filter(models.AplicacaoFinanceira.conta_origem == conta)

    return q.order_by(models.AplicacaoFinanceira.updated_at.desc(), models.AplicacaoFinanceira.created_at.desc()).first()


def _extrair_dados_pdf_bb_investimento(texto_pdf: str, filename: str, db: Session) -> dict:
    texto = texto_pdf or ""
    texto_upper = texto.upper()

    mes_ref_match = re.search(r"M[ÊE]S/ANO REFER[ÊE]NCIA\s+([A-ZÇÃ]+)\s*/\s*(\d{4})", texto_upper)
    if not mes_ref_match:
        raise HTTPException(status_code=400, detail="Não foi possível identificar o mês/ano de referência no PDF")

    mes_nome = mes_ref_match.group(1).strip()
    ano_ref = mes_ref_match.group(2)
    mes_num = MESES_PT_BR.get(mes_nome)
    if not mes_num:
        raise HTTPException(status_code=400, detail=f"Mês de referência não reconhecido no PDF: {mes_nome}")
    mes_referencia = f"{ano_ref}-{mes_num}"

    produto_match = re.search(r"^\s*([^\n]+?)\s*-\s*CNPJ:", texto, re.MULTILINE | re.IGNORECASE)
    produto = (produto_match.group(1).strip() if produto_match else "Fundo BB").strip()

    conta_match = re.search(r"CONTA\s+([^\n]+)", texto_upper)
    conta = conta_match.group(1).strip() if conta_match else None

    resumo_match = re.search(
        r"RESUMO DO M[ÊE]S(?P<bloco>.*?)(?:VALOR DA COTA|RENTABILIDADE|TRANSA[ÇC][AÃ]O EFETUADA)",
        texto,
        re.IGNORECASE | re.DOTALL
    )
    if not resumo_match:
        raise HTTPException(status_code=400, detail="Não foi possível localizar o bloco 'Resumo do mês' no PDF")

    resumo_texto = resumo_match.group("bloco")

    def resumo_valor(rotulo: str) -> float:
        match = re.search(rf"{rotulo}\s+([\d\.\,]+)", resumo_texto, re.IGNORECASE)
        return _valor_brl_para_float(match.group(1) if match else None)

    saldo_anterior = resumo_valor(r"SALDO ANTERIOR")
    aplicacoes = resumo_valor(r"APLICA[ÇC][ÕO]ES\s*\(\+\)")
    resgate = resumo_valor(r"RESGATES?\s*\(-\)")
    rendimento_bruto = resumo_valor(r"RENDIMENTO BRUTO\s*\(\+\)")
    imposto_renda = resumo_valor(r"IMPOSTO DE RENDA\s*\(-\)")
    iof = resumo_valor(r"IOF\s*\(-\)")
    rendimento_liquido = resumo_valor(r"RENDIMENTO L[ÍI]QUIDO")
    saldo_atual = resumo_valor(r"SALDO ATUAL\s*=?")
    impostos = _calc_impostos_aplicacao(imposto_renda, iof, None)
    rendimento_liquido = _calc_rendimento_liquido_aplicacao(rendimento_bruto, impostos, rendimento_liquido)

    datas_encontradas = re.findall(r"\b(\d{2}/\d{2}/\d{4})\b", texto)
    data_aplicacao = _parse_data_br(datas_encontradas[-1]) if datas_encontradas else None

    observacoes_partes = [f"Importado do PDF: {filename}"]
    if conta:
        observacoes_partes.append(f"Conta {conta}")
    observacoes_partes.append(f"Referência {mes_referencia}")

    existing = _find_existing_aplicacao_importada(
        db,
        mes_referencia=mes_referencia,
        instituicao="%Banco do Brasil%",
        produto=produto,
        conta_origem=conta,
        arquivo_origem=filename,
    )

    saldo_calculado = _calc_saldo_atual_aplicacao(
        saldo_anterior,
        aplicacoes,
        rendimento_bruto,
        impostos,
        resgate
    )
    saldo_final = saldo_atual if saldo_atual else saldo_calculado

    return {
        "instituicao": "Banco do Brasil",
        "produto": produto,
        "data_aplicacao": data_aplicacao,
        "origem_registro": "importacao_pdf",
        "saldo_anterior": saldo_anterior,
        "aplicacoes": aplicacoes,
        "rendimento_bruto": rendimento_bruto,
        "imposto_renda": imposto_renda,
        "iof": iof,
        "impostos": impostos,
        "rendimento_liquido": rendimento_liquido,
        "resgate": resgate,
        "saldo_atual": saldo_final,
        "mes_referencia": mes_referencia,
        "observacoes": " | ".join(observacoes_partes),
        "conta": conta,
        "arquivo": filename,
        "conta_origem": conta,
        "arquivo_origem": filename,
        "existing_id": existing.id if existing else None,
        "existing_match": bool(existing),
    }


def _extrair_dados_pdf_bb_cdb(texto_pdf: str, filename: str, db: Session) -> dict:
    texto = texto_pdf or ""
    texto_upper = texto.upper()

    periodo_match = re.search(r"PER[ÍI]ODO\s+(\d{2}/\d{2}/\d{4})\s+A\s+(\d{2}/\d{2}/\d{4})", texto_upper)
    if not periodo_match:
        raise HTTPException(status_code=400, detail="Não foi possível identificar o período do extrato de CDB")

    data_inicio = _parse_data_br(periodo_match.group(1))
    data_fim = _parse_data_br(periodo_match.group(2))
    if not data_inicio or not data_fim:
        raise HTTPException(status_code=400, detail="Período do extrato de CDB inválido")

    mes_referencia = data_fim.strftime("%Y-%m")

    conta_match = re.search(r"CONTA\s+([^\n]+)", texto_upper)
    conta = conta_match.group(1).strip() if conta_match else None

    produto_match = re.search(r"^\s*(BB\s+CDB\s+DI)\s*$", texto, re.MULTILINE | re.IGNORECASE)
    produto = produto_match.group(1).strip() if produto_match else "BB CDB DI"

    secao_saldos = re.search(
        r"SALDO NOS [ÚU]LTIMOS 6 MESES(?P<bloco>.*?)(?:RESUMO DOS DEP[ÓO]SITOS EM SER|RENDIMENTO BRUTO NO PER[ÍI]ODO)",
        texto,
        re.IGNORECASE | re.DOTALL
    )
    if not secao_saldos:
        raise HTTPException(status_code=400, detail="Não foi possível localizar a seção 'SALDO NOS ÚLTIMOS 6 MESES'")

    linhas_saldo = re.findall(
        r"(\d{2}/\d{2}/\d{4})\s+([\d\.\,]+)\s+([\d\.\,]+)\s+([\d\.\,]+)\s+([\d\.\,]+)",
        secao_saldos.group("bloco")
    )
    if not linhas_saldo:
        raise HTTPException(status_code=400, detail="Não foi possível extrair os saldos históricos do CDB")

    linha_atual = linhas_saldo[-1]
    linha_anterior = linhas_saldo[-2] if len(linhas_saldo) > 1 else None

    capital_atual = _valor_brl_para_float(linha_atual[1])
    juros_atual = _valor_brl_para_float(linha_atual[2])
    ir_proj_atual = _valor_brl_para_float(linha_atual[3])
    liquido_atual = _valor_brl_para_float(linha_atual[4])

    if linha_anterior:
        juros_anterior = _valor_brl_para_float(linha_anterior[2])
        ir_proj_anterior = _valor_brl_para_float(linha_anterior[3])
        liquido_anterior = _valor_brl_para_float(linha_anterior[4])
        saldo_anterior = liquido_anterior
        rendimento_bruto = round(juros_atual - juros_anterior, 2)
        imposto_renda = round(ir_proj_atual - ir_proj_anterior, 2)
        rendimento_liquido = round(liquido_atual - liquido_anterior, 2)
    else:
        saldo_anterior = capital_atual
        rendimento_bruto = juros_atual
        imposto_renda = ir_proj_atual
        rendimento_liquido = liquido_atual - capital_atual

    iof = 0.0
    impostos = _calc_impostos_aplicacao(imposto_renda, iof, None)
    aplicacoes = 0.0
    resgate = 0.0
    saldo_atual = liquido_atual

    if abs(rendimento_liquido) <= 0.000001:
        rendimento_liquido = _calc_rendimento_liquido_aplicacao(rendimento_bruto, impostos, rendimento_liquido)

    observacoes_partes = [
        f"Importado do PDF CDB: {filename}",
        f"Período {data_inicio.strftime('%d/%m/%Y')} a {data_fim.strftime('%d/%m/%Y')}",
    ]
    if conta:
        observacoes_partes.append(f"Conta {conta}")

    existing = _find_existing_aplicacao_importada(
        db,
        mes_referencia=mes_referencia,
        instituicao="%Banco do Brasil%",
        produto="%CDB%",
        conta_origem=conta,
        arquivo_origem=filename,
    )

    return {
        "instituicao": "Banco do Brasil",
        "produto": produto,
        "data_aplicacao": data_fim,
        "origem_registro": "importacao_pdf",
        "saldo_anterior": round(saldo_anterior, 2),
        "aplicacoes": aplicacoes,
        "rendimento_bruto": round(rendimento_bruto, 2),
        "imposto_renda": round(imposto_renda, 2),
        "iof": iof,
        "impostos": round(impostos, 2),
        "rendimento_liquido": round(rendimento_liquido, 2),
        "resgate": resgate,
        "saldo_atual": round(saldo_atual, 2),
        "mes_referencia": mes_referencia,
        "observacoes": " | ".join(observacoes_partes),
        "conta": conta,
        "arquivo": filename,
        "conta_origem": conta,
        "arquivo_origem": filename,
        "existing_id": existing.id if existing else None,
        "existing_match": bool(existing),
    }


def _extrair_dados_pdf_investimento(texto_pdf: str, filename: str, db: Session) -> dict:
    texto_upper = (texto_pdf or "").upper()
    if "CDB / RDB" in texto_upper or "BB REAPLIC" in texto_upper or "BB CDB DI" in texto_upper:
        return _extrair_dados_pdf_bb_cdb(texto_pdf, filename, db)
    return _extrair_dados_pdf_bb_investimento(texto_pdf, filename, db)


@app.get("/api/aplicacoes-financeiras", response_model=List[schemas.AplicacaoFinanceiraResponse])
def list_aplicacoes_financeiras(
    mes_referencia: Optional[str] = None,
    instituicao: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.AplicacaoFinanceira)
    if mes_referencia:
        q = q.filter(models.AplicacaoFinanceira.mes_referencia == mes_referencia)
    if instituicao:
        q = q.filter(models.AplicacaoFinanceira.instituicao.ilike(f"%{instituicao}%"))
    return q.order_by(models.AplicacaoFinanceira.instituicao.asc(), models.AplicacaoFinanceira.produto.asc()).all()


@app.get("/api/aplicacoes-financeiras/resumo", response_model=schemas.AplicacaoFinanceiraResumoResponse)
def resumo_aplicacoes_financeiras(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_ref = mes_referencia or date.today().strftime("%Y-%m")
    registros = db.query(models.AplicacaoFinanceira).filter(
        models.AplicacaoFinanceira.mes_referencia == mes_ref
    ).all()

    totais = {
        "saldo_anterior": round(sum(float(r.saldo_anterior or 0) for r in registros), 2),
        "aplicacoes": round(sum(float(r.aplicacoes or 0) for r in registros), 2),
        "rendimento_bruto": round(sum(float(r.rendimento_bruto or 0) for r in registros), 2),
        "imposto_renda": round(sum(float(r.imposto_renda or 0) for r in registros), 2),
        "iof": round(sum(float(r.iof or 0) for r in registros), 2),
        "impostos": round(sum(float(r.impostos or 0) for r in registros), 2),
        "rendimento_liquido": round(sum(float(r.rendimento_liquido or 0) for r in registros), 2),
        "resgate": round(sum(float(r.resgate or 0) for r in registros), 2),
        "saldo_atual": round(sum(float(r.saldo_atual or 0) for r in registros), 2),
    }

    return {
        "mes_referencia": mes_ref,
        "total_registros": len(registros),
        "totais": totais
    }


@app.post("/api/aplicacoes-financeiras/importar-pdf-preview", response_model=schemas.AplicacaoFinanceiraImportPreview)
async def preview_import_aplicacao_financeira_pdf(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    nome_arquivo = (file.filename or "").strip()
    if not nome_arquivo.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Envie um arquivo PDF válido")

    temp_upload = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            temp_upload = Path(tmp.name)
            tmp.write(await file.read())

        texto_pdf = _extrair_texto_pdf_investimento(temp_upload)
        return _extrair_dados_pdf_investimento(texto_pdf, nome_arquivo, db)
    finally:
        if temp_upload and temp_upload.exists():
            temp_upload.unlink(missing_ok=True)
        await file.close()


@app.post("/api/aplicacoes-financeiras/importar-pdf-confirmar", response_model=schemas.AplicacaoFinanceiraResponse)
def confirm_import_aplicacao_financeira_pdf(
    req: schemas.AplicacaoFinanceiraImportConfirmRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    existing = _find_existing_aplicacao_importada(
        db,
        mes_referencia=req.mes_referencia,
        instituicao=f"%{(req.instituicao or '').strip()}%",
        produto=(req.produto or '').strip() or "%",
        conta_origem=req.conta_origem,
        arquivo_origem=req.arquivo_origem,
    )

    if existing and not req.existing_id:
        req.existing_id = existing.id

    if existing and req.existing_id and existing.id != req.existing_id:
        req.existing_id = existing.id

    impostos = _calc_impostos_aplicacao(req.imposto_renda, req.iof, req.impostos)
    rendimento_liquido = _calc_rendimento_liquido_aplicacao(req.rendimento_bruto, impostos, req.rendimento_liquido)
    saldo_atual = req.saldo_atual
    if saldo_atual is None:
        saldo_atual = _calc_saldo_atual_aplicacao(
            req.saldo_anterior,
            req.aplicacoes,
            req.rendimento_bruto,
            impostos,
            req.resgate
        )

    registro = None
    if req.existing_id:
        registro = db.query(models.AplicacaoFinanceira).filter(models.AplicacaoFinanceira.id == req.existing_id).first()

    if registro:
        registro.user_id = current_user.id
        registro.mes_referencia = req.mes_referencia
        registro.data_aplicacao = req.data_aplicacao
        registro.instituicao = (req.instituicao or "").strip()
        registro.produto = (req.produto or "").strip()
        registro.origem_registro = req.origem_registro or registro.origem_registro or "manual"
        registro.conta_origem = req.conta_origem
        registro.arquivo_origem = req.arquivo_origem
        registro.saldo_anterior = float(req.saldo_anterior or 0)
        registro.aplicacoes = float(req.aplicacoes or 0)
        registro.rendimento_bruto = float(req.rendimento_bruto or 0)
        registro.imposto_renda = float(req.imposto_renda or 0)
        registro.iof = float(req.iof or 0)
        registro.impostos = float(impostos or 0)
        registro.rendimento_liquido = float(rendimento_liquido or 0)
        registro.resgate = float(req.resgate or 0)
        registro.saldo_atual = float(saldo_atual or 0)
        registro.observacoes = req.observacoes
        registro.updated_at = datetime.utcnow()
    else:
        registro = models.AplicacaoFinanceira(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            mes_referencia=req.mes_referencia,
            data_aplicacao=req.data_aplicacao,
            instituicao=(req.instituicao or "").strip(),
            produto=(req.produto or "").strip(),
            origem_registro=req.origem_registro or "manual",
            conta_origem=req.conta_origem,
            arquivo_origem=req.arquivo_origem,
            saldo_anterior=float(req.saldo_anterior or 0),
            aplicacoes=float(req.aplicacoes or 0),
            rendimento_bruto=float(req.rendimento_bruto or 0),
            imposto_renda=float(req.imposto_renda or 0),
            iof=float(req.iof or 0),
            impostos=float(impostos or 0),
            rendimento_liquido=float(rendimento_liquido or 0),
            resgate=float(req.resgate or 0),
            saldo_atual=float(saldo_atual or 0),
            observacoes=req.observacoes,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        db.add(registro)

    db.commit()
    db.refresh(registro)
    return registro


@app.post("/api/aplicacoes-financeiras", response_model=schemas.AplicacaoFinanceiraResponse)
def create_aplicacao_financeira(
    req: schemas.AplicacaoFinanceiraCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_ref = req.mes_referencia or date.today().strftime("%Y-%m")
    impostos = _calc_impostos_aplicacao(req.imposto_renda, req.iof, req.impostos)
    rendimento_liquido = _calc_rendimento_liquido_aplicacao(req.rendimento_bruto, impostos, req.rendimento_liquido)
    saldo_atual = _calc_saldo_atual_aplicacao(
        req.saldo_anterior,
        req.aplicacoes,
        req.rendimento_bruto,
        impostos,
        req.resgate
    )
    registro = models.AplicacaoFinanceira(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        mes_referencia=mes_ref,
        data_aplicacao=req.data_aplicacao,
        instituicao=(req.instituicao or "").strip(),
        produto=(req.produto or "").strip(),
        origem_registro=req.origem_registro or "manual",
        conta_origem=req.conta_origem,
        arquivo_origem=req.arquivo_origem,
        saldo_anterior=float(req.saldo_anterior or 0),
        aplicacoes=float(req.aplicacoes or 0),
        rendimento_bruto=float(req.rendimento_bruto or 0),
        imposto_renda=float(req.imposto_renda or 0),
        iof=float(req.iof or 0),
        impostos=float(impostos or 0),
        rendimento_liquido=float(rendimento_liquido or 0),
        resgate=float(req.resgate or 0),
        saldo_atual=saldo_atual,
        observacoes=req.observacoes,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow()
    )
    db.add(registro)
    db.commit()
    db.refresh(registro)
    return registro


@app.put("/api/aplicacoes-financeiras/{aplicacao_id}", response_model=schemas.AplicacaoFinanceiraResponse)
def update_aplicacao_financeira(
    aplicacao_id: str,
    req: schemas.AplicacaoFinanceiraUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    registro = db.query(models.AplicacaoFinanceira).filter(models.AplicacaoFinanceira.id == aplicacao_id).first()
    if not registro:
        raise HTTPException(status_code=404, detail="Aplicação financeira não encontrada")

    for k, v in req.dict(exclude_none=True).items():
        if k in ("instituicao", "produto") and isinstance(v, str):
            v = v.strip()
        setattr(registro, k, v)

    registro.impostos = _calc_impostos_aplicacao(registro.imposto_renda, registro.iof, registro.impostos)
    registro.rendimento_liquido = _calc_rendimento_liquido_aplicacao(
        registro.rendimento_bruto,
        registro.impostos,
        registro.rendimento_liquido
    )
    registro.saldo_atual = _calc_saldo_atual_aplicacao(
        registro.saldo_anterior,
        registro.aplicacoes,
        registro.rendimento_bruto,
        registro.impostos,
        registro.resgate
    )
    registro.updated_at = datetime.utcnow()

    db.commit()
    db.refresh(registro)
    return registro


@app.delete("/api/aplicacoes-financeiras/{aplicacao_id}")
def delete_aplicacao_financeira(
    aplicacao_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    registro = db.query(models.AplicacaoFinanceira).filter(models.AplicacaoFinanceira.id == aplicacao_id).first()
    if not registro:
        raise HTTPException(status_code=404, detail="Aplicação financeira não encontrada")

    db.delete(registro)
    db.commit()
    return {"ok": True}


# ════════════════════════════════════════════════════════════════════════════════
# TRANSAÇÕES / FLUXO DE CAIXA
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/transacoes")
def list_transacoes(
    mes_referencia: Optional[str] = None,
    tipo: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.Transacao)
    if mes_referencia:
        ano, mes = mes_referencia.split("-")
        inicio = date(int(ano), int(mes), 1)
        ultimo_dia = calendar.monthrange(int(ano), int(mes))[1]
        fim = date(int(ano), int(mes), ultimo_dia)
        q = q.filter(models.Transacao.data_transacao.between(inicio, fim))
    if tipo:
        q = q.filter(models.Transacao.tipo == tipo)
    return q.order_by(models.Transacao.data_transacao.desc()).all()


def _mes_anterior(mes_ref: str) -> str:
    ano, mes = mes_ref.split("-")
    ano_i = int(ano)
    mes_i = int(mes)
    if mes_i == 1:
        return f"{ano_i - 1}-12"
    return f"{ano_i}-{str(mes_i - 1).zfill(2)}"


def _saldo_anterior_mes(db: Session, mes_ref: str, ignorar_manual: bool = False) -> float:
    saldo_manual = None if ignorar_manual else db.query(models.SaldoMensal).filter(
        models.SaldoMensal.mes_referencia == mes_ref
    ).first()
    if saldo_manual:
        return round(float(saldo_manual.valor_saldo_inicial or 0), 2)

    # O saldo que passa para o mês é o SALDO FINAL do mês anterior: parte do
    # último saldo inicial informado à mão (ex.: janeiro) e soma o movimento dos
    # meses seguintes. Sem saldo manual anterior, parte de zero (todo o histórico).
    base = db.query(models.SaldoMensal).filter(
        models.SaldoMensal.mes_referencia < mes_ref
    ).order_by(models.SaldoMensal.mes_referencia.desc()).first()
    mes_base = base.mes_referencia if base else None
    saldo_base = float(base.valor_saldo_inicial or 0) if base else 0.0

    # Regime de caixa: soma pelo mês em que o dinheiro entrou (data_pagamento),
    # não pela competência. Assim o saldo acumulado bate com os relatórios de
    # caixa mês a mês (um débito bimestral conta inteiro no mês do recebimento).
    total_pagamentos = _total_pagamentos_recebidos_antes_do_mes(db, mes_ref)
    if mes_base:
        total_pagamentos -= _total_pagamentos_recebidos_antes_do_mes(db, mes_base)

    def _soma_por_mes(modelo):
        q = db.query(sql_func.coalesce(sql_func.sum(modelo.valor), 0)).filter(
            modelo.mes_referencia.isnot(None),
            modelo.mes_referencia < mes_ref,
        )
        if mes_base:
            q = q.filter(modelo.mes_referencia >= mes_base)
        return float(q.scalar() or 0)

    return round(
        saldo_base + total_pagamentos + _soma_por_mes(models.OutraRenda) - _soma_por_mes(models.Despesa),
        2
    )


@app.get("/api/saldo-inicial", response_model=schemas.SaldoMensalResponse)
def get_saldo_inicial(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_ref = mes_referencia or date.today().strftime("%Y-%m")
    saldo_manual = db.query(models.SaldoMensal).filter(models.SaldoMensal.mes_referencia == mes_ref).first()

    if saldo_manual:
        return {
            "mes_referencia": mes_ref,
            "valor_saldo_inicial": round(float(saldo_manual.valor_saldo_inicial or 0), 2),
            "origem": "manual",
            "observacoes": saldo_manual.observacoes
        }

    return {
        "mes_referencia": mes_ref,
        "valor_saldo_inicial": _saldo_anterior_mes(db, mes_ref),
        "origem": "calculado",
        "observacoes": None
    }


@app.put("/api/saldo-inicial", response_model=schemas.SaldoMensalResponse)
def upsert_saldo_inicial(
    req: schemas.SaldoMensalUpsert,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    registro = db.query(models.SaldoMensal).filter(models.SaldoMensal.mes_referencia == req.mes_referencia).first()

    if registro:
        registro.valor_saldo_inicial = float(req.valor_saldo_inicial)
        registro.observacoes = req.observacoes
        registro.user_id = current_user.id
        registro.updated_at = datetime.utcnow()
    else:
        registro = models.SaldoMensal(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            mes_referencia=req.mes_referencia,
            valor_saldo_inicial=float(req.valor_saldo_inicial),
            observacoes=req.observacoes,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(registro)

    db.commit()
    db.refresh(registro)

    return {
        "mes_referencia": registro.mes_referencia,
        "valor_saldo_inicial": round(float(registro.valor_saldo_inicial or 0), 2),
        "origem": "manual",
        "observacoes": registro.observacoes
    }


@app.delete("/api/saldo-inicial")
def delete_saldo_inicial(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_ref = mes_referencia or date.today().strftime("%Y-%m")
    registro = db.query(models.SaldoMensal).filter(models.SaldoMensal.mes_referencia == mes_ref).first()

    if not registro:
        return {"ok": True, "deleted": False, "detail": "Saldo manual não encontrado para este mês"}

    db.delete(registro)
    db.commit()
    return {"ok": True, "deleted": True, "detail": "Saldo manual removido; cálculo automático reativado"}

@app.get("/api/fluxo-caixa")
def fluxo_caixa(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_ref = mes_referencia or today.strftime("%Y-%m")
    pags_mes = _pagamentos_recebidos_no_mes(db, mes_ref)
    rendas_mes = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_ref).all()
    despesas_mes = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_ref).all()

    membros_ids = [p.membro_id for p in pags_mes if p.membro_id]
    nomes_membros = {}
    if membros_ids:
        nomes_membros = {
            m.id: m.nome_completo
            for m in db.query(models.Membro).filter(models.Membro.id.in_(membros_ids)).all()
        }

    transacoes = []

    for p in pags_mes:
        nome = nomes_membros.get(p.membro_id, "Membro")
        transacoes.append({
            "id": f"pag-{p.id}",
            "descricao": f"Mensalidade {nome} - {mes_ref}",
            "valor": float(p.valor_pago) if p.valor_pago else 0,
            "tipo": "entrada",
            "categoria": f"Mensalidade {mes_ref}",
            "data_transacao": p.data_credito_banco or p.data_pagamento,
            "origem": "mensalidade"
        })

    for r in rendas_mes:
        transacoes.append({
            "id": f"renda-{r.id}",
            "descricao": r.descricao,
            "valor": float(r.valor) if r.valor else 0,
            "tipo": "entrada",
            "categoria": r.categoria,
            "data_transacao": r.data_recebimento,
            "origem": r.categoria
        })

    for d in despesas_mes:
        transacoes.append({
            "id": f"desp-{d.id}",
            "descricao": d.descricao,
            "valor": float(d.valor) if d.valor else 0,
            "tipo": "saida",
            "categoria": d.categoria,
            "data_transacao": d.data_despesa,
            "origem": "despesa"
        })

    transacoes.sort(key=lambda t: t["data_transacao"] or date.min)

    total_entradas = sum(t["valor"] for t in transacoes if t["tipo"] == "entrada" and t["valor"])
    total_saidas = sum(t["valor"] for t in transacoes if t["tipo"] == "saida" and t["valor"])
    saldo = total_entradas - total_saidas
    saldo_manual_registrado = db.query(models.SaldoMensal).filter(models.SaldoMensal.mes_referencia == mes_ref).first()
    saldo_anterior = _saldo_anterior_mes(db, mes_ref)
    saldo_final = round(saldo_anterior + saldo, 2)

    # Monthly evolution (last 12 months)
    evolucao = []
    for i in range(11, -1, -1):
        ref_date = today - timedelta(days=i * 30)
        mes_iter = ref_date.strftime("%Y-%m")
        pags_i = _pagamentos_recebidos_no_mes(db, mes_iter)
        rendas_i = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_iter).all()
        despesas_i = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_iter).all()
        ent = sum(float(p.valor_pago) for p in pags_i if p.valor_pago) + sum(float(r.valor) for r in rendas_i if r.valor)
        sai = sum(float(d.valor) for d in despesas_i if d.valor)
        evolucao.append({"mes": mes_iter, "entradas": ent, "saidas": sai, "saldo": ent - sai})

    return {
        "mes_referencia": mes_ref,
        "mes_referencia_anterior": _mes_anterior(mes_ref),
        "saldo_anterior": saldo_anterior,
        "origem_saldo_anterior": "manual" if saldo_manual_registrado else "calculado",
        "total_entradas": total_entradas,
        "total_saidas": total_saidas,
        "saldo": saldo,
        "saldo_final": saldo_final,
        "transacoes": [{
            "id": t["id"], "descricao": t["descricao"], "valor": t["valor"],
            "tipo": t["tipo"], "categoria": t["categoria"],
            "data_transacao": str(t["data_transacao"]) if t["data_transacao"] else None,
            "origem": t["origem"]
        } for t in transacoes],
        "evolucao_mensal": evolucao
    }

@app.post("/api/transacoes", response_model=schemas.TransacaoResponse)
def create_transacao(req: schemas.TransacaoCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    t = models.Transacao(id=str(uuid.uuid4()), user_id=current_user.id, created_at=datetime.utcnow(), **req.dict())
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


# ════════════════════════════════════════════════════════════════════════════════
# DASHBOARD
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/dashboard")
def dashboard(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    if mes_referencia:
        mes_atual = mes_referencia
    else:
        meses_com_movimento = []

        ultimo_pagamento = db.query(sql_func.max(models.Pagamento.mes_referencia)).filter(
            models.Pagamento.mes_referencia.isnot(None),
            models.Pagamento.status_pagamento == 'pago'
        ).scalar()
        if ultimo_pagamento:
            meses_com_movimento.append(ultimo_pagamento)

        ultimo_despesa = db.query(sql_func.max(models.Despesa.mes_referencia)).filter(
            models.Despesa.mes_referencia.isnot(None)
        ).scalar()
        if ultimo_despesa:
            meses_com_movimento.append(ultimo_despesa)

        ultima_renda = db.query(sql_func.max(models.OutraRenda.mes_referencia)).filter(
            models.OutraRenda.mes_referencia.isnot(None)
        ).scalar()
        if ultima_renda:
            meses_com_movimento.append(ultima_renda)

        ultima_aplicacao = db.query(sql_func.max(models.AplicacaoFinanceira.mes_referencia)).filter(
            models.AplicacaoFinanceira.mes_referencia.isnot(None)
        ).scalar()
        if ultima_aplicacao:
            meses_com_movimento.append(ultima_aplicacao)

        mes_atual = max(meses_com_movimento) if meses_com_movimento else today.strftime("%Y-%m")
    ano, mes = mes_atual.split("-")
    ref_date = date(int(ano), int(mes), 1)

    total_membros = db.query(models.Membro).filter(models.Membro.status == 'ativo').count()
    total_inativos = db.query(models.Membro).filter(models.Membro.status == 'inativo').count()

    # Pagamentos do mês (por membro ativo, evitando duplicidade no mesmo mês)
    pags_mes = _pagamentos_pagos_membros_ativos_no_mes(db, mes_atual)
    total_arrecadado = sum(float(p.valor_pago) for p in pags_mes if p.valor_pago)
    total_pagantes = len(pags_mes)
    inadimplentes = total_membros - total_pagantes

    # Despesas do mês
    despesas_mes = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_atual).all()
    total_despesas = sum(d.valor for d in despesas_mes if d.valor)

    # Outras rendas do mês
    rendas_mes = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_atual).all()
    total_outras_rendas = sum(r.valor for r in rendas_mes if r.valor)

    saldo_mes = total_arrecadado + total_outras_rendas - total_despesas

    # Aniversariantes do mês
    aniv_mes = db.query(models.Membro).filter(
        sql_func.strftime('%m', models.Membro.data_nascimento) == str(int(mes)).zfill(2)
    ).count()

    # Aniversariantes do dia
    aniv_hoje = db.query(models.Membro).filter(
        sql_func.strftime('%m-%d', models.Membro.data_nascimento) == today.strftime('%m-%d')
    ).all()

    # Evolução últimos 6 meses
    evolucao = []
    for i in range(5, -1, -1):
        ref_iter = ref_date - timedelta(days=i * 28)
        mes_iter = ref_iter.strftime("%Y-%m")
        # Regime de caixa: entra no mês em que o dinheiro caiu (coerente com Fluxo de Caixa)
        pags_i = _pagamentos_recebidos_no_mes(db, mes_iter)
        desp_i = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_iter).all()
        rend_i = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_iter).all()
        ent_i = sum(float(p.valor_pago) for p in pags_i if p.valor_pago) + sum(r.valor for r in rend_i if r.valor)
        sai_i = sum(d.valor for d in desp_i if d.valor)
        evolucao.append({"mes": mes_iter, "entradas": ent_i, "saidas": sai_i, "saldo": ent_i - sai_i})

    # Por status
    status_membros = db.query(models.Membro.status, sql_func.count(models.Membro.id)).group_by(models.Membro.status).all()

    return {
        "total_membros": total_membros,
        "total_inativos": total_inativos,
        "total_pagantes": total_pagantes,
        "inadimplentes": inadimplentes,
        "total_arrecadado": total_arrecadado,
        "total_despesas": total_despesas,
        "total_outras_rendas": total_outras_rendas,
        "saldo_mes": saldo_mes,
        "aniversariantes_mes": aniv_mes,
        "aniversariantes_hoje": [{"id": m.id, "nome": m.nome_completo, "data_nascimento": str(m.data_nascimento)} for m in aniv_hoje],
        "evolucao_mensal": evolucao,
        "status_membros": [{"status": s, "total": c} for s, c in status_membros],
        "mes_atual": mes_atual,
    }


# ════════════════════════════════════════════════════════════════════════════════
# FESTAS
# ════════════════════════════════════════════════════════════════════════════════
def _get_frontend_base_url() -> str:
    return (
        os.getenv("FRONTEND_BASE_URL")
        or os.getenv("FRONTEND_URL")
        or "http://localhost:5173"
    ).rstrip("/")


def _get_festa_link_template() -> str:
    return f"{_get_frontend_base_url()}/#/festa-inscricao/{{festa_id}}"


def _build_festa_public_link(festa_id: str) -> str:
    return f"{_get_frontend_base_url()}/#/festa-inscricao/{festa_id}"


def _resolve_festa_public_link(festa: models.Festa) -> str:
    festa_id = str(festa.id)
    fallback = _build_festa_public_link(festa_id)
    template = (getattr(festa, "link_inscricao", None) or "").strip()

    if not template:
        return fallback

    link = template.replace("{festa_id}", festa_id).replace("{token}", festa_id)

    if "festa-inscricao" not in link:
        return fallback

    if "/festa-inscricao/" in link and "/#/festa-inscricao/" not in link:
        link = link.replace("/festa-inscricao/", "/#/festa-inscricao/")

    return link


def _somente_numeros(valor: Optional[str]) -> str:
    return re.sub(r"\D", "", (valor or "").strip())


def _politica_preco_default() -> dict:
    return {
        "cortesia_acompanhantes": 1,
        "idade_gratis_ate": 5,
        "idade_meia_de": 6,
        "idade_meia_ate": 10,
        "percentual_meia": 50,
    }


def _safe_int(valor, default: int, min_value: Optional[int] = None, max_value: Optional[int] = None) -> int:
    try:
        parsed = int(valor)
    except (TypeError, ValueError):
        parsed = default
    if min_value is not None:
        parsed = max(min_value, parsed)
    if max_value is not None:
        parsed = min(max_value, parsed)
    return parsed


def _obter_politica_preco_festa(festa: models.Festa) -> dict:
    politica = _politica_preco_default()
    raw = (festa.politica_precos or "").strip() if festa else ""
    if not raw:
        return politica

    try:
        data = json.loads(raw)
    except Exception:
        return politica

    if isinstance(data, dict):
        src = data.get("pricing_rules") if isinstance(data.get("pricing_rules"), dict) else data
        if isinstance(src, dict):
            if src.get("cortesia_acompanhantes") is not None:
                politica["cortesia_acompanhantes"] = _safe_int(src.get("cortesia_acompanhantes"), 1, 0)
            if src.get("idade_gratis_ate") is not None:
                politica["idade_gratis_ate"] = _safe_int(src.get("idade_gratis_ate"), 5, 0)
            if src.get("idade_meia_de") is not None:
                politica["idade_meia_de"] = _safe_int(src.get("idade_meia_de"), 6, 0)
            if src.get("idade_meia_ate") is not None:
                politica["idade_meia_ate"] = _safe_int(src.get("idade_meia_ate"), 10, 0)
            if src.get("percentual_meia") is not None:
                politica["percentual_meia"] = _safe_int(src.get("percentual_meia"), 50, 0, 100)

    return politica


def _normalizar_idade(valor: Optional[int], campo: str) -> Optional[int]:
    if valor is None:
        return None
    try:
        idade = int(valor)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{campo} inválida")
    if idade < 0 or idade > 120:
        raise HTTPException(status_code=400, detail=f"{campo} deve estar entre 0 e 120")
    return idade


def _calcular_custo_participante_por_idade(idade: Optional[int], valor_integral: float, politica: dict) -> float:
    valor_base = float(valor_integral or 0)
    if idade is None:
        return valor_base
    idade_gratis_ate = int(politica.get("idade_gratis_ate", 5) or 5)
    idade_meia_de = int(politica.get("idade_meia_de", 6) or 6)
    idade_meia_ate = int(politica.get("idade_meia_ate", 10) or 10)
    percentual_meia = int(politica.get("percentual_meia", 50) or 50)

    if idade <= idade_gratis_ate:
        return 0.0
    if idade_meia_de <= idade <= idade_meia_ate:
        return round(valor_base * (percentual_meia / 100), 2)
    return valor_base


def _validar_membro_por_matricula_cpf(db: Session, matricula: str, cpf: str):
    matricula_limpa = (matricula or "").strip()
    cpf_limpo = _somente_numeros(cpf)

    if not matricula_limpa or not cpf_limpo:
        raise HTTPException(status_code=400, detail="Informe matrícula e CPF")

    membro = db.query(models.Membro).filter(models.Membro.matricula == matricula_limpa).first()
    if not membro:
        raise HTTPException(status_code=401, detail="Matrícula ou CPF inválidos")

    cpf_cadastrado = _somente_numeros(membro.cpf)
    if not cpf_cadastrado or cpf_cadastrado != cpf_limpo:
        raise HTTPException(status_code=401, detail="Matrícula ou CPF inválidos")

    return membro


def _normalizar_filtro_sexo(valor: Optional[str]) -> Optional[List[str]]:
    if not valor:
        return None
    sexo = valor.strip().lower()
    if sexo in ("masculino", "m"):
        return ["masculino", "m"]
    if sexo in ("feminino", "f"):
        return ["feminino", "f"]
    return [sexo]


def _email_valido(email: Optional[str]) -> bool:
    if not email:
        return False
    return re.fullmatch(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", email.strip()) is not None


def _montar_payload_inscricao_publica(db: Session, festa: models.Festa, membro: models.Membro):
    politica_preco = _obter_politica_preco_festa(festa)
    titular = db.query(models.ParticipacaoFesta).filter(
        models.ParticipacaoFesta.festa_id == festa.id,
        models.ParticipacaoFesta.membro_id == membro.id,
        models.ParticipacaoFesta.tipo_participante == "titular"
    ).first()

    dependente = db.query(models.ParticipacaoFesta).filter(
        models.ParticipacaoFesta.festa_id == festa.id,
        models.ParticipacaoFesta.membro_id == membro.id,
        models.ParticipacaoFesta.tipo_participante == "dependente"
    ).first()

    convidado = db.query(models.ParticipacaoFesta).filter(
        models.ParticipacaoFesta.festa_id == festa.id,
        models.ParticipacaoFesta.membro_id == membro.id,
        models.ParticipacaoFesta.tipo_participante == "convidado"
    ).first()

    return {
        "ok": True,
        "festa": {
            "id": festa.id,
            "nome_festa": festa.nome_festa,
            "data_festa": str(festa.data_festa) if festa.data_festa else None,
            "local_festa": festa.local_festa,
            "beneficio_titular_dependente_gratis": True,
            "valor_convite": float(festa.valor_convite) if festa.valor_convite else 0,
            "valor_convite_dependente": float(festa.valor_convite_dependente) if festa.valor_convite_dependente else 0,
            "politica_preco": politica_preco,
            "descricao": festa.descricao,
            "status": festa.status,
            "capacidade": festa.capacidade,
        },
        "membro": {
            "id": membro.id,
            "nome": membro.nome_completo,
            "email": membro.email,
            "matricula": membro.matricula,
            "cpf": membro.cpf,
        },
        "inscricao": {
            "titular": {
                "id": titular.id,
                "nome_participante": titular.nome_participante,
                "pago": titular.pago,
                "observacoes": titular.observacoes,
            } if titular else None,
            "dependente": {
                "id": dependente.id,
                "nome_dependente": dependente.nome_dependente,
                "parentesco": dependente.parentesco,
                "pago": dependente.pago,
                "observacoes": dependente.observacoes,
            } if dependente else None,
            "convidado": {
                "id": convidado.id,
                "nome_convidado": convidado.nome_participante,
                "custo_convite": float(convidado.custo_convite) if convidado.custo_convite else 0,
                "pago": convidado.pago,
                "observacoes": convidado.observacoes,
            } if convidado else None,
        }
    }


def _validar_festa_link_disponivel(festa: models.Festa):
    if festa.data_festa and festa.data_festa <= date.today():
        raise HTTPException(status_code=400, detail="Link disponível apenas para festas com data futura")


def _send_html_email(to_email: str, subject: str, html_body: str, plain_text_body: str):
    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER")
    smtp_password = os.getenv("SMTP_PASSWORD")
    smtp_from_name = os.getenv("SMTP_FROM_NAME", "UNACOB")
    smtp_from_email = os.getenv("SMTP_FROM_EMAIL", smtp_user or "")
    smtp_starttls = os.getenv("SMTP_STARTTLS", "true").lower() in ("1", "true", "yes", "on")

    if not smtp_host or not smtp_from_email:
        raise HTTPException(status_code=500, detail="Configuração de e-mail incompleta no servidor")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{smtp_from_name} <{smtp_from_email}>"
    msg["To"] = to_email
    msg.set_content(plain_text_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as smtp:
            smtp.ehlo()
            if smtp_starttls:
                smtp.starttls()
                smtp.ehlo()
            if smtp_user and smtp_password:
                smtp.login(smtp_user, smtp_password)
            smtp.send_message(msg)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao enviar e-mail: {str(exc)}")


@app.get("/api/festas", response_model=List[schemas.FestaResponse])
def list_festas(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    return db.query(models.Festa).order_by(models.Festa.data_festa.desc()).all()

@app.post("/api/festas", response_model=schemas.FestaResponse)
def create_festa(req: schemas.FestaCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    payload = req.dict()
    if not payload.get("link_inscricao"):
        payload["link_inscricao"] = _get_festa_link_template()
    f = models.Festa(id=str(uuid.uuid4()), user_id=current_user.id, created_at=datetime.utcnow(), updated_at=datetime.utcnow(), **payload)
    db.add(f)
    db.commit()
    db.refresh(f)
    return f

@app.get("/api/festas/{festa_id}", response_model=schemas.FestaResponse)
def get_festa(festa_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    f = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not f:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    return f

@app.put("/api/festas/{festa_id}", response_model=schemas.FestaResponse)
def update_festa(festa_id: str, req: schemas.FestaUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    f = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not f:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    for k, v in req.dict(exclude_none=True).items():
        setattr(f, k, v)
    if not f.link_inscricao:
        f.link_inscricao = _get_festa_link_template()
    f.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(f)
    return f


@app.post("/api/festas/{festa_id}/enviar-convites")
def enviar_convites_festa(
    festa_id: str,
    req: schemas.FestaConviteEmailRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    festa = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not festa:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    _validar_festa_link_disponivel(festa)

    q_membros = db.query(models.Membro).filter(
        models.Membro.email.isnot(None),
        models.Membro.email != ""
    )

    if req.filtro_status:
        q_membros = q_membros.filter(models.Membro.status == req.filtro_status)

    if req.filtro_nome:
        q_membros = q_membros.filter(models.Membro.nome_completo.ilike(f"%{req.filtro_nome}%"))

    if req.filtro_matricula:
        q_membros = q_membros.filter(models.Membro.matricula.ilike(f"%{req.filtro_matricula}%"))

    if req.filtro_cidade:
        q_membros = q_membros.filter(models.Membro.cidade.ilike(f"%{req.filtro_cidade}%"))

    sexos = _normalizar_filtro_sexo(req.filtro_sexo)
    if sexos:
        q_membros = q_membros.filter(sql_func.lower(models.Membro.sexo).in_(sexos))

    if req.membro_ids:
        q_membros = q_membros.filter(models.Membro.id.in_(req.membro_ids))

    membros = q_membros.order_by(models.Membro.nome_completo).all()

    if req.somente_email_valido:
        membros = [m for m in membros if _email_valido(m.email)]

    if req.somente_pendentes:
        membros_ja_confirmados = {
            mid for (mid,) in db.query(models.ParticipacaoFesta.membro_id).filter(
                models.ParticipacaoFesta.festa_id == festa.id,
                models.ParticipacaoFesta.tipo_participante == "titular",
                models.ParticipacaoFesta.membro_id.isnot(None)
            ).all()
        }
        membros = [m for m in membros if m.id not in membros_ja_confirmados]

    enviados = 0
    falhas = []

    convite_link = _resolve_festa_public_link(festa)
    data_festa_txt = festa.data_festa.strftime("%d/%m/%Y") if festa.data_festa else "-"
    valor_convite = float(festa.valor_convite or 0)
    valor_convite_txt = f"R$ {valor_convite:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    valor_dependente = float(festa.valor_convite_dependente or 0)
    valor_dependente_txt = f"R$ {valor_dependente:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    logo_url = (os.getenv("EMAIL_LOGO_URL") or "").strip()
    festa_image_url = (os.getenv("EMAIL_FESTA_IMAGE_URL") or "").strip()

    logo_block = ""
    if logo_url:
        logo_block = f"""
        <div style="margin:0 0 16px;text-align:center;">
            <img src="{logo_url}" alt="UNACOB" style="max-width:190px;width:100%;height:auto;display:inline-block;" />
        </div>
        """

    festa_image_block = """
    <div style="font-size:46px;line-height:1;margin-bottom:8px;">🎉</div>
    """
    if festa_image_url:
        festa_image_block = f"""
        <div style="margin:0 0 10px;text-align:center;">
            <img src="{festa_image_url}" alt="Celebração" style="max-width:170px;width:100%;height:auto;display:inline-block;border-radius:10px;" />
        </div>
        """

    for membro in membros:
        assunto = req.assunto or f"Convite: {festa.nome_festa}"

        mensagem_extra = ""
        if req.mensagem:
            mensagem_extra = f"""
            <div class="message-box">{req.mensagem}</div>
            """

        html = f"""
        <html>
            <head>
                <meta charset="UTF-8">
                <style>
                    body {{ font-family: Arial, sans-serif; background-color: #f5f5f5; margin: 0; padding: 0; }}
                    .container {{ max-width: 600px; margin: 20px auto; background-color: #fef8f3; border-radius: 10px; padding: 34px; box-shadow: 0 2px 8px rgba(0,0,0,0.10); }}
                    .header {{ text-align: center; color: #d4844a; margin-bottom: 24px; }}
                    .title {{ font-size: 34px; font-weight: bold; margin: 8px 0; color: #cc7a3a; line-height: 1.2; }}
                    .subtitle {{ font-size: 14px; color: #888; margin-top: 4px; }}
                    .content {{ color: #333; line-height: 1.75; font-size: 15px; }}
                    .paragraph {{ margin-bottom: 14px; }}
                    .highlight {{ font-weight: bold; color: #cc7a3a; }}
                    .info-table {{ width: 100%; border-collapse: collapse; margin: 0 0 18px; border: 1px solid #eadfce; border-radius: 10px; overflow: hidden; background: #fff; }}
                    .info-table td {{ padding: 12px 14px; border-bottom: 1px solid #f0e8db; font-size: 15px; }}
                    .info-table tr:last-child td {{ border-bottom: 0; }}
                    .message-box {{ margin: 0 0 16px; padding: 12px 14px; border-radius: 10px; background: #fff7ed; border: 1px solid #fed7aa; color: #9a3412; font-size: 14px; line-height: 1.5; }}
                    .cta-wrap {{ margin: 16px 0 18px; text-align: center; }}
                    .cta-btn {{ display: inline-block; background: #1e3a5f; color: #fff !important; text-decoration: none; padding: 12px 20px; border-radius: 8px; font-weight: 700; font-size: 15px; }}
                    .link-box {{ padding: 10px 12px; border: 1px dashed #d8cbb8; border-radius: 10px; background: #fffaf4; margin-bottom: 12px; }}
                    .link-help {{ margin: 0 0 6px; font-size: 12px; color: #7d7468; }}
                    .link-url {{ margin: 0; font-size: 12px; word-break: break-all; color: #1e3a5f; }}
                    .signature {{ margin-top: 18px; text-align: center; color: #cc7a3a; font-style: italic; font-weight: bold; }}
                    .footer {{ text-align: center; margin-top: 18px; font-size: 12px; color: #999; border-top: 1px solid #e0d5c7; padding-top: 12px; }}
                </style>
            </head>
            <body>
                <div class="container">
                    <div class="header">
                        {logo_block}
                        {festa_image_block}
                        <div class="title">Convite para Festa</div>
                        <div class="subtitle">Prepare-se para um momento especial com a UNACOB</div>
                    </div>

                    <div class="content">
                        <div class="paragraph">Olá, <strong>{membro.nome_completo}</strong>! Você está convidado(a) para a nossa confraternização.</div>
                        <div class="paragraph"><span class="highlight">{festa.nome_festa}</span></div>

                        <table class="info-table" role="presentation" cellspacing="0" cellpadding="0">
                            <tr><td><strong>Data:</strong> {data_festa_txt}</td></tr>
                            <tr><td><strong>Local:</strong> {festa.local_festa or '-'}</td></tr>
                            <tr><td><strong>Convite titular:</strong> {valor_convite_txt}</td></tr>
                            <tr><td><strong>Convite dependente:</strong> {valor_dependente_txt}</td></tr>
                        </table>

                        {mensagem_extra}

                        <div class="paragraph">Clique no botão abaixo para confirmar sua presença:</div>
                        <div class="cta-wrap">
                            <a href="{convite_link}" class="cta-btn">Confirmar participação</a>
                        </div>

                        <div class="link-box">
                            <p class="link-help">Se o botão não funcionar, copie e cole este link no navegador:</p>
                            <p class="link-url">{convite_link}</p>
                        </div>

                        <div class="signature">Com carinho e alegria,<br><strong>Diretoria da UNACOB</strong></div>
                    </div>

                    <div class="footer">© UNACOB - União dos aposentados dos correios em Bauru - SP | Festas e eventos</div>
                </div>
            </body>
        </html>
        """

        plain = (
            f"{festa.nome_festa}\n"
            f"Data: {data_festa_txt}\n"
            f"Local: {festa.local_festa or '-'}\n"
            f"Convite titular: {valor_convite_txt}\n"
            f"Convite dependente: {valor_dependente_txt}\n\n"
            f"Olá, {membro.nome_completo}.\n"
            "Use o link para confirmar sua participação:\n"
            f"{convite_link}\n"
        )

        try:
            _send_html_email(membro.email, assunto, html, plain)
            enviados += 1
        except Exception as exc:
            falhas.append({"membro": membro.nome_completo, "email": membro.email, "erro": str(exc)})

    return {
        "ok": True,
        "festa_id": festa.id,
        "somente_pendentes": bool(req.somente_pendentes),
        "total_membros_com_email": len(membros),
        "emails_enviados": enviados,
        "emails_com_falha": len(falhas),
        "falhas": falhas[:20]
    }


@app.get("/api/festas/{festa_id}/convite-link/{membro_id}")
def get_convite_link_individual(
    festa_id: str,
    membro_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    festa = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not festa:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    _validar_festa_link_disponivel(festa)

    membro = db.query(models.Membro).filter(models.Membro.id == membro_id).first()
    if not membro:
        raise HTTPException(status_code=404, detail="Membro não encontrado")

    return {
        "ok": True,
        "festa_id": festa_id,
        "membro_id": membro_id,
        "link": _resolve_festa_public_link(festa)
    }

@app.delete("/api/festas/{festa_id}")
def delete_festa(festa_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    f = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not f:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    db.delete(f)
    db.commit()
    return {"ok": True}

@app.get("/api/festas/{festa_id}/participantes")
def get_participantes(festa_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    parts = db.query(models.ParticipacaoFesta).filter(models.ParticipacaoFesta.festa_id == festa_id).all()
    result = []
    for p in parts:
        pd = {
            "id": p.id, "festa_id": p.festa_id, "membro_id": p.membro_id,
            "nome_participante": p.nome_participante, "tipo_participante": p.tipo_participante,
            "custo_convite": float(p.custo_convite) if p.custo_convite else 0,
            "pago": p.pago, "data_pagamento": str(p.data_pagamento) if p.data_pagamento else None,
            "nome_dependente": p.nome_dependente, "parentesco": p.parentesco,
            "observacoes": p.observacoes, "membro_nome": None
        }
        if p.membro_id:
            m = db.query(models.Membro).filter(models.Membro.id == p.membro_id).first()
            if m:
                pd["membro_nome"] = m.nome_completo
        result.append(pd)
    return result

@app.post("/api/festas/{festa_id}/participantes", response_model=schemas.ParticipacaoResponse)
def add_participante(festa_id: str, req: schemas.ParticipacaoCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    req.festa_id = festa_id
    p = models.ParticipacaoFesta(id=str(uuid.uuid4()), created_at=datetime.utcnow(), updated_at=datetime.utcnow(), **req.dict())
    db.add(p)
    db.commit()
    db.refresh(p)
    return p

@app.put("/api/participantes/{part_id}", response_model=schemas.ParticipacaoResponse)
def update_participante(part_id: str, req: schemas.ParticipacaoUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    p = db.query(models.ParticipacaoFesta).filter(models.ParticipacaoFesta.id == part_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Participante não encontrado")
    for k, v in req.dict(exclude_none=True).items():
        setattr(p, k, v)
    p.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(p)
    return p

@app.delete("/api/participantes/{part_id}")
def delete_participante(part_id: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    p = db.query(models.ParticipacaoFesta).filter(models.ParticipacaoFesta.id == part_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Participante não encontrado")
    db.delete(p)
    db.commit()
    return {"ok": True}


@app.get("/api/public/festas/{festa_id}")
def get_festa_publica(festa_id: str, db: Session = Depends(get_db)):
    festa = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not festa:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    _validar_festa_link_disponivel(festa)

    return {
        "ok": True,
        "festa": {
            "id": festa.id,
            "nome_festa": festa.nome_festa,
            "data_festa": str(festa.data_festa) if festa.data_festa else None,
            "local_festa": festa.local_festa,
            "beneficio_titular_dependente_gratis": True,
            "valor_convite": float(festa.valor_convite) if festa.valor_convite else 0,
            "valor_convite_dependente": float(festa.valor_convite_dependente) if festa.valor_convite_dependente else 0,
            "descricao": festa.descricao,
            "status": festa.status,
            "capacidade": festa.capacidade,
        },
    }


@app.post("/api/public/festas/{festa_id}/identificar")
def identificar_membro_festa_publica(
    festa_id: str,
    req: schemas.ParticipacaoPublicaAuthRequest,
    db: Session = Depends(get_db)
):
    festa = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not festa:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    _validar_festa_link_disponivel(festa)

    membro = _validar_membro_por_matricula_cpf(db, req.matricula, req.cpf)
    return _montar_payload_inscricao_publica(db, festa, membro)


@app.post("/api/public/festas/{festa_id}/confirmar", response_model=schemas.ParticipacaoPublicaResponse)
def confirmar_participacao_publica(
    festa_id: str,
    req: schemas.ParticipacaoPublicaConfirmRequest,
    db: Session = Depends(get_db)
):
    festa = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not festa:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    _validar_festa_link_disponivel(festa)

    membro = _validar_membro_por_matricula_cpf(db, req.matricula, req.cpf)

    if req.levar_dependente and not req.nome_dependente:
        raise HTTPException(status_code=400, detail="Informe o nome do dependente")

    if req.levar_convidado and not req.nome_convidado:
        raise HTTPException(status_code=400, detail="Informe o nome do convidado")

    idade_dependente = _normalizar_idade(req.idade_dependente, "Idade do dependente")
    idade_convidado = _normalizar_idade(req.idade_convidado, "Idade do convidado")

    valor_integral = float(festa.valor_convite or 0)
    politica_preco = _obter_politica_preco_festa(festa)
    custo_dependente = _calcular_custo_participante_por_idade(idade_dependente, valor_integral, politica_preco)
    custo_convidado = _calcular_custo_participante_por_idade(idade_convidado, valor_integral, politica_preco)

    cortesias = int(politica_preco.get("cortesia_acompanhantes", 1) or 0)
    if req.levar_dependente and cortesias > 0:
        custo_dependente = 0.0
        cortesias -= 1
    if req.levar_convidado and cortesias > 0:
        custo_convidado = 0.0

    titular = db.query(models.ParticipacaoFesta).filter(
        models.ParticipacaoFesta.festa_id == festa.id,
        models.ParticipacaoFesta.membro_id == membro.id,
        models.ParticipacaoFesta.tipo_participante == "titular"
    ).first()

    if not titular:
        titular = models.ParticipacaoFesta(
            id=str(uuid.uuid4()),
            festa_id=festa.id,
            membro_id=membro.id,
            nome_participante=membro.nome_completo,
            tipo_participante="titular",
            custo_convite=0,
            pago=False,
            observacoes=req.observacoes,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(titular)
    else:
        titular.nome_participante = membro.nome_completo
        titular.custo_convite = 0
        titular.observacoes = req.observacoes
        titular.updated_at = datetime.utcnow()

    dependente_id = None
    if req.levar_dependente and req.nome_dependente:
        dependente = db.query(models.ParticipacaoFesta).filter(
            models.ParticipacaoFesta.festa_id == festa.id,
            models.ParticipacaoFesta.membro_id == membro.id,
            models.ParticipacaoFesta.tipo_participante == "dependente"
        ).first()
        if not dependente:
            dependente = models.ParticipacaoFesta(
                id=str(uuid.uuid4()),
                festa_id=festa.id,
                membro_id=membro.id,
                nome_participante=membro.nome_completo,
                tipo_participante="dependente",
                custo_convite=custo_dependente,
                pago=False,
                nome_dependente=req.nome_dependente,
                parentesco=req.parentesco,
                observacoes=req.observacoes,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            db.add(dependente)
        else:
            dependente.nome_participante = membro.nome_completo
            dependente.custo_convite = custo_dependente
            dependente.nome_dependente = req.nome_dependente
            dependente.parentesco = req.parentesco
            dependente.observacoes = req.observacoes
            dependente.updated_at = datetime.utcnow()
        dependente_id = dependente.id
    else:
        dependentes = db.query(models.ParticipacaoFesta).filter(
            models.ParticipacaoFesta.festa_id == festa.id,
            models.ParticipacaoFesta.membro_id == membro.id,
            models.ParticipacaoFesta.tipo_participante == "dependente"
        ).all()
        for dep in dependentes:
            db.delete(dep)

    convidado_id = None
    if req.levar_convidado and req.nome_convidado:
        convidado = db.query(models.ParticipacaoFesta).filter(
            models.ParticipacaoFesta.festa_id == festa.id,
            models.ParticipacaoFesta.membro_id == membro.id,
            models.ParticipacaoFesta.tipo_participante == "convidado"
        ).first()
        if not convidado:
            convidado = models.ParticipacaoFesta(
                id=str(uuid.uuid4()),
                festa_id=festa.id,
                membro_id=membro.id,
                nome_participante=req.nome_convidado,
                tipo_participante="convidado",
                custo_convite=custo_convidado,
                pago=False,
                observacoes=req.observacoes,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            db.add(convidado)
        else:
            convidado.nome_participante = req.nome_convidado
            convidado.custo_convite = custo_convidado
            convidado.observacoes = req.observacoes
            convidado.updated_at = datetime.utcnow()
        convidado_id = convidado.id
    else:
        convidados = db.query(models.ParticipacaoFesta).filter(
            models.ParticipacaoFesta.festa_id == festa.id,
            models.ParticipacaoFesta.membro_id == membro.id,
            models.ParticipacaoFesta.tipo_participante == "convidado"
        ).all()
        for convidado in convidados:
            db.delete(convidado)

    db.commit()
    db.refresh(titular)

    return {
        "ok": True,
        "detail": "Participação confirmada com sucesso",
        "festa_id": festa.id,
        "membro_id": membro.id,
        "titular_participacao_id": titular.id,
        "dependente_participacao_id": dependente_id,
        "convidado_participacao_id": convidado_id,
    }


# ════════════════════════════════════════════════════════════════════════════════
# ANIVERSARIANTES
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/aniversariantes")
def aniversariantes(
    mes: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_filtro = mes or today.month

    membros = db.query(models.Membro).filter(
        models.Membro.data_nascimento.isnot(None),
        sql_func.strftime('%m', models.Membro.data_nascimento) == str(mes_filtro).zfill(2)
    ).order_by(sql_func.strftime('%d', models.Membro.data_nascimento)).all()

    result = []   # 🔥 ESTA LINHA ESTAVA FALTANDO

    for m in membros:
        nascimento = m.data_nascimento
        idade = today.year - nascimento.year if nascimento else None
        is_hoje = (
            nascimento.month == today.month and nascimento.day == today.day
        ) if nascimento else False

        result.append({
            "id": m.id,
            "nome": m.nome_completo,
            "data_nascimento": str(nascimento),
            "dia": nascimento.day if nascimento else None,
            "mes": nascimento.month if nascimento else None,
            "idade": idade,
            "email": m.email,
            "celular": m.celular,
            "aniversario_hoje": is_hoje
        })

    return result


@app.post("/api/aniversariantes/enviar-email")
def enviar_email_aniversario(
    req: schemas.AniversarioEmailRequest,
    current_user=Depends(get_current_user)
):
    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER")
    smtp_password = os.getenv("SMTP_PASSWORD")
    smtp_from_name = os.getenv("SMTP_FROM_NAME", "UNACOB")
    smtp_from_email = os.getenv("SMTP_FROM_EMAIL", smtp_user or "")
    smtp_starttls = os.getenv("SMTP_STARTTLS", "true").lower() in ("1", "true", "yes", "on")

    if not smtp_host or not smtp_from_email:
        raise HTTPException(status_code=500, detail="Configuração de e-mail incompleta no servidor")

    subject = f"🎂 Feliz Aniversário, {req.nome}!"
    
    html_body = f"""
    <html>
        <head>
            <meta charset="UTF-8">
            <style>
                body {{ font-family: Arial, sans-serif; background-color: #f5f5f5; margin: 0; padding: 0; }}
                .container {{ max-width: 600px; margin: 20px auto; background-color: #fef8f3; border-radius: 10px; padding: 40px; box-shadow: 0 2px 8px rgba(0,0,0,0.1); }}
                .header {{ text-align: center; color: #d4844a; margin-bottom: 30px; }}
                .title {{ font-size: 36px; font-weight: bold; margin: 10px 0; color: #cc7a3a; }}
                .subtitle {{ font-size: 14px; color: #888; margin-top: 5px; }}
                .content {{ color: #333; line-height: 1.8; font-size: 15px; }}
                .paragraph {{ margin-bottom: 15px; text-align: justify; }}
                .highlight {{ font-weight: bold; color: #cc7a3a; }}
                .signature {{ margin-top: 30px; text-align: center; color: #cc7a3a; font-style: italic; font-weight: bold; }}
                .footer {{ text-align: center; margin-top: 20px; font-size: 12px; color: #999; border-top: 1px solid #e0d5c7; padding-top: 15px; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <div style="font-size: 48px;">🎂</div>
                    <div class="title">Feliz Aniversário, {req.nome}!</div>
                    <div class="subtitle">Que sua data seja repleta de alegria e celebração</div>
                </div>
                
                <div class="content">
                    <div class="paragraph">
                        Em nome da diretoria da UNACOB, celebramos com alegria o seu aniversário! ✨
                    </div>
                    
                    <div class="paragraph">
                        Que esta data especial traga ainda mais <span class="highlight">saúde, paz</span> e momentos felizes ao lado de quem você ama.
                    </div>
                    
                    <div class="paragraph">
                        Sua trajetória é motivo de <span class="highlight">inspiração e orgulho</span> para todos nós. Aproveite cada instante deste novo ciclo e conte sempre com nossa amizade e apoio.
                    </div>
                    
                    <div class="signature">
                        Com carinho e celebração,<br>
                        <strong>Diretoria da UNACOB</strong>
                    </div>
                </div>
                
                <div class="footer">
                    © UNACOB - União dos aposentados dos correios em Bauru - SP | Celebrando momentos especiais
                </div>
            </div>
        </body>
    </html>
    """
    
    plain_text_body = (
        f"🎂 Feliz Aniversário, {req.nome}!\n\n"
        "Em nome da diretoria da UNACOB, celebramos com alegria o seu aniversário! ✨\n\n"
        "Que esta data especial traga ainda mais saúde, paz e momentos felizes ao lado de quem você ama.\n\n"
        "Sua trajetória é motivo de inspiração e orgulho para todos nós. Aproveite cada instante deste novo ciclo e "
        "conte sempre com nossa amizade e apoio.\n\n"
        "Com carinho,\n"
        "Diretoria da UNACOB"
    )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{smtp_from_name} <{smtp_from_email}>"
    msg["To"] = req.email
    msg.set_content(plain_text_body)
    msg.add_alternative(html_body, subtype='html')

    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as smtp:
            smtp.ehlo()
            if smtp_starttls:
                smtp.starttls()
                smtp.ehlo()

            if smtp_user and smtp_password:
                smtp.login(smtp_user, smtp_password)

            smtp.send_message(msg)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao enviar e-mail: {str(exc)}")

    return {"ok": True, "detail": "E-mail enviado com sucesso"}

# CONCILIAÇÃO
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/conciliacao", response_model=List[schemas.ConciliacaoResponse])
def list_conciliacao(
    mes_referencia: Optional[str] = None,
    conciliado: Optional[bool] = None,
    tipo: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Lista lançamentos bancários com opção de filtro por mês, status e tipo"""
    q = db.query(models.Conciliacao)
    if mes_referencia:
        q = q.filter(models.Conciliacao.mes_referencia == mes_referencia)
    if conciliado is not None:
        q = q.filter(models.Conciliacao.conciliado == conciliado)
    if tipo:
        q = q.filter(models.Conciliacao.tipo == tipo)
    return q.order_by(models.Conciliacao.data_extrato.desc()).all()


@app.get("/api/conciliacao/resumo")
def resumo_conciliacao(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_ref = mes_referencia or date.today().strftime("%Y-%m")
    saldo_anterior = _saldo_anterior_mes(db, mes_ref)

    conciliacoes = db.query(models.Conciliacao).filter(
        models.Conciliacao.mes_referencia == mes_ref
    ).all()

    total_creditos = round(sum(float(c.valor_extrato or 0) for c in conciliacoes if c.tipo == "credito"), 2)
    total_debitos = round(sum(float(c.valor_extrato or 0) for c in conciliacoes if c.tipo == "debito"), 2)
    saldo_extrato = round(total_creditos - total_debitos, 2)
    saldo_final = round(saldo_anterior + saldo_extrato, 2)
    total_conciliados = len([c for c in conciliacoes if c.conciliado])

    return {
        "mes_referencia": mes_ref,
        "mes_referencia_anterior": _mes_anterior(mes_ref),
        "saldo_anterior": saldo_anterior,
        "total_creditos": total_creditos,
        "total_debitos": total_debitos,
        "saldo_extrato": saldo_extrato,
        "saldo_final": saldo_final,
        "total_lancamentos": len(conciliacoes),
        "total_conciliados": total_conciliados,
        "total_pendentes": len(conciliacoes) - total_conciliados
    }


def _montar_observacao_conciliacao_lancada(
    conciliacao: models.Conciliacao,
    observacoes_existentes: Optional[str],
    observacoes_formulario: Optional[str],
    tipo_lancamento: str,
) -> str:
    partes = []
    texto_existente = (observacoes_existentes or "").strip()
    if texto_existente:
        partes.append(texto_existente)

    marcador = (
        f"Lancado via conciliacao bancaria em {conciliacao.data_extrato.strftime('%d/%m/%Y')}"
        if conciliacao.data_extrato else
        "Lancado via conciliacao bancaria"
    )
    partes.append(f"{marcador} ({tipo_lancamento})")

    texto_formulario = (observacoes_formulario or "").strip()
    if texto_formulario:
        partes.append(texto_formulario)

    return "\n".join(partes)


def _get_conciliacao_or_404(db: Session, conc_id: str) -> models.Conciliacao:
    conciliacao = db.query(models.Conciliacao).filter(models.Conciliacao.id == conc_id).first()
    if not conciliacao:
        raise HTTPException(status_code=404, detail="Lançamento não encontrado")
    return conciliacao


def _normalizar_nome_busca_mensalidade(valor: Optional[str]) -> str:
    texto = unicodedata.normalize("NFKD", (valor or "")).encode("ascii", "ignore").decode().upper()
    texto = re.sub(r"^\s*\d{2}/\d{2}(?:/\d{2,4})?\s+\d{2}:\d{2}\s*", "", texto)
    texto = re.sub(r"^\s*\d+\s*", "", texto)
    texto = re.sub(r"[^A-Z\s]", " ", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto


def _tokens_nome_busca_mensalidade(valor: Optional[str]) -> list[str]:
    ignorar = {"DA", "DE", "DI", "DO", "DOS", "DAS", "E"}
    tokens = []
    for token in _normalizar_nome_busca_mensalidade(valor).split():
        if len(token) <= 1 or token in ignorar:
            continue
        tokens.append(token)
    return tokens


def _sugerir_membros_para_conciliacao_credito(db: Session, conciliacao: models.Conciliacao) -> dict:
    tokens = _tokens_nome_busca_mensalidade(conciliacao.descricao_extrato)
    termo_busca = " ".join(tokens[:3]).strip()
    valor_conc = float(conciliacao.valor_extrato or 0)
    if not tokens:
        return {"termo_busca": "", "membros": []}

    membros = db.query(models.Membro).filter(models.Membro.status == "ativo").all()
    candidatos = []

    for membro in membros:
        nome_tokens = set(_tokens_nome_busca_mensalidade(membro.nome_completo))
        # Comparação por palavra inteira - substring (ex.: "ANA" em "MARIANA")
        # gerava falsos positivos de matching.
        hits = sum(1 for token in tokens if token in nome_tokens)
        if hits == 0:
            continue

        pagamentos = db.query(models.Pagamento).filter(
            models.Pagamento.membro_id == membro.id,
            models.Pagamento.status_pagamento.in_(["pendente", "atrasado"])
        ).order_by(models.Pagamento.mes_referencia.asc()).all()

        menor_diferenca = min(
            [abs(valor_conc - float(p.valor_pago or 0)) for p in pagamentos] or [0.0]
        )
        score = (hits * 100) - menor_diferenca
        candidatos.append({
            "membro_id": membro.id,
            "nome": membro.nome_completo,
            "email": membro.email,
            "cpf": membro.cpf,
            "quantidade_pendente": len(pagamentos) or 1,
            "total_pendente": round(sum(float(p.valor_pago or 0) for p in pagamentos), 2) or round(valor_conc, 2),
            "menor_diferenca": round(menor_diferenca, 2),
            "score": round(score, 2),
            "hits_nome": hits,
        })

    candidatos.sort(key=lambda item: (-item["score"], item["menor_diferenca"], item["nome"] or ""))
    return {"termo_busca": termo_busca, "membros": candidatos[:10]}


@app.post("/api/conciliacao", response_model=schemas.ConciliacaoResponse)
def create_conciliacao(
    req: schemas.ConciliacaoCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Cria novo lançamento bancário manual"""
    mes_ref = req.mes_referencia or req.data_extrato.strftime("%Y-%m")
    c = models.Conciliacao(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        mes_referencia=mes_ref,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
        **req.dict(exclude={"mes_referencia"})
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


# ⭐ ENDPOINTS ESPECÍFICOS (devem vir antes de /{conc_id})
@app.get("/api/conciliacao/membros/buscar")
def buscar_membros_com_pagamentos(
    q: str = "",
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Busca membros com pagamentos pendentes/atrasados"""
    try:
        query = db.query(models.Membro).filter(
            models.Membro.nome_completo.ilike(f"%{q}%")
        ).all()

        resultado = []
        for membro in query:
            pagamentos_pendentes = db.query(models.Pagamento).filter(
                models.Pagamento.membro_id == membro.id,
                models.Pagamento.status_pagamento.in_(["pendente", "atrasado"])
            ).all()

            resultado.append({
                "membro_id": membro.id,
                "nome": membro.nome_completo,
                "email": membro.email,
                "cpf": membro.cpf,
                "total_pendente": sum(float(p.valor_pago or 0) for p in pagamentos_pendentes) or float(membro.valor_mensalidade or 0),
                "quantidade_pendente": len(pagamentos_pendentes) or 1
            })

        return resultado[:20]  # Limita a 20 resultados
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao buscar membros: {str(e)}")


@app.get("/api/conciliacao/membro/{membro_id}/pagamentos-pendentes")
def listar_pagamentos_pendentes_membro(
    membro_id: str,
    mes_referencia: Optional[str] = None,
    valor: Optional[float] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Lista todos os pagamentos pendentes/atrasados de um membro"""
    try:
        membro = db.query(models.Membro).filter(models.Membro.id == membro_id).first()
        if not membro:
            raise HTTPException(status_code=404, detail="Membro não encontrado")

        pagamentos = db.query(models.Pagamento).filter(
            models.Pagamento.membro_id == membro_id,
            models.Pagamento.status_pagamento.in_(["pendente", "atrasado"])
        ).order_by(models.Pagamento.mes_referencia.asc()).all()

        pagamentos_payload = [
            {
                "pagamento_id": p.id,
                "mes": p.mes_referencia,
                "valor": float(p.valor_pago or 0),
                "status": p.status_pagamento,
                "data_previsto": str(p.data_pagamento) if p.data_pagamento else None
            }
            for p in pagamentos
        ]

        if not pagamentos_payload and mes_referencia:
            pagamentos_payload.append({
                "pagamento_id": None,
                "mes": mes_referencia,
                "valor": float(valor if valor is not None else (membro.valor_mensalidade or 0)),
                "status": "nao_gerado",
                "data_previsto": None,
                "membro_id": membro.id,
            })

        return {
            "membro_id": membro.id,
            "nome": membro.nome_completo,
            "email": membro.email,
            "pagamentos": pagamentos_payload
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao listar pagamentos: {str(e)}")


# ⭐ ENDPOINTS COM PARÂMETRO {conc_id}
@app.get("/api/conciliacao/{conc_id}/sugestoes-mensalidade")
def sugerir_membros_para_mensalidade(
    conc_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    conciliacao = _get_conciliacao_or_404(db, conc_id)
    if conciliacao.tipo != "credito":
        return {"termo_busca": "", "membros": []}
    return _sugerir_membros_para_conciliacao_credito(db, conciliacao)


@app.get("/api/conciliacao/{conc_id}/sugestoes")
def sugerir_matching_pagamentos(
    conc_id: str,
    tolerance: float = 0.01,  # tolerância de R$ 0,01
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Sugere pagamentos para matching baseado no valor do extrato"""
    c = db.query(models.Conciliacao).filter(models.Conciliacao.id == conc_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Lançamento não encontrado")

    # Se é débito (saída), procura por pagamentos devidos (pendentes/atrasados)
    if c.tipo == "debito":
        valor_min = float(c.valor_extrato) - tolerance
        valor_max = float(c.valor_extrato) + tolerance

        pagamentos = db.query(models.Pagamento).join(
            models.Membro, models.Pagamento.membro_id == models.Membro.id
        ).filter(
            models.Pagamento.status_pagamento.in_(["pendente", "atrasado"]),
            models.Pagamento.valor_pago >= valor_min,
            models.Pagamento.valor_pago <= valor_max
        ).all()

        sugestoes = []
        for p in pagamentos:
            membro = db.query(models.Membro).filter(models.Membro.id == p.membro_id).first()
            sugestoes.append({
                "pagamento_id": p.id,
                "membro_nome": membro.nome_completo if membro else "?",
                "mes": p.mes_referencia,
                "valor": float(p.valor_pago),
                "diferenca": abs(float(c.valor_extrato) - float(p.valor_pago))
            })

        return {"total": len(sugestoes), "sugestoes": sugestoes}
    
    return {"total": 0, "sugestoes": []}


@app.post("/api/conciliacao/{conc_id}/reconciliar")
def reconciliar_pagamento(
    conc_id: str,
    req: schemas.ConciliacaoImportRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Vincula extrato bancário a um pagamento e marca como conciliado"""
    c = db.query(models.Conciliacao).filter(models.Conciliacao.id == conc_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Lançamento não encontrado")

    if req.pagamento_id:
        pag = db.query(models.Pagamento).filter(models.Pagamento.id == req.pagamento_id).first()
        if not pag:
            raise HTTPException(status_code=404, detail="Pagamento não encontrado")

        # Vincula e marca como conciliado
        c.pagamento_id = req.pagamento_id
        c.conciliado = True
        c.updated_at = datetime.utcnow()

        # Atualiza pagamento
        pag.status_pagamento = "pago"
        pag.data_pagamento = c.data_extrato
        pag.forma_pagamento = "transferencia"
        pag.updated_at = datetime.utcnow()
    elif req.membro_id:
        membro = db.query(models.Membro).filter(models.Membro.id == req.membro_id).first()
        if not membro:
            raise HTTPException(status_code=404, detail="Membro não encontrado")
        _baixar_pagamento_mensalidade_por_conciliacao(
            db=db,
            conciliacao=c,
            membro=membro,
            user_id=current_user.id,
            observacao_origem="Baixa manual via conciliação OFX",
        )
    else:
        raise HTTPException(status_code=400, detail="pagamento_id ou membro_id obrigatório")

    db.commit()
    return {"ok": True, "detail": "Pagamento reconciliado com sucesso"}


@app.post("/api/conciliacao/{conc_id}/lancar-despesa", response_model=schemas.ConciliacaoResponse)
def lancar_conciliacao_em_despesa(
    conc_id: str,
    req: schemas.ConciliacaoLancarDespesaRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    conciliacao = _get_conciliacao_or_404(db, conc_id)
    if conciliacao.tipo != "debito":
        raise HTTPException(status_code=400, detail="Apenas lançamentos de débito podem ser enviados para despesas")
    if conciliacao.despesa_id:
        raise HTTPException(status_code=400, detail="Este lançamento já foi enviado para despesas")

    conta = _get_conta_or_400(db, req.conta_id, "saida")
    categoria = (req.categoria or conta.nome or "Outros").strip()
    mes_ref = conciliacao.mes_referencia or (
        conciliacao.data_extrato.strftime("%Y-%m") if conciliacao.data_extrato else date.today().strftime("%Y-%m")
    )
    observacoes = _montar_observacao_conciliacao_lancada(
        conciliacao,
        conciliacao.observacoes,
        req.observacoes,
        "despesa",
    )

    despesa = models.Despesa(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        descricao=(conciliacao.descricao_extrato or "Despesa importada do extrato").strip(),
        categoria=categoria,
        conta_id=conta.id,
        conta_codigo=conta.codigo,
        conta_nome=conta.nome,
        valor=float(conciliacao.valor_extrato or 0),
        data_despesa=conciliacao.data_extrato or date.today(),
        mes_referencia=mes_ref,
        forma_pagamento=(req.forma_pagamento or "extrato_bancario").strip() or "extrato_bancario",
        fornecedor=(req.fornecedor or "").strip() or None,
        nota_fiscal=(req.nota_fiscal or "").strip() or None,
        observacoes=observacoes,
        created_at=datetime.utcnow(),
    )
    db.add(despesa)
    db.flush()
    _sync_transacao_despesa(db, despesa, current_user.id)

    conciliacao.despesa_id = despesa.id
    conciliacao.conciliado = True
    conciliacao.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(conciliacao)
    return conciliacao


@app.post("/api/conciliacao/{conc_id}/lancar-receita", response_model=schemas.ConciliacaoResponse)
def lancar_conciliacao_em_receita(
    conc_id: str,
    req: schemas.ConciliacaoLancarReceitaRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    conciliacao = _get_conciliacao_or_404(db, conc_id)
    if conciliacao.tipo != "credito":
        raise HTTPException(status_code=400, detail="Apenas lançamentos de crédito podem ser enviados para receitas")
    if conciliacao.outra_renda_id:
        raise HTTPException(status_code=400, detail="Este lançamento já foi enviado para receitas")
    if conciliacao.pagamento_id:
        raise HTTPException(status_code=400, detail="Este crédito já está vinculado a uma mensalidade")

    conta = _get_conta_or_400(db, req.conta_id, "entrada")
    categoria = (req.categoria or conta.nome or "Outros").strip()
    mes_ref = conciliacao.mes_referencia or (
        conciliacao.data_extrato.strftime("%Y-%m") if conciliacao.data_extrato else date.today().strftime("%Y-%m")
    )
    observacoes = _montar_observacao_conciliacao_lancada(
        conciliacao,
        conciliacao.observacoes,
        req.observacoes,
        "receita",
    )

    renda = models.OutraRenda(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        descricao=(conciliacao.descricao_extrato or "Receita importada do extrato").strip(),
        categoria=categoria,
        conta_id=conta.id,
        conta_codigo=conta.codigo,
        conta_nome=conta.nome,
        valor=float(conciliacao.valor_extrato or 0),
        data_recebimento=conciliacao.data_extrato or date.today(),
        mes_referencia=mes_ref,
        fonte=(req.fonte or conciliacao.banco or "Extrato bancario").strip(),
        observacoes=observacoes,
        created_at=datetime.utcnow(),
    )
    db.add(renda)
    db.flush()
    _sync_transacao_outra_renda(db, renda, current_user.id)

    conciliacao.outra_renda_id = renda.id
    conciliacao.conciliado = True
    conciliacao.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(conciliacao)
    return conciliacao


@app.post("/api/conciliacao/processar-ofx/{mes_referencia}")
def processar_conciliacao_ofx_mes(
    mes_referencia: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    conciliacoes = db.query(models.Conciliacao).filter(
        models.Conciliacao.mes_referencia == mes_referencia
    ).order_by(models.Conciliacao.data_extrato.asc(), models.Conciliacao.created_at.asc()).all()

    total_creditos_baixados = 0
    total_debitos_lancados = 0
    creditos_sem_match = 0
    debitos_sem_conta = 0

    for conciliacao in conciliacoes:
        if conciliacao.tipo == "credito" and not conciliacao.pagamento_id and _descricao_credito_parece_mensalidade_ofx(conciliacao.descricao_extrato):
            membro = _escolher_membro_para_credito_ofx(db, conciliacao)
            if membro:
                pagamento = _baixar_pagamento_mensalidade_por_conciliacao(
                    db=db,
                    conciliacao=conciliacao,
                    membro=membro,
                    user_id=current_user.id,
                    observacao_origem=f"Baixa automática via processamento OFX ({mes_referencia})",
                    automatico=True,
                )
                if pagamento:
                    total_creditos_baixados += 1
                else:
                    creditos_sem_match += 1
            else:
                creditos_sem_match += 1

        if conciliacao.tipo == "debito" and not conciliacao.despesa_id:
            conta = _inferir_conta_despesa_ofx(db, conciliacao.descricao_extrato)
            if conta:
                _lancar_despesa_por_conciliacao(
                    db=db,
                    conciliacao=conciliacao,
                    conta=conta,
                    current_user=current_user,
                    fornecedor=conciliacao.descricao_extrato,
                    forma_pagamento="extrato_bancario",
                    observacoes_extra=f"Lançamento automático via processamento OFX ({mes_referencia})",
                )
                total_debitos_lancados += 1
            else:
                debitos_sem_conta += 1

    db.commit()
    return {
        "ok": True,
        "mes_referencia": mes_referencia,
        "total_creditos_baixados": total_creditos_baixados,
        "total_debitos_lancados": total_debitos_lancados,
        "creditos_sem_match": creditos_sem_match,
        "debitos_sem_conta": debitos_sem_conta,
    }


@app.put("/api/conciliacao/{conc_id}", response_model=schemas.ConciliacaoResponse)
def update_conciliacao(
    conc_id: str,
    req: schemas.ConciliacaoUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Atualiza lançamento: vincula pagamento ou altera status"""
    c = db.query(models.Conciliacao).filter(models.Conciliacao.id == conc_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Lançamento não encontrado")

    nova_data_extrato = req.data_extrato or c.data_extrato

    # Se vincular um pagamento e marcar como conciliado, atualiza o pagamento
    if req.pagamento_id and req.conciliado:
        pag = db.query(models.Pagamento).filter(models.Pagamento.id == req.pagamento_id).first()
        if pag:
            pag.status_pagamento = "pago"
            pag.data_pagamento = nova_data_extrato
            pag.forma_pagamento = "transferencia"  # default para extrato bancário
            pag.updated_at = datetime.utcnow()

    for k, v in req.dict(exclude_none=True).items():
        setattr(c, k, v)
    c.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(c)
    return c


@app.delete("/api/conciliacao/{conc_id}")
def delete_conciliacao(
    conc_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Remove lançamento bancário"""
    c = db.query(models.Conciliacao).filter(models.Conciliacao.id == conc_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Lançamento não encontrado")
    db.delete(c)
    db.commit()
    return {"ok": True}


def _parse_valor_extrato(valor_raw: str) -> float:
    valor_limpo = (valor_raw or "").replace("R$", "").replace(" ", "").strip()
    if not valor_limpo:
        return 0.0

    if "," in valor_limpo and "." in valor_limpo:
        valor_limpo = valor_limpo.replace(".", "").replace(",", ".")
    elif "," in valor_limpo:
        valor_limpo = valor_limpo.replace(",", ".")

    return float(valor_limpo)


def _parse_data_ofx(data_raw: str) -> date:
    digits = "".join(ch for ch in (data_raw or "") if ch.isdigit())
    if len(digits) < 8:
        raise ValueError("DATA OFX invalida")
    return datetime.strptime(digits[:8], "%Y%m%d").date()


def _parse_data_extrato(data_raw: str) -> date:
    valor = (data_raw or "").strip()
    if not valor:
        raise ValueError("DATA invalida")

    # Remove timezone/textos adicionais comuns em exportacoes.
    valor = valor.replace("T", " ").split("[")[0].strip()

    formatos = [
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d/%m/%Y",
        "%d/%m/%y",
        "%d-%m-%Y",
        "%d-%m-%y",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
    ]
    for fmt in formatos:
        try:
            return datetime.strptime(valor, fmt).date()
        except Exception:
            continue

    # Fallback: pega apenas a parte de data antes do espaco.
    primeira_parte = valor.split(" ")[0]
    for fmt in ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"]:
        try:
            return datetime.strptime(primeira_parte, fmt).date()
        except Exception:
            continue

    raise ValueError("DATA invalida")


def _extrair_data_valida_yyyymmdd(valor_raw: str) -> Optional[date]:
    candidatos = re.findall(r"20\d{6}", valor_raw or "")
    for candidato in candidatos:
        try:
            return datetime.strptime(candidato, "%Y%m%d").date()
        except ValueError:
            continue
    return None


def _extrair_data_header_dabb(texto: str) -> Optional[date]:
    for raw_line in (texto or "").splitlines():
        line = raw_line.rstrip("\r\n").lstrip("\ufeff ").rstrip()
        if not line.startswith("A"):
            continue

        # Tenta primeiro datas YYYYMMDD do cabeçalho.
        data_header = _extrair_data_valida_yyyymmdd(line)
        if data_header:
            return data_header

        # Fallback para DDMMAAAA caso o banco use outro layout.
        candidatos = re.findall(r"\d{8}", line)
        for candidato in candidatos:
            try:
                return datetime.strptime(candidato, "%d%m%Y").date()
            except ValueError:
                continue
    return None


def _normalizar_header_csv(valor: str) -> str:
    norm = unicodedata.normalize("NFKD", (valor or "")).encode("ascii", "ignore").decode().lower().strip()
    norm = re.sub(r"\s+", " ", norm)
    return norm


def _escolher_delimitador_csv(header_line: str) -> str:
    if header_line.count(";") > header_line.count(","):
        return ";"
    if header_line.count("\t") > 0:
        return "\t"
    return ","


def _encontrar_inicio_csv(lines: List[str]) -> int:
    candidatos = [
        "data", "descricao", "descricao lancamento", "historico", "detalhes", "lancamento", "valor", "tipo"
    ]
    for idx, line in enumerate(lines[:20]):
        header_norm = _normalizar_header_csv(line)
        hits = sum(1 for c in candidatos if c in header_norm)
        if hits >= 2:
            return idx
    return 0


def _valor_por_alias(row: dict, aliases: List[str]) -> str:
    for key, value in row.items():
        key_norm = _normalizar_header_csv(key)
        if key_norm in aliases:
            return (value or "").strip()
    return ""


def _normalizar_texto_chave(valor: Optional[str]) -> str:
    txt = unicodedata.normalize("NFKD", (valor or "")).encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"\s+", " ", txt)


def _buscar_duplicado_conciliacao(
    db: Session,
    data_extrato: date,
    valor_extrato: float,
    banco: str,
    tipo: str,
    numero_documento: Optional[str],
    descricao_extrato: Optional[str],
):
    valor_abs = abs(float(valor_extrato or 0))
    banco_norm = (banco or "").strip()
    tipo_norm = (tipo or "").strip().lower()
    numero_doc_norm = (numero_documento or "").strip()
    descricao_norm = _normalizar_texto_chave(descricao_extrato)

    q = db.query(models.Conciliacao).filter(
        models.Conciliacao.data_extrato == data_extrato,
        models.Conciliacao.valor_extrato == valor_abs,
        models.Conciliacao.banco == banco_norm,
        models.Conciliacao.tipo == tipo_norm,
    )

    # Para DABB, o mesmo recebimento pode aparecer em REM e RET com numero_documento
    # diferente. Nesse caso a chave prática é descrição + data + valor + tipo + banco.
    if descricao_norm.startswith("mensalidade dabb "):
        candidatos_dabb = q.all()
        for cand in candidatos_dabb:
            if _normalizar_texto_chave(cand.descricao_extrato) == descricao_norm:
                return cand

    if numero_doc_norm:
        return q.filter(models.Conciliacao.numero_documento == numero_doc_norm).first()

    candidatos = q.filter(
        or_(
            models.Conciliacao.numero_documento.is_(None),
            models.Conciliacao.numero_documento == "",
        )
    ).all()
    for cand in candidatos:
        if _normalizar_texto_chave(cand.descricao_extrato) == descricao_norm:
            return cand
    return None


def _indexar_conciliacoes_dabb(db: Session) -> dict[tuple, models.Conciliacao]:
    """Débitos já importados por (código, data do débito no arquivo, valor). A data
    vem da linha original porque `data_extrato` guarda a data do crédito em conta."""
    indice = {}
    for c in db.query(models.Conciliacao).filter(
        models.Conciliacao.tipo == "credito",
        models.Conciliacao.observacoes.like("%codigo_dabb=%"),
    ).all():
        tx = _linha_dabb_das_observacoes(c.observacoes)
        data_match = re.search(r"data_debito=(\d{4}-\d{2}-\d{2})", c.observacoes or "")
        if tx:
            data_debito = tx["data"]
        elif data_match:
            data_debito = date.fromisoformat(data_match.group(1))
        else:
            data_debito = c.data_extrato
        indice[(
            _extrair_codigo_dabb_das_observacoes(c.observacoes), data_debito, round(float(c.valor_extrato or 0), 2)
        )] = c
    return indice


def _conciliacao_tem_baixa(db: Session, conciliacao: models.Conciliacao) -> bool:
    if conciliacao.outra_renda_id:
        return True
    return bool(conciliacao.pagamento_id) and db.query(models.Pagamento.id).filter(
        models.Pagamento.id == conciliacao.pagamento_id
    ).first() is not None


def _registrar_debito_recusado(
    db: Session,
    recusados: list[dict],
    existente: Optional[models.Conciliacao],
    codigo_dabb: str,
    data_debito: date,
    valor: float,
    motivo: str,
) -> None:
    """O banco não debitou: não é recebimento. Se uma importação antiga gravou essa
    linha como crédito e não há baixa, retira; se há baixa, só avisa."""
    membro = db.query(models.Membro).filter(
        models.Membro.codigo_dabb.in_(_variantes_codigo_dabb(codigo_dabb))
    ).first()
    baixa_indevida = bool(existente) and _conciliacao_tem_baixa(db, existente)
    if existente and not baixa_indevida:
        db.delete(existente)
        db.flush()
    recusados.append({
        "codigo_dabb": codigo_dabb,
        "nome": membro.nome_completo if membro else None,
        "data": data_debito.isoformat(),
        "valor": valor,
        "motivo": motivo,
        "baixa_indevida": baixa_indevida,
    })


def _data_credito_dabb_or_400(data_lancamento: Optional[str], datas_debito: list[date]) -> date:
    """Data em que o banco creditou o convênio. Obrigatória: o crédito cai dias após
    o débito, quase sempre no mês seguinte, e o balancete segue o crédito."""
    if not (data_lancamento or "").strip():
        raise HTTPException(
            status_code=400,
            detail='Informe a data do crédito em conta (linha "CREDITO CONVENIO" do extrato) '
                   "na tela Receitas de Mensalidades antes de importar o retorno do débito automático.",
        )
    try:
        data_credito = datetime.strptime(data_lancamento.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Data de lançamento inválida (use AAAA-MM-DD)")
    if datas_debito:
        ultimo = max(datas_debito)
        if not 0 <= (data_credito - ultimo).days <= 15:
            raise HTTPException(
                status_code=400,
                detail=f"A data do crédito ({data_credito:%d/%m/%Y}) não combina com a data do débito no arquivo "
                       f"({ultimo:%d/%m/%Y}). Confira no extrato: o crédito cai poucos dias depois do débito.",
            )
    return data_credito


def _descricao_indica_linha_saldo(descricao: Optional[str]) -> bool:
    txt = _normalizar_texto_chave(descricao)
    if not txt:
        return False

    if txt in {"saldo", "saldo do dia", "saldo anterior"}:
        return True

    if txt.replace(" ", "") == "saldo":
        return True

    return txt.startswith("saldo ") or " saldo " in f" {txt} "


def _extrair_tag_ofx(bloco: str, tag: str) -> str:
    match = re.search(rf"<{tag}>([^<\r\n]+)", bloco, re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _decode_uploaded_text(contents: bytes) -> str:
    # Alguns bancos exportam OFX em UTF-8 com BOM, CP1252/Latin-1 ou UTF-16.
    # Evita tentar UTF-16 cedo demais, porque arquivos CP1252 podem decodificar
    # sem erro em UTF-16 e virar texto ilegível.
    if contents.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in contents[:256]:
        try:
            return contents.decode("utf-16")
        except Exception:
            pass

    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return contents.decode(encoding)
        except Exception:
            continue
    return contents.decode("utf-8", errors="ignore")


def _normalizar_codigo_dabb(valor: Optional[str]) -> str:
    return re.sub(r"\D", "", (valor or "").strip())


def _variantes_codigo_dabb(valor: Optional[str]) -> set[str]:
    codigo = _normalizar_codigo_dabb(valor)
    if not codigo:
        return set()
    sem_zeros = codigo.lstrip("0")
    variantes = {codigo}
    if sem_zeros:
        variantes.add(sem_zeros)
    return variantes


def _extrair_codigo_dabb_das_observacoes(observacoes: Optional[str]) -> str:
    texto = observacoes or ""
    match = re.search(r"codigo_dabb=(\d+)", texto)
    return _normalizar_codigo_dabb(match.group(1) if match else "")


def _extrair_float_dabb_das_observacoes(observacoes: Optional[str], chave: str) -> Optional[float]:
    texto = observacoes or ""
    match = re.search(rf"{re.escape(chave)}=([0-9]+(?:\.[0-9]+)?)", texto)
    if not match:
        return None
    try:
        return round(float(match.group(1)), 2)
    except (TypeError, ValueError):
        return None


def _snapshot_dabb_da_conciliacao(
    db: Session,
    conciliacao: models.Conciliacao,
    membro: models.Membro,
) -> tuple[float, float]:
    mensalidade_snapshot = _extrair_float_dabb_das_observacoes(conciliacao.observacoes, "mensalidade_snapshot")
    taxa_snapshot = _extrair_float_dabb_das_observacoes(conciliacao.observacoes, "taxa_bancaria_snapshot")

    if mensalidade_snapshot is None:
        mensalidade_snapshot = _valor_mensalidade_dabb_membro(db, membro, conciliacao.mes_referencia)
    if taxa_snapshot is None:
        taxa_snapshot = round(_get_dabb_taxa_bimestral(db), 2)

    return mensalidade_snapshot, taxa_snapshot


def _anexar_snapshot_dabb_observacoes(
    conciliacao: models.Conciliacao,
    valor_mensalidade: float,
    taxa_bancaria: float,
    competencias: Optional[list[str]] = None,
) -> None:
    observacoes = conciliacao.observacoes or ""
    complementos = []

    if "mensalidade_snapshot=" not in observacoes:
        complementos.append(f"mensalidade_snapshot={round(float(valor_mensalidade or 0), 2):.2f}")
    if "taxa_bancaria_snapshot=" not in observacoes:
        complementos.append(f"taxa_bancaria_snapshot={round(float(taxa_bancaria or 0), 2):.2f}")
    if competencias and "competencias_snapshot=" in observacoes:
        observacoes = re.sub(
            r"competencias_snapshot=[0-9,\-]+", f"competencias_snapshot={','.join(competencias)}", observacoes
        )
        conciliacao.observacoes = observacoes
    elif competencias:
        complementos.append(f"competencias_snapshot={','.join(competencias)}")

    if complementos:
        conciliacao.observacoes = observacoes + ((" | " if observacoes else "")) + " | ".join(complementos)


def _competencias_snapshot_de_observacoes(observacoes: Optional[str]) -> Optional[list[str]]:
    if not observacoes:
        return None
    match = re.search(r"competencias_snapshot=([0-9,\-]+)", observacoes)
    if not match:
        return None
    return [c for c in match.group(1).split(",") if c]


def _indexar_membros_por_codigo_dabb(db: Session) -> dict[str, list[models.Membro]]:
    indice = defaultdict(list)
    membros = db.query(models.Membro).filter(
        models.Membro.status == "ativo",
        models.Membro.codigo_dabb.isnot(None),
        models.Membro.codigo_dabb != ""
    ).all()
    for membro in membros:
        for variante in _variantes_codigo_dabb(membro.codigo_dabb):
            indice[variante].append(membro)
    return indice


# Códigos de retorno do débito automático (layout FEBRABAN 150, registro F).
# Só estes significam que o dinheiro entrou; qualquer outro é débito recusado.
DABB_RETORNOS_DEBITADOS = {"00", "31"}
DABB_MOTIVOS_RECUSA = {
    "01": "sem saldo na conta",
    "02": "conta não cadastrada",
    "04": "outras restrições",
    "10": "agência em encerramento",
    "12": "valor inválido",
    "13": "data de lançamento inválida",
    "14": "agência inválida",
    "15": "conta inválida",
    "18": "data do débito anterior à do processamento",
    "30": "sem contrato de débito automático",
}


def _motivo_recusa_dabb(codigo_retorno: Optional[str]) -> Optional[str]:
    """None se o débito foi efetuado; senão, o motivo da recusa."""
    if not codigo_retorno or codigo_retorno in DABB_RETORNOS_DEBITADOS:
        return None
    return DABB_MOTIVOS_RECUSA.get(codigo_retorno, f"código de retorno {codigo_retorno}")


def _linha_dabb_das_observacoes(observacoes: Optional[str]) -> Optional[dict]:
    """Relê a linha original do RET guardada na conciliação."""
    match = re.search(r"linha=([EF][^|\n]*)", observacoes or "")
    if not match:
        return None
    try:
        return _parse_linha_dabb(match.group(1))
    except ValueError:
        return None


def _extrair_codigo_barras_dabb(payload: str, data_tx: date) -> Optional[str]:
    payload = re.sub(r"\D", "", (payload or "").strip())
    if not payload:
        return None

    data_token = data_tx.strftime("%Y%m%d")
    data_idx = payload.find(data_token)
    if data_idx <= 0:
        return None

    codigo_barras = payload[:data_idx]
    return codigo_barras or None


def _extrair_data_dabb_payload(payload: str, data_fallback: Optional[date] = None) -> Optional[date]:
    def _data_plausivel(candidato_data: date) -> bool:
        # O payload é um blob numérico sem separadores; qualquer sequência de 8
        # dígitos pode "parecer" uma data válida por coincidência (valor,
        # documento etc.). Ancora a busca na data do cabeçalho do arquivo
        # (ou, na falta dela, num horizonte razoável) para descartar esses
        # falsos positivos em vez de aceitar uma data completamente errada.
        if data_fallback:
            return abs((candidato_data - data_fallback).days) <= 120
        hoje = date.today()
        return date(2000, 1, 1) <= candidato_data <= date(hoje.year + 1, 12, 31)

    # No layout observado, a data costuma iniciar na posição 18 do payload.
    if len(payload) >= 26:
        candidato_fixo = payload[18:26]
        for formato in ("%Y%m%d", "%d%m%Y"):
            try:
                data_tx = datetime.strptime(candidato_fixo, formato).date()
            except ValueError:
                continue
            if _data_plausivel(data_tx):
                return data_tx

    candidatos = []

    candidatos.extend(re.findall(r"20\d{6}", payload or ""))

    # Alguns arquivos podem trazer DDMMAAAA.
    candidatos.extend(re.findall(r"\d{8}", payload or ""))

    vistos = set()
    for candidato in candidatos:
        if candidato in vistos:
            continue
        vistos.add(candidato)
        for formato in ("%Y%m%d", "%d%m%Y"):
            try:
                data_tx = datetime.strptime(candidato, formato).date()
            except ValueError:
                continue
            if _data_plausivel(data_tx):
                return data_tx

    return data_fallback


def _parse_linha_dabb(line: str, data_fallback: Optional[date] = None) -> dict:
    line_normalized = (line or "").rstrip("\r\n").lstrip("\ufeff ").rstrip()
    if not line_normalized or line_normalized[:1] not in {"E", "F"}:
        raise ValueError("registro_nao_detalhe")

    match = re.match(r"^(?P<tipo_registro>[EF])(?P<codigo>\d{8,20})\s+(?P<payload>\d\S*)\s*(?P<status>\d)?$", line_normalized)
    if not match:
        raise ValueError("layout_invalido")

    codigo_dabb = _normalizar_codigo_dabb(match.group("codigo"))
    if not codigo_dabb:
        raise ValueError("codigo_dabb_invalido")

    payload = match.group("payload") or ""
    data_tx = _extrair_data_dabb_payload(payload, data_fallback=data_fallback)
    if not data_tx:
        raise ValueError("data_invalida")

    codigo_barras = _extrair_codigo_barras_dabb(payload, data_tx)
    data_token = data_tx.strftime("%Y%m%d")
    data_idx = payload.find(data_token)
    if data_idx < 0:
        raise ValueError("data_nao_localizada")

    depois_data = payload[data_idx + len(data_token):]
    # Após a data: valor com 15 dígitos (2 decimais) e código de retorno com 2.
    if not re.match(r"\d{17}", depois_data):
        raise ValueError("valor_invalido")

    valor_tx = round(int(depois_data[:15]) / 100, 2)
    codigo_retorno = depois_data[15:17] if match.group("tipo_registro") == "F" else None
    numero_documento = depois_data[16:] or None

    return {
        "data": data_tx,
        "valor": valor_tx,
        "tipo": "credito",
        "descricao": f"Mensalidade DABB {codigo_dabb}",
        "numero_documento": numero_documento,
        "codigo_dabb": codigo_dabb,
        "codigo_barras": codigo_barras,
        "linha_original": line_normalized,
        "tipo_registro": match.group("tipo_registro"),
        "codigo_retorno": codigo_retorno,
    }


def _iterar_transacoes_pdf_bb(texto: str):
    blocos = [
        bloco for bloco in re.split(r"(?=Nome[. ]*:)", texto or "")
        if bloco.strip().startswith("Nome")
    ]

    for bloco in blocos:
        nome_match = re.search(r"Nome[. ]*:\s*(.*)", bloco, flags=re.IGNORECASE)
        codigo_match = re.search(
            r"Identifica(?:dor|[çc][ãa]o) P/d[ée]bito:\s*(\d+)",
            bloco,
            flags=re.IGNORECASE,
        )
        banco_match = re.search(r"Banco[. ]*:\s*(.*)", bloco, flags=re.IGNORECASE)
        data_valor_match = re.search(
            r"Data[. ]*:\s*(\d{2}/\d{2}/\d{4})\s+Valor:\s*([\d.,]+)",
            bloco,
            flags=re.IGNORECASE,
        )

        codigo_dabb = _normalizar_codigo_dabb(codigo_match.group(1) if codigo_match else None)
        data_raw = (data_valor_match.group(1) if data_valor_match else "").strip()
        valor_raw = (data_valor_match.group(2) if data_valor_match else "").strip()

        try:
            data_tx = datetime.strptime(data_raw, "%d/%m/%Y").date()
            valor_tx = _parse_valor_extrato(valor_raw)
        except Exception:
            data_tx = None
            valor_tx = None

        situacao_match = re.search(r"Situa(?:ç|c)ão[. ]*:\s*(.*)", bloco, flags=re.IGNORECASE)
        situacao = (situacao_match.group(1) if situacao_match else "").strip()
        recusado = re.match(r"D[ée]bito n[ãa]o efetuado[\s-]*(.*)", situacao, flags=re.IGNORECASE)

        yield {
            "motivo_recusa": (recusado.group(1).strip() or "débito não efetuado") if recusado else None,
            "data": data_tx,
            "valor": abs(float(valor_tx or 0)) if valor_tx is not None else None,
            "tipo": "credito",
            "descricao": f"Mensalidade DABB {codigo_dabb}" if codigo_dabb else "Mensalidade DABB",
            "numero_documento": None,
            "codigo_dabb": codigo_dabb,
            "nome": (nome_match.group(1) if nome_match else "").strip(),
            "banco_linha": (banco_match.group(1) if banco_match else "").strip(),
            "bloco_original": bloco,
            "tipo_registro": "PDF",
        }


def _quantidade_meses_cobertos_pelo_valor(valor_disponivel: float, valor_mensalidade: float) -> int:
    """Quantas mensalidades (do valor atual do membro) cabem no valor recebido, com tolerância para mensalidades individuais e pagamentos acumulados/multimeses."""
    if valor_mensalidade <= 0 or valor_disponivel <= 0:
        return 0

    if abs(valor_disponivel - valor_mensalidade) <= 2.00:
        return 1

    quantidade = int(round(valor_disponivel / valor_mensalidade))
    if quantidade <= 0:
        return 0

    diferenca = abs(valor_disponivel - round(valor_mensalidade * quantidade, 2))
    if diferenca <= 0.05:
        return quantidade

    if valor_disponivel >= 1.5 * valor_mensalidade:
        if diferenca <= valor_mensalidade:
            return quantidade
        quantidade_piso = int(valor_disponivel // valor_mensalidade)
        if quantidade_piso >= 1:
            return quantidade_piso

    return quantidade



def _pagamento_ja_lancado_para_credito(
    db: Session, conciliacao: models.Conciliacao, membro: models.Membro
) -> tuple[Optional[models.Pagamento], bool]:
    """Procura o pagamento digitado à mão para este mesmo crédito do extrato: mesma
    soma, até 5 dias de diferença, não ligado a outro lançamento bancário.

    Devolve (pagamento, duvida). `duvida`: há lançamento ainda não ligado no mesmo
    mês com outro valor; pode ser este dinheiro digitado junto com outro depósito."""
    if not conciliacao.data_extrato:
        return None, False
    ligados = {
        pid for (pid,) in db.query(models.Conciliacao.pagamento_id).filter(
            models.Conciliacao.pagamento_id.isnot(None), models.Conciliacao.id != conciliacao.id
        )
    }
    por_data = defaultdict(list)
    for pag in db.query(models.Pagamento).filter(
        models.Pagamento.membro_id == membro.id, models.Pagamento.status_pagamento == "pago"
    ).order_by(models.Pagamento.mes_referencia):
        data_caixa = pag.data_credito_banco or pag.data_pagamento
        if data_caixa:
            por_data[data_caixa].append(pag)

    valor = float(conciliacao.valor_extrato or 0)
    duvida = False
    for data_caixa, pags in sorted(por_data.items(), key=lambda i: abs((i[0] - conciliacao.data_extrato).days)):
        if any(p.id in ligados for p in pags):
            continue
        perto = abs((data_caixa - conciliacao.data_extrato).days) <= 5
        if perto and abs(sum(float(p.valor_pago or 0) for p in pags) - valor) < 0.01:
            return pags[-1], False
        mesmo_mes = (data_caixa.year, data_caixa.month) == (
            conciliacao.data_extrato.year, conciliacao.data_extrato.month
        )
        duvida = duvida or perto or mesmo_mes
    return None, duvida


def _baixar_pagamento_mensalidade_por_conciliacao(
    db: Session,
    conciliacao: models.Conciliacao,
    membro: models.Membro,
    user_id: str,
    observacao_origem: str,
    automatico: bool = False,
) -> Optional[models.Pagamento]:
    """Baixa um crédito do extrato sem nunca gravar por cima de mês já pago.

    Se o crédito já foi digitado à mão, só faz a ligação. No processamento automático
    só baixa o que não deixa dúvida (mês em aberto e valor que fecha com as
    mensalidades); o resto devolve None e fica pendente para conferência. Quando a
    pessoa confirmou o associado, usa os meses em aberto."""
    mes_ref = conciliacao.mes_referencia or (
        conciliacao.data_extrato.strftime("%Y-%m") if conciliacao.data_extrato else None
    )
    if not mes_ref:
        raise ValueError("Mes de referencia nao identificado para a conciliacao")

    if _extrair_codigo_dabb_das_observacoes(conciliacao.observacoes):
        return _baixar_pagamentos_dabb_por_competencias_inferidas(
            db=db,
            conciliacao=conciliacao,
            membro=membro,
            competencias=_inferir_competencias_dabb_por_conciliacao(db, conciliacao, membro),
            user_id=user_id,
            observacao_origem=observacao_origem,
        )[-1]

    ja_lancado, duvida = _pagamento_ja_lancado_para_credito(db, conciliacao, membro)
    if ja_lancado:
        conciliacao.pagamento_id = ja_lancado.id
        conciliacao.conciliado = True
        conciliacao.observacoes = (
            (conciliacao.observacoes + "\n") if conciliacao.observacoes else ""
        ) + f"Ligado ao pagamento já lançado de {membro.nome_completo}"
        conciliacao.updated_at = datetime.utcnow()
        db.flush()
        return ja_lancado

    valor_extrato = round(float(conciliacao.valor_extrato or 0), 2)
    pagas = _meses_pagos(db, membro.id)
    competencias = _competencias_por_soma_exata(db, membro, mes_ref, valor_extrato, pagas)

    if automatico:
        motivo = None
        if mes_ref in pagas:
            motivo = f"mês {mes_ref} já está pago"
        elif duvida:
            motivo = "já há lançamento no mês com outro valor"
        elif not competencias:
            motivo = "valor não fecha com as mensalidades em aberto"
        if motivo:
            aviso = f"Conferir crédito de {membro.nome_completo}: {motivo}."
            if aviso not in (conciliacao.observacoes or ""):
                conciliacao.observacoes = (
                    (conciliacao.observacoes + "\n") if conciliacao.observacoes else ""
                ) + aviso
            return None

    if not competencias:
        quantidade_meses = _quantidade_meses_cobertos_pelo_valor(
            valor_extrato, _valor_mensalidade_dabb_membro(db, membro, mes_ref)
        )
        if quantidade_meses <= 1 and mes_ref not in pagas:
            competencias = [mes_ref]
        else:
            competencias = _competencias_para_cobrir(
                db, membro, mes_ref, max(1, quantidade_meses), incluir_mes_pago=False
            )

    return _baixar_pagamentos_dabb_por_competencias_inferidas(
        db=db,
        conciliacao=conciliacao,
        membro=membro,
        competencias=competencias,
        user_id=user_id,
        observacao_origem=observacao_origem,
        forma_pagamento="debito_automatico",
    )[-1]


MAX_ANOS_RETROATIVOS_SEM_FILIACAO = 3
# Início da operação em produção: dados/competências anteriores a este mês são
# ignorados em relatórios de devedores/atraso (histórico de 2025 e anos
# anteriores não deve gerar cobrança nem aparecer como pendência).
MES_INICIO_OPERACAO = "2026-01"


def _competencias_em_aberto_ate_mes(
    db: Session,
    membro: models.Membro,
    mes_fim: str,
) -> list[str]:
    """Competências em aberto (não pagas) até `mes_fim`, incluindo atraso de anos
    anteriores - não apenas do ano civil de `mes_fim`. O início da busca é a data
    de filiação do membro quando conhecida; sem ela, limita-se a um horizonte de
    MAX_ANOS_RETROATIVOS_SEM_FILIACAO anos para não escanear o histórico inteiro.
    Nunca considera competências anteriores a MES_INICIO_OPERACAO.
    """
    ano_fim, _ = _parse_mes_referencia_or_400(mes_fim)
    limite_filiacao = membro.data_filiacao.strftime("%Y-%m") if membro.data_filiacao else None
    mes_inicio = limite_filiacao or f"{ano_fim - MAX_ANOS_RETROATIVOS_SEM_FILIACAO}-01"
    if mes_inicio < MES_INICIO_OPERACAO:
        mes_inicio = MES_INICIO_OPERACAO
    if mes_inicio > mes_fim:
        return []

    ano_inicio, _ = _parse_mes_referencia_or_400(mes_inicio)
    meses_considerados = _meses_entre(mes_inicio, mes_fim)

    pagas: set[str] = set()
    for ano in range(ano_inicio, ano_fim + 1):
        pagas |= _competencias_pagamento_pagas_no_ano(db, membro.id, ano)

    return [mes for mes in meses_considerados if mes not in pagas]


def _meses_pagos(db: Session, membro_id: str, ignorar_pagamento_id: Optional[str] = None) -> set[str]:
    q = db.query(models.Pagamento.mes_referencia).filter(
        models.Pagamento.membro_id == membro_id,
        models.Pagamento.status_pagamento == "pago",
    )
    if ignorar_pagamento_id:
        q = q.filter(models.Pagamento.id != ignorar_pagamento_id)
    return {mes for (mes,) in q.all()}


def _competencias_por_soma_exata(
    db: Session, membro: models.Membro, mes_fim: str, valor: float, pagas: set[str], folga: float = 0.05
) -> list[str]:
    """Meses em aberto, de `mes_fim` para trás, cuja soma das mensalidades (cada uma
    com o valor da sua época) dá `valor`. Lista vazia se nenhuma soma fecha."""
    ano_fim, _ = _parse_mes_referencia_or_400(mes_fim)
    escolhidas: list[str] = []
    soma = 0.0
    for mes in reversed(_meses_entre(f"{ano_fim - 2}-01", mes_fim)):
        if mes in pagas:
            continue
        escolhidas.append(mes)
        soma = round(soma + _mensalidades_dabb_por_competencia(db, membro, [mes])[0], 2)
        if abs(valor - soma) <= folga:
            return sorted(escolhidas)
        if soma > valor:
            break
    return []


def _inferir_competencias_dabb_por_conciliacao(
    db: Session,
    conciliacao: models.Conciliacao,
    membro: models.Membro,
) -> list[str]:
    """Meses que um débito automático quita. Nunca devolve mês já pago por outro
    recebimento: há um registro por associado+mês e gravar por cima apagaria o
    dinheiro anterior.

    Primeiro procura, do fim do bimestre para trás, os meses em aberto cuja soma
    das mensalidades (cada uma com o valor da sua época) dá o valor debitado - ex.:
    2 x 33 + 2 x 35 quando há atraso de antes do reajuste. Sem soma exata, usa a
    quantidade de meses que cabe no valor."""
    mes_ref = conciliacao.mes_referencia or (
        conciliacao.data_extrato.strftime("%Y-%m") if conciliacao.data_extrato else None
    )
    if not mes_ref:
        return []

    valor_mensalidade, taxa_bancaria = _snapshot_dabb_da_conciliacao(db, conciliacao, membro)
    valor = round(float(conciliacao.valor_extrato or 0) - taxa_bancaria, 2)
    _, mes_fim = _normalizar_inicio_bimestre(mes_ref)
    # O próprio pagamento desta conciliação (baixa sendo refeita) não é conflito.
    pagas = _meses_pagos(db, membro.id, ignorar_pagamento_id=conciliacao.pagamento_id)

    # A folga cobre a taxa repetida quando o débito junta dois bimestres.
    exatas = _competencias_por_soma_exata(db, membro, mes_fim, valor, pagas, folga=taxa_bancaria + 0.05)
    if exatas:
        return exatas

    quantidade = max(1, _quantidade_meses_cobertos_pelo_valor(valor, valor_mensalidade))
    return _competencias_para_cobrir(db, membro, mes_fim, quantidade, incluir_mes_pago=False)


def _ratear_valor_por_mensalidades_do_mes(valor_total: float, mensalidades: list[float]) -> list[float]:
    """Rateia o valor pago respeitando a mensalidade de cada competência.

    Valor completo: cada mês recebe sua mensalidade e a sobra pequena (taxa,
    centavos) fica no último. Valor menor ou sobra grande: divide proporcional às
    mensalidades. A soma sempre bate exatamente com o valor recebido.
    """
    valor_total = round(float(valor_total or 0), 2)
    esperados = [round(float(v or 0), 2) for v in mensalidades]
    total_esperado = round(sum(esperados), 2)
    if total_esperado <= 0:
        base = round(valor_total / len(esperados), 2)
        valores = [base for _ in esperados]
    else:
        diferenca = round(valor_total - total_esperado, 2)
        if 0 <= diferenca <= min(esperados):
            valores = list(esperados)
        else:
            valores = [round(valor_total * e / total_esperado, 2) for e in esperados]
    valores[-1] = round(valores[-1] + round(valor_total - sum(valores), 2), 2)
    return valores


def _ratear_valor_dabb_por_competencias(
    valor_total: float,
    competencias: list[str],
    valor_mensalidade: float = 35.0,
    taxa_bancaria: float = 0.0,
    valores_mensalidade: Optional[list[float]] = None,
) -> tuple[list[float], float]:
    """Retorna a lista de valores por competência (usando o valor padrão R$ 35,00 / R$ 36,00 por mês) e eventual saldo excedente.

    Com `valores_mensalidade` (um valor por competência, ex.: meses antes e depois
    de um reajuste), cada mês recebe a mensalidade da sua época.
    """
    if not competencias:
        return [], 0.0

    if valores_mensalidade and len(valores_mensalidade) == len(competencias):
        return _ratear_valor_por_mensalidades_do_mes(valor_total, valores_mensalidade), 0.0

    valor_total = round(float(valor_total or 0), 2)
    val_mensal = round(float(valor_mensalidade or 0), 2)
    if val_mensal <= 0:
        val_mensal = 35.0

    val_taxa = round(float(taxa_bancaria or 0), 2)
    valor_alocado_padrao = round(val_mensal + val_taxa, 2)
    quantidade = len(competencias)

    total_esperado = round(quantidade * valor_alocado_padrao, 2)

    if valor_total >= total_esperado:
        valores = [valor_alocado_padrao for _ in competencias]
    else:
        valor_base = round(valor_total / quantidade, 2)
        valores = [valor_base for _ in competencias]

    # O valor pago precisa bater exatamente com o total recebido (regime de
    # caixa) para não distorcer balancete/relatório de entradas do mês:
    # nenhuma diferença é descartada.
    diferenca = round(valor_total - sum(valores), 2)

    # Excedente pequeno (arredondamento, taxa bancária, crédito/débito de poucos
    # reais) fica na última competência, como antes. Um excedente grande — sinal
    # de valor pago acima do previsto para a quantidade de meses — NUNCA pode ser
    # concentrado num único mês (gerava linhas do tipo R$ 980,00): é espalhado por
    # igual entre todas as competências, mantendo a soma exata.
    if abs(diferenca) > val_mensal and quantidade > 1:
        valor_base = round(valor_total / quantidade, 2)
        valores = [valor_base for _ in competencias]
        ajuste = round(valor_total - valor_base * quantidade, 2)
        valores[-1] = round(valores[-1] + ajuste, 2)
    else:
        valores[-1] = round(valores[-1] + diferenca, 2)
    return valores, 0.0


def _baixar_pagamentos_dabb_por_competencias_inferidas(
    db: Session,
    conciliacao: models.Conciliacao,
    membro: models.Membro,
    competencias: list[str],
    user_id: str,
    observacao_origem: str,
    forma_pagamento: str = "debito_automatico_bimestral",
):
    if not competencias:
        raise ValueError("Nenhuma competência DABB foi informada para a baixa")

    valor_mensalidade, taxa_bancaria = _snapshot_dabb_da_conciliacao(db, conciliacao, membro)
    valor_extrato = round(float(conciliacao.valor_extrato or 0), 2)
    codigo_dabb_em_obs = _extrair_codigo_dabb_das_observacoes(conciliacao.observacoes)
    taxa_bancaria_aplicada = taxa_bancaria if codigo_dabb_em_obs else 0.0
    valor_total_competencias = round(valor_extrato - taxa_bancaria_aplicada, 2)

    valores_competencias, excedente = _ratear_valor_dabb_por_competencias(
        valor_total=valor_total_competencias,
        competencias=competencias,
        valor_mensalidade=valor_mensalidade,
        taxa_bancaria=0.0,
        valores_mensalidade=_mensalidades_dabb_por_competencia(db, membro, competencias),
    )
    rateio_confiavel = bool(valores_competencias) and all(valor > 0 for valor in valores_competencias)
    if not rateio_confiavel:
        valores_competencias = [round(valor_mensalidade, 2) for _ in competencias]
        excedente = 0.0


    pagamentos_processados = []
    _anexar_snapshot_dabb_observacoes(conciliacao, valor_mensalidade, taxa_bancaria, competencias)

    for idx, competencia in enumerate(competencias):
        pagamento = db.query(models.Pagamento).filter(
            models.Pagamento.membro_id == membro.id,
            models.Pagamento.mes_referencia == competencia
        ).order_by(models.Pagamento.updated_at.desc(), models.Pagamento.created_at.desc()).first()

        observacao = (
            f"{observacao_origem} | competências: {', '.join(competencias)} | "
            f"taxa bancária: R$ {taxa_bancaria:.2f}"
        )

        if not pagamento:
            pagamento = models.Pagamento(
                id=str(uuid.uuid4()),
                membro_id=membro.id,
                valor_pago=valores_competencias[idx],
                mes_referencia=competencia,
                data_pagamento=conciliacao.data_extrato,
                status_pagamento="pago",
                forma_pagamento=forma_pagamento,
                observacoes=observacao,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            db.add(pagamento)
            db.flush()
        else:
            pagamento.valor_pago = valores_competencias[idx]
            pagamento.data_pagamento = conciliacao.data_extrato
            pagamento.status_pagamento = "pago"
            pagamento.forma_pagamento = forma_pagamento
            pagamento.observacoes = (
                (pagamento.observacoes + "\n") if pagamento.observacoes else ""
            ) + observacao
            pagamento.updated_at = datetime.utcnow()

        _register_transaction(db, pagamento, user_id)
        pagamentos_processados.append(pagamento)

        # Atualiza o ponteiro a cada competência processada (não só no final) para
        # que uma falha no meio do laço não deixe a conciliação sem referência ao
        # que já foi efetivamente baixado.
        conciliacao.pagamento_id = pagamento.id
        conciliacao.updated_at = datetime.utcnow()
        db.commit()

    if rateio_confiavel:
        conciliacao.conciliado = True
    else:
        conciliacao.conciliado = False
        conciliacao.observacoes = (
            (conciliacao.observacoes + "\n") if conciliacao.observacoes else ""
        ) + (
            f"ALERTA: valor do extrato (R$ {valor_total_competencias:.2f}) não é suficiente "
            f"para ratear entre {len(competencias)} competência(s) sem gerar parcela zerada "
            f"ou negativa; pagamentos lançados com o valor padrão de mensalidade "
            f"(R$ {valor_mensalidade:.2f} cada) — revisar manualmente."
        )
    conciliacao.updated_at = datetime.utcnow()
    db.commit()
    return pagamentos_processados


def _descricao_credito_parece_mensalidade_ofx(descricao: Optional[str]) -> bool:
    texto = _normalizar_texto_chave(descricao)
    if not texto:
        return False

    bloqueios = [
        "bb rf",
        "empresa agil",
        "resgate",
        "aplicacao",
        "invest",
        "cdb",
        "rendimento",
        "estorno",
        "tarifa",
        "juros",
    ]
    if any(item in texto for item in bloqueios):
        return False

    return len(_tokens_nome_busca_mensalidade(descricao)) >= 2


def _escolher_membro_para_credito_ofx(db: Session, conciliacao: models.Conciliacao) -> Optional[models.Membro]:
    membro_por_cpf = _buscar_membro_por_cpf_no_extrato(db, conciliacao.descricao_extrato)
    if membro_por_cpf:
        return membro_por_cpf

    sugestoes = _sugerir_membros_para_conciliacao_credito(db, conciliacao).get("membros", [])
    if not sugestoes:
        return None

    melhor = sugestoes[0]
    segundo = sugestoes[1] if len(sugestoes) > 1 else None
    score_gap = (melhor.get("score") or 0) - ((segundo or {}).get("score") or 0)

    if melhor.get("hits_nome", 0) < 2:
        return None
    if melhor.get("menor_diferenca", 9999) > 0.5:
        return None
    if segundo and score_gap < 80:
        return None

    return db.query(models.Membro).filter(models.Membro.id == melhor["membro_id"]).first()


def _conta_por_codigo(db: Session, codigo: str, tipo: str) -> Optional[models.PlanoConta]:
    codigo_norm = _normalizar_codigo_conta_seed(codigo)
    tipo_norm = _validar_tipo_conta(tipo)
    return db.query(models.PlanoConta).filter(
        models.PlanoConta.codigo == codigo_norm,
        models.PlanoConta.tipo == tipo_norm
    ).first()


def _inferir_conta_despesa_ofx(db: Session, descricao: Optional[str]) -> Optional[models.PlanoConta]:
    texto = _normalizar_texto_chave(descricao)
    mapa = [
        (["cpfl", "energia"], CODIGO_CONTA_ENERGIA_ELETRICA),
        (["dae", "agua"], CODIGO_CONTA_CONSUMO_AGUA),
        (["vivo", "telefone", "internet", "claro", "tim", "oi"], CODIGO_CONTA_TELEFONE_INTERNET),
        (["cobranca referente", "tarifa", "estorno solucao imediata", "solucao imediata", "iof", "juros", "taxa bancaria"], CODIGO_CONTA_DESPESAS_BANCARIAS),
    ]
    for termos, codigo in mapa:
        if any(termo in texto for termo in termos):
            conta = _conta_por_codigo(db, codigo, "saida")
            if conta:
                return conta
    return None


def _lancar_despesa_por_conciliacao(
    db: Session,
    conciliacao: models.Conciliacao,
    conta: models.PlanoConta,
    current_user: models.User,
    fornecedor: Optional[str] = None,
    forma_pagamento: Optional[str] = "extrato_bancario",
    observacoes_extra: Optional[str] = None,
):
    if conciliacao.despesa_id:
        existente = db.query(models.Despesa).filter(models.Despesa.id == conciliacao.despesa_id).first()
        if existente:
            return existente

    categoria = (conta.nome or "Outros").strip()
    mes_ref = conciliacao.mes_referencia or (
        conciliacao.data_extrato.strftime("%Y-%m") if conciliacao.data_extrato else date.today().strftime("%Y-%m")
    )
    observacoes = _montar_observacao_conciliacao_lancada(
        conciliacao,
        conciliacao.observacoes,
        observacoes_extra,
        "despesa",
    )

    despesa = models.Despesa(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        descricao=(conciliacao.descricao_extrato or "Despesa importada do extrato").strip(),
        categoria=categoria,
        conta_id=conta.id,
        conta_codigo=conta.codigo,
        conta_nome=conta.nome,
        valor=float(conciliacao.valor_extrato or 0),
        data_despesa=conciliacao.data_extrato or date.today(),
        mes_referencia=mes_ref,
        forma_pagamento=(forma_pagamento or "extrato_bancario").strip() or "extrato_bancario",
        fornecedor=(fornecedor or "").strip() or None,
        observacoes=observacoes,
        created_at=datetime.utcnow(),
    )
    db.add(despesa)
    db.flush()
    _sync_transacao_despesa(db, despesa, current_user.id)

    conciliacao.despesa_id = despesa.id
    conciliacao.conciliado = True
    conciliacao.updated_at = datetime.utcnow()
    return despesa


def _iterar_transacoes_ofx(texto: str):
    # Suporta OFX com e sem fechamento explicito de </STMTTRN>.
    padrao = r"<STMTTRN>(.*?)(?=(</STMTTRN>|<STMTTRN>|</BANKTRANLIST>|$))"
    for match in re.finditer(padrao, texto, flags=re.IGNORECASE | re.DOTALL):
        bloco = match.group(1)
        data_str = _extrair_tag_ofx(bloco, "DTPOSTED")
        valor_str = _extrair_tag_ofx(bloco, "TRNAMT")
        if not data_str or not valor_str:
            continue

        data_tx = _parse_data_ofx(data_str)
        valor_tx = _parse_valor_extrato(valor_str)
        trntype = _extrair_tag_ofx(bloco, "TRNTYPE").lower()
        fitid = _extrair_tag_ofx(bloco, "FITID")
        memo = _extrair_tag_ofx(bloco, "MEMO")
        name = _extrair_tag_ofx(bloco, "NAME")
        descricao = memo or name or trntype or "Lancamento bancario"

        if trntype in {"debit", "payment", "check", "atm", "pos", "fee"}:
            tipo = "debito"
        elif trntype in {"credit", "dep", "directdep", "int", "div"}:
            tipo = "credito"
        else:
            tipo = "credito" if valor_tx >= 0 else "debito"

        yield {
            "data": data_tx,
            "valor": abs(valor_tx),
            "tipo": tipo,
            "descricao": descricao,
            "numero_documento": fitid or None,
        }

@app.post("/api/conciliacao/importar/csv")
@app.post("/api/conciliacao/importar/extrato")
async def importar_extrato_arquivo(
    file: UploadFile = File(...),
    banco: str = "Importado",
    data_lancamento: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """
    Importa extrato bancário em formato CSV, OFX ou RET.
    CSV suportado:
    1. Simples: data, descricao, tipo (credito|debito), valor
    2. Banco Real: Data, Lançamento, Detalhes, Nº documento, Valor, Tipo Lançamento
    RET (retorno do débito automático):
    - Registros "F", com baixa na mensalidade usando Membro.codigo_dabb
    - Só os débitos efetuados; os recusados voltam em `debitos_recusados`
    - Exige `data_lancamento`, o dia do crédito em conta
    """
    try:
        import csv

        contents = await file.read()
        text = _decode_uploaded_text(contents)

        text = text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Arquivo vazio")

        ext = Path((file.filename or "").strip().lower()).suffix
        is_ofx_content = "<OFX" in text.upper() or "<STMTTRN>" in text.upper()

        if ext == ".rem":
            raise HTTPException(
                status_code=400,
                detail="O arquivo REM é a cobrança enviada ao banco, não o que foi recebido. Importe o arquivo de retorno (.RET).",
            )
        if ext not in {".csv", ".ofx", ".ret"} and not is_ofx_content:
            raise HTTPException(status_code=400, detail="Arquivo deve ser CSV, OFX ou RET")

        importados = []
        linhas_lidas = 0
        linhas_duplicadas = 0
        linhas_invalidas = 0
        meses_lidos = set()
        total_baixas_automaticas = 0
        total_despesas_automaticas = 0
        total_a_conferir = 0
        debitos_recusados = []
        total_debitado = 0.0
        total_sem_membro = 0
        total_codigos_ambiguos = 0
        codigos_sem_membro = {}
        codigos_ambiguos = {}
        diagnostico_dabb = {
            "linhas_detalhe_encontradas": 0,
            "linhas_detalhe_validas": 0,
            "motivos_invalidos": {},
            "exemplos_invalidos": [],
        }

        if ext == ".ofx" or is_ofx_content:
            for tx in _iterar_transacoes_ofx(text):
                linhas_lidas += 1
                try:
                    data = tx["data"]
                    valor = tx["valor"]
                    tipo = tx["tipo"]
                    descricao = tx["descricao"]
                    numero_doc = tx["numero_documento"]
                    mes_ref = data.strftime("%Y-%m")
                    meses_lidos.add(mes_ref)

                    if _descricao_indica_linha_saldo(descricao):
                        linhas_invalidas += 1
                        continue

                    existe = _buscar_duplicado_conciliacao(
                        db=db,
                        data_extrato=data,
                        valor_extrato=valor,
                        banco=banco,
                        tipo=tipo,
                        numero_documento=numero_doc,
                        descricao_extrato=descricao,
                    )

                    if existe:
                        linhas_duplicadas += 1
                        continue

                    c = models.Conciliacao(
                        id=str(uuid.uuid4()),
                        user_id=current_user.id,
                        data_extrato=data,
                        descricao_extrato=descricao,
                        valor_extrato=valor,
                        tipo=tipo,
                        mes_referencia=mes_ref,
                        banco=banco,
                        numero_documento=numero_doc,
                        conciliado=False,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(c)
                    db.flush()

                    if tipo == "credito" and _descricao_credito_parece_mensalidade_ofx(descricao):
                        membro = _escolher_membro_para_credito_ofx(db, c)
                        if membro:
                            pagamento = _baixar_pagamento_mensalidade_por_conciliacao(
                                db=db,
                                conciliacao=c,
                                membro=membro,
                                user_id=current_user.id,
                                observacao_origem=f"Baixa automática via arquivo OFX ({mes_ref})",
                                automatico=True,
                            )
                            if pagamento:
                                total_baixas_automaticas += 1
                            else:
                                total_a_conferir += 1
                        else:
                            total_sem_membro += 1

                    if tipo == "debito":
                        conta_despesa = _inferir_conta_despesa_ofx(db, descricao)
                        if conta_despesa:
                            _lancar_despesa_por_conciliacao(
                                db=db,
                                conciliacao=c,
                                conta=conta_despesa,
                                current_user=current_user,
                                fornecedor=descricao,
                                forma_pagamento="extrato_bancario",
                                observacoes_extra=f"Lançamento automático via arquivo OFX ({mes_ref})",
                            )
                            total_despesas_automaticas += 1

                    importados.append({
                        "data": data.strftime("%Y-%m-%d"),
                        "descricao": descricao,
                        "valor": valor,
                        "tipo": tipo,
                        "numero_doc": numero_doc,
                        "conciliado": c.conciliado,
                    })
                except Exception:
                    linhas_invalidas += 1
                    continue
        elif ext == ".ret":
            membros_por_codigo_dabb = _indexar_membros_por_codigo_dabb(db)
            data_header_dabb = _extrair_data_header_dabb(text)
            datas_debito = []
            for linha in text.splitlines():
                try:
                    datas_debito.append(_parse_linha_dabb(linha, data_fallback=data_header_dabb)["data"])
                except ValueError:
                    continue
            data_credito = _data_credito_dabb_or_400(data_lancamento, datas_debito)
            conciliacoes_dabb = _indexar_conciliacoes_dabb(db)
            encontrou_linha_detalhe = False

            for numero_linha, raw_line in enumerate(text.splitlines(), start=1):
                line = raw_line.rstrip("\r\n")
                line_normalized = line.lstrip("\ufeff ").rstrip()
                if not line:
                    continue
                if line_normalized[:1] != "F":
                    continue

                encontrou_linha_detalhe = True
                diagnostico_dabb["linhas_detalhe_encontradas"] += 1

                try:
                    tx = _parse_linha_dabb(line_normalized, data_fallback=data_header_dabb)
                except ValueError as exc:
                    motivo = str(exc)
                    linhas_invalidas += 1
                    diagnostico_dabb["motivos_invalidos"][motivo] = diagnostico_dabb["motivos_invalidos"].get(motivo, 0) + 1
                    if len(diagnostico_dabb["exemplos_invalidos"]) < 5:
                        diagnostico_dabb["exemplos_invalidos"].append({
                            "linha": numero_linha,
                            "motivo": motivo,
                            "conteudo": line_normalized[:120],
                        })
                    continue

                diagnostico_dabb["linhas_detalhe_validas"] += 1
                linhas_lidas += 1
                try:
                    data = tx["data"]
                    valor = tx["valor"]
                    tipo = tx["tipo"]
                    descricao = tx["descricao"]
                    numero_doc = tx["numero_documento"]
                    codigo_dabb = tx["codigo_dabb"]
                    codigo_barras = tx.get("codigo_barras")
                    linha_original = tx["linha_original"]
                    mes_ref = data.strftime("%Y-%m")
                    meses_lidos.add(mes_ref)

                    chave = (codigo_dabb, data, round(valor, 2))
                    existe = conciliacoes_dabb.get(chave)
                    motivo_recusa = _motivo_recusa_dabb(tx["codigo_retorno"])
                    if motivo_recusa:
                        _registrar_debito_recusado(db, debitos_recusados, existe, codigo_dabb, data, valor, motivo_recusa)
                        continue

                    total_debitado += valor
                    if existe and _conciliacao_tem_baixa(db, existe):
                        linhas_duplicadas += 1
                        continue

                    # `mes_referencia` guarda o mês do débito (define os meses quitados);
                    # `data_extrato` guarda o dia do crédito (define o mês do balancete).
                    if existe:
                        # Importado antes, mas sem baixa: refaz a baixa no mesmo registro.
                        c = existe
                        c.data_extrato = data_credito
                        c.conciliado = False
                    else:
                        observacoes_partes = [
                            f"Arquivo DABB {ext.upper()}",
                            f"codigo_dabb={codigo_dabb}",
                        ]
                        if codigo_barras:
                            observacoes_partes.append(f"codigo_barras={codigo_barras}")
                        observacoes_partes.append(f"linha={linha_original}")

                        c = models.Conciliacao(
                            id=str(uuid.uuid4()),
                            user_id=current_user.id,
                            data_extrato=data_credito,
                            descricao_extrato=descricao,
                            valor_extrato=valor,
                            tipo=tipo,
                            mes_referencia=mes_ref,
                            banco=banco,
                            numero_documento=numero_doc,
                            conciliado=False,
                            observacoes=" | ".join(observacoes_partes),
                            created_at=datetime.utcnow(),
                            updated_at=datetime.utcnow()
                        )
                        db.add(c)
                        conciliacoes_dabb[chave] = c
                    db.flush()

                    remessa_item = _localizar_item_remessa_dabb(db, codigo_dabb, valor, data)
                    if remessa_item:
                        _baixar_pagamentos_por_remessa_item(
                            db=db,
                            conciliacao=c,
                            remessa_item=remessa_item,
                            user_id=current_user.id,
                            observacao_origem=(
                                f"Baixa automática via arquivo bancário DABB ({mes_ref}) - "
                                f"codigo_dabb {codigo_dabb}"
                            ),
                        )
                        total_baixas_automaticas += 1
                    else:
                        membros_match = {}
                        for variante in _variantes_codigo_dabb(codigo_dabb):
                            for membro in membros_por_codigo_dabb.get(variante, []):
                                membros_match[membro.id] = membro

                        if len(membros_match) == 1:
                            membro = next(iter(membros_match.values()))
                            competencias_inferidas = _inferir_competencias_dabb_por_conciliacao(
                                db=db,
                                conciliacao=c,
                                membro=membro,
                            )
                            if competencias_inferidas:
                                _baixar_pagamentos_dabb_por_competencias_inferidas(
                                    db=db,
                                    conciliacao=c,
                                    membro=membro,
                                    competencias=competencias_inferidas,
                                    user_id=current_user.id,
                                    observacao_origem=(
                                        f"Baixa automática via arquivo bancário DABB ({mes_ref}) - "
                                        f"codigo_dabb {codigo_dabb}"
                                    ),
                                )
                            else:
                                _baixar_pagamento_mensalidade_por_conciliacao(
                                    db=db,
                                    conciliacao=c,
                                    membro=membro,
                                    user_id=current_user.id,
                                    observacao_origem=(
                                        f"Baixa automática via arquivo bancário DABB ({mes_ref}) - "
                                        f"codigo_dabb {codigo_dabb}"
                                    ),
                                )
                            total_baixas_automaticas += 1
                        elif len(membros_match) > 1:
                            total_codigos_ambiguos += 1
                            item = codigos_ambiguos.setdefault(codigo_dabb, {
                                "codigo_dabb": codigo_dabb,
                                "quantidade": 0,
                                "valores": set(),
                                "meses": set(),
                                "registros": set(),
                            })
                            item["quantidade"] += 1
                            item["valores"].add(round(float(valor or 0), 2))
                            item["meses"].add(mes_ref)
                            item["registros"].add(tx.get("tipo_registro") or "?")
                            c.observacoes = (
                                (c.observacoes + "\n") if c.observacoes else ""
                            ) + "Codigo DABB encontrado em mais de um membro ativo; baixa nao realizada automaticamente."
                        else:
                            total_sem_membro += 1
                            item = codigos_sem_membro.setdefault(codigo_dabb, {
                                "codigo_dabb": codigo_dabb,
                                "quantidade": 0,
                                "valores": set(),
                                "meses": set(),
                                "registros": set(),
                            })
                            item["quantidade"] += 1
                            item["valores"].add(round(float(valor or 0), 2))
                            item["meses"].add(mes_ref)
                            item["registros"].add(tx.get("tipo_registro") or "?")
                            c.observacoes = (
                                (c.observacoes + "\n") if c.observacoes else ""
                            ) + "Nenhum membro ativo encontrado para o codigo DABB; baixa nao realizada automaticamente."

                    importados.append({
                        "data": data.strftime("%Y-%m-%d"),
                        "descricao": descricao,
                        "valor": valor,
                        "tipo": tipo,
                        "numero_doc": numero_doc,
                        "codigo_dabb": codigo_dabb,
                        "codigo_barras": codigo_barras,
                        "conciliado": c.conciliado,
                    })
                except Exception:
                    linhas_invalidas += 1
                    diagnostico_dabb["motivos_invalidos"]["erro_processamento"] = diagnostico_dabb["motivos_invalidos"].get("erro_processamento", 0) + 1
                    continue

            if not encontrou_linha_detalhe:
                return {
                    "ok": False,
                    "total_importados": 0,
                    "linhas_lidas": 0,
                    "linhas_duplicadas": 0,
                    "linhas_invalidas": 0,
                    "total_baixas_automaticas": 0,
                    "total_despesas_automaticas": 0,
                    "total_sem_membro": 0,
                    "total_codigos_ambiguos": 0,
                    "diagnostico_dabb": {
                        **diagnostico_dabb,
                        "motivos_invalidos": {"nenhuma_linha_ef_encontrada": 1},
                        "exemplos_invalidos": [],
                    },
                    "meses_importados": [],
                    "meses_lidos": [],
                    "registros": []
                }
        else:
            all_lines = [ln for ln in text.splitlines() if ln.strip()]
            if not all_lines:
                raise HTTPException(status_code=400, detail="Arquivo CSV vazio")

            start_idx = _encontrar_inicio_csv(all_lines)
            lines = all_lines[start_idx:]
            if not lines:
                raise HTTPException(status_code=400, detail="Cabecalho CSV nao encontrado")

            delimiter = _escolher_delimitador_csv(lines[0])
            reader = csv.DictReader(lines, delimiter=delimiter)

            for row in reader:
                linhas_lidas += 1
                try:
                    data_str = _valor_por_alias(row, ["data", "data lancamento", "data movimento", "dt lancamento"])
                    valor_str = _valor_por_alias(row, ["valor", "valor r$", "valor (r$)", "valor lancamento", "vlr"])
                    descricao = _valor_por_alias(
                        row,
                        ["descricao", "descricao lancamento", "historico", "detalhes", "lancamento", "memo", "name"]
                    )
                    tipo_raw = _valor_por_alias(row, ["tipo", "tipo lancamento", "natureza"])
                    numero_doc = _valor_por_alias(row, ["n documento", "no documento", "numero documento", "documento", "fitid"])

                    if not data_str or not valor_str:
                        linhas_invalidas += 1
                        continue

                    data = _parse_data_extrato(data_str)
                    valor = _parse_valor_extrato(valor_str)

                    tipo_norm = _normalizar_header_csv(tipo_raw)
                    if tipo_norm in ["entrada", "credito", "credit", "c"]:
                        tipo = "credito"
                    elif tipo_norm in ["saida", "debito", "debit", "d"]:
                        tipo = "debito"
                    else:
                        tipo = "credito" if valor >= 0 else "debito"

                    descricao_final = descricao or tipo_raw or "Lancamento bancario"
                    valor_abs = abs(valor)
                    mes_ref = data.strftime("%Y-%m")
                    meses_lidos.add(mes_ref)

                    if _descricao_indica_linha_saldo(descricao_final):
                        linhas_invalidas += 1
                        continue

                    existe = _buscar_duplicado_conciliacao(
                        db=db,
                        data_extrato=data,
                        valor_extrato=valor_abs,
                        banco=banco,
                        tipo=tipo,
                        numero_documento=numero_doc,
                        descricao_extrato=descricao_final,
                    )

                    if existe:
                        linhas_duplicadas += 1
                        continue

                    c = models.Conciliacao(
                        id=str(uuid.uuid4()),
                        user_id=current_user.id,
                        data_extrato=data,
                        descricao_extrato=descricao_final,
                        valor_extrato=valor_abs,
                        tipo=tipo,
                        mes_referencia=mes_ref,
                        banco=banco,
                        numero_documento=numero_doc if numero_doc else None,
                        conciliado=False,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(c)
                    importados.append({
                        "data": data.strftime("%Y-%m-%d"),
                        "descricao": descricao_final,
                        "valor": valor_abs,
                        "tipo": tipo,
                        "numero_doc": numero_doc
                    })

                except Exception:
                    linhas_invalidas += 1
                    continue

        db.commit()
        meses_importados = sorted({item.get("data", "")[:7] for item in importados if item.get("data")})
        codigos_sem_membro_lista = [
            {
                "codigo_dabb": item["codigo_dabb"],
                "quantidade": item["quantidade"],
                "valores": sorted(item["valores"]),
                "meses": sorted(item["meses"]),
                "registros": sorted(item["registros"]),
            }
            for item in sorted(codigos_sem_membro.values(), key=lambda x: (x["codigo_dabb"]))
        ]
        codigos_ambiguos_lista = [
            {
                "codigo_dabb": item["codigo_dabb"],
                "quantidade": item["quantidade"],
                "valores": sorted(item["valores"]),
                "meses": sorted(item["meses"]),
                "registros": sorted(item["registros"]),
            }
            for item in sorted(codigos_ambiguos.values(), key=lambda x: (x["codigo_dabb"]))
        ]
        return {
            "ok": True,
            "total_importados": len(importados),
            "linhas_lidas": linhas_lidas,
            "linhas_duplicadas": linhas_duplicadas,
            "linhas_invalidas": linhas_invalidas,
            "total_baixas_automaticas": total_baixas_automaticas,
            "total_debitado": round(total_debitado, 2),
            "debitos_recusados": debitos_recusados,
            "total_a_conferir": total_a_conferir,
            "total_despesas_automaticas": total_despesas_automaticas,
            "total_sem_membro": total_sem_membro,
            "total_codigos_ambiguos": total_codigos_ambiguos,
            "codigos_sem_membro": codigos_sem_membro_lista,
            "codigos_ambiguos": codigos_ambiguos_lista,
            "diagnostico_dabb": diagnostico_dabb if ext == ".ret" else None,
            "meses_importados": meses_importados,
            "meses_lidos": sorted(meses_lidos),
            "registros": importados
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao importar: {str(e)}")


# ════════════════════════════════════════════════════════════════════════════════
# FINANCEIRO / BALANCETE
# ════════════════════════════════════════════════════════════════════════════════
@app.get("/api/financeiro/balancete")
def balancete(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_ref = mes_referencia or today.strftime("%Y-%m")

    pags = _pagamentos_recebidos_no_mes(db, mes_ref)
    desp = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_ref).all()
    rendas = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_ref).all()

    total_mensalidades = sum(float(p.valor_pago) for p in pags if p.valor_pago)
    total_outras = sum(r.valor for r in rendas if r.valor)
    total_entradas = total_mensalidades + total_outras
    total_saidas = sum(d.valor for d in desp if d.valor)
    saldo = total_entradas - total_saidas
    saldo_manual_registrado = db.query(models.SaldoMensal).filter(models.SaldoMensal.mes_referencia == mes_ref).first()
    saldo_anterior = _saldo_anterior_mes(db, mes_ref)
    saldo_final = round(saldo_anterior + saldo, 2)

    # Por categoria de despesa
    desp_por_cat = defaultdict(float)
    for d in desp:
        if d.valor:
            desp_por_cat[d.categoria or "Outros"] += d.valor

    # Por categoria de renda
    renda_por_cat = defaultdict(float)
    for r in rendas:
        if r.valor:
            renda_por_cat[r.categoria or "Outros"] += r.valor

    entradas_por_conta = defaultdict(float)
    entradas_meta = {}
    entradas_por_conta[CODIGO_CONTA_MENSALIDADES] += total_mensalidades
    entradas_meta[CODIGO_CONTA_MENSALIDADES] = {"codigo": CODIGO_CONTA_MENSALIDADES, "nome": "Mensalidades"}

    for r in rendas:
        if not r.valor:
            continue
        codigo = (r.conta_codigo or CODIGO_CONTA_OUTRAS_ARRECADACOES).strip()
        nome = (r.conta_nome or r.categoria or "Outras arrecadações").strip()
        entradas_por_conta[codigo] += float(r.valor)
        entradas_meta[codigo] = {"codigo": codigo, "nome": nome}

    saidas_por_conta = defaultdict(float)
    saidas_meta = {}
    for d in desp:
        if not d.valor:
            continue
        codigo = (d.conta_codigo or "2.99").strip()
        nome = (d.conta_nome or d.categoria or "Outros").strip()
        saidas_por_conta[codigo] += float(d.valor)
        saidas_meta[codigo] = {"codigo": codigo, "nome": nome}

    contas_entrada = db.query(models.PlanoConta).filter(models.PlanoConta.tipo == "entrada").all()
    contas_saida = db.query(models.PlanoConta).filter(models.PlanoConta.tipo == "saida").all()

    for c in contas_entrada:
        codigo = (c.codigo or "").strip()
        if not codigo:
            continue
        entradas_meta[codigo] = {"codigo": codigo, "nome": c.nome or ""}

    for c in contas_saida:
        codigo = (c.codigo or "").strip()
        if not codigo:
            continue
        saidas_meta[codigo] = {"codigo": codigo, "nome": c.nome or ""}

    def _ordena_codigo_conta(item):
        codigo = item[0]
        partes = []
        for p in codigo.split('.'):
            try:
                partes.append(int(p))
            except Exception:
                partes.append(9999)
        return tuple(partes)

    entradas_ordenadas = [
        {
            "codigo": c,
            "nome": entradas_meta.get(c, {}).get("nome") or "",
            "valor": round(v, 2),
        }
        for c, v in sorted(entradas_por_conta.items(), key=_ordena_codigo_conta)
        if abs(float(v or 0)) > 0.000001
    ]

    saidas_ordenadas = [
        {
            "codigo": c,
            "nome": saidas_meta.get(c, {}).get("nome") or "",
            "valor": round(v, 2),
        }
        for c, v in sorted(saidas_por_conta.items(), key=_ordena_codigo_conta)
        if abs(float(v or 0)) > 0.000001
    ]

    return {
        "mes_referencia": mes_ref,
        "mes_referencia_anterior": _mes_anterior(mes_ref),
        "saldo_anterior": saldo_anterior,
        "origem_saldo_anterior": "manual" if saldo_manual_registrado else "calculado",
        "total_mensalidades": total_mensalidades,
        "total_outras_rendas": total_outras,
        "total_entradas": total_entradas,
        "total_despesas": total_saidas,
        "saldo": saldo,
        "saldo_final": saldo_final,
        # qtd_pagantes = associados distintos que pagaram no mes (um associado que
        # quita varios meses de uma vez conta como 1). qtd_mensalidades = total de
        # competencias quitadas com o dinheiro que entrou no mes.
        "qtd_pagantes": len({p.membro_id for p in pags if p.membro_id}),
        "qtd_mensalidades": len(pags),
        "despesas_por_categoria": dict(desp_por_cat),
        "rendas_por_categoria": dict(renda_por_cat),
        "entradas_por_conta": entradas_ordenadas,
        "saidas_por_conta": saidas_ordenadas,
        "pagamentos": [{
            "membro_id": p.membro_id, "valor_pago": float(p.valor_pago) if p.valor_pago else 0,
            "data_pagamento": str(p.data_pagamento) if p.data_pagamento else None,
            "data_credito_banco": str(p.data_credito_banco) if p.data_credito_banco else None,
            "forma_pagamento": p.forma_pagamento
        } for p in pags],
        "despesas": [{
            "id": d.id, "descricao": d.descricao, "categoria": d.categoria,
            "valor": d.valor, "data_despesa": str(d.data_despesa) if d.data_despesa else None,
            "conta_id": d.conta_id, "conta_codigo": d.conta_codigo, "conta_nome": d.conta_nome
        } for d in desp],
        "rendas": [{
            "id": r.id, "descricao": r.descricao, "categoria": r.categoria,
            "valor": r.valor, "data_recebimento": str(r.data_recebimento) if r.data_recebimento else None,
            "conta_id": r.conta_id, "conta_codigo": r.conta_codigo, "conta_nome": r.conta_nome
        } for r in rendas],
    }


# ════════════════════════════════════════════════════════════════════════════════
# RELATÓRIOS / EXPORTAÇÃO EXCEL
# ════════════════════════════════════════════════════════════════════════════════
def _excel_header_style(cell):
    cell.fill = PatternFill("solid", fgColor="1E3A5F")
    cell.font = Font(color="FFFFFF", bold=True)
    cell.alignment = Alignment(horizontal="center", vertical="center")


def _excel_thin_border() -> Border:
    return Border(
        left=Side(style="thin", color="D1D5DB"),
        right=Side(style="thin", color="D1D5DB"),
        top=Side(style="thin", color="D1D5DB"),
        bottom=Side(style="thin", color="D1D5DB"),
    )


def _excel_apply_borders(ws, start_row: int, end_row: int, start_col: int, end_col: int):
    border = _excel_thin_border()
    for row in range(start_row, end_row + 1):
        for col in range(start_col, end_col + 1):
            ws.cell(row=row, column=col).border = border


def _excel_apply_zebra(ws, start_row: int, end_row: int, start_col: int, end_col: int, fill_color: str = "F8FAFC"):
    if end_row < start_row:
        return
    zebra_fill = PatternFill("solid", fgColor=fill_color)
    for index, row in enumerate(range(start_row, end_row + 1)):
        if index % 2 == 0:
            for col in range(start_col, end_col + 1):
                ws.cell(row=row, column=col).fill = zebra_fill


def _excel_autofit_columns(ws, min_width: int = 10, max_width: int = 48):
    for column in ws.columns:
        column_letter = get_column_letter(column[0].column)
        max_length = 0
        for cell in column:
            if cell.value is not None:
                max_length = max(max_length, len(str(cell.value)))
        ws.column_dimensions[column_letter].width = max(min_width, min(max_length + 2, max_width))


def _excel_set_date_cell(ws, row: int, column: int, value, alignment: str = "center"):
    cell = ws.cell(row=row, column=column, value=value if value else None)
    if value:
        cell.number_format = 'DD/MM/YYYY'
    cell.alignment = Alignment(horizontal=alignment)
    return cell


@app.get("/api/relatorios/dabb-remessa-bimestral")
def exportar_remessa_dabb_bimestral(
    mes_referencia: str,
    data_debito: Optional[str] = None,
    incluir_atrasados: bool = True,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_inicio_bimestre, mes_fim_bimestre = _normalizar_inicio_bimestre(mes_referencia)
    _, mes_fim_num = _parse_mes_referencia_or_400(mes_fim_bimestre)
    ano_ref, _ = _parse_mes_referencia_or_400(mes_inicio_bimestre)

    data_debito_ref = _parse_data_query_or_400(data_debito, "data_debito") or _ultimo_dia_mes(ano_ref, mes_fim_num)

    remessa_existente = _obter_ultima_remessa_dabb(
        db=db,
        mes_referencia=mes_referencia,
        data_debito=data_debito_ref,
    )
    if remessa_existente:
        conteudo_existente = _renderizar_arquivo_remessa_dabb(remessa_existente)
        return StreamingResponse(
            io.BytesIO(conteudo_existente.encode("utf-8")),
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename={remessa_existente.arquivo_nome}",
                "X-Remessa-Mes-Inicio": remessa_existente.mes_inicio or mes_inicio_bimestre,
                "X-Remessa-Mes-Fim": remessa_existente.mes_fim or mes_fim_bimestre,
                "X-Remessa-Valor-Total": f"{float(remessa_existente.valor_total or 0):.2f}",
                "X-Remessa-Quantidade": str(remessa_existente.quantidade_registros or 0),
                "X-Remessa-Recuperada": "true",
                "X-Remessa-Gerada-Em": remessa_existente.created_at.isoformat() if remessa_existente.created_at else "",
            },
        )

    remessa, conteudo, detalhes = _registrar_remessa_dabb(
        db=db,
        current_user=current_user,
        mes_referencia=mes_referencia,
        data_debito=data_debito_ref,
        incluir_atrasados=incluir_atrasados,
    )

    if not detalhes:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="Nenhum associado com codigo_dabb e competências em aberto foi encontrado para este bimestre."
        )

    db.commit()
    return StreamingResponse(
        io.BytesIO(conteudo.encode("utf-8")),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename={remessa.arquivo_nome}",
            "X-Remessa-Mes-Inicio": mes_inicio_bimestre,
            "X-Remessa-Mes-Fim": mes_fim_bimestre,
            "X-Remessa-Valor-Total": f"{float(remessa.valor_total or 0):.2f}",
            "X-Remessa-Quantidade": str(remessa.quantidade_registros or 0),
            "X-Remessa-Recuperada": "false",
            "X-Remessa-Gerada-Em": remessa.created_at.isoformat() if remessa.created_at else "",
        },
    )


@app.get("/api/relatorios/dabb-remessa-bimestral/previa")
def previa_remessa_dabb_bimestral(
    mes_referencia: str,
    data_debito: Optional[str] = None,
    incluir_atrasados: bool = True,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_inicio_bimestre, mes_fim_bimestre = _normalizar_inicio_bimestre(mes_referencia)
    _, mes_fim_num = _parse_mes_referencia_or_400(mes_fim_bimestre)
    ano_ref, _ = _parse_mes_referencia_or_400(mes_inicio_bimestre)

    data_debito_ref = _parse_data_query_or_400(data_debito, "data_debito") or _ultimo_dia_mes(ano_ref, mes_fim_num)

    return _preview_remessa_dabb(
        db=db,
        mes_referencia=mes_referencia,
        data_debito=data_debito_ref,
        incluir_atrasados=incluir_atrasados,
    )


@app.get("/api/relatorios/dabb-remessa-bimestral/previa.xlsx")
def exportar_previa_remessa_dabb_bimestral_excel(
    mes_referencia: str,
    data_debito: Optional[str] = None,
    incluir_atrasados: bool = True,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_inicio_bimestre, mes_fim_bimestre = _normalizar_inicio_bimestre(mes_referencia)
    _, mes_fim_num = _parse_mes_referencia_or_400(mes_fim_bimestre)
    ano_ref, _ = _parse_mes_referencia_or_400(mes_inicio_bimestre)

    data_debito_ref = _parse_data_query_or_400(data_debito, "data_debito") or _ultimo_dia_mes(ano_ref, mes_fim_num)

    previa = _preview_remessa_dabb(
        db=db,
        mes_referencia=mes_referencia,
        data_debito=data_debito_ref,
        incluir_atrasados=incluir_atrasados,
    )

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Previa DABB"

    ws.merge_cells("A1:H1")
    ws["A1"] = f"PREVIA REMESSA DABB - {previa['mes_inicio']} a {previa['mes_fim']}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="B45309")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    meta_rows = [
        ("Data débito", previa["data_debito"]),
        ("Associados", previa["quantidade_associados"]),
        ("Competências", previa["quantidade_competencias"]),
        ("Valor total", previa["valor_total"]),
        ("Inclui atrasados", "Sim" if previa["incluir_atrasados"] else "Não"),
    ]
    for idx, (label, value) in enumerate(meta_rows, start=3):
        ws.cell(row=idx, column=1, value=label).font = Font(bold=True)
        ws.cell(row=idx, column=2, value=value)
        if label == "Valor total":
            ws.cell(row=idx, column=2).number_format = 'R$ #,##0.00'

    header_row = 10
    headers = ["Nome", "Matrícula", "Código DABB", "Habilitado", "Competências", "Valor Mensal DABB", "Taxa Bancária", "Valor Total"]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    first_data_row = header_row + 1
    itens = previa.get("itens", [])
    for row, item in enumerate(itens, first_data_row):
        ws.cell(row=row, column=1, value=item.get("nome"))
        ws.cell(row=row, column=2, value=item.get("matricula"))
        ws.cell(row=row, column=3, value=item.get("codigo_dabb"))
        ws.cell(row=row, column=4, value="Sim" if item.get("dabb_habilitado") else "Não")
        ws.cell(row=row, column=5, value=", ".join(item.get("competencias") or []))
        ws.cell(row=row, column=6, value=float(item.get("valor_mensalidade_dabb") or 0))
        ws.cell(row=row, column=7, value=float(item.get("taxa_bancaria") or 0))
        ws.cell(row=row, column=8, value=float(item.get("valor_total") or 0))
        for col in (6, 7, 8):
            ws.cell(row=row, column=col).number_format = 'R$ #,##0.00'
            ws.cell(row=row, column=col).alignment = Alignment(horizontal="right")

    last_row = max(first_data_row, first_data_row + len(itens) - 1)
    _excel_apply_zebra(ws, first_data_row, last_row, 1, 8)
    _excel_apply_borders(ws, header_row, last_row, 1, 8)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:H{last_row}"
    _excel_autofit_columns(ws, min_width=12, max_width=40)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=previa_dabb_{mes_inicio_bimestre}_{mes_fim_bimestre}.xlsx"}
    )


def _extrair_codigo_barras_das_observacoes(observacoes: Optional[str]) -> Optional[str]:
    match = re.search(r"codigo_barras=([0-9A-Za-z]+)", observacoes or "")
    return match.group(1) if match else None


def _relatorio_dabb_debitos_sem_associado(db: Session) -> list[dict]:
    """Codigos DABB que o banco debitou (conciliacoes de credito vindas de arquivo
    DABB) mas que NAO pertencem a um associado ativo - candidatos a cancelamento
    da autorizacao de debito junto ao banco."""
    membros_por_codigo: dict[str, list[models.Membro]] = {}
    for membro in db.query(models.Membro).all():
        normalizado = _normalizar_codigo_dabb(membro.codigo_dabb)
        if normalizado:
            membros_por_codigo.setdefault(normalizado, []).append(membro)

    conciliacoes = db.query(models.Conciliacao).filter(
        models.Conciliacao.tipo == "credito",
        models.Conciliacao.observacoes.isnot(None),
        models.Conciliacao.observacoes.like("Arquivo DABB%"),
    ).all()

    agregado: dict[str, dict] = {}
    for conciliacao in conciliacoes:
        codigo = _extrair_codigo_dabb_das_observacoes(conciliacao.observacoes)
        if not codigo:
            continue

        membros_match: list[models.Membro] = []
        for variante in _variantes_codigo_dabb(codigo):
            if variante in membros_por_codigo:
                membros_match = membros_por_codigo[variante]
                break

        if membros_match and any((m.status or "").lower() == "ativo" for m in membros_match):
            continue  # pertence a associado ativo -> ok, nao entra no relatorio

        membro = membros_match[0] if membros_match else None
        situacao = "SEM CADASTRO" if membro is None else (membro.status or "sem status").upper()

        item = agregado.setdefault(codigo, {
            "codigo_dabb": codigo,
            "codigo_barras": (
                _extrair_codigo_barras_das_observacoes(conciliacao.observacoes)
                or (membro.codigo_barras_dabb if membro else None)
            ),
            "nome": membro.nome_completo if membro else None,
            "matricula": membro.matricula if membro else None,
            "situacao": situacao,
            "quantidade_debitos": 0,
            "valor_total": 0.0,
            "meses": set(),
            "ultimo_debito": None,
            "ja_conciliado": 0,
        })
        item["quantidade_debitos"] += 1
        item["valor_total"] = round(item["valor_total"] + float(conciliacao.valor_extrato or 0), 2)
        if conciliacao.mes_referencia:
            item["meses"].add(conciliacao.mes_referencia)
        if conciliacao.conciliado:
            item["ja_conciliado"] += 1
        if conciliacao.data_extrato and (
            item["ultimo_debito"] is None or conciliacao.data_extrato > item["ultimo_debito"]
        ):
            item["ultimo_debito"] = conciliacao.data_extrato

    linhas = []
    for item in agregado.values():
        item["meses"] = ", ".join(sorted(item["meses"]))
        item["ultimo_debito"] = item["ultimo_debito"].isoformat() if item["ultimo_debito"] else None
        linhas.append(item)

    linhas.sort(key=lambda x: (x["situacao"] != "SEM CADASTRO", x["situacao"], x["codigo_dabb"]))
    return linhas


@app.get("/api/relatorios/dabb-debitos-sem-associado")
def relatorio_dabb_debitos_sem_associado(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    linhas = _relatorio_dabb_debitos_sem_associado(db)
    return {
        "total_codigos": len(linhas),
        "total_debitos": sum(l["quantidade_debitos"] for l in linhas),
        "valor_total": round(sum(l["valor_total"] for l in linhas), 2),
        "itens": linhas,
    }


@app.get("/api/relatorios/dabb-debitos-sem-associado.xlsx")
def exportar_dabb_debitos_sem_associado_excel(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    linhas = _relatorio_dabb_debitos_sem_associado(db)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DABB sem associado ativo"

    ws.merge_cells("A1:I1")
    ws["A1"] = "DEBITOS DABB SEM ASSOCIADO ATIVO - candidatos a cancelamento no banco"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=13)
    ws["A1"].fill = PatternFill("solid", fgColor="B45309")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    ws.cell(row=3, column=1, value="Códigos").font = Font(bold=True)
    ws.cell(row=3, column=2, value=len(linhas))
    ws.cell(row=4, column=1, value="Total de débitos").font = Font(bold=True)
    ws.cell(row=4, column=2, value=sum(l["quantidade_debitos"] for l in linhas))
    ws.cell(row=5, column=1, value="Valor total").font = Font(bold=True)
    ws.cell(row=5, column=2, value=round(sum(l["valor_total"] for l in linhas), 2)).number_format = 'R$ #,##0.00'

    header_row = 7
    headers = [
        "Código DABB", "Código de barras", "Nome", "Matrícula", "Situação cadastro",
        "Qtd débitos", "Valor total", "Meses", "Último débito",
    ]
    for col, header in enumerate(headers, 1):
        _excel_header_style(ws.cell(row=header_row, column=col, value=header))

    first_data_row = header_row + 1
    for row, item in enumerate(linhas, first_data_row):
        ws.cell(row=row, column=1, value=item["codigo_dabb"])
        ws.cell(row=row, column=2, value=item["codigo_barras"])
        ws.cell(row=row, column=3, value=item["nome"] or "(não cadastrado)")
        ws.cell(row=row, column=4, value=item["matricula"])
        ws.cell(row=row, column=5, value=item["situacao"])
        ws.cell(row=row, column=6, value=item["quantidade_debitos"])
        valor_cell = ws.cell(row=row, column=7, value=float(item["valor_total"] or 0))
        valor_cell.number_format = 'R$ #,##0.00'
        valor_cell.alignment = Alignment(horizontal="right")
        ws.cell(row=row, column=8, value=item["meses"])
        ws.cell(row=row, column=9, value=item["ultimo_debito"])

    last_row = max(first_data_row, first_data_row + len(linhas) - 1)
    _excel_apply_zebra(ws, first_data_row, last_row, 1, 9)
    _excel_apply_borders(ws, header_row, last_row, 1, 9)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:I{last_row}"
    _excel_autofit_columns(ws, min_width=12, max_width=44)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=dabb_debitos_sem_associado.xlsx"},
    )


@app.get("/api/relatorios/dabb-remessa-bimestral/ultima")
def baixar_ultima_remessa_dabb_bimestral(
    mes_referencia: str,
    data_debito: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    data_debito_ref = _parse_data_query_or_400(data_debito, "data_debito") if data_debito else None
    remessa = _obter_ultima_remessa_dabb(db=db, mes_referencia=mes_referencia, data_debito=data_debito_ref)

    if not remessa:
        raise HTTPException(status_code=404, detail="Nenhuma remessa DABB salva foi encontrada para este período.")

    conteudo = _renderizar_arquivo_remessa_dabb(remessa)
    return StreamingResponse(
        io.BytesIO(conteudo.encode("utf-8")),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename={remessa.arquivo_nome}",
            "X-Remessa-Mes-Inicio": remessa.mes_inicio or "",
            "X-Remessa-Mes-Fim": remessa.mes_fim or "",
            "X-Remessa-Valor-Total": f"{float(remessa.valor_total or 0):.2f}",
            "X-Remessa-Quantidade": str(remessa.quantidade_registros or 0),
            "X-Remessa-Recuperada": "true",
        },
    )


@app.get("/api/relatorios/dabb-remessa-bimestral/ultima/previa")
def obter_previa_ultima_remessa_dabb_bimestral(
    mes_referencia: str,
    data_debito: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    data_debito_ref = _parse_data_query_or_400(data_debito, "data_debito") if data_debito else None
    remessa = _obter_ultima_remessa_dabb(db=db, mes_referencia=mes_referencia, data_debito=data_debito_ref)

    if not remessa:
        raise HTTPException(status_code=404, detail="Nenhuma remessa DABB salva foi encontrada para este período.")

    return _preview_remessa_dabb_salva(db, remessa)


@app.get("/api/relatorios/dabb-remessa-bimestral/remessas")
def listar_remessas_dabb_bimestral(
    mes_referencia: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    remessas = _listar_remessas_dabb(db=db, mes_referencia=mes_referencia)
    return [
        {
            "id": remessa.id,
            "arquivo_nome": remessa.arquivo_nome,
            "mes_inicio": remessa.mes_inicio,
            "mes_fim": remessa.mes_fim,
            "data_debito": remessa.data_debito.isoformat() if remessa.data_debito else None,
            "quantidade_registros": int(remessa.quantidade_registros or 0),
            "valor_total": round(float(remessa.valor_total or 0), 2),
            "created_at": remessa.created_at.isoformat() if remessa.created_at else None,
        }
        for remessa in remessas
    ]


@app.get("/api/relatorios/dabb-remessa-bimestral/remessas/{remessa_id}/previa")
def obter_previa_remessa_dabb_por_id(
    remessa_id: str,
    recalcular: bool = True,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    remessa = db.query(models.DabbRemessa).filter(models.DabbRemessa.id == remessa_id).first()
    if not remessa:
        raise HTTPException(status_code=404, detail="Remessa DABB não encontrada.")
    return _preview_remessa_dabb_salva(db, remessa, recalcular=recalcular)


@app.get("/api/relatorios/dabb-remessa-bimestral/remessas/{remessa_id}/arquivo")
def baixar_remessa_dabb_por_id(
    remessa_id: str,
    recalcular: bool = False,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    remessa = db.query(models.DabbRemessa).filter(models.DabbRemessa.id == remessa_id).first()
    if not remessa:
        raise HTTPException(status_code=404, detail="Remessa DABB não encontrada.")

    if recalcular:
        conteudo, valor_total, quantidade_registros = _renderizar_arquivo_remessa_dabb_recalculada(db, remessa)
    else:
        conteudo = _renderizar_arquivo_remessa_dabb(remessa)
        valor_total = float(remessa.valor_total or 0)
        quantidade_registros = int(remessa.quantidade_registros or 0)

    return StreamingResponse(
        io.BytesIO(conteudo.encode("utf-8")),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename={remessa.arquivo_nome}",
            "X-Remessa-Mes-Inicio": remessa.mes_inicio or "",
            "X-Remessa-Mes-Fim": remessa.mes_fim or "",
            "X-Remessa-Valor-Total": f"{float(valor_total or 0):.2f}",
            "X-Remessa-Quantidade": str(quantidade_registros or 0),
            "X-Remessa-Recuperada": "true",
            "X-Remessa-Gerada-Em": remessa.created_at.isoformat() if remessa.created_at else "",
            "X-Remessa-Recalculada": "true" if recalcular else "false",
        },
    )


@app.put("/api/relatorios/dabb-remessa-bimestral/remessas/{remessa_id}/nome")
def renomear_remessa_dabb_por_id(
    remessa_id: str,
    req: schemas.RenomearArquivoRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    remessa = db.query(models.DabbRemessa).filter(models.DabbRemessa.id == remessa_id).first()
    if not remessa:
        raise HTTPException(status_code=404, detail="Remessa DABB não encontrada.")

    nome_base = (req.nome_arquivo or "").strip()
    nome_base = re.sub(r"\.rem$", "", nome_base, flags=re.IGNORECASE).strip()
    nome_base = re.sub(r'[\\/:*?"<>|]', "", nome_base).strip()
    if not nome_base:
        raise HTTPException(status_code=400, detail="Informe um nome de arquivo válido.")

    novo_nome = f"{nome_base}.rem"

    duplicado = db.query(models.DabbRemessa).filter(
        models.DabbRemessa.arquivo_nome == novo_nome,
        models.DabbRemessa.id != remessa_id,
    ).first()
    if duplicado:
        raise HTTPException(status_code=400, detail="Já existe um arquivo com este nome.")

    remessa.arquivo_nome = novo_nome
    remessa.updated_at = datetime.utcnow()
    db.commit()
    return {"ok": True, "arquivo_nome": novo_nome}


@app.delete("/api/relatorios/dabb-remessa-bimestral/remessas/{remessa_id}")
def excluir_remessa_dabb_por_id(
    remessa_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    remessa = db.query(models.DabbRemessa).filter(models.DabbRemessa.id == remessa_id).first()
    if not remessa:
        raise HTTPException(status_code=404, detail="Remessa DABB não encontrada.")

    db.query(models.DabbRemessaItem).filter(models.DabbRemessaItem.remessa_id == remessa.id).delete(synchronize_session=False)
    db.delete(remessa)
    db.commit()
    return {"ok": True}


@app.get("/api/relatorios/membros")
def exportar_membros(
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.Membro)
    if status:
        q = q.filter(models.Membro.status == status)
    else:
        q = q.filter(or_(models.Membro.status.is_(None), models.Membro.status != "removido"))
    membros = _ordenar_membros_por_nome(q.all())

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Membros"

    ws.merge_cells("A1:Q1")
    ws["A1"] = "RELATÓRIO DE MEMBROS"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    headers = ["Matrícula", "Nome", "CPF", "Código DABB", "Email", "Telefone", "Celular",
               "Endereço", "Bairro", "Cidade", "Estado", "CEP",
               "Data Nascimento", "Data Associação", "Status", "Benefício", "Valor Mensalidade"]

    header_row = 3
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    first_data_row = header_row + 1
    for row, m in enumerate(membros, first_data_row):
        ws.cell(row=row, column=1, value=m.matricula)
        ws.cell(row=row, column=2, value=m.nome_completo)
        ws.cell(row=row, column=3, value=m.cpf)
        ws.cell(row=row, column=4, value=m.codigo_dabb)
        ws.cell(row=row, column=5, value=m.email)
        ws.cell(row=row, column=6, value=m.telefone)
        ws.cell(row=row, column=7, value=m.celular)
        ws.cell(row=row, column=8, value=m.endereco)
        ws.cell(row=row, column=9, value=m.bairro)
        ws.cell(row=row, column=10, value=_cidade_para_relatorio(m))
        ws.cell(row=row, column=11, value=m.estado)
        ws.cell(row=row, column=12, value=m.cep)
        _excel_set_date_cell(ws, row, 13, m.data_nascimento)
        _excel_set_date_cell(ws, row, 14, m.data_filiacao)
        ws.cell(row=row, column=15, value=m.status)
        ws.cell(row=row, column=16, value=m.beneficio)
        ws.cell(row=row, column=17, value=float(m.valor_mensalidade) if m.valor_mensalidade else 0)
        ws.cell(row=row, column=17).number_format = 'R$ #,##0.00'

    last_row = max(first_data_row, first_data_row + len(membros) - 1)
    _excel_apply_zebra(ws, first_data_row, last_row, 1, 17)
    _excel_apply_borders(ws, header_row, last_row, 1, 17)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:Q{last_row}"

    for row in range(first_data_row, last_row + 1):
        ws.cell(row=row, column=17).alignment = Alignment(horizontal="right")

    _excel_autofit_columns(ws, min_width=12, max_width=44)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=membros.xlsx"}
    )

def _exportar_pagamentos_anual(db: Session, ano_ref: int):
    membros = _ordenar_membros_por_nome(
        db.query(models.Membro).filter(models.Membro.status == "ativo").all()
    )

    pagamentos_list = db.query(models.Pagamento).filter(
        models.Pagamento.mes_referencia.like(f"{ano_ref}-%")
    ).all()

    pagamentos_map = {}
    for p in pagamentos_list:
        if p.mes_referencia and p.membro_id:
            pagamentos_map[(p.membro_id, p.mes_referencia)] = p

    # Regime de caixa: quanto entrou no banco em cada mês do calendário
    # (data_credito_banco, com fallback para data_pagamento), independente da
    # competência lançada. Um pagamento de Fev creditado em Mar soma no mês 3,
    # não no mês 2 — mesma regra já usada no balancete/fluxo de caixa.
    credit_por_mes: dict[str, dict[int, float]] = {}
    for m_num in range(1, 13):
        mes_key = f"{ano_ref}-{m_num:02d}"
        for p in _pagamentos_recebidos_no_mes(db, mes_key):
            if not p.membro_id:
                continue
            por_mes = credit_por_mes.setdefault(p.membro_id, {})
            por_mes[m_num] = por_mes.get(m_num, 0.0) + float(p.valor_pago or 0)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Mensalidades {ano_ref}"

    ws.merge_cells("A1:R1")
    ws["A1"] = f"RELATÓRIO ANUAL DE RECEBIMENTO DE MENSALIDADES - ANO {ano_ref}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    ws.merge_cells("A2:R2")
    ws["A2"] = ("Valores por mês do crédito bancário (regime de caixa). "
                "✓ = competência quitada com crédito refletido em outro mês.")
    ws["A2"].font = Font(italic=True, size=9, color="555555")
    ws["A2"].alignment = Alignment(horizontal="center")

    headers = [
        "Matrícula", "Nome Completo", "Mensalidade (R$)",
        "Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez",
        "Total Pago (R$)", "Total Pendente (R$)", "Situação no Ano"
    ]

    header_row = 3
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    green_fill = PatternFill("solid", fgColor="C6EFCE")
    red_fill = PatternFill("solid", fgColor="FFC7CE")
    gray_fill = PatternFill("solid", fgColor="F2F2F2")
    pale_fill = PatternFill("solid", fgColor="EAF1FB")

    first_data_row = header_row + 1
    totais_por_mes = [0.0] * 12
    totais_pendentes_por_mes = [0.0] * 12
    total_geral_pago = 0.0
    total_geral_pendente = 0.0

    for idx, m in enumerate(membros, start=first_data_row):
        mensalidades_ano = _mensalidades_dabb_por_competencia(db, m, [f"{ano_ref}-{n:02d}" for n in range(1, 13)])
        # Havendo reajuste no ano, a coluna mostra o valor de hoje (ou o de dezembro, em ano passado).
        val_mens = mensalidades_ano[date.today().month - 1 if ano_ref == date.today().year else 11]
        
        ws.cell(row=idx, column=1, value=m.matricula or "")
        ws.cell(row=idx, column=2, value=m.nome_completo or "")
        
        cell_vm = ws.cell(row=idx, column=3, value=val_mens)
        cell_vm.number_format = 'R$ #,##0.00'
        cell_vm.alignment = Alignment(horizontal="right")

        row_total_pago = 0.0
        row_total_pendente = 0.0
        qtd_meses_pendentes = 0

        limite_filiacao = m.data_filiacao.strftime("%Y-%m") if m.data_filiacao else None
        credit_membro = credit_por_mes.get(m.id, {})

        for m_num in range(1, 13):
            mes_key = f"{ano_ref}-{m_num:02d}"
            col_idx = 3 + m_num
            p = pagamentos_map.get((m.id, mes_key))
            is_pago_competencia = (p is not None and p.status_pagamento == "pago")
            val_creditado = credit_membro.get(m_num, 0.0)

            if val_creditado > 0:
                # Dinheiro efetivamente creditado no banco neste mês (regime de
                # caixa), podendo somar mais de uma competência quitada de uma vez.
                cell = ws.cell(row=idx, column=col_idx, value=round(val_creditado, 2))
                cell.number_format = 'R$ #,##0.00'
                cell.fill = green_fill
                cell.alignment = Alignment(horizontal="right")
                row_total_pago += val_creditado
                totais_por_mes[m_num - 1] += val_creditado
            elif is_pago_competencia:
                # Competência quitada, mas o crédito bancário caiu em outro mês
                # (ou ainda não foi informado) — não é pendência, só não há
                # dinheiro para mostrar neste mês específico. Checado antes do
                # "antes da filiação" porque um pagamento real sempre prevalece.
                cell = ws.cell(row=idx, column=col_idx, value="✓")
                cell.alignment = Alignment(horizontal="center")
                cell.fill = pale_fill
            elif limite_filiacao and mes_key < limite_filiacao:
                cell = ws.cell(row=idx, column=col_idx, value="-")
                cell.alignment = Alignment(horizontal="center")
                cell.fill = gray_fill
            else:
                val_pend = mensalidades_ano[m_num - 1]
                cell = ws.cell(row=idx, column=col_idx, value=0.0)
                cell.number_format = 'R$ #,##0.00'
                cell.fill = red_fill
                cell.alignment = Alignment(horizontal="right")
                row_total_pendente += val_pend
                totais_pendentes_por_mes[m_num - 1] += val_pend
                qtd_meses_pendentes += 1

        cell_tp = ws.cell(row=idx, column=16, value=round(row_total_pago, 2))
        cell_tp.number_format = 'R$ #,##0.00'
        cell_tp.alignment = Alignment(horizontal="right")
        cell_tp.font = Font(bold=True)
        total_geral_pago += row_total_pago

        cell_tpend = ws.cell(row=idx, column=17, value=round(row_total_pendente, 2))
        cell_tpend.number_format = 'R$ #,##0.00'
        cell_tpend.alignment = Alignment(horizontal="right")
        cell_tpend.font = Font(bold=True, color="9C0006") if row_total_pendente > 0 else Font(bold=True)
        total_geral_pendente += row_total_pendente

        if qtd_meses_pendentes == 0:
            situacao = "Quitado"
        else:
            situacao = f"Pendente ({qtd_meses_pendentes} { 'mês' if qtd_meses_pendentes == 1 else 'meses' })"
        cell_sit = ws.cell(row=idx, column=18, value=situacao)
        cell_sit.alignment = Alignment(horizontal="center")
        if qtd_meses_pendentes > 0:
            cell_sit.font = Font(color="9C0006", bold=True)

    last_row = first_data_row + len(membros) - 1

    summary_row = last_row + 1
    ws.cell(row=summary_row, column=1, value="TOTAL GERAL").font = Font(bold=True)
    ws.merge_cells(f"A{summary_row}:B{summary_row}")
    ws.cell(row=summary_row, column=1).alignment = Alignment(horizontal="left")

    for m_num in range(1, 13):
        col_idx = 3 + m_num
        c = ws.cell(row=summary_row, column=col_idx, value=round(totais_por_mes[m_num - 1], 2))
        c.font = Font(bold=True)
        c.number_format = 'R$ #,##0.00'
        c.alignment = Alignment(horizontal="right")

    cell_gt_pago = ws.cell(row=summary_row, column=16, value=round(total_geral_pago, 2))
    cell_gt_pago.font = Font(bold=True)
    cell_gt_pago.number_format = 'R$ #,##0.00'
    cell_gt_pago.alignment = Alignment(horizontal="right")

    cell_gt_pend = ws.cell(row=summary_row, column=17, value=round(total_geral_pendente, 2))
    cell_gt_pend.font = Font(bold=True, color="9C0006")
    cell_gt_pend.number_format = 'R$ #,##0.00'
    cell_gt_pend.alignment = Alignment(horizontal="right")

    _excel_apply_borders(ws, header_row, summary_row, 1, 18)
    ws.freeze_panes = f"D{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:R{last_row}"
    _excel_autofit_columns(ws, min_width=10, max_width=45)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=recebimento_mensalidades_anual_{ano_ref}.xlsx"}
    )


@app.get("/api/relatorios/pagamentos")
def exportar_pagamentos(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_ref = (mes_referencia or today.strftime("%Y-%m")).strip()

    if mes_ref.endswith("-anual") or (len(mes_ref) == 4 and mes_ref.isdigit()):
        ano_str = mes_ref.replace("-anual", "")
        ano_num = int(ano_str) if ano_str.isdigit() else today.year
        return _exportar_pagamentos_anual(db, ano_num)

    membros = db.query(models.Membro).filter(models.Membro.status == 'ativo').order_by(models.Membro.nome_completo).all()

    # Regime de caixa: o relatório mostra o que efetivamente entrou no banco
    # neste mês (data_credito_banco, com fallback para data_pagamento), não o
    # que foi lançado com esta competência — um pagamento de Fev creditado em
    # Mar aparece no relatório de Mar, não no de Fev.
    pagamentos = {}
    for p in _pagamentos_recebidos_no_mes(db, mes_ref):
        if not p.membro_id:
            continue
        agg = pagamentos.setdefault(p.membro_id, {
            "valor_pago": 0.0, "data_credito": None, "forma_pagamento": None,
        })
        agg["valor_pago"] += float(p.valor_pago or 0)
        data_credito = p.data_credito_banco or p.data_pagamento
        if data_credito and (agg["data_credito"] is None or data_credito > agg["data_credito"]):
            agg["data_credito"] = data_credito
            agg["forma_pagamento"] = p.forma_pagamento

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Mensalidades {mes_ref}"

    ws.merge_cells("A1:H1")
    ws["A1"] = f"RECEBIMENTO DE MENSALIDADES - {mes_ref}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    headers = ["Matrícula", "Nome", "Valor Mensalidade", "Valor Pago", "Data Crédito", "Status", "Forma Pagamento"]

    header_row = 3
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    red_fill = PatternFill("solid", fgColor="FFB3B3")
    green_fill = PatternFill("solid", fgColor="B3FFB3")

    first_data_row = header_row + 1
    total_mens = 0.0
    total_pago = 0.0
    status_by_row = {}

    for row, m in enumerate(membros, first_data_row):
        p = pagamentos.get(m.id)
        status = "pago" if p else "pendente"
        fill = green_fill if status == "pago" else red_fill

        values = [
            m.matricula, m.nome_completo,
            float(m.valor_mensalidade) if m.valor_mensalidade else 0,
            float(p["valor_pago"]) if p else 0,
            p["data_credito"] if p else None,
            status,
            p["forma_pagamento"] if p else ""
        ]
        for col, val in enumerate(values, 1):
            if col == 5:
                cell = _excel_set_date_cell(ws, row, col, val)
            else:
                cell = ws.cell(row=row, column=col, value=val)
            if col in (3, 4):
                cell.number_format = 'R$ #,##0.00'
                cell.alignment = Alignment(horizontal="right")
            elif col == 6:
                cell.alignment = Alignment(horizontal="center")

        status_by_row[row] = fill

        total_mens += float(values[2] or 0)
        total_pago += float(values[3] or 0)

    total_row = first_data_row + len(membros)
    ws.cell(row=total_row, column=2, value="TOTAL").font = Font(bold=True)
    ws.cell(row=total_row, column=3, value=round(total_mens, 2)).font = Font(bold=True)
    ws.cell(row=total_row, column=4, value=round(total_pago, 2)).font = Font(bold=True)
    ws.cell(row=total_row, column=3).number_format = 'R$ #,##0.00'
    ws.cell(row=total_row, column=4).number_format = 'R$ #,##0.00'
    ws.cell(row=total_row, column=3).alignment = Alignment(horizontal="right")
    ws.cell(row=total_row, column=4).alignment = Alignment(horizontal="right")
    ws.cell(row=total_row, column=2).fill = PatternFill("solid", fgColor="E2E8F0")
    ws.cell(row=total_row, column=3).fill = PatternFill("solid", fgColor="E2E8F0")
    ws.cell(row=total_row, column=4).fill = PatternFill("solid", fgColor="E2E8F0")

    _excel_apply_zebra(ws, first_data_row, total_row - 1, 1, 7)
    for row, status_fill in status_by_row.items():
        ws.cell(row=row, column=6).fill = status_fill

    _excel_apply_borders(ws, header_row, total_row, 1, 7)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:G{total_row}"
    _excel_autofit_columns(ws, min_width=12, max_width=42)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=recebimento_mensalidades_{mes_ref}.xlsx"}
    )


def _formatar_mes_referencia_compacto(mes_ref: str) -> str:
    if not mes_ref or "-" not in mes_ref:
        return mes_ref or ""
    try:
        ano, mes = _parse_mes_referencia_or_400(mes_ref)
        nomes = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
        return f"{nomes[mes - 1]}/{ano}"
    except Exception:
        return mes_ref


def _formatar_mes_referencia_extenso(mes_ref: str) -> str:
    if not mes_ref or "-" not in mes_ref:
        return mes_ref or ""
    try:
        ano, mes = _parse_mes_referencia_or_400(mes_ref)
        nomes = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
        return f"{nomes[mes - 1]}/{ano}"
    except Exception:
        return mes_ref


def _pagamento_veio_do_debito_automatico(pagamento: models.Pagamento) -> bool:
    """Baixa do débito automático (RET/PDF do banco). A forma "debito_automatico" sozinha
    também marca depósito achado no extrato OFX, que não é débito automático."""
    return (
        pagamento.forma_pagamento == "debito_automatico_bimestral"
        or "codigo_dabb" in (pagamento.observacoes or "")
    )


def _depositos_manuais_do_mes(db: Session, mes_referencia: str) -> list[dict]:
    """Um item por depósito (associado + data + tesouraria/banco), com o valor inteiro,
    mesmo que tenha quitado vários meses. Sem débito automático, em regime de caixa."""
    grupos = defaultdict(list)
    for p in _pagamentos_recebidos_no_mes(db, mes_referencia):
        if not _pagamento_veio_do_debito_automatico(p):
            grupos[(p.membro_id, p.data_credito_banco or p.data_pagamento, p.forma_pagamento == "dinheiro")].append(p)

    ids = {chave[0] for chave in grupos}
    membros = {m.id: m for m in db.query(models.Membro).filter(models.Membro.id.in_(ids))} if ids else {}

    depositos = []
    for (membro_id, data_caixa, em_dinheiro), pagamentos in grupos.items():
        total = round(sum(float(p.valor_pago or 0) for p in pagamentos), 2)
        # O valor digitado fica nas observações quando cobre vários meses. Se a soma não
        # fecha mais com ele, algum desses meses foi substituído ou alterado depois.
        digitados = {}
        avulsos = 0.0
        for p in pagamentos:
            achados = list(re.finditer(r"Pagamento acumulado de R\$ (\d+\.\d{2}) referente a [^\n]*", p.observacoes or ""))
            if achados:
                digitados[achados[-1].group(0)] = float(achados[-1].group(1))
            else:
                avulsos += float(p.valor_pago or 0)
        digitado = round(sum(digitados.values()), 2)
        # Avulso no mesmo dia pode ser outro depósito ou a parte que faltava, relançada.
        fecha = any(abs(total - v) < 0.01 for v in (digitado, digitado + avulsos))
        membro = membros.get(membro_id)
        depositos.append({
            "data": data_caixa,
            "nome": (membro.nome_completo if membro else None) or "(sem associado)",
            "cpf": _formatar_cpf_relatorio(membro.cpf if membro else None),
            "tesouraria": total if em_dinheiro else 0.0,
            "banco": 0.0 if em_dinheiro else total,
            "total": total,
            "conferir": (
                "" if fecha
                else f"Foi digitado R$ {digitado + avulsos:.2f}".replace(".", ",") + "; algum mês foi alterado depois"
            ),
        })
    return sorted(depositos, key=lambda d: (d["data"] or date.min, _normalizar_chave_alfabetica(d["nome"])))


def _formatar_cpf_relatorio(cpf: Optional[str]) -> str:
    digitos = re.sub(r"\D", "", cpf or "")
    if len(digitos) != 11:
        return cpf or ""
    return f"{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}"


def _excel_titulo_relatorio(ws, titulo: str, subtitulo: str, ultima_coluna: int):
    letra = get_column_letter(ultima_coluna)
    ws.merge_cells(f"A1:{letra}1")
    ws["A1"] = titulo
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.merge_cells(f"A2:{letra}2")
    ws["A2"] = subtitulo
    ws["A2"].font = Font(italic=True, size=9, color="555555")
    ws["A2"].alignment = Alignment(horizontal="center")


def _excel_tabela_relatorio(ws, cabecalhos: list[str], linhas: list[list], totais: list, larguras: list[int],
                            colunas_valor=(), colunas_centro=(), paisagem: bool = False):
    """Tabela a partir da linha 3, com linha de total e pronta para imprimir."""
    for col, texto in enumerate(cabecalhos, 1):
        _excel_header_style(ws.cell(row=3, column=col, value=texto))
        ws.column_dimensions[get_column_letter(col)].width = larguras[col - 1]
    for row, valores in enumerate([*linhas, totais], 4):
        for col, valor in enumerate(valores, 1):
            if isinstance(valor, date):
                _excel_set_date_cell(ws, row, col, valor)
                continue
            cell = ws.cell(row=row, column=col, value=valor)
            if col in colunas_valor:
                cell.number_format = 'R$ #,##0.00'
                cell.alignment = Alignment(horizontal="right")
            elif col in colunas_centro:
                cell.alignment = Alignment(horizontal="center")
    linha_total = 4 + len(linhas)
    _excel_apply_zebra(ws, 4, linha_total - 1, 1, len(cabecalhos))
    for col in range(1, len(cabecalhos) + 1):
        ws.cell(row=linha_total, column=col).font = Font(bold=True)
        ws.cell(row=linha_total, column=col).fill = PatternFill("solid", fgColor="E2E8F0")
    _excel_apply_borders(ws, 3, linha_total, 1, len(cabecalhos))
    ws.page_setup.orientation = "landscape" if paisagem else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = openpyxl.worksheet.properties.PageSetupProperties(fitToPage=True)
    ws.print_title_rows = "1:3"


def _excel_resposta(wb, nome_arquivo: str):
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={nome_arquivo}"}
    )


# Os dois caminhos começam com /api/relatorios/pagamentos: herdam a restrição de FINANCE_REPORT_PREFIXES.
@app.get("/api/relatorios/pagamentos-manuais")
def exportar_pagamentos_manuais(
    mes_referencia: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Depósitos de mensalidade sem o débito automático. `YYYY-MM` ou `YYYY-anual`
    (resumo do ano e uma aba por mês)."""
    anual = mes_referencia.endswith("-anual")
    if anual:
        ano, _ = _parse_mes_referencia_or_400(mes_referencia.replace("-anual", "-01"))
        meses = [f"{ano}-{n:02d}" for n in range(1, 13)]
    else:
        _parse_mes_referencia_or_400(mes_referencia)
        meses = [mes_referencia]

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    subtitulo = "Valor total de cada depósito, no mês em que entrou no caixa. Não inclui débito automático."
    resumo = wb.create_sheet("Resumo") if anual else None
    linhas_resumo = []
    for mes in meses:
        depositos = _depositos_manuais_do_mes(db, mes)
        somas = [round(sum(d[c] for d in depositos), 2) for c in ("tesouraria", "banco", "total")]
        linhas_resumo.append([_formatar_mes_referencia_extenso(mes).capitalize(), len(depositos), *somas])
        ws = wb.create_sheet(_formatar_mes_referencia_compacto(mes).replace("/", "-"))
        _excel_titulo_relatorio(
            ws, f"MENSALIDADES RECEBIDAS SEM DÉBITO AUTOMÁTICO - {_formatar_mes_referencia_extenso(mes).upper()}",
            subtitulo, 8)
        _excel_tabela_relatorio(
            ws, ["Ordem", "Data", "Associado", "CPF", "Tesouraria", "Banco", "Total depositado", "Conferir"],
            [[n, d["data"], d["nome"], d["cpf"], d["tesouraria"] or None, d["banco"] or None, d["total"], d["conferir"]]
             for n, d in enumerate(depositos, 1)],
            [None, None, f"TOTAL ({len(depositos)} depósitos)", None, *somas, None],
            [8, 12, 42, 17, 15, 15, 18, 52], colunas_valor=(5, 6, 7), colunas_centro=(1, 4), paisagem=True)
        ws.freeze_panes = "A4"

    if anual:
        _excel_titulo_relatorio(resumo, f"MENSALIDADES RECEBIDAS SEM DÉBITO AUTOMÁTICO - {ano}", subtitulo, 5)
        _excel_tabela_relatorio(
            resumo, ["Mês", "Depósitos", "Tesouraria", "Banco", "Total depositado"], linhas_resumo,
            ["TOTAL", *[round(sum(linha[c] for linha in linhas_resumo), 2) for c in range(1, 5)]],
            [26, 14, 20, 20, 22], colunas_valor=(3, 4, 5), colunas_centro=(2,))
    return _excel_resposta(wb, f"mensalidades_sem_debito_automatico_{mes_referencia}.xlsx")


@app.get("/api/relatorios/pagamentos-quadro")
def exportar_quadro_meses_pagos(
    ano: int = Query(..., ge=2000, le=2100),
    situacao: str = Query("todos", pattern="^(todos|ativos|inativos)$"),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Quadro do ano por competência: X = mês pago (por qualquer forma), vazio = não pago.
    `situacao`: ativos, inativos (qualquer situação diferente de ativo: podem ter
    pago parte do ano antes de sair) ou todos. Inativo só entra se tem mês pago no ano."""
    pagos = defaultdict(set)
    for membro_id, mes in db.query(models.Pagamento.membro_id, models.Pagamento.mes_referencia).filter(
        models.Pagamento.status_pagamento == "pago", models.Pagamento.mes_referencia.like(f"{ano}-%")
    ):
        pagos[membro_id].add(mes)

    meses = [f"{ano}-{n:02d}" for n in range(1, 13)]
    linhas = []
    for m in _ordenar_membros_por_nome(db.query(models.Membro).all()):
        ativo = m.status == "ativo"
        if (situacao == "ativos" and not ativo) or (situacao == "inativos" and ativo):
            continue
        if not ativo and not pagos.get(m.id):
            continue
        marcas = ["X" if mes in pagos[m.id] else None for mes in meses]
        linhas.append([len(linhas) + 1, m.nome_completo, _formatar_cpf_relatorio(m.cpf), *marcas,
                       marcas.count("X"), (m.status or "").capitalize()])

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Meses pagos {ano}"
    _excel_titulo_relatorio(
        ws, f"QUADRO DE MENSALIDADES PAGAS - {ano}"
        + {"todos": "", "ativos": " - ATIVOS", "inativos": " - INATIVOS"}[situacao],
        "X = mensalidade do mês paga (depósito ou débito automático). Vazio = não paga.", 17)
    _excel_tabela_relatorio(
        ws, ["Ordem", "Associado", "CPF", "Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out",
             "Nov", "Dez", "Meses pagos", "Situação"],
        linhas,
        [None, "TOTAL DE PAGANTES NO MÊS", None,
         *[sum(1 for linha in linhas if linha[c]) for c in range(3, 15)], sum(linha[15] for linha in linhas), None],
        [8, 42, 17, *[6] * 12, 13, 12], colunas_centro=(1, 3, *range(4, 18)), paisagem=True)
    verde = PatternFill("solid", fgColor="C6EFCE")
    for row in ws.iter_rows(min_row=4, max_row=3 + len(linhas), min_col=4, max_col=15):
        for cell in row:
            if cell.value:
                cell.fill = verde
                cell.font = Font(bold=True)
    ws.freeze_panes = "D4"
    if linhas:
        ws.auto_filter.ref = f"A3:Q{3 + len(linhas)}"
    sufixo = "" if situacao == "todos" else f"_{situacao}"
    return _excel_resposta(wb, f"quadro_mensalidades_pagas_{ano}{sufixo}.xlsx")


@app.get("/api/relatorios/devedores")
def exportar_devedores(
    mes_referencia: Optional[str] = None,
    busca: Optional[str] = None,
    formato: str = "json",
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    mes_ref = (mes_referencia or date.today().strftime("%Y-%m")).strip()
    
    q = db.query(models.Membro).filter(models.Membro.status == "ativo")
    if busca:
        termo = f"%{busca.strip()}%"
        q = q.filter(
            or_(
                models.Membro.nome_completo.ilike(termo),
                models.Membro.matricula.ilike(termo),
                models.Membro.cpf.ilike(termo),
                models.Membro.codigo_dabb.ilike(termo),
            )
        )
    membros = _ordenar_membros_por_nome(q.all())

    lista_devedores = []
    for m in membros:
        competencias = _competencias_em_aberto_ate_mes(db, m, mes_ref)
        if not competencias:
            continue
        
        valor_mensalidade = _valor_mensalidade_dabb_membro(db, m, mes_ref)
        quantidade_meses = len(competencias)
        # Cada mês em atraso é cobrado pela mensalidade da sua época.
        valores = _mensalidades_dabb_por_competencia(db, m, competencias)
        total_devedor = round(sum(valores), 2)
        detalhe_valores = " + ".join(
            f"{valores.count(v)} x R$ {v:.2f}".replace(".", ",") for v in dict.fromkeys(valores)
        )
        
        competencias_fmt = [_formatar_mes_referencia_compacto(c) for c in competencias]
        competencias_extenso = ", ".join(competencias_fmt)

        lista_devedores.append({
            "membro_id": m.id,
            "nome_completo": m.nome_completo,
            "matricula": m.matricula or "",
            "telefone": m.telefone or m.celular or "",
            "valor_mensalidade": valor_mensalidade,
            "quantidade_meses": quantidade_meses,
            "total_devedor": total_devedor,
            "detalhe_valores": detalhe_valores,
            "competencias": competencias,
            "competencias_extenso": competencias_extenso,
        })

    if formato != "excel":
        return {
            "mes_referencia": mes_ref,
            "total_devedores": len(lista_devedores),
            "valor_total_devedor": round(sum(d["total_devedor"] for d in lista_devedores), 2),
            "devedores": lista_devedores,
        }

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Devedores {mes_ref}"

    ws.merge_cells("A1:H1")
    ws["A1"] = f"RELATÓRIO DE ASSOCIADOS DEVEDORES - {mes_ref}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    headers = ["Matrícula", "Nome Completo", "Telefone/Contato", "Valor Mensalidade (R$)", "Meses Devedores (Qtd)", "Total Devedor (R$)", "Competências em Aberto", "Cálculo"]

    header_row = 3
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    first_data_row = header_row + 1
    total_geral_devedor = 0.0

    for idx, dev in enumerate(lista_devedores, start=first_data_row):
        ws.cell(row=idx, column=1, value=dev["matricula"])
        ws.cell(row=idx, column=2, value=dev["nome_completo"])
        ws.cell(row=idx, column=3, value=dev["telefone"])
        
        cell_vm = ws.cell(row=idx, column=4, value=dev["valor_mensalidade"])
        cell_vm.number_format = 'R$ #,##0.00'
        cell_vm.alignment = Alignment(horizontal="right")
        
        cell_qtd = ws.cell(row=idx, column=5, value=dev["quantidade_meses"])
        cell_qtd.alignment = Alignment(horizontal="center")
        
        cell_tot = ws.cell(row=idx, column=6, value=dev["total_devedor"])
        cell_tot.number_format = 'R$ #,##0.00'
        cell_tot.alignment = Alignment(horizontal="right")
        
        ws.cell(row=idx, column=7, value=dev["competencias_extenso"])
        ws.cell(row=idx, column=8, value=dev["detalhe_valores"])
        total_geral_devedor += dev["total_devedor"]

    last_row = max(first_data_row, first_data_row + len(lista_devedores) - 1)

    summary_row = last_row + 1
    ws.cell(row=summary_row, column=1, value="TOTAL GERAL").font = Font(bold=True)
    cell_tot_summary = ws.cell(row=summary_row, column=6, value=total_geral_devedor)
    cell_tot_summary.font = Font(bold=True)
    cell_tot_summary.number_format = 'R$ #,##0.00'
    cell_tot_summary.alignment = Alignment(horizontal="right")

    _excel_apply_zebra(ws, first_data_row, last_row, 1, 8)
    _excel_apply_borders(ws, header_row, summary_row, 1, 8)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:H{last_row}"
    _excel_autofit_columns(ws, min_width=12, max_width=50)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=devedores_{mes_ref}.xlsx"}
    )


def _executar_auditoria(db: Session, periodo: str) -> list[dict]:
    if not re.fullmatch(r"[0-9]{4}(-(0[1-9]|1[0-2]))?", periodo):
        raise HTTPException(status_code=400, detail="Período deve ser o ano (AAAA) ou o mês (AAAA-MM)")
    return auditoria.auditar(
        db,
        periodo=periodo,
        valor_padrao=lambda mes: _get_dabb_valor_mensal_padrao_para_mes(db, mes),
        taxa=_get_dabb_taxa_bimestral(db),
        saldo_calculado=lambda mes: _saldo_anterior_mes(db, mes, ignorar_manual=True),
    )


@app.get("/api/relatorios/auditoria")
def obter_auditoria(periodo: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Confere lançamentos e cadastros e lista os prováveis erros. Só lê, não corrige nada."""
    return {
        "periodo": periodo,
        "gravidades": auditoria.GRAVIDADES,
        "areas": auditoria.AREAS,
        "itens": _executar_auditoria(db, periodo),
    }


@app.get("/api/relatorios/auditoria.xlsx")
def exportar_auditoria(periodo: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    itens = _executar_auditoria(db, periodo)
    rotulo = f"{periodo[5:]}/{periodo[:4]}" if "-" in periodo else periodo
    agora = datetime.now(BACKUP_TZINFO)
    subtitulo = f"Período: {rotulo} - gerado em {agora:%d/%m/%Y %H:%M} - {len(itens)} ocorrência(s)"

    contagem = defaultdict(lambda: dict.fromkeys(auditoria.GRAVIDADES, 0))
    for i in itens:
        contagem[(auditoria.AREAS.index(i["area"]), i["tipo"])][i["gravidade"]] += 1
    linhas = [[auditoria.AREAS[area], tipo, *c.values(), sum(c.values())] for (area, tipo), c in sorted(contagem.items())]
    totais = ["TOTAL", None, *(sum(linha[n] for linha in linhas) for n in range(2, 6))]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Resumo"
    _excel_titulo_relatorio(ws, "RELATÓRIO DE AUDITORIA", subtitulo, 6)
    _excel_tabela_relatorio(ws, ["Área", "Ocorrência", *auditoria.GRAVIDADES.values(), "Total"], linhas, totais,
                            [26, 50, 15, 15, 18, 10], colunas_centro=(3, 4, 5, 6))

    ws = wb.create_sheet("Ocorrências")
    cabecalhos = ["Gravidade", "Área", "Ocorrência", "Registro", "Data", "Valor",
                  "O que foi encontrado", "O que fazer", "Conferido (visto)"]
    _excel_titulo_relatorio(ws, "RELATÓRIO DE AUDITORIA - OCORRÊNCIAS", subtitulo, len(cabecalhos))
    _excel_tabela_relatorio(
        ws, cabecalhos,
        [[auditoria.GRAVIDADES[i["gravidade"]], i["area"], i["tipo"], i["registro"], i["data"], i["valor"],
          i["detalhe"], i["sugestao"], None] for i in itens],
        ["TOTAL", f"{len(itens)} ocorrência(s)", *[None] * 7],
        [16, 22, 32, 38, 12, 14, 60, 48, 18], colunas_valor=(6,), paisagem=True,
    )
    for linha in ws.iter_rows(min_row=4):
        for cell in linha:
            if cell.data_type == "f":  # descrição digitada com "=" não pode virar fórmula
                cell.data_type = "s"
            cell.alignment = Alignment(horizontal=cell.alignment.horizontal, vertical="top", wrap_text=True)
    ws.freeze_panes = "A4"
    ws.auto_filter.ref = f"A3:I{3 + len(itens)}"
    return _excel_resposta(wb, f"relatorio_auditoria_{periodo}.xlsx")


@app.get("/api/relatorios/auditoria-pagamentos")
def exportar_relatorio_auditoria_pagamentos(
    ano: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Gera relatório de auditoria de mensalidades comparando dinamicamente com a mensalidade padrão histórica configurada para cada mês."""
    ano_ref = ano or date.today().year
    prefixo_ano = f"{ano_ref}-%"

    taxa_padrao = _get_dabb_taxa_bimestral(db)

    # Busca todos os pagamentos do ano para verificar divergência mês a mês respeitando a vigência histórica do período
    pagamentos_ano = db.query(models.Pagamento, models.Membro).join(
        models.Membro, models.Membro.id == models.Pagamento.membro_id
    ).filter(
        models.Pagamento.mes_referencia.like(prefixo_ano),
        models.Pagamento.status_pagamento == "pago",
    ).order_by(models.Pagamento.mes_referencia.asc(), models.Membro.nome_completo.asc()).all()

    pagamentos_divergentes = []
    for p, m in pagamentos_ano:
        valor_padrao_mes = _get_dabb_valor_mensal_padrao_para_mes(db, p.mes_referencia)
        valor_padrao_mes_com_taxa = round(valor_padrao_mes + taxa_padrao, 2)
        val_cad = float(m.dabb_valor_mensalidade or m.valor_mensalidade or 0)
        if val_cad <= 0:
            val_cad = valor_padrao_mes

        val_pago = float(p.valor_pago or 0)

        # Se o valor pago for diferente do padrão do mês (e do padrão com taxa) ou se o cadastro do membro for diferente do padrão
        if (
            abs(val_pago - valor_padrao_mes) > 0.01
            and abs(val_pago - valor_padrao_mes_com_taxa) > 0.01
        ) or abs(val_cad - valor_padrao_mes) > 0.01:
            pagamentos_divergentes.append((p, m, valor_padrao_mes))

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Auditoria {ano_ref}"

    ws.merge_cells("A1:I1")
    ws["A1"] = f"AUDITORIA DE PAGAMENTOS DE MENSALIDADES - DIVERGÊNCIAS POR VIGÊNCIA ({ano_ref})"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=13)
    ws["A1"].fill = PatternFill("solid", fgColor="800000")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")



    headers = [
        "Nome do Associado",
        "Matrícula",
        "CPF",
        "Mês Ref.",
        "Valor Pago (R$)",
        "Valor Cadastro (R$)",
        "Processo de Pagamento",
        "Forma Pagamento",
        "Observações / Origem"
    ]

    header_row = 3
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    first_data_row = header_row + 1

    def classificar_processo(forma_pag: Optional[str], obs: Optional[str]) -> str:
        forma = (forma_pag or "").lower()
        observacao = (obs or "").lower()
        if any(k in forma for k in ["dinheiro", "pix", "balcao", "cheque", "presencial"]) or "diretamente" in observacao or "balc" in observacao:
            return "Pagamento Direto na Associação"
        elif "transferencia" in forma or "pix" in observacao or "transf" in observacao:
            if "extrato" in observacao or "ofx" in observacao:
                return "Transferência Bancária / Conciliação de Extrato"
            return "Transferência / Depósito Direto"
        elif "debito_automatico" in forma or "dabb" in observacao or "ret" in observacao or "rem" in observacao or "pdf" in observacao:
            return "Débito Automático Bancário (DABB)"
        else:
            return "Outro Processo / Conciliação Manual"

    yellow_fill = PatternFill("solid", fgColor="FFF2CC")

    for row, (p, m, val_padrao_mes) in enumerate(pagamentos_divergentes, first_data_row):
        val_cad = float(m.dabb_valor_mensalidade or m.valor_mensalidade or 0)
        if val_cad <= 0:
            val_cad = val_padrao_mes
        val_pago = float(p.valor_pago or 0)

        processo = classificar_processo(p.forma_pagamento, p.observacoes)

        values = [
            m.nome_completo,
            m.matricula,
            m.cpf,
            p.mes_referencia,
            val_pago,
            val_cad,
            processo,
            p.forma_pagamento or "",
            (p.observacoes or "").replace("\n", " | ")
        ]

        for col, val in enumerate(values, 1):
            cell = ws.cell(row=row, column=col, value=val)
            cell.border = _excel_thin_border()
            if col in (5, 6):
                cell.number_format = "R$ #,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")
            cell.fill = yellow_fill


    last_data_row = first_data_row + len(pagamentos_divergentes) - 1
    if len(pagamentos_divergentes) > 0:
        sum_row = last_data_row + 1
        ws.cell(row=sum_row, column=4, value="TOTAL DIVERGENTE").font = Font(bold=True)
        cell_sum = ws.cell(row=sum_row, column=5, value=f"=SUM(E{first_data_row}:E{last_data_row})")
        cell_sum.font = Font(bold=True)
        cell_sum.number_format = "R$ #,##0.00"
        _excel_header_style(ws.cell(row=sum_row, column=4))
        _excel_header_style(cell_sum)

    for col in range(1, len(headers) + 1):
        column_letter = get_column_letter(col)
        ws.column_dimensions[column_letter].width = 25

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=auditoria_pagamentos_divergentes_{ano_ref}.xlsx"}
    )


@app.get("/api/relatorios/aniversariantes")
def exportar_aniversariantes(
    mes: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_filtro = mes or today.month
    membros = db.query(models.Membro).filter(
        models.Membro.data_nascimento.isnot(None),
        sql_func.strftime('%m', models.Membro.data_nascimento) == str(mes_filtro).zfill(2)
    ).order_by(sql_func.strftime('%d', models.Membro.data_nascimento)).all()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Aniversariantes Mês {mes_filtro}"

    ws.merge_cells("A1:G1")
    ws["A1"] = f"RELATÓRIO DE ANIVERSARIANTES - {mes_filtro:02d}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    headers = ["Nome", "Data Nascimento", "Dia", "Idade", "Email", "Celular", "Telefone"]

    header_row = 3
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=h)
        _excel_header_style(cell)

    first_data_row = header_row + 1
    for row, m in enumerate(membros, first_data_row):
        idade = today.year - m.data_nascimento.year
        ws.cell(row=row, column=1, value=m.nome_completo)
        _excel_set_date_cell(ws, row, 2, m.data_nascimento)
        ws.cell(row=row, column=3, value=m.data_nascimento.day)
        ws.cell(row=row, column=4, value=idade)
        ws.cell(row=row, column=5, value=m.email)
        ws.cell(row=row, column=6, value=m.celular)
        ws.cell(row=row, column=7, value=m.telefone)

    last_row = max(first_data_row, first_data_row + len(membros) - 1)
    _excel_apply_zebra(ws, first_data_row, last_row, 1, 7)
    _excel_apply_borders(ws, header_row, last_row, 1, 7)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:G{last_row}"
    _excel_autofit_columns(ws, min_width=12, max_width=40)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=aniversariantes_mes_{mes_filtro}.xlsx"}
    )


@app.get("/api/relatorios/caixa")
def exportar_caixa(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_ref = mes_referencia or today.strftime("%Y-%m")

    despesas = db.query(models.Despesa).filter(
        models.Despesa.mes_referencia == mes_ref,
        sql_func.lower(sql_func.trim(models.Despesa.forma_pagamento)) == "dinheiro",
    ).order_by(
        models.Despesa.data_despesa.asc(),
        models.Despesa.descricao.asc(),
    ).all()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Caixa {mes_ref}"

    ws.merge_cells("A1:I1")
    ws["A1"] = f"RELATORIO DE CAIXA - DESPESAS PAGAS EM DINHEIRO - {mes_ref}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    headers = [
        "Data",
        "Descrição",
        "Categoria",
        "Fornecedor",
        "Conta",
        "Forma Pagamento",
        "Nota Fiscal",
        "Observações",
        "Valor",
    ]

    header_row = 3
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    first_data_row = header_row + 1
    total_caixa = 0.0

    for row, despesa in enumerate(despesas, first_data_row):
        valor = float(despesa.valor or 0)
        total_caixa += valor
        conta = f"{despesa.conta_codigo} - {despesa.conta_nome or ''}".strip(" -") if despesa.conta_codigo else (despesa.conta_nome or "")

        _excel_set_date_cell(ws, row, 1, despesa.data_despesa)
        ws.cell(row=row, column=2, value=despesa.descricao or "")
        ws.cell(row=row, column=3, value=despesa.categoria or "")
        ws.cell(row=row, column=4, value=despesa.fornecedor or "")
        ws.cell(row=row, column=5, value=conta)
        ws.cell(row=row, column=6, value=despesa.forma_pagamento or "dinheiro")
        ws.cell(row=row, column=7, value=despesa.nota_fiscal or "")
        ws.cell(row=row, column=8, value=despesa.observacoes or "")
        ws.cell(row=row, column=9, value=valor)
        ws.cell(row=row, column=9).number_format = 'R$ #,##0.00'
        ws.cell(row=row, column=9).alignment = Alignment(horizontal="right")

    total_row = first_data_row + len(despesas)
    ws.cell(row=total_row, column=8, value="TOTAL DO CAIXA").font = Font(bold=True)
    ws.cell(row=total_row, column=9, value=round(total_caixa, 2)).font = Font(bold=True, color="C00000")
    ws.cell(row=total_row, column=9).number_format = 'R$ #,##0.00'
    ws.cell(row=total_row, column=9).alignment = Alignment(horizontal="right")
    for col in range(8, 10):
        ws.cell(row=total_row, column=col).fill = PatternFill("solid", fgColor="FCE4D6")

    last_row = max(first_data_row, total_row)
    _excel_apply_zebra(ws, first_data_row, total_row - 1, 1, 9)
    _excel_apply_borders(ws, header_row, total_row, 1, 9)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:I{total_row}"
    _excel_autofit_columns(ws, min_width=12, max_width=48)
    ws.column_dimensions["B"].width = 36
    ws.column_dimensions["H"].width = 36

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=relatorio_caixa_{mes_ref}.xlsx"},
    )


@app.get("/api/relatorios/balancete")
def exportar_balancete(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_ref = mes_referencia or today.strftime("%Y-%m")
    pags = _pagamentos_recebidos_no_mes(db, mes_ref)
    desp = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_ref).all()
    rendas = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_ref).all()
    saldo_anterior = _saldo_anterior_mes(db, mes_ref)

    wb = openpyxl.Workbook()

    ws1 = wb.active
    ws1.title = "Balancete"

    title_fill = PatternFill("solid", fgColor="1E3A5F")
    header_fill = PatternFill("solid", fgColor="D9E1F2")
    total_fill = PatternFill("solid", fgColor="FCE4D6")
    title_font = Font(bold=True, size=14, color="FFFFFF")
    bold_font = Font(bold=True)

    total_mensalidades = sum(float(p.valor_pago) for p in pags if p.valor_pago)
    entradas_por_conta = defaultdict(float)
    entradas_meta = {CODIGO_CONTA_MENSALIDADES: "Mensalidades"}
    entradas_por_conta[CODIGO_CONTA_MENSALIDADES] = total_mensalidades

    for r in rendas:
        if not r.valor:
            continue
        codigo = (r.conta_codigo or CODIGO_CONTA_OUTRAS_ARRECADACOES).strip()
        nome = (r.conta_nome or r.categoria or "Outras arrecadações").strip()
        entradas_meta[codigo] = nome
        entradas_por_conta[codigo] += float(r.valor)

    saidas_por_conta = defaultdict(float)
    saidas_meta = {}
    for d in desp:
        if not d.valor:
            continue
        codigo = (d.conta_codigo or "2.99").strip()
        nome = (d.conta_nome or d.categoria or "Outros").strip()
        saidas_meta[codigo] = nome
        saidas_por_conta[codigo] += float(d.valor)

    contas_entrada = db.query(models.PlanoConta).filter(models.PlanoConta.tipo == "entrada").all()
    contas_saida = db.query(models.PlanoConta).filter(models.PlanoConta.tipo == "saida").all()
    for c in contas_entrada:
        codigo = (c.codigo or "").strip()
        if not codigo:
            continue
        entradas_meta[codigo] = c.nome or ""
    for c in contas_saida:
        codigo = (c.codigo or "").strip()
        if not codigo:
            continue
        saidas_meta[codigo] = c.nome or ""

    def _sort_codigo(codigo: str):
        out = []
        for p in codigo.split('.'):
            try:
                out.append(int(p))
            except Exception:
                out.append(9999)
        return tuple(out)

    row = 1
    ws1.merge_cells("A1:D1")
    ws1[f"A{row}"] = f"BALANCETE MENSAL - {mes_ref}"
    ws1[f"A{row}"].fill = title_fill
    ws1[f"A{row}"].alignment = Alignment(horizontal="center", vertical="center")
    ws1[f"A{row}"].font = title_font
    row += 2

    ws1[f"B{row}"] = "SALDO ANTERIOR"
    ws1[f"C{row}"] = "R$"
    ws1[f"D{row}"] = round(float(saldo_anterior or 0), 2)
    ws1[f"B{row}"].font = bold_font
    ws1[f"C{row}"].font = bold_font
    ws1[f"D{row}"].font = bold_font
    ws1[f"D{row}"].alignment = Alignment(horizontal="right")
    row += 2

    ws1[f"A{row}"] = "Contas"
    ws1[f"B{row}"] = "ENTRADAS"
    ws1[f"C{row}"] = "Total"
    total_entradas = round(sum(entradas_por_conta.values()), 2)
    ws1[f"D{row}"] = total_entradas
    for col in ("A", "B", "C", "D"):
        ws1[f"{col}{row}"].fill = header_fill
        ws1[f"{col}{row}"].font = bold_font
    row += 1

    entrada_start_row = row
    for codigo in sorted(entradas_por_conta.keys(), key=_sort_codigo):
        if abs(float(entradas_por_conta[codigo] or 0)) <= 0.000001:
            continue
        ws1[f"A{row}"] = codigo
        ws1[f"B{row}"] = entradas_meta.get(codigo, "")
        ws1[f"C{row}"] = "R$"
        ws1[f"D{row}"] = round(float(entradas_por_conta[codigo] or 0), 2)
        ws1[f"D{row}"].alignment = Alignment(horizontal="right")
        row += 1
    entrada_end_row = row - 1
    _excel_apply_zebra(ws1, entrada_start_row, entrada_end_row, 1, 4)

    row += 1
    ws1[f"A{row}"] = "Contas"
    ws1[f"B{row}"] = "SAÍDAS"
    ws1[f"C{row}"] = "Total"
    total_saidas = round(sum(saidas_por_conta.values()), 2)
    ws1[f"D{row}"] = total_saidas
    for col in ("A", "B", "C", "D"):
        ws1[f"{col}{row}"].fill = header_fill
        ws1[f"{col}{row}"].font = bold_font
    row += 1

    saida_start_row = row
    for codigo in sorted(saidas_por_conta.keys(), key=_sort_codigo):
        if abs(float(saidas_por_conta[codigo] or 0)) <= 0.000001:
            continue
        ws1[f"A{row}"] = codigo
        ws1[f"B{row}"] = saidas_meta.get(codigo, "")
        ws1[f"C{row}"] = "R$"
        ws1[f"D{row}"] = round(float(saidas_por_conta[codigo] or 0), 2)
        ws1[f"D{row}"].alignment = Alignment(horizontal="right")
        row += 1
    saida_end_row = row - 1
    _excel_apply_zebra(ws1, saida_start_row, saida_end_row, 1, 4)

    row += 1
    saldo_mes = round(total_entradas - total_saidas, 2)
    saldo_final = round(float(saldo_anterior or 0) + saldo_mes, 2)

    ws1[f"B{row}"] = "SALDO DO MÊS"
    ws1[f"C{row}"] = "R$"
    ws1[f"D{row}"] = saldo_mes
    for col in ("B", "C", "D"):
        ws1[f"{col}{row}"].fill = total_fill
        ws1[f"{col}{row}"].font = bold_font
    ws1[f"D{row}"].alignment = Alignment(horizontal="right")
    row += 1

    ws1[f"B{row}"] = "SALDO FINAL"
    ws1[f"C{row}"] = "R$"
    ws1[f"D{row}"] = saldo_final
    for col in ("B", "C", "D"):
        ws1[f"{col}{row}"].fill = total_fill
        ws1[f"{col}{row}"].font = bold_font
    ws1[f"D{row}"].alignment = Alignment(horizontal="right")

    for col_letter, width in {"A": 12, "B": 56, "C": 8, "D": 18}.items():
        ws1.column_dimensions[col_letter].width = width

    for r_idx in range(1, row + 1):
        ws1[f"D{r_idx}"].number_format = 'R$ #,##0.00'

    _excel_apply_borders(ws1, 3, row, 1, 4)
    ws1.freeze_panes = "A6"

    # Impressão: A4 retrato em UMA página (as colunas somam mais que a largura
    # útil do A4 e o Excel quebrava em duas).
    ws1.page_setup.orientation = "portrait"
    ws1.page_setup.paperSize = ws1.PAPERSIZE_A4
    ws1.page_setup.fitToWidth = 1
    ws1.page_setup.fitToHeight = 1
    ws1.sheet_properties.pageSetUpPr.fitToPage = True
    ws1.print_options.horizontalCentered = True
    ws1.page_margins.left = ws1.page_margins.right = 0.4
    ws1.page_margins.top = ws1.page_margins.bottom = 0.5
    ws1.print_area = f"A1:D{row}"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=balancete_{mes_ref}.xlsx"}
    )


@app.get("/api/relatorios/balancete-anual")
def exportar_balancete_anual(
    ano: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Balancete do ano inteiro: uma linha por mês com saldo anterior, entradas,
    saídas e saldo final (mesmo cálculo do balancete mensal, encadeado), seguido
    de uma seção separada com o movimento de Aplicações Financeiras do ano
    (aportes, resgates e rendimento líquido) — não somado ao saldo de caixa
    acima, para não confundir caixa operacional com patrimônio aplicado."""
    ano_ref = ano or date.today().year
    meses_nomes = [
        "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
        "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
    ]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Balancete {ano_ref}"

    title_fill = PatternFill("solid", fgColor="1E3A5F")
    header_fill = PatternFill("solid", fgColor="D9E1F2")
    total_fill = PatternFill("solid", fgColor="FCE4D6")
    title_font = Font(bold=True, size=14, color="FFFFFF")
    bold_font = Font(bold=True)

    ws.merge_cells("A1:H1")
    ws["A1"] = f"BALANCETE ANUAL - {ano_ref}"
    ws["A1"].fill = title_fill
    ws["A1"].font = title_font
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    header_row = 3
    headers = ["Mês", "Saldo Anterior", "Mensalidades", "Outras Receitas", "Total Entradas", "Despesas", "Saldo do Mês", "Saldo Final"]
    for col, texto in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col, value=texto)
        cell.fill = header_fill
        cell.font = bold_font

    saldo_anual_inicial = None
    total_mensalidades_ano = 0.0
    total_outras_ano = 0.0
    total_entradas_ano = 0.0
    total_saidas_ano = 0.0
    row = header_row + 1

    for mes_num in range(1, 13):
        mes_ref = f"{ano_ref}-{mes_num:02d}"
        pags = _pagamentos_recebidos_no_mes(db, mes_ref)
        desp = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_ref).all()
        rendas = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_ref).all()

        total_mensalidades = round(sum(float(p.valor_pago or 0) for p in pags), 2)
        total_outras = round(sum(float(r.valor or 0) for r in rendas), 2)
        total_entradas = round(total_mensalidades + total_outras, 2)
        total_saidas = round(sum(float(d.valor or 0) for d in desp), 2)
        saldo_anterior = _saldo_anterior_mes(db, mes_ref)
        saldo_mes = round(total_entradas - total_saidas, 2)
        saldo_final = round(saldo_anterior + saldo_mes, 2)

        if saldo_anual_inicial is None:
            saldo_anual_inicial = saldo_anterior

        ws.cell(row=row, column=1, value=meses_nomes[mes_num - 1])
        ws.cell(row=row, column=2, value=saldo_anterior)
        ws.cell(row=row, column=3, value=total_mensalidades)
        ws.cell(row=row, column=4, value=total_outras)
        ws.cell(row=row, column=5, value=total_entradas)
        ws.cell(row=row, column=6, value=total_saidas)
        ws.cell(row=row, column=7, value=saldo_mes)
        ws.cell(row=row, column=8, value=saldo_final)

        total_mensalidades_ano += total_mensalidades
        total_outras_ano += total_outras
        total_entradas_ano += total_entradas
        total_saidas_ano += total_saidas
        row += 1

    total_row = row
    saldo_final_ano = round((saldo_anual_inicial or 0) + total_entradas_ano - total_saidas_ano, 2)
    ws.cell(row=total_row, column=1, value="TOTAL DO ANO")
    ws.cell(row=total_row, column=2, value=round(saldo_anual_inicial or 0, 2))
    ws.cell(row=total_row, column=3, value=round(total_mensalidades_ano, 2))
    ws.cell(row=total_row, column=4, value=round(total_outras_ano, 2))
    ws.cell(row=total_row, column=5, value=round(total_entradas_ano, 2))
    ws.cell(row=total_row, column=6, value=round(total_saidas_ano, 2))
    ws.cell(row=total_row, column=7, value=round(total_entradas_ano - total_saidas_ano, 2))
    ws.cell(row=total_row, column=8, value=saldo_final_ano)
    for col in range(1, 9):
        ws.cell(row=total_row, column=col).fill = total_fill
        ws.cell(row=total_row, column=col).font = bold_font

    _excel_apply_zebra(ws, header_row + 1, total_row - 1, 1, 8)
    _excel_apply_borders(ws, header_row, total_row, 1, 8)

    for col_idx in range(2, 9):
        for r_idx in range(header_row + 1, total_row + 1):
            ws.cell(row=r_idx, column=col_idx).number_format = 'R$ #,##0.00'

    # Seção separada: movimento de Aplicações Financeiras no ano (não somado ao
    # saldo de caixa acima — caixa operacional e patrimônio aplicado são coisas
    # distintas para uma associação sem fins lucrativos).
    aplic_title_row = total_row + 2
    ws.merge_cells(f"A{aplic_title_row}:F{aplic_title_row}")
    ws.cell(row=aplic_title_row, column=1, value=f"APLICAÇÕES FINANCEIRAS - MOVIMENTO DO ANO {ano_ref}")
    ws.cell(row=aplic_title_row, column=1).fill = title_fill
    ws.cell(row=aplic_title_row, column=1).font = title_font
    ws.cell(row=aplic_title_row, column=1).alignment = Alignment(horizontal="center", vertical="center")

    aplic_header_row = aplic_title_row + 2
    aplic_headers = ["Mês", "Aportes", "Resgates", "Rendimento Líquido", "Impostos", "Saldo Total Aplicado"]
    for col, texto in enumerate(aplic_headers, start=1):
        cell = ws.cell(row=aplic_header_row, column=col, value=texto)
        cell.fill = header_fill
        cell.font = bold_font

    row = aplic_header_row + 1
    total_aportes_ano = 0.0
    total_resgates_ano = 0.0
    total_rendimento_ano = 0.0
    total_impostos_ano = 0.0
    for mes_num in range(1, 13):
        mes_ref = f"{ano_ref}-{mes_num:02d}"
        aplics = db.query(models.AplicacaoFinanceira).filter(models.AplicacaoFinanceira.mes_referencia == mes_ref).all()
        if not aplics:
            continue

        aportes = round(sum(float(a.aplicacoes or 0) for a in aplics), 2)
        resgates = round(sum(float(a.resgate or 0) for a in aplics), 2)
        rendimento = round(sum(float(a.rendimento_liquido or 0) for a in aplics), 2)
        impostos = round(sum(float(a.impostos or (a.imposto_renda or 0) + (a.iof or 0)) for a in aplics), 2)
        saldo_total = round(sum(float(a.saldo_atual or 0) for a in aplics), 2)

        ws.cell(row=row, column=1, value=meses_nomes[mes_num - 1])
        ws.cell(row=row, column=2, value=aportes)
        ws.cell(row=row, column=3, value=resgates)
        ws.cell(row=row, column=4, value=rendimento)
        ws.cell(row=row, column=5, value=impostos)
        ws.cell(row=row, column=6, value=saldo_total)

        total_aportes_ano += aportes
        total_resgates_ano += resgates
        total_rendimento_ano += rendimento
        total_impostos_ano += impostos
        row += 1

    if row == aplic_header_row + 1:
        ws.cell(row=row, column=1, value="Nenhuma aplicação financeira registrada no ano.")
        row += 1
    else:
        aplic_total_row = row
        ws.cell(row=aplic_total_row, column=1, value="TOTAL DO ANO")
        ws.cell(row=aplic_total_row, column=2, value=round(total_aportes_ano, 2))
        ws.cell(row=aplic_total_row, column=3, value=round(total_resgates_ano, 2))
        ws.cell(row=aplic_total_row, column=4, value=round(total_rendimento_ano, 2))
        ws.cell(row=aplic_total_row, column=5, value=round(total_impostos_ano, 2))
        for col in range(1, 6):
            ws.cell(row=aplic_total_row, column=col).fill = total_fill
            ws.cell(row=aplic_total_row, column=col).font = bold_font
        row += 1

    _excel_apply_borders(ws, aplic_header_row, row - 1, 1, 6)
    for col_idx in range(2, 7):
        for r_idx in range(aplic_header_row + 1, row):
            ws.cell(row=r_idx, column=col_idx).number_format = 'R$ #,##0.00'

    for col_letter, width in {"A": 16, "B": 16, "C": 16, "D": 16, "E": 16, "F": 16, "G": 16, "H": 18}.items():
        ws.column_dimensions[col_letter].width = width

    ws.freeze_panes = f"A{header_row + 1}"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=balancete_anual_{ano_ref}.xlsx"}
    )


@app.get("/api/relatorios/livro-diario")
def exportar_livro_diario(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_ref = mes_referencia or today.strftime("%Y-%m")

    pags = _pagamentos_recebidos_no_mes(db, mes_ref)
    rendas = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_ref).all()
    despesas = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_ref).all()
    saldo_anterior = _saldo_anterior_mes(db, mes_ref)

    nomes_membros = {}
    membro_ids = [p.membro_id for p in pags if p.membro_id]
    if membro_ids:
        nomes_membros = {
            m.id: m.nome_completo
            for m in db.query(models.Membro).filter(models.Membro.id.in_(membro_ids)).all()
        }

    linhas = []

    for p in pags:
        valor = float(p.valor_pago or 0)
        if valor <= 0:
            continue
        nome_membro = nomes_membros.get(p.membro_id, p.membro_id or "Membro")
        linhas.append({
            "data": p.data_pagamento,
            "codigo": CODIGO_CONTA_MENSALIDADES,
            "conta": "Mensalidades",
            "historico": f"Mensalidade de {nome_membro}",
            "tipo": "entrada",
            "valor": valor,
        })

    for r in rendas:
        valor = float(r.valor or 0)
        if valor <= 0:
            continue
        linhas.append({
            "data": r.data_recebimento,
            "codigo": (r.conta_codigo or CODIGO_CONTA_OUTRAS_ARRECADACOES),
            "conta": (r.conta_nome or r.categoria or "Outras arrecadações"),
            "historico": r.descricao or "Outras receitas",
            "tipo": "entrada",
            "valor": valor,
        })

    for d in despesas:
        valor = float(d.valor or 0)
        if valor <= 0:
            continue
        linhas.append({
            "data": d.data_despesa,
            "codigo": (d.conta_codigo or "2.99"),
            "conta": (d.conta_nome or d.categoria or "Outros"),
            "historico": d.descricao or "Despesa",
            "tipo": "saida",
            "valor": valor,
        })

    linhas.sort(key=lambda x: (x["data"] or date.min, x["codigo"] or "", x["historico"] or ""))

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Livro Diário"

    title_fill = PatternFill("solid", fgColor="1E3A5F")
    total_fill = PatternFill("solid", fgColor="FCE4D6")
    bold_font = Font(bold=True)
    saida_font = Font(color="C00000")
    saida_bold_font = Font(bold=True, color="C00000")

    ws.merge_cells("A1:H1")
    ws["A1"] = f"LIVRO DIÁRIO - {mes_ref}"
    ws["A1"].font = Font(bold=True, size=14, color="FFFFFF")
    ws["A1"].fill = title_fill
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws["A3"] = "Saldo Anterior"
    ws["B3"] = round(float(saldo_anterior or 0), 2)
    ws["A3"].font = bold_font
    ws["B3"].font = bold_font
    ws["B3"].number_format = 'R$ #,##0.00'

    headers = ["Data", "Conta", "Descrição da Conta", "Histórico", "Tipo", "Entradas (R$)", "Saídas (R$)", "Saldo Acumulado (R$)"]
    start_row = 5
    for idx, h in enumerate(headers, 1):
        cell = ws.cell(row=start_row, column=idx, value=h)
        _excel_header_style(cell)

    saldo_acumulado = float(saldo_anterior or 0)
    row = start_row + 1
    total_entradas = 0.0
    total_saidas = 0.0

    for item in linhas:
        entrada = float(item["valor"] or 0) if item["tipo"] == "entrada" else 0.0
        saida = float(item["valor"] or 0) if item["tipo"] == "saida" else 0.0
        saldo_acumulado += entrada - saida
        total_entradas += entrada
        total_saidas += saida

        ws.cell(row=row, column=1, value=item["data"])
        ws.cell(row=row, column=2, value=item["codigo"])
        ws.cell(row=row, column=3, value=item["conta"])
        ws.cell(row=row, column=4, value=item["historico"])
        ws.cell(row=row, column=5, value="Entrada" if item["tipo"] == "entrada" else "Saída")
        ws.cell(row=row, column=6, value=round(entrada, 2))
        ws.cell(row=row, column=7, value=round(saida, 2))
        ws.cell(row=row, column=8, value=round(saldo_acumulado, 2))

        if item["tipo"] == "saida":
            for col in range(1, 9):
                ws.cell(row=row, column=col).font = saida_font

        row += 1

    movimentos_end_row = row - 1
    _excel_apply_zebra(ws, start_row + 1, movimentos_end_row, 1, 8)

    ws.cell(row=row, column=4, value="TOTAL DO MÊS").font = bold_font
    ws.cell(row=row, column=6, value=round(total_entradas, 2)).font = bold_font
    ws.cell(row=row, column=7, value=round(total_saidas, 2)).font = saida_bold_font
    ws.cell(row=row, column=8, value=round(saldo_acumulado, 2)).font = bold_font
    for col in range(4, 9):
        ws.cell(row=row, column=col).fill = total_fill

    for col_letter, width in {"A": 14, "B": 10, "C": 34, "D": 44, "E": 12, "F": 16, "G": 16, "H": 20}.items():
        ws.column_dimensions[col_letter].width = width

    for r in range(start_row + 1, row + 1):
        ws.cell(row=r, column=1).number_format = 'DD/MM/YYYY'
        ws.cell(row=r, column=1).alignment = Alignment(horizontal="center")
        ws.cell(row=r, column=5).alignment = Alignment(horizontal="center")
        ws.cell(row=r, column=6).number_format = 'R$ #,##0.00'
        ws.cell(row=r, column=7).number_format = 'R$ #,##0.00'
        ws.cell(row=r, column=8).number_format = 'R$ #,##0.00'
        ws.cell(row=r, column=6).alignment = Alignment(horizontal="right")
        ws.cell(row=r, column=7).alignment = Alignment(horizontal="right")
        ws.cell(row=r, column=8).alignment = Alignment(horizontal="right")

    _excel_apply_borders(ws, start_row, row, 1, 8)
    ws.freeze_panes = f"A{start_row + 1}"
    ws.auto_filter.ref = f"A{start_row}:H{row}"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=livro_diario_{mes_ref}.xlsx"}
    )


@app.get("/api/relatorios/conciliacao")
def exportar_conciliacao(
    mes_referencia: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    today = date.today()
    mes_ref = mes_referencia or today.strftime("%Y-%m")
    saldo_anterior = _saldo_anterior_mes(db, mes_ref)

    conciliacoes = db.query(models.Conciliacao).filter(
        models.Conciliacao.mes_referencia == mes_ref
    ).order_by(models.Conciliacao.data_extrato.desc()).all()

    total_creditos = round(sum(float(c.valor_extrato or 0) for c in conciliacoes if c.tipo == "credito"), 2)
    total_debitos = round(sum(float(c.valor_extrato or 0) for c in conciliacoes if c.tipo == "debito"), 2)
    saldo_mes = round(total_creditos - total_debitos, 2)
    saldo_final = round(saldo_anterior + saldo_mes, 2)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Conciliação {mes_ref}"

    ws["A1"] = f"CONCILIAÇÃO BANCÁRIA - {mes_ref}"
    ws["A1"].font = Font(bold=True, size=14, color="FFFFFF")
    ws.merge_cells("A1:J1")
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center")

    ws["A3"] = "RESUMO"
    ws["A3"].font = Font(bold=True)
    ws["A4"] = "Saldo Anterior"
    ws["B4"] = saldo_anterior
    ws["A5"] = "Total Créditos"
    ws["B5"] = total_creditos
    ws["A6"] = "Total Débitos"
    ws["B6"] = total_debitos
    ws["A7"] = "Saldo do Extrato"
    ws["A7"].font = Font(bold=True)
    ws["B7"] = saldo_mes
    ws["B7"].font = Font(bold=True)
    ws["A8"] = "Saldo Final"
    ws["A8"].font = Font(bold=True)
    ws["B8"] = saldo_final
    ws["B8"].font = Font(bold=True)

    for row in range(4, 9):
        ws.cell(row=row, column=2).number_format = 'R$ #,##0.00'
    _excel_apply_borders(ws, 3, 8, 1, 2)

    headers = [
        "Data", "Descrição", "Valor", "Tipo", "Conciliado",
        "Mês Referência", "Banco", "Documento", "Pagamento ID", "Observações"
    ]

    header_row = 10
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    first_data_row = header_row + 1
    for row, c in enumerate(conciliacoes, first_data_row):
        _excel_set_date_cell(ws, row, 1, c.data_extrato)
        ws.cell(row=row, column=2, value=c.descricao_extrato)
        ws.cell(row=row, column=3, value=float(c.valor_extrato) if c.valor_extrato else 0)
        ws.cell(row=row, column=4, value=c.tipo)
        ws.cell(row=row, column=5, value="Sim" if c.conciliado else "Não")
        ws.cell(row=row, column=6, value=c.mes_referencia)
        ws.cell(row=row, column=7, value=c.banco)
        ws.cell(row=row, column=8, value=c.numero_documento)
        ws.cell(row=row, column=9, value=c.pagamento_id)
        ws.cell(row=row, column=10, value=c.observacoes)

        ws.cell(row=row, column=3).number_format = 'R$ #,##0.00'
        ws.cell(row=row, column=3).alignment = Alignment(horizontal="right")
        ws.cell(row=row, column=4).alignment = Alignment(horizontal="center")
        ws.cell(row=row, column=5).alignment = Alignment(horizontal="center")

    last_row = max(first_data_row, first_data_row + len(conciliacoes) - 1)
    _excel_apply_zebra(ws, first_data_row, last_row, 1, 10)
    _excel_apply_borders(ws, header_row, last_row, 1, 10)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:J{last_row}"
    _excel_autofit_columns(ws, min_width=12, max_width=46)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=conciliacao_{mes_ref}.xlsx"}
    )


@app.get("/api/relatorios/aplicacoes-financeiras")
def exportar_aplicacoes_financeiras(
    mes_referencia: Optional[str] = None,
    instituicao: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    today = date.today()
    mes_ref = mes_referencia or today.strftime("%Y-%m")

    q = db.query(models.AplicacaoFinanceira).filter(
        models.AplicacaoFinanceira.mes_referencia == mes_ref
    )
    if instituicao:
        q = q.filter(models.AplicacaoFinanceira.instituicao.ilike(f"%{instituicao}%"))
    registros = q.order_by(models.AplicacaoFinanceira.instituicao.asc(), models.AplicacaoFinanceira.produto.asc()).all()

    totais = {
        "saldo_anterior": round(sum(float(r.saldo_anterior or 0) for r in registros), 2),
        "aplicacoes": round(sum(float(r.aplicacoes or 0) for r in registros), 2),
        "rendimento_bruto": round(sum(float(r.rendimento_bruto or 0) for r in registros), 2),
        "imposto_renda": round(sum(float(r.imposto_renda or 0) for r in registros), 2),
        "iof": round(sum(float(r.iof or 0) for r in registros), 2),
        "impostos": round(sum(float(r.impostos or 0) for r in registros), 2),
        "rendimento_liquido": round(sum(float(r.rendimento_liquido or 0) for r in registros), 2),
        "resgate": round(sum(float(r.resgate or 0) for r in registros), 2),
        "saldo_atual": round(sum(float(r.saldo_atual or 0) for r in registros), 2),
    }

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Aplicações {mes_ref}"

    title_fill = PatternFill("solid", fgColor="1e3a5f")
    header_fill = PatternFill("solid", fgColor="1e3a5f")
    total_fill = PatternFill("solid", fgColor="E6F4EA")
    header_font = Font(color="FFFFFF", bold=True)
    title_font = Font(color="FFFFFF", bold=True, size=14)
    bold_font = Font(bold=True)
    thin_border = Border(
        left=Side(style="thin", color="D1D5DB"),
        right=Side(style="thin", color="D1D5DB"),
        top=Side(style="thin", color="D1D5DB"),
        bottom=Side(style="thin", color="D1D5DB")
    )
    money_fmt = 'R$ #,##0.00'

    ws.merge_cells("A1:K1")
    ws["A1"] = f"RELATÓRIO DE APLICAÇÕES FINANCEIRAS - {mes_ref}"
    ws["A1"].fill = title_fill
    ws["A1"].font = title_font
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    ws["A3"] = "Mês Referência"
    ws["B3"] = mes_ref
    ws["A4"] = "Total de Registros"
    ws["B4"] = len(registros)

    ws["A6"] = "Resumo Financeiro"
    ws["A6"].font = bold_font
    ws["A7"] = "SALDO ANTERIOR"
    ws["B7"] = totais["saldo_anterior"]
    ws["A8"] = "APLICAÇÕES (+)"
    ws["B8"] = totais["aplicacoes"]
    ws["A9"] = "RENDIMENTO BRUTO (+)"
    ws["B9"] = totais["rendimento_bruto"]
    ws["A10"] = "IMPOSTO DE RENDA (-)"
    ws["B10"] = totais["imposto_renda"]
    ws["A11"] = "IOF (-)"
    ws["B11"] = totais["iof"]
    ws["A12"] = "IMPOSTOS TOTAIS"
    ws["B12"] = totais["impostos"]
    ws["A13"] = "RENDIMENTO LÍQUIDO"
    ws["B13"] = totais["rendimento_liquido"]
    ws["A14"] = "RESGATES (-)"
    ws["B14"] = totais["resgate"]
    ws["A15"] = "SALDO ATUAL"
    ws["B15"] = totais["saldo_atual"]

    for row in range(7, 16):
        ws.cell(row=row, column=2).number_format = money_fmt

    headers = [
        "Instituição",
        "Produto",
        "Origem do Registro",
        "Conta",
        "Arquivo Importado",
        "SALDO ANTERIOR",
        "APLICAÇÕES (+)",
        "RENDIMENTO BRUTO (+)",
        "IMPOSTO DE RENDA (-)",
        "IOF",
        "IMPOSTOS TOTAIS",
        "RENDIMENTO LÍQUIDO",
        "RESGATES (-)",
        "SALDO ATUAL",
        "Observações"
    ]

    header_row = 17
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = thin_border

    first_data_row = header_row + 1
    for row_idx, reg in enumerate(registros, first_data_row):
        ws.cell(row=row_idx, column=1, value=reg.instituicao or "")
        ws.cell(row=row_idx, column=2, value=reg.produto or "")
        ws.cell(row=row_idx, column=3, value=(reg.origem_registro or "manual").replace("_", " ").title())
        ws.cell(row=row_idx, column=4, value=reg.conta_origem or "")
        ws.cell(row=row_idx, column=5, value=reg.arquivo_origem or "")
        ws.cell(row=row_idx, column=6, value=float(reg.saldo_anterior or 0))
        ws.cell(row=row_idx, column=7, value=float(reg.aplicacoes or 0))
        ws.cell(row=row_idx, column=8, value=float(reg.rendimento_bruto or 0))
        ws.cell(row=row_idx, column=9, value=float(reg.imposto_renda or 0))
        ws.cell(row=row_idx, column=10, value=float(reg.iof or 0))
        ws.cell(row=row_idx, column=11, value=float(reg.impostos or 0))
        ws.cell(row=row_idx, column=12, value=float(reg.rendimento_liquido or 0))
        ws.cell(row=row_idx, column=13, value=float(reg.resgate or 0))
        ws.cell(row=row_idx, column=14, value=float(reg.saldo_atual or 0))
        ws.cell(row=row_idx, column=15, value=reg.observacoes or "")

        for col in range(1, 16):
            cell = ws.cell(row=row_idx, column=col)
            cell.border = thin_border
            if col in [6, 7, 8, 9, 10, 11, 12, 13, 14]:
                cell.number_format = money_fmt
                cell.alignment = Alignment(horizontal="right", vertical="center")

    total_row = first_data_row + len(registros)
    _excel_apply_zebra(ws, first_data_row, total_row - 1, 1, 15)
    ws.cell(row=total_row, column=1, value="TOTAIS").font = bold_font
    ws.merge_cells(start_row=total_row, start_column=1, end_row=total_row, end_column=5)
    for col, key in zip(
        [6, 7, 8, 9, 10, 11, 12, 13, 14],
        ["saldo_anterior", "aplicacoes", "rendimento_bruto", "imposto_renda", "iof", "impostos", "rendimento_liquido", "resgate", "saldo_atual"]
    ):
        cell = ws.cell(row=total_row, column=col, value=totais[key])
        cell.font = bold_font
        cell.number_format = money_fmt
        cell.alignment = Alignment(horizontal="right", vertical="center")

    for col in range(1, 16):
        cell = ws.cell(row=total_row, column=col)
        cell.fill = total_fill
        cell.border = thin_border

    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:O{max(total_row, header_row + 1)}"

    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 18
    ws.column_dimensions["E"].width = 26
    ws.column_dimensions["F"].width = 16
    ws.column_dimensions["G"].width = 14
    ws.column_dimensions["H"].width = 18
    ws.column_dimensions["I"].width = 18
    ws.column_dimensions["J"].width = 14
    ws.column_dimensions["K"].width = 16
    ws.column_dimensions["L"].width = 18
    ws.column_dimensions["M"].width = 14
    ws.column_dimensions["N"].width = 16
    ws.column_dimensions["O"].width = 38

    for row in [3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]:
        ws.cell(row=row, column=1).font = bold_font

    ws["A6"].fill = PatternFill("solid", fgColor="E2E8F0")
    ws["B6"].fill = PatternFill("solid", fgColor="E2E8F0")

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=aplicacoes_financeiras_{mes_ref}.xlsx"}
    )


@app.get("/api/relatorios/previsao-orcamentaria")
def exportar_previsao_orcamentaria(
    ano: Optional[int] = None,
    mes: Optional[int] = None,
    tipo: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    hoje = date.today()
    ano_ref = ano or hoje.year
    mes_ref = mes or hoje.month
    analise = _gerar_analise_previsao_orcamentaria(db, ano_ref, mes_ref, tipo)
    resumo = analise["resumo"]
    itens = analise["itens"]
    status_labels = {
        "acima_do_previsto": "Acima do previsto",
        "abaixo_do_previsto": "Abaixo do previsto",
        "no_previsto": "Dentro do previsto",
        "sem_previsao": "Sem previsão",
        "sem_movimento": "Sem movimento",
    }

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Orçado x Realizado"

    tipo_titulo = (tipo or "geral").strip().lower()
    ws.merge_cells("A1:J1")
    ws["A1"] = f"PREVISÃO ORÇAMENTÁRIA - ORÇADO X REALIZADO - {ano_ref}-{mes_ref:02d} - {tipo_titulo.upper()}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    resumo_linhas = [
        ("Tipo", tipo_titulo),
        ("Total Previsto", resumo["total_previsto"]),
        ("Total Realizado", resumo["total_realizado"]),
        ("Desvio Total", resumo["total_desvio"]),
        ("Itens Monitorados", resumo["quantidade_itens"]),
        ("Alertas", resumo["quantidade_alertas"]),
        ("Sem Previsão", resumo["quantidade_sem_previsao"]),
    ]
    for idx, (label, value) in enumerate(resumo_linhas, start=3):
        ws.cell(row=idx, column=1, value=label)
        ws.cell(row=idx, column=2, value=value)
        ws.cell(row=idx, column=1).font = Font(bold=True)
        if isinstance(value, (int, float)) and idx in {4, 5, 6}:
            ws.cell(row=idx, column=2).number_format = 'R$ #,##0.00'

    header_row = 11
    headers = [
        "Código",
        "Conta",
        "Tipo",
        "Previsto",
        "Realizado",
        "Desvio",
        "Execução (%)",
        "Status",
        "Ação Recomendada",
        "Observações",
    ]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    fill_warning = PatternFill("solid", fgColor="FFF3CD")
    fill_danger = PatternFill("solid", fgColor="FDECEC")
    fill_success = PatternFill("solid", fgColor="E6F4EA")
    fill_info = PatternFill("solid", fgColor="E8F1FB")

    if not itens:
        itens = [{
            "conta_codigo": "",
            "conta_nome": "Sem contas para o filtro informado",
            "tipo": tipo or "",
            "valor_previsto": 0.0,
            "valor_realizado": 0.0,
            "desvio": 0.0,
            "percentual_execucao": None,
            "status": "sem_movimento",
            "acao_recomendada": "Sem ação imediata.",
            "observacoes": "",
        }]

    for idx, item in enumerate(itens, start=header_row + 1):
        ws.cell(row=idx, column=1, value=item.get("conta_codigo"))
        ws.cell(row=idx, column=2, value=item.get("conta_nome"))
        ws.cell(row=idx, column=3, value=item.get("tipo"))
        ws.cell(row=idx, column=4, value=float(item.get("valor_previsto") or 0))
        ws.cell(row=idx, column=5, value=float(item.get("valor_realizado") or 0))
        ws.cell(row=idx, column=6, value=float(item.get("desvio") or 0))
        ws.cell(row=idx, column=7, value=float(item.get("percentual_execucao") or 0) if item.get("percentual_execucao") is not None else None)
        ws.cell(row=idx, column=8, value=status_labels.get(item.get("status"), item.get("status")))
        ws.cell(row=idx, column=9, value=item.get("acao_recomendada"))
        ws.cell(row=idx, column=10, value=item.get("observacoes"))

        status = item.get("status")
        fill = None
        if status == "acima_do_previsto":
            fill = fill_danger
        elif status == "abaixo_do_previsto":
            fill = fill_warning
        elif status == "sem_previsao":
            fill = fill_info
        elif status == "no_previsto":
            fill = fill_success

        if fill:
            for col in range(1, 11):
                ws.cell(row=idx, column=col).fill = fill

    for row in ws.iter_rows(min_row=header_row + 1, max_row=ws.max_row, min_col=4, max_col=7):
        for cell in row:
            if cell.column in {4, 5, 6} and isinstance(cell.value, (int, float)):
                cell.number_format = 'R$ #,##0.00'
            if cell.column == 7 and isinstance(cell.value, (int, float)):
                cell.number_format = '0.00'

    for col_idx, width in {
        1: 12,
        2: 40,
        3: 12,
        4: 16,
        5: 16,
        6: 16,
        7: 14,
        8: 18,
        9: 60,
        10: 40,
    }.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    ws.freeze_panes = f"A{header_row + 1}"

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=previsao_orcamentaria_{ano_ref}_{mes_ref:02d}.xlsx"}
    )


@app.get("/api/relatorios/consolidado-financeiro")
def exportar_consolidado_financeiro(
    ano: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    ano_ref = ano or date.today().year
    meses = [f"{ano_ref}-{m:02d}" for m in range(1, 13)]
    previsoes_ano = db.query(models.PrevisaoOrcamentaria).filter(models.PrevisaoOrcamentaria.ano == ano_ref).all()
    previsao_map = {
        (p.conta_id, p.mes): float(p.valor_previsto or 0)
        for p in previsoes_ano
    }

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Consolidado {ano_ref}"

    detalhes_por_conta = []
    linhas_consolidado = []

    ws.merge_cells("A1:G1")
    ws["A1"] = f"RELATÓRIO CONSOLIDADO FINANCEIRO - {ano_ref}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")

    header_row = 3
    headers = [
        "Classificação (Nome)",
        "Previsão",
        "Mês",
        "Entradas",
        "Saídas",
        "Aplicações",
        "Saldo Líquido",
        "Diferença (Realizado - Previsão)",
    ]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=header)
        _excel_header_style(cell)

    first_data_row = header_row + 1
    total_entradas = 0.0
    total_saidas = 0.0
    total_aplicacoes = 0.0
    total_previsao = 0.0

    for idx, mes_ref in enumerate(meses):
        row = first_data_row + idx

        mensalidades = _pagamentos_recebidos_no_mes(db, mes_ref)
        outras_rendas = db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_ref).all()
        despesas = db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_ref).all()
        aplicacoes = db.query(models.AplicacaoFinanceira).filter(models.AplicacaoFinanceira.mes_referencia == mes_ref).all()

        entradas_conta_mes = defaultdict(float)
        entradas_meta_mes = {CODIGO_CONTA_MENSALIDADES: "Mensalidades"}
        entradas_conta_mes[CODIGO_CONTA_MENSALIDADES] += round(sum(float(p.valor_pago or 0) for p in mensalidades), 2)

        for r in outras_rendas:
            if not r.valor:
                continue
            codigo = (r.conta_codigo or CODIGO_CONTA_OUTRAS_ARRECADACOES).strip()
            nome = (r.conta_nome or r.categoria or "Outras arrecadações").strip()
            entradas_conta_mes[codigo] += float(r.valor)
            entradas_meta_mes[codigo] = nome

        saidas_conta_mes = defaultdict(float)
        saidas_meta_mes = {}
        for d in despesas:
            if not d.valor:
                continue
            codigo = (d.conta_codigo or "2.99").strip()
            nome = (d.conta_nome or d.categoria or "Outros").strip()
            saidas_conta_mes[codigo] += float(d.valor)
            saidas_meta_mes[codigo] = nome

        for codigo, valor in entradas_conta_mes.items():
            if abs(float(valor or 0)) <= 0.000001:
                continue
            conta_entrada = db.query(models.PlanoConta).filter(models.PlanoConta.codigo == codigo, models.PlanoConta.tipo == "entrada").first()
            previsao_valor = previsao_map.get((conta_entrada.id, int(mes_ref[-2:])), 0.0) if conta_entrada else 0.0
            linhas_consolidado.append({
                "classificacao": f"{codigo} - {entradas_meta_mes.get(codigo, '')}".strip(" -"),
                "previsao": float(previsao_valor or 0),
                "mes": mes_ref,
                "entradas": round(float(valor), 2),
                "saidas": 0.0,
                "aplicacoes": 0.0,
            })
            detalhes_por_conta.append({
                "mes": mes_ref,
                "tipo": "entrada",
                "codigo": codigo,
                "descricao": entradas_meta_mes.get(codigo, ""),
                "valor": round(float(valor), 2),
            })

        for codigo, valor in saidas_conta_mes.items():
            if abs(float(valor or 0)) <= 0.000001:
                continue
            conta_saida = db.query(models.PlanoConta).filter(models.PlanoConta.codigo == codigo, models.PlanoConta.tipo == "saida").first()
            previsao_valor = previsao_map.get((conta_saida.id, int(mes_ref[-2:])), 0.0) if conta_saida else 0.0
            linhas_consolidado.append({
                "classificacao": f"{codigo} - {saidas_meta_mes.get(codigo, '')}".strip(" -"),
                "previsao": float(previsao_valor or 0),
                "mes": mes_ref,
                "entradas": 0.0,
                "saidas": round(float(valor), 2),
                "aplicacoes": 0.0,
            })
            detalhes_por_conta.append({
                "mes": mes_ref,
                "tipo": "saida",
                "codigo": codigo,
                "descricao": saidas_meta_mes.get(codigo, ""),
                "valor": round(float(valor), 2),
            })

        for a in aplicacoes:
            aplicacao_valor = round(float(a.aplicacoes or 0), 2)
            if abs(aplicacao_valor) <= 0.000001:
                continue
            nome_aplicacao = " / ".join([x for x in [a.instituicao, a.produto] if x]) or "Aplicação financeira"
            linhas_consolidado.append({
                "classificacao": nome_aplicacao,
                "previsao": 0,
                "mes": mes_ref,
                "entradas": 0.0,
                "saidas": 0.0,
                "aplicacoes": aplicacao_valor,
            })

        entradas_valor = round(
            sum(float(p.valor_pago or 0) for p in mensalidades) +
            sum(float(r.valor or 0) for r in outras_rendas),
            2
        )
        saidas_valor = round(sum(float(d.valor or 0) for d in despesas), 2)
        aplicacoes_valor = round(sum(float(a.aplicacoes or 0) for a in aplicacoes), 2)
        saldo_liquido = round(entradas_valor - saidas_valor + aplicacoes_valor, 2)

        total_entradas += entradas_valor
        total_saidas += saidas_valor
        total_aplicacoes += aplicacoes_valor

    if not linhas_consolidado:
        linhas_consolidado.append({
            "classificacao": "Sem movimentação",
            "previsao": 0,
            "mes": f"{ano_ref}-01",
            "entradas": 0.0,
            "saidas": 0.0,
            "aplicacoes": 0.0,
        })

    linhas_consolidado = sorted(
        linhas_consolidado,
        key=lambda item: (item["mes"], item["classificacao"].lower())
    )

    for idx, item in enumerate(linhas_consolidado):
        row = first_data_row + idx
        previsao_linha = float(item["previsao"] or 0)
        saldo_linha = round(
            float(item["entradas"] or 0) - float(item["saidas"] or 0) + float(item["aplicacoes"] or 0),
            2
        )
        diferenca_linha = round(saldo_linha - previsao_linha, 2)
        ws.cell(row=row, column=1, value=item["classificacao"])
        ws.cell(row=row, column=2, value=previsao_linha)
        ws.cell(row=row, column=3, value=item["mes"])
        ws.cell(row=row, column=4, value=float(item["entradas"] or 0))
        ws.cell(row=row, column=5, value=float(item["saidas"] or 0))
        ws.cell(row=row, column=6, value=float(item["aplicacoes"] or 0))
        ws.cell(row=row, column=7, value=saldo_linha)
        ws.cell(row=row, column=8, value=diferenca_linha)
        total_previsao += previsao_linha

    fill_diff_positive = PatternFill("solid", fgColor="E6F4EA")
    fill_diff_negative = PatternFill("solid", fgColor="FDE8E8")
    fill_diff_neutral = PatternFill("solid", fgColor="F8FAFC")
    font_diff_positive = Font(color="166534")
    font_diff_negative = Font(color="B91C1C")
    font_diff_neutral = Font(color="374151")

    total_row = first_data_row + len(linhas_consolidado)
    ws.cell(row=total_row, column=1, value="TOTAL").font = Font(bold=True)
    ws.cell(row=total_row, column=4, value=round(total_entradas, 2)).font = Font(bold=True)
    ws.cell(row=total_row, column=5, value=round(total_saidas, 2)).font = Font(bold=True)
    ws.cell(row=total_row, column=6, value=round(total_aplicacoes, 2)).font = Font(bold=True)
    ws.cell(
        row=total_row,
        column=7,
        value=round(total_entradas - total_saidas + total_aplicacoes, 2)
    ).font = Font(bold=True)
    ws.cell(
        row=total_row,
        column=8,
        value=round((total_entradas - total_saidas + total_aplicacoes) - total_previsao, 2)
    ).font = Font(bold=True)

    for row in range(first_data_row, total_row + 1):
        ws.cell(row=row, column=3).alignment = Alignment(horizontal="center")
        for col in (2, 4, 5, 6, 7, 8):
            ws.cell(row=row, column=col).number_format = 'R$ #,##0.00'
            ws.cell(row=row, column=col).alignment = Alignment(horizontal="right")

    for col in range(1, 9):
        ws.cell(row=total_row, column=col).fill = PatternFill("solid", fgColor="E2E8F0")

    _excel_apply_zebra(ws, first_data_row, total_row - 1, 1, 8)
    _excel_apply_borders(ws, header_row, total_row, 1, 8)

    for row in range(first_data_row, total_row + 1):
        cell_diff = ws.cell(row=row, column=8)
        valor_diff = float(cell_diff.value or 0)
        if valor_diff > 0:
            cell_diff.fill = fill_diff_positive
            cell_diff.font = Font(bold=(row == total_row), color=font_diff_positive.color)
        elif valor_diff < 0:
            cell_diff.fill = fill_diff_negative
            cell_diff.font = Font(bold=(row == total_row), color=font_diff_negative.color)
        else:
            cell_diff.fill = fill_diff_neutral
            cell_diff.font = Font(bold=(row == total_row), color=font_diff_neutral.color)

    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:H{total_row}"
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].width = 16
    ws.column_dimensions["E"].width = 16
    ws.column_dimensions["F"].width = 16
    ws.column_dimensions["G"].width = 16
    ws.column_dimensions["H"].width = 22

    ws_det = wb.create_sheet(title=f"Detalhes Contas {ano_ref}")
    ws_det.merge_cells("A1:E1")
    ws_det["A1"] = f"DETALHAMENTO POR CONTA - {ano_ref}"
    ws_det["A1"].font = Font(bold=True, color="FFFFFF", size=13)
    ws_det["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws_det["A1"].alignment = Alignment(horizontal="center", vertical="center")

    det_header_row = 3
    det_headers = ["Mês", "Tipo", "Código da Conta", "Descrição da Conta", "Valor"]
    for col, header in enumerate(det_headers, 1):
        _excel_header_style(ws_det.cell(row=det_header_row, column=col, value=header))

    detalhes_ordenados = sorted(
        detalhes_por_conta,
        key=lambda item: (item["mes"], item["tipo"], _ordenar_codigo_conta(item["codigo"]))
    )

    det_first_data_row = det_header_row + 1
    for idx, item in enumerate(detalhes_ordenados):
        row = det_first_data_row + idx
        ws_det.cell(row=row, column=1, value=item["mes"])
        ws_det.cell(row=row, column=2, value="Entrada" if item["tipo"] == "entrada" else "Saída")
        ws_det.cell(row=row, column=3, value=item["codigo"])
        ws_det.cell(row=row, column=4, value=item["descricao"])
        ws_det.cell(row=row, column=5, value=item["valor"])
        ws_det.cell(row=row, column=5).number_format = 'R$ #,##0.00'
        ws_det.cell(row=row, column=5).alignment = Alignment(horizontal="right")

    det_last_row = max(det_first_data_row, det_first_data_row + len(detalhes_ordenados) - 1)
    _excel_apply_zebra(ws_det, det_first_data_row, det_last_row, 1, 5)
    _excel_apply_borders(ws_det, det_header_row, det_last_row, 1, 5)
    ws_det.freeze_panes = f"A{det_first_data_row}"
    ws_det.auto_filter.ref = f"A{det_header_row}:E{det_last_row}"
    ws_det.column_dimensions["A"].width = 14
    ws_det.column_dimensions["B"].width = 12
    ws_det.column_dimensions["C"].width = 18
    ws_det.column_dimensions["D"].width = 48
    ws_det.column_dimensions["E"].width = 18

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=consolidado_financeiro_{ano_ref}.xlsx"}
    )

@app.get("/api/relatorios/orcamento-anual")
def exportar_orcamento_anual(
    ano: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """Relatório anual mês a mês (Previsão x Realizado x Saldo) de despesas e
    receitas, uma linha por conta do plano de contas — no modelo da planilha
    "DESPESAS/RECEITAS" usada pela diretoria para acompanhar o orçamento."""
    ano_ref = ano or date.today().year
    meses_nomes = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]

    contas_entrada = db.query(models.PlanoConta).filter(models.PlanoConta.tipo == "entrada").order_by(
        models.PlanoConta.ordem.asc(), models.PlanoConta.codigo.asc()
    ).all()
    contas_saida = db.query(models.PlanoConta).filter(models.PlanoConta.tipo == "saida").order_by(
        models.PlanoConta.ordem.asc(), models.PlanoConta.codigo.asc()
    ).all()

    previsao_anual_por_conta = {
        p.conta_id: float(p.valor_previsto_anual or 0)
        for p in db.query(models.PrevisaoOrcamentariaAnual).filter(models.PrevisaoOrcamentariaAnual.ano == ano_ref).all()
    }
    previsao_mensal_por_conta = defaultdict(float)
    for p in db.query(models.PrevisaoOrcamentaria).filter(models.PrevisaoOrcamentaria.ano == ano_ref).all():
        previsao_mensal_por_conta[p.conta_id] += float(p.valor_previsto or 0)

    def previsao_anual_da_conta(conta_id: str) -> float:
        if conta_id in previsao_anual_por_conta:
            return previsao_anual_por_conta[conta_id]
        return previsao_mensal_por_conta.get(conta_id, 0.0)

    realizado_entrada = defaultdict(lambda: defaultdict(float))
    realizado_saida = defaultdict(lambda: defaultdict(float))

    for mes_num in range(1, 13):
        mes_ref = f"{ano_ref}-{mes_num:02d}"

        for pagamento in _pagamentos_recebidos_no_mes(db, mes_ref):
            if pagamento.valor_pago:
                realizado_entrada[CODIGO_CONTA_MENSALIDADES][mes_num] += float(pagamento.valor_pago)

        for r in db.query(models.OutraRenda).filter(models.OutraRenda.mes_referencia == mes_ref).all():
            if not r.valor:
                continue
            codigo = (r.conta_codigo or CODIGO_CONTA_OUTRAS_ARRECADACOES).strip()
            realizado_entrada[codigo][mes_num] += float(r.valor)

        for d in db.query(models.Despesa).filter(models.Despesa.mes_referencia == mes_ref).all():
            if not d.valor:
                continue
            codigo = (d.conta_codigo or "").strip()
            if not codigo:
                continue
            realizado_saida[codigo][mes_num] += float(d.valor)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Orçamento {ano_ref}"

    num_cols = 1 + 1 + 12 + 1 + 1  # classificação + previsão + 12 meses + total + saldo
    last_col_letter = get_column_letter(num_cols)

    def escrever_titulo(linha: int, texto: str):
        ws.merge_cells(f"A{linha}:{last_col_letter}{linha}")
        cell = ws.cell(row=linha, column=1, value=texto)
        cell.font = Font(bold=True, color="FFFFFF", size=14)
        cell.fill = PatternFill("solid", fgColor="1E3A5F")
        cell.alignment = Alignment(horizontal="center", vertical="center")

    def escrever_cabecalho(linha: int):
        headers = ["Classificação", "Previsão"] + meses_nomes + ["Total", "Saldo da Previsão"]
        for col, texto in enumerate(headers, start=1):
            _excel_header_style(ws.cell(row=linha, column=col, value=texto))

    def escrever_secao(linha_inicial: int, contas: list, realizado_por_conta: dict) -> tuple[int, dict]:
        """Escreve uma seção (despesas ou receitas) e retorna a próxima linha livre
        e os totais mensais/anuais da seção (para a linha R/D no final)."""
        totais_mes = defaultdict(float)
        total_previsao = 0.0
        total_geral = 0.0
        linha = linha_inicial

        for conta in contas:
            realizado_mes = realizado_por_conta.get(conta.codigo, {})
            previsao = previsao_anual_da_conta(conta.id)
            total_conta = sum(realizado_mes.get(m, 0.0) for m in range(1, 13))
            if previsao == 0 and total_conta == 0:
                continue

            ws.cell(row=linha, column=1, value=f"{conta.codigo} - {conta.nome}")
            ws.cell(row=linha, column=2, value=round(previsao, 2))
            for mes_num in range(1, 13):
                valor_mes = round(realizado_mes.get(mes_num, 0.0), 2)
                ws.cell(row=linha, column=3 + mes_num - 1, value=valor_mes)
                totais_mes[mes_num] += valor_mes
            ws.cell(row=linha, column=num_cols - 1, value=round(total_conta, 2))
            ws.cell(row=linha, column=num_cols, value=round(previsao - total_conta, 2))

            total_previsao += previsao
            total_geral += total_conta
            linha += 1

        ws.cell(row=linha, column=1, value="TOTAIS")
        ws.cell(row=linha, column=2, value=round(total_previsao, 2))
        for mes_num in range(1, 13):
            ws.cell(row=linha, column=3 + mes_num - 1, value=round(totais_mes[mes_num], 2))
        ws.cell(row=linha, column=num_cols - 1, value=round(total_geral, 2))
        ws.cell(row=linha, column=num_cols, value=round(total_previsao - total_geral, 2))
        for col in range(1, num_cols + 1):
            ws.cell(row=linha, column=col).font = Font(bold=True)
            ws.cell(row=linha, column=col).fill = PatternFill("solid", fgColor="FCE4D6")

        return linha + 1, {"mes": totais_mes, "previsao": total_previsao, "total": total_geral}

    linha = 1
    escrever_titulo(linha, f"DESPESAS - {ano_ref}")
    linha += 1
    escrever_cabecalho(linha)
    linha += 1
    linha, totais_despesas = escrever_secao(linha, contas_saida, realizado_saida)

    linha += 1
    escrever_titulo(linha, f"RECEITAS - {ano_ref}")
    linha += 1
    escrever_cabecalho(linha)
    linha += 1
    linha, totais_receitas = escrever_secao(linha, contas_entrada, realizado_entrada)

    linha += 1
    ws.cell(row=linha, column=1, value="R/D (Receita ÷ Despesa)")
    ws.cell(row=linha, column=1).font = Font(bold=True, italic=True)
    for mes_num in range(1, 13):
        despesa_mes = totais_despesas["mes"].get(mes_num, 0.0)
        receita_mes = totais_receitas["mes"].get(mes_num, 0.0)
        razao = round(receita_mes / despesa_mes, 4) if despesa_mes else None
        cell = ws.cell(row=linha, column=3 + mes_num - 1, value=razao)
        cell.number_format = '0.00'
    if totais_despesas["total"]:
        cell_total = ws.cell(row=linha, column=num_cols - 1, value=round(totais_receitas["total"] / totais_despesas["total"], 4))
        cell_total.number_format = '0.00'

    for row in ws.iter_rows(min_row=3, max_row=ws.max_row, min_col=2, max_col=num_cols - 1):
        for cell in row:
            if isinstance(cell.value, (int, float)):
                cell.number_format = 'R$ #,##0.00'

    ws.column_dimensions["A"].width = 46
    for col in range(2, num_cols + 1):
        ws.column_dimensions[get_column_letter(col)].width = 14
    ws.column_dimensions[get_column_letter(num_cols)].width = 18

    ws.freeze_panes = "B4"

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=orcamento_anual_{ano_ref}.xlsx"}
    )


@app.get("/api/relatorios/festas/{festa_id}")
def exportar_festa(
    festa_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    festa = db.query(models.Festa).filter(models.Festa.id == festa_id).first()
    if not festa:
        raise HTTPException(status_code=404, detail="Festa não encontrada")
    
    parts = db.query(models.ParticipacaoFesta).filter(models.ParticipacaoFesta.festa_id == festa_id).all()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Participantes"
    ws.merge_cells("A1:F1")
    ws["A1"] = f"LISTA DE PARTICIPANTES - {festa.nome_festa}"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="1E3A5F")
    ws["A1"].alignment = Alignment(horizontal="center")
    ws["A2"] = f"Data: {festa.data_festa} | Local: {festa.local_festa}"
    ws.merge_cells("A2:F2")
    
    headers = ["Nome Participante", "Tipo", "Membro Titular", "Dependente/Convidado", "Custo Convite", "Pago"]
    header_row = 4
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=header_row, column=col, value=h)
        _excel_header_style(cell)
    
    first_data_row = header_row + 1
    for row, p in enumerate(parts, first_data_row):
        membro_nome = ""
        if p.membro_id:
            m = db.query(models.Membro).filter(models.Membro.id == p.membro_id).first()
            if m:
                membro_nome = m.nome_completo
        ws.cell(row=row, column=1, value=p.nome_participante)
        ws.cell(row=row, column=2, value=p.tipo_participante)
        ws.cell(row=row, column=3, value=membro_nome)
        ws.cell(row=row, column=4, value=p.nome_dependente or "")
        ws.cell(row=row, column=5, value=float(p.custo_convite) if p.custo_convite else 0)
        ws.cell(row=row, column=6, value="Sim" if p.pago else "Não")
        ws.cell(row=row, column=5).number_format = 'R$ #,##0.00'
        ws.cell(row=row, column=5).alignment = Alignment(horizontal="right")
        ws.cell(row=row, column=6).alignment = Alignment(horizontal="center")

    total_row = first_data_row + len(parts)
    _excel_apply_zebra(ws, first_data_row, total_row - 1, 1, 6)
    ws.cell(row=total_row, column=4, value="TOTAL").font = Font(bold=True)
    ws.cell(row=total_row, column=5, value=round(sum(float(p.custo_convite or 0) for p in parts), 2)).font = Font(bold=True)
    ws.cell(row=total_row, column=5).number_format = 'R$ #,##0.00'
    ws.cell(row=total_row, column=4).fill = PatternFill("solid", fgColor="E2E8F0")
    ws.cell(row=total_row, column=5).fill = PatternFill("solid", fgColor="E2E8F0")

    _excel_apply_borders(ws, header_row, total_row, 1, 6)
    ws.freeze_panes = f"A{first_data_row}"
    ws.auto_filter.ref = f"A{header_row}:F{total_row}"
    _excel_autofit_columns(ws, min_width=12, max_width=44)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=festa_{festa_id}.xlsx"}
    )

# ════════════════════════════════════════════════════════════════════════════════
# ETIQUETAS
# ════════════════════════════════════════════════════════════════════════════════
# ════════════════════════════════════════════════════════════════════════════════
# ETIQUETAS - LISTAR MEMBROS (JSON PARA FRONTEND)
# ════════════════════════════════════════════════════════════════════════════════

@app.get("/api/etiquetas/membros")
def listar_membros(
    status: Optional[str] = "ativo",
    nome: Optional[str] = None,
    cidade: Optional[str] = None,
    sexo: Optional[str] = None,
    categoria: Optional[str] = None,
    sem_email: Optional[bool] = False,
    sem_whatsapp: Optional[bool] = False,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    q = db.query(models.Membro)

    if status:
        q = q.filter(models.Membro.status == status)

    if nome:
        q = q.filter(models.Membro.nome_completo.ilike(f"%{nome}%"))

    if cidade:
        q = q.filter(models.Membro.cidade.ilike(f"%{cidade}%"))

    if sexo:
        sexo_normalizado = sexo.strip().lower()
        if sexo_normalizado in ("masculino", "m"):
            valores_sexo = ["masculino", "m"]
        elif sexo_normalizado in ("feminino", "f"):
            valores_sexo = ["feminino", "f"]
        else:
            valores_sexo = [sexo_normalizado]

        q = q.filter(sql_func.lower(models.Membro.sexo).in_(valores_sexo))

    if categoria:
        categoria_normalizada = categoria.strip()
        if categoria_normalizada.lower() == "outros":
            q = q.filter(
                or_(
                    models.Membro.cat == None,
                    models.Membro.cat == "",
                    sql_func.lower(models.Membro.cat).notin_(["clt", "1711", "1712"])
                )
            )
        else:
            q = q.filter(sql_func.lower(models.Membro.cat) == categoria_normalizada.lower())

    if sem_email:
        q = q.filter(
            (models.Membro.email == None) |
            (models.Membro.email == "")
        )

    if sem_whatsapp:
        q = q.filter(
            (models.Membro.celular == None) |
            (models.Membro.celular == "")
        )

    membros = q.order_by(models.Membro.nome_completo).all()

    return {
        "total": len(membros),
        "membros": [
            {
                "id": m.id,
                "nome_completo": m.nome_completo,
                "endereco": m.endereco,
                "bairro": m.bairro,
                "cidade": m.cidade,
                "estado": m.estado,
                "cep": m.cep,
                "email": m.email,
                "telefone": m.telefone,
                "celular": m.celular,
            }
            for m in membros
        ]
    }


@app.get("/api/etiquetas")
def gerar_etiquetas(
    status: Optional[str] = "ativo",
    ids: Optional[str] = None,
    categoria: Optional[str] = None,
    margem_superior: float = Query(12.7, ge=0, le=60),
    margem_esquerda: float = Query(3.97, ge=0, le=40),
    espaco_colunas: float = Query(4.76, ge=0, le=20),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    # Pimaco 6281 / 6181 (Avery 5161): folha Carta, 2 colunas x 10 linhas,
    # etiquetas 25,4 x 101,6 mm, sem espaço entre linhas. Medidas absolutas a
    # partir da borda da folha; imprimir em "Tamanho real" (escala 100%).
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase.pdfmetrics import stringWidth

    q = db.query(models.Membro)
    if ids:
        id_list = ids.split(",")
        q = q.filter(models.Membro.id.in_(id_list))
    elif status:
        q = q.filter(models.Membro.status == status)
    if categoria:
        categoria_normalizada = categoria.strip()
        if categoria_normalizada.lower() == "outros":
            q = q.filter(
                or_(
                    models.Membro.cat == None,
                    models.Membro.cat == "",
                    sql_func.lower(models.Membro.cat).notin_(["clt", "1711", "1712"])
                )
            )
        else:
            q = q.filter(sql_func.lower(models.Membro.cat) == categoria_normalizada.lower())
    membros = q.order_by(models.Membro.nome_completo).all()

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setTitle("Etiquetas Postais UNACOB")
    _, height = letter

    cols, rows_per_page = 2, 10
    label_w, label_h = 101.6 * mm, 25.4 * mm
    passo_x = (101.6 + espaco_colunas) * mm
    margem_x, margem_y = margem_esquerda * mm, margem_superior * mm
    recuo = 5 * mm
    largura_texto = label_w - 2 * recuo

    def caber(texto, fonte, tamanho):
        texto = (texto or "").strip()
        if stringWidth(texto, fonte, tamanho) <= largura_texto:
            return texto
        while texto and stringWidth(texto + "...", fonte, tamanho) > largura_texto:
            texto = texto[:-1]
        return texto.rstrip() + "..."

    for count, m in enumerate(membros):
        if count > 0 and count % (cols * rows_per_page) == 0:
            c.showPage()

        pos = count % (cols * rows_per_page)
        col, row = pos % cols, pos // cols
        lx = margem_x + col * passo_x
        topo = height - margem_y - row * label_h

        endereco = ", ".join(v for v in [m.endereco, m.numero] if v)
        if m.complemento:
            endereco += f" - {m.complemento}"
        cidade_uf = f"{m.cidade or 'Bauru'}/{m.estado or 'SP'}"
        linha4 = " - ".join(v for v in [m.cep, cidade_uf] if v)

        linhas = [
            ("Helvetica-Bold", 10, m.nome_completo),
            ("Helvetica", 9, endereco),
            ("Helvetica", 9, m.bairro),
            ("Helvetica", 9, linha4),
        ]
        entrelinha = 11.5  # pt
        # bloco de 4 linhas centralizado verticalmente na etiqueta
        y = topo - (label_h - entrelinha * len(linhas)) / 2 - 10.5
        for fonte, tamanho, texto in linhas:
            c.setFont(fonte, tamanho)
            c.drawString(lx + recuo, y, caber(texto, fonte, tamanho))
            y -= entrelinha

    c.save()
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=etiquetas.pdf"}
    )

@app.post("/api/etiquetas/pdf")
def gerar_etiquetas_post(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    # Mesma geração do GET, mas com os ids no corpo: com centenas de membros
    # selecionados a URL do GET passa do limite do nginx (414).
    ids = payload.get("ids") or []
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise HTTPException(status_code=422, detail="ids deve ser uma lista de textos")

    def medida(campo, padrao, maximo):
        try:
            valor = float(payload.get(campo, padrao))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail=f"{campo} inválido")
        if not 0 <= valor <= maximo:
            raise HTTPException(status_code=422, detail=f"{campo} deve estar entre 0 e {maximo} mm")
        return valor

    return gerar_etiquetas(
        status="ativo",
        ids=",".join(ids) or None,
        categoria=None,
        margem_superior=medida("margem_superior", 12.7, 60),
        margem_esquerda=medida("margem_esquerda", 3.97, 40),
        espaco_colunas=medida("espaco_colunas", 4.76, 20),
        db=db,
        current_user=current_user,
    )

# ════════════════════════════════════════════════════════════════════════════════
# SERVE FRONTEND STATIC FILES
# ════════════════════════════════════════════════════════════════════════════════
from fastapi.staticfiles import StaticFiles

_static_dir = os.path.join(os.path.dirname(__file__), "../frontend/dist")
if os.path.exists(_static_dir):
    app.mount("/assets", StaticFiles(directory=f"{_static_dir}/assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_frontend(full_path: str):
        index_file = os.path.join(_static_dir, "index.html")
        return FileResponse(index_file)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
