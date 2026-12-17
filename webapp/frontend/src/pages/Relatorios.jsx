import { useEffect, useState } from 'react';
import api from '../api';
import toast from 'react-hot-toast';
import { Download, FileSpreadsheet, Users, CreditCard, Cake, BarChart3, PartyPopper, GitMerge, PiggyBank, BookText, Wallet, ShieldCheck } from 'lucide-react';

import { format, subMonths } from 'date-fns';
import { useAuth } from '../context/useAuth';
import FilterBar from '../components/FilterBar';
import { getApiErrorMessage } from '../utils/apiError';
import InlineHelpCard from '../components/InlineHelpCard';
import SummaryCard, { SummaryCardText } from '../components/SummaryCard';
import { formatDateBR } from '../utils/formatters';

const getMeses = () => {
  const r = [];
  for (let i = 0; i < 13; i += 1) r.push(format(subMonths(new Date(), i), 'yyyy-MM'));
  return r;
};

const getAnos = () => {
  const anoAtual = new Date().getFullYear();
  return [anoAtual - 2, anoAtual - 1, anoAtual, anoAtual + 1];
};

const MESES = ['Janeiro', 'Fevereiro', 'Marco', 'Abril', 'Maio', 'Junho', 'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'];

const HELP_BY_ROLE = {
  administrador: 'Priorize consistência dos dados, período correto e impacto dos relatórios financeiros antes de compartilhar saídas.',
  gerente: 'Use esta tela para validar fechamento, conferir relatórios do período e detectar divergências antes de concluir a operação.',
  assistente: 'Use esta tela para consultas operacionais, relatórios não financeiros e conferência básica antes de escalar dúvidas.',
};

const HELP_LINKS = [
  { to: '/documentacao/manual', label: 'Abrir manual do usuário' },
  { to: '/documentacao/troubleshooting', label: 'Ver ajuda para problemas comuns' },
  { to: '/documentacao', label: 'Ir para a central de documentação' },
];

