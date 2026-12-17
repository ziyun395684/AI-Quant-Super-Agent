import { useEffect, useState } from 'react';
import { useChat } from './useChat';

const OPEN_KEY = 'aqs.chat.open';

function readOpenPreference(): boolean {
  try {
    return window.localStorage.getItem(OPEN_KEY) === '1';
  } catch {
    return false;
  }
}

export function ChatPanel() {
  const [open, setOpen] = useState(readOpenPreference);
  const chat = useChat();

  useEffect(() => {
    try {
      window.localStorage.setItem(OPEN_KEY, open ? '1' : '0');
    } catch {
      // Storage unavailable: keep the dock state for this page only.
    }
  }, [open]);

  return (
    <div className="chat-dock">
      {!open && (
        <button
          type="button"
          className="chat-toggle"
          aria-label="公共群聊"
          aria-expanded={false}
          aria-controls="public-chat"
          title="打开公共群聊"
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
        <section id="public-chat" className="chat-panel" aria-label="公共群聊">
          <header className="chat-head">
            <h2>公共群聊</h2>
            <div className="chat-head-side">
              <span className="muted">
                {chat.stream === 'open' ? '群聊已连接' : '群聊未连接'}
              </span>
              <button
                type="button"
                className="chat-collapse"
                aria-expanded={true}
                aria-controls="public-chat"
                onClick={() => setOpen(false)}
              >
                收起群聊
              </button>
            </div>
          </header>
          <div className="chat-messages" role="log" aria-live="polite">
            {chat.hasEarlier && (
              <button type="button" onClick={() => void chat.loadEarlier()}>
                加载更早
              </button>
            )}
            {chat.status === 'loading' && <p>正在读取群聊…</p>}
            {chat.status === 'unavailable' && <p role="alert">群聊不可用。</p>}
            {chat.status === 'ready' && chat.messages.length === 0 && (
              <p className="muted">暂无消息。</p>
            )}
            {chat.messages.map((message) => (
              <article key={message.message_id} className="chat-message">
                <div className="chat-meta">
                  <strong>{message.sender_id}</strong>
                  <span className="muted">{message.message_type}</span>
                  <span className="muted">#{message.sequence}</span>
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
              void chat.send();
            }}
          >
            <input
              aria-label="群聊消息"
              value={chat.draft}
              onChange={(event) => chat.setDraft(event.target.value)}
              placeholder="向公共群聊发送消息"
            />
            <button type="submit" disabled={!chat.draft.trim()}>
              发送
            </button>
          </form>
        </section>
      )}
    </div>
  );
}
