import { useCallback, useEffect, useRef, useState } from 'react';
import { useConsole } from './consoleTransport';
import { workspaceBuild } from './contract';
import {
  chatEventsPath,
  type ChatMessage,
  parseChatEvent,
  postText,
  readMessages,
} from './chat';

export type ChatStatus = 'loading' | 'ready' | 'unavailable';
export type ChatStream = 'connecting' | 'open' | 'offline';

function merge(current: ChatMessage[], incoming: ChatMessage[]): ChatMessage[] {
  const bySequence = new Map(current.map((item) => [item.sequence, item]));
  for (const item of incoming) bySequence.set(item.sequence, item);
  return [...bySequence.values()].sort((a, b) => a.sequence - b.sequence);
}

export function useChat() {
  const api = useConsole();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [status, setStatus] = useState<ChatStatus>('loading');
  const [stream, setStream] = useState<ChatStream>('connecting');
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const latestSequence = useRef(0);
  const syncing = useRef(false);
  const dirty = useRef(false);

  const absorb = useCallback((incoming: ChatMessage[]) => {
    if (!incoming.length) return;
    latestSequence.current = Math.max(latestSequence.current, ...incoming.map((m) => m.sequence));
    setMessages((current) => merge(current, incoming));
  }, []);

  const syncAfterLast = useCallback(
    async (signal?: AbortSignal) => {
      dirty.current = true;
      if (syncing.current) return;
      syncing.current = true;
      try {
        // A burst of outbox notices can overlap a read. Drain outstanding pages in order.
        while (dirty.current && !signal?.aborted) {
          dirty.current = false;
          const after = latestSequence.current;
          const page = await readMessages(api.request, signal ?? AbortSignal.timeout(10000),
            after ? {after} : {latest:true});
          if (signal?.aborted) return;
          absorb(page);
          if (after && page.length >= 50 && latestSequence.current > after) dirty.current = true;
        }
        setStatus('ready');
      } catch {
        setStatus((current) => (current === 'loading' ? 'unavailable' : current));
      } finally {
        syncing.current = false;
      }
    },
    [absorb, api],
  );

  useEffect(() => {
    const controller = new AbortController();
    let socket: WebSocket | null = null;
    let timer: number | undefined;
    let failures = 0;
    let disposed = false;

    const connect = () => {
      socket = api.socket(chatEventsPath);
      socket.onopen = () => {
        if (!workspaceBuild) setStream('open');
        void syncAfterLast(controller.signal);
      };
      socket.onmessage = (event) => {
        const parsed = typeof event.data === 'string' ? parseChatEvent(event.data) : null;
        if (parsed) {
          failures = 0;
          setStream('open');
          void syncAfterLast(controller.signal);
        }
      };
      socket.onclose = event => {
        if (disposed) return;
        setStream('offline');
        if ([1008,4401,4403].includes(event.code)) {
          setMessages([]);
          setDraft('');
          setStatus('unavailable');
          controller.abort();
          return;
        }
        failures += 1;
        timer = window.setTimeout(connect, Math.min(1000 * 2 ** Math.min(failures, 4), 8000));
      };
      socket.onerror = () => socket?.close();
    };

    void (async () => {
      await syncAfterLast(controller.signal);
      if (!disposed) connect();
    })();

    return () => {
      disposed = true;
      controller.abort();
      if (timer !== undefined) window.clearTimeout(timer);
      socket?.close();
    };
  }, [syncAfterLast, api]);

  const send = useCallback(async (topic?: string) => {
    const content = draft.trim();
    if (!content || sending) return;
    setSending(true);
    try {
      const message = await postText(api.request, content, topic);
      // Only an ordered history page may advance the cursor. A peer may have posted first.
      setMessages(current => merge(current, [message]));
      setDraft('');
      setError(null);
      void syncAfterLast();
    } catch {
      setError('未确认发送结果，草稿已保留。请先核对记录。');
    } finally { setSending(false); }
  }, [api, draft, sending, syncAfterLast]);

  const loadEarlier = useCallback(async () => {
    const first = messages[0]?.sequence;
    if (first === undefined || first <= 1) return;
    try {
      const page = await readMessages(api.request, AbortSignal.timeout(10000), { before: first });
      if (page.length) setMessages((current) => merge(current, page));
    } catch {
      setError('读取更早消息失败。');
    }
  }, [messages, api]);

  return {
    messages,
    status,
    stream,
    draft,
    error,
    setDraft,
    send,
    sending,
    loadEarlier,
    hasEarlier: (messages[0]?.sequence ?? 1) > 1,
  };
}
