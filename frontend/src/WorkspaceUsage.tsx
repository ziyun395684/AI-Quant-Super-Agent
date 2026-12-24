import { useEffect, useRef, useState } from 'react';
import { message, type Session, type User } from './workspaceApi';

const sources = {
  CONTROLLED_HOST: '受控网关',
  TEST_TRANSPORT: '合成回环',
  MOCK: '合成研究 · MOCK',
};

type UsageRow = {
  day: string; source: keyof typeof sources; model: string; role: string; task: string;
  calls: number; unknownCalls: number; unpricedCalls: number;
  inputTokens: number | null; outputTokens: number | null; totalTokens: number | null;
  cacheHitTokens: number | null; cacheMissTokens: number | null;
  priceVersion: string | null; estimatedCny: string | null;
};

function valid(row: UsageRow) {
  const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
  return row && Object.hasOwn(sources, row.source)
    && [row.day, row.model, row.role, row.task].every(v => typeof v === 'string')
    && [row.calls, row.unknownCalls, row.unpricedCalls].every(count)
    && [row.inputTokens, row.outputTokens, row.totalTokens, row.cacheHitTokens,
      row.cacheMissTokens].every(n => n === null || count(n))
    && (row.priceVersion === null || typeof row.priceVersion === 'string')
    && (row.estimatedCny === null || (typeof row.estimatedCny === 'string'
      && /^\d+(?:\.\d{1,8})?$/.test(row.estimatedCny)));
}

const tokens = (n: number | null) => n === null ? '—' : n.toLocaleString('zh-CN');

function UsageCard({row}: {row: UsageRow}) {
  const partial = row.unknownCalls > 0 || row.unpricedCalls > 0;
  const demo = row.source === 'TEST_TRANSPORT' && row.task === 'example';
  return <article className="panel usage-record">
    <div className="section-top">
      <div className="buttons">
        <span className="pill">{demo ? '本地演示' : sources[row.source]}</span>
        <h2>{row.model}</h2><span>{row.role}</span>
      </div>
      <time dateTime={row.day}>{row.day} UTC</time>
    </div>
    <dl>
      <div><dt>调用次数</dt><dd>{tokens(row.calls)} 次</dd></div>
      <div><dt>输入 Token</dt><dd>{tokens(row.inputTokens)}</dd></div>
      <div><dt>输出 Token</dt><dd>{tokens(row.outputTokens)}</dd></div>
      <div><dt>总 Token</dt><dd>{tokens(row.totalTokens)}</dd></div>
      <div><dt>缓存命中</dt><dd>{tokens(row.cacheHitTokens)}</dd></div>
      <div><dt>缓存未命中</dt><dd>{tokens(row.cacheMissTokens)}</dd></div>
      <div><dt>预估费用</dt><dd>{row.estimatedCny === null ? '—' : '¥' + row.estimatedCny}</dd></div>
    </dl>
    <div className="buttons muted">
      <span>任务 {row.task}</span><span>费率版本 {row.priceVersion ?? '—'}</span>
    </div>
    {partial && <p className="buttons">
      {row.unknownCalls > 0 && <span>用量未知 {tokens(row.unknownCalls)} 次</span>}
      {row.unpricedCalls > 0 && <span>未计价 {tokens(row.unpricedCalls)} 次</span>}
      <small>仅汇总已知数据</small>
    </p>}
  </article>;
}

export function ModelUsage({session, inspect, back}: {
  session: Session; inspect?: User; back?: () => void;
}) {
  const path = inspect ? '/admin/accounts/' + encodeURIComponent(inspect.id) + '/usage' : '/usage';
  const [rows, setRows] = useState<UsageRow[]>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState<'loading' | 'example' | null>('loading');
  const active = useRef<AbortController | null>(null);

  async function read(example = false) {
    if (active.current || (example && inspect)) return;
    const controller = new AbortController();
    active.current = controller;
    const {signal} = controller;
    setBusy(example ? 'example' : 'loading');
    setRows(undefined);
    setError('');
    try {
      const result = example
        ? await session.write<{rows: UsageRow[]}>('/usage/example', {}, signal)
        : await session.read<{rows: UsageRow[]}>(path, signal);
      if (signal.aborted) return;
      if (!Array.isArray(result?.rows) || !result.rows.every(valid)) {
        setError('无法核对用量数据，请刷新用量。');
      } else setRows(result.rows);
    } catch (reason) {
      if (!signal.aborted) setError(message(reason) + (example ? ' 请刷新用量确认演示记录。' : ''));
    } finally {
      if (!signal.aborted) {
        active.current = null;
        setBusy(null);
      }
    }
  }

  useEffect(() => {
    void read();
    return () => { active.current?.abort(); active.current = null; };
  }, [session, path]);

  return <section>
    {inspect && <button className="link" onClick={back}>← 返回用户研究</button>}
    <div className="section-top">
      <div>
        <p className="kicker">{inspect ? '平台管理 / 只读' : '个人空间'}</p>
        <h1>{inspect ? inspect.username + ' 的模型用量' : '模型用量'}</h1>
      </div>
      <button onClick={() => void read()} disabled={!!busy}>刷新用量</button>
    </div>
    <p className="muted">按天、来源、模型、角色、任务与费率版本汇总。横线表示暂无数据。预估费用按记录时的费率计算，实际扣费以厂商账单为准。</p>
    {inspect ? <p className="notice">此次查看将记录在访问审计中。</p> :
      <div className="bar usage-example">
        <p>演示仅使用本地样例和示例费率，不外发数据，不产生实际费用。每次演示会增加一次模拟调用。</p>
        <button disabled={!!busy || !rows} onClick={() => void read(true)}>合成用量演示</button>
      </div>}
    {busy && <p role="status">{busy === 'example' ? '正在记录合成样例…' : '正在读取用量…'}</p>}
    {error && <p role="alert">{error}</p>}
    {rows && (rows.length ? rows.map((row,index) => <UsageCard row={row} key={index}/>)
      : <div className="panel empty"><h2>暂无用量记录</h2></div>)}
  </section>;
}
