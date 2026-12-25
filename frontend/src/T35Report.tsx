import { useReading, type Session } from './workspaceApi';

const feedback = {
  FIRST: '首次研究', LOSS: '亏损', LAG: '跑输基准', LEAD: '跑赢基准', FLAT: '持平', NO_FILL: '未成交',
};
type Round = {
  round: 1 | 2; selected: string; received: keyof typeof feedback;
  feedback: Exclude<keyof typeof feedback, 'FIRST'>;
  days: number; fills: number; return_bps: number; benchmark_bps: number;
  drawdown_bps: number; cost_fen: number; weight_bps: number;
  risk: 'PASS' | 'REJECT'; audit: 'PASS'; replay: 'MATCHED'; protocol: string;
};
type Report = {
  mission: string; approval: string; status: 'STOPPED'; rounds: [Round, Round];
  paused: true; resumed: true; qualification: 'NOT_RUN';
  calls: number; tokens: number; estimated_micro_fen: number;
};

// Basis points, fen and micro-fen travel as exact integers, including sub-cent estimates.
function fixed(value: number, places = 2) {
  const digits = Math.abs(value).toString().padStart(places + 1, '0');
  return (value < 0 ? '-' : '') + digits.slice(0, -places) + '.' + digits.slice(-places);
}

function RoundCard({ row }: {row: Round}) {
  const score = row.return_bps === 0 ? '' : row.return_bps > 0 ? 'positive' : 'negative';
  return <article aria-label={'第 ' + row.round + ' 轮'} className="panel t35-round">
    <h3>第 {row.round} 轮 <span>候选 {row.selected}</span></h3>
    <dl>
      <div><dt>模拟收益率</dt><dd className={score}>{fixed(row.return_bps)}%</dd></div>
      <div><dt>基准收益率</dt><dd>{fixed(row.benchmark_bps)}%</dd></div>
      <div><dt>最大回撤</dt><dd>{fixed(row.drawdown_bps)}%</dd></div>
      <div><dt>评估天数</dt><dd>{row.days} 天</dd></div>
      <div><dt>成交笔数</dt><dd>{row.fills} 笔</dd></div>
      <div><dt>交易成本</dt><dd>¥{fixed(row.cost_fen)}</dd></div>
      <div><dt>目标权重</dt><dd>{fixed(row.weight_bps)}%</dd></div>
      <div><dt>接收反馈</dt><dd>{feedback[row.received]}</dd></div>
      <div><dt>本轮反馈</dt><dd>{feedback[row.feedback]}</dd></div>
      <div><dt>风险检查</dt><dd className={row.risk === 'REJECT' ? 'negative' : ''}>{row.risk === 'PASS' ? '通过' : '拒绝'}</dd></div>
      <div><dt>本地账本复核</dt><dd>{row.audit === 'PASS' ? '通过' : '未确认'}</dd></div>
      <div><dt>历史回放</dt><dd>{row.replay === 'MATCHED' ? '一致' : '未确认'}</dd></div>
    </dl>
    {row.risk === 'REJECT' && <p className="negative">仅复盘失败记录，不进入资格评定</p>}
  </article>;
}

export function PersonalReports({session}: {session: Session}) {
  const result = useReading<{items: Report[]}>(session, '/t35-reports');
  if (result.error) return <p role="alert">个人研究报告读取失败。{result.error}可刷新列表重试。</p>;
  if (!result.data) return <p role="status">正在读取个人研究报告…</p>;
  return <>{result.data.items.map(report =>
    <section key={report.approval} className="panel t35-report" aria-label="股票双轮研究报告">
      <div className="t35-heading">
        <h2>股票双轮研究报告</h2>
        <span className="pill">真实历史模拟</span>
        <small>仅本人可见 · 只读</small>
      </div>
      <div className="t35-status">
        {report.paused && report.resumed && '已暂停并恢复 · '}
        {report.status === 'STOPPED' && '已停机'}
        {report.qualification === 'NOT_RUN' && ' · 未授资格（未进行正式资格评定）'}
      </div>
      <div className="t35-rounds">{report.rounds.map(row => <RoundCard key={row.round} row={row}/>)}</div>
      <div className="t35-usage">
        <span>模型调用 <b>{report.calls} 次</b></span>
        <span>用量 <b>{report.tokens} Token</b></span>
        <span>模型费用估算 <b>¥{fixed(report.estimated_micro_fen, 8)}</b></span>
      </div>
      <details>
        <summary>核对记录 · {report.mission}</summary>
        <p>批准摘要 <code>{report.approval}</code></p>
        {report.rounds.map(row => <p key={row.round}>第 {row.round} 轮协议 <code>{row.protocol}</code></p>)}
      </details>
    </section>
  )}</>;
}
