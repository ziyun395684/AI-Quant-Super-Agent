import { useEffect, useRef, useState, type FormEvent } from 'react';
import { PersonalReports } from './T35Report';
import {
  displayTime, message, metric, sourceName, useReading, type Detail, type Draft,
  type Metrics, type Session, type Summary,
} from './workspaceApi';

const metrics: [keyof Metrics, string][] = [
  ['returnPct', '收益率（%）'], ['drawdownPct', '最大回撤（%）'], ['sharpe', '夏普比率'],
];
const sections = [
  ['code', '策略代码'], ['factors', '因子公式'], ['parameters', '参数说明'],
  ['backtest', '回测结果'], ['research', '研究过程'], ['memory', '长期记忆'],
] as const;
type Selection = { session: Session; admin: boolean; owner: string; open: (id: string) => void; create: () => void };
type Sort = keyof Metrics | 'updatedAt';

function Score({ value, field }: { value: number | null; field: keyof Metrics }) {
  const color = value && field === 'returnPct' ? (value > 0 ? 'positive' : 'negative') : '';
  return <span className={color}>{metric(value, field !== 'sharpe')}</span>;
}

function Compare({ items, clear }: { items: Summary[]; clear: () => void }) {
  return <section className="compare panel">
    <div className="bar"><h2>策略对比</h2><button onClick={clear}>清空选择</button></div>
    <div className="scroll"><table>
      <thead><tr><th>指标</th>{items.map(item => <th key={item.id}>{item.title} · {item.username}</th>)}</tr></thead>
      <tbody>
        {metrics.map(([key, label]) => <tr key={key}><th>{label}</th>
          {items.map(item => <td key={item.id}><Score value={item[key]} field={key}/></td>)}</tr>)}
        <tr><th>最新版本</th>{items.map(item => <td key={item.id}>V{item.version}</td>)}</tr>
      </tbody>
    </table></div>
  </section>;
}

