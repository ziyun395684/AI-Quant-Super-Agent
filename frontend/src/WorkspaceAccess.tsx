import { useEffect, useRef, useState, type FormEvent } from 'react';
import { message, type Session } from './workspaceApi';

type State = 'PAUSED' | 'PENDING' | 'INSTALLING' | 'INSTALLED' | 'FAILED' | 'STALE';
type Access = {
  version: number; revision: number; monthFen: number; remainingFen: number | null;
  usedFen: number | null; heldFen: number; month: string; hasKey: boolean;
  compatible: boolean; state: State; authorized: false; real: 'NOT_RUN';
};
const statuses = {
  IDLE: '', QUEUED: '已提交，请勿重复点击。', RUNNING: '正在验证，可离开页面，后台会记录结果。',
  VALID_ROLE: 'A02 验证通过。用量和预估费用已记入本账号。',
  INVALID_ROLE: '收到回复，但角色内容未通过校验。用量已记账，不会重发。',
  UNKNOWN: '用量待核对，已保留预算，不会重发。',
  BLOCKED: '未能核实验证结果，请查看用量记录。不会自动重发。',
};
type Probe = { enabled:boolean; state:keyof typeof statuses; limitFen:number; version:number };

function Verification({session,info,dirty,onChange}:{session:Session;info:Access;dirty:boolean;onChange:()=>void}){
  const [probe,setProbe]=useState<Probe>();
  const [error,setError]=useState(false);
  const [refresh,setRefresh]=useState(0);
  const pending=useRef<AbortController|null>(null);
  useEffect(()=>{
    const ctl=new AbortController();
    let timer=0;
    const query=async()=>{
      try {
        const p=await session.read<Probe>('/model-access/verify',ctl.signal);
        if(ctl.signal.aborted) return;
        if(!Object.hasOwn(statuses,p.state)||p.version!==info.version||
           typeof p.enabled!=='boolean'||p.limitFen!==7) throw new Error();
        setProbe(p);setError(false);
        if(p.state==='RUNNING'||p.state==='QUEUED') timer=window.setTimeout(query,3000);
        else if(timer)onChange();
      }catch{if(!ctl.signal.aborted)setError(true);}
    };
    void query();
    return ()=>{ctl.abort();window.clearTimeout(timer);pending.current?.abort();};
  },[session,info.version,refresh]);
  async function run(){
    if(!probe?.enabled||probe.state!=='IDLE'||pending.current) return;
    const ctl=new AbortController();pending.current=ctl;
    setProbe({...probe,state:'QUEUED'});
    try{
      await session.write('/model-access/verify',{version:info.version,revision:info.revision,
        purpose:'A02_SYNTHETIC',limitFen:probe.limitFen},ctl.signal);
      if(!ctl.signal.aborted)setRefresh(n=>n+1);
    }catch{if(!ctl.signal.aborted)setError(true);}
    finally{pending.current=null;}
  }
  if(error)return <p role="alert">验证状态暂不可用。<button type="button" className="link" onClick={onChange}>仅刷新状态</button></p>;
  if(!probe?.enabled||probe.version!==info.version)return null;
  if(probe.state!=='IDLE')return <p role="status">{statuses[probe.state]}</p>;
  return <div className="bar">
    <button type="button" className="primary" disabled={dirty||info.remainingFen===0} onClick={()=>void run()}>验证一次</button>
    <span>向 DeepSeek Flash 发送一次 A02 合成请求，不含行情。最多 {price(probe.limitFen)}，受剩余预算限制。</span>
  </div>;
}

const labels: Record<State,string> = {
  PAUSED: '已暂停', PENDING: '正在自动配置', INSTALLING: '正在自动配置',
  INSTALLED: '已完成配置', FAILED: '配置未完成', STALE: '需重新确认',
};
function installing(a?: Access) {
  return a?.state === 'PENDING' || a?.state === 'INSTALLING';
}
function format(fen: number) { return (fen / 100).toFixed(2); }
function price(fen: number | null) { return fen === null ? '待核对' : '¥' + format(fen); }
function valid(a: Access) {
  if (!a || a.authorized !== false || a.real !== 'NOT_RUN' || !Object.hasOwn(labels,a.state)
    || typeof a.hasKey !== 'boolean' || typeof a.compatible !== 'boolean'
    || ![a.monthFen,a.version,a.revision,a.heldFen].every(n=>Number.isSafeInteger(n) && n >= 0)
    || ![a.usedFen,a.remainingFen].every(n=>n===null || (Number.isSafeInteger(n) && n>=0))) throw new Error();
  return a;
}

