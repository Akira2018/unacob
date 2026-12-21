import { useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Download, ShieldCheck } from 'lucide-react';
import api from '../api';
import FilterBar from '../components/FilterBar';
import SummaryCard, { SummaryCardText } from '../components/SummaryCard';
import TableEmptyRow from '../components/TableEmptyRow';
import { getApiErrorMessage } from '../utils/apiError';
import { formatDateBR, formatMesAno, formatMoedaBR } from '../utils/formatters';

const ANO_ATUAL = new Date().getFullYear();
const ANOS = [ANO_ATUAL, ANO_ATUAL - 1, ANO_ATUAL - 2];
const MESES = Array.from({ length: 12 }, (_, i) => String(i + 1).padStart(2, '0'));

const CORES = {
  erro: { cartao: 'red', selo: 'badge-danger' },
  conferir: { cartao: 'yellow', selo: 'badge-warning' },
  incompleto: { cartao: 'blue', selo: 'badge-info' },
};

const TELA_DA_AREA = {
  Mensalidades: '/pagamentos',
  Despesas: '/despesas',
  'Outras Receitas': '/outras-rendas',
  Conciliação: '/conciliacao',
  'Aplicações Financeiras': '/aplicacoes-financeiras',
  'Saldo de Caixa': '/financeiro',
  'Cadastro de Associados': '/membros',
};

const CELULA = { verticalAlign: 'top', overflowWrap: 'break-word' };

