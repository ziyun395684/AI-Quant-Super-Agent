import { useCallback, useEffect, useRef, useState } from 'react';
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
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [status, setStatus] = useState<ChatStatus>('loading');
  const [stream, setStream] = useState<ChatStream>('connecting');
  const [draft, setDraft] = useState('');
  const [error, setError] = useState<string | null>(null);
  const latestSequence = useRef(0);
  const syncing = useRef(false);

  const absorb = useCallback((incoming: ChatMessage[]) => {
    if (!incoming.length) return;
    latestSequence.current = Math.max(latestSequence.current, ...incoming.map((m) => m.sequence));
    setMessages((current) => merge(current, incoming));
  }, []);

  const syncAfterLast = useCallback(
    async (signal?: AbortSignal) => {
      if (syncing.current) return;
      syncing.current = true;
      try {
        const page =
          latestSequence.current > 0
            ? await readMessages(signal ?? new AbortController().signal, {
                after: latestSequence.current,
              })
            : await readMessages(signal ?? new AbortController().signal, { latest: true });
        absorb(page);
        setStatus('ready');
        setError(null);
      } catch {
        setStatus((current) => (current === 'loading' ? 'unavailable' : current));
      } finally {
        syncing.current = false;
      }
    },
    [absorb],
  );

  useEffect(() => {
    const controller = new AbortController();
    let socket: WebSocket | null = null;
    let timer: number | undefined;
    let failures = 0;
    let disposed = false;

    const connect = () => {
      const url = new URL(chatEventsPath, window.location.href);
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
      socket = new WebSocket(url);
      socket.onopen = () => {
        failures = 0;
        setStream('open');
        void syncAfterLast(controller.signal);
      };
      socket.onmessage = (event) => {
        const parsed = typeof event.data === 'string' ? parseChatEvent(event.data) : null;
        if (parsed) void syncAfterLast(controller.signal);
      };
      socket.onclose = () => {
        if (disposed) return;
        setStream('offline');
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
  }, [syncAfterLast]);

  const send = useCallback(async () => {
    const content = draft.trim();
    if (!content) return;
    try {
      const message = await postText(content);
      absorb([message]);
      setDraft('');
      setError(null);
    } catch {
      setError('发送失败，草稿已保留。');
    }
  }, [absorb, draft]);

  const loadEarlier = useCallback(async () => {
    const first = messages[0]?.sequence;
    if (first === undefined || first <= 1) return;
    try {
      const page = await readMessages(new AbortController().signal, { before: first });
      if (page.length) setMessages((current) => merge(current, page));
    } catch {
      setError('读取更早消息失败。');
    }
  }, [messages]);

  return {
    messages,
    status,
    stream,
    draft,
    error,
    setDraft,
    send,
    loadEarlier,
    hasEarlier: (messages[0]?.sequence ?? 1) > 1,
  };
}