export function Board({ session, admin, owner, open, create }: Selection) {
  const result = useReading<{items: Summary[]}>(session, admin ? '/admin/strategies' : '/strategies');
  const [sort, setSort] = useState<Sort>(admin ? 'returnPct' : 'updatedAt');
  const [source, setSource] = useState('');
  const [search, setSearch] = useState('');
  const [account, setAccount] = useState(owner);
  const [chosen, setChosen] = useState<string[]>([]);
  const [threshold, setThreshold] = useState({ returnPct: '', drawdownPct: '', sharpe: '' });
  const [error, setError] = useState('');
  const [running, setRunning] = useState(false);
  const [reportVersion, setReportVersion] = useState(0);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function synthetic() {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setError('');
    setRunning(true);
    try {
      const detail = await session.write<Detail>('/synthetic', {}, controller.signal);
      if (!controller.signal.aborted) open(detail.strategy.id);
    } catch (reason) {
      if (!controller.signal.aborted) setError(message(reason) + ' 请先刷新列表确认归档状态。');
    } finally {
      if (!controller.signal.aborted) setRunning(false);
      active.current = null;
    }
  }

  const all = result.data?.items ?? [];
  const query = search.trim().toLowerCase();
  const shown = all.filter(row =>
    (!account || row.username === account) &&
    (row.title.toLowerCase().includes(query) || row.username.includes(query)) &&
    (!source || row.source === source) &&
    metrics.every(([key]) => {
      const value = row[key];
      if (!threshold[key]) return true;
      if (value == null) return false;
      return key === 'drawdownPct' ? value <= Number(threshold[key]) : value >= Number(threshold[key]);
    })
  ).sort((a, b) => {
    const recent = Date.parse(b.updatedAt) - Date.parse(a.updatedAt);
    if (sort === 'updatedAt') return recent;
    const va = a[sort], vb = b[sort];
    if (va == null || vb == null) return Number(va == null) - Number(vb == null) || recent;
    return (sort === 'drawdownPct' ? va - vb : vb - va) || recent;
  });
  const selected = shown.filter(row => chosen.includes(row.id));
  const title = admin ? '策略排行' : '我的策略';
  return <section>
    <div className="section-top">
      <div><p className="kicker">{admin ? 'PLATFORM / STRATEGIES' : 'PERSONAL / STRATEGIES'}</p>
        <h1>{title}</h1></div>
      <div className="buttons">
        <button disabled={running || (!result.data && !result.error)} onClick={() => {
          setChosen([]); setError(''); result.refresh(); setReportVersion(v => v + 1);
        }}>刷新列表</button>
        {!admin && <>
          <button disabled={running} onClick={synthetic}>运行合成研究</button>
          <button disabled={running} className="primary" onClick={create}>新建策略</button>
        </>}
      </div>
    </div>
    <p className="muted">{admin ? '仅查看全平台已保存记录。按来源分别排序，跨账号访问会留痕。'
      : '可保存策略文本或运行固定合成研究。超级管理员有权查看这两类记录。'}
      手动录入的指标未经核验，合成结果不代表真实收益。</p>
    {!admin && <PersonalReports session={session} key={reportVersion}/>}
    {running && <p className="notice" role="status">正在运行本机合成研究。离开页面不会终止已提交任务，请勿重复发起。</p>}
    {(result.error || error) && <p role="alert">{result.error || error}</p>}
    {!result.data && !result.error && <p role="status">正在读取策略…</p>}
    {result.data && <>
      <div className="filters panel" onChange={() => setChosen([])}>
        <label className="wide">搜索策略或用户名<input type="search" placeholder="输入策略名或账号" value={search}
          onChange={e => setSearch(e.target.value)}/></label>
        <label>记录来源<select value={source} onChange={e => setSource(e.target.value)}>
          <option value="">全部来源</option><option value="MANUAL">手动录入</option>
          <option value="SYNTHETIC">合成研究</option>
        </select></label>
        <label>排序方式<select value={sort} onChange={e => setSort(e.target.value as Sort)}>
          <option value="updatedAt">最近更新</option><option value="returnPct">收益率从高到低</option>
          <option value="drawdownPct">回撤从低到高</option><option value="sharpe">夏普比率从高到低</option>
        </select></label>
        {admin && metrics.map(([key], index) => <label key={key}>
          {['最低收益率（%）', '回撤上限（%）', '最低夏普比率'][index]}
          <input type="number" step="any" value={threshold[key]} placeholder="不限"
            onChange={e => setThreshold({ ...threshold, [key]: e.target.value })}/>
        </label>)}
      </div>
      {account && <button className="pill" onClick={() => { setAccount(''); setChosen([]); }}>{account} × 清除账号筛选</button>}
      <div className="bar"><span className="muted">{shown.length} 条匹配记录 / 全部 {all.length} 条</span>
        {admin && <small>可对比 2–3 条同来源策略，缺失指标不参与该项排名。</small>}</div>
      {selected.length > 1 && <Compare items={selected} clear={() => setChosen([])}/>}
      {shown.length === 0 && <div className="empty panel">
        <h2>{all.length ? '没有匹配的记录' : '暂无策略'}</h2>
        <p>{all.length ? '试试其他搜索词或调整筛选条件。' : admin ? '用户保存策略后，最新版本会显示在这里。'
          : '新建第一条策略，或通过合成研究查看归档与版本演化。'}</p>
      </div>}
      {(['MANUAL','SYNTHETIC'] as const).map(kind => {
        const rows = shown.filter(row => row.source === kind);
        if (!rows.length) return null;
        return <section className="panel results" key={kind}>
          <h2>{sourceName(kind)} <small> / {rows.length}</small></h2>
          <div className="scroll"><table>
            <thead><tr>
              {admin && <th>对比</th>}<th>{sort === 'updatedAt' ? '序号' : '排名'}</th>
              <th>策略 / 版本</th>{admin && <th>所属账号</th>}<th>收益率</th><th>最大回撤</th>
              <th>夏普比率</th><th>最近更新</th>
            </tr></thead>
            <tbody>{rows.map((row, index) => {
              const checked = chosen.includes(row.id);
              return <tr key={row.id}>
                {admin && <td><input type="checkbox" aria-label={'对比 ' + row.title} checked={checked}
                  disabled={!checked && (selected.length >= 3 || (selected.length > 0 && selected[0]?.source !== kind))}
                  onChange={() => setChosen(checked ? chosen.filter(id => id !== row.id) : [...chosen, row.id])}/></td>}
                <td>{row[sort] == null ? '—' : String(index + 1).padStart(2,'0')}</td>
                <td><button className="link title" onClick={() => open(row.id)}>{row.title}</button>
                  <small> V{row.version}</small></td>
                {admin && <td>{row.username}</td>}
                {metrics.map(([key]) => <td key={key}><Score value={row[key]} field={key}/></td>)}
                <td>{displayTime(row.updatedAt)}</td>
              </tr>;
            })}</tbody>
          </table></div>
        </section>;
      })}
    </>}
  </section>;
}

