import { useEffect, useState } from 'react';
import { missionsPath, stockReferencePath, workspaceBuild, type Mission, type MissionAction } from './contract';
import { useConsole } from './consoleTransport';
import { useMission } from './useMission';
import './missions.css';

const connection = {loading:'正在读取', ready:'已同步', sync:'重新同步中', offline:'连接中断',
  denied:'无权查看研究任务', empty:'没有已登记的任务', unavailable:'任务服务不可用'};
const modes = {GUIDED:'人工指导',APPROVAL:'逐轮审批',AUTONOMOUS:'自主研究'};
const labels: Record<MissionAction,string> = {
  START:'启动研究',PAUSE:'暂停任务',RESUME:'恢复任务',STOP:workspaceBuild?'停止本租户研究':'全局停止',APPROVE:'批准本轮',REJECT:'拒绝提案',
};
const phrases: Record<string,string> = {
  WAITING:'等待中', RUNNING:'运行中', STOPPING:'停止已受理', STOPPED:'已停止', FAILED:'失败',
  PAUSED:'已暂停', COMPLETED:'已完成', WAIT_NEW_DATA:'等待新窗口', WINDOW_QUEUED:'窗口已排队',
  OPERATOR_PAUSE:'操作员已暂停', PAUSE_AFTER_ROUND:'本轮结束后暂停', GLOBAL_STOP:'全局停止生效',
  MANUAL_RESUME:'已恢复，等待调度', WAIT_APPROVAL:'等待本轮审批', OPERATOR_REJECTED:'提案已拒绝',
  SOURCE_UNAVAILABLE:'行情缺失', SOURCE_CHANGED:'行情来源已变更', PROPOSAL_EXPIRED:'提案已过期',
  APPROVAL_EXPIRED:'批准已过期', RESTART_REVIEW:'重启后待核对', MODE_CHANGED:'控制模式已变更',
  RECONCILE_BEFORE_RETRY:'已派发，等待结算', DISPATCH:'已领取', ROUND_LIMIT:'轮次已用尽',
  BACKTESTED:'回测已完成', NEW_TOPIC:'新选题', CHANGE_METHOD:'调整方法', NO_OP:'未开展试验',
  STALE_VERSION:'版本已过期，请核对最新状态', PERMISSION_DENIED:'权限不足', APPROVAL_MISMATCH:'审批依据不匹配',
  ACTION_NOT_AVAILABLE:'当前阶段不可执行该操作', DIRECTION_REQUIRED:'请选择已登记的研究方向',
};
const translate = (s?:string|null) => s ? phrases[s] ?? s : '暂无';
const time = (t:number) => new Date(t*1000).toLocaleString('zh-CN',{hour12:false});

function nextStep(m:Mission) {
  if (m.control.status === 'STOPPING') return '等待停止回执 · ' + m.control.pending.join('、');
  if (m.control.status === 'STOPPED') return '停止已确认';
  if (m.data !== 'READY') return translate(m.data);
  // A queued grant is historical. Only infer queue status for an unrestricted wait.
  if (m.state === 'WAITING' && m.queued &&
      (!m.reason || m.reason === 'WAIT_NEW_DATA' || m.reason === 'MANUAL_RESUME')) {
    return translate('WINDOW_QUEUED');
  }
  if (m.pausing && (!m.reason || m.reason === 'RECONCILE_BEFORE_RETRY')) return translate('PAUSE_AFTER_ROUND');
  return translate(m.reason || m.state);
}

