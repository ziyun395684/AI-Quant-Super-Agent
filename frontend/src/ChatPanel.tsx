import { useEffect, useRef, useState } from 'react';
import { useChat } from './useChat';
import { ChatTools } from './ChatTools';
import type { ChatMessage } from './chat';

const OPEN_KEY = 'aqs.chat.open';

function readOpenPreference(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === '1';
  } catch {
    return false;
  }
}

export function ChatPanel({tenant}: {tenant?: string}) {
  const key = tenant ? OPEN_KEY + '.' + tenant : OPEN_KEY;
  const label = tenant ? '租户群聊' : '公共群聊';
  const [open, setOpen] = useState(()=>readOpenPreference(key));
  const chat = useChat();
  const [topic,setTopic] = useState('');
  const [filtered,setFiltered] = useState<ChatMessage[]>();
  const log = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const messages = filtered ?? chat.messages;
  const latest = messages.at(-1)?.sequence;
  useEffect(()=>{
    if (open && log.current) log.current.scrollTop = filtered ? 0 : log.current.scrollHeight;
  }, [open,latest,filtered]);

  useEffect(() => {
    try {
      window.localStorage.setItem(key, open ? '1' : '0');
    } catch {
      // Storage unavailable: keep the dock state for this page only.
    }
  }, [open,key]);

  return (
    <div className="chat-dock">
      {!open && (
        <button
          type="button"
          className="chat-toggle"
          aria-label={label}
          aria-expanded={false}
          aria-controls="public-chat"
          title={'打开'+label}
          onClick={() => setOpen(true)}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z" />
            <path d="M8 12h.01M12 12h.01M16 12h.01" />
          </svg>
          <span
            className="chat-toggle-dot"
            data-stream={chat.stream}
            aria-hidden="true"
          />
        </button>
      )}
      {open && (
        <section id="public-chat" className={tenant?'chat-panel tenant-chat':'chat-panel'} aria-label={label}>
          <header className="chat-head">
            <h2>{label}</h2>
            <div className="chat-head-side">
              <span className="muted">
                {chat.stream === 'open' ? '群聊已连接' : '群聊未连接'}
              </span>
              <button
                type="button"
                className="chat-collapse"
                aria-expanded={true}
                aria-controls="public-chat"
                onClick={() => {setOpen(false);setFiltered(undefined);setTopic('');}}
              >
                收起群聊
              </button>
            </div>
          </header>
          {tenant && <ChatTools topic={topic} select={value=>{setTopic(value);setFiltered(undefined);}}
            filtered={!!filtered} filter={setFiltered}
            mention={value=>{setFiltered(undefined);chat.setDraft(current=>value+current);input.current?.focus();}}/>}
          <div className="chat-messages" role="log" aria-live="polite" ref={log}>
            {!filtered && chat.hasEarlier && (
              <button type="button" onClick={() => void chat.loadEarlier()}>
                加载更早
              </button>
            )}
            {chat.status === 'loading' && <p>正在读取群聊…</p>}
            {chat.status === 'unavailable' && <p role="alert">群聊不可用。</p>}
            {chat.status === 'ready' && messages.length === 0 && (
              <p className="muted">{filtered?'未找到消息。':'暂无消息。'}</p>
            )}
            {messages.map((message) => (
              <article key={message.message_id} className="chat-message">
                <div className="chat-meta">
                  <strong>{tenant && message.sender_id==='HUMAN-'+tenant.toUpperCase() ? '我' : message.sender_id}</strong>
                  <span className="muted">{message.message_type}</span>
                  <span className="muted">#{message.sequence}</span>
                  {message.topic_id && <span>{message.topic_id}</span>}
                </div>
                <p>{message.content}</p>
                {message.card && (
                  <dl className="chat-card">
                    {Object.entries(message.card).map(([key, value]) => (
                      <div key={key}>
                        <dt>{key}</dt>
                        <dd>{String(value)}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              </article>
            ))}
          </div>
          {chat.error && <p role="alert">{chat.error}</p>}
          <form
            className="chat-compose"
            onSubmit={(event) => {
              event.preventDefault();
              setFiltered(undefined);
              void chat.send(topic);
            }}
          >
            <input
              aria-label="群聊消息"
              ref={input}
              maxLength={4000}
              disabled={chat.sending}
              value={chat.draft}
              onChange={(event) => chat.setDraft(event.target.value)}
              placeholder={tenant?'输入「查看研究进度」':'向公共群聊发送消息'}
            />
            <button type="submit" disabled={!chat.draft.trim() || chat.sending}>
              发送
            </button>
          </form>
        </section>
      )}
    </div>
  );
}
