import { useEffect, useState } from 'react';
import { chatBase, parseMessages, type ChatMessage } from './chat';
import { useConsole } from './consoleTransport';

type Topic = { topic_id: string; title: string };
type Member = { member_id: string; display_name: string; sender_type: string };
type Controls = {
  topic: string;
  select: (id: string) => void;
  mention: (value: string) => void;
  filter: (data?: ChatMessage[]) => void;
  filtered: boolean;
};

export function ChatTools({topic, select, mention, filter, filtered}: Controls) {
  const api = useConsole();
  const [members,setMembers] = useState<Member[]>([]);
  const [topics,setTopics] = useState<Topic[]>([]);
  const [term,setTerm] = useState('');
  const [title,setTitle] = useState('');
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [unread,setUnread] = useState(0);
  const [expanded,setExpanded] = useState(false);
  useEffect(() => {
    if (!expanded) return;
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal,AbortSignal.timeout(8000)]);
    Promise.all(['members','topics'].map(async key=>{
      const response = await api.request(chatBase + '/' + key, {signal});
      if (!response.ok) throw new Error();
      return response.json();
    })).then(([people,groups])=>{
      if (!Array.isArray(people.members) || !Array.isArray(groups.topics)) throw new Error();
      if (controller.signal.aborted) return;
      setMembers(people.members.filter((m: Member)=>m.sender_type==='agent' && /^A\d\d$/.test(m.member_id)));
      setTopics(groups.topics);
    }).catch(()=>{ if(!controller.signal.aborted) setError('暂时无法读取群成员和议题。'); });
    return ()=>controller.abort();
  }, [api,expanded]);

  async function query(action:'search'|'topics'|'unread'|'read-state') {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const params = new URLSearchParams();
      if (action==='search') {
        if (term.trim()) params.set('keyword',term.trim());
        if (topic) params.set('topic_id',topic);
      }
      const body = action==='topics'? {title:title.trim()} : action==='read-state'? {sequence:unread} : undefined;
      const response = await api.request(chatBase + '/' + action + (params.size ? '?' + params : ''), {
        signal: AbortSignal.timeout(10000),
        ...(body && {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),
      });
      if (!response.ok) throw new Error();
      if (action==='read-state') {
        filter(undefined);
        setUnread(0);
      } else if (action==='topics') {
        const item: Topic = await response.json();
        if (!item.topic_id || !item.title) throw new Error();
        setTitle('');
        setTopics(current=>[...current,item]);
        select(item.topic_id);
      } else {
        const messages = parseMessages(await response.json());
        setUnread(action==='unread' ? messages.at(-1)?.sequence ?? 0 : 0);
        filter(messages);
      }
    } catch { setError('操作未确认，请核对内容并重新读取。'); }
    finally { setBusy(false); }
  }

  return <div className="chat-tools">
    <div className="chat-options">
      <button type="button" aria-expanded={expanded} onClick={()=>setExpanded(v=>!v)}>成员与议题</button>
      <button type="button" disabled={busy} onClick={()=>void query('unread')}>查看未读</button>
      {filtered && <button type="button" disabled={busy} onClick={()=>filter(undefined)}>返回群聊</button>}
      {filtered && unread > 0 && <button type="button" disabled={busy}
        onClick={()=>void query('read-state')}>读至 #{unread}</button>}
    </div>
    <form onSubmit={event=>{ event.preventDefault(); void query('search'); }}>
      <input aria-label="检索群聊" placeholder="查找群消息" value={term} maxLength={120}
        onChange={e=>setTerm(e.target.value)}/>
      <button disabled={busy || (!term.trim() && !topic)}>搜索</button>
    </form>
    {expanded && <>
      <div className="chat-options">
        <button type="button" onClick={()=>mention('@所有 ')}>@所有</button>
        {members.map(m=><button type="button" key={m.member_id} title={m.display_name}
          onClick={()=>mention('@'+m.member_id+' ')}>@{m.member_id}</button>)}
      </div>
      <form onSubmit={event=>{ event.preventDefault(); void query('topics'); }}>
        <input aria-label="新议题" placeholder="议题名称，至少 3 个字" minLength={3} maxLength={200}
          required value={title} onChange={e=>setTitle(e.target.value)}/>
        <button disabled={busy || title.trim().length<3}>创建议题</button>
      </form>
      <p>支持「查看研究进度」「启动研究」「暂停研究」「恢复研究」「停止研究」。仅作用于最近的离线研究，变更需按回执确认。@ 提及不会调用真实模型。</p>
    </>}
    {(expanded || topic) && <label>发言与搜索议题 <select value={topic} disabled={busy} onChange={e=>select(e.target.value)}>
      <option value="">未指定</option>
      {topics.map(t=><option key={t.topic_id} value={t.topic_id}>{t.title}</option>)}
    </select></label>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