function Controls({m, ready, refresh}:{m:Mission; ready:boolean; refresh:()=>void}) {
  const api = useConsole();
  const [direction,setDirection] = useState('');
  const [busy,setBusy] = useState(false);
  const [alert,setAlert] = useState('');
  const guided = m.mode === 'GUIDED';
  const proposal = m.proposal;
  async function invoke(action:MissionAction) {
    if (!ready || busy || !m.actions.includes(action)) return;
    if (action === 'STOP' && !confirm(workspaceBuild ? '停止当前租户的离线研究？需等待调度服务确认。' :
      '停止本地工作区的全部研究？需等待调度服务确认。')) return;
    const body = {action,version:m.version,mode:m.mode,
      direction: guided && action === 'START' ? direction : undefined,
      proposal: action === 'APPROVE' || action === 'REJECT' ? proposal?.id : undefined};
    setBusy(true);
    setAlert('');
    try {
      const response = await api.request(missionsPath+'/'+m.id+'/actions',{
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
        signal:AbortSignal.timeout(12000),
      });
      if (!response.ok) {
        const error = await response.json();
        setAlert('操作未确认 · '+translate(typeof error.detail === 'string' ? error.detail : '请求被拒绝'));
      }
    } catch {
      setAlert('未收到回执，请核对任务记录。操作不会自动重发。');
    } finally {
      setBusy(false);
      refresh();
    }
  }
  return <div className="mc-control">
    <div className="mc-row">
      <div>
        <span className="mc-meta">下一步与卡点</span>
        <h2 aria-live="polite">{nextStep(m)}</h2>
      </div>
      {!m.operator && <span>只读权限 · 无法操作</span>}
      {m.operator && <div className="mc-actions">
        {guided && m.actions.includes('START') && <label>研究方向 <select
          value={direction} onChange={e=>setDirection(e.target.value)}>
          <option value="">请选择</option><option value={m.direction}>{m.direction}</option>
        </select></label>}
        {m.actions.map(action=><button type="button" key={action} data-action={action}
          disabled={!ready || busy || (action==='START' && guided && direction!==m.direction)}
          onClick={()=>void invoke(action)}>
          {action==='START' && m.mode==='APPROVAL' ? '生成提案' : labels[action]}
        </button>)}
      </div>}
    </div>
    {proposal && <div className="mc-proposal">
      仅限第 {proposal.round} 轮 · {m.direction} · 截至 {time(proposal.until)}
      <div>窗口 <code>{proposal.window}</code></div><div>提案 <code>{proposal.id}</code></div>
    </div>}
    <div className="mc-note">控制服务 · {m.control.status} / 围栏 {m.control.fence} · {m.control.mode} v{m.control.modeRevision}
      {m.actions.includes('START') && m.mode!=='APPROVAL' && ' · 启动后最多处理两个已登记窗口'}
    </div>
    {alert && <p role="alert">{alert}</p>}
  </div>;
}

function Meter({label,used,limit}:{label:string;used:number;limit:number}) {
  return <div className="mc-meter">
    <div className="mc-row"><span>{label}</span><b>{used} / {limit}</b></div>
    <progress aria-label={label} max={limit || 1} value={used}/>
  </div>;
}

