import { useCallback, useEffect, useState, useMemo } from 'react';
import api from '../api';
import toast from 'react-hot-toast';
import { Download, Upload, Search, Users, FileText, FileSpreadsheet } from 'lucide-react';

import { format, subMonths, addMonths } from 'date-fns';
import { getApiErrorMessage } from '../utils/apiError';
import InlineHelpCard from '../components/InlineHelpCard';
import MoedaInput from '../components/MoedaInput';
import { formatDateBR, parseMoedaBR, formatMoedaBR } from '../utils/formatters';

const HELP_BY_ROLE = {
  administrador: 'Priorize conferência de importações, diagnóstico DABB, pendências e impacto financeiro antes de confirmar ações em lote.',
  gerente: 'Use esta tela para acompanhar recebimentos, tratar pendências de conciliação e revisar o mês ativo antes do fechamento.',
  assistente: 'Use esta tela para revisar recebimentos, identificar pendências e confirmar o arquivo certo antes de importar.',
};

const HELP_LINKS = [
  { to: '/documentacao/manual', label: 'Abrir manual do usuário' },
  { to: '/documentacao/importacoes', label: 'Ver guia de importações' },
  { to: '/documentacao/troubleshooting', label: 'Ver ajuda para problemas comuns' },
];

// --- FUNÇÕES AUXILIARES ---
const fmt = v => new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(v || 0);

const UNIDADES = ['', 'um', 'dois', 'três', 'quatro', 'cinco', 'seis', 'sete', 'oito', 'nove'];
const DEZ_A_DEZENOVE = ['dez', 'onze', 'doze', 'treze', 'quatorze', 'quinze', 'dezesseis', 'dezessete', 'dezoito', 'dezenove'];
const DEZENAS = ['', '', 'vinte', 'trinta', 'quarenta', 'cinquenta', 'sessenta', 'setenta', 'oitenta', 'noventa'];
const CENTENAS = ['', 'cento', 'duzentos', 'trezentos', 'quatrocentos', 'quinhentos', 'seiscentos', 'setecentos', 'oitocentos', 'novecentos'];

function numeroAte999PorExtenso(numero) {
  const n = Number(numero) || 0;
  if (n === 0) return 'zero';
  if (n === 100) return 'cem';

  const centenas = Math.floor(n / 100);
  const resto = n % 100;
  const dezenas = Math.floor(resto / 10);
  const unidades = resto % 10;
  const partes = [];

  if (centenas) partes.push(CENTENAS[centenas]);

  if (resto >= 10 && resto <= 19) {
    partes.push(DEZ_A_DEZENOVE[resto - 10]);
  } else {
    if (dezenas) partes.push(DEZENAS[dezenas]);
    if (unidades) partes.push(UNIDADES[unidades]);
  }

  return partes.filter(Boolean).join(' e ');
}

function getMeses() {
  const result = [];
  for (let i = 0; i < 12; i++) {
    const d = subMonths(new Date(), i);
    result.push(format(d, 'yyyy-MM'));
  }
  return result;
}

const MESES_RETROATIVOS = 12;
const MESES_ADIANTADOS = 12;

// Meses selecionáveis para "quais meses estão sendo pagos": 12 meses atrasados e
// 12 adiantados em torno do mês vigente do painel (o mês em que o pagamento está
// sendo lançado). Contar a partir do painel, e não de hoje, permite lançar depois
// um pagamento antigo (ex.: painel jan/2026 -> jan/2025 a jan/2027).
// A virada de ano é automática.
function getMesesSelecionaveis(mesReferencia) {
  const ref = /^\d{4}-\d{2}$/.test(mesReferencia || '') ? mesReferencia : format(new Date(), 'yyyy-MM');
  const centro = new Date(`${ref}-01T12:00:00`);
  const result = [];
  for (let i = -MESES_RETROATIVOS; i <= MESES_ADIANTADOS; i++) {
    result.push(format(addMonths(centro, i), 'yyyy-MM'));
  }
  return result;
}

// Diferença em meses entre duas competências 'YYYY-MM' (b - a).
function diffMeses(a, b) {
  const [ay, am] = a.split('-').map(Number);
  const [by, bm] = b.split('-').map(Number);
  return (by - ay) * 12 + (bm - am);
}

function valorPorExtenso(valor) {
  const numero = parseMoedaBR(valor);
  if (!Number.isFinite(numero) || numero <= 0) return '';

  const valorArredondado = Number(numero.toFixed(2));
  const reais = Math.floor(valorArredondado);
  const centavos = Math.round((valorArredondado - reais) * 100);
  const partes = [];

  if (reais > 0) {
    if (reais < 1000) {
      partes.push(`${numeroAte999PorExtenso(reais)} ${reais === 1 ? 'real' : 'reais'}`);
    } else {
      partes.push(`${reais.toLocaleString('pt-BR')} ${reais === 1 ? 'real' : 'reais'}`);
    }
  }

  if (centavos > 0) {
    const centavosTexto = numeroAte999PorExtenso(centavos);
    partes.push(`${centavosTexto} ${centavos === 1 ? 'centavo' : 'centavos'}`);
  }

  return partes.join(' e ');
}

function asArray(value) {
  return Array.isArray(value) ? value : [];
}

