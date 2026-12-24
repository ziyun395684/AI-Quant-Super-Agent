import { parseModelConfigSnapshot } from './contract';
import { displayTime, useReading, type Account, type RecordEntry, type Session, type User } from './workspaceApi';

type Reading = { error?: string; data?: unknown; refresh: () => void };

function Heading({title, caption, state}: { title: string; caption: string; state: Reading }) {
  return <>
    <div className="section-top">
      <div><p className="kicker">平台管理 / 只读</p><h1>{title}</h1></div>
      <button onClick={state.refresh} disabled={!state.error && !state.data}>重新读取</button>
    </div>
    <p className="muted">{caption}</p>
    {state.error && <p role="alert">{state.error}</p>}
    {!state.data && !state.error && <p role="status">正在读取…</p>}
  </>;
}

export function Accounts({ session, show, strategies }: {
  session: Session; show: (user: User, view: 'models' | 'usage') => void; strategies: (name: string) => void;
}) {
  const result = useReading<{items: Account[]}>(session, '/admin/accounts');
  const rows = result.data?.items;
  return <section>
    <Heading state={result} title="用户研究"
      caption="表中仅统计已归档的合成研究，横线表示未计量。点击策略数查看策略，选择「查看用量」核对各来源的 Token 和预估费用。"/>
    {rows && <div className="scroll panel">
      <table>
        <thead><tr>
          <th>账号</th><th>策略数</th><th>累计版本</th><th>最近研究更新</th>
          <th>请求数</th><th>Token</th><th>费用（分）</th><th>模型与用量</th>
        </tr></thead>
        <tbody>{rows.map(row => <tr key={row.id}>
          <td>{row.username}{row.admin && <small> · 管理员</small>}</td>
          <td><button className="link" onClick={() => strategies(row.username)}
            aria-label={'查看策略 ' + row.username}>{row.strategies}</button></td>
          <td>{row.versions}</td><td>{displayTime(row.lastUpdate)}</td>
          <td>{row.requests ?? '—'}</td><td>{row.tokens ?? '—'}</td><td>{row.costMinor ?? '—'}</td>
          <td><div className="buttons">
            <button onClick={() => show(row,'models')} aria-label={'查看模型 ' + row.username}>查看模型</button>
            <button onClick={() => show(row,'usage')} aria-label={'查看用量 ' + row.username}>查看用量</button>
          </div></td>
        </tr>)}</tbody>
      </table>
    </div>}
  </section>;
}

function Models({ data }: {data: unknown}) {
  try {
    const {agents} = parseModelConfigSnapshot(data);
    return <div className="details">
      {agents.map(agent => <article className="panel" key={agent.agentId}>
        <h2>{agent.agentId} · {agent.agentName}</h2>
        <small>{agent.configured ? '修订 ' + agent.revision : '尚未配置 · 下列内容为默认值'}</small>
        <dl>
          <dt>提供方</dt><dd>{agent.providerLabel}</dd>
          <dt>模型</dt><dd>{agent.model || '—'}</dd>
          <dt>地址</dt><dd>{agent.baseUrl || '—'}</dd>
          <dt>状态</dt><dd>{agent.enabled ? '已启用' : '未启用'} · {agent.apiKeyConfigured ? '已配置密钥' : '未配置密钥'}</dd>
          <dt>温度</dt><dd>{agent.temperature}</dd>
          <dt>最大输出</dt><dd>{agent.maxTokens} Token</dd>
          <dt>超时</dt><dd>{agent.timeoutSeconds} 秒</dd>
        </dl>
      </article>)}
    </div>;
  } catch {
    return <p role="alert">无法验证模型配置内容。</p>;
  }
}

export function ModelOverview({session, account, back}: {session: Session; account: User; back: () => void}) {
  const result = useReading<unknown>(session, '/admin/accounts/' + encodeURIComponent(account.id) + '/models');
  return <section>
    <button className="link" onClick={back}>← 返回用户研究</button>
    <Heading state={result} title={account.username + ' 的模型配置'}
      caption="本页只读，不显示任何密钥字符。此次查看已记录在访问审计中。"/>
    {result.data != null && <Models data={result.data}/>}
  </section>;
}

export function AuditTrail({ session }: {session: Session}) {
  const result = useReading<{items: RecordEntry[]}>(session, '/admin/audit');
  const rows = result.data?.items;
  return <section>
    <Heading state={result} title="访问审计" caption="显示最近 200 条工作台访问记录，最新操作排在最前。"/>
    {rows && (rows.length ? <div className="panel scroll"><table>
      <thead><tr><th>时间</th><th>操作者</th><th>动作</th><th>对象</th></tr></thead>
      <tbody>{rows.map((row,index) => <tr key={index}>
        <td>{displayTime(row.at)}</td><td>{row.actor}</td><td>{row.action}</td><td>{row.target}</td>
      </tr>)}</tbody>
    </table></div> : <p>暂无访问记录。</p>)}
  </section>;
}