const semAcento = (texto) => String(texto ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

export default function Auditoria() {
  const [ano, setAno] = useState(String(ANO_ATUAL));
  const [mes, setMes] = useState('');
  const [resultado, setResultado] = useState(null);
  const [executando, setExecutando] = useState(false);
  const [baixando, setBaixando] = useState(false);
  const [gravidade, setGravidade] = useState('');
  const [area, setArea] = useState('');
  const [busca, setBusca] = useState('');

  const periodo = mes ? `${ano}-${mes}` : ano;

  const executar = async () => {
    setExecutando(true);
    try {
      const { data } = await api.get('/relatorios/auditoria', { params: { periodo } });
      setResultado(data);
      setGravidade('');
      setArea('');
      setBusca('');
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao executar a auditoria'));
    } finally {
      setExecutando(false);
    }
  };

  const baixar = async () => {
    setBaixando(true);
    try {
      const { data } = await api.get('/relatorios/auditoria.xlsx', {
        params: { periodo: resultado.periodo }, responseType: 'blob',
      });
      const url = URL.createObjectURL(data);
      const a = document.createElement('a');
      a.href = url;
      a.download = `relatorio_auditoria_${resultado.periodo}.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Erro ao gerar o relatório'));
    } finally {
      setBaixando(false);
    }
  };

  const itens = resultado?.itens || [];
  const termo = semAcento(busca.trim());
  const filtrados = itens.filter((i) => (
    (!gravidade || i.gravidade === gravidade)
    && (!area || i.area === area)
    && (!termo || semAcento(`${i.tipo} ${i.registro} ${i.detalhe}`).includes(termo))
  ));
  const rotuloPeriodo = (p) => (p.includes('-') ? formatMesAno(p) : `ano de ${p}`);

  return (
    <div>
      <div className="topbar">
        <div className="topbar-title-block">
          <h2>Auditoria</h2>
          <span className="topbar-subtitle">Procura erros de digitação e de lançamento</span>
        </div>
      </div>

      <FilterBar style={{ marginBottom: 16 }}>
        <div className="form-group" style={{ margin: 0 }}>
          <label htmlFor="auditoria-ano">Ano</label>
          <select id="auditoria-ano" className="search-input" value={ano} onChange={(e) => setAno(e.target.value)}>
            {ANOS.map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
        </div>
        <div className="form-group" style={{ margin: 0 }}>
          <label htmlFor="auditoria-mes">Mês</label>
          <select id="auditoria-mes" className="search-input" value={mes} onChange={(e) => setMes(e.target.value)}>
            <option value="">Ano inteiro</option>
            {MESES.map((m) => <option key={m} value={m}>{formatMesAno(`${ano}-${m}`)}</option>)}
          </select>
        </div>
        <button className="btn btn-primary" onClick={executar} disabled={executando}>
          <ShieldCheck size={16} /> {executando ? 'Analisando...' : 'Executar auditoria'}
        </button>
        {resultado && (
          <button className="btn btn-success" onClick={baixar} disabled={baixando}>
            <Download size={16} /> {baixando ? 'Gerando...' : 'Baixar relatório (Excel)'}
          </button>
        )}
      </FilterBar>

      {!resultado && (
        <SummaryCard title="Como funciona" titleIcon={<ShieldCheck size={16} />}>
          <SummaryCardText>
            Escolha o período e clique em <strong>Executar auditoria</strong>. O sistema confere mensalidades,
            despesas, outras receitas, conciliação, aplicações, saldos e o cadastro de associados.
          </SummaryCardText>
          <SummaryCardText>
            A auditoria só aponta o que precisa ser conferido: nenhum lançamento é alterado.
          </SummaryCardText>
        </SummaryCard>
      )}

      {resultado && (
        <>
          <div className="stats-grid">
            {Object.entries(resultado.gravidades).map(([chave, rotulo]) => (
              <div key={chave} className={`stat-card ${CORES[chave].cartao}`}>
                <div className="stat-label">{rotulo}</div>
                <div className="stat-value">{itens.filter((i) => i.gravidade === chave).length}</div>
              </div>
            ))}
          </div>

          <FilterBar style={{ marginBottom: 16 }}>
            <div className="form-group" style={{ margin: 0 }}>
              <label htmlFor="auditoria-gravidade">Gravidade</label>
              <select id="auditoria-gravidade" className="search-input" value={gravidade} onChange={(e) => setGravidade(e.target.value)}>
                <option value="">Todas</option>
                {Object.entries(resultado.gravidades).map(([chave, rotulo]) => <option key={chave} value={chave}>{rotulo}</option>)}
              </select>
            </div>
            <div className="form-group" style={{ margin: 0 }}>
              <label htmlFor="auditoria-area">Área</label>
              <select id="auditoria-area" className="search-input" value={area} onChange={(e) => setArea(e.target.value)}>
                <option value="">Todas</option>
                {resultado.areas.map((nome) => (
                  <option key={nome} value={nome}>{nome} ({itens.filter((i) => i.area === nome).length})</option>
                ))}
              </select>
            </div>
            <div className="form-group" style={{ margin: 0, minWidth: 240, flex: 1 }}>
              <label htmlFor="auditoria-busca">Busca</label>
              <input id="auditoria-busca" className="search-input" value={busca} onChange={(e) => setBusca(e.target.value)} placeholder="Nome, ocorrência, texto..." />
            </div>
            <div className="helper-text-strong filter-summary">
              {filtrados.length} de {itens.length} ocorrência(s) - {rotuloPeriodo(resultado.periodo)}
            </div>
          </FilterBar>

          <div className="card">
            <div className="table-wrap">
              <table style={{ minWidth: 640 }}>
                <thead>
                  <tr>
                    <th>Ocorrência</th><th>Registro</th><th>O que foi encontrado e o que fazer</th>
                  </tr>
                </thead>
                <tbody>
                  {filtrados.length === 0 ? (
                    <TableEmptyRow colSpan={3} message={itens.length ? 'Nenhuma ocorrência para o filtro' : 'Nenhum problema encontrado no período'} />
                  ) : filtrados.map((i, n) => (
                    <tr key={`${i.tipo}-${i.registro}-${n}`}>
                      <td style={{ ...CELULA, width: '28%' }}>
                        <span className={`badge ${CORES[i.gravidade].selo}`}>{resultado.gravidades[i.gravidade]}</span>
                        <div><strong>{i.tipo}</strong></div>
                        <Link to={TELA_DA_AREA[i.area]}>{i.area}</Link>
                      </td>
                      <td style={CELULA}>
                        {i.registro}
                        <div className="helper-text">
                          {[i.data && formatDateBR(i.data), i.valor !== null && `R$ ${formatMoedaBR(i.valor)}`].filter(Boolean).join(' - ')}
                        </div>
                      </td>
                      <td style={CELULA}>
                        {i.detalhe}
                        <div className="helper-text">{i.sugestao}</div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