export function Editor({ session, cancel, saved, detail }: {
  session: Session; cancel: () => void; saved: (id: string) => void; detail?: Detail;
}) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  const draft = detail?.versions[0];
  useEffect(() => () => active.current?.abort(), []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.current) return;
    const form = new FormData(event.currentTarget);
    const text = (name: keyof Draft) => String(form.get(name) ?? '');
    if (!text('code').trim() || !text('title').trim()) {
      setError('请填写策略名称和代码。'); return;
    }
    const values: Record<string, string | number | null> = { title: text('title').trim() };
    for (const [field] of sections) values[field] = text(field);
    for (const [field] of metrics) {
      const raw = text(field);
      if (raw && (!Number.isFinite(Number(raw)) || Math.abs(Number(raw)) >= 2 ** 53)) {
        setError('请检查指标范围。'); return;
      }
      values[field] = raw === '' ? null : Number(raw);
    }
    if (detail) values.expectedVersion = detail.strategy.version;
    const target = detail ? '/strategies/' + encodeURIComponent(detail.strategy.id) + '/versions' : '/strategies';
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setError('');
    try {
      const result = await session.write<Detail>(target, values, controller.signal);
      if (!controller.signal.aborted) saved(result.strategy.id);
    } catch (reason) {
      if (!controller.signal.aborted) setError(message(reason));
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section>
    <p className="kicker">PERSONAL / MANUAL</p><h1>{detail ? '新增版本' : '新建策略'}</h1>
    <p className="muted">仅保存文本，不执行代码。请勿在内容中填写密钥。超级管理员可查看全部字段。</p>
    <form className="panel editor" onSubmit={save}>
      <fieldset disabled={busy} className="fields">
        <label>策略名称<input name="title" required maxLength={96} defaultValue={draft?.title}/></label>
        {sections.map(([key,label]) => <label key={key}>{label}
          <textarea name={key} rows={key === 'code' ? 7 : 3} spellCheck={false} required={key === 'code'}
            maxLength={key === 'code' ? 32768 : 16384} defaultValue={draft?.[key]}/>
        </label>)}
        <div className="triplet">
          {metrics.map(([key,label]) => <label key={key}>{label}
            <input type="number" name={key} placeholder="可留空" defaultValue={draft?.[key] ?? ''}
              step="any" min={key === 'drawdownPct' ? 0 : undefined}/>
          </label>)}
        </div>
        {error && <p role="alert">{error}</p>}
        <div className="buttons">
          <button type="submit" className="primary">{busy ? '正在保存…' : detail ? '保存版本' : '保存策略'}</button>
          <button type="button" onClick={cancel}>取消</button>
        </div>
      </fieldset>
    </form>
  </section>;
}

export function DetailView({ session, id, back }: { session: Session; id: string; back: () => void }) {
  const result = useReading<Detail>(session, '/strategies/' + encodeURIComponent(id));
  const [index, setIndex] = useState(0);
  const [editing, setEditing] = useState(false);
  const detail = result.data;
  const current = detail?.versions[index];
  const own = detail?.strategy.ownerId === session.user.id;
  const canEdit = own && current?.source === 'MANUAL' && index === 0;
  function reload() { setIndex(0); setEditing(false); result.refresh(); }
  if (detail && editing && canEdit) {
    return <Editor session={session} detail={detail} cancel={reload} saved={reload}/>;
  }

  return <section>
    <div className="bar">
      <button className="link" onClick={back}>← 返回列表</button>
      <button onClick={reload}>重新读取</button>
    </div>
    {result.error && <p role="alert">{result.error}</p>}
    {!detail && !result.error && <p role="status">正在读取版本…</p>}
    {detail && current && <>
      <p className="kicker">{detail.strategy.username} / {sourceName(current.source)} / V{current.version}</p>
      <div className="section-top">
        <h1>{current.title}</h1>
        {canEdit ? <button className="primary" onClick={() => setEditing(true)}>新增版本</button>
          : <span className="pill">{own ? '只读版本' : '跨账号只读 · 访问已记录'}</span>}
      </div>
      <p className="muted">{displayTime(current.updatedAt)} · {current.source === 'MANUAL'
        ? '用户自行录入，未经核验。' : '合成数据与离线模型，仅作机制验证。'}</p>
      <div className="versions" aria-label="策略演化">
        {detail.versions.map((v, i) => <button key={v.version} aria-pressed={index === i}
          onClick={() => setIndex(i)}>版本 {v.version}</button>)}
      </div>
      <div className="triplet">
        {metrics.map(([key,label]) => <div key={key} className="panel score">
          <small>{label}</small><b><Score value={current[key]} field={key}/></b>
        </div>)}
      </div>
      <div className="details">{sections.map(([key,label]) =>
        <article className="panel" key={key}><h2>{label}</h2><pre>{current[key] || '暂无记录'}</pre></article>)}
      </div>
    </>}
  </section>;
}