export function WorkspaceAccess({session, refresh, saved}: {
  session: Session; refresh: number; saved: (changed: boolean)=>void;
}) {
  const [info, setInfo] = useState<Access>();
  const [amount,setAmount] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const [reload,setReload] = useState(0);
  const [keyEdited,setKeyEdited]=useState(false);
  const keyField = useRef<HTMLInputElement>(null);
  const update = useRef<AbortController | null>(null);

  useEffect(()=>{
    const ctl = new AbortController();
    update.current?.abort();
    update.current = null;
    setBusy(false); setError(''); setNotice(''); setInfo(undefined); setKeyEdited(false);
    if (keyField.current) keyField.current.value='';
    session.read<Access>('/model-access',ctl.signal).then(valid).then(a=>{
      if (!ctl.signal.aborted) { setInfo(a); setAmount(format(a.monthFen)); }
    }).catch(err=>{if (!ctl.signal.aborted) setError(message(err));});
    return ()=>{ctl.abort(); update.current?.abort();};
  },[session,refresh,reload]);

  useEffect(()=>{
    if (!installing(info) || busy) return;
    const ctl = new AbortController();
    const timer=window.setTimeout(()=>{
      session.read<Access>('/model-access',ctl.signal).then(valid).then(a=>{
        if (ctl.signal.aborted) return;
        setInfo(a); setAmount(format(a.monthFen));
        if (a.state==='INSTALLED') setNotice('已核对加密配置，未调用模型。');
      }).catch(err=>{if(!ctl.signal.aborted){setInfo(undefined);setError(message(err));}});
    },1500);
    return ()=>{ctl.abort();window.clearTimeout(timer);};
  },[session,info,busy]);

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (!info || update.current) return;
    setError(''); setNotice('');
    const text = event ? amount.trim() : '0';
    if (!/^\d{1,8}(?:\.\d{1,2})?$/.test(text)) {
      setError('请填写非负金额，最多保留两位小数。'); return;
    }
    const [yuan,fraction=''] = text.split('.');
    const monthFen=Number(yuan)*100+Number(fraction.padEnd(2,'0'));
    if (monthFen>2147483647) {setError('预算超出范围，请降低金额。');return;}
    const key=event ? (keyField.current?.value ?? '').trim() : '';
    if (monthFen>0 && !info.hasKey && !key) {setError('首次配置请填写 API Key。'); return;}
    if (key && !/^[!-~]{8,512}$/.test(key)) {setError('请核对 API Key 的长度和格式。');return;}
    const ctl=new AbortController();
    update.current=ctl; setBusy(true);
    if (keyField.current) keyField.current.value='';
    try {
      setKeyEdited(false);
      const result=valid(await session.write<Access>('/model-access',{
        key,monthFen,version:info.version,revision:info.revision
      },ctl.signal));
      if (ctl.signal.aborted) return;
      setInfo(result); setAmount(format(result.monthFen));
      setNotice(result.state==='INSTALLED'?'预算已更新。':result.state==='PAUSED'
        ? (result.hasKey?'已保留密钥，恢复时填写预算即可。':'预算已保存。'):'');
      saved(info.revision!==result.revision);
    } catch(err) {
      if (!ctl.signal.aborted) setError(message(err));
    } finally {
      if(!ctl.signal.aborted){update.current=null;setBusy(false);}
    }
  }
  const waiting=installing(info);
  const changed=!!info && !info.compatible;
  return <section className="panel model-access" aria-label="个人模型接入">
    <div className="access-head">
      <div><span className="kicker">个人模型接入</span><h2>DeepSeek Flash <small>· A02</small></h2></div>
      {info && <span className={'access-state state-'+info.state} role="status">
        {!info.hasKey && info.state==='PAUSED'?'未配置':labels[info.state]}
      </span>}
    </div>
    {!info && !error && <p role="status">读取个人配置…</p>}
    {info && <>
      <form className="fields access-fields" onSubmit={submit} autoComplete="off">
        <label>API Key
          <input type="password" ref={keyField} autoComplete="new-password" spellCheck={false}
            maxLength={512} disabled={busy||waiting||changed} onChange={e=>setKeyEdited(!!e.target.value)}
            placeholder={info.hasKey?'已保存，留空沿用原密钥':'填写本人的 API Key'}/>
        </label>
        <label>每月预算（元）
          <input inputMode="decimal" value={amount} disabled={busy||waiting||changed}
            onChange={e=>{setAmount(e.target.value);setError('');setNotice('');}}/>
        </label>
        <button className="primary" disabled={busy||waiting||changed} type="submit">
          {busy?'保存中…':info.state==='FAILED'?'重新配置':'保存并自动配置'}
        </button>
      </form>
      <div className="access-balance">
        <span>本月预估 <b>{price(info.usedFen)}</b></span>
        {info.heldFen>0 && <span>已预留 <b>{price(info.heldFen)}</b></span>}
        <span>剩余预算 <b>{price(info.remainingFen)}</b></span>
        {info.monthFen>0 && <button type="button" className="link" disabled={busy}
          onClick={()=>void submit()}>暂停接入</button>}
      </div>
      {changed ? <p>当前 A02 使用其他模型或地址。请在下方管理原配置。</p>
        : <p className="muted">保存后自动加密配置，保存本身不产生费用。预算按 UTC 自然月统计，设为 0 暂停。</p>}
      {info.state==='INSTALLED' && <Verification key={info.version} session={session} info={info}
        dirty={busy||keyEdited||amount!==format(info.monthFen)} onChange={()=>setReload(n=>n+1)}/>}
      {waiting && <p>正在核对并安装个人配置，可以离开此页，稍后回来查看。</p>}
      {info.state==='STALE' && <p>密钥或模型设置已变化，原接入已失效。请核对后重新保存。</p>}
      {info.state==='FAILED' && <p role="alert">密钥已保存，后台未能完成安装。请稍后重新配置，无需再次填写原密钥。</p>}
      {info.remainingFen===null && <p role="alert">有用量尚未核对，相关预留仍占用预算。</p>}
      {info.monthFen>0 && info.remainingFen===0 && <p>本月预算已用完或全部预留。</p>}
    </>}
    {notice && <p role="status">{notice}</p>}
    {error && <div className="bar"><p role="alert">{error}</p>
      <button type="button" onClick={()=>setReload(n=>n+1)}>刷新个人配置</button></div>}
  </section>;
}
