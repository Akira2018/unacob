import { useEffect, useMemo, useRef, useState } from 'react';
import { format, subMonths } from 'date-fns';
import toast from 'react-hot-toast';
import { BookText, Copy, CreditCard, Download, FileSpreadsheet, Pencil, RefreshCcw, Trash2 } from 'lucide-react';
import api from '../api';
import { getApiErrorMessage } from '../utils/apiError';
import StatusCounter from '../components/StatusCounter';
import MoedaInput from '../components/MoedaInput';
import { formatDateBR, formatMoedaBR, parseMoedaBR } from '../utils/formatters';

const getMeses = () => {
  const r = [];
  for (let i = 0; i < 13; i += 1) r.push(format(subMonths(new Date(), i), 'yyyy-MM'));
  return r;
};

const currencyFormatter = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
const formatCurrency = (value) => currencyFormatter.format(Number(value || 0));
const formatMesReferencia = (value) => {
  if (!value) return '';
  const [year, month] = String(value).split('-');
  return `${month}/${year}`;
};

export default function RemessaDabb() {
  const [mes, setMes] = useState(format(new Date(), 'yyyy-MM'));
  const [dataDebitoDabb, setDataDebitoDabb] = useState(format(new Date(), 'yyyy-MM-dd'));
  const [incluirAtrasadosDabb, setIncluirAtrasadosDabb] = useState(true);
  const [previaDabb, setPreviaDabb] = useState(null);
  const [edicoesDabb, setEdicoesDabb] = useState({});
  const [salvandoTodosDabb, setSalvandoTodosDabb] = useState(false);
  const [filtroAlteradosDabb, setFiltroAlteradosDabb] = useState(false);
  const [filtroHabilitadosDabb, setFiltroHabilitadosDabb] = useState(false);
  const [filtroAtrasoDabb, setFiltroAtrasoDabb] = useState(false);
  const [configDabb, setConfigDabb] = useState({ valor_mensal_padrao: '35,00', taxa_bancaria_bimestral: '1,00', ultimo_sequencial: '0' });
  const [mensalidadeAtual, setMensalidadeAtual] = useState(null);
  const [vigenciaReajuste, setVigenciaReajuste] = useState('');
  const [reajusteAgendado, setReajusteAgendado] = useState(null);
  const [associadosValorProprio, setAssociadosValorProprio] = useState([]);
  const [historicoDabbConfig, setHistoricoDabbConfig] = useState([]);
  const [origemPreviaDabb, setOrigemPreviaDabb] = useState('aberto');
  const [remessasDabb, setRemessasDabb] = useState([]);
  const [remessaSelecionadaId, setRemessaSelecionadaId] = useState(null);
  const [loading, setLoading] = useState({});
  const previaDabbRef = useRef(null);

  const normalizarDataDabb = (valor) => {
    const txt = String(valor || '').trim();
    if (!txt) return '';
    if (/^\d{4}-\d{2}-\d{2}$/.test(txt)) return txt;
    const br = txt.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    if (br) return `${br[3]}-${br[2]}-${br[1]}`;
    return txt;
  };

  const aplicarPreviaDabbNaTela = (data) => {
    setPreviaDabb(data);
    setOrigemPreviaDabb(data?.origem || 'aberto');
    setRemessaSelecionadaId(data?.remessa_id || null);
    const mapaEdicoes = {};
    (Array.isArray(data?.itens) ? data.itens : []).forEach((item) => {
      mapaEdicoes[item.membro_id] = {
        dabb_habilitado: item.dabb_habilitado !== false,
        dabb_valor_mensalidade: item.usa_valor_personalizado ? String(item.valor_mensalidade_dabb ?? '') : '',
      };
    });
    setEdicoesDabb(mapaEdicoes);
    setTimeout(() => {
      previaDabbRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 100);
  };

  const carregarArquivosRemessa = async (mesReferencia = mes) => {
    try {
      const r = await api.get('/relatorios/dabb-remessa-bimestral/remessas', { params: { mes_referencia: mesReferencia } });
      setRemessasDabb(Array.isArray(r.data) ? r.data : []);
    } catch {
      setRemessasDabb([]);
    }
  };

  const carregarConfiguracoesDabb = () => Promise.all([
    api.get('/configuracoes/dabb')
      .then((r) => {
        const valor = Number(r.data?.valor_mensal_padrao ?? 35);
        setMensalidadeAtual(valor);
        setReajusteAgendado(r.data?.reajuste_agendado || null);
        setAssociadosValorProprio(Array.isArray(r.data?.associados_valor_proprio) ? r.data.associados_valor_proprio : []);
        setVigenciaReajuste('');
        setConfigDabb({
          valor_mensal_padrao: formatMoedaBR(valor),
          taxa_bancaria_bimestral: formatMoedaBR(r.data?.taxa_bancaria_bimestral ?? 1),
          ultimo_sequencial: String(r.data?.ultimo_sequencial ?? '0'),
        });
      })
      .catch(() => {}),
    api.get('/configuracoes/dabb/historico')
      .then((r) => setHistoricoDabbConfig(Array.isArray(r.data) ? r.data : []))
      .catch(() => {}),
  ]);

  useEffect(() => {
    carregarConfiguracoesDabb();
  }, []);

  useEffect(() => {
    carregarArquivosRemessa(mes);
  }, [mes]);

  const download = async (key, url, filename, params = {}, onSuccess = null) => {
    setLoading((prev) => ({ ...prev, [key]: true }));
    try {
      const r = await api.get(url, { params, responseType: 'blob' });
      const blobUrl = URL.createObjectURL(r.data);
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = filename;
      a.click();
      if (typeof onSuccess === 'function') {
        onSuccess(r);
      } else {
        toast.success('Arquivo disponibilizado.');
      }
    } catch (err) {
      let msg = getApiErrorMessage(err, 'Erro ao gerar arquivo');
      if (err?.response?.data instanceof Blob) {
        try {
          const text = await err.response.data.text();
          const json = JSON.parse(text);
          if (json?.detail && typeof json.detail === 'string') {
            msg = json.detail;
          }
        } catch (e) {}
      }
      toast.error(msg);
    } finally {
      setLoading((prev) => ({ ...prev, [key]: false }));
    }

  };

  const carregarPreviaDabb = async () => {
    setLoading((prev) => ({ ...prev, previa_dabb: true }));
    try {
      const r = await api.get('/relatorios/dabb-remessa-bimestral/previa', {
        params: {
          mes_referencia: mes,
          data_debito: normalizarDataDabb(dataDebitoDabb),
          incluir_atrasados: incluirAtrasadosDabb,
        },
      });
      setRemessaSelecionadaId(null);
      aplicarPreviaDabbNaTela(r.data);
      if ((r.data?.quantidade_associados || 0) > 0) {
        toast.success(`Previa atualizada com ${r.data.quantidade_associados} associado(s).`);
      } else {
        toast('Nao ha associados elegiveis em aberto para esta remessa.');
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao carregar previa'));
    } finally {
      setLoading((prev) => ({ ...prev, previa_dabb: false }));
    }
  };

  const carregarRemessaDabbPorId = async (remessaId) => {
    try {
      setLoading((prev) => ({ ...prev, [`remessa_preview_${remessaId}`]: true }));
      const r = await api.get(`/relatorios/dabb-remessa-bimestral/remessas/${remessaId}/previa`);
      aplicarPreviaDabbNaTela(r.data);
      toast.success(`Remessa ${r.data?.arquivo_nome || ''} carregada.`);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao carregar remessa salva'));
    } finally {
      setLoading((prev) => ({ ...prev, [`remessa_preview_${remessaId}`]: false }));
    }
  };

  const baixarRemessaDabbPorId = async (remessa) => {
    await download(
      `remessa_arquivo_${remessa.id}`,
      `/relatorios/dabb-remessa-bimestral/remessas/${remessa.id}/arquivo`,
      remessa.arquivo_nome || `dabb_remessa_${mes}.rem`,
      {},
      () => {
        const data = remessa.created_at ? new Date(remessa.created_at).toLocaleString('pt-BR') : 'data nao informada';
        toast.success(`Arquivo ${remessa.arquivo_nome} disponibilizado. Geracao original: ${data}.`);
      },
    );
  };

  const baixarRemessaCorrigidaSelecionada = async () => {
    if (!remessaSelecionadaId) {
      toast.error('Selecione uma remessa salva primeiro.');
      return;
    }
    const remessa = remessasDabb.find((item) => item.id === remessaSelecionadaId);
    await download(
      `remessa_corrigida_${remessaSelecionadaId}`,
      `/relatorios/dabb-remessa-bimestral/remessas/${remessaSelecionadaId}/arquivo`,
      remessa?.arquivo_nome || `dabb_remessa_${mes}.rem`,
      { recalcular: true },
      () => {
        toast.success('Arquivo corrigido gerado a partir da remessa selecionada.');
      },
    );
  };

  const gerarOuRecuperarRemessa = async () => {
    await salvarConfiguracoesDabb();
    await download(
      'dabb_remessa_bimestral',
      '/relatorios/dabb-remessa-bimestral',
      `dabb_remessa_${mes}.rem`,
      {
        mes_referencia: mes,
        data_debito: normalizarDataDabb(dataDebitoDabb),
        incluir_atrasados: incluirAtrasadosDabb,
        ultimo_sequencial: Number(configDabb.ultimo_sequencial || 0),
      },
      async (r) => {
        const recuperada = String(r.headers?.['x-remessa-recuperada'] || '').toLowerCase() === 'true';
        const geradaEm = r.headers?.['x-remessa-gerada-em'];
        if (recuperada && geradaEm) {
          toast.success(`Arquivo REM ja existia desde ${new Date(geradaEm).toLocaleString('pt-BR')} e foi disponibilizado novamente.`);
        } else if (recuperada) {
          toast.success('Arquivo REM ja existia e foi disponibilizado novamente.');
        } else {
          toast.success('Arquivo REM gerado com sucesso.');
        }
        await carregarArquivosRemessa();
      },
    );
  };

  const exportarPreviaDabbExcel = async () => {
    await download(
      'previa_dabb_excel',
      '/relatorios/dabb-remessa-bimestral/previa.xlsx',
      `previa_dabb_${mes}.xlsx`,
      { mes_referencia: mes, data_debito: normalizarDataDabb(dataDebitoDabb), incluir_atrasados: incluirAtrasadosDabb },
    );
  };

  const salvarPreviaDabbPdf = () => {
    if (!previaDabb) {
      toast.error('Carregue uma previa primeiro.');
      return;
    }

    const linhas = itensPreviaDabb.map((item) => `
      <tr>
        <td>${item.nome || ''}</td>
        <td>${item.matricula || ''}</td>
        <td>${item.codigo_dabb || ''}</td>
        <td>${(item.competencias || []).join(', ')}</td>
        <td>${new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.valor_mensalidade_dabb || 0)}</td>
        <td>${new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.taxa_bancaria || 0)}</td>
        <td>${new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.valor_total || 0)}</td>
      </tr>
    `).join('');

    const popup = window.open('', '_blank', 'width=1200,height=900');
    if (!popup) {
      toast.error('O navegador bloqueou a janela de impressao.');
      return;
    }

    popup.document.write(`
      <html>
        <head>
          <title>Previa Remessa DABB</title>
          <style>
            body { font-family: Arial, sans-serif; padding: 24px; color: #1f2937; }
            h1 { font-size: 20px; margin-bottom: 8px; }
            .meta { margin-bottom: 16px; font-size: 13px; }
            table { width: 100%; border-collapse: collapse; font-size: 12px; }
            th, td { border: 1px solid #d1d5db; padding: 8px; text-align: left; vertical-align: top; }
            th { background: #f3f4f6; }
          </style>
        </head>
        <body>
          <h1>Previa da Remessa DABB</h1>
          <div class="meta">
            <div><strong>Periodo:</strong> ${previaDabb.mes_inicio} a ${previaDabb.mes_fim}</div>
            <div><strong>Data debito:</strong> ${formatDateBR(previaDabb.data_debito)}</div>
            <div><strong>Associados:</strong> ${previaDabb.quantidade_associados}</div>
            <div><strong>Competencias:</strong> ${previaDabb.quantidade_competencias}</div>
            <div><strong>Valor total:</strong> ${new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(previaDabb.valor_total || 0)}</div>
          </div>
          <table>
            <thead>
              <tr>
                <th>Nome</th>
                <th>Matricula</th>
                <th>Codigo DABB</th>
                <th>Competencias</th>
                <th>Valor Mensal</th>
                <th>Taxa</th>
                <th>Total</th>
              </tr>
            </thead>
            <tbody>${linhas}</tbody>
          </table>
        </body>
      </html>
    `);
    popup.document.close();
    popup.focus();
    popup.print();
  };

  const atualizarEdicaoDabb = (membroId, campo, valor) => {
    setEdicoesDabb((prev) => ({
      ...prev,
      [membroId]: {
        ...(prev[membroId] || {}),
        [campo]: valor,
      },
    }));
  };

  const salvarConfiguracaoDabb = async (item) => {
    const draft = edicoesDabb[item.membro_id] || {};
    try {
      await api.put(`/membros/${item.membro_id}`, {
        dabb_habilitado: draft.dabb_habilitado !== false,
        dabb_valor_mensalidade: draft.dabb_valor_mensalidade === '' || draft.dabb_valor_mensalidade == null
          ? null
          : parseMoedaBR(draft.dabb_valor_mensalidade),
      });
      toast.success(`Configuracao DABB salva para ${item.nome}.`);
      if (origemPreviaDabb === 'remessa_salva' && remessaSelecionadaId) {
        await carregarRemessaDabbPorId(remessaSelecionadaId);
      } else {
        await carregarPreviaDabb();
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao salvar configuracao DABB'));
    }
  };

  const salvarTodasConfiguracoesDabb = async () => {
    const itens = Array.isArray(previaDabb?.itens) ? previaDabb.itens : [];
    if (itens.length === 0) {
      toast.error('Nao ha itens na previa para salvar.');
      return;
    }

    setSalvandoTodosDabb(true);
    let sucesso = 0;
    try {
      for (const item of itens) {
        const draft = edicoesDabb[item.membro_id];
        if (!draft) continue;
        await api.put(`/membros/${item.membro_id}`, {
          dabb_habilitado: draft.dabb_habilitado !== false,
          dabb_valor_mensalidade: draft.dabb_valor_mensalidade === '' || draft.dabb_valor_mensalidade == null
            ? null
            : parseMoedaBR(draft.dabb_valor_mensalidade),
        });
        sucesso += 1;
      }
      toast.success(`${sucesso} configuracao(oes) DABB salvas.`);
      if (origemPreviaDabb === 'remessa_salva' && remessaSelecionadaId) {
        await carregarRemessaDabbPorId(remessaSelecionadaId);
      } else {
        await carregarPreviaDabb();
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao salvar configuracoes DABB'));
    } finally {
      setSalvandoTodosDabb(false);
    }
  };

  const novoValorMensalidade = parseMoedaBR(configDabb.valor_mensal_padrao);
  const mudouMensalidade = mensalidadeAtual !== null && Math.abs(novoValorMensalidade - mensalidadeAtual) >= 0.01;

  const salvarConfiguracoesDabb = async () => {
    if (mudouMensalidade) {
      if (!vigenciaReajuste) {
        toast.error('Informe a partir de qual mês vale a nova mensalidade.');
        return;
      }
      const avisoProprio = associadosValorProprio.length > 0
        ? `\n\nATENÇÃO: ${associadosValorProprio.map((a) => `${a.nome} (${formatCurrency(a.valor)})`).join(', ')} tem valor próprio e NÃO muda com este reajuste.`
        : '';
      const avisoAgendado = reajusteAgendado ? '\n\nO reajuste já agendado será substituído por este.' : '';
      if (!window.confirm(
        `Confirma o reajuste?\n\nAté o mês anterior: ${formatCurrency(mensalidadeAtual)}\nA partir de ${formatMesReferencia(vigenciaReajuste)}: ${formatCurrency(novoValorMensalidade)}${avisoAgendado}${avisoProprio}`
      )) return;
    }
    try {
      await api.put('/configuracoes/dabb', {
        valor_mensal_padrao: novoValorMensalidade,
        taxa_bancaria_bimestral: parseMoedaBR(configDabb.taxa_bancaria_bimestral),
        vigencia: mudouMensalidade ? vigenciaReajuste : null,
      });
      await carregarConfiguracoesDabb();
      await carregarArquivosRemessa();
      toast.success(mudouMensalidade
        ? `Nova mensalidade de ${formatCurrency(novoValorMensalidade)} a partir de ${formatMesReferencia(vigenciaReajuste)}.`
        : 'Configuracao DABB salva.');
      if (previaDabb) await carregarPreviaDabb();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao salvar configuracao DABB'));
    }
  };

  const cancelarReajusteAgendado = async () => {
    if (!window.confirm('Cancelar o reajuste agendado? A mensalidade atual continua valendo.')) return;
    try {
      await api.delete('/configuracoes/dabb/reajuste-agendado');
      await carregarConfiguracoesDabb();
      toast.success('Reajuste agendado cancelado.');
      if (previaDabb) await carregarPreviaDabb();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao cancelar o reajuste'));
    }
  };

  const limparHistoricoDabbConfig = async () => {
    if (!window.confirm('Limpar o histórico? Os reajustes de valor são mantidos, porque definem a mensalidade de cada mês.')) return;
    try {
      setLoading((prev) => ({ ...prev, limpar_historico_dabb: true }));
      await api.delete('/configuracoes/dabb/historico');
      await carregarConfiguracoesDabb();
      toast.success('Historico de reajustes DABB limpo.');
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao limpar historico DABB'));
    } finally {
      setLoading((prev) => ({ ...prev, limpar_historico_dabb: false }));
    }
  };

  const copiarTexto = async (texto, rotulo = 'Texto') => {
    try {
      await navigator.clipboard.writeText(texto);
      toast.success(`${rotulo} copiado.`);
    } catch {
      toast.error(`Nao foi possivel copiar ${rotulo.toLowerCase()}.`);
    }
  };

  const renomearRemessaDabb = async (remessa) => {
    const nomeAtual = String(remessa.arquivo_nome || '').replace(/\.rem$/i, '');
    const novoNome = window.prompt('Novo nome do arquivo (a extensao ".rem" e adicionada automaticamente):', nomeAtual);
    if (novoNome == null) return;

    const nomeLimpo = novoNome.trim();
    if (!nomeLimpo) {
      toast.error('Informe um nome valido.');
      return;
    }
    if (nomeLimpo.replace(/\.rem$/i, '') === nomeAtual) return;

    try {
      setLoading((prev) => ({ ...prev, [`remessa_renomear_${remessa.id}`]: true }));
      const r = await api.put(`/relatorios/dabb-remessa-bimestral/remessas/${remessa.id}/nome`, { nome_arquivo: nomeLimpo });
      toast.success(`Arquivo renomeado para ${r.data.arquivo_nome}.`);
      await carregarArquivosRemessa();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao renomear arquivo'));
    } finally {
      setLoading((prev) => ({ ...prev, [`remessa_renomear_${remessa.id}`]: false }));
    }
  };

  const excluirRemessaDabb = async (remessa) => {
    const confirmar = window.confirm(`Deseja excluir a remessa ${remessa.arquivo_nome} da lista de arquivos gerados?`);
    if (!confirmar) return;

    try {
      setLoading((prev) => ({ ...prev, [`remessa_excluir_${remessa.id}`]: true }));
      await api.delete(`/relatorios/dabb-remessa-bimestral/remessas/${remessa.id}`);
      toast.success(`Remessa ${remessa.arquivo_nome} excluida.`);
      if (remessaSelecionadaId === remessa.id) {
        setPreviaDabb(null);
        setRemessaSelecionadaId(null);
        setOrigemPreviaDabb('aberto');
      }
      await carregarArquivosRemessa();
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao excluir remessa'));
    } finally {
      setLoading((prev) => ({ ...prev, [`remessa_excluir_${remessa.id}`]: false }));
    }
  };

  const linhaDabbAlterada = (item) => {
    const draft = edicoesDabb[item.membro_id];
    if (!draft) return false;
    const habilitadoAtual = item.dabb_habilitado !== false;
    const valorAtual = item.usa_valor_personalizado ? String(item.valor_mensalidade_dabb ?? '') : '';
    const valorDraft = draft.dabb_valor_mensalidade ?? '';
    return draft.dabb_habilitado !== habilitadoAtual || String(valorDraft) !== String(valorAtual);
  };

  const itensPreviaDabb = useMemo(
    () => (Array.isArray(previaDabb?.itens) ? previaDabb.itens : []).filter((item) => {
      const draft = edicoesDabb[item.membro_id];
      const habilitado = draft ? draft.dabb_habilitado !== false : item.dabb_habilitado !== false;
      const possuiAtraso = Array.isArray(item.competencias)
        ? item.competencias.some((comp) => comp < (previaDabb?.mes_inicio || ''))
        : false;
      if (filtroAlteradosDabb && !linhaDabbAlterada(item)) return false;
      if (filtroHabilitadosDabb && !habilitado) return false;
      if (filtroAtrasoDabb && !possuiAtraso) return false;
      return true;
    }),
    [previaDabb, edicoesDabb, filtroAlteradosDabb, filtroHabilitadosDabb, filtroAtrasoDabb],
  );

  const remessasOrdenadas = useMemo(
    () => [...remessasDabb].sort((a, b) => (b.quantidade_registros || 0) - (a.quantidade_registros || 0) || String(b.created_at || '').localeCompare(String(a.created_at || ''))),
    [remessasDabb],
  );
  const valorMensalidadePreview = formatCurrency(parseMoedaBR(configDabb.valor_mensal_padrao));
  const valorTaxaPreview = formatCurrency(parseMoedaBR(configDabb.taxa_bancaria_bimestral));

  return (
    <div>
      <div className="topbar">
        <div className="topbar-title-block">
          <h2>Remessa DABB</h2>
          <span className="topbar-subtitle">Arquivos .rem do Banco do Brasil</span>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 24, borderTop: '4px solid #b45309' }}>
        <div className="card-title"><CreditCard size={16} /> Geracao da remessa</div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 320px), 1fr))', gap: 18, alignItems: 'start' }}>
          <div style={{ display: 'grid', gap: 14 }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
              <div className="form-group" style={{ margin: 0 }}>
                <label>Mes de referencia</label>
                <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
                  {getMeses().map((m) => <option key={m} value={m}>{formatMesReferencia(m)}</option>)}
                </select>
              </div>
              <div className="form-group" style={{ margin: 0 }}>
                <label>Data do debito no banco</label>
                <input className="search-input" type="date" value={dataDebitoDabb} onChange={(e) => setDataDebitoDabb(e.target.value)} />
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
              <div style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 14, background: '#f8fafc' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'flex-start', marginBottom: 10 }}>
                  <div>
                    <div style={{ fontSize: 12, color: '#64748b', fontWeight: 700, textTransform: 'uppercase' }}>Mensalidade DABB</div>
                    <div style={{ fontSize: 24, lineHeight: 1.1, fontWeight: 800, color: '#1e3a5f', marginTop: 4 }}>{valorMensalidadePreview}</div>
                  </div>
                  <CreditCard size={20} color="#1e3a5f" />
                </div>
                <div className="form-group" style={{ margin: 0 }}>
                  <label>Valor mensal por associado</label>
                  <MoedaInput
                    className="search-input"
                    showHelpText={false}
                    value={configDabb.valor_mensal_padrao}
                    onChange={(e) => setConfigDabb((prev) => ({ ...prev, valor_mensal_padrao: e.target.value }))}
                    placeholder="35,00"
                  />
                </div>
                <div style={{ fontSize: 12, color: '#64748b', marginTop: 8 }}>
                  Vale para todos os associados, menos os que têm valor próprio.
                </div>
                {mudouMensalidade && (
                  <div className="form-group" style={{ margin: '10px 0 0' }}>
                    <label>Nova mensalidade vale a partir de</label>
                    <input
                      className="search-input"
                      type="month"
                      min="2026-01"
                      value={vigenciaReajuste}
                      onChange={(e) => setVigenciaReajuste(e.target.value)}
                    />
                    <small style={{ display: 'block', color: '#64748b', marginTop: 4 }}>
                      Os meses anteriores continuam em {formatCurrency(mensalidadeAtual)}, mesmo se pagos depois.
                    </small>
                  </div>
                )}
                {reajusteAgendado && (
                  <div style={{ marginTop: 10, padding: 10, borderRadius: 8, background: '#ecfdf5', border: '1px solid #6ee7b7', fontSize: 13, color: '#065f46' }}>
                    <strong>Reajuste agendado:</strong> {formatCurrency(reajusteAgendado.valor)} a partir de {formatMesReferencia(reajusteAgendado.vigencia)}.{' '}
                    <button type="button" className="btn btn-outline btn-sm" style={{ marginTop: 6 }} onClick={cancelarReajusteAgendado}>
                      Cancelar reajuste
                    </button>
                  </div>
                )}
              </div>

              <div style={{ border: '1px solid #fde68a', borderRadius: 8, padding: 14, background: '#fffbeb' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'flex-start', marginBottom: 10 }}>
                  <div>
                    <div style={{ fontSize: 12, color: '#92400e', fontWeight: 700, textTransform: 'uppercase' }}>Taxa bancaria</div>
                    <div style={{ fontSize: 24, lineHeight: 1.1, fontWeight: 800, color: '#b45309', marginTop: 4 }}>{valorTaxaPreview}</div>
                  </div>
                  <FileSpreadsheet size={20} color="#b45309" />
                </div>
                <div className="form-group" style={{ margin: 0 }}>
                  <label>Taxa cobrada no bimestre</label>
                  <MoedaInput
                    className="search-input"
                    showHelpText={false}
                    value={configDabb.taxa_bancaria_bimestral}
                    onChange={(e) => setConfigDabb((prev) => ({ ...prev, taxa_bancaria_bimestral: e.target.value }))}
                    placeholder="1,00"
                  />
                </div>
                <div style={{ fontSize: 12, color: '#92400e', marginTop: 8 }}>
                  Somada ao valor das competencias no arquivo REM.
                </div>
              </div>

              <div style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 14, background: '#f8fafc' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'flex-start', marginBottom: 10 }}>
                  <div>
                    <div style={{ fontSize: 12, color: '#64748b', fontWeight: 700, textTransform: 'uppercase' }}>Sequencial Remessa BB</div>
                    <div style={{ fontSize: 24, lineHeight: 1.1, fontWeight: 800, color: '#1e3a5f', marginTop: 4 }}>
                      {String(Math.max(0, parseInt(configDabb.ultimo_sequencial || '0', 10) || 0) + 1).padStart(6, '0')}
                    </div>
                  </div>
                  <BookText size={20} color="#1e3a5f" />
                </div>
                <div className="form-group" style={{ margin: 0 }}>
                  <label>Ultima remessa enviada ao BB</label>
                  <input
                    className="search-input"
                    type="number"
                    value={configDabb.ultimo_sequencial}
                    onChange={(e) => setConfigDabb((prev) => ({ ...prev, ultimo_sequencial: e.target.value }))}
                    placeholder="Ex.: 4"
                  />
                </div>
                <div style={{ fontSize: 12, color: '#64748b', marginTop: 8 }}>
                  A proxima remessa sera gerada com o sequencial {String(Math.max(0, parseInt(configDabb.ultimo_sequencial || '0', 10) || 0) + 1).padStart(8, '0')}. Clique em "Salvar configuracao" para aplicar.
                </div>
              </div>
            </div>

            <div style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 12, display: 'grid', gap: 10 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: '#4a5568' }}>
                <input type="checkbox" checked={incluirAtrasadosDabb} onChange={(e) => setIncluirAtrasadosDabb(e.target.checked)} />
                Incluir mensalidades em atraso
              </label>
            </div>
          </div>

          <div style={{ display: 'grid', gap: 10, alignContent: 'start' }}>
            <button type="button" className="btn btn-outline" onClick={salvarConfiguracoesDabb}>
              Salvar configuracao
            </button>
            <button type="button" className="btn btn-outline" onClick={carregarPreviaDabb} disabled={loading.previa_dabb}>
              {loading.previa_dabb ? 'Carregando previa...' : 'Ver previa em aberto'}
            </button>
            <button type="button" className="btn btn-outline" onClick={() => carregarArquivosRemessa()} disabled={loading.remessas_refresh}>
              <RefreshCcw size={14} /> Atualizar arquivos gerados
            </button>
            <button type="button" className="btn btn-primary" style={{ background: '#b45309', justifyContent: 'center' }} onClick={gerarOuRecuperarRemessa} disabled={loading.dabb_remessa_bimestral}>
              <Download size={15} />
              {loading.dabb_remessa_bimestral ? 'Processando REM...' : 'Baixar REM'}
            </button>
            <div style={{ fontSize: 13, color: '#64748b', lineHeight: 1.7 }}>
              Se um arquivo do bimestre ja existir, ele continuara disponivel na lista abaixo com nome, data e quantidade de registros.
            </div>
          </div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 24 }}>
        <div className="card-title"><FileSpreadsheet size={16} /> Arquivos REM ja gerados</div>
        {remessasOrdenadas.length === 0 ? (
          <div style={{ color: '#718096', fontSize: 14 }}>
            Nenhum arquivo REM foi encontrado para o bimestre selecionado.
          </div>
        ) : (
          <div style={{ display: 'grid', gap: 10 }}>
            {remessasOrdenadas.map((remessa, index) => (
              <div key={remessa.id} style={{ border: '1px solid #e2e8f0', borderRadius: 10, padding: 14, display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'center', flexWrap: 'wrap', background: index === 0 ? '#fffaf0' : '#fff' }}>
                <div style={{ display: 'grid', gap: 4 }}>
                  <div style={{ fontWeight: 700, color: '#1e3a5f' }}>{remessa.arquivo_nome}</div>
                  <div style={{ fontSize: 13, color: '#475569' }}>
                    Gerado em {remessa.created_at ? new Date(remessa.created_at).toLocaleString('pt-BR') : '-'} · Debito {formatDateBR(remessa.data_debito)} · Registros {remessa.quantidade_registros} · Total {new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(remessa.valor_total || 0)}
                  </div>
                  {index === 0 && (
                    <div style={{ fontSize: 12, color: '#9a3412', fontWeight: 600 }}>
                      Arquivo com maior quantidade de registros deste bimestre.
                    </div>
                  )}
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => copiarTexto(remessa.arquivo_nome, 'Nome do arquivo')}>
                    <Copy size={13} /> Copiar nome
                  </button>
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => renomearRemessaDabb(remessa)} disabled={loading[`remessa_renomear_${remessa.id}`]}>
                    <Pencil size={13} /> {loading[`remessa_renomear_${remessa.id}`] ? 'Renomeando...' : 'Renomear'}
                  </button>
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => carregarRemessaDabbPorId(remessa.id)} disabled={loading[`remessa_preview_${remessa.id}`]}>
                    {loading[`remessa_preview_${remessa.id}`] ? 'Abrindo...' : 'Ver remessa'}
                  </button>
                  <button type="button" className="btn btn-primary btn-sm" style={{ background: '#1e3a5f' }} onClick={() => baixarRemessaDabbPorId(remessa)} disabled={loading[`remessa_arquivo_${remessa.id}`]}>
                    {loading[`remessa_arquivo_${remessa.id}`] ? 'Baixando...' : 'Baixar arquivo'}
                  </button>
                  <button type="button" className="btn btn-outline btn-sm" style={{ color: '#b91c1c', borderColor: '#fecaca' }} onClick={() => excluirRemessaDabb(remessa)} disabled={loading[`remessa_excluir_${remessa.id}`]}>
                    <Trash2 size={13} /> {loading[`remessa_excluir_${remessa.id}`] ? 'Excluindo...' : 'Excluir'}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {historicoDabbConfig.length > 0 && (
        <div className="card" style={{ marginBottom: 24 }}>
          <div className="card-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <BookText size={16} /> Historico de reajustes DABB
            </span>
            <button type="button" className="btn btn-outline btn-sm" onClick={limparHistoricoDabbConfig} disabled={loading.limpar_historico_dabb}>
              {loading.limpar_historico_dabb ? 'Limpando...' : 'Limpar historico'}
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Data</th>
                  <th>Evento</th>
                  <th>Mensalidade</th>
                  <th>Taxa</th>
                  <th>Vale a partir de</th>
                </tr>
              </thead>
              <tbody>
                {historicoDabbConfig.map((item) => (
                  <tr key={item.id}>
                    <td>{item.created_at ? new Date(item.created_at).toLocaleString('pt-BR') : '-'}</td>
                    <td>{{ reajuste_dabb: 'Reajuste', reajuste_cancelado: 'Reajuste cancelado' }[item.tipo_evento] || 'Configuracao'}</td>
                    <td>
                      {item.valor_mensal_anterior != null || item.valor_mensal_novo != null
                        ? `${new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.valor_mensal_anterior || 0)} -> ${new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.valor_mensal_novo || 0)}`
                        : '-'}
                    </td>
                    <td>
                      {item.taxa_anterior != null || item.taxa_nova != null
                        ? `${new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.taxa_anterior || 0)} -> ${new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.taxa_nova || 0)}`
                        : '-'}
                    </td>
                    <td>{item.valor_mensal_anterior !== item.valor_mensal_novo ? formatMesReferencia(item.vigencia) : '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {previaDabb && (
        <div className="card" ref={previaDabbRef}>
          <div className="card-title"><CreditCard size={16} /> Previa da remessa DABB</div>
          {origemPreviaDabb === 'remessa_salva' ? (
            <div style={{ marginBottom: 12, padding: 12, borderRadius: 10, background: '#eff6ff', border: '1px solid #bfdbfe', color: '#1d4ed8' }}>
              Exibindo a remessa salva selecionada.
              {previaDabb.arquivo_nome ? ` Arquivo: ${previaDabb.arquivo_nome}.` : ''}
              {previaDabb.created_at ? ` Gerada em ${new Date(previaDabb.created_at).toLocaleString('pt-BR')}.` : ''}
            </div>
          ) : (
            <div style={{ marginBottom: 12, padding: 12, borderRadius: 10, background: '#f8fafc', border: '1px solid #e2e8f0', color: '#475569' }}>
              Exibindo os associados com competencias em aberto neste momento.
            </div>
          )}

          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginBottom: 12, flexWrap: 'wrap' }}>
            <button type="button" className="btn btn-outline btn-sm" onClick={exportarPreviaDabbExcel} disabled={loading.previa_dabb_excel}>
              {loading.previa_dabb_excel ? 'Exportando Excel...' : 'Exportar Excel'}
            </button>
            <button type="button" className="btn btn-outline btn-sm" onClick={salvarPreviaDabbPdf}>
              Salvar em PDF
            </button>
            {origemPreviaDabb === 'remessa_salva' && (
              <button type="button" className="btn btn-outline btn-sm" onClick={baixarRemessaCorrigidaSelecionada} disabled={loading[`remessa_corrigida_${remessaSelecionadaId}`]}>
                {loading[`remessa_corrigida_${remessaSelecionadaId}`] ? 'Gerando corrigido...' : 'Baixar REM corrigido'}
              </button>
            )}
            <button type="button" className="btn btn-primary btn-sm" onClick={salvarTodasConfiguracoesDabb} disabled={salvandoTodosDabb}>
              {salvandoTodosDabb ? 'Salvando tudo...' : 'Salvar todos'}
            </button>
          </div>

          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: '#4a5568' }}>
              <input type="checkbox" checked={filtroAlteradosDabb} onChange={(e) => setFiltroAlteradosDabb(e.target.checked)} />
              So alterados
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: '#4a5568' }}>
              <input type="checkbox" checked={filtroHabilitadosDabb} onChange={(e) => setFiltroHabilitadosDabb(e.target.checked)} />
              So habilitados
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: '#4a5568' }}>
              <input type="checkbox" checked={filtroAtrasoDabb} onChange={(e) => setFiltroAtrasoDabb(e.target.checked)} />
              So com atraso
            </label>
            <StatusCounter count={itensPreviaDabb.length} singular="linha visivel" plural="linhas visiveis" />
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12, marginBottom: 16 }}>
            <div><strong>Periodo:</strong> {previaDabb.mes_inicio} a {previaDabb.mes_fim}</div>
            <div><strong>Debito:</strong> {formatDateBR(previaDabb.data_debito)}</div>
            <div><strong>Associados:</strong> {previaDabb.quantidade_associados}</div>
            <div><strong>Competencias:</strong> {previaDabb.quantidade_competencias}</div>
            <div><strong>Total:</strong> {new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(previaDabb.valor_total || 0)}</div>
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Nome</th>
                  <th>Matricula</th>
                  <th>Codigo DABB</th>
                  <th>Competencias</th>
                  <th>Valor mensal</th>
                  <th>Taxa</th>
                  <th>Total</th>
                </tr>
              </thead>
              <tbody>
                {itensPreviaDabb.map((item) => (
                  <tr key={item.membro_id} style={linhaDabbAlterada(item) ? { background: '#fffaf0' } : undefined}>
                    <td>
                      <strong>{item.nome}</strong>
                      <div style={{ fontSize: 12, color: '#718096' }}>
                        Matricula: {item.matricula || '-'} · {item.usa_valor_personalizado ? 'Valor DABB personalizado' : 'Valor padrao da mensalidade'}
                      </div>
                    </td>
                    <td>{item.matricula || '-'}</td>
                    <td>{item.codigo_dabb}</td>
                    <td>{(item.competencias || []).join(', ')}</td>
                    <td>
                      <div style={{ display: 'grid', gap: 6 }}>
                        <select
                          className="search-input"
                          value={(edicoesDabb[item.membro_id]?.dabb_habilitado ?? item.dabb_habilitado) ? 'true' : 'false'}
                          onChange={(e) => atualizarEdicaoDabb(item.membro_id, 'dabb_habilitado', e.target.value === 'true')}
                        >
                          <option value="true">Habilitado</option>
                          <option value="false">Desabilitado</option>
                        </select>
                        <MoedaInput
                          className="search-input"
                          showHelpText={false}
                          style={{ minWidth: 120 }}
                          value={edicoesDabb[item.membro_id]?.dabb_valor_mensalidade ?? ''}
                          onChange={(e) => atualizarEdicaoDabb(item.membro_id, 'dabb_valor_mensalidade', e.target.value)}
                          placeholder="Usar valor padrao"
                        />
                        <div style={{ fontSize: 12, color: '#718096' }}>
                          Atual: {new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.valor_mensalidade_dabb || 0)}
                        </div>
                        <button type="button" className="btn btn-outline btn-sm" onClick={() => salvarConfiguracaoDabb(item)}>
                          Salvar
                        </button>
                      </div>
                    </td>
                    <td>{new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.taxa_bancaria || 0)}</td>
                    <td>{new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(item.valor_total || 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