function Evidence({m,referenceSession}:{m:Mission;referenceSession?:number}) {
  const current = m.evidence.at(-1);
  return <div className="mc-grid">
    <div className="mc-stack">
      <article>
        <div className="mc-row"><h2>当前假设</h2>
          <span className="mc-meta">{current ? '最近确认 · 第 '+current.round+' 轮' : '暂无确认记录'}</span></div>
        <p className="mc-hypothesis">{current?.hypothesis ?? '尚无已归档的假设'}</p>
        {current?.prediction && <p>预测　{current.prediction}</p>}
        {current?.falsifier && <p>证伪　{current.falsifier}</p>}
        <div className="mc-note">来源 · {m.direction} / {m.data==='READY' ? '合成股票' : translate(m.data)}
          {current && ' · 截止 '+current.cutoff.slice(0,10)}</div>
        <div className="mc-note">最近决策 · {translate(m.decision)}</div>
      </article>
      <article>
        <div className="mc-row"><h2>试验与证据</h2><span className="mc-meta">{m.rounds} 轮归档</span></div>
        {!m.rounds && <p className="muted">尚无已结算的试验。关闭页面不会中断后台研究。</p>}
        {m.evidence.map(a=><details key={a.digest} data-digest={a.digest}>
          <summary>第 {a.round} 轮　{translate(a.result)}　<span>{translate(a.decision)}</span>
            <code>{a.digest.slice(0,12)}</code></summary>
          <dl>{Object.entries({'假设':a.hypothesis,'身份':a.key,'来源':a.source,'截止时间':a.cutoff,
            '对照基准':a.benchmark,'试验协议':a.protocol,'执行编号':a.attempt,'账本摘要':a.ledger,
            '原因':a.reason,'前轮摘要':a.previous,'归档摘要':a.digest}).map(([k,v])=>
              <div key={k}><dt>{k}</dt><dd>{v || '—'}</dd></div>)}</dl>
        </details>)}
      </article>
      {referenceSession !== undefined && <StockReference key={referenceSession}/>}
    </div>
    <div className="mc-stack">
      <article>
        <div className="mc-row"><h2>已结算预算</h2><b>费用 {m.budget.cost} 分</b></div>
        <Meter label="研究轮次" used={m.rounds} limit={m.budget.roundLimit}/>
        <Meter label="模拟请求" used={m.budget.requests} limit={m.budget.requestLimit}/>
        <Meter label="计算次数" used={m.budget.compute} limit={m.budget.computeLimit}/>
        <div className="mc-note">任务截止 · {time(m.budget.deadline)}</div>
      </article>
      <article>
        <div className="mc-row"><h2>任务事件</h2><span className="mc-meta">{m.events.length} 条</span></div>
        <ol>{[...m.events].reverse().map(e=><li key={e.id} data-event={e.id} title={e.id}>
          <code>v{e.revision}</code><span>{translate(e.state)}</span><span>{translate(e.reason)}</span>
        </li>)}</ol>
      </article>
    </div>
  </div>;
}

type Reference = {id:string;rounds:{round:number;method:string;decision:string;graph:string}[]};
function StockReference() {
  const api = useConsole();
  const [data,setData] = useState<Reference>();
  const [error,setError] = useState(false);
  useEffect(()=>{
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]);
    api.request(stockReferencePath,{signal,cache:'no-store'}).then(async res=>{
      if (res.status === 404 && (await res.json()).detail === 'NO_REFERENCE') return;
      if (!res.ok) throw new Error();
      const value: Reference = await res.json();
      if (typeof value.id!=='string' || !Array.isArray(value.rounds) || !value.rounds.every((r,i)=>
        r.round===i+1 && [r.graph,r.decision,r.method].every(s=>typeof s==='string'))) throw new Error();
      if (!controller.signal.aborted) setData(value);
    }).catch(()=>{if(!controller.signal.aborted) setError(true);});
    return ()=>controller.abort();
  },[api]);
  if (error) return <p role="alert">独立股票档案无法核验</p>;
  if (!data) return null;
  return <article><h2>独立股票档案 · {data.id}</h2>
    <div className="mc-note">仅供对照，不计入当前任务。</div>
    {data.rounds.map(r=><p key={r.graph}>第 {r.round} 轮 · {r.method} · {translate(r.decision)}
      <br/><code>{r.graph}</code></p>)}
  </article>;
}