function csvEscape(value) {
  const text = String(value ?? '');
  if (text.includes(';') || text.includes('"') || text.includes('\n')) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

function baixarCsvCodigosDabb(filename, items) {
  if (!Array.isArray(items) || items.length === 0) return;
  const linhas = [
    ['codigo_dabb', 'quantidade', 'valores', 'meses', 'registros'].map(csvEscape).join(';'),
    ...items.map((item) => [
      item.codigo_dabb,
      item.quantidade,
      asArray(item.valores).join(', '),
      asArray(item.meses).join(', '),
      asArray(item.registros).join(', '),
    ].map(csvEscape).join(';'))
  ];
  const blob = new Blob(["\ufeff" + linhas.join('\n')], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

const AVISO_DATA_CREDITO = 'Informe a data do crédito em conta (linha "CREDITO CONVENIO" do extrato) antes de importar.';
const DABB_HISTORY_STORAGE_KEY = 'unacob_dabb_import_history';

function sanitizeHistoricoItem(item) {
  return {
    id: item?.id || `${Date.now()}`,
    arquivo: String(item?.arquivo || 'arquivo_bancario'),
    importedAt: String(item?.importedAt || new Date().toISOString()),
    mes: String(item?.mes || ''),
    codigosSemMembro: asArray(item?.codigosSemMembro),
    codigosAmbiguos: asArray(item?.codigosAmbiguos),
    diagnosticoDabb: item?.diagnosticoDabb || null,
  };
}

function loadHistoricoDabb() {
  try {
    const raw = window.localStorage.getItem(DABB_HISTORY_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return asArray(parsed).map(sanitizeHistoricoItem);
  } catch {
    return [];
  }
}

function saveHistoricoDabb(items) {
  try {
    window.localStorage.setItem(DABB_HISTORY_STORAGE_KEY, JSON.stringify(asArray(items).slice(0, 12)));
  } catch {
    // noop
  }
}

function mesExtenso(mesAno) {
  const meses = ['janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro'];
  if (!mesAno) return '';
  const [, mes] = mesAno.split('-');
  return meses[parseInt(mes, 10) - 1];
}

  function anoExtenso(mesAno) {
    if (!mesAno || !mesAno.includes('-')) return '';
    return mesAno.split('-')[0];
  }

  function dataHoje() {
    const d = new Date();
    return `${d.getDate().toString().padStart(2, '0')}/${(d.getMonth() + 1).toString().padStart(2, '0')}/${d.getFullYear()}`;
  }

export default function Pagamentos() {
  const handleImportPdfBB = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;

    if (!file.name.toLowerCase().endsWith('.pdf')) {
      toast.error('Selecione um arquivo PDF do Banco do Brasil');
      e.target.value = '';
      return;
    }

    if (!dataLancamentoRet) {
      toast.error(AVISO_DATA_CREDITO);
      e.target.value = '';
      return;
    }

    const formData = new FormData();
    formData.append('file', file);
    formData.append('data_lancamento', dataLancamentoRet);

    setImportandoBanco(true);
    try {
      const res = await api.post('/conciliacao/importar/pdf-bb', formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
      });
      aplicarResultadoImportacaoDabb(res, file, 'PDF BB');
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao importar PDF do Banco do Brasil'));
    } finally {
      setImportandoBanco(false);
      e.target.value = '';
    }
  };
    // Estados para assinatura do recibo
    const [assinaturaNome, setAssinaturaNome] = useState('Sérgio Golino');
    const [assinaturaCargo, setAssinaturaCargo] = useState('Assessor Financeiro/UNACOB');
    // Campo editável para meses referentes no recibo
    const [referenteMeses, setReferenteMeses] = useState('');
  // Estados de dados e filtros
  const [mes, setMes] = useState(format(new Date(), 'yyyy-MM'));
  const [search, setSearch] = useState('');
  const [painel, setPainel] = useState([]);
  const [loading, setLoading] = useState(true);
  
  // Estados de UI e Modais
  const [viewMode, setViewMode] = useState('cards');
  const [modal, setModal] = useState(false);
  // Valor da mensalidade por competência (configuração da Remessa DABB + reajustes).
  const [valoresMensalidade, setValoresMensalidade] = useState({});
  const [selected, setSelected] = useState(null);
  const [showRecibo, setShowRecibo] = useState(false);
  const [showModalDevedores, setShowModalDevedores] = useState(false);
  const [buscaDevedores, setBuscaDevedores] = useState('');
  const [devedoresData, setDevedoresData] = useState([]);
  const [loadingDevedores, setLoadingDevedores] = useState(false);

  const asArray = (val) => (Array.isArray(val) ? val : []);

  const carregarDevedores = useCallback((termo = '') => {
    setLoadingDevedores(true);
    api.get('/relatorios/devedores', { params: { busca: termo, mes_referencia: mes, formato: 'json' } })
      .then(r => setDevedoresData(asArray(r.data?.devedores)))
      .catch(err => toast.error(getApiErrorMessage(err, 'Erro ao consultar devedores')))
      .finally(() => setLoadingDevedores(false));
  }, [mes]);

  const abrirModalDevedores = () => {
    setShowModalDevedores(true);
    carregarDevedores(buscaDevedores);
  };

  const baixarRelatorio = async (url, filename, params = {}) => {
    try {
      const response = await api.get(url, { responseType: 'blob', params });
      const blob = new Blob([response.data], { type: response.headers?.['content-type'] || 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
      const blobUrl = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = blobUrl;
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(blobUrl);
      toast.success('Relatório baixado com sucesso.');
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao baixar relatório'));
    }
  };

  
  // Estados de Formulario e Processamento
  const [form, setForm] = useState({
    valor_pago: '',
    data_pagamento: format(new Date(), 'yyyy-MM-dd'),
    data_credito_banco: '',
    status_pagamento: 'pago',
    forma_pagamento: 'dinheiro',
    observacoes: '',
    competencias: []
  });
  const [saving, setSaving] = useState(false);
  // Meses já pagos do associado aberto no modal: { membroId, meses: { 'yyyy-MM': { valor, data } } }
  const [mesesPagos, setMesesPagos] = useState({ membroId: null, meses: {} });
  const [importandoBanco, setImportandoBanco] = useState(false);
  // Data em que o crédito realmente caiu na conta (pode ser posterior às competências
  // do arquivo RET/REM); usada para lançar o valor total no mês correto do balancete.
  const [dataLancamentoRet, setDataLancamentoRet] = useState('');
  const [pendenciasConcil, setPendenciasConcil] = useState([]);
  const [carregandoPendencias, setCarregandoPendencias] = useState(false);
  const [confirmandoPendencia, setConfirmandoPendencia] = useState('');
  const [ultimoDiagnosticoDabb, setUltimoDiagnosticoDabb] = useState(null);
  const [historicoDabb, setHistoricoDabb] = useState([]);
  const [reparandoDabb, setReparandoDabb] = useState(false);
  const valorPagoFormatado = formatMoedaBR(form.valor_pago);
  const referenciaReciboTexto = referenteMeses.trim() || `${mesExtenso(mes)} de ${anoExtenso(mes)}`;

  useEffect(() => {
    setHistoricoDabb(loadHistoricoDabb());
  }, []);

  // Helper para atualizar campos do form
  const setF = (key, value) => setForm(prev => ({ ...prev, [key]: value }));

  const handleValorPagoChange = (e) => {
    let val = e.target.value;
    if (!val || val.trim() === '') {
      setF('valor_pago', '');
      return;
    }
    // Converte '.' em ',' automaticamente
    val = val.replace(/\./g, ',');
    // Permite apenas dígitos e vírgula
    val = val.replace(/[^0-9,]/g, '');
    // Permite no máximo uma vírgula
    const parts = val.split(',');
    if (parts.length > 2) {
      val = parts[0] + ',' + parts.slice(1).join('');
    }
    // Permite no máximo 2 casas decimais após a vírgula
    if (parts.length === 2 && parts[1].length > 2) {
      val = parts[0] + ',' + parts[1].slice(0, 2);
    }
    setF('valor_pago', val);
  };

  const handleValorPagoBlur = () => {
    if (!form.valor_pago || form.valor_pago.trim() === '') {
      if (form.status_pagamento === 'pago') {
        setF('valor_pago', '0,00');
      }
      return;
    }
    const num = parseMoedaBR(form.valor_pago);
    setF('valor_pago', formatMoedaBR(num));
  };

  // Lógica de Separação de Dados (Pagos vs Pendentes)
  const { pagos, pendentes, totalArrecadado } = useMemo(() => {
    const listaPainel = asArray(painel);
    const p = listaPainel.filter(i => i.status === 'pago');
    const d = listaPainel.filter(i => i.status !== 'pago');
    const total = p.reduce((acc, curr) => acc + (Number(curr.valor_pago) || 0), 0);
    return { pagos: p, pendentes: d, totalArrecadado: total };
  }, [painel]);

  // Chamadas API
  const load = useCallback(() => {
    setLoading(true);
    api.get('/pagamentos/painel', { params: { mes_referencia: mes, search } })
      .then(r => setPainel(asArray(r.data)))
      .catch(err => toast.error(getApiErrorMessage(err, 'Erro ao carregar painel')))
      .finally(() => setLoading(false));
  }, [mes, search]);

  const loadPendenciasConcil = useCallback(() => {
    setCarregandoPendencias(true);
    api.get('/pagamentos/pendencias-conciliacao-manual', { params: { mes_referencia: mes } })
      .then(r => setPendenciasConcil(asArray(r.data?.pendencias)))
      .catch(() => setPendenciasConcil([]))
      .finally(() => setCarregandoPendencias(false));
  }, [mes]);

  const aplicarResultadoImportacaoDabb = useCallback((res, file, origemLabel) => {
    const total = Number(res.data?.total_importados || 0);
    const baixasAutomaticas = Number(res.data?.total_baixas_automaticas || 0);
    const semMembro = Number(res.data?.total_sem_membro || 0);
    const codigosAmbiguos = Number(res.data?.total_codigos_ambiguos || 0);
    const codigosSemMembro = Array.isArray(res.data?.codigos_sem_membro) ? res.data.codigos_sem_membro : [];
    const codigosAmbiguosLista = Array.isArray(res.data?.codigos_ambiguos) ? res.data.codigos_ambiguos : [];
    const diagnosticoDabb = res.data?.diagnostico_dabb;
    const mesesImportados = Array.isArray(res.data?.meses_importados) ? res.data.meses_importados : [];

    const diagnosticoAtual = {
      id: `${Date.now()}-${file.name || 'arquivo'}`,
      arquivo: file.name || 'arquivo_bancario',
      importedAt: new Date().toISOString(),
      mes: mesesImportados[0] || mes,
      codigosSemMembro,
      codigosAmbiguos: codigosAmbiguosLista,
      diagnosticoDabb,
      totalDebitado: Number(res.data?.total_debitado || 0),
      debitosRecusados: Array.isArray(res.data?.debitos_recusados) ? res.data.debitos_recusados : [],
    };

    setUltimoDiagnosticoDabb(diagnosticoAtual);
    setHistoricoDabb(prev => {
      const next = [diagnosticoAtual, ...prev.filter(item => item.arquivo !== diagnosticoAtual.arquivo || item.importedAt !== diagnosticoAtual.importedAt)]
        .slice(0, 12);
      saveHistoricoDabb(next);
      return next;
    });

    if (total > 0) {
      toast.success(res.data?.mensagem || `${total} lançamento(s) bancário(s) importado(s).`);
    } else {
      toast('Nenhum lançamento novo foi importado.');
    }

    const aConferir = Number(res.data?.total_a_conferir || 0);
    if (aConferir > 0) {
      toast(`${aConferir} crédito(s) ficaram pendentes para conferência: mês já pago ou valor que não fecha.`);
    }

    if (baixasAutomaticas > 0 || semMembro > 0 || codigosAmbiguos > 0) {
      toast(
        `DABB: ${baixasAutomaticas} baixa(s) automática(s), ${semMembro} sem membro, ${codigosAmbiguos} código(s) ambíguo(s).`
      );
    }

    if (diagnosticoDabb?.linhas_detalhe_encontradas > 0) {
      const motivos = diagnosticoDabb?.motivos_invalidos || {};
      const resumoMotivos = Object.entries(motivos)
        .map(([motivo, qtd]) => `${motivo}: ${qtd}`)
        .join(', ');
      toast(
        `${origemLabel}: detalhes ${diagnosticoDabb.linhas_detalhe_encontradas}, válidas ${diagnosticoDabb.linhas_detalhe_validas}` +
        (resumoMotivos ? `, inválidas por motivo -> ${resumoMotivos}` : '.')
      );
    }

    if (codigosSemMembro.length > 0) {
      const amostra = codigosSemMembro
        .slice(0, 5)
        .map(item => item.codigo_dabb)
        .join(', ');
      toast(
        `Codigos DABB sem cadastro na tabela de membros: ${codigosSemMembro.length}. Ex.: ${amostra}`
      );
    }

    if (mesesImportados.length > 0 && !mesesImportados.includes(mes)) {
      setMes(mesesImportados[0]);
    } else {
      load();
      loadPendenciasConcil();
    }
  }, [load, loadPendenciasConcil, mes]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { loadPendenciasConcil(); }, [loadPendenciasConcil]);

  // Ações
  const resetReciboState = useCallback(() => {
    setShowRecibo(false);
    setReferenteMeses('');
  }, []);

  const closePagamentoModal = useCallback(() => {
    resetReciboState();
    setModal(false);
    setSelected(null);
  }, [resetReciboState]);

  const openPagamento = (item) => {
    resetReciboState();
    setSelected(item);
    // O modal sempre abre um NOVO depósito. Se o mês do painel já está pago, não
    // traz os dados do lançamento anterior nem marca esse mês: o associado pode ter
    // pago duas vezes no mesmo mês (ex.: dia 1 o mês passado e dia 30 o atual).
    // Para corrigir um lançamento, basta marcar o mês: o sistema pergunta antes.
    const jaPago = item.status === 'pago';
    setForm({
      valor_pago: item.valor_mensalidade ? formatMoedaBR(item.valor_mensalidade) : '',
      data_pagamento: format(new Date(), 'yyyy-MM-dd'),
      data_credito_banco: '',
      status_pagamento: 'pago',
      forma_pagamento: 'transferencia',
      observacoes: '',
      competencias: jaPago ? [] : [mes]
    });
    setModal(true);
  };

  useEffect(() => {
    if (!mes) return;
    api.get('/pagamentos/valores-mensalidade', {
      params: { mes_referencia: mes, meses_antes: MESES_RETROATIVOS, meses_depois: MESES_ADIANTADOS },
    })
      .then(({ data }) => setValoresMensalidade(data || {}))
      .catch(() => setValoresMensalidade({}));
  }, [mes]);

  const membroAbertoId = modal && selected ? selected.membro_id : null;
  useEffect(() => {
    if (!membroAbertoId) return undefined;
    let ativo = true;
    setMesesPagos({ membroId: membroAbertoId, meses: {} });
    api.get('/pagamentos', { params: { membro_id: membroAbertoId, status_pagamento: 'pago' } })
      .then(({ data }) => {
        if (!ativo) return;
        const meses = {};
        (data || []).forEach(p => {
          // um mês pode ter mais de um depósito (complemento): soma os valores
          const atual = meses[p.mes_referencia];
          const dataP = p.data_credito_banco || p.data_pagamento;
          meses[p.mes_referencia] = atual
            ? { valor: Number(atual.valor || 0) + Number(p.valor_pago || 0), data: [atual.data, dataP].filter(Boolean).join(' e ') }
            : { valor: p.valor_pago, data: dataP };
        });
        setMesesPagos({ membroId: membroAbertoId, meses });
      })
      // sem a lista o modal só perde o aviso visual; o backend continua bloqueando
      .catch(() => {});
    return () => { ativo = false; };
  }, [membroAbertoId]);

  const marcadosJaPagos = form.competencias
    .filter(c => mesesPagos.membroId === membroAbertoId && mesesPagos.meses[c])
    .sort();

  // Soma da mensalidade de cada mês marcado (ex.: 2025 a R$ 33,00 + 2026 a R$ 35,00).
  const valorEsperado = useCallback((competencias) => competencias.reduce(
    (total, c) => total + Number(valoresMensalidade[c] ?? selected?.valor_mensalidade ?? 0),
    0,
  ), [valoresMensalidade, selected]);

  const toggleCompetencia = (competencia) => {
    setForm(prev => {
      const jaSelecionado = prev.competencias.includes(competencia);
      const competencias = jaSelecionado
        ? prev.competencias.filter(c => c !== competencia)
        : [...prev.competencias, competencia].sort();
      // Cálculo automático: se o valor ainda é o sugerido (soma das mensalidades) ou
      // está vazio, acompanha os meses marcados. Valor digitado à mão (ex.: com taxa
      // bancária) não é sobrescrito.
      const atual = parseMoedaBR(prev.valor_pago);
      const eraSugerido = atual <= 0 || Math.abs(atual - valorEsperado(prev.competencias)) < 0.01;
      const novoEsperado = valorEsperado(competencias);
      const valor_pago = novoEsperado > 0 && eraSugerido && competencias.length > 0
        ? formatMoedaBR(novoEsperado)
        : prev.valor_pago;
      return { ...prev, competencias, valor_pago };
    });
  };

  // Alertas exibidos no modal e confirmados ao salvar (valor x meses marcados, datas).
  const alertasPagamento = useMemo(() => {
    if (!modal || !selected) return [];
    const alertas = [];
    const hoje = format(new Date(), 'yyyy-MM-dd');
    const base = Number(selected.valor_mensalidade || 0);
    const qtd = form.competencias.length;
    const valor = parseMoedaBR(form.valor_pago);
    const esperado = valorEsperado(form.competencias);
    if (form.status_pagamento === 'pago' && base > 0 && qtd > 0 && valor > 0) {
      if (valor < esperado - 0.01) {
        alertas.push(`Valor pago (${fmt(valor)}) é menor que a soma das ${qtd} mensalidade(s) marcada(s) (${fmt(esperado)}). Informe o valor TOTAL creditado no extrato.`);
      } else if (valor >= esperado + base - 2) {
        alertas.push(`Valor pago (${fmt(valor)}) cobre mais meses do que os ${qtd} marcado(s). Marque todas as competências quitadas; senão o sistema distribui o excedente nos meses em aberto.`);
      }
    }
    if (form.data_pagamento && form.data_pagamento > hoje) {
      alertas.push(`A data do pagamento (${formatDateBR(form.data_pagamento)}) está no futuro.`);
    }
    if (form.data_credito_banco && form.data_credito_banco > hoje) {
      alertas.push(`A data do crédito no banco (${formatDateBR(form.data_credito_banco)}) está no futuro.`);
    }
    if (form.data_credito_banco && form.data_pagamento && form.data_credito_banco < form.data_pagamento) {
      alertas.push('A data do crédito no banco é anterior à data do pagamento.');
    }
    const dataCaixa = form.data_credito_banco || form.data_pagamento;
    if (form.status_pagamento === 'pago' && dataCaixa) {
      const mesCaixa = dataCaixa.slice(0, 7);
      if (mesCaixa !== mes) {
        alertas.push(`O valor vai entrar no balancete de ${mesExtenso(mesCaixa)}/${mesCaixa.slice(0, 4)} (mês da data ${form.data_credito_banco ? 'do crédito' : 'do pagamento'}), e não no mês do painel (${mesExtenso(mes)}/${mes.slice(0, 4)}). Confira a data.`);
      }
      const distante = qtd > 0 && form.competencias.every(c => Math.abs(diffMeses(c, mesCaixa)) > 6);
      if (distante) {
        alertas.push(`A data ${formatDateBR(dataCaixa)} está a mais de 6 meses de todas as competências marcadas.`);
      }
    }
    return alertas;
  }, [modal, selected, form, mes, valorEsperado]);

  const openReciboModal = () => {
    setModal(false);
    if (selected) {
      const competenciasSelecionadas = form.competencias || [];
      if (competenciasSelecionadas.length > 1) {
        const nomes = competenciasSelecionadas
          .slice()
          .sort()
          .map(m => `${mesExtenso(m)} de ${anoExtenso(m)}`)
          .join(', ');
        setReferenteMeses(`${nomes} (${competenciasSelecionadas.length} mensalidades)`);
      } else if (competenciasSelecionadas.length === 1) {
        setReferenteMeses(`${mesExtenso(competenciasSelecionadas[0])} de ${anoExtenso(competenciasSelecionadas[0])}`);
      } else {
        const v = parseMoedaBR(form.valor_pago || selected.valor_pago || 0);
        const valMensal = Number(selected.valor_mensalidade || 35);
        const qtdMeses = valMensal > 0 ? Math.max(1, Math.round(v / valMensal)) : 1;
        if (qtdMeses >= 12) {
          setReferenteMeses(`janeiro a dezembro de ${anoExtenso(mes)} (12 mensalidades)`);
        } else if (qtdMeses > 1) {
          setReferenteMeses(`janeiro a ${mesExtenso(mes)} de ${anoExtenso(mes)} (${qtdMeses} mensalidades)`);
        } else {
          setReferenteMeses(`${mesExtenso(mes)} de ${anoExtenso(mes)}`);
        }
      }
    }
    setShowRecibo(true);
  };


  const closeReciboModal = () => {
    resetReciboState();
    setModal(true);
  };

  const handleSave = async (e) => {
    e.preventDefault();
    if (!form.competencias || form.competencias.length === 0) {
      toast.error('Selecione ao menos um mês pago.');
      return;
    }
    const valorNormalizado = parseMoedaBR(form.valor_pago);
    // Valor pago só é obrigatório quando o status é "pago"; pendente aceita 0/vazio.
    if (form.status_pagamento === 'pago' && valorNormalizado <= 0) {
      toast.error('Informe o valor pago.');
      return;
    }
    if (alertasPagamento.length > 0
      && !window.confirm(`Atenção, confira antes de salvar:\n\n- ${alertasPagamento.join('\n- ')}\n\nDeseja salvar mesmo assim?`)) {
      return;
    }
    const payload = {
      ...form,
      valor_pago: valorNormalizado,
      // string vazia não é uma data válida para o backend: envia null quando não preenchido
      data_credito_banco: form.data_credito_banco || null,
      membro_id: selected.membro_id,
      mes_referencia: mes,
    };
    setSaving(true);
    try {
      try {
        await api.post('/pagamentos', payload);
      } catch (err) {
        const detalhe = err.response?.data?.detail;
        if (err.response?.status !== 409 || detalhe?.codigo !== 'mes_ja_pago') throw err;
        const lista = detalhe.conflitos
          .map(c => `- ${c.mes_referencia}: ${fmt(c.valor_pago)} em ${c.data ? formatDateBR(c.data) : 'data não informada'}`)
          .join('\n');
        const complemento = window.confirm(
          `Já existe pagamento gravado para:\n\n${lista}\n\n`
          + 'Este valor é OUTRO DEPÓSITO para o mesmo mês (ex.: diferença paga depois)?\n\n'
          + 'OK = gravar como depósito a mais, sem apagar o anterior.\n'
          + 'Cancelar = ver outras opções.'
        );
        if (complemento) {
          await api.post('/pagamentos', { ...payload, complemento: true });
        } else {
          const corrigir = window.confirm(
            'Deseja CORRIGIR o lançamento existente?\n\n'
            + 'O pagamento acima será APAGADO e substituído por este, e o valor antigo sairá do mês em que entrou.\n\n'
            + 'Se o associado pagou outro mês, clique em Cancelar e marque o mês correto.'
          );
          if (!corrigir) {
            toast('Nada foi gravado. Confira os meses marcados.');
            return;
          }
          await api.post('/pagamentos', { ...payload, substituir_pagos: true });
        }
      }
      toast.success('Pagamento atualizado!');
      closePagamentoModal();
      load();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao salvar'));
    } finally {
      setSaving(false);
    }
  };

  const confirmarPendenciaManual = async (conciliacaoId, membroId) => {
    const opId = `${conciliacaoId}:${membroId}`;
    setConfirmandoPendencia(opId);
    try {
      await api.post('/pagamentos/pendencias-conciliacao-manual/confirmar', { conciliacao_id: conciliacaoId, membro_id: membroId });
      toast.success('Conciliação realizada!');
      load();
      loadPendenciasConcil();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro na conciliação'));
    } finally {
      setConfirmandoPendencia('');
    }
  };

  const repararDabbBimestral = async () => {
    if (!mes) {
      toast('Selecione um mês específico para reparar as baixas DABB.');
      return;
    }
    if (!window.confirm(`Deseja reparar as baixas DABB bimestrais do mês ${mes}?`)) return;

    setReparandoDabb(true);
    try {
      const { data } = await api.post('/pagamentos/reparar-dabb-bimestral', null, {
        params: { mes_referencia: mes },
      });
      toast.success(
        `Reparo concluído: ${data.total_corrigidos} correção(ões) com redistribuição bimestral, ${data.total_sem_match} sem vínculo, ${data.total_ambiguos} ambíguo(s).`
      );
      load();
      loadPendenciasConcil();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao reparar baixas DABB'));
    } finally {
      setReparandoDabb(false);
    }
  };

  const handleImportBanco = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;

    const fileName = (file.name || '').toLowerCase();
    if (!fileName.endsWith('.ret') && !fileName.endsWith('.csv') && !fileName.endsWith('.ofx')) {
      toast.error('Selecione um arquivo RET, CSV ou OFX. O REM é a cobrança enviada ao banco, não o que foi recebido.');
      e.target.value = '';
      return;
    }
    if (fileName.endsWith('.ret') && !dataLancamentoRet) {
      toast.error(AVISO_DATA_CREDITO);
      e.target.value = '';
      return;
    }

    const formData = new FormData();
    formData.append('file', file);
    formData.append('banco', 'DABB');
    if (dataLancamentoRet) {
      formData.append('data_lancamento', dataLancamentoRet);
    }

    setImportandoBanco(true);
    try {
      const res = await api.post('/conciliacao/importar/extrato', formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
      });
      aplicarResultadoImportacaoDabb(res, file, fileName.endsWith('.ret') ? 'RET' : 'Extrato');
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao importar arquivo bancário'));
    } finally {
      setImportandoBanco(false);
      e.target.value = '';
    }
  };

  const mesReferenciaImportacao = `${mesExtenso(mes)} de ${anoExtenso(mes)}`;
  const opcoesImportacao = [
    {
      key: 'ret-rem',
      titulo: 'Arquivo bancario DABB',
      formatos: 'RET, CSV ou OFX',
      descricao: 'Use o arquivo de retorno (RET) do débito automático ou o extrato da conta. Débitos recusados pelo banco não são baixados.',
      referencia: 'A baixa sera feita usando os codigos DABB e as datas encontradas no arquivo.',
      observacao: 'Ideal para arquivos de retorno do banco e exportacoes operacionais.',
      actionLabel: importandoBanco ? 'Importando...' : 'Selecionar RET/CSV/OFX',
      accept: '.ret,.csv,.ofx',
      onChange: handleImportBanco,
      buttonClassName: 'btn btn-primary',
    },
    {
      key: 'pdf-bb',
      titulo: 'Extrato PDF Banco do Brasil',
      formatos: 'PDF',
      descricao: 'Use quando o extrato vier em PDF diretamente do Banco do Brasil.',
      referencia: 'Os lancamentos serao interpretados usando as datas identificadas no proprio PDF.',
      observacao: 'Escolha esta opcao somente para PDF do BB; outros PDFs podem nao ser reconhecidos.',
      actionLabel: importandoBanco ? 'Importando...' : 'Selecionar PDF do BB',
      accept: '.pdf',
      onChange: handleImportPdfBB,
      buttonClassName: 'btn btn-secondary',
    },
  ];

  const printRecibo = () => {
    const el = document.getElementById('recibo-print-area');
    if (!el) {
      toast.error('Não foi possível encontrar o recibo para impressão.');
      return;
    }
    const content = el.innerHTML;
    const win = window.open('', '', 'height=700,width=900');
    win.document.write(`<html><head><title>Recibo</title><style>body{font-family:sans-serif;padding:40px;}</style></head><body>${content}</body></html>`);
    win.document.close();
    // Aguarda a impressão terminar antes de permitir fechar o modal
    win.focus();
    win.print();
    win.onafterprint = () => {
      win.close();
    };
  };

  return (
    <div className="pagamentos-container" style={{ padding: '20px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 20, gap: 12, flexWrap: 'wrap' }}>
        <h2>Painel de Pagamentos</h2>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <button className="btn btn-outline btn-sm" onClick={abrirModalDevedores} style={{ backgroundColor: '#fff3f3', color: '#c53030', borderColor: '#feb2b2', fontWeight: 600 }}>
            <Users size={14} /> Consultar Débitos do Associado
          </button>
          <button className="btn btn-outline btn-sm" onClick={() => baixarRelatorio('/relatorios/pagamentos', `recebimento_mensalidades_anual_${mes.split('-')[0]}.xlsx`, { mes_referencia: `${mes.split('-')[0]}-anual` })}>
            <FileSpreadsheet size={14} /> Relatório Anual de Recebimentos (12 Meses)
          </button>
          <button className="btn btn-outline btn-sm" onClick={() => baixarRelatorio('/relatorios/devedores', `devedores_${mes}.xlsx`, { mes_referencia: mes, formato: 'excel' })}>
            <Download size={14} /> Relatório de Devedores (Excel)
          </button>
        </div>

      </div>

      <InlineHelpCard
        title="Atenção nesta tela"
        variant="attention"
        defaultLabel="Operação"
        messagesByRole={HELP_BY_ROLE}
        fallbackMessage="Confirme o mês ativo, o tipo do arquivo e as pendências antes de concluir a rotina."
        links={HELP_LINKS}
      />

      <div className="card payments-guide-card">
        <div className="payments-guide-header">
          <div className="payments-guide-copy">
            <div className="payments-guide-kicker">
              Importação bancária guiada
            </div>
            <div className="payments-guide-title">
              Escolha o tipo certo de arquivo antes de importar
            </div>
            <div className="payments-guide-description">
              No extrato, o mês vem da data de cada lançamento. No débito automático, o arquivo define os meses quitados e a data do crédito define o mês do balancete. O filtro de mes abaixo serve para abrir o painel, as pendencias e o historico no periodo que voce deseja revisar depois da importacao.
            </div>
          </div>
          <div className="payments-guide-panel">
            <div className="payments-guide-panel-label">Mes ativo no painel</div>
            <div className="payments-guide-panel-value">
              {mesReferenciaImportacao}
            </div>
            <div className="payments-guide-panel-note">
              Este periodo so define o que sera exibido no painel apos o processamento.
            </div>
          </div>
        </div>

        <div className="payments-guide-steps">
          {[
            '1. Confira o formato do arquivo antes de importar.',
            '2. Para RET ou PDF do débito automático, informe a data do crédito em conta que está no extrato.',
            '3. Importe o arquivo e aguarde o processamento.',
            '4. Confira se o total debitado é igual ao CREDITO CONVENIO do extrato e veja os débitos recusados.',
          ].map((item) => (
            <div key={item} className="payments-guide-step">
              {item}
            </div>
          ))}
        </div>

        <div className="payments-import-options">
          {opcoesImportacao.map((opcao) => (
            <div key={opcao.key} className="payments-import-option">
              <div className="payments-import-option-header">
                <div>
                  <div className="payments-import-option-title">{opcao.titulo}</div>
                  <div className="payments-import-option-format">{opcao.formatos}</div>
                </div>
                <div className="payments-import-option-tag">
                  Mes {mes}
                </div>
              </div>

              <div className="payments-import-option-description">{opcao.descricao}</div>

              <div className="form-group" style={{ maxWidth: 260 }}>
                <label>Data do crédito em conta{opcao.key === 'ret-rem' ? ' (só para RET)' : ''}</label>
                <input
                  type="date"
                  className="search-input"
                  value={dataLancamentoRet}
                  onChange={e => setDataLancamentoRet(e.target.value)}
                />
                <small style={{ display: 'block', color: '#666', marginTop: 4 }}>
                  Dia da linha "CREDITO CONVENIO" no extrato. O crédito cai poucos dias depois do débito, quase sempre no mês seguinte, e é esse dia que define o mês do balancete.
                </small>
              </div>

              <div className="payments-import-option-meta">
                <div className="payments-import-option-meta-item">
                  <strong>Quando usar:</strong> {opcao.observacao}
                </div>
                <div className="payments-import-option-meta-item">
                  <strong>Referencia esperada:</strong> {opcao.referencia}
                </div>
              </div>

              <label className={`${opcao.buttonClassName} btn-sm`} style={{ width: 'fit-content' }}>
                <Upload size={14} /> {opcao.actionLabel}
                <input
                  type="file"
                  accept={opcao.accept}
                  onChange={opcao.onChange}
                  disabled={importandoBanco}
                  style={{ display: 'none' }}
                />
              </label>
            </div>
          ))}
        </div>
      </div>

      {/* Filtros */}
      <div className="filters-row" style={{ display: 'flex', gap: 15, marginBottom: 20, flexWrap: 'wrap' }}>
        <div className="form-group">
          <label>Mês</label>
          <select className="search-input notranslate" translate="no" value={mes} onChange={e => setMes(e.target.value)}>
            {getMeses().map(m => <option key={m} value={m}>{m}</option>)}
          </select>
        </div>
        <div className="form-group" style={{ flex: 1 }}>
          <label>Busca Rápida</label>
          <input className="search-input" placeholder="Filtrar por nome..." value={search} onChange={e => setSearch(e.target.value)} />
        </div>
        <div style={{ alignSelf: 'flex-end', display: 'flex', gap: 5 }}>
          <button className={`btn btn-sm ${viewMode === 'cards' ? 'btn-primary' : 'btn-outline'}`} onClick={() => setViewMode('cards')}>Cartões</button>
          <button className={`btn btn-sm ${viewMode === 'table' ? 'btn-primary' : 'btn-outline'}`} onClick={() => setViewMode('table')}>Tabela</button>
        </div>
      </div>

      <div className="card payments-inline-note-card">
        <div>
          <div className="payments-inline-note-title">Correção de DABB bimestral</div>
          <div className="payments-inline-note-description">
            Use esta ação quando um débito bimestral do DABB tiver sido lançado inteiro no mês atual. O sistema redistribui o valor líquido entre os 2 meses do bimestre, incluindo casos como `R$ 67,00` (`33,00 + 33,00 + 1,00`), `R$ 71,00` (`35,00 + 35,00 + 1,00`) e reajustes futuros no mesmo formato.
          </div>
        </div>
        <button className="btn btn-outline btn-sm" onClick={repararDabbBimestral} disabled={reparandoDabb}>
          {reparandoDabb ? 'Reparando DABB...' : 'Reparar DABB do mês'}
        </button>
      </div>

      {/* Cards de Resumo */}
      <div className="stats-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 15, marginBottom: 25 }}>
        <div className="stat-card green"><span>Pagos</span><strong>{pagos.length}</strong></div>
        <div className="stat-card red"><span>Pendentes</span><strong>{pendentes.length}</strong></div>
        <div className="stat-card blue"><span>Arrecadado</span><strong>{fmt(totalArrecadado)}</strong></div>
        <div className="stat-card yellow"><span>Adimplência</span><strong>{painel.length ? ((pagos.length / painel.length) * 100).toFixed(0) : 0}%</strong></div>
      </div>

      {/* Seção de Conciliação Pendente */}
      {ultimoDiagnosticoDabb?.totalDebitado > 0 && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div>
            <strong>Total debitado pelo banco: {fmt(ultimoDiagnosticoDabb.totalDebitado)}</strong>
          </div>
          <small style={{ color: '#666' }}>
            Deve ser igual à linha "CREDITO CONVENIO" do extrato. Inclui a taxa bancária e os códigos sem cadastro ativo.
          </small>
          {ultimoDiagnosticoDabb.debitosRecusados.length > 0 && (
            <div style={{ marginTop: 10, color: '#991b1b' }}>
              <strong>Débitos recusados (continuam em aberto): {ultimoDiagnosticoDabb.debitosRecusados.length}</strong>
              <ul style={{ margin: '6px 0 0 18px' }}>
                {ultimoDiagnosticoDabb.debitosRecusados.map((item) => (
                  <li key={item.codigo_dabb}>
                    {item.nome || `Código ${item.codigo_dabb}`}: {fmt(item.valor)}, {item.motivo}
                    {item.baixa_indevida && ' (ATENÇÃO: consta como pago no sistema; corrigir)'}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {ultimoDiagnosticoDabb && (ultimoDiagnosticoDabb.codigosSemMembro.length > 0 || ultimoDiagnosticoDabb.codigosAmbiguos.length > 0) && (
        <div className="card payments-diagnostic-card">
          <div className="card-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
            <span>Diagnóstico DABB do Último Arquivo</span>
            <div style={{ display: 'flex', gap: 8 }}>
              {ultimoDiagnosticoDabb.codigosSemMembro.length > 0 && (
                <button
                  className="btn btn-outline btn-sm"
                  onClick={() => baixarCsvCodigosDabb(`codigos_dabb_sem_cadastro_${mes}.csv`, ultimoDiagnosticoDabb.codigosSemMembro)}
                >
                  <Download size={13} /> CSV sem cadastro
                </button>
              )}
              {ultimoDiagnosticoDabb.codigosAmbiguos.length > 0 && (
                <button
                  className="btn btn-outline btn-sm"
                  onClick={() => baixarCsvCodigosDabb(`codigos_dabb_ambiguos_${mes}.csv`, ultimoDiagnosticoDabb.codigosAmbiguos)}
                >
                  <Download size={13} /> CSV ambíguos
                </button>
              )}
            </div>
          </div>
          <div className="payments-diagnostic-file">
            Arquivo: <strong>{ultimoDiagnosticoDabb.arquivo}</strong>
          </div>
          {ultimoDiagnosticoDabb.codigosSemMembro.length > 0 && (
            <div style={{ marginBottom: 12 }}>
              <div className="payments-diagnostic-section-title">
                Códigos sem cadastro na tabela de membros: {ultimoDiagnosticoDabb.codigosSemMembro.length}
              </div>
              <div className="payments-diagnostic-list">
                {ultimoDiagnosticoDabb.codigosSemMembro.slice(0, 8).map((item) => (
                  <div key={item.codigo_dabb} className="payments-diagnostic-item payments-diagnostic-item-neutral">
                    <strong>{item.codigo_dabb}</strong> · qtd {item.quantidade} · valores {asArray(item.valores).join(', ') || '-'} · meses {asArray(item.meses).join(', ') || '-'}
                  </div>
                ))}
              </div>
            </div>
          )}
          {ultimoDiagnosticoDabb.codigosAmbiguos.length > 0 && (
            <div>
              <div className="payments-diagnostic-section-title">
                Códigos ambíguos: {ultimoDiagnosticoDabb.codigosAmbiguos.length}
              </div>
              <div className="payments-diagnostic-list">
                {ultimoDiagnosticoDabb.codigosAmbiguos.slice(0, 8).map((item) => (
                  <div key={item.codigo_dabb} className="payments-diagnostic-item payments-diagnostic-item-attention">
                    <strong>{item.codigo_dabb}</strong> · qtd {item.quantidade} · valores {asArray(item.valores).join(', ') || '-'} · meses {asArray(item.meses).join(', ') || '-'}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {historicoDabb.length > 0 && (
        <div className="card payments-history-card">
          <div className="card-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
            <span>Histórico DABB</span>
            <button
              className="btn btn-outline btn-sm"
              onClick={() => {
                setHistoricoDabb([]);
                saveHistoricoDabb([]);
                toast.success('Histórico DABB limpo.');
              }}
            >
              Limpar histórico
            </button>
          </div>
          <div className="payments-history-list">
            {historicoDabb.map((item) => (
              <div key={item.id} className="payments-history-item">
                <div className="payments-history-item-header">
                  <div className="payments-history-item-summary">
                    <strong>{item.arquivo}</strong> · mês {item.mes || '-'} · sem cadastro {item.codigosSemMembro.length} · ambíguos {item.codigosAmbiguos.length}
                  </div>
                  <div className="payments-history-item-actions">
                    {item.codigosSemMembro.length > 0 && (
                      <button
                        className="btn btn-outline btn-sm"
                        onClick={() => baixarCsvCodigosDabb(`codigos_dabb_sem_cadastro_${item.mes || 'historico'}.csv`, item.codigosSemMembro)}
                      >
                        <Download size={13} /> Sem cadastro
                      </button>
                    )}
                    {item.codigosAmbiguos.length > 0 && (
                      <button
                        className="btn btn-outline btn-sm"
                        onClick={() => baixarCsvCodigosDabb(`codigos_dabb_ambiguos_${item.mes || 'historico'}.csv`, item.codigosAmbiguos)}
                      >
                        <Download size={13} /> Ambíguos
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {carregandoPendencias && (
        <div className="card payments-loading-note">
          <small className="helper-text">Carregando pendências de conciliação...</small>
        </div>
      )}
      {pendenciasConcil.length > 0 && (
        <div className="card payments-pending-card">
          <div className="payments-pending-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <div className="card-title payments-pending-title">Pendências de Conciliação ({pendenciasConcil.length})</div>
            <button
              className="btn btn-outline btn-sm"
              title="Lista de códigos DABB que o banco está debitando mas não pertencem a associado ativo (para enviar cancelamento ao banco)"
              onClick={() => baixarRelatorio('/relatorios/dabb-debitos-sem-associado.xlsx', 'dabb_debitos_sem_associado.xlsx')}
            >
              <Download size={15} /> Débitos DABB sem associado ativo (.xlsx)
            </button>
          </div>
          {pendenciasConcil.map(p => (
            <div key={p.conciliacao_id} className="payments-pending-item">
              <small className="payments-pending-summary">{formatDateBR(p.data_extrato)} - {fmt(p.valor_extrato)} - {p.descricao_extrato}</small>
              <div className="payments-pending-actions">
                {p.candidatos?.map(c => (
                  <button key={c.membro_id} className="btn btn-success btn-xs" onClick={() => confirmarPendenciaManual(p.conciliacao_id, c.membro_id)} disabled={confirmandoPendencia === `${p.conciliacao_id}:${c.membro_id}`}>
                    Baixar para: {c.nome}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Listagem Principal */}
      {loading ? <div className="spinner" /> : (
        viewMode === 'cards' ? (
          <div className="payment-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 15 }}>
            {painel.map(item => (
              <div key={item.membro_id} className={`payment-card ${item.status === 'pago' ? 'paid' : 'pending'}`} onClick={() => openPagamento(item)}>
                <div className="member-name">{item.nome}</div>
                <div style={{ fontSize: 12 }}>Matrícula: {item.matricula || '-'}{item.cpf_mascarado ? ` · CPF: ${item.cpf_mascarado}` : ''}</div>
                <div style={{ marginTop: 10, display: 'flex', justifyContent: 'space-between' }}>
                  <span>{item.status === 'pago' ? fmt(item.valor_pago) : fmt(item.valor_mensalidade)}</span>
                  <span className={`badge ${item.status === 'pago' ? 'badge-success' : 'badge-danger'}`}>{item.status}</span>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="table-wrap card">
            <table>
              <thead>
                <tr>
                  <th>Nome</th>
                  <th>Matrícula / CPF</th>
                  <th>Mensalidade</th>
                  <th>Pago</th>
                  <th>Status</th>
                  <th>Ação</th>
                </tr>
              </thead>
              <tbody>
                {painel.map(item => (
                  <tr key={item.membro_id}>
                    <td>{item.nome}</td>
                    <td>{item.matricula || '-'}{item.cpf_mascarado ? <><br/><small>{item.cpf_mascarado}</small></> : null}</td>
                    <td>{fmt(item.valor_mensalidade)}</td>
                    <td>{item.valor_pago ? fmt(item.valor_pago) : '-'}</td>
                    <td><span className={`badge ${item.status === 'pago' ? 'badge-success' : 'badge-danger'}`}>{item.status}</span></td>
                    <td><button className="btn btn-xs btn-primary" onClick={() => openPagamento(item)}>Lançar</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      )}

      {/* Modal de Pagamento */}
      {modal && selected && (
        <div className="modal-overlay" key={`pagamento-${selected.membro_id}`}>
          <div className="modal notranslate" translate="no" style={{ maxWidth: 500 }}>
            <div className="modal-header">
              <div className="modal-title">Registrar Pagamento</div>
              <button onClick={closePagamentoModal}>✕</button>
            </div>
            <form onSubmit={handleSave} style={{ padding: 20 }}>
              <div style={{ marginBottom: 15, background: '#f9f9f9', padding: 10 }}>
                <strong>{selected.nome}</strong><br/>
                <small>
                  Matrícula: {selected.matricula || '-'}
                  {selected.cpf_mascarado ? ` · CPF: ${selected.cpf_mascarado}` : ''}
                  {' · '}Mensalidade base: {fmt(selected.valor_mensalidade)}
                </small>
              </div>
              <div className="form-grid" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <div className="form-group">
                  <label>Valor Pago</label>
                  <MoedaInput
                    value={form.valor_pago}
                    onChange={handleValorPagoChange}
                    onBlur={handleValorPagoBlur}
                    placeholder={form.status_pagamento === 'pendente' ? '0,00' : '0,00'}
                  />
                </div>
                <div className="form-group">
                  <label>Data do pagamento</label>
                  <input type="date" value={form.data_pagamento} onChange={e => setF('data_pagamento', e.target.value)} />
                </div>
                <div className="form-group">
                  <label>Data do crédito no banco</label>
                  <input type="date" value={form.data_credito_banco} onChange={e => setF('data_credito_banco', e.target.value)} />
                  <small style={{ display: 'block', color: '#666', marginTop: 4 }}>
                    Opcional. Preencha quando o dinheiro caiu na conta em mês diferente do pagamento
                    (ex.: pago em 28/02, creditado pelo BB em março). O balancete e o fluxo de caixa
                    usam esta data; sem ela, usam a data do pagamento.
                  </small>
                </div>
                <div className="form-group">
                  <label>Forma</label>
                  <select value={form.forma_pagamento} onChange={e => setF('forma_pagamento', e.target.value)}>
                    <option value="dinheiro">Dinheiro</option>
                    <option value="pix">PIX</option>
                    <option value="transferencia">Transferência</option>
                  </select>
                </div>
                <div className="form-group">
                  <label>Status</label>
                  <select value={form.status_pagamento} onChange={e => setF('status_pagamento', e.target.value)}>
                    <option value="pago">Pago</option>
                    <option value="pendente">Pendente</option>
                  </select>
                </div>
              </div>
              <div className="form-group" style={{ marginTop: 10 }}>
                <label>Meses pagos (competências)</label>
                <small style={{ display: 'block', color: '#666', marginBottom: 6 }}>
                  Selecione todos os meses que este valor está quitando (ex.: R$ 71,00 = 2 mensalidades + R$ 1,00 de taxa bancária). O Valor Pago deve ser o TOTAL creditado no extrato; ao marcar os meses, o valor é sugerido automaticamente (meses x mensalidade). O balancete usa a data do crédito no banco (ou, sem ela, a data do pagamento). A lista mostra {MESES_RETROATIVOS} meses atrasados e {MESES_ADIANTADOS} adiantados a partir do mês do painel ({mes}).
                </small>
                <details style={{ border: '1px solid #ddd', borderRadius: 6 }}>
                  <summary style={{ cursor: 'pointer', padding: '8px 10px', fontSize: 13, userSelect: 'none' }}>
                    {form.competencias.length === 0
                      ? 'Selecionar meses...'
                      : `${form.competencias.length} mês(es) selecionado(s): ${form.competencias.slice().sort().join(', ')}`}
                  </summary>
                  <div style={{ maxHeight: 220, overflowY: 'auto', padding: 8, borderTop: '1px solid #ddd' }}>
                    {Object.entries(
                      getMesesSelecionaveis(mes).reduce((anos, m) => {
                        (anos[m.slice(0, 4)] ||= []).push(m);
                        return anos;
                      }, {})
                    ).map(([ano, meses]) => (
                      <div key={ano} style={{ marginBottom: 6 }}>
                        <div style={{ fontSize: 12, fontWeight: 600, color: '#555' }}>{ano}</div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                          {meses.map(m => (
                            <label key={m} style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 13 }}>
                              <input
                                type="checkbox"
                                checked={form.competencias.includes(m)}
                                onChange={() => toggleCompetencia(m)}
                              />
                              {m}
                              {mesesPagos.membroId === selected.membro_id && mesesPagos.meses[m] && (
                                <span
                                  className="badge badge-success"
                                  title={`${fmt(mesesPagos.meses[m].valor)} em ${formatDateBR(mesesPagos.meses[m].data)}`}
                                >
                                  pago
                                </span>
                              )}
                            </label>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                </details>
                {valorEsperado(form.competencias) > 0 && (
                  <small style={{ display: 'block', marginTop: 6 }}>
                    Esperado para {form.competencias.length} mês(es): <b>{fmt(valorEsperado(form.competencias))}</b>
                    {' '}({Object.entries(form.competencias.reduce((grupos, c) => {
                      const v = Number(valoresMensalidade[c] ?? selected.valor_mensalidade ?? 0);
                      grupos[v] = (grupos[v] || 0) + 1;
                      return grupos;
                    }, {})).map(([v, n]) => `${n} x ${fmt(Number(v))}`).join(' + ')})
                    {Math.abs(parseMoedaBR(form.valor_pago) - valorEsperado(form.competencias)) >= 0.01 && (
                      <button
                        type="button"
                        className="btn btn-outline btn-xs"
                        style={{ marginLeft: 8 }}
                        onClick={() => setF('valor_pago', formatMoedaBR(valorEsperado(form.competencias)))}
                      >
                        Usar este valor
                      </button>
                    )}
                  </small>
                )}
              </div>
              {marcadosJaPagos.length > 0 && (
                <div style={{ marginTop: 10, padding: 10, background: '#fdecea', border: '1px solid #e57373', borderRadius: 6, fontSize: 13, color: '#8a1c1c' }}>
                  <strong>Mês já pago:</strong>{' '}
                  {marcadosJaPagos.map(c => `${c} (${fmt(mesesPagos.meses[c].valor)} em ${formatDateBR(mesesPagos.meses[c].data)})`).join(', ')}.
                  {' '}Se o associado pagou outro mês, desmarque e escolha o mês correto. Ao salvar, o sistema pergunta se é um depósito a mais (complemento) ou uma correção.
                </div>
              )}
              {selected?.status === 'pago' && form.competencias.length === 0 && (
                <div style={{ marginTop: 10, padding: 10, background: '#e8f1fb', border: '1px solid #90b4dc', borderRadius: 6, fontSize: 13 }}>
                  A mensalidade de {mes} já está paga ({fmt(selected.valor_pago)}). Este é um NOVO depósito:
                  informe a data e marque os meses que ele quita.
                </div>
              )}
              {alertasPagamento.length > 0 && (
                <div style={{ marginTop: 10, padding: 10, background: '#fff8e1', border: '1px solid #f0c36d', borderRadius: 6, fontSize: 13 }}>
                  <strong>Confira antes de salvar:</strong>
                  <ul style={{ margin: '4px 0 0 18px', padding: 0 }}>
                    {alertasPagamento.map(a => <li key={a}>{a}</li>)}
                  </ul>
                </div>
              )}
              <div className="modal-footer" style={{ marginTop: 20, display: 'flex', gap: 10 }}>
                <button type="submit" className="btn btn-success" disabled={saving}>{saving ? 'Salvando...' : 'Salvar'}</button>
                {form.status_pagamento === 'pago' && (
                  <button type="button" className="btn btn-primary" onClick={openReciboModal}>Imprimir Recibo</button>
                )}
                <button type="button" className="btn btn-outline" onClick={closePagamentoModal}>Cancelar</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal de Recibo */}
      {showRecibo && selected && (
        <div className="modal-overlay" key={`recibo-${selected.membro_id}`}>
          <div className="modal" style={{ maxWidth: 650, padding: 32 }}>
            {/* Campos editáveis para assinatura e meses */}
            <div style={{ marginBottom: 24, display: 'flex', gap: 16 }}>
              <div style={{ flex: 1 }}>
                <label style={{ fontWeight: 600, fontSize: 13 }}>Nome para assinatura</label>
                <input
                  type="text"
                  value={assinaturaNome || ''}
                  onChange={e => setAssinaturaNome(e.target.value)}
                  className="search-input"
                  placeholder="Nome do responsável"
                  style={{ width: '100%' }}
                />
              </div>
              <div style={{ flex: 1 }}>
                <label style={{ fontWeight: 600, fontSize: 13 }}>Cargo</label>
                <input
                  type="text"
                  value={assinaturaCargo || ''}
                  onChange={e => setAssinaturaCargo(e.target.value)}
                  className="search-input"
                  placeholder="Cargo do responsável"
                  style={{ width: '100%' }}
                />
              </div>
            </div>
            <div style={{ marginBottom: 24 }}>
              <label style={{ fontWeight: 600, fontSize: 13 }}>Meses referentes (ex: janeiro, fevereiro, março de 2026)</label>
              <input
                type="text"
                value={referenteMeses}
                onChange={e => setReferenteMeses(e.target.value)}
                className="search-input"
                placeholder="Ex: janeiro, fevereiro, março de 2026"
                style={{ width: '100%' }}
              />
            </div>
            <div id="recibo-print-area" className="payments-receipt-print-area">
              <div className="payments-receipt-header">
                <div className="payments-receipt-title">
                  RECIBO DE PAGAMENTO DE MENSALIDADES
                </div>
                <div className="payments-receipt-org">
                  UNIÃO DOS APOSENTADOS DOS CORREIOS EM BAURU/SP - Rua 7 de Setembro, 8-25 – Centro – 17015-031 – Bauru/SP - Fone: (14) 3202-7391 – whatsapp (14) 99743-5701 – e-mail: secretaria@unacob.com.br
                </div>
              </div>

              <div className="payments-receipt-body">
                <p>
                  Declaramos, para os devidos fins, que recebemos do associado <b>{selected.nome}</b> o valor de <b>R$ {valorPagoFormatado}</b> ({valorPorExtenso(form.valor_pago)}), correspondente à quitação da(s) mensalidade(s) associativa referente{' '}
                  <b>{referenteMeses.trim() ? referenteMeses.trim() : `ao mês de ${referenciaReciboTexto}`}</b>
                  .

                </p>
                <p>
                  O presente registro confirma a regularidade da contribuição e a adimplência do associado perante a UNACOB.
                </p>
              </div>

              <div className="payments-receipt-date">
                Bauru/SP, {dataHoje()}.
              </div>

              <div className="payments-receipt-signature">
                <b>{assinaturaNome || 'Sérgio Golino'}</b><br />
                <span className="payments-receipt-role">{assinaturaCargo || 'Assessor Financeiro'}</span>
              </div>
            </div>
            <div className="modal-footer" style={{ marginTop: 24 }}>
              <button
                type="button"
                className="btn btn-primary modal-btn-save"
                onClick={printRecibo}
              >
                Imprimir Recibo
              </button>
              <button
                type="button"
                className="btn btn-outline modal-btn-cancel"
                onClick={closeReciboModal}
              >
                Fechar
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal Consulta Rápida de Devedores por Nome/Matrícula */}
      {showModalDevedores && (

        <div className="modal-overlay" style={{ zIndex: 1050 }}>
          <div className="modal" style={{ maxWidth: 820, padding: 28, borderRadius: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
              <h3 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: 8, color: '#1e3a5f', fontSize: 18 }}>
                <Users size={22} color="#e53e3e" /> Consulta de Débitos do Associado (Mensalidades em Aberto)
              </h3>
              <button className="btn btn-outline btn-sm" onClick={() => setShowModalDevedores(false)}>✕</button>
            </div>
            
            <p style={{ fontSize: 13, color: '#4a5568', marginBottom: 16, lineHeight: 1.4 }}>
              Digite o nome ou a matrícula do associado abaixo para verificar em tempo real quantos meses estão devendo, quais são as competências em aberto e o valor total devedor.
            </p>

            <div style={{ display: 'flex', gap: 10, marginBottom: 20 }}>
              <input
                type="text"
                className="search-input"
                placeholder="Digite o nome do associado ou matrícula..."
                value={buscaDevedores}
                onChange={e => {
                  setBuscaDevedores(e.target.value);
                  carregarDevedores(e.target.value);
                }}
                style={{ flex: 1, padding: '10px 14px', fontSize: 14 }}
              />
              <button
                className="btn btn-primary"
                onClick={() => carregarDevedores(buscaDevedores)}
                style={{ display: 'flex', alignItems: 'center', gap: 6 }}
              >
                <Search size={16} /> Buscar
              </button>
            </div>

            {loadingDevedores ? (
              <div style={{ padding: 40, textAlign: 'center', color: '#666' }}>Carregando débitos do associado...</div>
            ) : devedoresData.length === 0 ? (
              <div style={{ padding: 36, textAlign: 'center', color: '#718096', background: '#f7fafc', borderRadius: 8, border: '1px dashed #cbd5e0' }}>
                Nenhum associado devedor encontrado para a busca especificada.
              </div>
            ) : (
              <div style={{ maxHeight: 420, overflowY: 'auto', display: 'grid', gap: 14, paddingRight: 4 }}>
                {devedoresData.map(dev => (
                  <div key={dev.membro_id} style={{ border: '1px solid #e2e8f0', borderRadius: 10, padding: 18, background: '#fff', boxShadow: '0 2px 4px rgba(0,0,0,0.02)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10, flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                      <div>
                        <strong style={{ fontSize: 16, color: '#1a202c' }}>{dev.nome_completo}</strong>
                        <span style={{ fontSize: 13, color: '#718096', marginLeft: 10, background: '#edf2f7', padding: '2px 8px', borderRadius: 6 }}>
                          Matrícula: {dev.matricula || 'N/I'}
                        </span>
                      </div>
                      <div style={{ fontSize: 16, fontWeight: 700, color: '#c53030', background: '#fff5f5', padding: '4px 12px', borderRadius: 8, border: '1px solid #feb2b2' }}>
                        Total Devedor: R$ {(dev.total_devedor || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2 })}
                      </div>
                    </div>

                    <div style={{ fontSize: 13, color: '#4a5568', marginBottom: 10, display: 'flex', gap: 16, flexWrap: 'wrap' }}>
                      <span><b>Telefone/Contato:</b> {dev.telefone || 'Não informado'}</span>
                      <span><b>Cálculo:</b> {dev.detalhe_valores}</span>
                      <span>
                        <b>Quantidade de Meses:</b>{' '}
                        <span style={{ background: '#feebc8', color: '#c05621', padding: '2px 10px', borderRadius: 12, fontWeight: 700, fontSize: 12 }}>
                          {dev.quantidade_meses} {dev.quantidade_meses === 1 ? 'mês' : 'meses devedores'}
                        </span>
                      </span>
                    </div>

                    <div style={{ fontSize: 13, background: '#fff5f5', borderLeft: '4px solid #e53e3e', padding: '10px 14px', borderRadius: 6 }}>
                      <strong style={{ color: '#9b2c2c' }}>Meses Devedores:</strong>{' '}
                      <span style={{ color: '#2d3748' }}>{dev.competencias_extenso}</span>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <div className="modal-footer" style={{ marginTop: 24, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <button
                type="button"
                className="btn btn-outline"
                onClick={() => {
                  baixarRelatorio('/relatorios/devedores', `devedores_${mes}.xlsx`, { mes_referencia: mes, formato: 'excel', busca: buscaDevedores });
                }}
                style={{ display: 'flex', alignItems: 'center', gap: 6 }}
              >
                <Download size={15} /> Baixar Relatório em Excel (.xlsx)
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setShowModalDevedores(false)}
              >
                Fechar
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );

}