export default function Relatorios() {
  const { user } = useAuth();
  const role = user?.role;
  const isAssistant = role === 'assistente';

  const [busca, setBusca] = useState('');
  const [mes, setMes] = useState(format(new Date(), 'yyyy-MM'));
  const [mesManuais, setMesManuais] = useState(format(new Date(), 'yyyy-MM'));
  const [anoQuadro, setAnoQuadro] = useState(new Date().getFullYear());
  const [situacaoQuadro, setSituacaoQuadro] = useState('todos');
  const [mesAniv, setMesAniv] = useState(new Date().getMonth() + 1);
  const [statusMembro, setStatusMembro] = useState('');
  const [festas, setFestas] = useState([]);
  const [festaId, setFestaId] = useState('');
  const [loading, setLoading] = useState({});
  const [anoConsolidado, setAnoConsolidado] = useState(new Date().getFullYear());
  const [tipoPrevisao, setTipoPrevisao] = useState('saida');

  useEffect(() => {
    api.get('/festas')
      .then((r) => setFestas(r.data))
      .catch((err) => toast.error(getApiErrorMessage(err, 'Erro ao carregar festas')));
  }, []);

  const download = async (key, url, filename, params = {}) => {
    setLoading((prev) => ({ ...prev, [key]: true }));
    try {
      const r = await api.get(url, { params, responseType: 'blob' });
      const blobUrl = URL.createObjectURL(r.data);
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = filename;
      a.click();
      toast.success('Relatorio gerado!');
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao gerar relatorio'));
    } finally {
      setLoading((prev) => ({ ...prev, [key]: false }));
    }
  };

  const reports = [
    {
      key: 'membros',
      icon: <Users size={24} />,
      title: 'Relatorio de Membros',
      desc: 'Lista completa com todos os dados cadastrais dos membros',
      color: '#1e3a5f',
      isFinance: false,
      action: () => download('membros', '/relatorios/membros', `membros${statusMembro ? `_${statusMembro}` : ''}.xlsx`, statusMembro ? { status: statusMembro } : {}),
      extra: (
        <select className="search-input" value={statusMembro} onChange={(e) => setStatusMembro(e.target.value)} style={{ width: '100%' }}>
          <option value="">Todos os status</option>
          <option value="ativo">Apenas Ativos</option>
          <option value="inativo">Apenas Inativos</option>
        </select>
      ),
    },
    {
      key: 'pagamentos',
      icon: <CreditCard size={24} />,
      title: 'Recebimento de Mensalidades (Mensal ou Anual)',
      desc: 'Situacao de pagamentos dos membros (Selecione um mes especifico ou o Ano Completo com os 12 meses)',
      color: '#38a169',
      isFinance: true,
      action: () => download(
        'pagamentos',
        '/relatorios/pagamentos',
        mes.endsWith('-anual') ? `recebimento_mensalidades_anual_${mes.replace('-anual', '')}.xlsx` : `recebimento_mensalidades_${mes}.xlsx`,
        { mes_referencia: mes }
      ),
      extra: (
        <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
          <optgroup label="Visao Anual (12 Meses no Excel)">
            <option value={`${new Date().getFullYear()}-anual`}>Ano {new Date().getFullYear()} (Todos os 12 Meses)</option>
            <option value={`${new Date().getFullYear() - 1}-anual`}>Ano {new Date().getFullYear() - 1} (Todos os 12 Meses)</option>
          </optgroup>
          <optgroup label="Visao Mensal Especifica">
            {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
          </optgroup>
        </select>
      ),
    },
    {
      key: 'pagamentos_manuais',
      icon: <Wallet size={24} />,
      title: 'Mensalidades Recebidas sem Débito Automático',
      desc: 'Valor total de cada depósito no mês em que entrou no caixa, sem dividir pelos meses quitados. No ano completo, traz um resumo e uma aba por mês',
      color: '#0f766e',
      isFinance: true,
      action: () => download(
        'pagamentos_manuais',
        '/relatorios/pagamentos-manuais',
        `mensalidades_sem_debito_automatico_${mesManuais}.xlsx`,
        { mes_referencia: mesManuais }
      ),
      extra: (
        <select className="search-input" value={mesManuais} onChange={(e) => setMesManuais(e.target.value)} style={{ width: '100%' }}>
          <optgroup label="Ano completo">
            {[0, 1].map((n) => new Date().getFullYear() - n).map((ano) => <option key={ano} value={`${ano}-anual`}>Ano {ano}</option>)}
          </optgroup>
          <optgroup label="Um mês">
            {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
          </optgroup>
        </select>
      ),
    },
    {
      key: 'pagamentos_quadro',
      icon: <FileSpreadsheet size={24} />,
      title: 'Quadro de Mensalidades Pagas no Ano',
      desc: 'Nome, CPF e os 12 meses: X para mês pago (depósito ou débito automático) e vazio para não pago. Inativos aparecem com os meses que pagaram antes de sair',
      color: '#4338ca',
      isFinance: true,
      action: () => download(
        'pagamentos_quadro',
        '/relatorios/pagamentos-quadro',
        `quadro_mensalidades_pagas_${anoQuadro}${situacaoQuadro === 'todos' ? '' : `_${situacaoQuadro}`}.xlsx`,
        { ano: anoQuadro, situacao: situacaoQuadro }
      ),
      extra: (
        <div style={{ display: 'flex', gap: 8 }}>
          <select className="search-input" value={anoQuadro} onChange={(e) => setAnoQuadro(parseInt(e.target.value, 10))} style={{ flex: 1 }}>
            {getAnos().map((ano) => <option key={ano} value={ano}>{ano}</option>)}
          </select>
          <select className="search-input" value={situacaoQuadro} onChange={(e) => setSituacaoQuadro(e.target.value)} style={{ flex: 1 }}>
            <option value="todos">Ativos e inativos</option>
            <option value="ativos">Só ativos</option>
            <option value="inativos">Só inativos</option>
          </select>
        </div>
      ),
    },
    {
      key: 'devedores',
      icon: <Users size={24} />,
      title: 'Relatório de Devedores (Mensalidades em Aberto)',
      desc: 'Lista de associados devedores com meses em aberto e valor total acumulado',
      color: '#e53e3e',
      isFinance: true,
      action: () => download('devedores', '/relatorios/devedores', `devedores_${mes}.xlsx`, { mes_referencia: mes, formato: 'excel' }),
      extra: (
        <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
          {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      ),
    },

    {
      key: 'aniversariantes',
      icon: <Cake size={24} />,
      title: 'Relatorio de Aniversariantes',
      desc: 'Lista de aniversariantes do mes selecionado',
      color: '#c8a84b',
      isFinance: false,
      action: () => download('aniversariantes', '/relatorios/aniversariantes', `aniversariantes_mes_${mesAniv}.xlsx`, { mes: mesAniv }),
      extra: (
        <select className="search-input" value={mesAniv} onChange={(e) => setMesAniv(parseInt(e.target.value, 10))} style={{ width: '100%' }}>
          {MESES.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
        </select>
      ),
    },
    {
      key: 'balancete',
      icon: <BarChart3 size={24} />,
      title: 'Balancete Mensal',
      desc: 'Resumo financeiro completo: saldo anterior, entradas, saidas e saldo final',
      color: '#805ad5',
      isFinance: true,
      action: () => download('balancete', '/relatorios/balancete', `balancete_${mes}.xlsx`, { mes_referencia: mes }),
      extra: (
        <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
          {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      ),
    },
    {
      key: 'balancete_anual',
      icon: <BarChart3 size={24} />,
      title: 'Balancete Anual',
      desc: 'Saldo anterior, entradas, saídas e saldo final mês a mês no ano, com o movimento de aplicações financeiras à parte',
      color: '#6b21a8',
      isFinance: true,
      action: () => download('balancete_anual', '/relatorios/balancete-anual', `balancete_anual_${anoConsolidado}.xlsx`, { ano: anoConsolidado }),
      extra: (
        <select className="search-input" value={anoConsolidado} onChange={(e) => setAnoConsolidado(parseInt(e.target.value, 10))} style={{ width: '100%' }}>
          {getAnos().map((ano) => <option key={ano} value={ano}>{ano}</option>)}
        </select>
      ),
    },
    {
      key: 'caixa',
      icon: <Wallet size={24} />,
      title: 'Relatorio de Caixa',
      desc: 'Despesas pagas em dinheiro no mes selecionado, usadas para controlar o caixa fisico',
      color: '#b45309',
      isFinance: true,
      action: () => download('caixa', '/relatorios/caixa', `relatorio_caixa_${mes}.xlsx`, { mes_referencia: mes }),
      extra: (
        <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
          {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      ),
    },
    {
      key: 'livro_diario',
      icon: <BookText size={24} />,
      title: 'Livro Diario Mensal',
      desc: 'Lancamentos cronologicos com conta, historico, entradas, saidas e saldo acumulado',
      color: '#6b46c1',
      isFinance: true,
      action: () => download('livro_diario', '/relatorios/livro-diario', `livro_diario_${mes}.xlsx`, { mes_referencia: mes }),
      extra: (
        <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
          {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      ),
    },
    {
      key: 'conciliacao',
      icon: <GitMerge size={24} />,
      title: 'Relatorio de Conciliacao',
      desc: 'Detalhamento de lancamentos bancarios com saldo anterior e saldo final',
      color: '#0891b2',
      isFinance: true,
      action: () => download('conciliacao', '/relatorios/conciliacao', `conciliacao_${mes}.xlsx`, { mes_referencia: mes }),
      extra: (
        <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
          {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      ),
    },
    {
      key: 'aplicacoes_financeiras',
      icon: <PiggyBank size={24} />,
      title: 'Relatorio de Aplicacoes Financeiras',
      desc: 'Extrato consolidado por instituicao/produto com totais e saldo atual',
      color: '#2f855a',
      isFinance: true,
      action: () => download('aplicacoes_financeiras', '/relatorios/aplicacoes-financeiras', `aplicacoes_financeiras_${mes}.xlsx`, { mes_referencia: mes }),
      extra: (
        <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
          {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      ),
    },
    {
      key: 'previsao_orcamentaria',
      icon: <BarChart3 size={24} />,
      title: 'Orçado x Realizado',
      desc: 'Relatório mensal da previsão orçamentária com desvio e ação recomendada por conta',
      color: '#975a16',
      isFinance: true,
      action: () => {
        const [anoRef, mesRef] = String(mes).split('-');
        return download(
          'previsao_orcamentaria',
          '/relatorios/previsao-orcamentaria',
          `previsao_orcamentaria_${mes}_${tipoPrevisao}.xlsx`,
          { ano: Number(anoRef), mes: Number(mesRef), tipo: tipoPrevisao }
        );
      },
      extra: (
        <div style={{ display: 'grid', gap: 8 }}>
          <select className="search-input" value={mes} onChange={(e) => setMes(e.target.value)} style={{ width: '100%' }}>
            {getMeses().map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
          <select className="search-input" value={tipoPrevisao} onChange={(e) => setTipoPrevisao(e.target.value)} style={{ width: '100%' }}>
            <option value="saida">Saídas</option>
            <option value="entrada">Entradas</option>
          </select>
        </div>
      ),
    },
    {
      key: 'orcamento_anual',
      icon: <BarChart3 size={24} />,
      title: 'Despesas e Receitas do Ano',
      desc: 'Previsão x realizado mês a mês para cada conta, com totais e saldo da previsão (modelo DESPESAS/RECEITAS)',
      color: '#9c4221',
      isFinance: true,
      action: () => download('orcamento_anual', '/relatorios/orcamento-anual', `orcamento_anual_${anoConsolidado}.xlsx`, { ano: anoConsolidado }),
      extra: (
        <select className="search-input" value={anoConsolidado} onChange={(e) => setAnoConsolidado(parseInt(e.target.value, 10))} style={{ width: '100%' }}>
          {getAnos().map((ano) => <option key={ano} value={ano}>{ano}</option>)}
        </select>
      ),
    },
    {
      key: 'consolidado_financeiro',
      icon: <BarChart3 size={24} />,
      title: 'Consolidado Entradas/Saidas/Aplicacoes',
      desc: 'Relatorio anual mes a mes com totais de entradas, saidas, aplicacoes e saldo liquido',
      color: '#2b6cb0',
      isFinance: true,
      action: () => download('consolidado_financeiro', '/relatorios/consolidado-financeiro', `consolidado_financeiro_${anoConsolidado}.xlsx`, { ano: anoConsolidado }),
      extra: (
        <select className="search-input" value={anoConsolidado} onChange={(e) => setAnoConsolidado(parseInt(e.target.value, 10))} style={{ width: '100%' }}>
          {getAnos().map((ano) => <option key={ano} value={ano}>{ano}</option>)}
        </select>
      ),
    },
    {
      key: 'auditoria_pagamentos',
      icon: <ShieldCheck size={24} />,
      title: 'Auditoria de Pagamentos (Divergências)',
      desc: 'Lista de pagamentos e cadastros com valores divergentes do padrão (R$ 35,00 / R$ 36,00), categorizados por processo de pagamento',
      color: '#800000',
      isFinance: true,
      action: () => download('auditoria_pagamentos', '/relatorios/auditoria-pagamentos', `auditoria_pagamentos_divergentes_${anoConsolidado}.xlsx`, { ano: anoConsolidado }),
      extra: (
        <select className="search-input" value={anoConsolidado} onChange={(e) => setAnoConsolidado(parseInt(e.target.value, 10))} style={{ width: '100%' }}>
          {getAnos().map((ano) => <option key={ano} value={ano}>{ano}</option>)}
        </select>
      ),
    },
  ];


  if (festas.length > 0) {
    reports.push({
      key: 'festa',
      icon: <PartyPopper size={24} />,
      title: 'Lista de Participantes de Festa',
      desc: 'Relacao de participantes e dependentes de uma festa',
      color: '#dd6b20',
      isFinance: false,
      action: () => {
        if (!festaId) {
          toast.error('Selecione uma festa');
          return;
        }
        const festa = festas.find((f) => f.id === festaId);
        download('festa', `/relatorios/festas/${festaId}`, `participantes_${festa?.nome_festa || festaId}.xlsx`);
      },
      extra: (
        <select className="search-input" value={festaId} onChange={(e) => setFestaId(e.target.value)} style={{ width: '100%' }}>
          <option value="">Selecione uma festa...</option>
          {festas.map((f) => <option key={f.id} value={f.id}>{f.nome_festa} - {formatDateBR(f.data_festa)}</option>)}
        </select>
      ),
    });
  }

  const reportsByRole = isAssistant ? reports.filter((r) => !r.isFinance) : reports;
  const termoBusca = busca.trim().toLowerCase();
  const reportsFiltrados = termoBusca
    ? reportsByRole.filter((r) => [r.title, r.desc].some((campo) => String(campo).toLowerCase().includes(termoBusca)))
    : reportsByRole;

  const labelRelatorio = (qtd) => `${qtd} ${qtd === 1 ? 'relatorio' : 'relatorios'}`;

  return (
    <div>
      <div className="topbar">
        <div className="topbar-title-block">
          <h2>Relatorios</h2>
          <span className="topbar-subtitle">Exportacao em Excel (.xlsx)</span>
        </div>
      </div>

      <InlineHelpCard
        title="Próximo passo"
        variant="next-step"
        defaultLabel="Operação"
        messagesByRole={HELP_BY_ROLE}
        fallbackMessage="Confirme período e objetivo do relatório antes de exportar."
        links={HELP_LINKS}
      />

      <FilterBar style={{ marginBottom: 16 }}>
        <div className="form-group" style={{ margin: 0, minWidth: 280, flex: 1 }}>
          <label>Busca</label>
          <input
            className="search-input"
            value={busca}
            onChange={(e) => setBusca(e.target.value)}
            placeholder="Nome ou descricao do relatorio..."
          />
        </div>
        <div className="helper-text-strong filter-summary">
          {termoBusca
            ? `${labelRelatorio(reportsFiltrados.length)} de ${labelRelatorio(reportsByRole.length)}`
            : labelRelatorio(reportsByRole.length)}
        </div>
      </FilterBar>

      <SummaryCard
        title="Remessa DABB"
        titleIcon={<FileSpreadsheet size={16} />}
        variant="attention"
        actions={(
          <a href="#/remessa-dabb" className="btn btn-primary" style={{ background: '#b45309' }}>
            <CreditCard size={15} /> Abrir Remessa DABB
          </a>
        )}
      >
        <SummaryCardText style={{ color: '#7c2d12' }}>
          A geracao e o historico dos arquivos <code>.rem</code> do Banco do Brasil agora ficam em uma pagina propria.
        </SummaryCardText>
      </SummaryCard>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: 20 }}>
        {reportsFiltrados.map((r) => (
          <div key={r.key} className="card" style={{ borderTop: `4px solid ${r.color}` }}>
            <div style={{ display: 'flex', gap: 14, alignItems: 'flex-start', marginBottom: 16 }}>
              <div style={{ width: 48, height: 48, borderRadius: 12, background: `${r.color}15`, display: 'flex', alignItems: 'center', justifyContent: 'center', color: r.color, flexShrink: 0 }}>
                {r.icon}
              </div>
              <div>
                <div className="report-card-title">{r.title}</div>
                <div className="report-card-description">{r.desc}</div>
              </div>
            </div>
            {r.extra && <div style={{ marginBottom: 12 }}>{r.extra}</div>}
            <button
              className="btn btn-primary"
              style={{ width: '100%', justifyContent: 'center', background: r.color }}
              onClick={r.action}
              disabled={loading[r.key]}
            >
              <Download size={15} />
              {loading[r.key] ? 'Gerando...' : 'Baixar Excel'}
            </button>
          </div>
        ))}
      </div>

      {reportsFiltrados.length === 0 && (
        <div className="card" style={{ marginTop: 16, textAlign: 'center', color: '#718096' }}>
          Nenhum relatorio encontrado para a busca informada.
        </div>
      )}
    </div>
  );
}