function CreateMission({select, enabled}:{select:(id:string)=>void; enabled:boolean}) {
  const api = useConsole();
  const [mode,setMode] = useState('AUTONOMOUS');
  const [rounds,setRounds] = useState(2);
  const [pending,setPending] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  async function submit() {
    if (busy || !enabled) return;
    const requestId = pending || crypto.randomUUID();
    setBusy(true);
    setError('');
    setPending(requestId);
    try {
      const res = await api.request(missionsPath,{
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({mode, rounds, requestId}), signal:AbortSignal.timeout(30000),
      });
      if (!res.ok && res.status >= 400 && res.status < 500) {
        setPending('');
        setError(res.status === 409 ? '已有在途研究或任务状态已变化，请刷新核对。' : '暂不能创建任务，请核对权限和研究模式。');
        return;
      }
      if (!res.ok) throw new Error();
      const data = await res.json();
      if (typeof data.id !== 'string' || !/^[\w-]+$/.test(data.id)) throw new Error();
      setPending('');
      select(data.id);
    } catch {
      setError('尚未确认创建结果。请刷新核对，重试时将沿用本次请求。');
    } finally { setBusy(false); }
  }
  return <div className="mc-control">
    <div className="mc-row">
      <div><h2>新建离线研究</h2><p className="mc-meta">合成股票日线 · 模拟模型 · 每次启动最多两轮</p></div>
      <div className="mc-actions">
        <label>研究模式 <select value={mode} disabled={busy || !!pending} onChange={e=>setMode(e.target.value)}>
          {Object.entries(modes).map(([key,name])=><option key={key} value={key}>{name}</option>)}
        </select></label>
        <label>轮次上限 <select value={rounds} disabled={busy || !!pending} onChange={e=>setRounds(Number(e.target.value))}>
          <option value={2}>2 轮</option>
          <option value={4}>4 轮</option>
        </select></label>
        <button className="primary" type="button" disabled={!enabled || busy} onClick={()=>void submit()}>
          {busy?'正在创建…':pending?'重试创建':'新建研究任务'}
        </button>
      </div>
    </div>
    {error && <p role="alert">{error}</p>}
  </div>;
}

export function MissionSummary({open}:{open:()=>void}) {
  const {mission, status, refresh} = useMission();
  const evidence = mission?.evidence.at(-1);
  return <section className="mc mission-overview" aria-label="我的研究">
    <div className="mission-start">
      <div>
        <span className="kicker">STOCK　/　LAB OFFLINE</span>
        <h2>{mission ? '最近任务 · '+modes[mission.mode] : '自主研究'}</h2>
        {mission ? <>
          <p>{mission.direction} · {translate(mission.state)} · 已归档 {mission.rounds} / {mission.budget.roundLimit} 轮</p>
          {evidence?.hypothesis && <p className="mc-hypothesis">{evidence.hypothesis}</p>}
          <p className="mc-meta">{mission.id} · {connection[status]}</p>
        </> : <p>{status==='empty'
          ? '选择研究模式和轮次上限，新建任务后点击启动。研究期间可以暂停、恢复或停止，关闭页面不影响后台执行。'
          : connection[status]}</p>}
      </div>
      <button type="button" className="primary" onClick={open}>进入研究任务 →</button>
    </div>
    {status==='empty' && <CreateMission select={open} enabled/>}
    {mission && <Controls key={mission.id} m={mission} ready={status==='ready'} refresh={refresh}/>}
  </section>;
}

export function MissionPanel() {
  const {mission:m,ids,status,select,refresh,referenceSession} = useMission();
  return <section className="mc" aria-labelledby="mc-title">
    <div className="mc-row">
      <div><p className="eyebrow">LAB_OFFLINE　/　STOCK</p><h1 id="mc-title">研究任务</h1></div>
      <div className="mc-actions">
        <span className="mc-stream" data-status={status} role="status">{connection[status]}</span>
        <button type="button" onClick={refresh}>刷新</button>
      </div>
    </div>
    {workspaceBuild && <CreateMission select={select} enabled={status === 'empty' || status === 'ready'}/>}
    {m && <>
      <div className="mc-row mc-ident">
        <div className="mc-actions">{ids.map(id=><button key={id} aria-pressed={id===m.id}
          onClick={()=>select(id)} disabled={id===m.id}>Mission / {id}</button>)}</div>
        <span>{modes[m.mode]}　·　{translate(m.state)}　·　v{m.revision}</span>
      </div>
      <div className="mc-four">
        <div>研究机制<b>{m.mechanism==='ARCHIVED'?'已有归档':'待归档'}</b></div>
        <div>真实运行<b>未运行 · {m.run}</b></div>
        <div>研究价值<b>{m.value==='UNPROVEN'?'未证实':'未知'}</b></div>
        <div>资产资格<b>{m.qualification==='INELIGIBLE'?'不具备':'未知'}</b></div>
      </div>
      <Controls key={m.id} m={m} ready={status==='ready'} refresh={refresh}/>
      <Evidence m={m} referenceSession={referenceSession}/>
    </>}
  </section>;
}
